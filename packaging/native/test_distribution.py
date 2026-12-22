"""Offline checks for the two release entry points. No host changes."""

import hashlib
import io
import json
import os
import subprocess
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import distribution as public

ROOT = Path(__file__).resolve().parents[2]


def bootstrap(action):
    text = (ROOT / (action + ".sh")).read_text()
    code = text.split("<<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    namespace = {"__name__": "fixture"}
    exec(compile(code, action, "exec"), namespace)
    return namespace


def release(payload):
    name = "CyrNava-v0.1.1-source.zip"
    return {
        "tag_name": "v0.1.1",
        "immutable": True,
        "draft": False,
        "prerelease": False,
        "assets": [
            {
                "name": name,
                "state": "uploaded",
                "size": len(payload),
                "digest": "sha256:" + hashlib.sha256(payload).hexdigest(),
                "browser_download_url": "https://github.com/74Cerillion/CyrNava/releases/download/v0.1.1/"
                + name,
            }
        ],
    }


class DistributionTests(unittest.TestCase):
    def setUp(self):
        self.entry = bootstrap("update")
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)

    def test_self_contained_entry_points_agree(self):
        for action in ("install", "update"):
            script = ROOT / (action + ".sh")
            subprocess.run(["sh", "-n", script], check=True)
            subprocess.run(["bash", script, "--help"], cwd=self.base, check=True)
        self.assertEqual(
            bootstrap("install")["main"].__code__.co_code,
            self.entry["main"].__code__.co_code,
        )
        install = (ROOT / "install.sh").read_text()
        update = (ROOT / "update.sh").read_text()
        self.assertEqual(
            install.replace("action=install", "action=update").replace(
                "CyrNava install.", "CyrNava update."
            ),
            update,
        )

    def download(self, info, body):
        replies = iter((json.dumps(info).encode(), body))
        with patch.dict(self.entry, fetch=lambda *_: next(replies)):
            return self.entry["download"]()

    def test_stable_asset(self):
        self.assertEqual(self.download(release(b"ok"), b"ok"), ("v0.1.1", b"ok"))

    def test_refuse_mutable_draft_and_wrong_version(self):
        for field, bad in (
            ("immutable", False),
            ("draft", True),
            ("prerelease", True),
            ("tag_name", "main"),
            ("tag_name", "v0.1.1-rc1"),
        ):
            with self.subTest(field=field), self.assertRaises(SystemExit):
                self.download(dict(release(b"x"), **{field: bad}), b"x")

    def test_truncation_corruption_and_ambiguous_asset(self):
        for body in (b"", b"xy", b"xyz", b"az"):
            with self.assertRaises(SystemExit):
                self.download(release(b"ab"), body)
        for field, bad in (
            ("digest", None),
            ("state", "new"),
            ("size", -1),
            ("browser_download_url", "http://example.invalid"),
        ):
            info = release(b"ab")
            info["assets"][0][field] = bad
            with self.assertRaises(SystemExit):
                self.download(info, b"ab")
        info = release(b"ab")
        info["assets"] *= 2
        with self.assertRaises(SystemExit):
            self.download(info, b"ab")

    def test_interrupted_transfer_does_not_unpack(self):
        with patch.dict(
            self.entry, fetch=lambda *_: (_ for _ in ()).throw(TimeoutError())
        ):
            with self.assertRaises(TimeoutError):
                self.entry["download"]()

    def test_path_traversal_or_link_refused(self):
        for name in ("../elsewhere", "/absolute", "link"):
            buf = io.BytesIO()
            item = zipfile.ZipInfo(name)
            item.external_attr = (0o120777 if name == "link" else 0o100600) << 16
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr(item, "sample")
            with self.assertRaises(SystemExit):
                self.entry["unpack"](buf.getvalue(), self.base, "v0.1.1")

    def test_backup_held_separately_and_private(self):
        engine = public.source.module("test_engine", ROOT / "desktop/install_engine.py")
        ops = engine.support(ROOT / "desktop", "native_operations")
        profile = self.base / "data"
        profile.mkdir(mode=0o700)
        state = self.base / "state"
        drive = state / public.APP / "drive"
        drive.mkdir(mode=0o700, parents=True)
        program = self.base / "program"
        program.mkdir()
        for path in (
            profile / ".preference",
            drive / "test.json",
            program / "current.json",
            program / "installed.json",
            program / "manifest.json",
            self.base / "test.desktop",
        ):
            path.write_bytes(b"synthetic")
            path.chmod(0o600)
        with patch.dict(os.environ, XDG_STATE_HOME=str(state)):
            before = ops.inventory(engine, profile)
            args = (
                engine,
                program,
                profile,
                before,
                program,
                self.base / "test.desktop",
                public.APP,
            )
            dest, _, remote = ops.publication_backup(*args, "test")
            self.assertEqual(ops.inventory(engine, dest / "native"), before)
            self.assertEqual(ops.inventory(engine, dest / "drive"), remote)
            self.assertEqual(dest.stat().st_mode & 0o777, 0o700)
            self.assertTrue((dest / "verified.json").is_file())
            with self.assertRaises(FileExistsError):
                ops.publication_backup(*args, "test")
            (drive / "untrusted").symlink_to(profile)
            with self.assertRaises(ValueError):
                ops.publication_backup(*args, "bad")
            self.assertFalse((dest.parent / "bad").exists())
