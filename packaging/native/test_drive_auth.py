"""Run with the native Qt interpreter and QT_QPA_PLATFORM=offscreen."""

import base64
import hashlib
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

try:
    from PySide6.QtCore import QTimer, QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QApplication, QFileDialog, QMainWindow, QMessageBox
except ModuleNotFoundError as error:
    if error.name != "PySide6":
        raise
    raise unittest.SkipTest("Use the native Qt virtualenv") from None

from desktop.native import drive_auth as auth
from desktop.native.application import add_drive_menu
from desktop.native.backend import SOURCE, Backend
from desktop.native.storage import Profile

APP = {
    "project_id": "synthetic-dev",
    "client_id": "123456-testonly.apps.googleusercontent.com",
    "client_secret": "synthetic-client-secret",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": auth.TOKEN,
    "redirect_uris": ["http://localhost"],
}
CLIENT = json.dumps({"installed": APP})
ACCESS = "synthetic-access"
REFRESH = "synthetic-refresh"
CODE = "synthetic-code"
ERROR = "sensitive-provider-diagnostic"


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        form = {k: v[0] for k, v in parse_qs(body.decode()).items()}
        self.server.calls.append((self.path, form))
        if self.path == "/redirect":
            self.send_response(307)
            self.send_header("Location", "/unexpected")
            self.end_headers()
            return
        if self.path == "/slow":
            time.sleep(0.3)
            return
        if self.path == "/token":
            self.reply(*self.server.token)
        elif self.path == "/revoke":
            self.reply(self.server.revocation, {})
        else:
            self.reply(404, {})

    def do_GET(self):
        self.server.calls.append((self.path, self.headers.get("Authorization")))
        self.reply(200, {"user": self.server.user})

    def reply(self, status, value):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())


def browser_params(url):
    fields = parse_qs(urlsplit(url).query)
    return {k: v[0] for k, v in fields.items()}


def callback(params, query, path="/"):
    # Do not wait for a response on the listener's own thread.
    target = urlsplit(params["redirect_uri"])
    with socket.create_connection((target.hostname, target.port), timeout=1) as conn:
        conn.sendall(
            f"GET {path}?{query} HTTP/1.1\r\nHost: {target.netloc}\r\n\r\n".encode()
        )


class DriveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        cls.addClassCleanup(cls.server.server_close)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.cancel = threading.Event()
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "synthetic.json"
        self.path.write_text(CLIENT)
        self.server.calls = []
        self.server.user = {
            "permissionId": "account-A",
            "emailAddress": "alex@example.invalid",
        }
        self.server.token = (
            200,
            dict(
                access_token=ACCESS,
                refresh_token=REFRESH,
                expires_in=3600,
                scope=auth.SCOPE,
                token_type="Bearer",
            ),
        )
        self.server.revocation = 200
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.enterContext(
            patch.multiple(
                auth,
                TOKEN=self.url + "/token",
                ABOUT=self.url + "/about",
                REVOKE=self.url + "/revoke",
            )
        )
        # Imported client endpoints must stay Google's, even with a mock transport.
        self.keys = {}

        def vault(keyring, action, item, value=None):
            key = (keyring.profile, item)
            if action == "store":
                self.keys[key] = value
            elif key not in self.keys:
                raise auth.DriveError(auth.LOCKED)
            elif action == "clear":
                del self.keys[key]
            else:
                return self.keys[key]

        self.vault = patch.object(auth.Keyring, "run", vault)
        self.enterContext(self.vault)
        self.connection = auth.Connection(self.root)
        self.connection.configure(self.path)

    def browser(self, url):
        self.params = browser_params(url)
        callback(self.params, urlencode(dict(state=self.params["state"], code=CODE)))

    def connect(self):
        self.connection.connect(self.browser, self.cancel)

    def closed(self):
        with self.assertRaises(OSError):
            callback(
                self.params, urlencode(dict(state=self.params["state"], code=CODE))
            )

    def test_authorization_and_replay(self):
        self.connect()
        self.closed()
        p = self.params
        self.assertEqual(p["scope"], auth.SCOPE)
        self.assertEqual(p["access_type"], "offline")
        self.assertEqual(p["code_challenge_method"], "S256")
        self.assertIn("select_account", p["prompt"])
        self.assertNotIn("client_secret", p)
        self.assertNotIn("code_verifier", p)
        form = self.server.calls[0][1]
        challenge = hashlib.sha256(form["code_verifier"].encode()).digest()
        self.assertEqual(
            base64.urlsafe_b64encode(challenge).decode().rstrip("="),
            p["code_challenge"],
        )
        self.assertEqual(form["code"], CODE)
        self.assertEqual(form["redirect_uri"], p["redirect_uri"])
        self.assertEqual(self.server.calls[1], ("/about", "Bearer " + ACCESS))
        state = p["state"]

        def replay(url):
            self.params = browser_params(url)
            self.assertNotEqual(self.params["state"], state)
            callback(self.params, urlencode(dict(state=state, code=CODE)))

        with self.assertRaisesRegex(auth.DriveError, "Invalid"):
            self.connection.connect(replay, self.cancel, switch=True)
        self.closed()
        self.assertEqual(len(self.server.calls), 2)

    def test_callback_rejections(self):
        for path, query, reason in [
            ("/other", "state={}&code=bad", "Invalid"),
            ("/", "state=x&code=bad", "Invalid"),
            ("/", "state={}&state=x&code=bad", "Invalid"),
            ("/", "state={}&scope=extra&code=bad", "Invalid"),
            (
                "/",
                "state={}&error=access_denied&error_description=" + ERROR,
                "denied",
            ),
            ("/", "state={}&code=bad&error=x", "Invalid"),
            ("/", "code=bad", "Invalid"),
        ]:
            with self.subTest(query=query):

                def send(url):
                    self.params = browser_params(url)
                    callback(self.params, query.format(self.params["state"]), path)

                with self.assertRaisesRegex(auth.DriveError, reason) as exc:
                    self.connection.connect(send, self.cancel)
                self.assertNotIn(ERROR, str(exc.exception))
                self.closed()
        self.assertFalse(self.server.calls)

    def test_cancel_timeout_and_redirect(self):
        for cancel in (True, False):
            self.cancel.clear()

            def idle(url):
                self.params = browser_params(url)
                if cancel:
                    self.cancel.set()

            with self.assertRaisesRegex(
                auth.DriveError, "cancelled" if cancel else "timed out"
            ):
                auth.authorize(
                    self.connection.client(), idle, self.cancel, timeout=0.05
                )
            self.closed()
        with self.assertRaisesRegex(auth.DriveError, "timed out"):
            auth.request(self.url + "/slow", self.cancel, form={}, timeout=50)
        with self.assertRaises(auth.DriveError):
            auth.request(self.url + "/redirect", self.cancel, form={"token": REFRESH})
        self.assertEqual([x[0] for x in self.server.calls], ["/slow", "/redirect"])

    def test_restart_refresh_and_rotation(self):
        self.connect()
        c = auth.Connection(self.root)
        self.assertFalse(c.access)
        del self.server.token[1]["refresh_token"]
        self.assertEqual(c.access_token(self.cancel), ACCESS)
        self.assertEqual(c.stored()["refresh"], REFRESH)
        self.assertEqual(self.server.calls[2][1]["refresh_token"], REFRESH)
        c.access_token(self.cancel)
        self.assertEqual(len(self.server.calls), 4)
        c.expiry = 0
        self.server.token[1]["refresh_token"] = "rotated"
        c.access_token(self.cancel)
        self.assertEqual(auth.Connection(self.root).stored()["refresh"], "rotated")
        self.server.token = (
            400,
            {"error": "invalid_grant", "error_description": ERROR},
        )
        with self.assertRaisesRegex(auth.DriveError, "revoked") as exc:
            c.refresh(self.cancel)
        self.assertNotIn(ERROR, str(exc.exception))
        self.assertFalse(c.access)

    def test_missing_initial_refresh_and_excess_scope(self):
        del self.server.token[1]["refresh_token"]
        with self.assertRaisesRegex(auth.DriveError, "offline grant"):
            self.connect()
        self.server.token[1]["scope"] += " extra"
        with self.assertRaisesRegex(auth.DriveError, "scope"):
            self.connect()
        self.assertFalse(self.connection.grant)

    def test_switch_identity_and_separation(self):
        c = self.connection
        self.connect()
        original = c.grant
        with self.assertRaisesRegex(auth.DriveError, "Disconnect"):
            c.configure(None)
        self.server.user = {
            "permissionId": "account-B",
            "emailAddress": "b@example.invalid",
        }
        with self.assertRaisesRegex(auth.DriveError, "mismatch"):
            c.refresh(self.cancel)
        self.assertFalse(c.access)
        self.assertEqual(c.grant, original)
        c.connect(self.browser, self.cancel, switch=True)
        self.assertEqual(c.identity, "b@example.invalid")
        self.assertNotEqual(c.grant, original)
        self.assertNotIn((c.keyring.profile, "grant:" + original), self.keys)
        other = auth.Connection(self.root / "other")
        other.grant = c.grant
        with self.assertRaises(auth.DriveError):
            other.stored()

    def test_disconnect_online_and_offline(self):
        for status in (200, 503):
            self.connect()
            self.server.revocation = status
            if status == 200:
                self.connection.disconnect(self.cancel)
            else:
                with self.assertRaisesRegex(auth.DriveError, "Disconnected locally"):
                    self.connection.disconnect(self.cancel)
            self.assertEqual(self.server.calls[-1], ("/revoke", {"token": REFRESH}))
            self.assertFalse(auth.Connection(self.root).grant)
            self.assertFalse(self.connection.access)
            self.assertEqual(len(self.keys), 1)

    def test_client_validation_and_reset(self):
        for raw in [
            "{",
            "{}",
            CLIENT * 300,
            json.dumps({"web": APP}),
            json.dumps({"token": ACCESS}),
            CLIENT.replace('"installed":', '"installed":{}, "installed":'),
            *[
                json.dumps({"installed": {**APP, **change}})
                for change in [
                    {"client_id": "web"},
                    {"client_secret": ""},
                    {"refresh_token": "x"},
                    {"auth_uri": "http://invalid"},
                    {"token_uri": "http://invalid"},
                    {"redirect_uris": ["http://invalid"]},
                    {"auth_provider_x509_cert_url": "x"},
                ]
            ],
        ]:
            with self.assertRaisesRegex(auth.DriveError, "Desktop"):
                auth.parse_client(raw)
        self.connection.configure(None)
        self.assertFalse(self.keys)
        with self.assertRaisesRegex(auth.DriveError, "Import"):
            self.connect()

    def test_no_secrets_on_disk(self):
        self.connect()
        metadata = self.connection.path.read_text()
        self.assertEqual(self.connection.path.stat().st_mode & 0o777, 0o600)
        for value in (
            REFRESH,
            ACCESS,
            APP["client_secret"],
            CODE,
            self.connection.identity,
            self.params["state"],
        ):
            self.assertNotIn(value, metadata)
        self.assertNotIn(ACCESS, str(self.keys))

    def wait_for(self, predicate):
        deadline = time.monotonic() + 5
        while not predicate():
            self.app.processEvents()
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)
        self.app.processEvents()

    def dialog(self):
        self.window = QMainWindow()
        action = add_drive_menu(self.window, SimpleNamespace(root=self.root))
        self.assertIsNone(self.window.drive)
        self.assertIn("Google Drive", action.text())
        action.trigger()
        dialog = self.window.drive
        self.addCleanup(self.window.close)
        self.addCleanup(dialog.shutdown)
        self.app.processEvents()
        return dialog

    def test_forget_unavailable_grant_requires_consent(self):
        self.connect()
        key = (self.connection.keyring.profile, "grant:" + self.connection.grant)
        del self.keys[key]
        old_client = self.connection.custom
        d = self.dialog()
        calls = len(self.server.calls)

        def capture(widget, name):
            output = os.getenv("CYRNAVA_QT_TEST_IMAGES")
            if output:
                widget.grab().save(str(Path(output) / (name + ".png")))

        with patch.object(
            auth.Keyring, "run", side_effect=auth.DriveError(auth.NO_GRANT)
        ):
            d.connect_button.click()
            self.wait_for(lambda: d.job is None)
        self.assertIn("credential not found", d.feedback.text())
        self.assertTrue(d.forget_button.isVisible())
        capture(d, "grant-missing")
        messages = []

        def decline():
            box = self.app.activeModalWidget()
            messages.append(box.text())
            capture(box, "forget-confirmation")
            box.reject()

        QTimer.singleShot(50, decline)
        d.forget_button.click()
        self.assertIn("will not revoke", messages[0])
        self.assertEqual(auth.Connection(self.root).grant, self.connection.grant)
        with (
            patch.object(d, "ask", return_value=True),
            patch.object(auth.Keyring, "run") as vault,
        ):
            d.forget_button.click()
            self.wait_for(lambda: d.job is None)
            vault.assert_not_called()
        restored = auth.Connection(self.root)
        self.assertFalse(restored.grant)
        self.assertEqual(restored.custom, old_client)
        self.assertTrue(d.import_button.isEnabled())
        self.assertFalse(d.forget_button.isVisible())
        self.assertFalse(d.connection.access or d.connection.identity)
        self.assertIn("No Google revocation", d.feedback.text())
        self.assertEqual(len(self.server.calls), calls)
        capture(d, "local-account-cleared")

    def test_locked_disconnect_then_local_forget(self):
        self.connect()
        d = self.dialog()
        calls = len(self.server.calls)
        items = self.keys.copy()
        with patch.object(
            auth.Keyring, "run", side_effect=auth.DriveError(auth.LOCKED)
        ):
            d.disconnect_button.click()
            self.wait_for(lambda: d.job is None)
            self.assertIn("locked", d.feedback.text())
            self.assertTrue(auth.Connection(self.root).grant)
            self.assertTrue(d.forget_button.isVisible())
            with patch.object(d, "ask", return_value=True):
                d.forget_button.click()
                self.wait_for(lambda: d.job is None)
        self.assertEqual(self.keys, items)
        self.assertFalse(auth.Connection(self.root).grant)
        self.assertEqual(len(self.server.calls), calls)

    def test_native_dialog(self):
        def screenshot(name):
            self.app.processEvents()
            output = os.getenv("CYRNAVA_QT_TEST_IMAGES")
            if output:
                self.assertTrue(dialog.grab().save(str(Path(output) / (name + ".png"))))

        self.connection.configure(None)
        dialog = self.dialog()
        self.assertFalse(dialog.isModal())
        self.assertFalse(dialog.exports.isEnabled())
        self.assertEqual(dialog.status.text(), "Disconnected")
        self.assertFalse(self.server.calls)
        self.assertFalse(dialog.connect_button.isEnabled())
        screenshot("disconnected")
        dialog.advanced.click()
        with patch.object(
            QFileDialog, "getOpenFileName", return_value=(str(self.path), "")
        ):
            dialog.import_button.click()
            self.wait_for(lambda: dialog.job is None)
        self.assertTrue(dialog.connection.custom)
        screenshot("advanced")
        dialog.advanced.click()
        with patch.object(
            QDesktopServices,
            "openUrl",
            lambda url: self.browser(url.toString(QUrl.FullyEncoded)) or True,
        ):
            dialog.connect_button.click()
            self.wait_for(lambda: dialog.job is None)
            self.assertEqual(dialog.status.text(), "Connected", dialog.feedback.text())
            self.assertFalse(dialog.import_button.isEnabled())
            self.assertFalse(dialog.exports.isEnabled())
            screenshot("connected")
            self.server.user = {
                "permissionId": "account-B",
                "emailAddress": "b@example.invalid",
            }
            dialog.switch_button.click()
            self.wait_for(lambda: dialog.job is None)
            self.assertEqual(dialog.identity.text(), "b@example.invalid")
        with patch.object(
            auth.Keyring, "run", side_effect=auth.DriveError(auth.LOCKED)
        ):
            dialog.connect_button.click()
            self.wait_for(lambda: dialog.job is None)
            self.assertIn("locked", dialog.feedback.text())
            screenshot("error")
        dialog.disconnect_button.click()
        self.wait_for(lambda: dialog.job is None)
        self.assertFalse(dialog.connection.grant)
        with patch.object(
            QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes
        ):
            dialog.reset_button.click()
            self.wait_for(lambda: dialog.job is None)
        self.assertFalse(self.keys)

    def test_offline_native_backend_and_saves_during_keyring_failure(self):
        # Development uses separate, pinned Qt and backend interpreters.
        interpreter = SOURCE / "backend/.venv/bin/python"
        if (
            not interpreter.exists()
            or not (SOURCE / "frontend/dist/index.html").exists()
        ):
            self.skipTest("Needs built development frontend and backend virtualenv")
        profile = Profile(self.root / "offline")
        self.addCleanup(profile.close)
        backend = Backend(profile)
        self.addCleanup(backend.stop)
        with patch("desktop.native.backend.sys", executable=str(interpreter)):
            backend.start()
        opener = build_opener(ProxyHandler({}))

        def local(path, method="GET", body=None):
            request = Request(
                backend.origin + path,
                method=method,
                data=json.dumps(body).encode() if body else None,
                headers={
                    "X-CyrNava-Session": backend.token,
                    "Origin": backend.origin,
                    "Content-Type": "application/json",
                },
            )
            with opener.open(request, timeout=3) as response:
                data = response.read()
            for value in (ACCESS, REFRESH, CODE, APP["client_secret"], ERROR):
                self.assertNotIn(value.encode(), data)
            return json.loads(data) if path != "/" else data

        self.assertTrue(local("/"))
        note = local(
            "/api/notes",
            "POST",
            dict(
                title="Offline",
                document_json=[dict(type="paragraph")],
                format_version=1,
            ),
        )
        self.connect()
        self.server.calls.clear()
        with patch.object(
            auth.Keyring, "run", side_effect=auth.DriveError(auth.LOCKED)
        ) as vault:
            dialog = self.dialog()
            vault.assert_not_called()
            dialog.connect_button.click()
            self.wait_for(lambda: dialog.job is None)
            self.assertIn("locked", dialog.feedback.text())
            path = "/api/notes/" + note["id"]
            document = [
                dict(
                    type="paragraph",
                    content=[dict(type="text", text="Saved while offline", styles={})],
                )
            ]
            saved = local(path, "PATCH", dict(revision=1, document_json=document))
            self.assertEqual(saved["revision"], 2)
            self.assertEqual(local(path)["document_json"], document)
        self.assertFalse(self.server.calls)
        for value in (ACCESS, REFRESH, CODE, APP["client_secret"], ERROR):
            self.assertNotIn(value, (profile.root / "backend.log").read_text())

    def test_changed_imported_registration_requires_reconnect(self):
        self.connect()
        changed = auth.parse_client(CLIENT.replace("testonly", "changed"))
        with (
            patch.object(self.connection, "client", return_value=changed),
            self.assertRaisesRegex(auth.DriveError, "changed"),
        ):
            self.connection.refresh(self.cancel)
        self.assertFalse(self.connection.access)
        self.assertEqual(len(self.server.calls), 2)
        self.connection.disconnect(self.cancel)
        self.assertFalse(self.connection.grant)

    def test_native_error_redaction_and_browser_failure(self):
        dialog = self.dialog()
        with patch.object(QDesktopServices, "openUrl", return_value=False):
            dialog.connect_button.click()
            self.wait_for(lambda: dialog.job is None)
            self.assertIn("browser", dialog.feedback.text())
        with patch.object(
            auth.Connection, "connect", side_effect=ValueError(ERROR + ACCESS)
        ):
            dialog.connect_button.click()
            self.wait_for(lambda: dialog.job is None)
            self.assertNotIn(ACCESS, dialog.feedback.text())
            self.assertNotIn(ERROR, dialog.feedback.text())
        self.assertFalse(self.server.calls)

    def test_cancel_during_switch_preserves_previous_account(self):
        self.connect()
        previous = self.connection.grant
        dialog = self.dialog()
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
            dialog.switch_button.click()
            self.wait_for(lambda: opened.called)
            dialog.cancel_button.click()
            self.wait_for(lambda: dialog.job is None)
        self.assertEqual(dialog.connection.grant, previous)
        self.assertEqual(dialog.connection.stored()["account"], "account-A")

    def test_rotation_during_identity_outage(self):
        self.connect()
        rotated = {**self.server.token[1], "refresh_token": "next-refresh"}
        with patch.object(
            auth, "request", side_effect=[rotated, auth.DriveError(auth.OFFLINE)]
        ):
            with self.assertRaises(auth.DriveError):
                self.connection.refresh(self.cancel)
        self.assertFalse(self.connection.access)
        self.assertEqual(self.connection.stored()["refresh"], "next-refresh")

    def test_failed_switch_commit_keeps_previous_grant(self):
        self.connect()
        saved = self.keys.copy()
        self.server.user = {"permissionId": "account-B", "displayName": "B"}
        with patch.object(self.connection, "save", side_effect=OSError):
            with self.assertRaises(OSError):
                self.connection.connect(self.browser, self.cancel, switch=True)
        self.assertEqual(self.keys, saved)
        self.assertEqual(self.connection.identity, "alex@example.invalid")
        self.assertEqual(auth.Connection(self.root).stored()["account"], "account-A")

    def test_disconnect_during_switch(self):
        self.connect()
        dialog = self.dialog()
        with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
            dialog.switch_button.click()
            self.wait_for(lambda: opened.called)
            self.params = browser_params(opened.call_args.args[0].toString())
            dialog.disconnect_button.click()
            self.wait_for(lambda: dialog.job is None)
        self.closed()
        self.assertFalse(dialog.connection.grant)
        self.assertEqual(self.server.calls[-1], ("/revoke", {"token": REFRESH}))

    def test_native_close_and_cancel(self):
        dialog = self.dialog()
        for stop in (dialog.cancel_button.click, dialog.close):
            with patch.object(QDesktopServices, "openUrl", return_value=True) as opened:
                dialog.connect_button.click()
                self.wait_for(lambda: opened.called)
                self.params = browser_params(opened.call_args.args[0].toString())
                stop()
                self.wait_for(lambda: dialog.job is None)
                self.closed()
        self.assertFalse(self.server.calls)


