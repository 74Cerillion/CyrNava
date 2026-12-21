"""Synthetic saved-note export, including the installed editor's v1 fixtures."""

import json
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import pytest

from app.drive_markdown import Screenshot, portable_stem, render_note, screenshot_path
from app.models import Note

FIXTURES = json.loads(
    (Path(__file__).parent / "fixtures/blocknote_v1.json").read_text()
)
NOTE = "e4506e0d-d969-4750-9be5-dcee63b7c527"
OTHER = "e4506e0d-d969-4750-9be5-dcee63b7c528"
IMAGE = "067ce02c-839a-4865-948a-68d179104af3"
LINK = "https://drive.google.com/file/d/synthetic-example/view?usp=drivesdk"


def saved(document):
    return Note(
        id=NOTE,
        title="Field notes 日本語",
        revision=7,
        created_at="2026-01-01T00:00:00+00:00",
        updated_at="2026-02-01T12:00:00+00:00",
        folder_id=OTHER,
        format_version=1,
        document_json=document,
    )


def span(text, **styles):
    return {"type": "text", "text": text, "styles": styles}


def block(kind, text, **props):
    return {"type": kind, "content": [span(text)], "props": props}


@pytest.fixture
def nested():
    return [
        dict(
            block("heading", "Checklist", level=2, isToggleable=True),
            children=[
                dict(
                    block("bulletListItem", "Parent"),
                    children=[
                        dict(
                            block("numberedListItem", "First", start=3),
                            children=[
                                block("checkListItem", "Saved", checked=True),
                                block("checkListItem", "Pending"),
                            ],
                        ),
                        block("numberedListItem", "Second"),
                    ],
                ),
            ],
        ),
        block("quote", "Line one\nLine two"),
        block("codeBlock", "print('🚀')\n```\n", language="python"),
        {
            "type": "image",
            "props": {
                "url": "/api/assets/" + IMAGE,
                "name": "diagram[1].png",
                "caption": "Example > result",
            },
        },
    ]


def test_saved_structure_and_code(nested):
    note = saved(nested)
    original = note.model_copy(deep=True)
    images = {IMAGE: Screenshot(NOTE, "image/png", LINK)}
    output = render_note(note, ["Research", "실험"], images)
    assert output == render_note(note, ["Research", "실험"], images)
    assert note == original
    assert output.startswith("# Field notes 日本語\n\nFolder: Research / 실험")
    assert f"Note ID: {NOTE}  \nRevision: 7" in output
    assert "## Checklist\n\n> - Parent\n>\n>   3. First" in output
    assert ">      - [x] Saved\n>\n>      - [ ] Pending\n>\n>   4. Second" in output
    assert "> Line one  \n> Line two" in output
    assert "````python\nprint('🚀')\n```\n````" in output
    assert (
        rf"![diagram\[1\].png](_assets/{UUID(NOTE).hex}/{UUID(IMAGE).hex}.png)"
        in output
    )
    assert r"Example \> result" in output
    assert f"[View screenshot in Drive]({LINK})" in output
    assert "/api/assets/" not in output


@pytest.mark.parametrize("name", FIXTURES["cases"])
def test_editor_fixtures(name):
    document = deepcopy(FIXTURES["cases"][name])
    rendered = render_note(saved(document), [], {})
    if name == "image":
        assert "[Empty image]" in rendered and "Local image 日本語" in rendered
    if document[0]["type"] == "heading":
        assert "\n" + "#" * document[0]["props"]["level"] + " " in rendered

    def check_text(blocks):
        for item in blocks:
            if item["type"] == "text":
                assert item["text"].strip() in rendered.replace("\\", "")
            check_text(item.get("content", []))
            check_text(item.get("children", []))

    check_text(document)


def test_inline_escaping_and_metadata():
    paragraph = {
        "type": "paragraph",
        "metadata": "excluded",
        "content": [
            span("**literal** <tag> &amp; [x] "),
            span("bold", bold=True),
            span(" `code` ", code=True),
            span("deleted", strike=True),
            {
                "type": "link",
                "href": "https://example.invalid/a b(c)?q=1&x=2",
                "content": [span("see [label]", italic=True)],
            },
        ],
    }
    result = render_note(saved([paragraph]), [], {})
    assert r"\*\*literal\*\* \<tag\> \&amp; \[x\] **bold**" in result
    assert "`` `code` `` ~~deleted~~" in result
    assert (
        r"[*see \[label\]*](https://example.invalid/a%20b%28c%29?q=1&amp;x=2)" in result
    )
    assert "excluded" not in result


@pytest.mark.parametrize(
    "assets",
    [
        {},
        {IMAGE: Screenshot(OTHER, "image/png")},
        {IMAGE: Screenshot(NOTE, "image/svg+xml")},
        {
            IMAGE: Screenshot(
                NOTE, "image/png", "https://drive.google.com.evil.invalid/file/d/x/view"
            )
        },
        {IMAGE: Screenshot(NOTE, "image/png", LINK + "&access_token=synthetic")},
    ],
)
def test_missing_unowned_or_invalid_image_stops_export(nested, assets):
    with pytest.raises(ValueError):
        render_note(saved(nested), [], assets)


@pytest.mark.parametrize(
    "kind,ext", [("png", "png"), ("jpeg", "jpg"), ("webp", "webp")]
)
def test_relative_screenshot_without_remote_link(nested, kind, ext):
    mime = "image/" + kind
    path = screenshot_path(NOTE, IMAGE, mime)
    assert path.endswith("." + ext)
    result = render_note(saved(nested), [], {IMAGE: Screenshot(NOTE, mime)})
    assert f"]({path})" in result and "drive.google.com" not in result


def test_filenames_are_stable_and_portable():
    title = ' ..CON.txt:*/\\|?<>"\x00. '
    name = portable_stem(title, NOTE)
    assert name.startswith("_CON.txt") and name.isascii()
    assert set(name).isdisjoint('<>:"/\\|?*\x00')
    assert portable_stem("é", NOTE) == portable_stem("e\u0301", NOTE)
    assert portable_stem("Same", NOTE) != portable_stem("Same", OTHER)
    assert portable_stem("... ", NOTE).startswith("Untitled--")
    long_name = portable_stem("한🌿" * 100, NOTE)
    assert long_name.startswith("한🌿") and len((long_name + ".md").encode()) <= 255
    with pytest.raises(ValueError):
        portable_stem("Title", "../invalid")


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "file"},
        {"type": "image", "props": {"url": "file:///private"}},
        {
            "type": "paragraph",
            "content": [{"type": "link", "href": "javascript:void(0)", "content": []}],
        },
        {"type": "paragraph", "content": [span("unsupported", future=True)]},
    ],
)
def test_contract_failures_are_closed(bad):
    with pytest.raises(ValueError):
        render_note(saved([bad]), [], {})


def test_format_version_and_partial_blocks():
    note = saved([{"type": "paragraph"}])
    assert "Note ID:" in render_note(note, [], {})
    note.format_version = 2
    with pytest.raises(ValueError, match="Unsupported note format"):
        render_note(note, [], {})
