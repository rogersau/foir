"""Hermetic tests for the offline-capable in-browser EPUB reader, persistent reading
progress, quote/highlight capture, and Reading DNA feedback loop.

Uses minimal synthetic EPUB fixtures generated in memory — never real books.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.services import recommender as rec_mod
from app.services.ebook_library import save_epub_to_library
from app.services.epub_reader import parse_epub_for_reader

# Valid 1x1 PNG (68 bytes) for synthetic inline EPUB artwork testing.
_TINY_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
)


def _make_synthetic_epub() -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Lanterns of Dusk</dc:title>"
        "<dc:creator>Clara Synthetic</dc:creator>"
        "<dc:language>en</dc:language>"
        "</metadata>"
        "<manifest>"
        '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        '<item id="ch1" href="text/ch1.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="ch2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="img1" href="images/crest.png" media-type="image/png"/>'
        "</manifest>"
        "<spine>"
        '<itemref idref="ch1"/>'
        '<itemref idref="ch2"/>'
        "</spine>"
        "</package>"
    )
    nav = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops">'
        "<body><nav epub:type=\"toc\"><ol>"
        '<li><a href="text/ch1.xhtml">Chapter One: The Lantern Gate</a></li>'
        '<li><a href="text/ch2.xhtml">Chapter Two: Midnight Tea</a></li>'
        "</ol></nav></body></html>"
    )
    ch1 = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        "<head><title>Ch 1</title><style>body{color:red;}</style></head>"
        "<body>"
        "<h1>Chapter One</h1>"
        '<script>alert("xss")</script>'
        '<p onclick="evil()">"You never knock," she teased with a sharp smirk beneath the lantern glow.</p>'
        '<p>Mist drifted across the quiet stone garden while moonlight silvered the iron gate. '
        '<a href="ch2.xhtml">Continue to Chapter Two</a> and <a href="javascript:alert(1)">ignore me</a>.</p>'
        '<figure><img src="../images/crest.png" alt="House Crest" onerror="boom()"/></figure>'
        "</body></html>"
    )
    ch2 = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml">'
        "<head><title>Ch 2</title></head>"
        "<body>"
        "<h1>Chapter Two</h1>"
        "<p>He poured midnight tea beside the warm hearth, promising she would never walk through a storm alone again.</p>"
        "<p>The ache in her chest eased into a quiet, stubborn devotion that outlasted every winter.</p>"
        "</body></html>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/nav.xhtml", nav)
        zf.writestr("OEBPS/text/ch1.xhtml", ch1)
        zf.writestr("OEBPS/text/ch2.xhtml", ch2)
        zf.writestr("OEBPS/images/crest.png", _TINY_PNG)
    return buf.getvalue()


@pytest.fixture()
def reader_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    test_db = Database(db_path=tmp_path / "reader.db")
    books_dir = tmp_path / "books"
    books_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "llm_provider", "none")
    client = TestClient(main_module.app)
    return client, test_db


def test_parse_epub_sanitizes_xss_and_inlines_images() -> None:
    parsed = parse_epub_for_reader(_make_synthetic_epub())
    assert parsed["title"] == "Lanterns of Dusk"
    assert parsed["author"] == "Clara Synthetic"
    assert parsed["total_chapters"] == 2
    assert parsed["toc"][0]["title"] == "Chapter One: The Lantern Gate"
    assert parsed["toc"][1]["title"] == "Chapter Two: Midnight Tea"

    ch1_html = parsed["chapters"][0]["html"]
    # XSS payloads must be stripped
    assert "<script" not in ch1_html.lower()
    assert "onclick=" not in ch1_html.lower()
    assert "onerror=" not in ch1_html.lower()
    assert "javascript:" not in ch1_html.lower()
    # Safe literary content, paragraph anchors, internal link, and inline PNG preserved
    assert 'data-p="0"' in ch1_html
    assert 'data-chapter-index="1"' in ch1_html
    assert "data:image/png;base64," in ch1_html


def test_reader_package_progress_and_shelf_sync(reader_env) -> None:
    client, test_db = reader_env
    book = client.post(
        "/api/books",
        json={
            "title": "Lanterns of Dusk",
            "author": "Clara Synthetic",
            "shelf": "to-read",
        },
    ).json()
    save_epub_to_library(
        test_db,
        book,
        _make_synthetic_epub(),
        title="Lanterns of Dusk",
        author="Clara Synthetic",
    )

    pkg_resp = client.get(f"/api/books/{book['id']}/reader/package")
    assert pkg_resp.status_code == 200, pkg_resp.text
    pkg = pkg_resp.json()
    assert pkg["total_chapters"] == 2
    assert len(pkg["chapters"]) == 2
    assert pkg["progress"] is None

    # Save reading progress -> moves book from to-read to currently-reading & syncs %
    save_resp = client.put(
        f"/api/books/{book['id']}/reader/progress",
        json={
            "chapter_index": 1,
            "chapter_href": pkg["chapters"][1]["href"],
            "chapter_title": pkg["chapters"][1]["title"],
            "scroll_ratio": 0.45,
            "percent": 68.5,
            "anchor": "ch:1:p:1",
            "font_size": 20,
            "theme": "sepia",
            "add_reading_seconds": 180,
        },
    )
    assert save_resp.status_code == 200, save_resp.text
    prog = save_resp.json()
    assert prog["chapter_index"] == 1
    assert prog["percent"] == 68.5
    assert prog["font_size"] == 20
    assert prog["theme"] == "sepia"
    assert prog["reading_seconds"] == 180

    # Cumulative reading seconds increment on subsequent updates
    save_resp2 = client.put(
        f"/api/books/{book['id']}/reader/progress",
        json={
            "chapter_index": 1,
            "scroll_ratio": 0.75,
            "percent": 82.0,
            "add_reading_seconds": 60,
        },
    )
    assert save_resp2.status_code == 200
    assert save_resp2.json()["reading_seconds"] == 240

    refreshed_book = test_db.get_book(book["id"])
    assert refreshed_book is not None
    assert refreshed_book["shelf"] == "currently-reading"
    assert refreshed_book["progress_pct"] == 82
    assert refreshed_book["date_started"] != ""

    # Reloading reader package returns persisted progress
    pkg_after = client.get(f"/api/books/{book['id']}/reader/package").json()
    assert pkg_after["progress"]["chapter_index"] == 1
    assert pkg_after["progress"]["percent"] == 82.0


def test_highlights_capture_clippings_sync_and_reading_dna_feedback(
    reader_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, test_db = reader_env
    book = client.post(
        "/api/books",
        json={
            "title": "Lanterns of Dusk",
            "author": "Clara Synthetic",
            "shelf": "read",
            "rating": 5.0,
            "genres": ["Romantasy"],
        },
    ).json()

    create_resp = client.post(
        f"/api/books/{book['id']}/highlights",
        json={
            "chapter_index": 0,
            "chapter_title": "Chapter One: The Lantern Gate",
            "quote": '"You never knock," she teased with a sharp smirk beneath the lantern glow.',
            "note": "Loved the banter and moody lantern imagery!",
            "color": "amber",
            "mood_tags": ["Witty Banter", "Atmospheric"],
            "anchor": "ch:0:p:1",
        },
    )
    assert create_resp.status_code == 201, create_resp.text
    hl = create_resp.json()
    assert hl["color"] == "amber"
    assert hl["mood_tags"] == ["Witty Banter", "Atmospheric"]

    # Highlight is mirrored into clippings so Random Clipping & Book Detail Highlights see it
    clippings = client.get(f"/api/books/{book['id']}/clippings").json()
    assert any("lantern glow" in c["quote"] for c in clippings)

    # Update highlight note & tags
    patch_resp = client.patch(
        f"/api/books/{book['id']}/highlights/{hl['id']}",
        json={"note": "Peak witty banter", "color": "eucalyptus"},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["note"] == "Peak witty banter"
    assert patch_resp.json()["color"] == "eucalyptus"

    # Taste Profile surfaces highlight_signals and stats
    profile = client.get("/api/profile").json()
    assert profile["stats"]["highlights_count"] == 1
    assert profile["stats"]["books_highlighted"] == 1
    hs = profile["highlight_signals"]
    assert hs["total_highlights"] == 1
    assert "Witty Banter" in hs["resonance_themes"]
    assert len(hs["recent_highlights"]) == 1

    # Deterministic Reading DNA summary incorporates highlight themes
    summary_resp = client.post("/api/profile/summary")
    assert summary_resp.status_code == 200
    summary = summary_resp.json()["ai_summary"]
    assert "highlight" in summary.lower()
    assert "witty banter" in summary.lower()

    # LLM Reading DNA prompt also receives highlighted passages & reader notes
    captured_prompts: list[str] = []

    async def fake_llm(_db, _provider, _sys, user_prompt: str) -> str:
        captured_prompts.append(user_prompt)
        return "You adore sharp banter and atmospheric lantern-lit worlds."

    monkeypatch.setattr(rec_mod, "resolve_llm_provider", lambda _db: "openai")
    monkeypatch.setattr(rec_mod, "_call_llm", fake_llm)

    llm_summary = client.post("/api/profile/summary").json()["ai_summary"]
    assert "lantern-lit" in llm_summary
    assert captured_prompts
    assert "lantern glow" in captured_prompts[0]
    assert "Peak witty banter" in captured_prompts[0]

    # Deleting highlight removes it cleanly
    del_resp = client.delete(f"/api/books/{book['id']}/highlights/{hl['id']}")
    assert del_resp.status_code == 200
    assert client.get(f"/api/books/{book['id']}/highlights").json() == []


def test_service_worker_supports_offline_reader_packages(reader_env) -> None:
    client, _ = reader_env
    sw_text = client.get("/sw.js").text
    assert "foir-shell-v29" in sw_text
    assert "foir-reader-offline-v1" in sw_text
    assert "reader\\/package" in sw_text
