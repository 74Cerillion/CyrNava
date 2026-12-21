"""Deterministic Markdown for a saved note. No filesystem or network access."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit
from uuid import UUID

from app.documents import CONTRACT, validate_document

if TYPE_CHECKING:
    from app.models import Note

_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}


@dataclass(frozen=True)
class Screenshot:
    """Metadata supplied after the caller has verified the local asset."""

    note_id: str
    mime_type: str
    view_link: str | None = None


def portable_stem(title: str, identifier: str) -> str:
    """Budget UTF-8 bytes for one path component, including suffix and extension."""
    name = unicodedata.normalize("NFC", title)
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', "-", name)
    name = " ".join(name.split()).strip(" .")
    name = name.encode()[:180].decode(errors="ignore").rstrip(" .") or "Untitled"
    if re.match(r"(?i)^(con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(\.|$)", name):
        name = "_" + name
    return f"{name}--{UUID(identifier).hex}"


def _escape(text: str) -> str:
    text = re.sub(r"([\\`*_\[\]<>~|&!#])", r"\\\1", text)
    return re.sub(
        r"(?m)^([ \t]*)(\d{1,9}[.)]|[-+=])(?=[-=]|\s|$)",
        lambda m: m[1] + m[2][:-1] + "\\" + m[2][-1],
        text,
    )


def _destination(url: str) -> str:
    return quote(url, safe=":/?#@!$&'*+,;=%-._~").replace("&", "&amp;")


def _ticks(value: str, minimum: int) -> str:
    longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
    return "`" * max(minimum, longest + 1)


def _text(text: str, styles: dict) -> str:
    if not text.strip():
        return text
    body = text.strip()
    if styles.get("code"):
        fence = _ticks(body, 1)
        pad = " " if body.startswith("`") or body.endswith("`") else ""
        rendered = fence + pad + body + pad + fence
    else:
        rendered = _escape(body)
    # Underline, alignment and colours have no portable Markdown equivalent.
    for key, marker in (("italic", "*"), ("bold", "**"), ("strike", "~~")):
        if styles.get(key):
            rendered = marker + rendered + marker
    left = len(text) - len(text.lstrip())
    return text[:left] + rendered + text[left + len(body) :]


def _inline(items: list) -> str:
    runs = []
    for item in items:
        if item["type"] == "link":
            label = _inline(item["content"]) or _escape(item["href"])
            runs.append(f"[{label}]({_destination(item['href'])})")
        else:
            styles = item.get("styles", {})
            runs.append(
                "\n".join(_text(line, styles) for line in item["text"].split("\n"))
            )
    return "".join(runs)


def screenshot_path(note_id: str, asset_id: str, mime_type: str) -> str:
    if mime_type not in _EXTENSIONS:
        raise ValueError("Unsupported screenshot type")
    return f"_assets/{UUID(note_id).hex}/{UUID(asset_id).hex}.{_EXTENSIONS[mime_type]}"


def _image(props: dict, note_id: str, assets: Mapping[str, Screenshot]) -> str:
    caption = _escape(props.get("caption", ""))
    name = _escape(props.get("name", ""))
    url = props.get("url")
    if not url:
        # An empty editor image placeholder has no associated file.
        return " ".join(filter(None, ("[Empty image]", name, caption)))
    asset_id = url.rsplit("/", 1)[1]
    asset = assets.get(asset_id)
    if asset is None or asset.note_id != note_id:
        raise ValueError("Missing or unrelated screenshot")
    path = screenshot_path(note_id, asset_id, asset.mime_type)
    lines = [f"![{name or caption or 'Screenshot'}]({path})"]
    if caption:
        lines.append(caption)
    if asset.view_link:
        link = urlsplit(asset.view_link)
        if (
            link.scheme != "https"
            or link.netloc != "drive.google.com"
            or not re.fullmatch(r"/file/d/[A-Za-z0-9_-]+/view", link.path)
            or link.fragment
            or link.query not in ("", "usp=drivesdk", "usp=drive_link")
        ):
            raise ValueError("Invalid Drive viewing link")
        lines.append(f"[View screenshot in Drive]({_destination(asset.view_link)})")
    return "  \n".join(lines)


def _prefix(text: str, prefix: str) -> str:
    return "\n".join(
        prefix + line if line else prefix.rstrip() for line in text.split("\n")
    )


def _blocks(blocks: list, note_id: str, assets: Mapping[str, Screenshot]) -> str:
    output = []
    number = 1
    for block in blocks:
        kind = block["type"]
        props = block.get("props", {})
        content = block.get("content", [])
        children = _blocks(block.get("children", []), note_id, assets)
        if kind != "numberedListItem":
            number = 1
        marker = ""
        if kind == "codeBlock":
            code = "".join(run["text"] for run in content)
            fence = _ticks(code, 3)
            language = props.get("language", "text")
            if not re.fullmatch(r"[\w.+#-]*", language):
                language = ""  # Never inject arbitrary labels into the fence.
            body = (
                fence
                + language
                + "\n"
                + code
                + ("" if code.endswith("\n") else "\n")
                + fence
            )
        elif kind == "image":
            body = _image(props, note_id, assets)
        else:
            body = _inline(content).replace("\n", "  \n")
            if kind == "heading":
                body = "#" * int(props.get("level", 1)) + " " + body
            elif kind == "bulletListItem":
                marker = "- "
            elif kind == "checkListItem":
                marker = "- "
                body = ("[x] " if props.get("checked") else "[ ] ") + body
            elif kind == "numberedListItem":
                number = props.get("start", number)
                if not 0 <= number <= 999_999_999 or int(number) != number:
                    raise ValueError("Unsupported list start")
                marker = f"{int(number)}. "
                number += 1
            elif kind == "quote":
                body = _prefix(body, "> ")
            elif kind != "paragraph":
                raise ValueError("Unsupported block")
        if marker:
            indent = " " * len(marker)
            body = marker + body.replace("\n", "\n" + indent)
            if children:
                body += "\n\n" + _prefix(children, indent)
        elif children:
            # Markdown only supports structural indentation inside lists/quotes.
            body += "\n\n" + _prefix(children, "> " if kind != "quote" else "> > ")
        output.append(body)
    return "\n\n".join(output)


def render_note(
    note: Note, folders: Sequence[str], assets: Mapping[str, Screenshot]
) -> str:
    """Render one validated saved revision, excluding drafts and opaque metadata."""
    if note.format_version != CONTRACT["format_version"]:
        raise ValueError("Unsupported note format")
    validate_document(note.document_json)
    folder = " / ".join(_escape(part) for part in folders) or "/"
    body = _blocks(note.document_json, note.id, assets)
    return (
        f"# {_escape(note.title)}\n\n"
        f"Folder: {folder}  \n"
        f"Note ID: {UUID(note.id)}  \n"
        f"Revision: {note.revision}  \n"
        f"Updated: {_escape(note.updated_at)}\n\n"
        f"{body}\n"
    )
