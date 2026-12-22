"""Tests for EPUB prose formatting validation, reflow repair, and fetch integration."""

from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services.ebook_library import save_epub_to_library
from app.services.epub_quality import (
    analyze_epub_formatting,
    effective_epub_formatting_mode,
    repair_epub_formatting,
)
from app.services.epub_validation import validate_epub
from app.services.watchlist import try_download_watchlist_item
from app.sources.base import BookSource
from app.sources.registry import register_source


def _build_epub(
    title: str,
    creator: str,
    chapters: dict[str, str],
    *,
    extra_files: dict[str, bytes] | None = None,
) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    manifest_items = [
        f'<item id="ch{idx}" href="{name}" media-type="application/xhtml+xml"/>'
        for idx, name in enumerate(chapters, start=1)
    ]
    spine_items = [f'<itemref idref="ch{idx}"/>' for idx in range(1, len(chapters) + 1)]
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{creator}</dc:creator>"
        "<dc:language>en</dc:language>"
        "</metadata>"
        f"<manifest>{''.join(manifest_items)}</manifest>"
        f"<spine>{''.join(spine_items)}</spine>"
        "</package>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        for name, body in chapters.items():
            xhtml = (
                '<?xml version="1.0" encoding="utf-8"?>'
                '<html xmlns="http://www.w3.org/1999/xhtml">'
                "<head><title>Chapter</title></head>"
                f"<body>{body}</body></html>"
            )
            zf.writestr(f"OEBPS/{name}", xhtml)
        for path, payload in (extra_files or {}).items():
            zf.writestr(path, payload)
    return buf.getvalue()


def _clean_prose_epub(title: str = "Midnight Garden", creator: str = "Jane Doe") -> bytes:
    paras = [
        f'<p class="body">Chapter paragraph {i}: The wind drifted quietly over the stone garden wall while Clara checked her lantern and smiled at the dark sky.</p>'
        for i in range(60)
    ]
    return _build_epub(title, creator, {"ch1.xhtml": "\n".join(paras)})


def _broken_pdf_epub(title: str = "Midnight Garden", creator: str = "Jane Doe") -> bytes:
    parts: list[str] = []
    for i in range(30):
        # Mid-sentence paragraph break with inline italics and PDF double-spacing.
        parts.append(
            f'<p class="calibre1">Clara walked  along  the  stone  path  past  the  old  <i>lantern</i>  and  noticed  a  quiet</p>'
        )
        parts.append(
            f'<p class="calibre1">shadow moving behind the iron gate in section {i}. She paused to catch her breath.</p>'
        )
    # Also inject a few broken trailing hyphens and stray page numbers.
    for i in range(6):
        parts.append(
            '<p class="calibre1">She reached into her coat pocket and pulled out a weather-</p>'
        )
        parts.append(f'<p class="calibre1">{100 + i}</p>')
        parts.append(
            '<p class="calibre1">beaten notebook filled with handwritten maps of the valley.</p>'
        )
    return _build_epub(title, creator, {"ch1.xhtml": "\n".join(parts)})


class _MultiPayloadSource(BookSource):
    source_id = "qualtest"
    display_name = "Quality Test Source"
    supports_epub_download = True

    def __init__(self, payloads: list[tuple[str, bytes]]) -> None:
        self._payloads = payloads
        self.downloaded: list[str] = []

    async def find_options(self, query, client, db):  # type: ignore[override]
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label=f"Candidate {fid}",
                url=f"https://qualtest.example/{fid}.epub",
                file_id=fid,
                format="epub",
                can_send_to_kindle=True,
                details=query.title,
            )
            for fid, _ in self._payloads
        ]

    async def fetch_epub(self, file_id, url, client, db):  # type: ignore[override]
        self.downloaded.append(file_id)
        for fid, data in self._payloads:
            if fid == file_id:
                return data, f"{fid}.epub"
        raise FileNotFoundError(file_id)


