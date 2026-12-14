"""Tests for intelligent series detection, fuzzy matching, LLM ranking, and shelf series endpoints."""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app.db import Database
from app.main import app
from app.services.series import (
    build_series_overview,
    clean_search_title,
    compute_missing_and_next,
    detect_library_series,
    normalize_author,
    parse_series_from_title,
    unify_library_series,
)


def test_parse_series_from_title_patterns():
    assert parse_series_from_title("Shadow Princess (Zodiac Academy #4)") == ("Zodiac Academy", 4.0)
    assert parse_series_from_title("The Serpent and the Wings of Night (Crowns of Nyaxia Book 1)") == (
        "Crowns of Nyaxia",
        1.0,
    )
    assert parse_series_from_title("Reckless (The Powerless Trilogy Book 2)") == (
        "The Powerless Trilogy",
        2.0,
    )
    assert parse_series_from_title("The Awakening - Zodiac Academy 01") == ("Zodiac Academy", 1.0)
    assert parse_series_from_title("Windy City 05.0 - Rewind It Back") == ("Windy City", 5.0)
    assert parse_series_from_title("Spark of the Everflame: The Kindred's Curse Saga, Book One") == (
        "The Kindred's Curse Saga",
        1.0,
    )
    assert parse_series_from_title("House of Earth and Blood") == ("", None)


def test_normalize_author_and_clean_search_title():
    assert normalize_author("Tomforde, Liz") == "Liz Tomforde"
    assert normalize_author("Hart, Callie") == "Callie Hart"
    assert normalize_author("Maas, Sarah J.") == "Sarah J. Maas"
    # Multi-author lists must be preserved untouched
    assert normalize_author("Caroline Peckham, Susanne Valenti") == "Caroline Peckham, Susanne Valenti"

    assert clean_search_title("Shadow Princess (Zodiac Academy #4)") == "Shadow Princess"
    assert clean_search_title("Windy City 05.0 - Rewind It Back") == "Rewind It Back"
    assert clean_search_title("The Awakening - Zodiac Academy 01") == "The Awakening"
    assert (
        clean_search_title("Powerful: TikTok made me buy it! A sizzling new story set in the world of Powerless")
        == "Powerful"
    )


def test_unify_library_series_merges_variants_and_fixes_authors(tmp_path: Path):
    db = Database(tmp_path / "series.db")
    db.upsert_book(
        {
            "title": "Powerless",
            "author": "Roberts, Lauren",
            "shelf": "read",
            "series_name": "Powerless",
            "series_position": 1.0,
            "series_id": 9001,
            "series_total": 3,
        }
    )
    db.upsert_book(
        {
            "title": "Reckless (The Powerless Trilogy Book 2)",
            "author": "Lauren Roberts",
            "shelf": "read",
            "series_name": "The Powerless Trilogy",
            "series_position": 2.0,
        }
    )

    stats = unify_library_series(db)
    assert stats["authors_fixed"] == 1
    assert stats["series_merged"] == 1

    books = db.list_books()
    assert all(b["series_name"] == "Powerless" for b in books)
    assert all(b["series_id"] == 9001 for b in books)
    assert all(b["author"] == "Lauren Roberts" for b in books)


def test_compute_missing_and_next_books():
    owned = [
        {"id": 1, "title": "House of Earth and Blood", "author": "Sarah J. Maas", "shelf": "read", "series_position": 1.0},
        {"id": 2, "title": "House of Sky and Breath", "author": "Sarah J. Maas", "shelf": "to-read", "series_position": 2.0},
    ]
    catalog = [
        {"position": 1.0, "title": "House of Earth and Blood", "author": "Sarah J. Maas", "release_date": "2020-03-03"},
        {"position": 2.0, "title": "House of Sky and Breath", "author": "Sarah J. Maas", "release_date": "2022-02-15"},
        {"position": 3.0, "title": "House of Flame and Shadow", "author": "Sarah J. Maas", "release_date": "2024-01-30"},
    ]

    missing, next_book = compute_missing_and_next(owned, catalog)
    assert len(missing) == 1
    assert missing[0]["title"] == "House of Flame and Shadow"
    assert missing[0]["position"] == 3.0
    # Next up after reading #1 should be #2 (already on TBR)
    assert next_book is not None
    assert next_book["title"] == "House of Sky and Breath"
    assert next_book["in_library"] is True


