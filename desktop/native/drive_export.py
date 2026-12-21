"""Manual one-way export of immutable saved revisions to a private My Drive tree."""

import hashlib
import json
import os
import re
import stat
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from .backend import SOURCE
from .build_identity import APP_ID
from .drive_auth import DriveError, digest, unique_keys
from .drive_client import (
    FOLDER,
    Conflict,
    Drive,
    SavedWorkspace,
    Temporary,
    backoff,
    check,
    remote_id,
)
from .storage import private_directory

# Use the same saved-document contract and renderer as the backend.
sys.path.insert(0, str(SOURCE / "backend"))
from app.documents import validate_document
from app.drive_markdown import Screenshot, portable_stem, render_note, screenshot_path

ROOT = "root:workspace"
ROOT_NAME = "CyrNava Exports"
CHANGED = "Local item changed. Preview again to include the latest save."
DRIFT = "Remote change detected. Drive content preserved. Review in Drive."
MISSING = "Drive item missing or inaccessible. Check the trash and account access."
BLOCKED = "Local update pending. Existing Drive copy preserved."
INTERRUPTED = "Export interrupted. Upload unconfirmed. Retry with the reserved ID."
PLACEMENT = (
    "Cannot verify the export folder directly under My Drive. Check its location."
)
DAMAGED = "Export state missing or invalid. Use Recover mappings before retrying."
UNPAIRED = "Cannot verify all original IDs. Restore export state before retrying."
RENDERER = "markdown-1"


def uid(value):
    if str(UUID(value)) != value:
        raise ValueError
    return value


def hierarchy(folders, parent):
    result = []
    seen = set()
    while parent:
        if parent not in folders or parent in seen:
            raise Conflict(CHANGED)
        seen.add(parent)
        folder = folders[parent]
        result.append((parent, folder["name"]))
        parent = folder["parent_id"]
    return tuple(reversed(result))


def references(blocks):
    for block in blocks:
        if block["type"] == "image" and (url := block.get("props", {}).get("url")):
            yield uid(url.rsplit("/", 1)[1])
        yield from references(block.get("children", []))


@dataclass(frozen=True)
class Preview:
    partition: str
    scope: str
    identifier: str
    folders: dict
    notes: dict
    images: dict
    title: str
    # Only exact folder ID/version pairs from an explicitly approved review.
    reviewed_folders: frozenset[tuple[str, str]] = frozenset()

    def describe(self):
        counts = [
            (len(self.notes), "saved note"),
            (len(self.folders), "folder"),
            (sum(map(len, self.images.values())), "screenshot"),
        ]
        return (
            self.title
            + "\n"
            + " · ".join(
                f"{count} {label}" + ("s" if count != 1 else "")
                for count, label in counts
            )
        )


def read_state(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_size > 64 * 1024 * 1024
        ):
            raise ValueError
        return json.load(stream, object_pairs_hook=unique_keys)