def _unregister(source_id: str) -> None:
    from app.sources import registry as reg

    reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != source_id]


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_path = tmp_path / "foir.db"
    books_dir = tmp_path / "books"
    books_dir.mkdir(parents=True, exist_ok=True)
    db = Database(db_path)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.setattr(settings, "epub_formatting_check", "prefer_clean")
    monkeypatch.setattr(main_module, "db", db)
    yield db, books_dir
    _unregister("qualtest")


# ---------------------------------------------------------------------------
# Analyzer tests
# ---------------------------------------------------------------------------


def test_clean_prose_and_div_based_epubs_score_ok() -> None:
    report = analyze_epub_formatting(_clean_prose_epub())
    assert report.status == "ok"
    assert report.score == 100
    assert report.mid_sentence_breaks == 0
    assert report.issues == []

    # Valid Kindle/AZW3-converted EPUBs often wrap paragraphs in leaf <div> tags.
    div_paras = [
        f'<div class="s37">Paragraph {i} drifted calmly across the room while everyone listened closely to the rain outside.</div>'
        for i in range(45)
    ]
    div_epub = _build_epub("Div Book", "Some Author", {"ch1.xhtml": "\n".join(div_paras)})
    div_report = analyze_epub_formatting(div_epub)
    assert div_report.status == "ok"
    assert div_report.score == 100
    assert div_report.paragraph_count == 45


def test_false_positive_protections_poetry_texting_double_period_space_and_tiny_epub() -> None:
    # 1. Tiny synthetic test EPUB -> ok
    tiny = _build_epub("Tiny", "Author", {"c1.xhtml": "<p>hi</p>"})
    assert analyze_epub_formatting(tiny).status == "ok"

    # 2. Poetry / verse lines + lowercase text messages + two spaces after periods -> ok
    lines = [
        "<p>Beneath the silver autumn moon,</p>",
        "<p>the river sings a quiet tune,</p>",
        "<p>while shadows drift across the lawn,</p>",
        "<p>and linger softly till the dawn.</p>",
    ] * 10
    texts = [
        "<p>are you coming over tonight</p>",
        "<p>yeah grabbing snacks on my way</p>",
        "<p>bring the good chips please</p>",
    ] * 10
    two_space_periods = [
        "<p>She checked her watch.  It was already past midnight.  The street outside stood completely empty.</p>"
    ] * 35
    epub = _build_epub(
        "Mixed Style",
        "Modern Author",
        {"ch1.xhtml": "\n".join(lines + texts + two_space_periods)},
    )
    report = analyze_epub_formatting(epub)
    assert report.status == "ok"
    assert report.mid_sentence_breaks == 0
    assert report.double_space_rate == 0.0


def test_detects_mid_sentence_splits_broken_hyphens_and_stray_page_numbers() -> None:
    report = analyze_epub_formatting(_broken_pdf_epub())
    assert report.status == "poor"
    assert report.score < 60
    assert report.mid_sentence_breaks >= 30
    assert report.broken_hyphens >= 6
    assert report.stray_page_numbers >= 6
    assert report.repairable is True
    assert len(report.samples) >= 1
    assert any("break mid-sentence" in iss for iss in report.issues)


def test_detects_mojibake_and_br_wall_and_image_only() -> None:
    # Mojibake
    bad_chars = (
        "<p>She didnâ€™t know what heâ€™d saidâ€”only that the cafÃ© felt strangely cold\ufffd and empty.</p>\n"
        * 25
    )
    moji_report = analyze_epub_formatting(
        _build_epub("Garbled", "Author", {"ch1.xhtml": bad_chars})
    )
    assert moji_report.status in ("warning", "poor")
    assert moji_report.mojibake_count >= 60
    assert any("encoding" in iss.lower() or "garbled" in iss.lower() for iss in moji_report.issues)

    # <br>-only chapter wall
    br_body = "<p>" + "<br/>".join(
        f"Line {i} of a long chapter with plenty of words that never uses real paragraph markup."
        for i in range(45)
    ) + "</p>"
    br_epub = _build_epub(
        "BR Wall",
        "Author",
        {"ch1.xhtml": br_body, "ch2.xhtml": br_body, "ch3.xhtml": br_body},
    )
    br_report = analyze_epub_formatting(br_epub)
    assert br_report.status == "poor"
    assert br_report.br_wall_chapters == 3

    # Image-only scanned-PDF EPUB (>= 500 KB images, < 250 words)
    fake_imgs = {f"OEBPS/img/page_{i}.jpg": bytes([i % 256]) * 95_000 for i in range(6)}
    scan_epub = _build_epub(
        "Scanned PDF",
        "Author",
        {"ch1.xhtml": '<p><img src="img/page_0.jpg" alt=""/></p>'},
        extra_files=fake_imgs,
    )
    scan_report = analyze_epub_formatting(scan_epub)
    assert scan_report.image_only is True
    assert scan_report.status == "poor"
    assert scan_report.repairable is False