def test_detect_library_series_uses_hardcover_fuzzy_and_llm_ranking(tmp_path: Path):
    db = Database(tmp_path / "detect.db")
    db.set_settings_overrides({"hardcover_api_key": "hc-test-token", "llm_provider": "ollama", "ollama_model": "qwen2.5:7b"})

    b1, _ = db.upsert_book({"title": "House of Earth and Blood", "author": "Sarah J. Maas", "shelf": "read"})
    b2, _ = db.upsert_book({"title": "Mile High", "author": "Tomforde, Liz", "shelf": "read"})
    b3, _ = db.upsert_book({"title": "Mysterious Obscure Book", "author": "Some Author", "shelf": "to-read"})

    async def fake_search_hc(_db, q, limit=6, client=None):
        ql = q.lower()
        if "house of earth" in ql:
            return [
                {
                    "title": "House of Earth and Blood",
                    "author": "Sarah J. Maas",
                    "series_name": "Crescent City",
                    "series_position": 1.0,
                    "series_id": 2211,
                    "series_total": 3,
                    "users_count": 3748,
                    "cover_url": "https://example.com/cc1.jpg",
                }
            ]
        if "mile high" in ql:
            # Ambiguous fuzzy title difference so LLM ranker is invoked
            return [
                {
                    "title": "Mile High: A Sports Romance",
                    "author": "Liz Tomforde",
                    "series_name": "Windy City",
                    "series_position": 1.0,
                    "series_id": 5555,
                    "series_total": 5,
                    "users_count": 1200,
                    "cover_url": "",
                },
                {
                    "title": "Mile High Club",
                    "author": "Different Writer",
                    "series_name": "",
                    "series_position": None,
                    "series_id": None,
                    "series_total": None,
                    "users_count": 50,
                    "cover_url": "",
                },
            ]
        return []

    async def fake_fetch_series(_db, sid, client=None):
        if sid == 2211:
            return {
                "series_id": 2211,
                "series_name": "Crescent City",
                "primary_books_count": 3,
                "books": [
                    {"position": 1.0, "title": "House of Earth and Blood", "author": "Sarah J. Maas", "release_date": "2020-03-03"},
                    {"position": 2.0, "title": "House of Sky and Breath", "author": "Sarah J. Maas", "release_date": "2022-02-15"},
                ],
            }
        return None

    async def fake_llm(_db, sys_prompt, user_prompt):
        if "match_idx" in sys_prompt:
            return {"match_idx": 0}
        return [{"id": b3["id"], "series": "Obscure Saga", "position": 2}]

    with (
        patch("app.services.series.search_hardcover_books", side_effect=fake_search_hc),
        patch("app.services.series.fetch_hardcover_series_books", side_effect=fake_fetch_series),
        patch("app.services.series._call_series_llm", side_effect=fake_llm),
    ):
        res = asyncio.run(detect_library_series(db, limit=10))

    assert res["checked"] == 3
    assert res["matched"] == 3
    assert res["llm_used"] is True

    updated1 = db.get_book(b1["id"])
    updated2 = db.get_book(b2["id"])
    updated3 = db.get_book(b3["id"])
    assert updated1["series_name"] == "Crescent City"
    assert updated1["series_position"] == 1.0
    assert updated2["series_name"] == "Windy City"
    assert updated2["author"] == "Liz Tomforde"
    assert updated3["series_name"] == "Obscure Saga"
    assert updated3["series_position"] == 2.0

    overview = build_series_overview(db)
    cc = next(g for g in overview if g["series_name"] == "Crescent City")
    assert cc["next_book"]["title"] == "House of Sky and Breath"
    assert cc["next_book"]["in_library"] is False


