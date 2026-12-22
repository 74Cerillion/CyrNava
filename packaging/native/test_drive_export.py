"""Synthetic native tests. Use QT_QPA_PLATFORM=offscreen and the Qt virtualenv."""

import hashlib
import json
import os
import tempfile
import threading
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

try:
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QMainWindow
except ModuleNotFoundError as error:
    if error.name != "PySide6":
        raise
    raise unittest.SkipTest("Use the native Qt virtualenv") from None

from desktop.native import drive_client as client
from desktop.native import drive_export as engine
from desktop.native.application import add_drive_menu
from desktop.native.backend import SOURCE, Backend
from desktop.native.drive_auth import OFFLINE, RECONNECT, Connection, DriveError, digest
from desktop.native.storage import Profile


class MockDrive:
    """Record and verify actual REST metadata, multipart and resumable requests."""

    def __init__(self):
        self.files = {}
        self.bodies = {}
        self.calls = []
        self.ids = 0
        self.home = (200, {"id": "home"})
        self.errors = []
        self.on_commit = None
        self.fail_create = False
        self.session = client.UPLOAD + "?uploadType=resumable&upload_id=mock"
        self.access = "synthetic-access"

    def reply(self, status, value=None, location=b""):
        return status, json.dumps(value or {}).encode(), location

    def exchange(self, url, cancel, *, bearer, method, body, headers, timeout):
        assert bearer == self.access
        assert "X-CyrNava-Session" not in headers and timeout <= 30000
        assert method in ("GET", "POST", "PUT", "PATCH") and not cancel.is_set()
        endpoint = urlsplit(url)
        assert endpoint.netloc == "www.googleapis.com"
        self.calls.append((method, endpoint.path))
        if self.errors:
            return self.reply(self.errors.pop(0))
        if method == "GET":
            if endpoint.path.endswith("/generateIds"):
                self.ids += 1
                return self.reply(200, dict(ids=[f"remote_{self.ids}"]))
            if endpoint.path.endswith("/files"):
                query = parse_qs(endpoint.query)["q"][0]
                return self.reply(
                    200,
                    dict(
                        files=[
                            dict(id=k)
                            for k, v in self.files.items()
                            if v["appProperties"]["cyrSet"] in query
                            and (
                                "'root' in parents" not in query
                                or v["parents"] == ["home"]
                            )
                        ]
                    ),
                )
            key = endpoint.path.split("/")[-1]
            if key == "root":
                assert parse_qs(endpoint.query)["fields"] == ["id"]
                return self.reply(*self.home)
            return (
                self.reply(200, self.files[key])
                if key in self.files
                else self.reply(404)
            )
        if self.fail_create:
            return self.reply(503)
        payload = None
        if method == "PUT":
            assert url == self.session
            meta = self.meta
            payload = body
        elif endpoint.path == "/drive/v3/files":
            meta = json.loads(body)
        elif "uploadType=resumable" in url:
            self.meta = json.loads(body)
            return self.reply(200, {}, self.session.encode())
        else:
            assert "uploadType=multipart" in url
            boundary = b"--" + headers["Content-Type"].split("boundary=")[1].encode()
            _, metadata, part, _ = body.split(boundary)
            meta = json.loads(metadata.split(b"\r\n\r\n", 1)[1])
            payload = part.split(b"\r\n\r\n", 1)[1][:-2]
        if method == "PATCH":
            assert endpoint.path.startswith("/upload/drive/v3/files/")
            key = endpoint.path.split("/")[-1]
            assert set(meta) == {"appProperties"} and payload is not None
            entry = self.files[key]
            assert entry["mimeType"] == "text/markdown"
            assert meta["appProperties"]["cyrKey"] == entry["appProperties"]["cyrKey"]
            assert meta["appProperties"]["cyrSet"] == entry["appProperties"]["cyrSet"]
            entry.update(
                meta,
                sha256Checksum=hashlib.sha256(payload).hexdigest(),
                version=str(int(entry["version"]) + 1),
            )
            self.bodies[key] = payload
            if self.on_commit:
                self.on_commit(entry, cancel)
            return self.reply(200, dict(id=key))
        key = meta["id"]
        if key in self.files:
            return self.reply(409)
        if meta["appProperties"]["cyrKey"] == engine.ROOT:
            assert "parents" not in meta and meta["mimeType"] == client.FOLDER
            meta["parents"] = ["home"]
        assert "permissions" not in meta and len(meta["parents"]) == 1
        entry = dict(meta, ownedByMe=True, shared=False, trashed=False, version="1")
        if payload is not None:
            entry["sha256Checksum"] = hashlib.sha256(payload).hexdigest()
            entry["webViewLink"] = "https://drive.google.com/file/d/" + key + "/view"
            self.bodies[key] = payload
        self.files[key] = entry
        if self.on_commit:
            self.on_commit(meta, cancel)
        return self.reply(200, dict(id=key))

    def item(self, key):
        return next(
            item
            for item in self.files.values()
            if item["appProperties"]["cyrKey"] == key
        )


def synthetic_note(parent, title):
    return dict(
        id=str(uuid4()),
        title=title,
        folder_id=parent,
        revision=1,
        created_at="2026-01-01",
        updated_at="2026-01-02",
        format_version=1,
        document_json=[{"type": "paragraph"}],
    )


class ExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(
            patch.dict(os.environ, XDG_STATE_HOME=str(self.root / "state"))
        )
        self.profile = Profile(self.root / "profile")
        self.addCleanup(self.profile.close)
        self.backend = Backend(self.profile)
        self.remote = MockDrive()
        self.enterContext(patch.object(client, "exchange", self.remote.exchange))
        self.enterContext(patch.object(client, "backoff"))
        self.enterContext(patch.object(engine, "backoff"))
        self.c = Connection(self.profile.root)
        self.c.identity = "alex@example.invalid"
        self.c.grant = digest("desktop", "account-A")
        self.c.expiry = time.monotonic() + 3600
        self.c.access = self.remote.access
        self.cancel = threading.Event()
        self.top, self.sub, self.asset = [str(uuid4()) for _ in range(3)]
        self.folders = [
            dict(id=self.top, name="Research", parent_id=None),
            dict(id=self.sub, name="日本語", parent_id=self.top),
        ]
        self.note = synthetic_note(self.sub, "Lab setup")
        self.note["document_json"] = [
            dict(
                type="image",
                props=dict(
                    url="/api/assets/" + self.asset, name="Example", caption="An image"
                ),
            )
        ]
        self.other = synthetic_note(None, "Lab setup")
        self.notes = [self.note, self.other]
        self.pixels = b"\x89PNG\r\n\x1a\nsynthetic"
        self.missing = False
        self.local_patch = patch.object(
            client.SavedWorkspace, "read", side_effect=self.read
        )
        self.local_patch.start()
        self.addCleanup(self.local_patch.stop)

    def read(self, path, cancel):
        client.check(cancel)
        if path == "tree":
            return deepcopy(
                dict(
                    folders=self.folders,
                    notes=[
                        {
                            k: v
                            for k, v in n.items()
                            if k not in ("document_json", "format_version")
                        }
                        for n in self.notes
                    ],
                )
            )
        if path.startswith("notes/"):
            return deepcopy(next(n for n in self.notes if n["id"] == path[6:]))
        self.assertEqual(path, f"assets/{self.asset}?note_id=" + self.note["id"])
        if self.missing:
            raise client.Conflict("Missing screenshot")
        return "image/png", self.pixels

    def exporter(self):
        return engine.Export(self.profile, self.backend, self.c)

    def export(self, scope="workspace", identifier=None, plan=None):
        export = self.exporter()
        preview = plan or export.preview(scope, identifier, self.cancel)
        return export.run(
            preview, self.cancel, lambda message: None, confirm_updates=True
        )

    def state(self):
        state = self.exporter().state
        state.read()
        return state

    def change(self):
        self.export("note", self.other["id"])
        self.remote.calls.clear()
        self.other.update(
            revision=2,
            document_json=[
                dict(
                    type="paragraph",
                    content=[dict(type="text", text="Updated locally", styles={})],
                )
            ],
        )
        return "note:" + self.other["id"]

    def test_update_confirm_same_id_and_repeat(self):
        ref = self.change()
        old = deepcopy(self.remote.item(ref))
        plan = self.exporter().preview("note", self.other["id"], self.cancel)
        self.assertIn("1 to update", plan.describe())
        with self.assertRaisesRegex(DriveError, "Confirm"):
            self.exporter().run(plan, self.cancel, lambda _: None)
        self.assertFalse(self.remote.calls)
        self.assertIn("1 updated", self.export(plan=plan))
        item = self.remote.item(ref)
        for field in (
            "id",
            "name",
            "parents",
            "mimeType",
            "ownedByMe",
            "shared",
            "webViewLink",
        ):
            self.assertEqual(old[field], item[field])
        self.assertIn(b"Updated locally", self.remote.bodies[item["id"]])
        self.assertEqual(item["appProperties"]["cyrRevision"], "2")
        self.assertNotIn("update", self.state().objects[ref])
        self.assertIn("1 unchanged", self.export("note", self.other["id"]))
        self.assertEqual([m for m, _ in self.remote.calls if m != "GET"], ["PATCH"])

    def test_stale_local_update_preview_stops_before_drive(self):
        self.change()
        plan = self.exporter().preview("note", self.other["id"], self.cancel)
        self.other["revision"] += 1
        with self.assertRaisesRegex(client.Conflict, "changed"):
            self.export(plan=plan)
        self.assertFalse(self.remote.calls)

    def test_stale_preview_cannot_repeat_ambiguous_patch(self):
        self.change()
        attempts = []

        def unavailable(url, cancel, **kwargs):
            if kwargs["method"] == "PATCH":
                attempts.append(url)
                return self.remote.reply(503)
            return self.remote.exchange(url, cancel, **kwargs)

        with patch.object(client, "exchange", unavailable):
            for count in (1, 2):
                plan = self.exporter().preview("note", self.other["id"], self.cancel)
                with self.assertRaisesRegex(DriveError, "pending"):
                    self.export(plan=plan)
                self.remote.calls.clear()
                with self.assertRaisesRegex(client.Conflict, "Export state changed"):
                    self.export(plan=plan)
                self.assertFalse(self.remote.calls)
                self.assertEqual(len(attempts), count)

    def test_view_link_required_before_markdown_update(self):
        ref = self.change()
        item = self.remote.item(ref)
        original = item["webViewLink"]
        for link in (
            None,
            original.replace("https:", "http:"),
            original.replace(item["id"], "another-id"),
            original + "?usp=drivesdk&usp=sharing",
            original + "?id=another-id",
            original + "?redirect=https://example.invalid",
            original + "#fragment",
            original.replace("drive.google.com", "drive.google.com.evil.invalid"),
            original.replace("drive.google.com", "user@drive.google.com"),
            "https://docs.google.com/document/d/" + item["id"] + "X/edit",
            "https://docs.google.com/document/d/"
            + item["id"]
            + "/edit?access_token=mock",
            "https://drive.google.com/open?id=" + item["id"] + "&id=other",
            "https://drive.google.com/open?id=other",
        ):
            item["webViewLink"] = link
            with (
                self.subTest(link=link),
                self.assertRaisesRegex(client.Conflict, "webViewLink"),
            ):
                self.export("note", self.other["id"])
            self.assertNotIn("update", self.state().objects[ref])
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_postflight_link_drift_blocks_recovery_without_rewrite(self):
        ref = self.change()
        original = self.remote.item(ref)["webViewLink"]

        def alter(entry, cancel):
            entry["webViewLink"] = "https://docs.google.com/document/d/different/edit"

        self.remote.on_commit = alter
        with self.assertRaisesRegex(client.Conflict, "webViewLink"):
            self.export("note", self.other["id"])
        self.remote.calls.clear()
        item = self.remote.item(ref)
        item.pop("webViewLink")
        with self.assertRaisesRegex(client.Conflict, "webViewLink"):
            self.export("note", self.other["id"])
        record = self.state().objects[ref]
        self.assertEqual(record["revision"], 1)
        self.assertIn("update", record)
        item["webViewLink"] = original
        self.assertIn("1 updated", self.export("note", self.other["id"]))
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_legacy_manifest_binds_valid_links_and_detects_asset_drift(self):
        self.export("note", self.note["id"])
        state = self.state()
        for record in state.objects.values():
            record.pop("view_hash", None)
        state.save()
        self.remote.calls.clear()
        self.assertIn("1 unchanged", self.export("note", self.note["id"]))
        ref = "asset:" + self.asset
        item = self.remote.item(ref)
        self.assertEqual(
            self.state().objects[ref]["view_hash"], engine.digest(item["webViewLink"])
        )
        self.assertNotIn("https://", state.path.read_text())
        item["webViewLink"] += "?usp=drivesdk"
        self.assertIn("1 unchanged", self.export("note", self.note["id"]))
        item["webViewLink"] = (
            "https://docs.google.com/document/d/" + item["id"] + "/edit"
        )
        with self.assertRaisesRegex(client.Conflict, "Screenshot.*webViewLink"):
            self.export("note", self.note["id"])
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_docs_editor_create_and_equivalent_links_preserve_markdown(self):
        def editor(meta, cancel):
            item = self.remote.files[meta["id"]]
            if meta["mimeType"] == "text/markdown":
                item["webViewLink"] = (
                    f"https://docs.google.com/document/d/{meta['id']}/edit?usp=drivesdk&ouid=123&rtpof=true&sd=true"
                )
            elif meta["mimeType"] == "image/png":
                item["webViewLink"] += "?usp=drivesdk"

        self.remote.on_commit = editor
        key = self.note["id"]
        self.assertIn("1 new", self.export("note", key))
        note = self.remote.item("note:" + key)
        image = self.remote.item("asset:" + self.asset)
        original = self.remote.bodies.copy()
        self.assertIn(
            f"https://drive.google.com/file/d/{image['id']}/view)".encode(),
            original[note["id"]],
        )
        self.assertNotIn(b"ouid=", original[note["id"]])
        self.remote.calls.clear()
        for template, asset in (
            (
                "https://docs.google.com/document/u/0/d/{}/edit?tab=t.0&usp=sharing",
                "https://drive.google.com/file/d/{}/view?usp=drive_link",
            ),
            (
                "https://drive.google.com/open?usp=drive_web&id={}",
                "https://drive.google.com/file/u/1/d/{}/view?usp=sharing",
            ),
            (
                "https://drive.google.com/file/d/{}/view",
                "https://drive.google.com/open?id={}",
            ),
        ):
            note["webViewLink"] = template.format(note["id"])
            image["webViewLink"] = asset.format(image["id"])
            self.assertIn("1 unchanged", self.export("note", key))
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))
        self.assertEqual(self.remote.bodies, original)

    def test_editor_link_after_interrupted_create_and_remote_edit(self):
        key = self.other["id"]

        def unverified(meta, cancel):
            if meta["mimeType"] == "text/markdown":
                self.remote.files[meta["id"]]["webViewLink"] = (
                    "https://drive.google.com/file/d/other/view"
                )

        self.remote.on_commit = unverified
        with self.assertRaisesRegex(client.Conflict, "post-create.*webViewLink"):
            self.export("note", key)
        item = self.remote.item("note:" + key)
        self.assertFalse(self.state().last)
        self.remote.calls.clear()
        item["webViewLink"] = (
            f"https://docs.google.com/document/d/{item['id']}/edit?usp=drivesdk"
        )
        old = item["sha256Checksum"]
        item["sha256Checksum"] = "a" * 64
        with self.assertRaisesRegex(client.Conflict, "resume.*sha256Checksum"):
            self.export("note", key)
        self.assertFalse(self.state().last)
        self.assertEqual(item["sha256Checksum"], "a" * 64)
        item["sha256Checksum"] = old
        self.assertIn("1 unchanged", self.export("note", key))
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))
        self.assertEqual(len(self.remote.bodies), 1)

    def test_editor_link_equivalent_after_accepted_update(self):
        ref = self.change()

        def editor(entry, cancel):
            entry["webViewLink"] = (
                f"https://docs.google.com/document/d/{entry['id']}/edit?usp=drivesdk"
            )

        self.remote.on_commit = editor
        self.assertIn("1 updated", self.export("note", self.other["id"]))
        self.assertEqual([m for m, _ in self.remote.calls if m != "GET"], ["PATCH"])
        self.assertNotIn("update", self.state().objects[ref])

    def test_previous_pins_preserve_exact_screenshot_spelling(self):
        record = dict(id="remote_1", version="2")
        base = "https://drive.google.com/file/d/remote_1/view"
        for suffix in ("?usp=drivesdk", "?usp=drive_link", ""):
            record["view_hash"] = engine.digest(base + suffix)
            self.assertEqual(
                engine.published_view(record, base + "?usp=sharing"), base + suffix
            )
        record["view_hash"] = engine.digest(
            "https://drive.google.com/file/d/other/view"
        )
        self.assertIsNone(engine.published_view(record, base))

    def test_update_dialog_decline(self):
        self.change()
        d = self.dialog()
        d.scopes["note"].click()
        self.wait(d)
        d.items.setCurrentIndex(d.items.findData(self.other["id"]))
        d.preview_button.click()
        self.wait(d)
        with patch.object(d, "ask", return_value=False) as prompt:
            d.run_button.click()
            self.wait(d)
        self.assertIn("1 to update", prompt.call_args.args[1])
        self.assertIn("simultaneous edit", prompt.call_args.args[1])
        self.assertFalse(self.remote.calls)

    def test_invalidated_preview_during_confirmation_cannot_start(self):
        self.change()
        dialog = self.dialog()
        dialog.scopes["workspace"].click()
        dialog.preview_button.click()
        self.wait(dialog)
        self.assertTrue(dialog.plan.updates)

        def invalidate(*args):
            dialog.clear_preview()
            return True

        with patch.object(dialog, "ask", side_effect=invalidate):
            dialog.run_button.click()
        self.assertFalse(dialog.job)
        self.assertFalse(self.remote.calls)

    def test_last_preflight_blocks_changed_object(self):
        ref = self.change()
        original = client.Drive.update_markdown
        target = self.remote.item(ref)
        previous = deepcopy(target)
        for field, value in (
            ("shared", True),
            ("ownedByMe", False),
            ("parents", ["moved"]),
            ("sha256Checksum", "b" * 64),
            ("name", "remote"),
            ("trashed", True),
            ("appProperties", {}),
            ("mimeType", "text/plain"),
        ):

            def change(drive, *args):
                target[field] = value
                return original(drive, *args)

            with (
                self.subTest(field=field),
                patch.object(client.Drive, "update_markdown", change),
                self.assertRaises(client.Conflict),
            ):
                self.export("note", self.other["id"])
            self.assertEqual(target[field], value)
            target.update(previous)
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))
        self.assertNotIn("update", self.state().objects[ref])

    def test_update_before_acceptance_retry_and_third_checksum(self):
        ref = self.change()
        old = deepcopy(self.remote.item(ref))
        calls = []

        def interrupt(url, cancel, **kwargs):
            if kwargs["method"] == "PATCH":
                record = self.state().objects[ref]
                self.assertEqual(record["sha256"], record["update"]["previous"])
                self.assertNotEqual(record["sha256"], record["update"]["sha256"])
                calls.append(url)
                return self.remote.reply(503)
            return self.remote.exchange(url, cancel, **kwargs)

        with (
            patch.object(client, "exchange", interrupt),
            self.assertRaisesRegex(DriveError, "pending"),
        ):
            self.export("note", self.other["id"])
        self.assertEqual(len(calls), 1)
        item = self.remote.item(ref)
        self.assertEqual(item, old)
        item["sha256Checksum"] = "b" * 64
        with self.assertRaisesRegex(client.Conflict, "1 conflicts"):
            self.export("note", self.other["id"])
        self.assertIn("update", self.state().objects[ref])
        item.update(old)
        item["shared"] = True
        with self.assertRaisesRegex(client.Conflict, "privacy"):
            self.export("note", self.other["id"])
        item.update(old)
        self.assertIn("1 updated", self.export("note", self.other["id"]))
        self.assertEqual(sum(m == "PATCH" for m, _ in self.remote.calls), 1)

    def test_lost_update_response_reconciled_without_write(self):
        ref = self.change()

        def lose(url, cancel, **kwargs):
            result = self.remote.exchange(url, cancel, **kwargs)
            if kwargs["method"] == "PATCH":
                raise DriveError(client.OFFLINE)
            return result

        with (
            patch.object(client, "exchange", lose),
            self.assertRaisesRegex(DriveError, "pending"),
        ):
            self.export("note", self.other["id"])
        state = self.state()
        self.assertEqual(state.objects[ref]["revision"], 1)
        self.assertIn("update", state.objects[ref])
        self.assertIn(ref, state.pending)
        self.remote.calls.clear()
        self.assertIn("1 updated", self.export("note", self.other["id"]))
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))
        self.assertEqual(self.state().objects[ref]["revision"], 2)
        self.assertFalse(self.state().pending)

    def test_cancel_after_update_and_newer_local_revision(self):
        ref = self.change()
        self.remote.on_commit = lambda entry, cancel: cancel.set()
        with self.assertRaisesRegex(DriveError, "cancelled"):
            self.export("note", self.other["id"])
        self.cancel.clear()
        self.remote.on_commit = None
        self.other["revision"] = 3
        self.remote.calls.clear()
        with self.assertRaisesRegex(client.Conflict, "pending"):
            self.export("note", self.other["id"])
        self.assertEqual(self.state().objects[ref]["revision"], 2)
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))
        self.assertIn("1 updated", self.export("note", self.other["id"]))

    def test_update_postflight_mismatch_and_missing_checksum(self):
        ref = self.change()

        def alter(entry, cancel):
            entry.pop("sha256Checksum")

        self.remote.on_commit = alter
        with self.assertRaisesRegex(client.Conflict, "pending"):
            self.export("note", self.other["id"])
        record = self.state().objects[ref]
        self.assertEqual(record["revision"], 1)
        item = self.remote.item(ref)
        self.remote.calls.clear()
        item["sha256Checksum"] = record["update"]["sha256"]
        for field, value in (
            ("ownedByMe", False),
            ("parents", ["elsewhere"]),
            ("shared", True),
            ("appProperties", {}),
            ("sha256Checksum", "c" * 64),
        ):
            old = item[field]
            item[field] = value
            with self.subTest(field=field), self.assertRaises(client.Conflict):
                self.export("note", self.other["id"])
            item[field] = old
            self.assertEqual(self.state().objects[ref]["revision"], 1)
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_update_pin_interruption(self):
        ref = self.change()
        pin = self.state().pin
        original = engine.atomic

        def fail(path, value):
            if path == pin:
                raise OSError
            original(path, value)

        with patch.object(engine, "atomic", fail), self.assertRaises(OSError):
            self.export("note", self.other["id"])
        self.remote.calls.clear()
        self.assertEqual(self.state().objects[ref]["revision"], 2)
        self.assertIn("1 unchanged", self.export("note", self.other["id"]))
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_screenshot_add_remove_preserves_existing(self):
        self.export("note", self.note["id"])
        ref = "note:" + self.note["id"]
        old = deepcopy(self.remote.item("asset:" + self.asset))
        note_id = self.remote.item(ref)["id"]
        second = str(uuid4())
        image = deepcopy(self.note["document_json"][0])
        image["props"]["url"] = "/api/assets/" + second
        self.note["document_json"].append(image)
        self.note["revision"] += 1

        def images(path, cancel):
            if path.startswith("assets/" + second):
                return "image/png", self.pixels + b"extra"
            return self.read(path, cancel)

        with patch.object(client.SavedWorkspace, "read", side_effect=images):
            self.assertIn("1 updated", self.export("note", self.note["id"]))
            added = deepcopy(self.remote.item("asset:" + second))
            for obj in (old, added):
                self.assertIn(obj["webViewLink"].encode(), self.remote.bodies[note_id])
            self.note["document_json"].pop()
            self.note["revision"] += 1
            self.assertIn("1 updated", self.export("note", self.note["id"]))
            self.assertEqual(self.remote.item("asset:" + second), added)
            self.assertEqual(self.remote.item("asset:" + self.asset), old)
            self.assertNotIn(added["webViewLink"].encode(), self.remote.bodies[note_id])
            self.assertIn(old["webViewLink"].encode(), self.remote.bodies[note_id])

    def test_rename_and_move_reported(self):
        self.export()
        self.remote.calls.clear()
        for field, value in (("title", "New name"), ("folder_id", self.top)):
            old = self.other[field]
            self.other.update(revision=2)
            self.other[field] = value
            with self.assertRaisesRegex(client.Conflict, "Rename or move"):
                self.export("note", self.other["id"])
            self.other[field] = old
        self.folders[0]["name"] = "Renamed"
        with self.assertRaisesRegex(client.Conflict, "Rename or move"):
            self.export("note", self.note["id"])
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_ambiguous_gui_retry_is_preview_only(self):
        ref = self.change()
        d = self.dialog()
        d.scopes["note"].click()
        self.wait(d)
        d.items.setCurrentIndex(d.items.findData(self.other["id"]))
        d.preview_button.click()
        self.wait(d)
        calls = []

        def no_reply(url, cancel, **kwargs):
            if kwargs["method"] == "PATCH":
                calls.append(url)
                return self.remote.reply(429)
            return self.remote.exchange(url, cancel, **kwargs)

        with (
            patch.object(client, "exchange", no_reply),
            patch.object(d, "ask", return_value=True),
        ):
            d.run_button.click()
            self.wait(d)
            self.assertIsNone(d.plan)
            self.assertFalse(d.run_button.isEnabled())
            self.assertTrue(d.retry_button.isEnabled())
            d.retry_button.click()
            self.wait(d)
            self.assertIn("interrupted", d.preview_text.text())
        reopened = self.dialog()
        self.assertIn("Interrupted export", reopened.export_status.text())
        self.assertFalse(reopened.run_button.isEnabled())
        with patch.object(d, "ask", return_value=False):
            d.run_button.click()
            self.wait(d)
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.state().objects[ref]["revision"], 1)

    def test_local_edit_during_update_remains_pending(self):
        ref = self.change()
        self.remote.on_commit = lambda item, cancel: self.other.update(revision=3)
        with self.assertRaisesRegex(client.Conflict, "changed"):
            self.export("note", self.other["id"])
        self.assertIn(ref, self.state().pending)
        self.assertEqual(self.state().objects[ref]["revision"], 2)
        self.assertEqual(sum(m == "PATCH" for m, _ in self.remote.calls), 1)

    def test_identity_changed_before_update_cancels(self):
        self.change()
        plan = self.exporter().preview("note", self.other["id"], self.cancel)
        self.c.grant = digest("other")
        with self.assertRaisesRegex(DriveError, "Account"):
            self.export(plan=plan)
        self.assertFalse(self.remote.calls)

    def test_postflight_ancestor_change_never_confirms(self):
        ref = self.change()

        def moved(entry, cancel):
            self.remote.item(engine.ROOT)["shared"] = True

        self.remote.on_commit = moved
        with self.assertRaisesRegex(client.Conflict, "privacy"):
            self.export("note", self.other["id"])
        self.assertIn("update", self.state().objects[ref])
        self.assertEqual(self.state().objects[ref]["revision"], 1)

    def test_workspace_hierarchy_markdown_repeat_and_state(self):
        self.assertIn("2 new", self.export())
        r = self.remote
        self.assertEqual(len(r.files), 8)
        folder = r.item("folder:" + self.sub)
        self.assertEqual(folder["parents"], [r.item("folder:" + self.top)["id"]])
        note = r.item("note:" + self.note["id"])
        self.assertEqual(note["parents"], [folder["id"]])
        image = r.item("asset:" + self.asset)
        body = r.bodies[note["id"]].decode()
        self.assertIn("Research / 日本語", body)
        self.assertIn(image["webViewLink"], body)
        self.assertIn(
            f"_assets/{self.note['id'].replace('-', '')}/{image['name']}", body
        )
        self.assertEqual(r.bodies[image["id"]], self.pixels)
        self.assertNotIn("/api/", body)
        before = deepcopy(r.files)
        r.calls.clear()
        self.assertIn("2 unchanged", self.export())
        self.assertTrue(all(m == "GET" for m, _ in r.calls))
        self.assertEqual(before, r.files)
        state = self.state()
        self.assertTrue(state.last)
        self.assertEqual(state.path.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(self.c.access, state.path.read_text())
        self.assertNotIn("Lab setup", state.path.read_text())
        self.assertNotIn(self.backend.token, str(r.files))

    def test_folder_then_note_and_deletion(self):
        self.export("folder", self.top)
        self.assertEqual(len(self.remote.files), 7)
        self.export("note", self.other["id"])
        self.notes.remove(self.other)
        self.export()
        self.assertEqual(len(self.remote.files), 8)
        self.assertTrue(self.state().objects["note:" + self.other["id"]]["stale"])

    def test_changed_renamed_moved_and_remote_edits(self):
        self.export()
        before = deepcopy(self.remote.files)
        self.other.update(revision=2, title="Changed", folder_id=self.top)
        self.folders[1]["name"] = "Moved"
        self.folders[1]["parent_id"] = None
        with self.assertRaisesRegex(client.Conflict, "preserved"):
            self.export()
        self.assertEqual(before, self.remote.files)
        self.other.update(revision=1, title="Lab setup", folder_id=None)
        item = self.remote.item("note:" + self.other["id"])
        item.update(
            version="2", sha256Checksum=hashlib.sha256(b"remote edit").hexdigest()
        )
        with self.assertRaisesRegex(client.Conflict, "preserved"):
            self.export("note", self.other["id"])
        del self.remote.files[item["id"]]
        with self.assertRaises(client.Conflict):
            self.export("note", self.other["id"])
        self.assertEqual(len(self.remote.files), 7)

    def test_shared_destination_and_foreign_marker(self):
        self.export("note", self.other["id"])
        root = self.remote.item(engine.ROOT)
        root["shared"] = True
        with self.assertRaises(client.Conflict):
            self.export()
        root["shared"] = False
        root["appProperties"]["cyrSet"] = "foreign"
        with self.assertRaises(client.Conflict):
            self.export()
        self.assertEqual(len(self.remote.files), 2)

    def test_root_id_only_and_default_parent(self):
        self.assertIn("2 new", self.export())
        root = self.remote.item(engine.ROOT)
        self.assertEqual(root["parents"], ["home"])
        self.assertEqual(self.state().objects[engine.ROOT]["parent"], "home")
        self.remote.home = (404, {})
        self.assertIn("2 unchanged", self.export())
        self.assertEqual(self.remote.ids, 8)

    def test_unreadable_root_confirm_alias_and_recover_after_visibility_change(self):
        self.remote.home = (404, {"error": {"message": "private-provider-detail"}})
        progress = []
        export = self.exporter()
        plan = export.preview("workspace", None, self.cancel)
        result = export.run(plan, self.cancel, progress.append)
        self.assertIn("Private destination verified in My Drive", result)
        self.assertNotIn("404", result + "".join(progress))
        self.assertNotIn("private-provider-detail", result)
        before = deepcopy(self.remote.files)
        self.assertIn("2 unchanged", self.export())
        self.remote.home = (200, {"id": "home"})
        self.assertIn("2 unchanged", self.export())
        self.state().path.unlink()
        self.exporter().recover(self.cancel)
        self.assertIn("2 unchanged", self.export())
        self.assertEqual(self.remote.files, before)

    def test_missing_root_id_is_not_proof_of_placement(self):
        self.remote.home = (200, {})

        def move(meta, cancel):
            self.remote.item(engine.ROOT)["parents"] = ["elsewhere"]

        self.remote.on_commit = move
        with self.assertRaisesRegex(
            client.Conflict, "ID missing.*directly under My Drive"
        ):
            self.export()
        self.assertFalse(self.remote.bodies)
        self.assertEqual(len(self.remote.files), 1)
        self.assertFalse(self.state().objects[engine.ROOT]["version"])

    def test_invalid_root_and_authorization_errors_are_redacted(self):
        self.remote.home = (200, {"id": "bad/identifier"})
        with self.assertRaisesRegex(DriveError, "root ID unexpected"):
            self.export()
        self.remote.home = (
            403,
            {
                "error": {
                    "errors": [{"reason": "insufficientPermissions"}],
                    "message": "private-provider-detail",
                }
            },
        )
        with self.assertRaisesRegex(
            DriveError, "root lookup failed.*Insufficient Drive authorization"
        ) as caught:
            self.export()
        self.assertNotIn("private-provider-detail", str(caught.exception))
        self.assertFalse(self.remote.files)
        self.assertFalse(self.state().path.exists())

    def test_unverified_app_destination_never_receives_content(self):
        self.remote.home = (404, {})
        self.remote.on_commit = lambda meta, cancel: self.remote.item(
            engine.ROOT
        ).update(shared=True)
        with self.assertRaisesRegex(
            client.Conflict, "Destination verification.*privacy"
        ):
            self.export()
        root = self.remote.item(engine.ROOT)
        root["shared"] = False
        for field in ("shared", "ownedByMe", "trashed", "parents", "version"):
            value = root.pop(field)
            with (
                self.subTest(field=field),
                self.assertRaisesRegex(client.Conflict, "Destination verification"),
            ):
                self.export()
            root[field] = value
        root["ownedByMe"] = False
        with self.assertRaisesRegex(client.Conflict, "ownership"):
            self.export()
        self.assertEqual(self.remote.ids, 1)
        self.assertFalse(self.remote.bodies)

    def test_alias_reservation_after_interrupted_create(self):
        self.remote.home = (404, {})
        self.remote.on_commit = lambda meta, cancel: cancel.set()
        with self.assertRaisesRegex(DriveError, "cancelled"):
            self.export()
        reserved = self.state().destination
        self.assertFalse(self.state().objects[engine.ROOT]["version"])
        self.remote.on_commit = None
        self.cancel.clear()
        self.remote.home = (200, {"id": "home"})
        self.assertIn("2 new", self.export())
        self.assertEqual(self.state().destination, reserved)
        self.assertEqual(self.remote.ids, 8)

    def test_creation_and_upload_stage_diagnostics(self):
        original = self.remote.exchange

        def refused(url, *args, **kwargs):
            if kwargs["method"] == "POST":
                return self.remote.reply(
                    403, {"error": {"message": "private-provider-detail"}}
                )
            return original(url, *args, **kwargs)

        with patch.object(client, "exchange", refused):
            with self.assertRaisesRegex(
                DriveError, "Destination creation failed.*403"
            ) as caught:
                self.export()
        self.assertNotIn("private-provider-detail", str(caught.exception))
        self.assertFalse(self.remote.files)
        self.remote.on_commit = lambda meta, cancel: setattr(
            self.remote, "fail_create", True
        )
        with self.assertRaisesRegex(DriveError, "File upload.*unconfirmed"):
            self.export("note", self.other["id"])
        self.assertEqual(len(self.remote.files), 1)
        self.assertFalse(self.remote.bodies)

    def test_concrete_root_must_match_and_children_stay_private(self):
        self.export()
        root = self.remote.item(engine.ROOT)
        root["parents"] = ["unexpected"]
        with self.assertRaisesRegex(client.Conflict, "directly under My Drive"):
            self.export()
        root["parents"] = ["home"]
        del self.remote.item("note:" + self.other["id"])["shared"]
        with self.assertRaisesRegex(client.Conflict, "privacy unverified"):
            self.export()
        self.assertEqual(self.remote.ids, 8)

    def test_alias_inventory_must_be_conclusive(self):
        self.remote.home = (404, {})
        original = self.remote.exchange

        def incomplete(url, *args, **kwargs):
            query = parse_qs(urlsplit(url).query).get("q", [""])[0]
            if "'root' in parents" in query:
                self.assertIn(self.exporter().state.partition, query)
                return self.remote.reply(200, dict(incompleteSearch=True, files=[]))
            return original(url, *args, **kwargs)

        with (
            patch.object(client, "exchange", incomplete),
            self.assertRaisesRegex(DriveError, "404.*Incomplete Drive inventory"),
        ):
            self.export()
        self.assertFalse(self.remote.bodies)
        self.assertEqual(self.remote.ids, 1)
        self.assertIn("2 new", self.export())
        self.assertEqual(self.remote.ids, 8)

    def test_live_partial_six_folders_two_pngs_one_reservation(self):
        self.remote.home = (404, {})
        parent, second = str(uuid4()), str(uuid4())
        self.folders.append(dict(id=parent, name="Week 01", parent_id=self.sub))
        self.note.update(folder_id=parent, revision=2)
        image = deepcopy(self.note["document_json"][0])
        image["props"]["url"] = "/api/assets/" + second
        self.note["document_json"].append(image)
        original = client.Drive.create

        def interrupt(drive, meta, body, guard):
            if meta["mimeType"] == "text/markdown":
                raise DriveError("Synthetic interruption")
            return original(drive, meta, body, guard)

        def read(path, cancel):
            if path == f"assets/{second}?note_id=" + self.note["id"]:
                return "image/png", self.pixels + b"two"
            return self.read(path, cancel)

        with patch.object(client.SavedWorkspace, "read", side_effect=read):
            plan = self.exporter().preview("note", self.note["id"], self.cancel)
            with (
                patch.object(client.Drive, "create", interrupt),
                self.assertRaisesRegex(DriveError, "Synthetic interruption"),
            ):
                self.export(plan=plan)
            with self.assertRaisesRegex(client.Conflict, "Export state changed"):
                self.export(plan=plan)
            state = self.state()
            original_ids = {k: r["id"] for k, r in state.objects.items()}
            self.assertEqual(len(original_ids), 9)
            reserved = original_ids["note:" + self.note["id"]]
            self.assertNotIn(reserved, self.remote.files)
            pin = state.pin.read_bytes()
            self.assertEqual(len(self.remote.files), 8)
            for item in self.remote.files.values():
                item["version"] = "2"
            self.remote.calls.clear()
            # A single changed screenshot must still prevent the Markdown POST.
            png = self.remote.item("asset:" + second)
            checksum = png.pop("sha256Checksum")
            with self.assertRaisesRegex(
                client.Conflict, "Screenshot.*sha256Checksum unavailable"
            ):
                self.export("note", self.note["id"])
            png["sha256Checksum"] = hashlib.sha256(b"changed").hexdigest()
            with self.assertRaisesRegex(
                client.Conflict, "Screenshot.*sha256Checksum mismatch"
            ):
                self.export("note", self.note["id"])
            self.assertFalse(self.state().objects["note:" + self.note["id"]]["version"])
            self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))
            png["sha256Checksum"] = checksum
            self.assertIn("1 new", self.export("note", self.note["id"]))
            self.assertEqual([m for m, _ in self.remote.calls if m != "GET"], ["POST"])
            self.assertIn(reserved, self.remote.bodies)
            self.assertEqual(self.remote.ids, 9)
            self.assertEqual(self.state().pin.read_bytes(), pin)
            self.assertEqual(
                original_ids, {k: r["id"] for k, r in self.state().objects.items()}
            )
            self.assertEqual(
                sum(r["version"] == "2" for r in self.state().objects.values()), 8
            )
            self.remote.calls.clear()
            for item in self.remote.files.values():
                item["version"] = "11"
            for _ in range(2):
                self.assertIn(
                    "0 new · 1 unchanged", self.export("note", self.note["id"])
                )
            self.assertTrue(
                all(r["version"] == "11" for r in self.state().objects.values())
            )
            self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_version_increase_during_upload_rechecks_ancestry_and_png(self):
        def advance(meta, cancel):
            if meta["mimeType"] == "image/png":
                for item in self.remote.files.values():
                    item["version"] = "7"

        self.remote.on_commit = advance
        self.assertIn("1 new", self.export("note", self.note["id"]))
        self.assertIn("1 unchanged", self.export("note", self.note["id"]))
        self.assertEqual(self.state().objects[engine.ROOT]["version"], "7")

    def test_increased_versions_never_authorize_drift(self):
        self.export()
        self.remote.calls.clear()
        for key in (
            engine.ROOT,
            "folder:" + self.top,
            "asset:" + self.asset,
            "note:" + self.note["id"],
        ):
            item = self.remote.item(key)
            original = deepcopy(item)
            changes = [
                dict(shared=True),
                dict(ownedByMe=False),
                dict(trashed=True),
                dict(parents=["elsewhere"]),
                dict(id="different"),
                dict(name="edited"),
                dict(mimeType="text/plain"),
                dict(appProperties={**item["appProperties"], "extra": "changed"}),
                dict(appProperties={**item["appProperties"], "cyrHash": "wrong"}),
            ]
            if "sha256Checksum" in item:
                changes.extend([dict(sha256Checksum="a" * 64), dict(sha256Checksum="")])
            for change in changes:
                with self.subTest(
                    kind=engine.object_type(key), field=next(iter(change))
                ):
                    item.update(version="5", **change)
                    before = deepcopy(item)
                    with self.assertRaises(client.Conflict):
                        self.export("note", self.note["id"])
                    self.assertEqual(item, before)
                    self.assertEqual(self.state().objects[key]["version"], "1")
                    item.clear()
                    item.update(deepcopy(original))
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_invalid_or_decreasing_version_never_reconciles(self):
        self.export()
        item = self.remote.item("asset:" + self.asset)
        item["version"] = "15"
        self.assertIn("2 unchanged", self.export())
        self.remote.calls.clear()
        for version in ("14", "01", 16, "0", "-1", "9.0", str(2**63), None):
            item["version"] = version
            with (
                self.subTest(version=version),
                self.assertRaisesRegex(client.Conflict, "version"),
            ):
                self.export()
            self.assertEqual(
                self.state().objects["asset:" + self.asset]["version"], "15"
            )
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_delayed_checksum_readback_never_reposts(self):
        original = self.remote.exchange
        missed = []

        def delayed(url, *args, **kwargs):
            response = original(url, *args, **kwargs)
            item = json.loads(response[1])
            if item.get("mimeType") == "text/markdown":
                if len(missed) < 2:
                    missed.append(True)
                    item.pop("sha256Checksum")
                else:
                    item["sha256Checksum"] = item["sha256Checksum"].upper()
                return self.remote.reply(200, item)
            return response

        with patch.object(client, "exchange", delayed):
            self.assertIn("1 new", self.export("note", self.other["id"]))
        self.assertEqual(len(missed), 2)
        self.assertEqual(sum(m == "POST" for m, _ in self.remote.calls), 2)
        self.assertIn("1 unchanged", self.export("note", self.other["id"]))

    def test_partial_remote_markdown_recovers_with_read_only_retry(self):
        def incomplete(meta, cancel):
            if meta.get("mimeType") == "text/markdown":
                self.remote.item("note:" + self.note["id"]).pop("sha256Checksum")

        self.remote.on_commit = incomplete
        with self.assertRaisesRegex(
            client.Conflict, "Markdown.*post-create.*sha256Checksum unavailable"
        ):
            self.export("note", self.note["id"])
        record = self.state().objects["note:" + self.note["id"]]
        self.assertFalse(record["version"])
        self.assertFalse(self.state().last)
        self.remote.calls.clear()
        item = self.remote.files[record["id"]]
        item["sha256Checksum"] = "a" * 64
        with self.assertRaisesRegex(
            client.Conflict, "Markdown.*resume.*sha256Checksum mismatch"
        ):
            self.export("note", self.note["id"])
        item["sha256Checksum"] = hashlib.sha256(
            self.remote.bodies[item["id"]]
        ).hexdigest()
        self.assertIn("1 unchanged", self.export("note", self.note["id"]))
        self.assertTrue(self.state().last)
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_field_specific_drift_is_redacted(self):
        self.export()
        item = self.remote.item("asset:" + self.asset)
        self.remote.calls.clear()
        for field in (
            "parents",
            "mimeType",
            "name",
            "sha256Checksum",
            "version",
            "cyrKey",
            "cyrHash",
            "cyrSet",
            "cyrRevision",
        ):
            target = item["appProperties"] if field.startswith("cyr") else item
            old = target[field]
            target[field] = (
                ["private-marker"] if field == "parents" else "private-marker"
            )
            with self.subTest(field=field), self.assertRaises(client.Conflict) as err:
                self.export("note", self.note["id"])
            report = str(err.exception)
            self.assertIn("Screenshot", report)
            self.assertIn(field, report)
            self.assertNotIn("private-marker", report)
            self.assertNotIn(item["id"], report)
            target[field] = old
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_post_create_visibility_delay_only_gets(self):
        original = self.remote.exchange

        def delayed(url, *args, **kwargs):
            if any(urlsplit(url).path.endswith("/" + i) for i in self.remote.files):
                return self.remote.reply(404)
            return original(url, *args, **kwargs)

        with (
            patch.object(client, "exchange", delayed),
            self.assertRaisesRegex(DriveError, "unconfirmed"),
        ):
            self.export()
        self.assertEqual(sum(m == "POST" for m, _ in self.remote.calls), 1)
        reserved = self.state().destination
        self.export()
        self.assertEqual(self.state().destination, reserved)
        self.assertEqual(self.remote.ids, 8)

    def test_missing_image(self):
        self.missing = True
        with self.assertRaisesRegex(client.Conflict, "screenshot"):
            self.export()
        self.assertNotIn("note:" + self.note["id"], self.state().objects)

    def test_cancellation_and_ambiguous_create(self):
        def interrupt(meta, cancel):
            cancel.set()

        self.remote.on_commit = interrupt
        with self.assertRaisesRegex(DriveError, "cancelled"):
            self.export()
        self.assertFalse(self.state().objects[engine.ROOT]["version"])
        self.cancel.clear()
        self.remote.on_commit = lambda *_: (_ for _ in ()).throw(DriveError(OFFLINE))
        self.export()
        self.assertEqual(len(self.remote.files), 8)
        self.assertEqual(self.remote.ids, 8)

    def reserve_note(self):
        key = "note:" + self.other["id"]
        original = self.remote.exchange

        def interrupt(url, *args, **kwargs):
            if "uploadType=multipart" in url:
                return self.remote.reply(503)
            return original(url, *args, **kwargs)

        with patch.object(client, "exchange", interrupt):
            with self.assertRaisesRegex(DriveError, "interrupted"):
                self.export("note", self.other["id"])
        record = self.state().objects[key]
        self.assertFalse(record["version"])
        self.assertNotIn(record["id"], self.remote.files)
        self.other.update(revision=2, title="Revised note")
        return key, record["id"]

    def test_interrupted_changed_note_reuses_id(self):
        key, reserved = self.reserve_note()
        self.assertIn("1 new", self.export("note", self.other["id"]))
        self.assertEqual(self.state().objects[key]["id"], reserved)
        self.assertEqual(self.state().objects[key]["revision"], 2)
        self.assertIn(b"Revised note", self.remote.bodies[reserved])
        self.assertIn("1 unchanged", self.export("note", self.other["id"]))
        self.assertEqual(self.remote.ids, 2)
        self.assertFalse(self.state().pending)

    def test_delayed_original_commit_survives_changed_save(self):
        def interrupt(meta, cancel):
            if meta["mimeType"] == "text/markdown":
                cancel.set()

        self.remote.on_commit = interrupt
        with self.assertRaisesRegex(DriveError, "cancelled"):
            self.export("note", self.other["id"])
        self.cancel.clear()
        self.remote.on_commit = None
        self.other.update(revision=2, title="Later revision")
        key = "note:" + self.other["id"]
        reserved = self.state().objects[key]["id"]
        before = deepcopy(self.remote.files)
        self.remote.calls.clear()
        with self.assertRaisesRegex(client.Conflict, "Local update pending"):
            self.export("note", self.other["id"])
        self.assertEqual(self.remote.files, before)
        self.assertTrue(self.state().objects[key]["version"])
        self.assertEqual(self.state().objects[key]["id"], reserved)
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_delayed_retry_and_pin_interruption(self):
        key, reserved = self.reserve_note()
        self.remote.on_commit = lambda _, cancel: cancel.set()
        with self.assertRaisesRegex(DriveError, "cancelled"):
            self.export("note", self.other["id"])
        self.cancel.clear()
        self.remote.on_commit = None
        self.other.update(revision=3, title="Even later")
        pin = self.state().pin
        original = engine.atomic

        def fail_pin(path, value):
            if path == pin:
                raise OSError
            original(path, value)

        with patch.object(engine, "atomic", fail_pin):
            with self.assertRaises(OSError):
                self.export("note", self.other["id"])
        with self.assertRaisesRegex(client.Conflict, "Local update pending"):
            self.export("note", self.other["id"])
        self.assertEqual(self.state().objects[key]["revision"], 2)
        self.assertEqual(self.state().objects[key]["id"], reserved)
        self.assertEqual(self.remote.ids, 2)

    def test_ambiguous_reservation_does_not_allocate_again(self):
        key, reserved = self.reserve_note()
        self.remote.errors = [503] * 3
        with self.assertRaisesRegex(DriveError, "connection"):
            self.export("note", self.other["id"])
        original = self.remote.exchange

        def collision(url, *args, **kwargs):
            if "uploadType=multipart" in url:
                return self.remote.reply(409)
            return original(url, *args, **kwargs)

        with patch.object(client, "exchange", collision):
            with self.assertRaisesRegex(DriveError, "unconfirmed"):
                self.export("note", self.other["id"])
        self.assertEqual(self.state().objects[key]["id"], reserved)
        self.assertFalse(self.state().objects[key]["version"])
        self.assertEqual(self.remote.ids, 2)
        self.assertNotIn(reserved, self.remote.files)

    def test_conflict_precedence_and_missing_confirmed_id(self):
        self.export("note", self.other["id"])
        item = self.remote.item("note:" + self.other["id"])
        self.other["revision"] = 2
        self.remote.calls.clear()
        item.update(
            version="9", sha256Checksum=hashlib.sha256(b"remote edit").hexdigest()
        )
        with self.assertRaisesRegex(client.Conflict, "Remote change"):
            self.export("note", self.other["id"])
        del self.remote.files[item["id"]]
        with self.assertRaisesRegex(client.Conflict, "missing or inaccessible"):
            self.export("note", self.other["id"])
        self.assertTrue(all(m == "GET" for m, _ in self.remote.calls))

    def test_status_screens_and_safe_retry(self):
        key, reserved = self.reserve_note()
        d = self.dialog()

        def capture(name):
            self.app.processEvents()
            output = os.getenv("CYRNAVA_QT_TEST_IMAGES")
            if output:
                self.assertTrue(d.grab().save(str(Path(output) / (name + ".png"))))

        def attempt():
            d.preview_button.click()
            self.wait(d)
            d.run_button.click()
            self.wait(d)

        self.assertIn("Interrupted", d.export_status.text())
        capture("interrupted")
        d.scopes["note"].click()
        self.wait(d)
        d.items.setCurrentIndex(d.items.findData(self.other["id"]))
        with patch.object(d, "ask", return_value=True):
            attempt()
            self.assertIn("complete", d.export_status.text())
            self.other["revision"] = 3
            attempt()
            self.assertIn("1 updated", d.export_status.text())
            capture("updated")
            self.remote.files[reserved].update(version="10", name="Renamed remotely")
            attempt()
            self.assertIn("Remote change", d.export_status.text())
            capture("remote-change")
            del self.remote.files[reserved]
            attempt()
            self.assertIn("missing or inaccessible", d.export_status.text())
            capture("missing-object")
            self.remote.errors = [503] * 3
            attempt()
            self.assertIn("connection failed", d.export_status.text())
            capture("offline")
            self.remote.errors = [401, 401]
            with patch.object(self.c, "refresh"):
                attempt()
            self.assertIn("revoked", d.export_status.text())
            capture("auth-failure")
        self.assertEqual(self.remote.ids, 2)

    def test_retry_exhaustion_then_restart(self):
        self.remote.fail_create = True
        with self.assertRaisesRegex(DriveError, "unconfirmed"):
            self.export()
        self.assertEqual(sum(m == "POST" for m, _ in self.remote.calls), 3)
        reserved = self.state().destination
        self.remote.fail_create = False
        self.export()
        self.assertEqual(self.state().destination, reserved)
        self.assertEqual(self.remote.ids, 8)

    def test_account_partition_and_switch_guard(self):
        first = self.c.grant
        preview = self.exporter().preview("workspace", None, self.cancel)

        def switch(*args):
            self.c.grant = digest("desktop", "account-B")

        self.remote.on_commit = switch
        with self.assertRaisesRegex(DriveError, "Account"):
            self.export(plan=preview)
        with self.assertRaisesRegex(DriveError, "Account"):
            self.export(plan=preview)
        self.assertEqual(len(self.remote.files), 1)
        self.assertFalse(self.state().objects)
        self.c.grant = first
        self.assertTrue(self.state().destination)
        self.profile.selection = "workspaces/" + uuid4().hex
        self.assertFalse(self.state().objects)

    def test_before_and_during_upload_edits(self):
        plan = self.exporter().preview("note", self.other["id"], self.cancel)
        self.other["revision"] = 2
        with self.assertRaisesRegex(client.Conflict, "changed"):
            self.export(plan=plan)

        def edit(meta, cancel):
            self.other["revision"] = 3

        self.remote.on_commit = edit
        with self.assertRaisesRegex(client.Conflict, "changed"):
            self.export("note", self.other["id"])
        self.assertFalse(self.state().last)
        self.assertIn("note:" + self.other["id"], self.state().pending)

    def test_lost_and_invalid_state_verified_recovery(self):
        self.export()
        path = self.state().path
        path.unlink()
        with self.assertRaisesRegex(DriveError, "Recover"):
            self.export()
        self.exporter().recover(self.cancel)
        self.assertIn("2 unchanged", self.export())
        path.write_text("invalid")
        with self.assertRaisesRegex(DriveError, "Recover"):
            self.export()
        self.remote.files.popitem()
        with self.assertRaisesRegex(DriveError, "Restore"):
            self.exporter().recover(self.cancel)

    def test_rate_limit_401_and_revoked_access(self):
        self.remote.errors = [429, 503]
        self.export()
        self.remote.errors = [401]
        with patch.object(self.c, "refresh") as refresh:
            self.export()
            refresh.assert_called_once()
        self.remote.errors = [401]
        with patch.object(self.c, "refresh", side_effect=DriveError(RECONNECT)):
            with self.assertRaisesRegex(DriveError, "revoked"):
                self.export()
        self.remote.errors = [403]
        with self.assertRaisesRegex(DriveError, "quota"):
            self.export()

    def test_new_descendant_after_preview_is_never_sent(self):
        plan = self.exporter().preview("folder", self.top, self.cancel)
        added = synthetic_note(self.sub, "Unconfirmed")
        self.notes.append(added)
        with self.assertRaisesRegex(client.Conflict, "changed"):
            self.export(plan=plan)
        self.assertNotIn("note:" + added["id"], self.state().objects)
        self.assertFalse(self.remote.calls)
        self.assertFalse(self.state().path.exists())

    def test_shared_parent_before_upload_stops_content(self):
        def share(meta, cancel):
            if meta["appProperties"]["cyrKey"] == "folder:" + self.sub:
                self.remote.item(engine.ROOT)["shared"] = True

        self.remote.on_commit = share
        with self.assertRaises(client.Conflict):
            self.export()
        self.assertFalse(self.remote.bodies)

    def test_local_origin_and_liveness_checks(self):
        self.local_patch.stop()
        self.backend.origin = "https://www.googleapis.com"
        with self.assertRaises(DriveError):
            self.export()
        self.backend.origin = "http://127.0.0.1:1234"
        with self.assertRaises(DriveError):
            self.export()
        self.assertFalse(self.remote.calls)

    def test_references_changed_since_preview(self):
        plan = self.exporter().preview("note", self.note["id"], self.cancel)
        self.note["document_json"] = [dict(type="paragraph")]
        with self.assertRaisesRegex(client.Conflict, "changed"):
            self.export(plan=plan)
        self.assertFalse(self.remote.bodies)

    def test_native_relink_and_missing_object_error(self):
        self.export("note", self.other["id"])
        path = self.state().path
        path.unlink()
        d = self.dialog()
        self.assertTrue(d.recover_button.isVisible())
        with patch.object(d, "ask", return_value=True):
            d.recover_button.click()
            self.wait(d)
            self.assertIn("recovered", d.export_status.text())
            path.write_text("not json")
            self.remote.files.popitem()
            d.render()
            d.recover_button.click()
            self.wait(d)
            self.assertIn("Restore", d.export_status.text())
            self.assertFalse(d.run_button.isEnabled())

    def test_large_image_and_untrusted_session(self):
        self.pixels = b"x" * 5_000_001
        self.remote.session = "https://example.invalid/upload"
        with self.assertRaisesRegex(DriveError, "Untrusted"):
            self.export()
        self.assertNotIn("PUT", [m for m, _ in self.remote.calls])
        self.remote.session = client.UPLOAD + "?uploadType=resumable&upload_id=retry"
        self.export()
        self.assertIn("PUT", [m for m, _ in self.remote.calls])
        self.assertEqual(len(self.remote.files), 8)

    def dialog(self):
        window = QMainWindow()
        action = add_drive_menu(window, self.profile, self.backend)
        action.trigger()
        dialog = window.drive
        dialog.connection = self.c
        dialog.render("Drive account verified.")
        self.addCleanup(window.close)
        self.addCleanup(dialog.shutdown)
        self.app.processEvents()
        return dialog

    def wait(self, dialog):
        deadline = time.monotonic() + 10
        while dialog.job:
            self.app.processEvents()
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        self.app.processEvents()

    def test_native_preview_confirmation_retry_open(self):
        d = self.dialog()

        def capture(name):
            self.app.processEvents()
            output = os.getenv("CYRNAVA_QT_TEST_IMAGES")
            if output:
                self.assertTrue(d.grab().save(str(Path(output) / (name + ".png"))))

        self.assertFalse(self.remote.calls)
        self.assertFalse(d.run_button.isEnabled())
        d.scopes["folder"].click()
        self.wait(d)
        self.assertEqual(d.items.count(), 2)
        d.items.setCurrentIndex(d.items.findData(self.top))
        d.preview_button.click()
        self.wait(d)
        self.assertEqual(len(d.plan.notes), 1)
        capture("folder")
        d.scopes["workspace"].click()
        d.preview_button.click()
        self.wait(d)
        self.assertTrue(d.run_button.isEnabled(), d.export_status.text())
        capture("preview")
        confirmations = []

        def decline():
            box = self.app.activeModalWidget()
            confirmations.append(box.text())
            output = os.getenv("CYRNAVA_QT_TEST_IMAGES")
            if output:
                box.grab().save(str(Path(output) / "confirmation.png"))
            box.reject()

        QTimer.singleShot(50, decline)
        d.run_button.click()
        self.assertIn("Entire workspace", confirmations[0])
        self.assertFalse(self.remote.calls)
        with patch.object(d, "ask", return_value=True):
            d.run_button.click()
            self.wait(d)
            self.assertIn("complete", d.export_status.text())
            capture("complete")
            self.assertTrue(d.open_button.isEnabled())
            with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
                d.open_button.click()
                self.assertTrue(
                    opened.call_args.args[0]
                    .toString()
                    .endswith(self.state().destination)
                )
            self.remote.item("note:" + self.other["id"]).update(
                version="5", name="Changed remotely"
            )
            d.scopes["note"].click()
            self.wait(d)
            d.items.setCurrentIndex(d.items.findData(self.other["id"]))
            d.preview_button.click()
            self.wait(d)
            d.run_button.click()
            self.wait(d)
            self.assertIn("preserved", d.export_status.text())
            capture("conflict")
            d.retry_button.click()
            self.wait(d)
            self.assertTrue(d.run_button.isEnabled())

    def test_shutdown_cancels_work(self):
        d = self.dialog()
        d.scopes["workspace"].click()
        d.preview_button.click()
        self.wait(d)
        started = threading.Event()

        def pause(meta, cancel):
            started.set()
            cancel.wait(3)

        self.remote.on_commit = pause
        with patch.object(d, "ask", return_value=True):
            d.run_button.click()
            self.assertTrue(started.wait(3))
            d.shutdown()
        self.assertFalse(d.job.isRunning())
        self.assertFalse(self.state().objects[engine.ROOT]["version"])

    def test_real_desktop_backend_and_header_isolation(self):
        interpreter = SOURCE / "backend/.venv/bin/python"
        if (
            not interpreter.exists()
            or not (SOURCE / "frontend/dist/index.html").exists()
        ):
            self.skipTest("Needs built frontend and development backend")
        self.addCleanup(self.backend.stop)
        with patch("desktop.native.backend.sys", executable=str(interpreter)):
            self.backend.start()
        opener = build_opener(ProxyHandler({}))

        def local(path, method="GET", body=None):
            headers = {
                "X-CyrNava-Session": self.backend.token,
                "Origin": self.backend.origin,
                "Content-Type": "application/json",
            }
            if isinstance(body, bytes):
                headers["Content-Type"] = "image/png"
            elif body:
                body = json.dumps(body).encode()
            req = Request(
                self.backend.origin + "/api/" + path,
                method=method,
                data=body,
                headers=headers,
            )
            with opener.open(req, timeout=3) as response:
                return json.load(response)

        saved = local(
            "notes",
            "POST",
            dict(title="Synthetic", document_json=[dict(type="paragraph")]),
        )
        import base64

        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
        )
        image = local("assets?note_id=" + saved["id"], "POST", png)
        path = "notes/" + saved["id"]
        before = local(
            path,
            "PATCH",
            dict(
                revision=1,
                document_json=[dict(type="image", props={"url": image["url"]})],
            ),
        )
        self.local_patch.stop()
        observed = []
        request = client.http.client.HTTPConnection.request

        def capture(conn, method, url, **kwargs):
            observed.append(kwargs["headers"])
            return request(conn, method, url, **kwargs)

        with patch.object(client.http.client.HTTPConnection, "request", capture):
            self.export()
        self.assertTrue(observed)
        self.assertTrue(
            all(
                headers == {"X-CyrNava-Session": self.backend.token}
                for headers in observed
            )
        )
        self.assertEqual(before, local(path))
        self.assertNotIn(self.backend.token, str(self.remote.files))
        self.assertNotIn(self.c.access, (self.profile.root / "backend.log").read_text())
        self.remote.errors = [503, 503, 503]
        with self.assertRaises(DriveError):
            self.export()
        updated = local(path, "PATCH", dict(revision=2, title="Saved offline"))
        self.assertEqual(updated["revision"], 3)