# ---------------------------------------------------------------------------
# Repair engine tests
# ---------------------------------------------------------------------------


def test_repair_epub_formatting_fixes_pdf_splits_and_preserves_structure() -> None:
    broken = _broken_pdf_epub()
    repaired_bytes, result = repair_epub_formatting(broken)

    assert result.repaired is True
    assert result.merged_paragraphs >= 30
    assert result.rejoined_hyphens >= 6
    assert result.removed_page_numbers >= 6
    assert result.collapsed_double_spaces > 0
    assert result.before is not None and result.before.status == "poor"
    assert result.after is not None and result.after.status == "ok"
    assert result.after.score == 100
    assert result.after.mid_sentence_breaks == 0

    # Structural validation passes strict EPUB spec (mimetype first, uncompressed).
    val = validate_epub(repaired_bytes, strict=True)
    assert val.valid is True
    assert val.title == "Midnight Garden"

    # Inline formatting tags & rejoined hyphen word are preserved cleanly.
    with zipfile.ZipFile(io.BytesIO(repaired_bytes)) as zf:
        ch1 = zf.read("OEBPS/ch1.xhtml").decode("utf-8")
    assert "<i>lantern</i>" in ch1
    assert "weatherbeaten notebook" in ch1
    assert "quiet shadow moving" in ch1
    assert "Clara walked along the stone path" in ch1


def test_repair_epub_formatting_is_noop_on_clean_book() -> None:
    clean = _clean_prose_epub()
    out, result = repair_epub_formatting(clean)
    assert result.repaired is False
    assert out == clean


# ---------------------------------------------------------------------------
# Fetch pipeline, watchlist, and API endpoint tests
# ---------------------------------------------------------------------------


def test_fetch_epub_skips_messy_candidate_and_returns_clean_one(isolated_env) -> None:
    db, _books_dir = isolated_env
    src = _MultiPayloadSource(
        [
            ("bad-pdf", _broken_pdf_epub("Midnight Garden", "Jane Doe")),
            ("clean-retail", _clean_prose_epub("Midnight Garden", "Jane Doe")),
        ]
    )
    register_source(src)

    client = TestClient(main_module.app)
    resp = client.get(
        "/api/fetch-epub",
        params={"title": "Midnight Garden", "author": "Jane Doe", "source": "qualtest", "save": "true"},
    )
    assert resp.status_code == 200
    assert src.downloaded == ["bad-pdf", "clean-retail"]
    assert resp.headers["X-FOIR-Formatting-Status"] == "ok"
    assert resp.headers["X-FOIR-Formatting-Score"] == "100"
    assert "clean-retail" in resp.headers["X-FOIR-Candidate"]


def test_fetch_epub_fallback_in_prefer_clean_vs_reject_in_strict_mode(isolated_env) -> None:
    db, _books_dir = isolated_env
    src = _MultiPayloadSource(
        [("only-bad", _broken_pdf_epub("Midnight Garden", "Jane Doe"))]
    )
    register_source(src)
    client = TestClient(main_module.app)

    # Default prefer_clean falls back to the only available copy with warning headers.
    resp = client.get(
        "/api/fetch-epub",
        params={"title": "Midnight Garden", "author": "Jane Doe", "source": "qualtest", "save": "true"},
    )
    assert resp.status_code == 200
    assert resp.headers["X-FOIR-Formatting-Status"] == "poor"
    assert resp.headers["X-FOIR-Formatting-Repairable"] == "1"
    assert "mid-sentence" in resp.headers["X-FOIR-Formatting-Issues"]

    # Saved book carries cached formatting metadata immediately.
    book_id = int(resp.headers["X-FOIR-Book-Id"])
    book = db.get_book(book_id)
    assert book is not None
    assert book["epub_quality_status"] == "poor"
    assert book["epub_quality_repairable"] is True

    # Strict mode rejects poor EPUBs outright.
    db.set_settings_overrides({"epub_formatting_check": "strict"})
    assert effective_epub_formatting_mode(db) == "strict"
    strict_resp = client.get(
        "/api/fetch-epub",
        params={"title": "Midnight Garden", "author": "Jane Doe", "source": "qualtest"},
    )
    assert strict_resp.status_code == 422
    body = strict_resp.json()
    assert any(t.get("status") == "formatting_issues" for t in body.get("tried", []))


