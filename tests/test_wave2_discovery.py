"""Hermetic tests for Wave 2 discovery: swipe memory, live signals, upgraded cards,
TBR swipe mode, discovery dial, and book hangover cure.

All LLM, metadata, and source lookups are mocked: zero network calls.
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import RecommendationRequest, SwipeDeckRequest
from app.services import recommender as rec_mod
from app.services import taste_swiper as swiper_mod
from app.services.profile import (
    format_live_signals_for_prompt,
    summarize_live_signals,
)
from app.services.users import clear_user_db_cache, create_reader_user, get_user_db


@pytest.fixture()
def tmp_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Database:
    books_dir = tmp_path / "books"
    books_dir.mkdir()
    monkeypatch.setattr(settings, "books_dir", books_dir)
    db = Database(db_path=tmp_path / "wave2.db")
    monkeypatch.setattr(main_module, "db", db)
    yield db
    clear_user_db_cache()


def _configure_llm(db: Database) -> None:
    db.set_settings_overrides(
        {
            "llm_provider": "gemini",
            "gemini_api_key": "test-key",
        }
    )


def _fake_verify_factory(
    unverified_titles: set[str] | None = None,
    calls: list[str] | None = None,
):
    unverified = {t.lower() for t in (unverified_titles or set())}

    async def fake_verify(
        client: httpx.AsyncClient,
        *,
        title: str,
        author: str = "",
        isbn: str = "",
    ) -> dict[str, Any]:
        if calls is not None:
            calls.append(title)
        if title.lower() in unverified:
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
        slug = title.lower().replace(" ", "_")
        return {
            "title": title,
            "author": author,
            "isbn": isbn or f"978000000{abs(hash(title)) % 10000:04d}",
            "published_year": 2020,
            "page_count": 320,
            "cover_url": f"https://covers.example/{slug}.jpg",
            "description": f"Catalog blurb for {title}.",
            "genres": ["Fantasy"],
            "verified": True,
        }

    return fake_verify


def _fake_llm_factory(payload: Any, captured: list[tuple[str, str]]):
    async def fake_llm(
        db: Database, provider: str, system_prompt: str, user_prompt: str
    ) -> str:
        captured.append((system_prompt, user_prompt))
        return json.dumps(payload)

    return fake_llm


async def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("This call should not have happened.")


def _install_swipe_mocks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    payload: Any = None,
    unverified_titles: set[str] | None = None,
    verify_calls: list[str] | None = None,
    captured: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    prompts = captured if captured is not None else []
    if payload is not None:
        monkeypatch.setattr(swiper_mod, "_call_llm", _fake_llm_factory(payload, prompts))
    monkeypatch.setattr(
        swiper_mod,
        "verify_and_enrich_book",
        _fake_verify_factory(unverified_titles=unverified_titles, calls=verify_calls),
    )
    monkeypatch.setattr(swiper_mod, "is_hardcover_configured", lambda db: False)
    monkeypatch.setattr(swiper_mod, "schedule_swipe_pool_topup", lambda db: None)
    return prompts


def _install_recommender_mocks(
    monkeypatch: pytest.MonkeyPatch,
    *,
    payload: Any,
    captured: list[tuple[str, str]] | None = None,
) -> list[tuple[str, str]]:
    prompts = captured if captured is not None else []
    monkeypatch.setattr(rec_mod, "_call_llm", _fake_llm_factory(payload, prompts))
    monkeypatch.setattr(
        rec_mod, "verify_and_enrich_book", _fake_verify_factory()
    )
    monkeypatch.setattr(rec_mod, "is_hardcover_configured", lambda db: False)

    async def fake_sources(query: Any, client: httpx.AsyncClient, db: Database):
        return []

    monkeypatch.setattr(rec_mod, "find_all_options", fake_sources)
    return prompts


# ---------------------------------------------------------------------------
# 1. Cross-session swipe memory, cooldown vs. permanent hide, multi-user isolation
# ---------------------------------------------------------------------------


def test_swipe_vote_cooldown_hide_and_discover_memory(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    candidates = [
        {
            "title": "Voted No Book",
            "author": "Author One",
            "blurb": "A book swiped no on.",
            "tropes": ["Fantasy"],
        },
        {
            "title": "Hide Forever Book",
            "author": "Author Two",
            "blurb": "A book hidden forever.",
            "tropes": ["Fantasy"],
        },
        {
            "title": "Fresh Book",
            "author": "Author Three",
            "blurb": "A fresh unvoted book.",
            "tropes": ["Fantasy"],
        },
    ]
    _install_swipe_mocks(monkeypatch, payload=candidates)

    with TestClient(main_module.app) as client:
        no_res = client.post(
            "/api/swipe/vote",
            json={
                "title": "Voted No Book",
                "author": "Author One",
                "decision": "no",
                "tropes": ["Fantasy"],
                "vibe": "Unknown",
                "spice_level": "any",
            },
        )
        assert no_res.status_code == 200, no_res.text
        assert no_res.json()["ok"] is True
        assert no_res.json()["decision"] == "no"

        hide_res = client.post(
            "/api/swipe/vote",
            json={
                "title": "Hide Forever Book",
                "author": "Author Two",
                "decision": "hide",
                "tropes": ["Fantasy"],
                "vibe": "Nope",
                "spice_level": "any",
            },
        )
        assert hide_res.status_code == 200, hide_res.text
        assert hide_res.json()["decision"] == "hide"

    feedback = tmp_db.list_recent_recommendation_feedback(limit=20)
    assert any(
        item["action"] == "dismissed" and item["title"] == "Hide Forever Book"
        for item in feedback
    )

    req = SwipeDeckRequest(pinned_tropes=["Fantasy"], count=5)
    deck = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, req))
    titles = {c.title for c in deck.cards}
    assert "Voted No Book" not in titles
    assert "Hide Forever Book" not in titles
    assert "Fresh Book" in titles

    # Age the "no" vote past the 30-day cooldown and the hide past 90 days.
    now = datetime.now(timezone.utc)
    with tmp_db.connect() as conn:
        conn.execute(
            "UPDATE swipe_events SET created_at = ? WHERE decision = 'no'",
            ((now - timedelta(days=45)).isoformat(),),
        )
        conn.execute(
            "UPDATE swipe_events SET created_at = ? WHERE decision = 'hide'",
            ((now - timedelta(days=200)).isoformat(),),
        )

    deck2 = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, req))
    titles2 = {c.title for c in deck2.cards}
    assert "Voted No Book" in titles2
    assert "Hide Forever Book" not in titles2

    # Discover remembers the aged permanent hide forever.
    _install_recommender_mocks(monkeypatch, payload=candidates)
    rec_resp = asyncio.run(
        rec_mod.run_recommendations_pipeline(
            tmp_db, RecommendationRequest(tropes=["Fantasy"], count=3)
        )
    )
    rec_titles = {r.title for r in rec_resp.recommendations}
    assert "Hide Forever Book" not in rec_titles
    assert "Voted No Book" in rec_titles


def test_swipe_events_are_isolated_per_reader(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    friend = create_reader_user(tmp_db, display_name="Friend A")
    friend_db = get_user_db(tmp_db, int(friend["id"]))
    _configure_llm(friend_db)

    candidates = [
        {
            "title": "Friend A Secret Hide",
            "author": "Author A",
            "blurb": "Hidden only for Friend A.",
            "tropes": ["Fantasy"],
        },
        {
            "title": "Shared Discovery",
            "author": "Author B",
            "blurb": "Visible to everyone.",
            "tropes": ["Fantasy"],
        },
    ]
    _install_swipe_mocks(monkeypatch, payload=candidates)
    friend_db.record_swipe_event(
        title="Friend A Secret Hide",
        author="Author A",
        decision="hide",
        tropes=["Fantasy"],
    )

    req = SwipeDeckRequest(pinned_tropes=["Fantasy"], count=2)
    friend_deck = asyncio.run(swiper_mod.generate_swipe_deck(friend_db, req))
    assert {c.title for c in friend_deck.cards} == {"Shared Discovery"}

    stef_deck = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, req))
    assert {c.title for c in stef_deck.cards} == {
        "Friend A Secret Hide",
        "Shared Discovery",
    }


# ---------------------------------------------------------------------------
# 2. Live feedback loop signals
# ---------------------------------------------------------------------------


def test_live_signals_surface_in_profile_and_both_llm_prompts(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    tmp_db.record_swipe_event(
        title="Loved Swipe Book",
        author="Author L",
        decision="super",
        tropes=["Witty Banter"],
        vibe="Sharp rom-com",
    )
    tmp_db.record_swipe_event(
        title="Yes Swipe Book",
        author="Author Y",
        decision="yes",
        tropes=["Found Family"],
        vibe="Cozy",
    )
    tmp_db.log_recommendation_feedback(
        recommendation_id=None,
        title="Saved Feedback Book",
        author="Author S",
        action="to-read",
        book={
            "title": "Saved Feedback Book",
            "tropes": ["Dragons"],
            "genres": ["Fantasy"],
        },
    )

    signals = summarize_live_signals(tmp_db)
    assert "Witty Banter" in signals["liked_tropes"]
    assert "Found Family" in signals["liked_tropes"]
    assert "Dragons" in signals["liked_tropes"]
    for title in ("Loved Swipe Book", "Yes Swipe Book", "Saved Feedback Book"):
        assert title in signals["liked_titles"]
    assert any("Live swipe signals" in line for line in signals["prompt_lines"])

    formatted = format_live_signals_for_prompt(tmp_db)
    assert "Live swipe signals" in formatted
    assert "Witty Banter" in formatted
    assert "Dragons" in formatted

    swipe_prompts: list[tuple[str, str]] = []
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Prompt Swipe Book",
                "author": "Author P",
                "blurb": "A great fit.",
                "tropes": ["Fantasy"],
            }
        ],
        captured=swipe_prompts,
    )
    asyncio.run(
        swiper_mod.generate_swipe_deck(
            tmp_db, SwipeDeckRequest(pinned_tropes=["Fantasy"], count=2)
        )
    )
    assert len(swipe_prompts) == 1
    swipe_user_prompt = swipe_prompts[0][1]
    assert "Live feedback & swipe signals" in swipe_user_prompt
    assert "Witty Banter" in swipe_user_prompt
    assert "Dragons" in swipe_user_prompt
    assert "Loved Swipe Book" in swipe_user_prompt

    rec_prompts: list[tuple[str, str]] = []
    _install_recommender_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Prompt Discover Book",
                "author": "Author D",
                "blurb": "A great discovery.",
                "reason": "Matches your live signals.",
                "matched_tropes": ["Fantasy"],
            }
        ],
        captured=rec_prompts,
    )
    asyncio.run(
        rec_mod.run_recommendations_pipeline(
            tmp_db, RecommendationRequest(tropes=["Fantasy"], count=1)
        )
    )
    assert len(rec_prompts) == 1
    rec_user_prompt = rec_prompts[0][1]
    assert "Live feedback & swipe signals" in rec_user_prompt
    assert "Witty Banter" in rec_user_prompt
    assert "Dragons" in rec_user_prompt
    assert "Loved Swipe Book" in rec_user_prompt


# ---------------------------------------------------------------------------
# 3. Upgraded swipe cards, shared catalog cache, verification, series guard, EPUB badge
# ---------------------------------------------------------------------------


def test_upgraded_swipe_card_hydrates_and_persists_to_catalog(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "A Deadly Education",
                "author": "Naomi Novik",
                "quote": "Maybe I'm just not a nice person.",
                "blurb": "A sorceress battles monsters in a deadly school.",
                "comp_hook": "The Hunger Games meets a lethal magical academy.",
                "why_for_you": "Same slow-burn tension as your favorites.",
                "tropes": ["Dark Academia", "Enemies to Lovers"],
                "vibe": "Sharp dark academia",
                "series_name": "Scholomance",
                "series_position": 1,
                "series_status": "completed",
                "spice_level": "mild / fade to black",
            }
        ],
    )

    deck = asyncio.run(
        swiper_mod.generate_swipe_deck(
            tmp_db, SwipeDeckRequest(pinned_tropes=["Dark Academia"], count=2)
        )
    )
    assert len(deck.cards) == 1
    card = deck.cards[0]
    assert card.comp_hook == "The Hunger Games meets a lethal magical academy."
    assert card.why_for_you == "Same slow-burn tension as your favorites."
    assert card.series_name == "Scholomance"
    assert card.series_position == 1.0
    assert card.series_status == "completed"
    assert card.verified is True
    assert card.cover_url.endswith("a_deadly_education.jpg")

    cached = tmp_db.central_db.get_catalog_book("A Deadly Education", "Naomi Novik")
    assert cached is not None
    assert cached["comp_hook"] == "The Hunger Games meets a lethal magical academy."
    assert cached["series_name"] == "Scholomance"
    assert cached["series_position"] == 1.0
    assert cached["series_status"] == "completed"
    assert cached["cover_url"].endswith("a_deadly_education.jpg")
    assert cached["verified"] is True


def test_second_deck_reuses_verified_catalog_without_metadata_calls(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    verify_calls: list[str] = []
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Cached Gem",
                "author": "Cache Author",
                "blurb": "A cached discovery.",
                "tropes": ["Fantasy"],
            }
        ],
        verify_calls=verify_calls,
    )
    req = SwipeDeckRequest(pinned_tropes=["Fantasy"], count=2)

    first = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, req))
    assert len(first.cards) == 1
    assert verify_calls == ["Cached Gem"]

    second = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, req))
    assert len(second.cards) == 1
    assert second.cards[0].cover_url.endswith("cached_gem.jpg")
    assert second.cards[0].verified is True
    assert verify_calls == ["Cached Gem"]


def test_mid_series_spoiler_guard(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    tmp_db.upsert_book(
        {
            "title": "Partially Read Book One",
            "author": "Series Author",
            "shelf": "read",
            "series_name": "Partially Read Saga",
            "series_position": 1,
        }
    )
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Unread Book One",
                "author": "Series Author",
                "blurb": "Book one of an unread series.",
                "tropes": ["Fantasy"],
                "series_name": "Unread Saga",
                "series_position": 1,
                "series_status": "ongoing",
            },
            {
                "title": "Unread Book Three",
                "author": "Series Author",
                "blurb": "Book three of an unread series.",
                "tropes": ["Fantasy"],
                "series_name": "Unread Saga",
                "series_position": 3,
                "series_status": "ongoing",
            },
            {
                "title": "Partially Read Two",
                "author": "Series Author",
                "blurb": "Book two after reading book one.",
                "tropes": ["Fantasy"],
                "series_name": "Partially Read Saga",
                "series_position": 2,
                "series_status": "ongoing",
            },
            {
                "title": "Lonely Standalone",
                "author": "Solo Author",
                "blurb": "A complete standalone.",
                "tropes": ["Fantasy"],
                "series_status": "standalone",
            },
        ],
    )
    deck = asyncio.run(
        swiper_mod.generate_swipe_deck(
            tmp_db, SwipeDeckRequest(pinned_tropes=["Fantasy"], count=6)
        )
    )
    titles = {c.title for c in deck.cards}
    assert titles == {"Unread Book One", "Partially Read Two", "Lonely Standalone"}
    assert "Unread Book Three" not in titles


def test_verification_filter_drops_unverified_hallucinations(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Real Verified Book",
                "author": "Real Author",
                "blurb": "A real book that verifies in catalogs.",
                "tropes": ["Fantasy"],
            },
            {
                "title": "Totally Made Up Book",
                "author": "Nobody",
                "blurb": "A hallucinated title.",
                "tropes": ["Fantasy"],
            },
        ],
        unverified_titles={"Totally Made Up Book"},
    )
    deck = asyncio.run(
        swiper_mod.generate_swipe_deck(
            tmp_db, SwipeDeckRequest(pinned_tropes=["Fantasy"], count=2)
        )
    )
    assert [c.title for c in deck.cards] == ["Real Verified Book"]
    assert all(c.verified for c in deck.cards)


def test_swipe_card_marks_shared_epub_badge(
    tmp_db: Database,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    _configure_llm(tmp_db)
    books_dir = tmp_path / "books"
    books_dir.mkdir(exist_ok=True)
    epub_path = books_dir / "shared_shelf.epub"
    epub_path.write_bytes(b"fake-epub-bytes")
    tmp_db.central_db.upsert_shared_epub(
        {
            "rel_path": epub_path.name,
            "title": "Shared Shelf Book",
            "author": "Shared Author",
        }
    )
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Shared Shelf Book",
                "author": "Shared Author",
                "blurb": "A card with a shared EPUB.",
                "tropes": ["Fantasy"],
            }
        ],
    )
    deck = asyncio.run(
        swiper_mod.generate_swipe_deck(
            tmp_db, SwipeDeckRequest(pinned_tropes=["Fantasy"], count=2)
        )
    )
    assert len(deck.cards) == 1
    assert deck.cards[0].has_epub is True


# ---------------------------------------------------------------------------
# 4. Swipe My TBR mode
# ---------------------------------------------------------------------------


def test_swipe_tbr_mode_uses_shelf_zero_llm_and_trope_ranking(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    pinned_book, _ = tmp_db.upsert_book(
        {
            "title": "Pinned TBR Book",
            "author": "Author P",
            "shelf": "to-read",
            "tropes": ["Enemies to Lovers"],
        }
    )
    neutral_book, _ = tmp_db.upsert_book(
        {
            "title": "Neutral TBR Book",
            "author": "Author N",
            "shelf": "to-read",
            "tropes": ["Fontes"],
        }
    )
    vetoed_book, _ = tmp_db.upsert_book(
        {
            "title": "Vetoed TBR Book",
            "author": "Author V",
            "shelf": "to-read",
            "tropes": ["Love Triangle"],
        }
    )
    tmp_db.upsert_book(
        {
            "title": "Read Book Not On TBR",
            "author": "Author R",
            "shelf": "read",
            "tropes": ["Enemies to Lovers"],
        }
    )
    monkeypatch.setattr(swiper_mod, "_call_llm", _fail_if_called)

    with TestClient(main_module.app) as client:
        res = client.post(
            "/api/swipe/deck",
            json={
                "mode": "tbr",
                "pinned_tropes": ["Enemies to Lovers"],
                "vetoed_tropes": ["Love Triangle"],
                "count": 3,
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()

    assert body["provider_used"] == "tbr-shelf"
    assert body["mode"] == "tbr"
    titles = [c["title"] for c in body["cards"]]
    assert titles == ["Pinned TBR Book", "Neutral TBR Book", "Vetoed TBR Book"]
    by_title = {c["title"]: c for c in body["cards"]}
    assert by_title["Pinned TBR Book"]["book_id"] == pinned_book["id"]
    assert by_title["Neutral TBR Book"]["book_id"] == neutral_book["id"]
    assert by_title["Vetoed TBR Book"]["book_id"] == vetoed_book["id"]


# ---------------------------------------------------------------------------
# 5. Discovery dial
# ---------------------------------------------------------------------------


def test_hidden_gems_dial_bypasses_pool_and_injects_guidance_in_swipe_and_discover(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    tmp_db.add_swipe_pool_cards(
        [
            {
                "title": "Pooled Bestseller One",
                "author": "Pool Author",
                "cover_url": "https://covers.example/p1.jpg",
                "blurb": "A pre-warmed pool card.",
                "tropes": ["Fantasy"],
                "verified": True,
            },
            {
                "title": "Pooled Bestseller Two",
                "author": "Pool Author",
                "cover_url": "https://covers.example/p2.jpg",
                "blurb": "Another pre-warmed pool card.",
                "tropes": ["Fantasy"],
                "verified": True,
            },
        ],
        provider_used="gemini",
    )
    swipe_prompts: list[tuple[str, str]] = []
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Indie Hidden Gem",
                "author": "Small Press Author",
                "blurb": "An underrated backlist gem.",
                "tropes": ["Fantasy"],
            }
        ],
        captured=swipe_prompts,
    )
    with TestClient(main_module.app) as client:
        swipe_res = client.post(
            "/api/swipe/deck",
            json={"count": 2, "discovery_dial": "hidden_gems"},
        )
        assert swipe_res.status_code == 200, swipe_res.text
        swipe_body = swipe_res.json()
    assert len(swipe_prompts) == 1
    assert "DISCOVERY DIAL — HIDDEN GEMS" in swipe_prompts[0][1]
    assert "indie" in swipe_prompts[0][1].lower()
    assert "BookTok" in swipe_prompts[0][1]
    assert swipe_body["provider_used"] == "gemini"
    assert [c["title"] for c in swipe_body["cards"]] == ["Indie Hidden Gem"]

    rec_prompts: list[tuple[str, str]] = []
    _install_recommender_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Indie Discover Gem",
                "author": "Small Press Author",
                "blurb": "An underrated discovery.",
                "reason": "Matches your hidden gem dial.",
                "matched_tropes": ["Fantasy"],
            }
        ],
        captured=rec_prompts,
    )
    with TestClient(main_module.app) as client:
        res = client.post(
            "/api/recommendations",
            json={
                "tropes": ["Fantasy"],
                "discovery_dial": "hidden_gems",
                "count": 1,
            },
        )
        assert res.status_code == 200, res.text
    assert len(rec_prompts) == 1
    assert "DISCOVERY DIAL — HIDDEN GEMS" in rec_prompts[0][1]
    assert "indie" in rec_prompts[0][1].lower()
    assert "BookTok" in rec_prompts[0][1]


def test_swipe_deck_endpoint_passes_exclude_tbr_through(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    tmp_db.upsert_book(
        {
            "title": "TBR Candidate Book",
            "author": "Author T",
            "shelf": "to-read",
            "tropes": ["Fantasy"],
        }
    )
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "TBR Candidate Book",
                "author": "Author T",
                "blurb": "Already on the TBR shelf.",
                "tropes": ["Fantasy"],
            },
            {
                "title": "Brand New Candidate",
                "author": "Author N",
                "blurb": "Not in the library yet.",
                "tropes": ["Fantasy"],
            },
        ],
    )
    with TestClient(main_module.app) as client:
        excluded = client.post(
            "/api/swipe/deck",
            json={"pinned_tropes": ["Fantasy"], "count": 5},
        )
        assert excluded.status_code == 200, excluded.text
        allowed = client.post(
            "/api/swipe/deck",
            json={
                "pinned_tropes": ["Fantasy"],
                "count": 5,
                "exclude_tbr": False,
            },
        )
        assert allowed.status_code == 200, allowed.text

    excluded_titles = {c["title"] for c in excluded.json()["cards"]}
    allowed_titles = {c["title"] for c in allowed.json()["cards"]}
    assert "TBR Candidate Book" not in excluded_titles
    assert "TBR Candidate Book" in allowed_titles


# ---------------------------------------------------------------------------
# 6. Book Hangover Cure (seed_book_id)
# ---------------------------------------------------------------------------


def test_seed_book_bypasses_pool_and_injects_seed_details(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    _configure_llm(tmp_db)
    seed_book, _ = tmp_db.upsert_book(
        {
            "title": "The Wrecking Seed",
            "author": "Seed Author",
            "shelf": "read",
            "tropes": ["Slow Burn", "Rivals to Lovers"],
            "notes": "The banter and the gut-punch ending wrecked me.",
            "description": "Two rivals are forced to share a magical tower.",
        }
    )
    tmp_db.add_swipe_pool_cards(
        [
            {
                "title": "Pooled Book One",
                "author": "Pool Author",
                "cover_url": "https://covers.example/p1.jpg",
                "blurb": "A pre-warmed pool card.",
                "tropes": ["Fantasy"],
                "verified": True,
            },
            {
                "title": "Pooled Book Two",
                "author": "Pool Author",
                "cover_url": "https://covers.example/p2.jpg",
                "blurb": "Another pre-warmed pool card.",
                "tropes": ["Fantasy"],
                "verified": True,
            },
        ],
        provider_used="gemini",
    )
    prompts: list[tuple[str, str]] = []
    _install_swipe_mocks(
        monkeypatch,
        payload=[
            {
                "title": "Same Feeling Book",
                "author": "New Author",
                "blurb": "Captures the same chemistry and tension.",
                "why_for_you": 'Same banter & tension as "The Wrecking Seed".',
                "tropes": ["Slow Burn", "Rivals to Lovers"],
            }
        ],
        captured=prompts,
    )
    with TestClient(main_module.app) as client:
        res = client.post(
            "/api/swipe/deck",
            json={"count": 2, "seed_book_id": seed_book["id"]},
        )
        assert res.status_code == 200, res.text
        body = res.json()

    assert len(prompts) == 1
    prompt = prompts[0][1]
    assert "BOOK HANGOVER CURE" in prompt
    assert "The Wrecking Seed" in prompt
    assert "Slow Burn" in prompt
    assert "Rivals to Lovers" in prompt
    assert "The banter and the gut-punch ending wrecked me." in prompt
    assert body["seed_book_title"] == "The Wrecking Seed"
    assert body["provider_used"] == "gemini"
    assert [c["title"] for c in body["cards"]] == ["Same Feeling Book"]