class KeyringTests(unittest.TestCase):
    def test_empty_lookup_distinct_from_service_failure(self):
        keyring = auth.Keyring(Path("/synthetic"))
        for stderr, expected in [(b"", auth.NO_GRANT), (ERROR.encode(), auth.LOCKED)]:
            with patch.object(
                subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 1, b"", stderr),
            ):
                with self.assertRaises(auth.DriveError) as caught:
                    keyring.run("lookup", "grant:mock")
                self.assertEqual(str(caught.exception), expected)
                self.assertNotIn(ERROR, str(caught.exception))

    def test_missing_locked_and_private_pipes(self):
        keyring = auth.Keyring(Path("/synthetic"))
        with patch.object(subprocess, "run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(auth.DriveError, "libsecret-tools"):
                keyring.run("lookup", "mock")
        with patch.object(
            subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 1, b"", ERROR),
        ) as run:
            with self.assertRaisesRegex(auth.DriveError, "locked") as exc:
                keyring.run("store", "mock", REFRESH)
            self.assertNotIn(ERROR, str(exc.exception))
            self.assertNotIn(REFRESH, str(run.call_args.args))
            self.assertEqual(run.call_args.kwargs["input"], REFRESH.encode())
            self.assertEqual(run.call_args.kwargs["stderr"], subprocess.DEVNULL)