def test_book_quality_repair_and_library_scan_endpoints(isolated_env) -> None:
    db, _books_dir = isolated_env
    bad_book, _ = db.upsert_book({"title": "Broken Novel", "author": "Jane Doe", "shelf": "to-read"})
    good_book, _ = db.upsert_book({"title": "Clean Novel", "author": "Jane Doe", "shelf": "to-read"})

    save_epub_to_library(
        db,
        bad_book,
        _broken_pdf_epub("Broken Novel", "Jane Doe"),
        title="Broken Novel",
        author="Jane Doe",
    )
    save_epub_to_library(
        db,
        good_book,
        _clean_prose_epub("Clean Novel", "Jane Doe"),
        title="Clean Novel",
        author="Jane Doe",
    )

    client = TestClient(main_module.app)

    # 1. Library scan finds 1 clean + 1 poor.
    scan_resp = client.post("/api/books/epub-quality/scan")
    assert scan_resp.status_code == 200
    scan_data = scan_resp.json()
    assert scan_data["total_epubs"] == 2
    assert scan_data["ok_count"] == 1
    assert scan_data["poor_count"] == 1
    assert len(scan_data["flagged"]) == 1
    assert scan_data["flagged"][0]["book_id"] == bad_book["id"]

    # 2. Quality endpoint returns detailed report + samples.
    q_resp = client.get(f"/api/books/{bad_book['id']}/epub/quality")
    assert q_resp.status_code == 200
    q_data = q_resp.json()
    assert q_data["has_epub"] is True
    assert q_data["report"]["status"] == "poor"
    assert q_data["report"]["repairable"] is True

    # 3. Repair endpoint cleans the file in place and updates the cached status.
    rep_resp = client.post(f"/api/books/{bad_book['id']}/epub/repair")
    assert rep_resp.status_code == 200
    rep_data = rep_resp.json()
    assert rep_data["repaired"] is True
    assert rep_data["merged_paragraphs"] >= 30
    assert rep_data["after"]["status"] == "ok"
    assert rep_data["book"]["epub_quality_status"] == "ok"

    # 4. Subsequent scan shows 2 clean, 0 flagged!
    scan_after = client.post("/api/books/epub-quality/scan")
    assert scan_after.status_code == 200
    assert scan_after.json()["ok_count"] == 2
    assert scan_after.json()["flagged"] == []


def test_watchlist_auto_download_prefers_clean_candidate(isolated_env) -> None:
    db, _books_dir = isolated_env
    src = _MultiPayloadSource(
        [
            ("bad-pdf", _broken_pdf_epub("Midnight Garden", "Jane Doe")),
            ("clean-retail", _clean_prose_epub("Midnight Garden", "Jane Doe")),
        ]
    )
    register_source(src)
    item, _ = db.upsert_watchlist_item(
        {"title": "Midnight Garden", "author": "Jane Doe", "status": "watching"}
    )

    async def _run() -> dict[str, Any]:
        async with httpx.AsyncClient() as client:
            return await try_download_watchlist_item(db, item, client=client)

    res = asyncio.run(_run())
    assert res["downloaded"] is True
    assert src.downloaded == ["bad-pdf", "clean-retail"]
    saved_book = db.get_book(res["book_id"])
    assert saved_book is not None
    assert saved_book["epub_quality_status"] == "ok"
