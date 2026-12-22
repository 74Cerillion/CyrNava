"""Optional native Google authorization. No WebEngine, database or export access."""

import base64
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkRequest

from .build_identity import APP_ID

SCOPE = "https://www.googleapis.com/auth/drive.file"
AUTHORIZE = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
REVOKE = "https://oauth2.googleapis.com/revoke"
ABOUT = "https://www.googleapis.com/drive/v3/about?fields=user(permissionId,emailAddress,displayName)"
DEFAULT_CLIENT = Path("/etc/cyrnava") / APP_ID / "google-desktop.json"
INVALID = (
    "Choose an unmodified Google Desktop app client JSON, not a token or web client."
)
LOCKED = "Keyring locked or unavailable. Unlock GNOME Keyring and retry."
NO_GRANT = (
    "Saved credential not found. Retry after unlocking or forget the local account."
)
NO_CLIENT = "Saved client not found. Unlock the keyring or import the client again."
RECONNECT = "Authorization expired or revoked. Disconnect, then reconnect Google Drive."
OFFLINE = "Google did not respond successfully. Check your connection and retry."
CANCELLED = "Authorization cancelled."
TIMEOUT = "Google authorization timed out. Retry when ready."
REMOTE = "Google access may remain. Remove CyrNava in Google Account → Connections."


class DriveError(Exception):
    """Only fixed, user-facing messages may cross the worker boundary."""


