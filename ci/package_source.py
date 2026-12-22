"""Build release assets from a clean, reviewed Git commit. No publication."""

import argparse
import json
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging/native"))
import source_install as source  # noqa: E402


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT)


def build(output):
    if git("status", "--porcelain"):
        raise ValueError("Clean source checkout required")
    commit = git("rev-parse", "HEAD").decode().strip()
    metadata, files = source.verified_source(ROOT)
    source.npm_lock(ROOT)
    version = metadata["release_version"]
    if json.loads(files["frontend/package.json"].read_bytes())["version"] != version:
        raise ValueError("Version mismatch")
    output.mkdir(mode=0o700, parents=True)
    archive = output / f"CyrNava-v{version}-source.zip"
    with zipfile.ZipFile(archive, "x") as package:
        for name, path in files.items():
            data = git("show", commit + ":" + name)
            if data != path.read_bytes():
                raise ValueError("Unreviewed file")
            entry = zipfile.ZipInfo(name)
            entry.external_attr = (0o100700 if name.endswith(".sh") else 0o100600) << 16
            package.writestr(
                entry, data, compress_type=zipfile.ZIP_DEFLATED, compresslevel=9
            )
    with zipfile.ZipFile(archive) as package:
        if package.testzip() or package.namelist() != list(files):
            raise ValueError("Invalid source archive")
        for name in (
            "install.sh",
            "update.sh",
            f"docs/native-release-notes-v{version}.md",
        ):
            (output / Path(name).name).write_bytes(package.read(name))
    (output / "SOURCE-COMMIT").write_text(commit + "\n")
    checks = [f"{source.sha(p)}  {p.name}\n" for p in sorted(output.iterdir())]
    (output / "SHA256SUMS").write_text("".join(checks))
    print(commit, version, len(files), "verified source entries")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
