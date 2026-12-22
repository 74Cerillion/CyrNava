"""Read saved local data and publish verified files to Drive."""

import http.client
import json
import re
import secrets
from urllib.parse import parse_qs, urlencode, urlsplit

from .drive_auth import OFFLINE, RECONNECT, TIMEOUT, DriveError, exchange, unique_keys

FILES = "https://www.googleapis.com/drive/v3/files"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
FIELDS = (
    "id,name,parents,mimeType,version,sha256Checksum,appProperties,"
    "ownedByMe,trashed,shared,webViewLink"
)
FOLDER = "application/vnd.google-apps.folder"
STOPPED = "Export cancelled. Preview again to resume interrupted work."
RETRY = "Drive connection failed or busy. Check the network and retry."
ACCOUNT = "Account changed. Preview again with the intended account."


class Conflict(DriveError):
    """One protected object or changed local item. Other items can continue."""


class Temporary(DriveError):
    """A create may have succeeded. Reconcile the same ID before retrying."""


def remote_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", value):
        raise DriveError("Invalid Drive identifier. Check the destination.")
    return value


def check(cancel):
    if cancel.is_set():
        raise DriveError(STOPPED)


class SavedWorkspace:
    def __init__(self, backend):
        self.backend = backend
        self.origin = backend.origin

    def read(self, path, cancel):
        check(cancel)
        b = self.backend
        if (
            not re.fullmatch(r"http://127\.0\.0\.1:[0-9]+", self.origin)
            or self.origin != b.origin
            or not b.token
            or not b.child
            or b.child.poll() is not None
        ):
            raise DriveError("Local workspace is unavailable. Reopen CyrNava.")
        conn = http.client.HTTPConnection(
            "127.0.0.1", urlsplit(self.origin).port, timeout=4
        )
        try:
            conn.request("GET", "/api/" + path, headers={"X-CyrNava-Session": b.token})
            response = conn.getresponse()
            if response.status == 404:
                raise Conflict("Note or screenshot missing. Check the saved note.")
            if response.status != 200:
                raise DriveError("Local workspace unavailable. Retry after saving.")
            data = response.read(16 * 1024 * 1024 + 1)
            if len(data) > 16 * 1024 * 1024:
                raise DriveError(
                    "Local response too large. Export a smaller selection."
                )
            check(cancel)
            if path.startswith("assets/"):
                return response.getheader("Content-Type"), data
            return json.loads(data)
        except (OSError, http.client.HTTPException, ValueError):
            raise DriveError(
                "Cannot read the saved workspace. Retry after saving."
            ) from None
        finally:
            conn.close()


def backoff(cancel, attempt):
    if cancel.wait((0.35 + secrets.randbelow(200) / 1000) * 2**attempt):
        check(cancel)