def digest(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def parse_client(raw):
    try:
        if len(raw) > 16384:
            raise ValueError
        data = json.loads(raw, object_pairs_hook=unique_keys)
        if not isinstance(data, dict) or set(data) != {"installed"}:
            raise ValueError
        app = data["installed"]
        if not isinstance(app, dict) or set(app) - {
            "client_id",
            "client_secret",
            "project_id",
            "auth_uri",
            "token_uri",
            "redirect_uris",
            "auth_provider_x509_cert_url",
        }:
            raise ValueError
        if (
            not re.fullmatch(
                r"[0-9]+-[a-zA-Z0-9_-]+\.apps\.googleusercontent\.com", app["client_id"]
            )
            or not re.fullmatch(r"[a-zA-Z0-9_.-]{8,512}", app["client_secret"])
            or not re.fullmatch(r"[a-zA-Z0-9_.:-]+", app["project_id"])
            or app["auth_uri"]
            not in (AUTHORIZE, "https://accounts.google.com/o/oauth2/auth")
            or app["token_uri"] != "https://oauth2.googleapis.com/token"
            or app["redirect_uris"] != ["http://localhost"]
            or app.get(
                "auth_provider_x509_cert_url",
                "https://www.googleapis.com/oauth2/v1/certs",
            )
            != "https://www.googleapis.com/oauth2/v1/certs"
        ):
            raise ValueError
        return {key: app[key] for key in ("client_id", "client_secret")}
    except (KeyError, ValueError, TypeError, RecursionError):
        raise DriveError(INVALID) from None


def read_client(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise DriveError(INVALID)
            raw = stream.read(16385)
        return raw.decode("utf-8")
    except (OSError, ValueError):
        raise DriveError(INVALID) from None


class Keyring:
    def __init__(self, root):
        self.profile = digest(APP_ID, str(root.resolve()))

    def run(self, action, item, value=None):
        args = ["/usr/bin/secret-tool", action]
        if action == "store":
            args.append("--label=CyrNava Google Drive " + item.split(":")[0])
        args.extend(["application", APP_ID, "profile", self.profile, "item", item])
        try:
            result = subprocess.run(
                args,
                input=(value or "").encode(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE if action == "lookup" else subprocess.DEVNULL,
                timeout=8,
                check=False,
            )
        except FileNotFoundError:
            raise DriveError(
                "Install libsecret-tools to enable Google Drive."
            ) from None
        except (OSError, subprocess.TimeoutExpired):
            raise DriveError(LOCKED) from None
        # secret-tool reports a lookup miss silently. A locked collection may
        # also hide the item. Never infer revocation or discard the selector.
        if (
            action == "lookup"
            and result.returncode == 1
            and not result.stdout
            and not result.stderr
        ):
            raise DriveError(NO_GRANT if item.startswith("grant:") else NO_CLIENT)
        if result.returncode or (action == "lookup" and not result.stdout):
            raise DriveError(LOCKED)
        return result.stdout.decode()


def check(cancel):
    if cancel.is_set():
        raise DriveError(CANCELLED)


def exchange(
    url, cancel, *, bearer=None, body=None, headers=None, method="GET", timeout=15000
):
    """One bounded Google request, without redirects or retained cookies."""
    check(cancel)
    manager = QNetworkAccessManager()
    req = QNetworkRequest(QUrl(url))
    req.setAttribute(
        QNetworkRequest.Attribute.RedirectPolicyAttribute,
        QNetworkRequest.RedirectPolicy.ManualRedirectPolicy,
    )
    if bearer:
        req.setRawHeader(b"Authorization", b"Bearer " + bearer.encode("ascii"))
    for name, value in (headers or {}).items():
        req.setRawHeader(name.encode("ascii"), value.encode("ascii"))
    if method == "POST":
        reply = manager.post(req, body)
    elif method == "PUT":
        reply = manager.put(req, body)
    elif method == "PATCH":
        reply = manager.sendCustomRequest(req, b"PATCH", body)
    elif method == "GET":
        reply = manager.get(req)
    else:
        raise DriveError("Unsupported request method.")
    loop = QEventLoop()
    timer = QTimer()
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(timeout)
    poll = QTimer()
    poll.timeout.connect(lambda: loop.quit() if cancel.is_set() else None)
    poll.start(75)
    reply.finished.connect(loop.quit)
    reply.setReadBufferSize(65537)
    reply.readyRead.connect(
        lambda: loop.quit() if reply.bytesAvailable() > 65536 else None
    )
    if not reply.isFinished():
        loop.exec()
    if not reply.isFinished():
        reply.abort()
        check(cancel)
        raise DriveError(TIMEOUT if not timer.isActive() else OFFLINE)
    check(cancel)
    status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
    if reply.bytesAvailable() > 65536:
        raise DriveError(OFFLINE)
    if not status or (
        200 <= status < 300 and reply.error() != reply.NetworkError.NoError
    ):
        raise DriveError(OFFLINE)
    return status, bytes(reply.readAll()), bytes(reply.rawHeader("Location"))


def request(url, cancel, *, form=None, bearer=None, timeout=15000):
    options = {}
    if form is not None:
        options = dict(
            method="POST",
            body=urlencode(form).encode(),
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
    status, raw, _ = exchange(url, cancel, bearer=bearer, timeout=timeout, **options)
    try:
        data = json.loads(raw or b"{}", object_pairs_hook=unique_keys)
        if not isinstance(data, dict):
            raise ValueError
    except (ValueError, RecursionError):
        raise DriveError(OFFLINE) from None
    if status == 401 or (status == 400 and data.get("error") == "invalid_grant"):
        raise DriveError(RECONNECT)
    if status == 403:
        raise DriveError(
            "Access refused. Check Drive API access and the test user list."
        )
    if status != 200:
        raise DriveError(OFFLINE)
    return data


def callback(listener, state, cancel, timeout):
    deadline = time.monotonic() + timeout
    listener.settimeout(0.1)
    while time.monotonic() < deadline:
        check(cancel)
        try:
            conn, _ = listener.accept()
        except TimeoutError:
            continue
        with conn:
            conn.settimeout(0.1)
            headers = b""
            while b"\r\n\r\n" not in headers and len(headers) < 16384:
                check(cancel)
                if time.monotonic() >= deadline:
                    raise DriveError(TIMEOUT)
                try:
                    chunk = conn.recv(4096)
                except TimeoutError:
                    continue
                if not chunk:
                    break
                headers += chunk
            try:
                lines = headers.split(b"\r\n\r\n")[0].decode("ascii").split("\r\n")
                method, target, version = lines[0].split(" ")
                hosts = [
                    line[5:].strip()
                    for line in lines[1:]
                    if line.lower().startswith("host:")
                ]
                if (
                    len(headers) >= 16384
                    or b"\r\n\r\n" not in headers
                    or method != "GET"
                    or version not in ("HTTP/1.0", "HTTP/1.1")
                    or hosts != [f"127.0.0.1:{listener.getsockname()[1]}"]
                    or not target.startswith("/?")
                    or "#" in target
                ):
                    raise ValueError
                fields = parse_qs(
                    urlsplit(target).query,
                    keep_blank_values=True,
                    strict_parsing=True,
                    max_num_fields=20,
                )
                if any(len(values) != 1 for values in fields.values()):
                    raise ValueError
                if not secrets.compare_digest(fields["state"][0], state):
                    raise ValueError
                if "error" in fields and "code" not in fields:
                    raise DriveError(
                        "Consent denied. Connect again to grant Drive access."
                    )
                code = fields["code"][0]
                if (
                    not code
                    or "error" in fields
                    or fields.get("scope", [SCOPE]) != [SCOPE]
                ):
                    raise ValueError
            except (ValueError, KeyError, TypeError):
                raise DriveError(
                    "Invalid browser callback. Start a new connection."
                ) from None
            finally:
                try:
                    conn.sendall(
                        b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n"
                        b"Cache-Control: no-store\r\nConnection: close\r\n\r\n"
                        b"Return to CyrNava. You can close this tab."
                    )
                except OSError:
                    pass
            return code
    raise DriveError(TIMEOUT)


def authorize(client, browser, cancel, timeout=180):
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
    try:
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            redirect = f"http://127.0.0.1:{listener.getsockname()[1]}"
            check(cancel)
            browser(
                AUTHORIZE
                + "?"
                + urlencode(
                    {
                        "client_id": client["client_id"],
                        "response_type": "code",
                        "redirect_uri": redirect,
                        "scope": SCOPE,
                        "state": state,
                        "access_type": "offline",
                        "prompt": "consent select_account",
                        "code_challenge_method": "S256",
                        "code_challenge": challenge.decode().rstrip("="),
                    }
                )
            )
            code = callback(listener, state, cancel, timeout)
    except OSError:
        raise DriveError(
            "Local browser callback unavailable. Retry the connection."
        ) from None
    return request(
        TOKEN,
        cancel,
        form={
            **client,
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": redirect,
        },
    )


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\x21-\x7e]{1,8192}", value):
        raise DriveError(RECONNECT)
    return value


class Connection:
    """One active grant per locked desktop profile. Disk only holds opaque selectors."""

    def __init__(self, root):
        self.path = root / "drive.json"
        self.keyring = Keyring(root)
        self.custom = self.grant = self.mask = ""
        self.forget()
        if self.path.exists():
            data = json.loads(self.path.read_text())
            self.custom, self.grant, self.mask = (
                data[k] for k in ("custom", "grant", "mask")
            )
            if any(
                not re.fullmatch("(?:[0-9a-f]{64})?", k)
                for k in (self.custom, self.grant)
            ):
                raise ValueError
            if not re.fullmatch("[a-zA-Z0-9_-]{0,6}", self.mask):
                raise ValueError

    def forget(self):
        self.access = self.identity = ""
        self.expiry = 0

    def save(self, custom, grant, mask):
        with tempfile.NamedTemporaryFile(
            dir=self.path.parent, mode="w", delete=False
        ) as f:
            json.dump(dict(custom=custom, grant=grant, mask=mask), f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, self.path)
        self.custom, self.grant, self.mask = custom, grant, mask

    def configure(self, path):
        if self.grant:
            raise DriveError("Disconnect Google Drive before changing the client.")
        previous = self.custom
        if path:
            raw = read_client(path)
            client = parse_client(raw)
            key = digest(client)
            self.keyring.run("store", "client:" + key, raw)
            try:
                self.save(key, "", client["client_id"].split(".")[0][-6:])
            except OSError:
                if key != previous:
                    self.keyring.run("clear", "client:" + key)
                raise
        else:
            if previous:
                self.keyring.run("clear", "client:" + previous)
            self.save("", "", "")
        if path and previous and previous != self.custom:
            self.keyring.run("clear", "client:" + previous)
        if path:
            return "Client imported. Connect Google Drive to continue."
        return "Imported client removed."

    def has_default(self):
        return DEFAULT_CLIENT.is_file()

    def client(self):
        if self.custom:
            client = parse_client(self.keyring.run("lookup", "client:" + self.custom))
            if digest(client) != self.custom:
                raise DriveError(INVALID)
            return client
        if not self.has_default():
            raise DriveError("Import a Desktop client in Advanced Configuration first.")
        return parse_client(read_client(DEFAULT_CLIENT))

    def stored(self):
        record = json.loads(self.keyring.run("lookup", "grant:" + self.grant))
        if digest(record["client"], record["account"]) != self.grant:
            raise DriveError(RECONNECT)
        token(record["refresh"])
        return record

    def persist(self, key, record):
        self.keyring.run("store", "grant:" + key, json.dumps(record))

    def connect(self, browser, cancel, *, switch=False):
        if bool(self.grant) != switch:
            raise DriveError("Check your connection before switching accounts.")
        client = self.client()
        if switch:
            self.stored()  # Don't start a switch with an inaccessible keyring.
        data = authorize(client, browser, cancel)
        return self.accept(client, data, cancel)

    def refresh(self, cancel):
        self.forget()
        record = self.stored()
        client = self.client()
        if record["client"] != digest(client):
            raise DriveError("OAuth client changed. Disconnect and reconnect.")
        data = request(
            TOKEN,
            cancel,
            form={
                **client,
                "refresh_token": record["refresh"],
                "grant_type": "refresh_token",
            },
        )
        return self.accept(client, data, cancel, record)

    def accept(self, client, data, cancel, prior=None):
        if (
            data.get("scope", SCOPE) != SCOPE
            or not isinstance(data.get("token_type"), str)
            or data["token_type"].lower() != "bearer"
            or type(data.get("expires_in")) is not int
            or not 0 < data["expires_in"] <= 86400
        ):
            raise DriveError(
                "Invalid token lifetime, type or scope. Reconnect Google Drive."
            )
        access = token(data.get("access_token"))
        expiry = time.monotonic() + data["expires_in"]
        if not prior and not data.get("refresh_token"):
            raise DriveError(
                "No offline grant. Remove CyrNava in Google Connections and retry."
            )
        refresh = token(data.get("refresh_token", prior and prior["refresh"]))
        try:
            user = request(ABOUT, cancel, bearer=access).get("user", {})
        except DriveError:
            # Google may have invalidated the old refresh token already. A
            # retry still has to verify identity before enabling this grant.
            if prior and refresh != prior["refresh"]:
                self.persist(self.grant, {**prior, "refresh": refresh})
            raise
        if not isinstance(user, dict):
            raise DriveError("Could not verify the Drive account. Reconnect.")
        account = token(user.get("permissionId"))
        label = user.get("emailAddress") or user.get("displayName")
        if (
            not isinstance(label, str)
            or not label.strip()
            or not label.isprintable()
            or len(label) > 320
        ):
            raise DriveError("Could not verify the Drive account. Reconnect.")
        key = digest(digest(client), account)
        check(cancel)
        previous = self.grant
        if prior:
            if key != previous:
                raise DriveError("Drive account mismatch. Disconnect and reconnect.")
            if refresh != prior["refresh"]:
                self.persist(self.grant, {**prior, "refresh": refresh})
        else:
            self.persist(
                key, dict(refresh=refresh, account=account, client=digest(client))
            )
            if key != previous:
                try:
                    self.save(self.custom, key, self.mask)
                except OSError:
                    self.keyring.run("clear", "grant:" + key)
                    raise
        self.identity, self.access, self.expiry = label, access, expiry
        if previous and previous != key:
            try:
                self.keyring.run("clear", "grant:" + previous)
            except DriveError:
                raise DriveError(
                    "Switched. Remove the old CyrNava grant from GNOME Keyring."
                ) from None
            return "Switched. Revoke prior access in Google Account → Connections."
        return "Drive account verified."

    def access_token(self, cancel):
        check(cancel)
        if not self.grant:
            raise DriveError("Connect Google Drive first.")
        if time.monotonic() + 60 >= self.expiry:
            self.refresh(cancel)
        return self.access

    def forget_account(self):
        """Explicit local recovery, independent of Secret Service and Google."""
        self.save(self.custom, "", self.mask)
        self.forget()
        return "Local association cleared. No Google revocation attempted. " + REMOTE

    def disconnect(self, cancel):
        self.forget()
        record = self.stored()
        self.keyring.run("clear", "grant:" + self.grant)
        self.save(self.custom, "", self.mask)
        try:
            request(REVOKE, cancel, form={"token": record["refresh"]})
        except DriveError:
            raise DriveError("Disconnected locally. " + REMOTE) from None
        return "Disconnected. Google access revoked."
