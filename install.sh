#!/bin/sh
# CyrNava install. Download the latest immutable GitHub release. Never run with sudo.
set -eu
umask 077
action=install
case "${1-}" in
  --help|-h) echo "Usage: bash $action.sh [--check-prerequisites]"; exit 0 ;;
esac
if [ ! -x /usr/bin/python3.14 ]; then
  echo "Ubuntu 26.04 with system python3.14 required. See the CyrNava native guide." >&2
  exit 1
fi
# Explicit checkout operations used by the source installer and disposable CI.
case "${1-}" in
  --disposable|--prepare-only|--local)
    if [ "$1" = --local ]; then shift; fi
    here=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd -P)
    exec /usr/bin/python3.14 -IB "$here/packaging/native/source_install.py" --operation "$action" "$@" ;;
esac
exec /usr/bin/python3.14 -IB - "$action" "$@" <<'PY'
import hashlib, io, json, os, re, stat, sys, tempfile, urllib.request, zipfile
from pathlib import Path
from urllib.parse import urlsplit

REPO = "xCerillion/CyrNava"
REPO_API = "https://api.github.com/repos/" + REPO
API = REPO_API + "/releases/latest"
# Immutable pre-rename release. This pin never authorizes another tag.
V011_SHA256 = "bfb9864640138814e30f40df7f214f5eb64fcbefe2f8ad28d31f7827e847598a"
LIMIT = 32 * 1024**2

def require(ok, message):
    if not ok:
        raise SystemExit("CyrNava stopped. " + message)

class Redirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        # Only asset downloads may move to GitHub's CDN. Repository APIs must be direct.
        require(urlsplit(req.full_url).netloc != "api.github.com" and
                dest.scheme == "https" and dest.netloc in {
                    "release-assets.githubusercontent.com", "objects.githubusercontent.com"
                }, "Unexpected GitHub redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url, limit):
    with urllib.request.build_opener(Redirects).open(url, timeout=45) as response:
        data = response.read(limit + 1)
        require(response.status == 200 and 0 < len(data) <= limit, "Invalid download size.")
        return data

def download():
    repo = json.loads(fetch(REPO_API, 1024**2))
    require(type(repo["id"]) is int and repo["id"] == 1427661036 and
            type(repo["owner"]["id"]) is int and repo["owner"]["id"] == 282789422 and
            repo["full_name"] == REPO, "Unexpected GitHub repository or owner.")
    info = json.loads(fetch(API, 1024**2))
    tag = info["tag_name"]
    require(info["draft"] is False and info["prerelease"] is False and
            info.get("immutable") is True and re.fullmatch(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", tag, re.ASCII),
            "Latest release is not an immutable stable vX.Y.Z. Check GitHub Releases.")
    name = "CyrNava-" + tag + "-source.zip"
    url = f"https://github.com/{REPO}/releases/download/{tag}/{name}"
    assets = [a for a in info["assets"] if a["name"] == name]
    require(len(assets) == 1, "Missing or ambiguous source asset.")
    asset = assets[0]
    require(asset["browser_download_url"] == url and asset["state"] == "uploaded"
            and type(asset["size"]) is int and 0 < asset["size"] <= LIMIT and re.fullmatch("sha256:[a-f0-9]{64}", asset.get("digest") or ""),
            "Missing verified GitHub asset metadata.")
    print("Downloading", tag, "from GitHub…", flush=True)
    data = fetch(url, asset["size"])
    require(len(data) == asset["size"] and "sha256:" + hashlib.sha256(data).hexdigest() == asset["digest"],
            "Incomplete download or SHA-256 mismatch. Discard the download and retry.")
    return tag, data

def unpack(data, dest, tag):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        require(0 < len(entries) <= 3000 and sum(i.file_size for i in entries) <= LIMIT,
                "Release exceeds the source bounds.")
        for item in entries:
            name = item.filename
            require(item.orig_filename == name and not name.startswith("/") and
                    all(p not in ("", ".", "..") for p in name.split("/")) and
                    "\\" not in name and name.isprintable() and stat.S_ISREG(item.external_attr >> 16)
                    and item.file_size <= 16 * 1024**2, "Unsafe release member.")
            path = dest / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(archive.read(item))
    metadata = json.loads((dest / "packaging/native/source-release.json").read_bytes())
    expected_repo = "https://github.com/" + REPO
    if tag == "v0.1.1":
        require(hashlib.sha256(data).hexdigest() == V011_SHA256, "Original v0.1.1 archive required.")
        # Compare frozen metadata only. Never request a URL under the former name.
        expected_repo = "https://github.com/74Cerillion/CyrNava"
    require(metadata["release_version"] == tag[1:] and metadata["repository"] == expected_repo,
            "Source identity differs from GitHub release.")
    for name in ("packaging/native/distribution.py", "packaging/native/source_install.py"):
        require(hashlib.sha256((dest/name).read_bytes()).hexdigest() == metadata["source_files"][name],
                "Distribution inventory mismatch.")

def main():
    require(os.geteuid() != 0, "Run as your normal Ubuntu user.")
    require(sys.argv[2:] in ([], ["--check-prerequisites"]), "See --help for supported options.")
    print("Checking the latest published CyrNava release…", flush=True)
    tag, data = download()
    parent = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state") / "cyrnava-setup"
    require(parent.is_absolute(), "Absolute setup path required.")
    require(not any(p.is_symlink() for p in (parent, *parent.parents)), "Symlinked setup path refused.")
    parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    require(parent.stat().st_uid == os.getuid() and not parent.stat().st_mode & 0o077,
            "Private setup directory required.")
    dest = Path(tempfile.mkdtemp(prefix=tag + "-", dir=parent))
    unpack(data, dest, tag)
    print("Verified source and recovery tools:", dest, flush=True)
    os.execv(sys.executable, [sys.executable, "-IB", str(dest/"packaging/native/distribution.py"), *sys.argv[1:]])

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.exit("CyrNava download failed (" + type(exc).__name__ +
                 "). Check GitHub Releases, rate limits, connectivity and free space. No activation attempted.")
PY