class Drive:
    def __init__(self, connection, grant, cancel):
        self.connection = connection
        self.grant = grant
        self.cancel = cancel

    def guard(self):
        check(self.cancel)
        if not self.grant or self.grant != self.connection.grant:
            raise DriveError(ACCOUNT)

    def call(
        self, url, *, method="GET", body=None, content=None, extra=None, guard=None
    ):
        headers = dict(extra or {})
        if content:
            headers["Content-Type"] = content
        refreshed = False
        for attempt in range(3):
            self.guard()
            access = self.connection.access_token(self.cancel)
            self.guard()
            if guard:
                guard()
            self.guard()
            try:
                status, raw, location = exchange(
                    url,
                    self.cancel,
                    bearer=access,
                    method=method,
                    body=body,
                    headers=headers,
                    timeout=30000 if body else 15000,
                )
            except DriveError as error:
                self.guard()
                if str(error) not in (TIMEOUT, OFFLINE):
                    raise
                status, raw = 503, b""
            self.guard()
            if status == 401:
                if refreshed or method == "PATCH":
                    self.connection.forget()
                    raise DriveError(RECONNECT)
                self.connection.refresh(self.cancel)
                refreshed = True
                continue
            if (
                status == 404
                and method == "GET"
                and "?fields=" in url
                and url.startswith(FILES + "/")
            ):
                return None
            if status == 409 or status == 308:
                raise Temporary(RETRY)
            if status in (200, 201):
                try:
                    value = json.loads(raw or b"{}", object_pairs_hook=unique_keys)
                    if not isinstance(value, dict):
                        raise ValueError
                    return (value, location)
                except (ValueError, RecursionError):
                    raise Temporary(RETRY) from None
            limited = status == 403 and any(
                reason in raw
                for reason in (b"rateLimitExceeded", b"userRateLimitExceeded")
            )
            if not (limited or status in (408, 429, 500, 502, 503, 504)):
                if status == 403:
                    if any(
                        reason in raw
                        for reason in (
                            b"insufficientPermissions",
                            b"insufficientFilePermissions",
                            b"appNotAuthorizedToFile",
                            b"ACCESS_TOKEN_SCOPE_INSUFFICIENT",
                        )
                    ):
                        raise DriveError(
                            "Insufficient Drive authorization (403). Check access."
                        )
                    raise DriveError(
                        "Drive denied access (403). Check permissions and quota."
                    )
                raise DriveError(
                    f"Drive rejected the request (HTTP {status}). Check access."
                )
            if method != "GET" or attempt == 2:
                raise Temporary(RETRY)
            backoff(self.cancel, attempt)
        raise Temporary(RETRY)

    def reserve(self):
        data, _ = self.call(FILES + "/generateIds?count=1&space=drive&type=files")
        return remote_id(data["ids"][0])

    def get(self, identifier):
        # My Drive is a placement reference, never an export object.
        fields = "id" if identifier == "root" else FIELDS
        result = self.call(FILES + "/" + remote_id(identifier) + "?fields=" + fields)
        return result[0] if result else None

    def inventory(self, partition, *, at_root=False):
        query = {
            "q": "appProperties has { key='cyrSet' and value='" + partition + "' }",
            "spaces": "drive",
            "fields": "nextPageToken,incompleteSearch,files(id)",
            "pageSize": 100,
        }
        if at_root:
            query["q"] += " and 'root' in parents"
        ids = set()
        while True:
            data, _ = self.call(FILES + "?" + urlencode(query))
            if data.get("incompleteSearch") or not isinstance(data.get("files"), list):
                raise DriveError("Incomplete Drive inventory. Retry before exporting.")
            ids.update(remote_id(item["id"]) for item in data["files"])
            if not data.get("nextPageToken"):
                return ids
            if data["nextPageToken"] == query.get("pageToken"):
                raise DriveError("Drive inventory stalled. Retry.")
            query["pageToken"] = data["nextPageToken"]

    def multipart(self, url, method, encoded, mime, body, guard):
        boundary = secrets.token_hex(24)
        marker = b"--" + boundary.encode()
        multipart = (
            marker
            + b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            + encoded
            + b"\r\n"
            + marker
            + b"\r\nContent-Type: "
            + mime.encode()
            + b"\r\n\r\n"
            + body
            + b"\r\n"
            + marker
            + b"--\r\n"
        )
        return self.call(
            url + "?uploadType=multipart&fields=id",
            method=method,
            body=multipart,
            content="multipart/related; boundary=" + boundary,
            guard=guard,
        )

    def update_markdown(self, identifier, properties, body, guard):
        """One PATCH only. The caller journals intent and verifies the result."""
        if len(body) > 5_000_000:
            raise Conflict("Update pending. Markdown exceeds the multipart limit.")
        result, _ = self.multipart(
            UPLOAD + "/" + remote_id(identifier),
            "PATCH",
            json.dumps({"appProperties": properties}).encode(),
            "text/markdown",
            body,
            guard,
        )
        if result.get("id") != identifier:
            raise Temporary("Update response ID unconfirmed.")

    def create(self, meta, body, guard):
        """The only PUT target is a fresh resumable session."""
        encoded = json.dumps(meta).encode()
        if body is None:
            self.call(
                FILES + "?fields=id",
                method="POST",
                body=encoded,
                content="application/json",
                guard=guard,
            )
            return
        mime = meta["mimeType"]
        if len(body) <= 5_000_000:
            self.multipart(UPLOAD, "POST", encoded, mime, body, guard)
            return
        _, location = self.call(
            UPLOAD + "?uploadType=resumable&fields=id",
            method="POST",
            body=encoded,
            content="application/json",
            guard=guard,
            extra={
                "X-Upload-Content-Type": mime,
                "X-Upload-Content-Length": str(len(body)),
            },
        )
        # The session capability stays in memory. Never forward a bearer to a redirect.
        try:
            url = location.decode("ascii")
            target = urlsplit(url)
            query = parse_qs(target.query)
            if (
                not url.startswith(UPLOAD + "?")
                or target.fragment
                or query.get("uploadType") != ["resumable"]
                or not query.get("upload_id")
            ):
                raise ValueError
        except ValueError:
            raise DriveError("Untrusted upload session. Retry the export.") from None
        self.call(url, method="PUT", body=body, content=mime, guard=guard)