def test_series_api_endpoints(tmp_path: Path, monkeypatch):
    test_db = Database(tmp_path / "api_series.db")
    import app.main as main_mod

    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod.settings, "device_auth_enabled", False)
    client = TestClient(app)

    # POST /api/books auto-parses series from title & normalizes author
    r1 = client.post(
        "/api/books",
        json={"title": "Shadow Princess (Zodiac Academy #4)", "author": "Peckham, Caroline", "shelf": "read"},
    )
    assert r1.status_code == 200
    b1 = r1.json()
    assert b1["series_name"] == "Zodiac Academy"
    assert b1["series_position"] == 4.0
    assert b1["author"] == "Caroline Peckham"

    r2 = client.post(
        "/api/books",
        json={"title": "The Awakening - Zodiac Academy 01", "author": "Caroline Peckham", "shelf": "read"},
    )
    assert r2.status_code == 200
    assert r2.json()["series_name"] == "Zodiac Academy"
    assert r2.json()["series_position"] == 1.0

    # GET /api/series groups them in reading order (#1 then #4)
    rs = client.get("/api/series")
    assert rs.status_code == 200
    groups = rs.json()
    assert len(groups) == 1
    assert groups[0]["series_name"] == "Zodiac Academy"
    assert [b["series_position"] for b in groups[0]["books"]] == [1.0, 4.0]

    # PATCH /api/books/{id} updates series manually
    rp = client.patch(f"/api/books/{b1['id']}", json={"series_name": "Solaria", "series_position": 4.5})
    assert rp.status_code == 200
    assert rp.json()["series_name"] == "Solaria"
    assert rp.json()["series_position"] == 4.5


def test_opencode_cli_ndjson_parser_and_provider_resolution(tmp_path: Path):
    from app.services.recommender import _parse_opencode_json_output, resolve_llm_provider

    ndjson = "\n".join(
        [
            '{"type":"step_start","part":{"type":"step-start"}}',
            '{"type":"text","part":{"type":"text","text":"{\\"ok\\": true, \\"series\\": \\"Crescent City\\"}"}}',
            '{"type":"step_finish","part":{"type":"step-finish"}}',
        ]
    )
    assert _parse_opencode_json_output(ndjson) == '{"ok": true, "series": "Crescent City"}'

    db = Database(tmp_path / "oc.db")
    db.set_settings_overrides({"llm_provider": "opencode", "opencode_model": "opencode-go/deepseek-v4.1-flash#low"})
    assert resolve_llm_provider(db) == "opencode"


def test_training_feedback_and_jsonl_export(tmp_path: Path, monkeypatch):
    import json
    import app.main as main_mod

    test_db = Database(tmp_path / "train.db")
    monkeypatch.setattr(main_mod, "db", test_db)
    monkeypatch.setattr(main_mod.settings, "device_auth_enabled", False)
    monkeypatch.setattr(main_mod.settings, "admin_password", "")
    client = TestClient(app)

    rec_id = test_db.log_recommendation(
        {"tropes": ["Romantasy"], "mood_prompt": "Slow burn"},
        {"provider_used": "opencode", "recommendations": [{"title": "Book A"}, {"title": "Book B"}]},
    )

    r_pos = client.post(
        "/api/recommendations/feedback",
        json={"recommendation_id": rec_id, "title": "Book A", "author": "Author A", "action": "to-read"},
    )
    assert r_pos.status_code == 200
    r_neg = client.post(
        "/api/recommendations/feedback",
        json={"recommendation_id": rec_id, "title": "Book B", "author": "Author B", "action": "dismissed"},
    )
    assert r_neg.status_code == 200

    exp = client.get("/api/admin/export-training-data")
    assert exp.status_code == 200
    lines = [json.loads(line) for line in exp.text.strip().splitlines()]
    types = {row["type"] for row in lines}
    assert "recommendation_session" in types
    assert "dpo_preference_pair" in types
    dpo = next(row for row in lines if row["type"] == "dpo_preference_pair")
    assert dpo["chosen"]["title"] == "Book A"
    assert dpo["rejected"]["title"] == "Book B"


