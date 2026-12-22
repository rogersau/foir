"""Tests for per-trope library counts (/api/tropes/counts)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database


@pytest.fixture
def tmp_db(tmp_path: Path) -> Database:
    return Database(db_path=tmp_path / "test_trope_counts.db")


def _add(db: Database, title: str, genres=None, tropes=None) -> None:
    db.upsert_book(
        {
            "title": title,
            "author": "Test Author",
            "shelf": "read",
            "genres": genres or [],
            "tropes": tropes or [],
            "source_origin": "test",
        }
    )


def test_trope_counts_exact_case_insensitive_and_per_book_dedup(tmp_db: Database) -> None:
    # Same tag in genres + tropes, differing case: counts once for this book.
    _add(tmp_db, "Alpha", genres=["Romance", "Enemies To Lovers"], tropes=["Enemies to Lovers"])
    _add(tmp_db, "Beta", genres=["Romance"], tropes=["enemies to lovers", "Slow Burn"])

    result = tmp_db.trope_counts()
    assert result["total_books"] == 2
    counts = result["counts"]
    assert counts["enemies to lovers"] == 2
    assert counts["romance"] == 2
    assert counts["slow burn"] == 1
    # Tags nobody has are absent, not zero (the picker defaults missing to 0).
    assert "only one bed" not in counts


def test_trope_counts_merge_genre_trope_aliases(tmp_db: Database) -> None:
    # Fantasy Romance is a genre for these importers, Romantasy a trope/mood.
    _add(tmp_db, "Genre Only Romantasy", genres=["Fantasy Romance"], tropes=[])
    _add(tmp_db, "Trope Only Romantasy", genres=[], tropes=["Romantasy"])
    _add(tmp_db, "Both Romantasy", genres=["Romantasy"], tropes=["Fantasy Romance"])
    # Romantic Comedy (genre) vs Funny / Rom-Com (trope chip).
    _add(tmp_db, "Rom Com Genre", genres=["Romantic Comedy"], tropes=[])
    # Why Choose (genre) vs Why Choose / Reverse Harem (trope chip).
    _add(tmp_db, "Why Choose Genre", genres=["Why Choose"], tropes=[])
    # YA abbreviation and LGBTQ genre behind the newer picker chips.
    _add(tmp_db, "YA Book", genres=["YA", "Dystopian"], tropes=[])
    _add(tmp_db, "Queer Book", genres=["LGBTQ"], tropes=["MM Romance"])

    counts = tmp_db.trope_counts()["counts"]
    assert counts["romantasy"] == 3
    assert counts["funny / rom-com"] == 1
    assert counts["why choose / reverse harem"] == 1
    assert counts["young adult"] == 1
    assert counts["dystopian"] == 1
    assert counts["lgbtq+ romance"] == 1
    assert counts["mm romance"] == 1


def test_trope_counts_do_not_merge_western_into_cowboy(tmp_db: Database) -> None:
    # "Western Romance" also tags hockey books in the live library, so it is
    # intentionally not an alias of the Cowboy chip.
    _add(tmp_db, "Western Genre Only", genres=["Western Romance"], tropes=[])
    _add(tmp_db, "Cowboy Trope", genres=[], tropes=["Cowboy / Ranch Romance"])

    counts = tmp_db.trope_counts()["counts"]
    assert counts["cowboy / ranch romance"] == 1
    assert counts["western romance"] == 1


def test_trope_counts_empty_library(tmp_db: Database) -> None:
    result = tmp_db.trope_counts()
    assert result["total_books"] == 0
    assert result["counts"] == {}


def test_trope_counts_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_db = Database(db_path=tmp_path / "api_trope_counts.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)

    _add(test_db, "Endpoint Book", genres=["Paranormal Romance"], tropes=["Romantasy"])

    res = client.get("/api/tropes/counts")
    assert res.status_code == 200
    body = res.json()
    assert body["total_books"] == 1
    assert body["counts"]["paranormal romance"] == 1
    assert body["counts"]["romantasy"] == 1


def test_trope_counts_endpoint_smart_matching_and_custom_tags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "api_trope_smart.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    client = TestClient(main_module.app)

    # Book 1: Hockey + Sports + Enemies to Lovers via title/description (no explicit tropes!)
    test_db.upsert_book(
        {
            "title": "Pucking Around: A Hockey Romance",
            "author": "Emily Rath",
            "shelf": "read",
            "genres": ["Romance"],
            "description": "Sworn enemies on the ice rink find a slow-burn sports romance.",
            "custom_tags": ["spicy favorites"],
            "source_origin": "test",
        }
    )
    # Book 2: Fae / Court Intrigue + Dragons + Magic Academy via description/series
    test_db.upsert_book(
        {
            "title": "Fourth Wing",
            "author": "Rebecca Yarros",
            "shelf": "read",
            "series_name": "The Empyrean",
            "description": "At Basgiath War College, dragon riders survive deadly trials.",
            "source_origin": "test",
        }
    )
    # Book 3: Fae + Shifters + Dark Romance + Small Town via description/custom_tags
    test_db.upsert_book(
        {
            "title": "A Court of Shadows",
            "author": "Test Author",
            "shelf": "read",
            "description": "High Fae court intrigue meets an alpha wolf shifter in a dark romance.",
            "custom_tags": ["Small Town", "Fated Mates"],
            "source_origin": "test",
        }
    )
    # Book 4: Western Romance must NOT inflate Cowboy / Ranch Romance; "Alpha" title alone must NOT trigger Omegaverse
    test_db.upsert_book(
        {
            "title": "Alpha",
            "author": "Test Author",
            "shelf": "read",
            "genres": ["Western Romance"],
            "source_origin": "test",
        }
    )

    res = client.get("/api/tropes/counts")
    assert res.status_code == 200
    body = res.json()
    assert body["total_books"] == 4
    counts = body["counts"]

    assert counts["hockey romance"] == 1
    assert counts["sports romance"] == 1
    assert counts["enemies to lovers"] == 1
    assert counts["slow burn"] == 1
    assert counts["spicy favorites"] == 1
    assert counts["dragons"] == 1
    assert counts["magic academy"] == 1
    assert counts["deadly trials"] == 1
    assert counts["fae / court intrigue"] == 1
    assert counts["shifters / wolves"] == 1
    assert counts["dark romance"] == 1
    assert counts["small town romance"] == 1
    assert counts["fated mates"] == 1

    # No false positives
    assert "cowboy / ranch romance" not in counts
    assert "omegaverse" not in counts


def test_trope_counts_mmf_sword_crossing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_db = Database(db_path=tmp_path / "api_trope_mmf.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    client = TestClient(main_module.app)

    test_db.upsert_book(
        {
            "title": "Give Me More",
            "author": "Sara Cate",
            "shelf": "read",
            "genres": ["Romance"],
            "description": "A spicy MMF romance with sword crossing.",
            "source_origin": "test",
        }
    )

    res = client.get("/api/tropes/counts")
    assert res.status_code == 200
    counts = res.json()["counts"]
    assert counts["mmf / sword crossing"] == 1

