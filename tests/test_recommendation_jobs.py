"""Tests for background recommendation jobs, progressive enrichment, and Gemini API."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.models import RecommendationRequest, SourceOption
from app.services import recommendation_jobs as jobs_mod
from app.services import recommender as rec_mod


@pytest.fixture
def tmp_db(tmp_path: Path) -> Database:
    return Database(db_path=tmp_path / "jobs_test.db")


def test_progressive_job_exposes_picks_before_enrichment_completes(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})

    allow_book_1 = asyncio.Event()
    allow_book_2 = asyncio.Event()
    picks_ready = asyncio.Event()

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            [
                {
                    "title": "The Dispossessed",
                    "author": "Ursula K. Le Guin",
                    "blurb": "A physicist crosses between two worlds.",
                    "reason": "Fits your hopeful sci-fi mood.",
                    "matched_tropes": ["Sci-Fi", "Found Family"],
                },
                {
                    "title": "A Psalm for the Wild-Built",
                    "author": "Becky Chambers",
                    "blurb": "A tea monk meets a curious robot.",
                    "reason": "Warm, gentle, and philosophical.",
                    "matched_tropes": ["Cozy", "Hopeful"],
                },
            ]
        )

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        picks_ready.set()
        if title == "The Dispossessed":
            await allow_book_1.wait()
            return {
                "title": title,
                "author": author,
                "isbn": "9780061054884",
                "published_year": 1974,
                "page_count": 387,
                "cover_url": "https://covers.example/dispossessed.jpg",
                "description": "Catalog blurb for The Dispossessed.",
                "genres": ["Science Fiction"],
                "verified": True,
            }
        await allow_book_2.wait()
        return {
            "title": title,
            "author": author,
            "isbn": "9781250236210",
            "published_year": 2021,
            "page_count": 160,
            "cover_url": "https://covers.example/psalm.jpg",
            "description": "Catalog blurb for Psalm.",
            "genres": ["Cozy Sci-Fi"],
            "verified": True,
        }

    async def fake_sources(query: Any, client: httpx.AsyncClient, db: Database) -> list[SourceOption]:
        return [
            SourceOption(
                source_id="amazon",
                source_name="Kindle Store",
                kind="link",
                label="Kindle Store",
                url=f"https://example.com/{query.title}",
                can_send_to_kindle=False,
            )
        ]

    monkeypatch.setattr(rec_mod, "is_hardcover_configured", lambda db: False)
    monkeypatch.setattr(rec_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(rec_mod, "find_all_options", fake_sources)

    async def scenario() -> None:
        job = jobs_mod.start_recommendation_job(
            tmp_db, RecommendationRequest(tropes=["Sci-Fi"], count=2)
        )
        assert job["status"] == "queued"

        await asyncio.wait_for(picks_ready.wait(), timeout=5.0)
        # Picks are visible immediately while both books are still enriching
        mid = tmp_db.get_recommendation_job(job["id"])
        assert mid is not None
        assert mid["status"] == "enriching"
        assert mid["total_count"] == 2
        assert mid["enriched_count"] == 0
        assert [r["title"] for r in mid["recommendations"]] == [
            "The Dispossessed",
            "A Psalm for the Wild-Built",
        ]
        assert all(r["enriching"] is True for r in mid["recommendations"])
        assert mid["recommendations"][0]["description"] == "A physicist crosses between two worlds."

        # Finish book 1 while book 2 is still enriching
        allow_book_1.set()
        for _ in range(50):
            snap = tmp_db.get_recommendation_job(job["id"])
            if snap and snap["enriched_count"] >= 1:
                break
            await asyncio.sleep(0.02)
        assert snap is not None
        assert snap["status"] == "enriching"
        assert snap["enriched_count"] == 1
        assert snap["recommendations"][0]["enriching"] is False
        assert snap["recommendations"][0]["verified"] is True
        assert snap["recommendations"][0]["cover_url"].endswith("dispossessed.jpg")
        assert len(snap["recommendations"][0]["sources"]) == 1
        assert snap["recommendations"][1]["enriching"] is True

        # Finish book 2 -> job completes and logs recommendation_history
        allow_book_2.set()
        await jobs_mod.wait_for_recommendation_jobs(timeout=5.0)

        done = tmp_db.get_recommendation_job(job["id"])
        assert done is not None
        assert done["status"] == "completed"
        assert done["enriched_count"] == 2
        assert done["recommendation_id"] is not None
        assert all(r["enriching"] is False for r in done["recommendations"])
        assert len(tmp_db.get_recent_recommendations(limit=5)) == 1

    asyncio.run(scenario())


def test_recommendation_job_api_endpoints_and_cancel(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})
    monkeypatch.setattr(main_module, "db", tmp_db)
    monkeypatch.setattr(rec_mod, "is_hardcover_configured", lambda db: False)

    async def fast_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            [
                {
                    "title": "Dune",
                    "author": "Frank Herbert",
                    "blurb": "Desert politics and giant worms.",
                    "reason": "Classic sci-fi.",
                    "matched_tropes": ["Epic"],
                }
            ]
        )

    async def fast_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": "9780441013593",
            "published_year": 1965,
            "page_count": 412,
            "cover_url": "https://covers.example/dune.jpg",
            "description": "Catalog Dune blurb.",
            "genres": ["Sci-Fi"],
            "verified": True,
        }

    async def fast_sources(query: Any, client: httpx.AsyncClient, db: Database) -> list[SourceOption]:
        return []

    monkeypatch.setattr(rec_mod, "_call_llm", fast_llm)
    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fast_verify)
    monkeypatch.setattr(rec_mod, "find_all_options", fast_sources)

    with TestClient(main_module.app) as client:
        res = client.post("/api/recommendations/jobs", json={"tropes": ["Sci-Fi"], "count": 1})
        assert res.status_code == 202
        job = res.json()
        job_id = job["id"]

        final = None
        for _ in range(50):
            poll = client.get(f"/api/recommendations/jobs/{job_id}")
            assert poll.status_code == 200
            final = poll.json()
            if final["status"] == "completed":
                break
            time.sleep(0.05)

        assert final is not None
        assert final["status"] == "completed"
        assert len(final["recommendations"]) == 1
        assert final["recommendations"][0]["title"] == "Dune"
        assert final["recommendations"][0]["verified"] is True
        assert final["recommendation_id"] is not None

        latest = client.get("/api/recommendations/jobs/latest")
        assert latest.status_code == 200
        assert latest.json()["job"] is None

        missing = client.get("/api/recommendations/jobs/does-not-exist")
        assert missing.status_code == 404

        # Cancellation endpoint on a slow job
        async def slow_llm(*args: Any, **kwargs: Any) -> str:
            await asyncio.sleep(30)
            return "[]"

        monkeypatch.setattr(rec_mod, "_call_llm", slow_llm)
        slow_res = client.post("/api/recommendations/jobs", json={"tropes": ["Slow"], "count": 1})
        assert slow_res.status_code == 202
        slow_id = slow_res.json()["id"]

        cancel_res = client.post(f"/api/recommendations/jobs/{slow_id}/cancel")
        assert cancel_res.status_code == 200
        assert cancel_res.json()["status"] == "cancelled"


def test_mark_interrupted_jobs_recovers_partial_and_fails_empty(tmp_db: Database) -> None:
    empty_job = tmp_db.create_recommendation_job("job-empty", {"count": 3})
    tmp_db.update_recommendation_job(empty_job["id"], status="running", stage="picking")

    partial_job = tmp_db.create_recommendation_job("job-partial", {"count": 1})
    tmp_db.update_recommendation_job(
        partial_job["id"],
        status="enriching",
        stage="enriching",
        provider_used="gemini",
        recommendations=[
            {
                "title": "Piranesi",
                "author": "Susanna Clarke",
                "description": "A house of infinite halls.",
                "reason": "Atmospheric mystery.",
                "matched_tropes": ["Atmospheric"],
                "enriching": True,
            }
        ],
        total_count=1,
        enriched_count=0,
    )

    reconciled = jobs_mod.mark_interrupted_recommendation_jobs(tmp_db)
    assert reconciled == 2

    j_empty = tmp_db.get_recommendation_job("job-empty")
    assert j_empty is not None
    assert j_empty["status"] == "failed"
    assert "restarted" in j_empty["error"].lower()

    j_partial = tmp_db.get_recommendation_job("job-partial")
    assert j_partial is not None
    assert j_partial["status"] == "completed"
    assert j_partial["recommendations"][0]["enriching"] is False
    assert j_partial["recommendation_id"] is not None
    assert "restarted" in j_partial["warning"].lower()


def test_call_gemini_defaults_to_flash_lite_and_falls_back_on_404(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides(
        {
            "gemini_api_key": "fake-key",
            "gemini_model": "models/gemini-2.0-flash",
        }
    )

    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if "gemini-2.0-flash" in request.url.path:
            return httpx.Response(404, json={"error": {"code": 404, "message": "retired"}})
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal thought", "thought": True},
                                {"text": '[{"title": "Dune", "author": "Frank Herbert"}]'},
                            ]
                        }
                    }
                ]
            },
        )

    real_async_client = httpx.AsyncClient

    def mock_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(rec_mod.httpx, "AsyncClient", mock_client)

    text = asyncio.run(rec_mod._call_gemini(tmp_db, "sys", "user"))
    assert text == '[{"title": "Dune", "author": "Frank Herbert"}]'
    assert len(requested_paths) == 2
    assert requested_paths[0].endswith("/models/gemini-2.0-flash:generateContent")
    assert requested_paths[1].endswith(
        f"/models/{rec_mod.DEFAULT_GEMINI_MODEL}:generateContent"
    )


def test_doom_scroll_exclude_titles_filters_repeats_and_skips_history_clutter(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})
    monkeypatch.setattr(rec_mod, "is_hardcover_configured", lambda db: False)

    captured_prompts: list[str] = []

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        captured_prompts.append(user_prompt)
        return json.dumps(
            [
                {
                    "title": "Dune (Collector's Edition)",
                    "author": "Frank Herbert",
                    "blurb": "Repeated pick that should be filtered out.",
                    "reason": "Duplicate",
                    "matched_tropes": ["Sci-Fi"],
                },
                {
                    "title": "The Left Hand of Darkness",
                    "author": "Ursula K. Le Guin",
                    "blurb": "An envoy visits a winter world.",
                    "reason": "Fresh deeper pick.",
                    "matched_tropes": ["Sci-Fi"],
                },
            ]
        )

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": "",
            "published_year": 1969,
            "page_count": 304,
            "cover_url": "",
            "description": "",
            "genres": ["Sci-Fi"],
            "verified": True,
        }

    async def fake_sources(query: Any, client: httpx.AsyncClient, db: Database) -> list[SourceOption]:
        return []

    monkeypatch.setattr(rec_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(rec_mod, "find_all_options", fake_sources)

    resp = asyncio.run(
        rec_mod.get_recommendations(
            tmp_db,
            RecommendationRequest(
                tropes=["Sci-Fi"],
                count=2,
                exclude_titles=["Dune"],
            ),
        )
    )

    assert len(captured_prompts) == 1
    assert "ALREADY SHOWN IN THIS SESSION" in captured_prompts[0]
    assert '"Dune"' in captured_prompts[0]
    assert [r.title for r in resp.recommendations] == ["The Left Hand of Darkness"]
    # Scroll-more batches don't spam the Recent Recommendation Searches drawer
    assert resp.recommendation_id is None
    assert tmp_db.get_recent_recommendations(limit=5) == []


def test_mood_prompt_prioritizes_search_skips_generic_hardcover_and_filters_author_as_title(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides(
        {
            "llm_provider": "gemini",
            "gemini_api_key": "test-key",
            "hardcover_api_key": "hc-key",
        }
    )
    tmp_db.upsert_book(
        {
            "title": "Behind the Net",
            "author": "Stephanie Archer",
            "shelf": "read",
            "rating": 5,
            "genres": ["Hockey Romance"],
            "source_origin": "test",
        }
    )

    hardcover_calls = 0

    async def fake_discover(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        nonlocal hardcover_calls
        hardcover_calls += 1
        return []

    captured: dict[str, str] = {}

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        captured["system"] = system_prompt
        captured["user"] = user_prompt
        return json.dumps(
            [
                {
                    "title": "Carissa Broadbent",
                    "author": "Carissa Broadbent",
                    "blurb": "Hallucinated author name as title.",
                    "reason": "Should be filtered out.",
                    "matched_tropes": ["Romantasy"],
                },
                {
                    "title": "Give Me More",
                    "author": "Sara Cate",
                    "blurb": "A husband, wife, and best friend explore a polyamorous MMF bond.",
                    "reason": "Hits the exact MMF sword-crossing dynamic where her boyfriends are together.",
                    "matched_tropes": ["MMF / Sword Crossing", "Spicy"],
                },
            ]
        )

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": "",
            "published_year": 2022,
            "page_count": 360,
            "cover_url": "",
            "description": "",
            "genres": ["Romance"],
            "verified": True,
        }

    async def fake_sources(query: Any, client: httpx.AsyncClient, db: Database) -> list[SourceOption]:
        return []

    monkeypatch.setattr(rec_mod, "discover_hardcover_candidates", fake_discover)
    monkeypatch.setattr(rec_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(rec_mod, "find_all_options", fake_sources)

    resp = asyncio.run(
        rec_mod.get_recommendations(
            tmp_db,
            RecommendationRequest(
                mood_prompt="When her boyfriends are boyfriends",
                use_taste_profile=True,
                count=4,
            ),
        )
    )

    assert hardcover_calls == 0
    assert resp.provider_used == "gemini"
    assert "CRITICAL PRIORITY RULE" in captured["system"]
    assert "PRIMARY SEARCH REQUEST (NON-NEGOTIABLE" in captured["user"]
    assert "When her boyfriends are boyfriends" in captured["user"]
    assert "SECONDARY tie-breaker" in captured["user"]
    assert "FINAL CHECK BEFORE RESPONDING" in captured["user"]
    assert [r.title for r in resp.recommendations] == ["Give Me More"]


def test_call_gemini_enables_google_search_and_retries_without_tools_on_400(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides(
        {
            "gemini_api_key": "fake-key",
            "gemini_model": "gemini-4-helium",
        }
    )

    seen_bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content.decode("utf-8"))
        seen_bodies.append(payload)
        if "tools" in payload:
            return httpx.Response(
                400, json={"error": {"code": 400, "message": "google_search tool unsupported"}}
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {"content": {"parts": [{"text": '[{"title": "Give Me More", "author": "Sara Cate"}]'}]}}
                ]
            },
        )

    real_async_client = httpx.AsyncClient

    def mock_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(rec_mod.httpx, "AsyncClient", mock_client)

    text = asyncio.run(rec_mod._call_gemini(tmp_db, "sys", "user", enable_search=True))
    assert "Give Me More" in text
    assert len(seen_bodies) == 2
    assert seen_bodies[0].get("tools") == [{"google_search": {}}]
    assert "tools" not in seen_bodies[1]


def test_recommendations_drop_unverified_hallucinations_and_backfill_from_overflow(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides(
        {
            "llm_provider": "gemini",
            "gemini_api_key": "test-key",
            "hardcover_api_key": "hc-key",
        }
    )

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            [
                {
                    "title": "Triple Threat",
                    "author": "K.B. Ritchie",
                    "blurb": "Totally invented book.",
                    "reason": "Hallucinated.",
                    "matched_tropes": ["MMF"],
                },
                {
                    "title": "Severance Package",
                    "author": "Evelyn Page",
                    "blurb": "Indie MMF office romance.",
                    "reason": "Verified via Hardcover.",
                    "matched_tropes": ["MMF"],
                },
                {
                    "title": "Give Me More",
                    "author": "Sara Cate",
                    "blurb": "Overflow verified book.",
                    "reason": "Backfilled from overflow.",
                    "matched_tropes": ["MMF"],
                },
            ]
        )

    async def fake_verify(
        client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = ""
    ) -> dict[str, Any]:
        if title == "Give Me More":
            return {
                "title": title,
                "author": author,
                "isbn": "9781736988992",
                "published_year": 2022,
                "page_count": 360,
                "cover_url": "https://covers.example/give-me-more.jpg",
                "description": "Verified catalog blurb.",
                "genres": ["Romance"],
                "verified": True,
            }
        # Standard catalogs miss both the hallucination and the indie book.
        return {
            "title": title,
            "author": author,
            "isbn": "",
            "published_year": None,
            "page_count": None,
            "cover_url": "",
            "description": "",
            "genres": [],
            "verified": False,
        }

    async def fake_hardcover(
        db: Database, *, title: str, author: str = "", isbn: str = "", client: Any = None
    ) -> dict[str, Any] | None:
        if title == "Severance Package" and author == "Evelyn Page":
            return {
                "title": "Severance Package",
                "author": "Evelyn Page",
                "isbn": "",
                "published_year": 2023,
                "page_count": 210,
                "cover_url": "https://covers.example/severance.jpg",
                "description": "Real indie MMF office romance.",
                "genres": ["Romance"],
            }
        return None

    async def fake_sources(query: Any, client: httpx.AsyncClient, db: Database) -> list[SourceOption]:
        return []

    monkeypatch.setattr(rec_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(rec_mod, "lookup_hardcover_book", fake_hardcover)
    monkeypatch.setattr(rec_mod, "find_all_options", fake_sources)

    resp = asyncio.run(
        rec_mod.get_recommendations(
            tmp_db,
            RecommendationRequest(
                mood_prompt="MMF billionaire office desk scene",
                count=2,
            ),
        )
    )

    assert [r.title for r in resp.recommendations] == ["Severance Package", "Give Me More"]
    assert all(r.verified for r in resp.recommendations)
    # Hallucinated book must never be cached into catalog_books.
    assert tmp_db.get_catalog_book(title="Triple Threat", author="K.B. Ritchie") is None
    assert tmp_db.get_catalog_book(title="Severance Package", author="Evelyn Page") is not None


