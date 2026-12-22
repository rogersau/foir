"""Hermetic tests for the /admin Library Health & Auto-Repair dashboard backend:
- Broken covers detection & auto-repair (embedded EPUB cover + catalog lookup)
- Duplicate ISBN detection (including ISBN-10 <-> ISBN-13 equivalence) & safe merge
- Series gaps detection (internal numeric + cached Hardcover) & TBR/watchlist fix
- EPUB formatting score trends & automated reflow repair
- Non-English EPUB audit, quarantine, and one-click English re-grab
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services import library_health as health_mod
from app.services.ebook_library import save_epub_to_library
from app.services.users import clear_user_db_cache
from app.sources.base import BookSource

# Synthetic cover JPEG bytes > MIN_COVER_BYTES (1024+)
_FAKE_COVER_JPEG = b"\xff\xd8\xff\xe0" + (b"\x11\x22\x33\x44" * 400) + b"\xff\xd9"


def _make_epub(
    *,
    title: str,
    author: str,
    body_html: str,
    language: str = "en",
    include_cover: bool = False,
) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    cover_manifest = (
        '<item id="cover-img" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>'
        if include_cover
        else ""
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{author}</dc:creator>"
        f"<dc:language>{language}</dc:language>"
        "</metadata>"
        "<manifest>"
        f"{cover_manifest}"
        '<item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>'
        "</manifest>"
        '<spine><itemref idref="ch1"/></spine>'
        "</package>"
    )
    xhtml = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch</title></head>'
        f"<body>{body_html}</body></html>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/ch1.xhtml", xhtml)
        if include_cover:
            zf.writestr("OEBPS/cover.jpg", _FAKE_COVER_JPEG)
    return buf.getvalue()


def _clean_english_epub(title: str, author: str, *, include_cover: bool = False) -> bytes:
    paras = [
        f"<p>Paragraph {i}: The lantern glowed softly across the stone courtyard while Elena watched the rain fall over the quiet harbor.</p>"
        for i in range(40)
    ]
    return _make_epub(
        title=title,
        author=author,
        body_html="\n".join(paras),
        language="en",
        include_cover=include_cover,
    )


def _broken_formatting_epub(title: str, author: str) -> bytes:
    parts: list[str] = []
    for i in range(28):
        parts.append(
            "<p>Clara walked  along  the  stone  path  past  the  old  lantern  and  noticed  a  quiet</p>"
        )
        parts.append(
            f"<p>shadow moving behind the iron gate in section {i}. She paused to catch her breath.</p>"
        )
    for i in range(6):
        parts.append("<p>She reached into her coat pocket and pulled out a weather-</p>")
        parts.append(f"<p>{100 + i}</p>")
        parts.append("<p>beaten notebook filled with maps of the northern valley.</p>")
    return _make_epub(title=title, author=author, body_html="\n".join(parts), language="en")


def _german_epub(title: str, author: str) -> bytes:
    paras = [
        "<p>Die Nacht war dunkel und kalt, und der Wind wehte durch die alten Gassen der Stadt. "
        "Sie schaute auf das Wasser und wusste nicht, ob sie bleiben oder gehen sollte, aber das Licht im Fenster war noch an.</p>"
        for _ in range(20)
    ]
    return _make_epub(title=title, author=author, body_html="\n".join(paras), language="de")


class _StubRegrabSource(BookSource):
    source_id = "health_regrab_stub"
    display_name = "Health Regrab Stub"
    supports_epub_download = True

    def __init__(self, payloads: list[tuple[str, bytes]]) -> None:
        self._payloads = payloads

    async def find_options(self, query, client, db):  # type: ignore[override]
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label=f"Edition {fid}",
                url=f"https://regrab.example/{fid}.epub",
                file_id=fid,
                format="epub",
                can_send_to_kindle=True,
                details=query.title,
            )
            for fid, _ in self._payloads
        ]

    async def fetch_epub(self, file_id, url, client, db):  # type: ignore[override]
        for fid, data in self._payloads:
            if fid == file_id:
                return data, f"{fid}.epub"
        raise FileNotFoundError(file_id)


def _unregister(source_id: str) -> None:
    from app.sources import registry as reg

    reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != source_id]


@pytest.fixture()
def admin_health_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    central = Database(db_path=tmp_path / "central.db")
    books_dir = tmp_path / "books"
    data_dir = tmp_path / "data"
    books_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(main_module, "db", central)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(settings, "data_dir", data_dir)
    monkeypatch.setattr(settings, "admin_password", "secret-admin-pw")
    clear_user_db_cache()
    client = TestClient(main_module.app)
    yield client, central
    clear_user_db_cache()


def _login_admin(client: TestClient) -> None:
    resp = client.post("/api/admin/login", json={"password": "secret-admin-pw"})
    assert resp.status_code == 200, resp.text


def test_library_health_requires_admin_auth(admin_health_env) -> None:
    client, _ = admin_health_env
    assert client.get("/api/admin/library-health").status_code == 401
    assert client.post("/api/admin/library-health/scan", json={}).status_code == 401
    _login_admin(client)
    resp = client.get("/api/admin/library-health")
    assert resp.status_code == 200
    assert resp.json()["summary"]["health_score"] == 100


def test_broken_covers_detection_and_auto_repair(
    admin_health_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, central = admin_health_env
    _login_admin(client)

    # Book 1: missing cover, has EPUB with embedded cover
    b1, _ = central.upsert_book(
        {"title": "Covered By Epub", "author": "Author One", "shelf": "to-read", "cover_url": ""}
    )
    save_epub_to_library(
        central,
        b1,
        _clean_english_epub("Covered By Epub", "Author One", include_cover=True),
        title="Covered By Epub",
        author="Author One",
    )

    # Book 2: disallowed URL host, repaired via catalog lookup
    b2, _ = central.upsert_book(
        {
            "title": "Catalog Cover Rescue",
            "author": "Author Two",
            "shelf": "to-read",
            "cover_url": "http://127.0.0.1/blocked.jpg",
        }
    )

    # Book 3: missing local custom cover file
    b3, _ = central.upsert_book(
        {
            "title": "Ghost Local Cover",
            "author": "Author Three",
            "shelf": "read",
            "cover_url": "/api/book-covers/99999",
        }
    )

    report = client.get("/api/admin/library-health").json()
    issues_by_id = {c["book_id"]: c["issue_type"] for c in report["broken_covers"]}
    assert issues_by_id[b1["id"]] == "missing_cover"
    assert issues_by_id[b2["id"]] == "invalid_url"
    assert issues_by_id[b3["id"]] == "missing_local_file"

    async def fake_verify(_client, *, title: str, author: str = "", isbn: str = ""):
        if title == "Catalog Cover Rescue":
            return {"cover_url": "https://covers.openlibrary.org/b/id/12345-L.jpg"}
        return {"cover_url": ""}

    monkeypatch.setattr(health_mod, "verify_and_enrich_book", fake_verify)

    repair = client.post(
        "/api/admin/library-health/repair/covers",
        json={"limit": 10},
    )
    assert repair.status_code == 200, repair.text
    body = repair.json()
    assert body["repaired"] == 2
    by_id = {r["book_id"]: r for r in body["results"]}
    assert by_id[b1["id"]]["method"] == "epub_embedded"
    assert by_id[b2["id"]]["method"] == "catalog_lookup"
    assert by_id[b2["id"]]["cover_url"] == "https://covers.openlibrary.org/b/id/12345-L.jpg"


def test_duplicate_isbn_10_13_detection_and_safe_merge(admin_health_env) -> None:
    client, central = admin_health_env
    _login_admin(client)

    # Same canonical ISBN in ISBN-10 and ISBN-13 form (different normalized titles so both exist)
    b1, _ = central.upsert_book(
        {
            "title": "The Starlit Harbor",
            "author": "Jane Writer",
            "isbn": "0306406152",
            "shelf": "read",
            "rating": 5.0,
            "notes": "Loved the ending.",
            "genres": ["Fantasy"],
        }
    )
    b2, _ = central.upsert_book(
        {
            "title": "The Starlit Harbor: Special Edition",
            "author": "Jane Writer",
            "isbn": "978-0-306-40615-7",
            "shelf": "to-read",
            "notes": "Bonus epilogue note.",
            "genres": ["Romantasy"],
            "custom_tags": ["Book Club"],
        }
    )
    # Add a reader highlight onto the duplicate book to verify it transfers to keeper!
    central.create_reader_highlight(
        book_id=b2["id"],
        book_title=b2["title"],
        book_author=b2["author"],
        quote="Every harbor keeps a lantern burning.",
    )

    report = client.get("/api/admin/library-health").json()
    assert report["summary"]["duplicate_isbn_groups_count"] == 1
    group = report["duplicate_isbns"][0]
    assert group["isbn"] == "9780306406157"
    assert group["suggested_keep_book_id"] == b1["id"]

    merge_resp = client.post(
        "/api/admin/library-health/repair/duplicates",
        json={
            "user_id": 1,
            "keep_book_id": b1["id"],
            "merge_book_ids": [b2["id"]],
        },
    )
    assert merge_resp.status_code == 200, merge_resp.text
    merged = merge_resp.json()
    assert merged["merged_count"] == 1
    kept = merged["book"]
    assert "Loved the ending." in kept["notes"]
    assert "Bonus epilogue note." in kept["notes"]
    assert "Romantasy" in kept["genres"]
    assert "Book Club" in kept["custom_tags"]
    assert central.get_book(b2["id"]) is None

    # Highlight transferred cleanly to keeper
    hl_after = central.list_reader_highlights(book_id=b1["id"])
    assert len(hl_after) == 1
    assert "lantern burning" in hl_after[0]["quote"]


def test_series_gaps_detection_and_repair(admin_health_env) -> None:
    client, central = admin_health_env
    _login_admin(client)

    central.upsert_book(
        {
            "title": "Crown of Ash",
            "author": "A. Author",
            "shelf": "read",
            "series_name": "Ember Saga",
            "series_position": 1,
            "series_total": 3,
        }
    )
    central.upsert_book(
        {
            "title": "Throne of Embers",
            "author": "A. Author",
            "shelf": "to-read",
            "series_name": "Ember Saga",
            "series_position": 3,
            "series_total": 3,
        }
    )

    report = client.get("/api/admin/library-health").json()
    assert report["summary"]["series_gaps_count"] >= 1
    gap = next(g for g in report["series_gaps"] if g["series_name"] == "Ember Saga")
    assert any(m["position"] == 2.0 for m in gap["missing_books"])

    # One-click repair to TBR
    fix_tbr = client.post(
        "/api/admin/library-health/repair/series-gap",
        json={
            "user_id": 1,
            "series_name": "Ember Saga",
            "title": "Court of Cinders",
            "author": "A. Author",
            "position": 2,
            "action": "tbr",
        },
    )
    assert fix_tbr.status_code == 200
    assert fix_tbr.json()["book_id"] is not None

    # Also test watchlist action
    fix_wl = client.post(
        "/api/admin/library-health/repair/series-gap",
        json={
            "user_id": 1,
            "series_name": "Ember Saga",
            "title": "Empire of Sparks",
            "author": "A. Author",
            "position": 4,
            "action": "watchlist",
        },
    )
    assert fix_wl.status_code == 200
    assert fix_wl.json()["watchlist_item_id"] is not None


def test_formatting_score_trends_and_batch_auto_repair(admin_health_env) -> None:
    client, central = admin_health_env
    _login_admin(client)

    book, _ = central.upsert_book(
        {"title": "Broken PDF Tale", "author": "Reflow Test", "shelf": "to-read"}
    )
    save_epub_to_library(
        central,
        book,
        _broken_formatting_epub("Broken PDF Tale", "Reflow Test"),
        title="Broken PDF Tale",
        author="Reflow Test",
    )

    scanned = client.post(
        "/api/admin/library-health/scan",
        json={"refresh_formatting": True, "scan_language": False},
    )
    assert scanned.status_code == 200
    before_report = scanned.json()
    assert before_report["formatting"]["repairable_count"] == 1
    before_score = before_report["formatting"]["flagged"][0]["score"]
    assert before_score < 85
    assert len(before_report["formatting"]["trends"]) >= 1

    repaired = client.post("/api/admin/library-health/repair/formatting", json={})
    assert repaired.status_code == 200, repaired.text
    rep_body = repaired.json()
    assert rep_body["repaired"] == 1
    assert rep_body["results"][0]["after_score"] > rep_body["results"][0]["before_score"]

    after_report = client.get("/api/admin/library-health").json()
    assert len(after_report["formatting"]["recent_repairs"]) >= 1
    assert after_report["formatting"]["recent_repairs"][0]["delta"] > 0


def test_non_english_audit_quarantine_and_one_click_english_regrab(
    admin_health_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, central = admin_health_env
    _login_admin(client)

    book, _ = central.upsert_book(
        {
            "title": "Midnight Lantern",
            "author": "Elena Author",
            "shelf": "to-read",
        }
    )
    save_epub_to_library(
        central,
        book,
        _german_epub("Midnight Lantern", "Elena Author"),
        title="Midnight Lantern",
        author="Elena Author",
    )

    # Scan detects the saved German EPUB
    audit = client.post(
        "/api/admin/library-health/scan",
        json={"scan_language": True},
    ).json()
    assert len(audit["active_non_english_epubs"]) == 1
    assert audit["active_non_english_epubs"][0]["detected_language"] == "de"

    # Quarantine removes the German EPUB and queues it for English re-grab
    q_resp = client.post(
        "/api/admin/library-health/non-english",
        json={
            "user_id": 1,
            "book_id": book["id"],
            "detected_language": "de",
            "quarantine_epub": True,
        },
    )
    assert q_resp.status_code == 201, q_resp.text
    queued = q_resp.json()
    assert queued["status"] == "pending"
    assert central.get_book(book["id"])["has_epub"] is False

    # Isolate fetch sources to stub with German candidate first, clean English candidate second
    stub = _StubRegrabSource(
        [
            ("bad-de", _german_epub("Midnight Lantern", "Elena Author")),
            ("good-en", _clean_english_epub("Midnight Lantern", "Elena Author")),
        ]
    )
    monkeypatch.setattr(health_mod, "fetch_order_sources", lambda _db: [stub])

    regrab = client.post(
        f"/api/admin/library-health/non-english/{queued['id']}/regrab"
    )
    assert regrab.status_code == 200, regrab.text
    res = regrab.json()
    assert res["success"] is True
    assert res["item"]["status"] == "regrabbed"
    assert res["book_id"] == book["id"]
    assert res["formatting_score"] >= 85
    assert central.get_book(book["id"])["has_epub"] is True