def atomic(path, value):
    private_directory(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(value, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)
    fd = os.open(path.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def inventory_hash(objects):
    return digest(sorted((k, r["id"], r["fingerprint"]) for k, r in objects.items()))


class Manifest:
    """One destination per workspace and grant. Pin IDs to detect state loss."""

    def __init__(self, profile, grant):
        self.partition = digest(
            APP_ID,
            str(profile.root.resolve()),
            profile.selection,
            grant,
            "private-my-drive",
        )
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local/state")
        if not state.is_absolute():
            raise DriveError(DAMAGED)
        self.path = state / APP_ID / "drive" / (self.partition + ".json")
        self.pin = profile.root / "drive-pairs" / (self.partition + ".json")
        self.objects = {}
        self.last = ""
        self.pending = []

    @property
    def destination(self):
        return self.objects.get(ROOT, {}).get("id", "")

    def read(self, *, repair=True):
        try:
            if self.path.is_symlink() or self.pin.is_symlink():
                raise ValueError
            if not self.path.exists() and not self.pin.exists():
                return
            data = read_state(self.path)
            checksum = data.pop("checksum")
            if (
                data["format"] != 1
                or data["partition"] != self.partition
                or checksum != digest(data)
                or not isinstance(data["objects"], dict)
                or not isinstance(data["last"], str)
                or not isinstance(data["pending"], list)
                or not all(isinstance(item, str) for item in data["pending"])
            ):
                raise ValueError
            objects = data["objects"]
            ids = {remote_id(v["id"]) for v in objects.values()}
            if len(objects) != len(ids) or data["destination"] != objects[ROOT]["id"]:
                raise ValueError
            # A crash between reserving one ID and pinning it precedes any POST.
            pin = self.load_pin() if self.pin.exists() else ""
            if pin != inventory_hash(objects):
                if not repair:
                    raise ValueError
                pending = data["reservation"]
                previous = {k: r for k, r in objects.items() if k != pending}
                if not pending:
                    raise ValueError
                # A delayed create can confirm a different journalled revision
                # of the same ID. Only that fingerprint may differ from the pin.
                if data.get("replaces") and objects[pending]["version"]:
                    previous[pending] = dict(
                        objects[pending], fingerprint=data["replaces"]
                    )
                elif objects[pending]["version"]:
                    raise ValueError
                if (inventory_hash(previous) if previous else "") != pin:
                    raise ValueError
                atomic(self.pin, inventory_hash(objects))
            self.objects = objects
            self.last = data["last"]
            self.pending = data["pending"]
        except (
            KeyError,
            TypeError,
            ValueError,
            OSError,
            AttributeError,
            DriveError,
            RecursionError,
        ):
            raise DriveError(DAMAGED) from None

    def load_pin(self):
        return read_state(self.pin)

    def save(self, reservation="", *, replaces=""):
        data = dict(
            format=1,
            partition=self.partition,
            destination=self.destination,
            last=self.last,
            objects=self.objects,
            pending=self.pending,
            reservation=reservation,
            replaces=replaces,
            renderer=RENDERER,
        )
        # Canonical order is also used when reading back the file.
        data = json.loads(json.dumps(data, sort_keys=True))
        atomic(self.path, dict(data, checksum=digest(data)))
        if reservation:
            atomic(self.pin, inventory_hash(self.objects))


def fingerprint(identifier, name, parent, mime, checksum, revision):
    return digest(RENDERER, identifier, name, parent, mime, checksum, revision)


def private(item):
    if not item or item.get("ownedByMe") is not True:
        raise Conflict("Drive ownership unverified. Check the account and owner.")
    if item.get("shared") is not False:
        raise Conflict("Drive privacy unverified. Check that sharing is restricted.")
    if item.get("trashed") is not False:
        raise Conflict("Drive trashed flag unverified. Check Drive.")
    if not item.get("version"):
        raise Conflict("Drive version unavailable. Retry verification.")
    remote_id(item.get("id"))
    parents = item.get("parents")
    if not isinstance(parents, list) or len(parents) != 1:
        raise Conflict("Drive parent missing or unexpected. Check the folder location.")
    remote_id(parents[0])


def object_type(key):
    return {
        "root": "Export root",
        "folder": "Folder",
        "assets": "Assets folder",
        "images": "Image folder",
        "asset": "Screenshot",
        "note": "Markdown",
    }.get(key.partition(":")[0], "Drive object")


class FolderAdvance(Conflict):
    """All tracked fields match apart from a higher server folder version."""


def verify(item, partition, key, record, operation="verification"):
    label = f"{object_type(key)} · {operation}"
    if not item:
        raise Conflict(f"{label} · {MISSING}")
    try:
        private(item)
    except DriveError as error:
        raise Conflict(f"{label} · {error}") from None

    def mismatch(field):
        raise Conflict(f"{label} · {field} mismatch. {DRIFT}")

    if record["id"] != item["id"]:
        mismatch("id")
    if record["parent"] != item["parents"][0]:
        mismatch("parents")
    tags = item.get("appProperties")
    if not isinstance(tags, dict):
        mismatch("appProperties")
    for field, expected in (
        ("cyrKey", key),
        ("cyrSet", partition),
        ("cyrRevision", str(record["revision"])),
        ("cyrHash", record["fingerprint"]),
    ):
        if tags.get(field) != expected:
            mismatch("appProperties." + field)

    mime = item.get("mimeType")
    kind = key.partition(":")[0]
    folder = kind in ("root", "folder", "assets", "images")
    if (folder and mime != FOLDER) or (kind == "note" and mime != "text/markdown"):
        mismatch("mimeType")
    checksum = item.get("sha256Checksum", "")
    if not folder and not checksum:
        raise Conflict(f"{label} · sha256Checksum unavailable. Retry verification.")
    if not isinstance(checksum, str) or checksum.lower() != record["sha256"].lower():
        mismatch("sha256Checksum")
    actual = fingerprint(
        item["id"],
        item.get("name"),
        item["parents"][0],
        mime,
        checksum.lower(),
        record["revision"],
    )
    if actual != record["fingerprint"]:
        if kind == "asset":
            # Only diagnose the field. Never accept a different MIME type.
            for possible in ("image/png", "image/jpeg", "image/webp"):
                if (
                    fingerprint(
                        item["id"],
                        item.get("name"),
                        record["parent"],
                        possible,
                        checksum.lower(),
                        record["revision"],
                    )
                    == record["fingerprint"]
                ):
                    mismatch("mimeType")
        mismatch("name")
    prior, version = record["version"], item["version"]
    if prior and prior != version:
        if (
            folder
            and isinstance(version, str)
            and isinstance(prior, str)
            and re.fullmatch(r"[0-9]{1,20}", version)
            and re.fullmatch(r"[0-9]{1,20}", prior)
            and int(version) > int(prior)
        ):
            raise FolderAdvance(f"{label} · version advanced. Review folder metadata.")
        mismatch("version")


class Export:
    def __init__(self, profile, backend, connection):
        self.profile = profile
        self.local = SavedWorkspace(backend)
        self.connection = connection
        self.grant = connection.grant
        self.reviewed_folders = frozenset()
        self.generation = profile.selection
        self.state = Manifest(profile, self.grant)

    def tree(self, cancel):
        data = self.local.read("tree", cancel)
        return (
            {uid(row["id"]): row for row in data["folders"]},
            {uid(row["id"]): row for row in data["notes"]},
        )

    def choices(self, scope, cancel):
        folders, notes = self.tree(cancel)
        choices = []
        for identifier, item in (notes if scope == "note" else folders).items():
            parent = item["folder_id"] if scope == "note" else item["parent_id"]
            parts = [name for _, name in hierarchy(folders, parent)]
            parts.append(item["title"] if scope == "note" else item["name"])
            choices.append((" / ".join(parts) + "  · " + identifier[:8], identifier))
        return sorted(choices)

    def note(self, summary, cancel):
        data = self.local.read("notes/" + uid(summary["id"]), cancel)
        if any(data.get(k) != v for k, v in summary.items()):
            raise Conflict(CHANGED)
        try:
            validate_document(data["document_json"])
            if data["format_version"] != 1:
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise Conflict(
                "Unsupported saved note. Review the note and retry."
            ) from None
        return SimpleNamespace(**data)

    def selection(self, scope, identifier, folders, notes):
        paths = {k: hierarchy(folders, k) for k in folders}
        if scope == "workspace":
            title = "Entire workspace"
        elif scope == "folder" and identifier in folders:
            title = "Folder · " + " / ".join(n for _, n in paths[identifier])
            notes = {
                k: v
                for k, v in notes.items()
                if any(i == identifier for i, _ in paths.get(v["folder_id"], ()))
            }
            paths = {
                k: v
                for k, v in paths.items()
                if any(i == identifier for i, _ in v)
                or (k, folders[k]["name"]) in paths[identifier]
            }
        elif scope == "note" and identifier in notes:
            selected = notes[identifier]
            title = (
                "Note · "
                + selected["title"]
                + " · revision "
                + str(selected["revision"])
            )
            notes = {identifier: selected}
            paths = {k: paths[k] for k, _ in paths.get(selected["folder_id"], ())}
        else:
            raise Conflict(CHANGED)
        return paths, notes, title

    def preview(self, scope, identifier, cancel):
        paths, notes, title = self.selection(scope, identifier, *self.tree(cancel))
        images = {}
        for key, summary in notes.items():
            note = self.note(summary, cancel)
            images[key] = sorted(set(references(note.document_json)))
        return Preview(
            self.state.partition, scope, identifier, paths, notes, images, title
        )

    def guard_note(self, plan, key):
        summary = plan.notes[key]
        note = self.note(summary, self.drive.cancel)
        paths, _ = self.tree(self.drive.cancel)
        parent = summary["folder_id"]
        if (
            hierarchy(paths, parent) != plan.folders.get(parent, ())
            or sorted(set(references(note.document_json))) != plan.images[key]
        ):
            raise Conflict(CHANGED)
        return note

    def guard_folder(self, path):
        folders, _ = self.tree(self.drive.cancel)
        if hierarchy(folders, path[-1][0]) != path:
            raise Conflict(CHANGED)

    def begin(self, cancel):
        self.drive = Drive(self.connection, self.grant, cancel)
        self.drive.guard()
        try:
            home = self.drive.get("root")
        except DriveError as error:
            raise DriveError(f"My Drive root lookup failed. {error}") from None
        self.lookup = ""
        self.resolved = None
        if home is None:
            self.lookup = "My Drive root lookup returned 404. "
        elif "id" not in home or home["id"] == "root":
            self.lookup = "My Drive root ID missing or unresolved. "
        else:
            try:
                self.resolved = remote_id(home["id"])
            except DriveError:
                raise DriveError(
                    "My Drive root ID unexpected. Check the account."
                ) from None
        # Keep a reservation's original fingerprint across restarts, even if
        # access to the special root changes. Never use an arbitrary parent.
        self.home = self.state.objects.get(ROOT, {}).get(
            "parent", self.resolved or "root"
        )
        if self.resolved and self.home not in ("root", self.resolved):
            raise Conflict(PLACEMENT)

    def destination_item(self, item, operation, *, recovering=False):
        """Verify the real parent before interpreting an alias in a fingerprint."""
        if item is None:
            return None
        try:
            private(item)
        except DriveError as error:
            raise Conflict(f"Export root · {operation} · {error}") from None
        parent = item["parents"][0]
        if not self.resolved:
            # The filter is limited to this app partition, not a My Drive listing.
            if item["id"] not in self.drive.inventory(
                self.state.partition, at_root=True
            ):
                raise Conflict(PLACEMENT)
            self.resolved = parent
        if parent != self.resolved:
            raise Conflict(PLACEMENT)
        if recovering:
            alias = fingerprint(item["id"], ROOT_NAME, "root", FOLDER, "", 0)
            self.home = (
                "root"
                if item.get("appProperties", {}).get("cyrHash") == alias
                else parent
            )
        if self.home not in ("root", parent):
            raise Conflict(PLACEMENT)
        return dict(item, parents=[self.home])

    def recover(self, cancel):
        """Explicit relink only. No writes to Drive and no adoption by name."""
        self.begin(cancel)
        state = self.state
        try:
            pin = state.load_pin()
            for identifier in self.drive.inventory(state.partition):
                item = self.drive.get(identifier)
                private(item)
                tags = item["appProperties"]
                key = tags["cyrKey"]
                if key == ROOT:
                    item = self.destination_item(item, "recovery", recovering=True)
                if key in state.objects:
                    raise ValueError
                record = dict(
                    id=identifier,
                    version=item["version"],
                    fingerprint=tags["cyrHash"],
                    parent=item["parents"][0],
                    revision=int(tags["cyrRevision"]),
                    sha256=item.get("sha256Checksum", ""),
                )
                verify(item, state.partition, key, record, "recovery")
                state.objects[key] = record
            if (
                not state.destination
                or inventory_hash(state.objects) != pin
                or state.objects[ROOT]["parent"] != self.home
            ):
                raise ValueError
            parents = {r["id"]: r["parent"] for r in state.objects.values()}
            for identifier in parents:
                visited = set()
                while identifier != state.destination:
                    if identifier in visited:
                        raise ValueError
                    visited.add(identifier)
                    identifier = parents[identifier]
        except (ValueError, TypeError, KeyError, OSError):
            raise DriveError(UNPAIRED) from None
        self.drive.guard()
        state.save()
        return "Verified mappings recovered. Preview again before exporting."

    def metadata(self, key, identifier):
        # Retry only reads of incomplete metadata. Never retry a mismatch as a write.
        for attempt in range(3):
            item = self.drive.get(identifier)
            if item is None:
                if attempt:
                    raise Conflict(
                        f"{object_type(key)} · metadata read · visibility lost."
                    )
                return None
            tags = item.get("appProperties")
            if (
                item.get("version")
                and isinstance(tags, dict)
                and all(
                    k in tags for k in ("cyrHash", "cyrKey", "cyrSet", "cyrRevision")
                )
                and (
                    not key.startswith(("asset:", "note:"))
                    or item.get("sha256Checksum")
                )
            ):
                break
            if attempt < 2:
                backoff(self.drive.cancel, attempt)
        return item

    def verified(self, item, key, record, operation):
        try:
            verify(item, self.state.partition, key, record, operation)
        except FolderAdvance:
            # A separate owner review can authorize only the exact version seen.
            # Recheck the whole record including the resolved parent on this GET.
            if (record["id"], item["version"]) not in self.reviewed_folders:
                raise
            record["version"] = item["version"]

    def ancestry(self, parent, operation="pre-upload"):
        while parent != self.home:
            key = self.ids[parent]
            record = self.state.objects[key]
            item = self.metadata(key, parent)
            if key == ROOT:
                item = self.destination_item(item, operation)
            self.verified(item, key, record, operation)
            parent = record["parent"]

    def reconcile(self, key, record, item, operation="resume"):
        """Only acknowledge one of the exact payloads proposed for this ID."""
        if key == ROOT:
            item = self.destination_item(item, operation)
        if record["version"]:
            self.verified(item, key, record, operation)
            return
        if item is None:
            return
        try:
            private(item)
        except DriveError as error:
            raise Conflict(f"{object_type(key)} · {operation} · {error}") from None
        previous = record["fingerprint"]
        tags = item.get("appProperties")
        actual = tags.get("cyrHash") if isinstance(tags, dict) else None
        candidate = record.copy()
        attempts = candidate.pop("attempts", {})
        if actual != previous:
            if not isinstance(actual, str) or actual not in attempts:
                raise Conflict(
                    f"{object_type(key)} · {operation} · "
                    f"appProperties.cyrHash not reserved. {DRIFT}"
                )
            candidate.update(attempts[actual], fingerprint=actual)
        verify(item, self.state.partition, key, candidate, operation)
        candidate["version"] = item["version"]
        record.clear()
        record.update(candidate)
        if actual == previous:
            self.state.save()
        else:
            self.state.save(reservation=key, replaces=previous)

    def ensure(self, key, name, parent, mime, body=None, revision=0, guard=None):
        """Reserve once and verify committed bytes before advancing."""
        self.drive.guard()
        state = self.state
        checksum = hashlib.sha256(body).hexdigest() if body is not None else ""
        record = state.objects.get(key)
        identifier = record["id"] if record else self.drive.reserve()
        expected = fingerprint(identifier, name, parent, mime, checksum, revision)
        if record:
            item = self.metadata(key, identifier)
            self.reconcile(key, record, item)
            if item:
                if record["fingerprint"] != expected:
                    raise Conflict(BLOCKED)
                return item, False
            # A 404 does not prove absence. Retry CREATE only, with the
            # original ID, and retain evidence for any delayed earlier result.
            if record["fingerprint"] != expected and expected not in record.get(
                "attempts", {}
            ):
                record.setdefault("attempts", {})[expected] = dict(
                    parent=parent, revision=revision, sha256=checksum
                )
                state.save()
        else:
            if identifier in self.ids:
                raise Conflict(
                    f"{object_type(key)} · reservation · duplicate id. {DRIFT}"
                )
            record = dict(
                id=identifier,
                version="",
                fingerprint=expected,
                parent=parent,
                revision=revision,
                sha256=checksum,
            )
            state.objects[key] = record
            self.ids[identifier] = key
            state.save(reservation=key)
        meta = dict(
            id=identifier,
            name=name,
            parents=[parent],
            mimeType=mime,
            appProperties=dict(
                cyrSet=state.partition,
                cyrKey=key,
                cyrHash=expected,
                cyrRevision=str(revision),
            ),
        )

        # files.create without parents puts this one folder directly in My Drive.
        # Every descendant still has an explicit verified app-created parent.
        if key == ROOT:
            del meta["parents"]

        def before_write():
            if self.profile.selection != self.generation:
                raise DriveError("Workspace changed. Preview again.")
            self.ancestry(parent)
            if guard:
                guard()
            self.drive.guard()

        stage = "File upload" if body is not None else "Folder creation"
        if key == ROOT:
            stage = "Destination creation"
        for attempt in range(3):
            try:
                self.drive.create(meta, body, before_write)
                accepted = True
            except Temporary:
                accepted = False
            except Conflict:
                raise
            except DriveError as error:
                raise DriveError(f"{stage} failed. {error}") from None
            try:
                item = self.metadata(key, identifier)
                if accepted and item is None:
                    # A successful create with delayed visibility needs GETs only.
                    for delay in range(2):
                        backoff(self.drive.cancel, delay)
                        item = self.metadata(key, identifier)
                        if item is not None:
                            break
                    if item is None:
                        raise DriveError(INTERRUPTED)
            except DriveError as error:
                raise DriveError(f"{stage} unconfirmed. {error}") from None
            if item is not None:
                self.reconcile(key, record, item, "post-create")
                if record["fingerprint"] != expected:
                    raise Conflict(BLOCKED)
                return item, True
            if attempt < 2:
                backoff(self.drive.cancel, attempt)
        raise DriveError(f"{stage} · {INTERRUPTED}")

    def image(self, asset, note_id):
        mime, body = self.local.read(
            f"assets/{uid(asset)}?note_id={uid(note_id)}", self.drive.cancel
        )
        if (
            mime not in ("image/png", "image/jpeg", "image/webp")
            or not body
            or len(body) > 10 * 1024 * 1024
        ):
            raise Conflict("Invalid screenshot. Check saved images before retrying.")
        return mime, body

    def export_note(self, plan, key):
        def current():
            return self.guard_note(plan, key)

        note = current()
        path = plan.folders.get(note.folder_id, ())
        folder = "folder:" + note.folder_id if note.folder_id else ROOT
        parent = self.state.objects[folder]["id"]
        mapped = self.state.objects.get("note:" + key)
        if mapped and (
            mapped["revision"] != note.revision or mapped["parent"] != parent
        ):
            # Resolve prior commits before uploading assets for a changed note.
            self.reconcile(
                "note:" + key, mapped, self.metadata("note:" + key, mapped["id"])
            )
            if mapped["version"] and (
                mapped["revision"] != note.revision or mapped["parent"] != parent
            ):
                raise Conflict(BLOCKED)
        names = [name for _, name in path]
        images = {}
        # Check every referenced asset before creating any note-specific objects.
        hashes = {}
        for asset in plan.images[key]:
            mime, body = self.image(asset, key)
            hashes[asset] = hashlib.sha256(body).digest()
            images[asset] = Screenshot(key, mime)
        render_note(note, names, images)
        if images:
            shared, _ = self.ensure(
                "assets:" + (note.folder_id or "root"),
                "_assets",
                parent,
                FOLDER,
                guard=current,
            )
            bucket, _ = self.ensure(
                "images:" + key, UUID(key).hex, shared["id"], FOLDER, guard=current
            )
            for asset, info in images.items():
                mime, body = self.image(asset, key)
                if (
                    hashes[asset] != hashlib.sha256(body).digest()
                    or info.mime_type != mime
                ):
                    raise Conflict(CHANGED)
                name = screenshot_path(key, asset, mime).split("/")[-1]
                item, _ = self.ensure(
                    "asset:" + asset, name, bucket["id"], mime, body, guard=current
                )
                link = item.get("webViewLink", "")
                if not re.fullmatch(
                    r"https://drive\.google\.com/file/d/"
                    + item["id"]
                    + r"/view(?:\?usp=(?:drivesdk|drive_link))?",
                    link,
                ):
                    raise Conflict(
                        "Private image link unavailable. Check Drive and retry."
                    )
                images[asset] = Screenshot(key, mime, link)
        markdown = render_note(note, names, images).encode()

        def before_markdown():
            for asset in images:
                ref = "asset:" + asset
                record = self.state.objects[ref]
                self.ancestry(record["parent"], "before Markdown")
                verify(
                    self.metadata(ref, record["id"]),
                    self.state.partition,
                    ref,
                    record,
                    "before Markdown",
                )
            current()

        _, created = self.ensure(
            "note:" + key,
            portable_stem(note.title, key) + ".md",
            parent,
            "text/markdown",
            markdown,
            note.revision,
            before_markdown,
        )
        current()
        return created

    def run(self, plan, cancel, progress):
        state = self.state
        if (
            plan.partition != state.partition
            or self.profile.selection != self.generation
        ):
            raise DriveError("Account or workspace changed. Preview again.")
        state.read()
        self.reviewed_folders = plan.reviewed_folders
        self.begin(cancel)
        self.ids = {r["id"]: key for key, r in state.objects.items()}
        progress(self.lookup + "Checking private destination…")
        try:
            if not state.destination and self.drive.inventory(state.partition):
                raise DriveError(DAMAGED)
            self.ensure(ROOT, ROOT_NAME, self.home, FOLDER)
        except Conflict as error:
            raise Conflict(
                self.lookup + "Destination verification failed. " + str(error)
            ) from None
        except DriveError as error:
            raise DriveError(
                self.lookup + "Destination setup · " + str(error)
            ) from None
        folders, notes = self.tree(cancel)
        buckets = {
            v["id"]: k.split(":", 1)[1]
            for k, v in state.objects.items()
            if k.startswith("images:")
        }
        for key, record in state.objects.items():
            kind, identifier = key.split(":", 1)
            if kind == "asset":
                owner = buckets.get(record["parent"])
                if owner not in notes or owner in plan.images:
                    record["stale"] = identifier not in plan.images.get(owner, [])
            if kind in ("note", "images"):
                record["stale"] = identifier not in notes
            elif kind in ("folder", "assets"):
                record["stale"] = identifier != "root" and identifier not in folders
        total = len(plan.folders) + len(plan.notes)
        pending = set(state.pending)
        blocked = set()
        issues = []
        created, skipped = set(), set()
        for index, (key, path) in enumerate(
            sorted(plan.folders.items(), key=lambda pair: len(pair[1])), 1
        ):
            progress(f"{index} / {total} · Checking folders")
            try:
                self.guard_folder(path)
                if any(i in blocked for i, _ in path):
                    raise Conflict(BLOCKED)
                parent_key = ROOT if len(path) == 1 else "folder:" + path[-2][0]
                parent = state.objects[parent_key]["id"]
                self.ensure(
                    "folder:" + key,
                    portable_stem(path[-1][1], key),
                    parent,
                    FOLDER,
                    guard=lambda p=path: self.guard_folder(p),
                )
                pending.discard("folder:" + key)
            except Conflict as error:
                blocked.add(key)
                pending.add("folder:" + key)
                issues.append((key, str(error)))
        for index, (key, note) in enumerate(plan.notes.items(), len(plan.folders) + 1):
            progress(
                f"{index} / {total} · {len(created)} new · {len(skipped)} unchanged"
            )
            check(cancel)
            pending.add("note:" + key)
            # Before each create, ensure() persists this pending key with its ID.
            # An unchanged item requires no per-note manifest write.
            state.pending = sorted(pending)
            try:
                if note["folder_id"] in blocked:
                    raise Conflict(BLOCKED)
                if self.export_note(plan, key):
                    created.add(key)
                else:
                    skipped.add(key)
                pending.discard("note:" + key)
            except Conflict as error:
                issues.append((key, str(error)))
        # Check the destination again, then compare all selected revisions.
        try:
            self.ancestry(state.destination, "final check")
        except Conflict as error:
            if issues:
                raise Conflict(f"{issues[0][1]}\n{error}") from None
            raise
        folders, notes = self.tree(cancel)
        try:
            selected, current, _ = self.selection(
                plan.scope, plan.identifier, folders, notes
            )
        except Conflict:
            selected, current = {}, {}
        for key in current.keys() - plan.notes.keys():
            pending.add("note:" + key)
            issues.append((key, CHANGED))
        for key in selected.keys() - plan.folders.keys():
            pending.add("folder:" + key)
            issues.append((key, CHANGED))
        for key, summary in plan.notes.items():
            if notes.get(key) != summary and "note:" + key not in pending:
                created.discard(key)
                skipped.discard(key)
                pending.add("note:" + key)
                issues.append((key, CHANGED))
        for key, path in plan.folders.items():
            if key not in blocked and (
                key not in folders or hierarchy(folders, key) != path
            ):
                pending.add("folder:" + key)
                issues.append((key, CHANGED))
        self.drive.guard()
        state.pending = sorted(pending)
        if not issues:
            state.last = datetime.now(timezone.utc).isoformat(timespec="seconds")
        state.save()
        result = f"{len(created)} new · {len(skipped)} unchanged"
        if issues:
            details = "\n".join(dict.fromkeys(reason for _, reason in issues))
            raise Conflict(f"{result} · {len(issues)} pending\n{details}")
        if self.lookup:
            result += " · " + self.lookup + "Placement verified via root alias."
        return "Export complete · " + result
