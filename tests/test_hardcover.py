"""Tests for Hardcover.app GraphQL integration (settings, status, shelf sync, live recommendations)."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.models import RecommendationRequest
from app.services import hardcover as hc_service
from app.services import recommender as rec_service


@pytest.fixture
def client_with_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, Database]:
    test_db = Database(db_path=tmp_path / "hardcover_test.db")
    monkeypatch.setattr(main_module, "db", test_db)
    return TestClient(main_module.app), test_db


def test_token_normalization() -> None:
    assert hc_service._normalize_token("  Bearer eyJhbGciOiJIUzI1NiJ9  ") == "eyJhbGciOiJIUzI1NiJ9"
    assert hc_service._normalize_token("bearer abc123") == "abc123"
    assert hc_service._normalize_token("hc_pat_xyz") == "hc_pat_xyz"


def test_hardcover_settings_secret_handling(client_with_db: tuple[TestClient, Database]) -> None:
    client, test_db = client_with_db

    r = client.put("/api/settings", json={"hardcover_api_key": "Bearer my-secret-token"})
    assert r.status_code == 200
    body = r.json()
    assert body["hardcover_api_key"] == ""
    assert body["hardcover_api_key_set"] is True
    assert body["hardcover_configured"] is True
    assert hc_service.get_hardcover_token(test_db) == "my-secret-token"

    # Empty string should not wipe existing secret
    r2 = client.put("/api/settings", json={"hardcover_api_key": ""})
    assert r2.status_code == 200
    assert r2.json()["hardcover_api_key_set"] is True
    assert hc_service.get_hardcover_token(test_db) == "my-secret-token"


def test_hardcover_status_and_sync(
    client_with_db: tuple[TestClient, Database],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, test_db = client_with_db
    test_db.set_settings_overrides({"hardcover_api_key": "test-token"})

    async def fake_graphql(token: str, query: str, variables: dict[str, Any] | None = None, client: Any = None) -> dict[str, Any]:
        assert token == "test-token"
        if "MeStatus" in query:
            return {"me": [{"id": 7, "username": "bookworm", "name": "Jane", "books_count": 42}]}
        if "SyncUserBooks" in query:
            return {
                "me": [
                    {
                        "username": "bookworm",
                        "user_books": [
                            {
                                "status_id": 3,
                                "rating": 5,
                                "updated_at": "2026-10-01T12:00:00Z",
                                "book": {
                                    "id": 101,
                                    "title": "The Starlight Guild",
                                    "release_date": "2026-04-15",
                                    "pages": 384,
                                    "description": "A cozy magical heist.",
                                    "cached_tags": {
                                        "Genre": [{"tag": "Fantasy", "count": 20}],
                                        "Mood": [{"tag": "Cozy", "count": 12}, {"tag": "Found Family", "count": 9}],
                                    },
                                    "image": {"url": "https://img.example/starlight.jpg"},
                                    "contributions": [{"author": {"name": "A. Writer"}}],
                                    "editions": [{"isbn_13": "9781234567897", "isbn_10": ""}],
                                },
                            },
                            {
                                "status_id": 1,
                                "rating": None,
                                "updated_at": "2026-11-01T12:00:00Z",
                                "book": {
                                    "id": 102,
                                    "title": "Midnight Blades",
                                    "release_date": "2026-08-10",
                                    "pages": 440,
                                    "description": "Enemies to lovers in a floating city.",
                                    "cached_tags": {"Genre": [{"tag": "Romantasy", "count": 15}]},
                                    "image": {"url": "https://img.example/blades.jpg"},
                                    "contributions": [{"author": {"name": "B. Author"}}],
                                    "editions": [],
                                },
                            },
                            {
                                "status_id": 5,
                                "rating": 1,
                                "updated_at": "2026-09-01T12:00:00Z",
                                "book": {
                                    "id": 103,
                                    "title": "Dull Chronicle",
                                    "release_date": "2025-01-01",
                                    "pages": 600,
                                    "description": "",
                                    "cached_tags": {},
                                    "contributions": [{"author": {"name": "C. Author"}}],
                                    "editions": [],
                                },
                            },
                        ],
                    }
                ]
            }
        raise AssertionError(f"Unexpected query: {query}")

    monkeypatch.setattr(hc_service, "_graphql", fake_graphql)

    st = client.get("/api/hardcover/status")
    assert st.status_code == 200
    assert st.json() == {
        "configured": True,
        "ok": True,
        "username": "bookworm",
        "name": "Jane",
        "books_count": 42,
    }

    sync = client.post("/api/import/hardcover")
    assert sync.status_code == 200
    res = sync.json()
    assert res["source"] == "hardcover"
    assert res["imported"] == 3
    assert res["skipped"] == 0

    books = {b["title"]: b for b in test_db.list_books()}
    assert books["The Starlight Guild"]["shelf"] == "read"
    assert books["The Starlight Guild"]["rating"] == 5
    assert books["The Starlight Guild"]["isbn"] == "9781234567897"
    assert "Fantasy" in books["The Starlight Guild"]["genres"]
    assert "Cozy" in books["The Starlight Guild"]["tropes"]
    assert books["Midnight Blades"]["shelf"] == "to-read"
    assert books["Dull Chronicle"]["shelf"] == "dnf"


@pytest.mark.anyio
async def test_recommendations_use_hardcover_without_llm_and_respect_filters(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_db = Database(db_path=tmp_path / "hc_rec.db")
    test_db.set_settings_overrides({"hardcover_api_key": "hc-token", "llm_provider": "none"})
    test_db.upsert_book({"title": "Already Read Book", "author": "Old Author", "shelf": "read"})

    this_year = date.today().year

    async def fake_graphql(token: str, query: str, variables: dict[str, Any] | None = None, client: Any = None) -> dict[str, Any]:
        if "RecentReleases" in query:
            return {
                "books": [
                    {
                        "id": 1,
                        "title": "Already Read Book",
                        "release_date": f"{this_year}-03-01",
                        "pages": 320,
                        "description": "Should be excluded.",
                        "rating": 4.8,
                        "users_count": 500,
                        "cached_tags": {"Mood": [{"tag": "Cozy Fantasy"}]},
                        "image": {"url": "https://img.example/1.jpg"},
                        "contributions": [{"author": {"name": "Old Author"}}],
                        "editions": [],
                    },
                    {
                        "id": 2,
                        "title": "Fresh Cozy Release",
                        "release_date": f"{this_year}-06-15",
                        "pages": 340,
                        "description": "A brand new cozy fantasy novel.",
                        "rating": 4.6,
                        "users_count": 250,
                        "cached_tags": {
                            "Genre": [{"tag": "Fantasy"}],
                            "Mood": [{"tag": "Cozy Fantasy"}, {"tag": "Found Family"}],
                        },
                        "image": {"url": "https://img.example/2.jpg"},
                        "contributions": [{"author": {"name": "New Author"}}],
                        "editions": [{"isbn_13": "9780000000002"}],
                    },
                    {
                        "id": 3,
                        "title": "Dark Trigger Book",
                        "release_date": f"{this_year}-05-10",
                        "pages": 350,
                        "description": "Contains cheating and gore.",
                        "rating": 4.5,
                        "users_count": 200,
                        "cached_tags": {
                            "Content Warning": [{"tag": "Cheating"}],
                        },
                        "image": {"url": "https://img.example/3.jpg"},
                        "contributions": [{"author": {"name": "Trigger Author"}}],
                        "editions": [],
                    },
                ]
            }
        return {"search": {"results": {"hits": []}}}

    async def fake_sources(*args: Any, **kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(hc_service, "_graphql", fake_graphql)
    monkeypatch.setattr(rec_service, "find_all_options", fake_sources)

    resp = await rec_service.get_recommendations(
        test_db,
        RecommendationRequest(
            tropes=["Cozy Fantasy"],
            avoid_warnings=["Cheating"],
            new_releases_only=True,
            count=4,
        ),
    )

    assert resp.provider_used == "hardcover"
    assert len(resp.recommendations) == 1
    rec = resp.recommendations[0]
    assert rec.title == "Fresh Cozy Release"
    assert rec.published_year == this_year
    assert rec.verified is True
    assert rec.cover_url == "https://img.example/2.jpg"


@pytest.mark.anyio
async def test_recommendations_feed_hardcover_into_llm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_db = Database(db_path=tmp_path / "hc_llm.db")
    test_db.set_settings_overrides(
        {"hardcover_api_key": "hc-token", "llm_provider": "openai", "openai_api_key": "sk-test"}
    )

    this_year = date.today().year
    captured_prompt: dict[str, str] = {}

    async def fake_discover(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "title": "Brand New Romantasy",
                "author": "Fresh Author",
                "isbn": "9780000000099",
                "published_year": this_year,
                "page_count": 410,
                "cover_url": "https://img.example/fresh.jpg",
                "blurb": "Dragons and banter.",
                "genres": ["Romantasy"],
                "moods": ["Enemies to Lovers"],
                "verified": True,
            }
        ]

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        captured_prompt["user"] = user_prompt
        return (
            '[{"title": "Brand New Romantasy", "author": "Fresh Author", '
            '"blurb": "Dragons and banter.", "reason": "Hits your exact tropes.", '
            '"matched_tropes": ["Enemies to Lovers"]}]'
        )

    async def fake_sources(*args: Any, **kwargs: Any) -> list[Any]:
        return []

    monkeypatch.setattr(rec_service, "discover_hardcover_candidates", fake_discover)
    monkeypatch.setattr(rec_service, "_call_llm", fake_llm)
    monkeypatch.setattr(rec_service, "find_all_options", fake_sources)

    resp = await rec_service.get_recommendations(
        test_db,
        RecommendationRequest(tropes=["Enemies to Lovers"], new_releases_only=True, count=4),
    )

    assert resp.provider_used == "openai+hardcover"
    assert "Live Hardcover New Releases" in captured_prompt["user"]
    assert "Brand New Romantasy" in captured_prompt["user"]
    assert len(resp.recommendations) == 1
    assert resp.recommendations[0].cover_url == "https://img.example/fresh.jpg"
    assert resp.recommendations[0].verified is True
