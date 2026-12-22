"""Run a verified immutable release. All privileged steps remain owner actions."""

import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import source_install as source  # noqa: E402

NODE = "24.19.0"
NODE_HASH = "14b342e71204f811bde6153be8e04b62aef63c236fef92b55f9c83154b409647"
APP = "io.github._74Cerillion.CyrNava"


def node_available():
    for tool, prefix in (("node", "v24."), ("npm", "11.")):
        if not shutil.which(tool):
            return False
        result = subprocess.run(
            [tool, "--version"], capture_output=True, timeout=10, text=True
        )
        if result.returncode or not result.stdout.startswith(prefix):
            return False
    return True


def build_tools(directory):
    if node_available():
        return
    print("Fetching verified private Node/npm for this build only…", flush=True)
    name = f"node-v{NODE}-linux-x64"
    archive = directory / (name + ".tar.xz")
    url = f"https://nodejs.org/dist/v{NODE}/{archive.name}"
    with urllib.request.urlopen(url, timeout=60) as response, archive.open("xb") as out:
        source.require(response.url == url, "Unexpected Node download location")
        out.write(response.read(64 * 1024**2 + 1))
    source.require(
        source.sha(archive) == NODE_HASH, "Official Node archive hash mismatch"
    )
    with tarfile.open(archive, "r:xz") as package:
        package.extractall(directory, filter="data")
    os.environ["PATH"] = str(directory / name / "bin") + os.pathsep + os.environ["PATH"]
    source.require(node_available(), "Private Node/npm version check failed")


def preflight(engine, root, operation, metadata, files):
    engine.host_supported()
    profile, applications = engine.deployment_paths(root, False)
    entry = applications / (APP + ".desktop")
    if operation == "install":
        for path in (root, profile, entry):
            source.require(
                not engine.checked_path(path).exists(),
                "Program, data or menu entry exists. Review or use update.sh.",
            )
        return False
    source.require(
        root.is_dir(), "No installed CyrNava. Use install.sh for a new user."
    )
    source.require(
        not (root / "transaction.json").exists(),
        "Interrupted transaction. Keep closed and review recovery.",
    )
    active = engine.load(root / "current.json")
    release = root / "releases" / engine.member_name(active["release"])
    source.require(
        release.is_dir(), "Retained program release missing. Stop for review."
    )
    receipt, old = engine.installed(release)
    source.require(
        old["kind"] == "release"
        and old["app_id"] == APP
        and receipt["profile"] == str(profile)
        and receipt["trust"]["mode"] == "source-online-reviewed-code",
        "Unsupported installed identity or trust mode. No conversion attempted.",
    )
    version = metadata["release_version"]
    print(f"Installed v{old['version']} · published v{version}", flush=True)
    ops = engine.support(source.ROOT / "desktop", "native_operations")
    if version == old["version"]:
        expected = (
            receipt.get("desktop_sha256")
            or hashlib.sha256(
                engine.desktop_entry(release, APP, False, native=True)
            ).hexdigest()
        )
        source.require(
            engine.digest(engine.regular(entry)) == expected,
            "Desktop entry differs. Review before proceeding.",
        )
        data = json.dumps(
            source.source_inventory(metadata, files), sort_keys=True, indent=2
        )
        source.require(
            hashlib.sha256((data + "\n").encode()).hexdigest()
            == old["source_snapshot_sha256"],
            "Different source with the same version. No replacement permitted.",
        )
        return True
    source.require(
        ops.version_key(version) > ops.version_key(old["version"]),
        "Refusing downgrade. Use reviewed rollback only.",
    )
    with ops.stopped(engine, profile):
        pass
    return False


def first_launch(root, session, digest):
    tool = HERE / "policy_setup.py"
    args = ["--root", str(root), "--manifest-sha256", digest]
    prepare = session / "policy"
    command = [sys.executable, "-IB", str(tool)]
    subprocess.run([*command, "prepare", *args, "--output", prepare], check=True)
    result = json.loads((prepare / "result.json").read_text())
    policy = prepare / result["profile"]
    source.require(
        result["parser"] == "PASS" and source.sha(policy) == result["policy_sha256"],
        "Policy preparation failed. Preserve files and review the guide.",
    )
    print("Installed. Desktop launch awaits AppArmor verification.")
    if (
        result["kernel_before"]["state"] == "ABSENT"
        and not (Path("/etc/apparmor.d") / result["profile"]).exists()
    ):
        print(policy.read_text())
        print(
            "Review this application-specific policy. It retains ordinary user access."
        )
        print("Only after administrator approval, run in a separate terminal:")
        print(
            shlex.join(
                [
                    *command,
                    "load",
                    "--owner-host",
                    *args,
                    "--policy-sha256",
                    result["policy_sha256"],
                    "--output",
                    str(session / "policy-load"),
                ]
            )
        )
    else:
        print("Existing or unreadable profile. Stop for review. No policy changed.")
    print("After approval and verified enforcement, check the launcher:")
    print(shlex.join([str(root / "cyrnava-native"), "--check"]))
    print("On PASS open Applications → CyrNava to initialize the private workspace.")


def main(operation, check=False):
    os.umask(0o077)
    metadata, files = source.verified_source(source.ROOT)
    source.npm_lock(source.ROOT)
    engine = source.module(
        "distribution_engine", source.ROOT / "desktop/install_engine.py"
    )
    root = (
        Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
        / "cyrnava-application"
    )
    source.require(root.is_absolute(), "Absolute data path required")
    if check:
        source.prerequisites(source.ROOT)
        print("Host build prerequisites passed.")
        return
    if preflight(engine, root, operation, metadata, files):
        print(
            "Already current. Installed files verified. No update or backup required."
        )
        return
    if not shutil.which("secret-tool"):
        print("Drive needs libsecret-tools and an unlocked Secret Service.")
    session = source.ROOT.parent
    with tempfile.TemporaryDirectory(prefix="build-tools-", dir=session) as tools:
        build_tools(Path(tools))
        print(
            "Building verified native application and locked dependencies…", flush=True
        )
        code = subprocess.call(
            [
                sys.executable,
                "-IB",
                str(HERE / "source_install.py"),
                "--operation",
                operation,
                "--root",
                str(root),
            ]
        )
    source.require(
        not code,
        "Setup failed. Preserve files and review the recovery guide.",
    )
    release = (
        root
        / "releases"
        / engine.member_name(engine.load(root / "current.json")["release"])
    )
    receipt, manifest = engine.installed(release)
    source.require(
        manifest["version"] == metadata["release_version"], "Selection mismatch"
    )
    print(f"CyrNava v{manifest['version']} program verified.")
    if operation == "install":
        first_launch(root, session, receipt["manifest_sha256"])
    else:
        print(
            "Previous release retained. Run the bootstrap check before opening CyrNava:"
        )
        print(shlex.join([str(root / "cyrnava-native"), "--check"]))


if __name__ == "__main__":
    try:
        source.require(
            sys.argv[1:] and sys.argv[1] in {"install", "update"},
            "Use the public scripts",
        )
        main(sys.argv[1], sys.argv[2:] == ["--check-prerequisites"])
    except (Exception, KeyboardInterrupt) as exc:
        print(
            "Stopped.", str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        )
        sys.exit("Keep data and logs. Review docs/native-installation.md first.")
