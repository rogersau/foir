"""Tests for FOIR backend, importers, taste profile, book sources, and FastAPI endpoints."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.services.importers import (
    import_amazon_export,
    import_goodreads_csv,
    import_kindle_clippings,
    import_quick_list,
    import_storygraph_csv,
)
from app.services.profile import build_taste_profile, format_profile_for_prompt
from app.sources.amazon_kindle import AmazonKindleSource
from app.sources.base import BookQuery
from app.sources.local_folder import LocalFolderSource


@pytest.fixture
def tmp_db(tmp_path: Path) -> Database:
    return Database(db_path=tmp_path / "test_foir.db")


def test_goodreads_csv_import_and_profile(tmp_db: Database) -> None:
    csv_data = (
        "Book Id,Title,Author,ISBN,ISBN13,My Rating,Number of Pages,Year Published,"
        "Original Publication Year,Date Read,Bookshelves,Exclusive Shelf,My Review\n"
        '1,Fourth Wing,Rebecca Yarros,="1649374046",="9781649374042",5,500,2023,2023,2024/01/15,"dragons, romantasy",read,Loved it!\n'
        '2,Book Lovers,Emily Henry,="0593334833",="9780593334836",5,373,2022,2022,2024/02/10,"rom-com, banter",read,\n'
        '3,Beach Read,Emily Henry,="1984806734",="9781984806734",4,361,2020,2020,2024/03/01,"rom-com",read,\n'
        '4,Boring Book,Someone Else,="",="",1,200,2021,2021,,dnf,read,Could not finish\n'
        '5,The Night Circus,Erin Morgenstern,="",="9780385534635",0,387,2011,2011,,to-read,to-read,\n'
    ).encode("utf-8")

    res = import_goodreads_csv(tmp_db, csv_data)
    assert res.imported == 5
    assert res.skipped == 0

    # Re-importing updates rather than duplicating
    res2 = import_goodreads_csv(tmp_db, csv_data)
    assert res2.imported == 0
    assert res2.updated == 5

    books = tmp_db.list_books()
    fw = next(b for b in books if b["title"] == "Fourth Wing")
    assert fw["isbn"] == "9781649374042"
    assert fw["rating"] == 5
    assert "Romantasy" in fw["genres"]

    boring = next(b for b in books if b["title"] == "Boring Book")
    assert boring["shelf"] == "dnf"

    profile = build_taste_profile(tmp_db)
    assert profile.stats["read"] == 3
    assert profile.stats["to_read"] == 1
    assert profile.stats["dnf_or_dismissed"] == 1
    assert profile.top_authors[0]["author"] == "Emily Henry"
    assert len(profile.disliked_books) == 1

    prompt_ctx = format_profile_for_prompt(profile)
    assert "Emily Henry" in prompt_ctx
    assert "Boring Book" in prompt_ctx


def test_amazon_zip_import(tmp_db: Database) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        ownership = [
            {
                "resource": {
                    "ProductName": "A Court of Thorns and Roses (Kindle Edition)",
                    "ASIN": "B00OZP5VRS",
                    "Author": "Sarah J. Maas",
                },
                "rightType": "Download",
                "acquiredTime": "2024-04-01T12:00:00Z",
            },
            {
                "resource": {
                    "ProductName": "The New Oxford American Dictionary",
                    "ASIN": "B000DICT",
                },
                "rightType": "Dictionary",
            },
            {
                "resource": {
                    "ProductName": "Iron Flame [Kindle Edition]",
                    "ASIN": "B0C1TEST",
                    "Author": "Rebecca Yarros",
                },
                "rightType": "Download",
            },
        ]
        zf.writestr("Kindle/Digital.Content.Ownership.json", json.dumps(ownership))
        zf.writestr(
            "Kindle/Kindle.Devices.ReadingSession.csv",
            "ASIN,total_reading_millis,start_timestamp\nB00OZP5VRS,900000,2024-04-02\n",
        )

    res = import_amazon_export(tmp_db, buf.getvalue(), filename="Kindle.zip")
    assert res.imported == 2  # dictionary skipped
    titles = {b["title"] for b in tmp_db.list_books()}
    assert "A Court of Thorns and Roses" in titles
    assert "Iron Flame" in titles


def test_storygraph_clippings_and_quick_list(tmp_db: Database) -> None:
    sg = (
        "Title,Authors,ISBN/UID,Read Status,Star Rating,Last Date Read,Moods,Tags\n"
        'Legends & Lattes,Travis Baldree,9781250886088,read,4.75,2024/05/01,"lighthearted, cozy",cozy-fantasy\n'
    ).encode("utf-8")
    r1 = import_storygraph_csv(tmp_db, sg)
    assert r1.imported == 1

    clippings = (
        "The House in the Cerulean Sea (Klune, TJ)\n"
        "- Your Highlight on page 12 | Added on Monday\n\n"
        "A wonderful quote.\n"
        "==========\n"
    ).encode("utf-8")
    r2 = import_kindle_clippings(tmp_db, clippings)
    assert r2.imported == 1
    books = {b["title"]: b for b in tmp_db.list_books()}
    assert books["The House in the Cerulean Sea"]["author"] == "TJ Klune"

    r3 = import_quick_list(
        tmp_db,
        "- Emily Wilde's Encyclopaedia of Faeries - Heather Fawcett\n2. Circe by Madeline Miller\n",
        shelf="to-read",
    )
    assert r3.imported == 2


@pytest.mark.asyncio
async def test_sources_amazon_and_local_folder(tmp_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Configure Australian Amazon domain
    tmp_db.set_settings_overrides({"amazon_domain": "amazon.com.au"})
    amz = AmazonKindleSource()
    async with httpx.AsyncClient() as client:
        opts = await amz.find_options(
            BookQuery(title="Fourth Wing", author="Rebecca Yarros"), client, tmp_db
        )
    assert len(opts) == 1
    assert "amazon.com.au" in opts[0].url

    # Local EPUB folder matching & fetch
    books_dir = tmp_path / "books"
    books_dir.mkdir()
    epub_file = books_dir / "Rebecca Yarros - Fourth Wing.epub"
    epub_file.write_bytes(b"PK\x03\x04fake-epub-content")
    monkeypatch.setattr(settings, "books_dir", books_dir)

    local_src = LocalFolderSource()
    assert local_src.is_configured(tmp_db) is True
    async with httpx.AsyncClient() as client:
        local_opts = await local_src.find_options(
            BookQuery(title="Fourth Wing", author="Rebecca Yarros"), client, tmp_db
        )
        assert len(local_opts) == 1
        assert local_opts[0].can_send_to_kindle is True
        raw, fname = await local_src.fetch_epub(
            local_opts[0].file_id, "", client, tmp_db
        )
    assert raw == b"PK\x03\x04fake-epub-content"
    assert fname == "Rebecca Yarros - Fourth Wing.epub"


def test_fastapi_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_db = Database(db_path=tmp_path / "api_foir.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)

    # Index serves frontend HTML
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "FOIR" in r_home.text

    # Health check
    r_health = client.get("/api/health")
    assert r_health.status_code == 200
    assert r_health.json()["status"] == "ok"

    # Add, update, list, delete book
    created = client.post(
        "/api/books",
        json={"title": "The Starless Sea", "author": "Erin Morgenstern", "shelf": "read", "rating": 5},
    )
    assert created.status_code == 200
    book_id = created.json()["id"]

    patched = client.patch(f"/api/books/{book_id}", json={"notes": "Magical!"})
    assert patched.status_code == 200
    assert patched.json()["notes"] == "Magical!"

    # Save and verify settings masking
    r_set = client.put(
        "/api/settings",
        json={"amazon_domain": "amazon.com.au", "openai_api_key": "sk-test-secret"},
    )
    assert r_set.status_code == 200
    body = r_set.json()
    assert body["amazon_domain"] == "amazon.com.au"
    assert body["openai_api_key"] == ""
    assert body["openai_api_key_set"] is True

    # Profile preferences
    r_pref = client.put(
        "/api/profile/preferences",
        json={
            "favorite_tropes": ["Found Family", "Slow Burn"],
            "avoid_tropes": ["Love Triangle"],
            "favorite_authors": ["Erin Morgenstern"],
            "preferred_spice": "mild / fade to black",
            "preferred_pacing": "any",
            "extra_notes": "Loves atmospheric prose",
        },
    )
    assert r_pref.status_code == 200
    assert r_pref.json()["preferences"]["favorite_tropes"] == ["Found Family", "Slow Burn"]


def test_new_gift_and_discovery_features(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify PWA assets, personalization, saved moods, TBR picker, enrichment, and Year-in-Review."""
    from app.services import recommender as rec_module

    test_db = Database(db_path=tmp_path / "features_foir.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)

    # 1. PWA manifest & service worker served cleanly
    r_man = client.get("/manifest.json")
    assert r_man.status_code == 200
    assert r_man.json()["short_name"] == "FOIR"
    assert client.get("/sw.js").status_code == 200
    assert client.get("/static/icon.svg").status_code == 200
    assert client.get("/static/icon-192.png").status_code == 200

    # 2. Personalization & gift note settings
    r_pers = client.put(
        "/api/settings",
        json={
            "reader_name": "Sarah",
            "gift_note": "Merry Christmas! Enjoy your quiet reading nook.",
            "gift_note_from": "Love, Sam",
        },
    )
    assert r_pers.status_code == 200
    assert r_pers.json()["reader_name"] == "Sarah"
    assert "Merry Christmas" in r_pers.json()["gift_note"]

    # 3. Saved moods: starter presets exist + create/delete custom mood
    moods = client.get("/api/moods").json()
    assert len(moods) >= 4
    created_mood = client.post(
        "/api/moods",
        json={
            "name": "Autumn Cozy",
            "tropes": ["Cozy Fantasy", "Found Family"],
            "length_pref": "short",
            "avoid_warnings": ["Cheating", "Cliffhanger Ending"],
        },
    )
    assert created_mood.status_code == 200
    mood_id = created_mood.json()["id"]
    assert created_mood.json()["length_pref"] == "short"
    assert client.delete(f"/api/moods/{mood_id}").status_code == 200

    # 4. Year-in-Review stats
    test_db.upsert_book(
        {
            "title": "Fourth Wing",
            "author": "Rebecca Yarros",
            "shelf": "read",
            "rating": 5,
            "date_read": "2024-02-14",
            "page_count": 500,
        }
    )
    test_db.upsert_book(
        {
            "title": "Book Lovers",
            "author": "Emily Henry",
            "shelf": "read",
            "rating": 5,
            "date_read": "2024-05-03",
            "page_count": 373,
        }
    )
    test_db.upsert_book(
        {
            "title": "The Night Circus",
            "author": "Erin Morgenstern",
            "shelf": "to-read",
            "genres": ["Atmospheric", "Fantasy"],
            "cover_url": "https://example.com/nc.jpg",
            "page_count": 387,
        }
    )

    prof = client.get("/api/profile?year=2024").json()
    assert prof["reader_name"] == "Sarah"
    yir = prof["year_in_review"]
    assert yir["year"] == 2024
    assert yir["books_read"] == 2
    assert yir["pages_read"] == 873
    assert len(yir["hall_of_fame"]) == 2
    assert yir["monthly"][1]["count"] == 1  # Feb
    assert yir["monthly"][4]["count"] == 1  # May

    # 5. TBR Roulette / Pick From My TBR (mocking external source lookups cleanly)
    async def fake_find_all_options(query, client_arg, db_arg):
        return []

    monkeypatch.setattr(rec_module, "find_all_options", fake_find_all_options)
    r_tbr = client.post(
        "/api/tbr/pick",
        json={"tropes": ["Atmospheric"], "mode": "mood", "count": 2},
    )
    assert r_tbr.status_code == 200
    assert len(r_tbr.json()["recommendations"]) == 1
    assert r_tbr.json()["recommendations"][0]["title"] == "The Night Circus"

    # 6. Library enrichment backfills missing covers & genres
    async def fake_verify(client_arg, title="", author="", isbn=""):
        return {
            "title": title,
            "author": author,
            "isbn": "9781649374042",
            "published_year": 2023,
            "page_count": 500,
            "cover_url": "https://example.com/cover.jpg",
            "description": "Dragons and romance.",
            "genres": ["Romantasy"],
            "verified": True,
        }

    monkeypatch.setattr(rec_module, "verify_and_enrich_book", fake_verify)
    r_enrich = client.post("/api/books/enrich?limit=10")
    assert r_enrich.status_code == 200
    assert r_enrich.json()["enriched"] == 2
    assert r_enrich.json()["remaining"] == 0
    fw = next(b for b in test_db.list_books() if b["title"] == "Fourth Wing")
    assert fw["cover_url"] == "https://example.com/cover.jpg"
    assert "Romantasy" in fw["genres"]


def test_enrich_skips_attempted_and_partial_books(tmp_path: Path, monkeypatch) -> None:
    import app.main as main_module
    import app.services.recommender as rec_module

    test_db = Database(db_path=tmp_path / "enrich_test.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)

    for title in ("Book A", "Book B", "Book C"):
        test_db.upsert_book({"title": title, "author": "Author", "shelf": "to-read"})

    seen: list[str] = []

    async def fake_verify(client_arg, title="", author="", isbn=""):
        seen.append(title)
        if title == "Book A":
            # Partial enrichment: cover only, still missing pages and genres
            return {"cover_url": "https://example.com/a.jpg", "genres": [], "page_count": None}
        if title == "Book B":
            # No metadata found at all
            return {"cover_url": "", "genres": [], "page_count": None}
        return {
            "cover_url": "https://example.com/c.jpg",
            "description": "A fantasy novel.",
            "genres": ["Fantasy"],
            "page_count": 320,
        }

    monkeypatch.setattr(rec_module, "verify_and_enrich_book", fake_verify)

    # First batch of 2 checks Book A (partial) and Book B (empty)
    r1 = client.post("/api/books/enrich?limit=2").json()
    assert r1 == {"checked": 2, "enriched": 1, "remaining": 1, "total_needing_before": 3}

    # Second batch moves on to Book C instead of re-checking A or B
    r2 = client.post("/api/books/enrich?limit=2").json()
    assert r2 == {"checked": 1, "enriched": 1, "remaining": 0, "total_needing_before": 1}
    assert seen == ["Book A", "Book B", "Book C"]

    # Subsequent call finds nothing left to check
    r3 = client.post("/api/books/enrich?limit=2").json()
    assert r3 == {"checked": 0, "enriched": 0, "remaining": 0, "total_needing_before": 0}

    # retry=true re-queues only books still missing metadata (A and B, not C)
    seen.clear()
    r4 = client.post("/api/books/enrich?limit=10&retry=true").json()
    assert r4["checked"] == 2
    assert r4["remaining"] == 0
    assert seen == ["Book A", "Book B"]


def test_catalog_search_annotates_library_status_and_limit(tmp_path: Path, monkeypatch) -> None:
    test_db = Database(db_path=tmp_path / "catalog_search_test.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)

    saved_book, _ = test_db.upsert_book(
        {
            "title": "Fourth Wing",
            "author": "Rebecca Yarros",
            "isbn": "9781649374042",
            "shelf": "to-read",
        }
    )

    seen_limits: list[int] = []

    async def fake_search_catalog(query: str, limit: int = 8):
        seen_limits.append(limit)
        return [
            {
                "title": "Fourth Wing",
                "author": "Rebecca Yarros",
                "isbn": "9781649374042",
                "published_year": 2023,
                "page_count": 500,
                "cover_url": "",
                "description": "Dragons and war college.",
                "genres": ["Fantasy"],
            },
            {
                "title": "Iron Flame",
                "author": "Rebecca Yarros",
                "isbn": "9781649374172",
                "published_year": 2023,
                "page_count": 623,
                "cover_url": "",
                "description": "Sequel.",
                "genres": ["Fantasy"],
            },
        ][:limit]

    monkeypatch.setattr(main_module, "search_catalog", fake_search_catalog)

    resp = client.get("/api/catalog/search", params={"q": "Rebecca Yarros", "limit": 10})
    assert resp.status_code == 200
    assert seen_limits == [10]
    hits = resp.json()
    assert len(hits) == 2

    fw = hits[0]
    assert fw["title"] == "Fourth Wing"
    assert fw["library_book_id"] == saved_book["id"]
    assert fw["library_shelf"] == "to-read"
    assert fw["has_epub"] is False

    iron = hits[1]
    assert iron["title"] == "Iron Flame"
    assert "library_book_id" not in iron
    assert "library_shelf" not in iron
