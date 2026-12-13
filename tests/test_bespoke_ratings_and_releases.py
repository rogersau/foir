"""Tests for bespoke ratings (half-stars, chillis, tears, notes), shelf sorting/tags, and Release Radar."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.main as main_mod
from app.db import Database
from app.services.profile import build_taste_profile, format_profile_for_prompt
from app.services.release_radar import check_release_radar


@pytest.fixture()
def isolated_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    test_db = Database(db_path=tmp_path / "foir_test.db")
    monkeypatch.setattr(main_mod, "db", test_db)
    client = TestClient(main_mod.app)
    return client, test_db


def test_bespoke_ratings_and_notes_crud(isolated_client):
    client, _ = isolated_client

    resp = client.post(
        "/api/books",
        json={
            "title": "Fourth Wing",
            "author": "Rebecca Yarros",
            "shelf": "currently-reading",
            "progress_pct": 40,
            "book_format": "kindle",
            "page_count": 500,
        },
    )
    assert resp.status_code == 200
    book = resp.json()
    book_id = book["id"]
    assert book["progress_pct"] == 40
    assert book["book_format"] == "kindle"

    # Update with half-star, spice, tears, would_reread, reread, custom tags, and notes
    patch_resp = client.patch(
        f"/api/books/{book_id}",
        json={
            "shelf": "read",
            "rating": 4.5,
            "spice_rating": 4,
            "tears_rating": 3,
            "would_reread": True,
            "progress_pct": 100,
            "date_started": "2026-01-02",
            "date_read": "2026-01-08",
            "reread_count": 1,
            "read_dates": ["2026-01-08", "2026-06-15"],
            "custom_tags": ["Book Hangover", "Comfort Re-read"],
            "notes": "Obsessed with the dragons and the banter.",
        },
    )
    assert patch_resp.status_code == 200
    updated = patch_resp.json()
    assert updated["rating"] == 4.5
    assert updated["spice_rating"] == 4
    assert updated["tears_rating"] == 3
    assert updated["would_reread"] is True
    assert updated["reread_count"] == 1
    assert updated["read_dates"] == ["2026-01-08", "2026-06-15"]
    assert updated["custom_tags"] == ["Book Hangover", "Comfort Re-read"]
    assert "dragons" in updated["notes"]

    # Clearing spice & stars works
    clear_resp = client.patch(
        f"/api/books/{book_id}",
        json={"rating": 0, "spice_rating": -1, "tears_rating": -1},
    )
    assert clear_resp.status_code == 200
    cleared = clear_resp.json()
    assert cleared["rating"] is None
    assert cleared["spice_rating"] is None
    assert cleared["tears_rating"] is None


def test_dnf_soft_hard_and_shelf_sorting_filtering(isolated_client):
    client, _ = isolated_client

    client.post(
        "/api/books",
        json={
            "title": "Alpha Short",
            "author": "Author A",
            "shelf": "read",
            "rating": 3.5,
            "spice_rating": 5,
            "page_count": 210,
            "book_format": "physical",
            "custom_tags": ["Beach Read"],
        },
    )
    client.post(
        "/api/books",
        json={
            "title": "Beta Chunky",
            "author": "Author B",
            "shelf": "read",
            "rating": 5.0,
            "spice_rating": 2,
            "page_count": 620,
            "book_format": "kindle",
            "custom_tags": ["Comfort Re-read", "Beach Read"],
        },
    )
    client.post(
        "/api/books",
        json={
            "title": "Gamma DNF",
            "author": "Author C",
            "shelf": "dnf",
            "dnf_type": "soft",
            "dnf_reason": "Wrong mood right now",
            "book_format": "audiobook",
        },
    )

    # Sort by spiciest
    by_spice = client.get("/api/books?sort=spice_desc").json()
    assert by_spice[0]["title"] == "Alpha Short"

    # Sort by highest rated
    by_rating = client.get("/api/books?sort=rating_desc").json()
    assert by_rating[0]["title"] == "Beta Chunky"

    # Sort by shortest first
    by_pages = client.get("/api/books?sort=pages_asc").json()
    assert by_pages[0]["title"] == "Alpha Short"

    # Filter by format
    phys = client.get("/api/books?book_format=physical").json()
    assert [b["title"] for b in phys] == ["Alpha Short"]

    # Filter by custom tag
    beach = client.get("/api/books?tag=Beach%20Read").json()
    assert len(beach) == 2

    # Custom tags endpoint
    tags = client.get("/api/books/tags").json()
    tag_map = {t["tag"]: t["count"] for t in tags}
    assert tag_map["Beach Read"] == 2
    assert tag_map["Comfort Re-read"] == 1

    # Search matches dnf_reason
    found_dnf = client.get("/api/books?search=Wrong%20mood").json()
    assert [b["title"] for b in found_dnf] == ["Gamma DNF"]
    assert found_dnf[0]["dnf_type"] == "soft"


def test_book_clippings_and_profile_prompt_integration(isolated_client):
    client, test_db = isolated_client

    b1 = client.post(
        "/api/books",
        json={
            "title": "Book Lovers",
            "author": "Emily Henry",
            "shelf": "read",
            "rating": 5.0,
            "spice_rating": 3,
            "would_reread": True,
            "date_read": "2026-03-10",
            "notes": "Elite banter and cozy small-town bookshop vibes.",
        },
    ).json()
    client.post(
        "/api/books",
        json={
            "title": "Dull Book",
            "author": "Someone Else",
            "shelf": "dnf",
            "dnf_type": "hard",
            "dnf_reason": "Too slow and zero chemistry",
        },
    )

    # Insert a Kindle clipping for Book Lovers
    test_db.upsert_clipping(
        dedup_hash="test-clip-1",
        book_title="Book Lovers (Emily Henry)",
        book_author="Emily Henry",
        quote="Sometimes, even when you start with the last page and you think you know everything, a book finds a way to surprise you.",
        metadata_line="Page 120",
    )

    clips = client.get(f"/api/books/{b1['id']}/clippings").json()
    assert len(clips) == 1
    assert "last page" in clips[0]["quote"]

    profile = build_taste_profile(test_db, year=2026)
    assert profile.year_in_review["avg_spice"] == 3.0
    prompt = format_profile_for_prompt(profile)
    assert "3🌶️" in prompt
    assert "would re-read" in prompt
    assert "Elite banter" in prompt
    assert "Too slow and zero chemistry" in prompt


@pytest.mark.asyncio
async def test_release_radar_series_next_and_author_new(isolated_client, monkeypatch: pytest.MonkeyPatch):
    client, test_db = isolated_client

    # Add Book 1 of a series + 2 books by a favorite author
    test_db.upsert_book(
        {
            "title": "Fourth Wing",
            "author": "Rebecca Yarros",
            "shelf": "read",
            "rating": 5.0,
            "series_name": "The Empyrean",
            "series_position": 1.0,
        }
    )
    test_db.upsert_book(
        {
            "title": "Beach Read",
            "author": "Emily Henry",
            "shelf": "read",
            "rating": 4.5,
        }
    )
    test_db.upsert_book(
        {
            "title": "Book Lovers",
            "author": "Emily Henry",
            "shelf": "read",
            "rating": 5.0,
        }
    )

    # Seed fresh series_cache with Book 1 & Book 2
    test_db.upsert_series_cache(
        "the empyrean",
        "The Empyrean",
        [
            {"position": 1.0, "title": "Fourth Wing", "author": "Rebecca Yarros", "release_date": "2023-05-02", "published_year": 2023},
            {"position": 2.0, "title": "Iron Flame", "author": "Rebecca Yarros", "release_date": "2023-11-07", "published_year": 2023},
        ],
        series_id=999,
    )

    # Mock Google Books fallback for Emily Henry's new release
    async def fake_google_recent(author_name: str, min_year: int, *, client: Any) -> list[dict[str, Any]]:
        if "emily henry" in author_name.lower():
            return [
                {
                    "title": "Great Big Beautiful Life",
                    "author": "Emily Henry",
                    "isbn": "9780593441299",
                    "cover_url": "",
                    "release_date": "2026-04-22",
                    "published_year": 2026,
                    "users_count": 100,
                }
            ]
        return []

    monkeypatch.setattr("app.services.release_radar.is_hardcover_configured", lambda _db: False)
    monkeypatch.setattr("app.services.release_radar._fetch_google_books_author_recent", fake_google_recent)

    summary = await check_release_radar(test_db)
    assert summary["new_alerts"] == 2
    assert summary["unread_count"] == 2

    # Fetch via API
    res = client.get("/api/releases").json()
    assert res["unread_count"] == 2
    titles = {a["title"]: a for a in res["alerts"]}
    assert "Iron Flame" in titles
    assert titles["Iron Flame"]["alert_type"] == "series_next"
    assert "Great Big Beautiful Life" in titles
    assert titles["Great Big Beautiful Life"]["alert_type"] == "author_new"

    # Mark seen
    seen_res = client.post("/api/releases/mark-seen").json()
    assert seen_res["unread_count"] == 0

    # Add series_next alert directly to TBR
    iron_id = titles["Iron Flame"]["id"]
    add_res = client.post(f"/api/releases/{iron_id}/add-tbr").json()
    assert add_res["book"]["title"] == "Iron Flame"
    assert add_res["book"]["shelf"] == "to-read"
    assert add_res["book"]["series_name"] == "The Empyrean"
    assert add_res["alert"]["status"] == "added"

    # Dismiss author_new alert
    eh_id = titles["Great Big Beautiful Life"]["id"]
    dis_res = client.post(f"/api/releases/{eh_id}/dismiss").json()
    assert dis_res["status"] == "dismissed"

    # Active list is now empty
    final_res = client.get("/api/releases").json()
    assert final_res["alerts"] == []