def test_series_filters_foreign_editions_box_sets_and_bogus_next_in_series(tmp_path: Path):
    from app.services.series import _is_non_english_or_junk_series_entry

    # Foreign editions and non-book junk are rejected
    for bad in (
        "Håbets tårn",
        "La Couronne de minuit (Tome 2)",
        "Die Erwählte (Band 1)",
        "Trono de cristal",
        "Il trono di ghiaccio",
        "Szklany tron",
        "Трон из стекла",
        "王座の剣",
        "Throne of Glass Box Set (Books 1-7)",
        "Throne of Glass Collection",
        "Throne of Glass Coloring Book",
        "Tower of Dawn (GraphicAudio Part 1 of 2)",
        "The World of Throne of Glass",
    ):
        assert _is_non_english_or_junk_series_entry(bad) is True, f"Should filter {bad}"

    # Real English titles must NOT be falsely filtered
    for good in (
        "Throne of Glass",
        "Crown of Midnight",
        "Heir of Fire",
        "Queen of Shadows",
        "Empire of Storms",
        "Tower of Dawn",
        "Kingdom of Ash",
        "The Assassin's Blade",
        "Waiting for You",
        "The Band I Loved",
        "The Spine of the World",
        "Regina's Crown",
    ):
        assert _is_non_english_or_junk_series_entry(good) is False, f"False positive on {good}"

    # Completed 7-book English series with cached Danish #9 + box set + GraphicAudio + stray gap #9
    owned = [
        {"id": i, "title": t, "author": "Sarah J. Maas", "shelf": "read", "series_position": float(i)}
        for i, t in enumerate(
            [
                "Throne of Glass",
                "Crown of Midnight",
                "Heir of Fire",
                "Queen of Shadows",
                "Empire of Storms",
                "Tower of Dawn",
                "Kingdom of Ash",
            ],
            start=1,
        )
    ]
    catalog = [
        {"position": 1.0, "title": "Throne of Glass", "author": "Sarah J. Maas", "users_count": 12000},
        {"position": 2.0, "title": "Crown of Midnight", "author": "Sarah J. Maas", "users_count": 11000},
        {"position": 3.0, "title": "Heir of Fire", "author": "Sarah J. Maas", "users_count": 10500},
        {"position": 4.0, "title": "Queen of Shadows", "author": "Sarah J. Maas", "users_count": 10200},
        {"position": 5.0, "title": "Empire of Storms", "author": "Sarah J. Maas", "users_count": 9800},
        {"position": 6.0, "title": "Tower of Dawn", "author": "Sarah J. Maas", "users_count": 9500},
        {"position": 7.0, "title": "Kingdom of Ash", "author": "Sarah J. Maas", "users_count": 9400},
        {"position": 8.0, "title": "Throne of Glass Box Set", "author": "Sarah J. Maas", "users_count": 200},
        {"position": 9.0, "title": "Håbets tårn", "author": "Sarah J. Maas", "users_count": 3},
        {"position": 10.0, "title": "Bonus Stray Reprint", "author": "Sarah J. Maas", "users_count": 2},
    ]

    missing, next_book = compute_missing_and_next(owned, catalog, series_total=7)
    assert missing == []
    assert next_book is None

    # End-to-end build_series_overview filters already-cached dirty series_cache rows
    db = Database(tmp_path / "tog.db")
    for b in owned:
        db.upsert_book(
            {
                "title": b["title"],
                "author": b["author"],
                "shelf": "read",
                "series_name": "Throne of Glass",
                "series_position": b["series_position"],
                "series_id": 777,
                "series_total": 7,
            }
        )
    db.upsert_series_cache("hc:777", "Throne of Glass", catalog, series_id=777)

    overview = build_series_overview(db)
    assert len(overview) == 1
    tog = overview[0]
    assert tog["series_name"] == "Throne of Glass"
    assert tog["missing_books"] == []
    assert tog["next_book"] is None
