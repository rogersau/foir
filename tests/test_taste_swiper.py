"""Tests for Mood Swipe (Taste Generator) deck generation, quotes, synthesis, and saved avoid_tropes."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.models import SwipeDeckRequest, SwipeSynthesizeRequest, SwipeVote
from app.services import taste_swiper as swiper_mod


@pytest.fixture
def tmp_db(tmp_path: Path) -> Database:
    return Database(db_path=tmp_path / "swipe_test.db")


def test_swipe_deck_calibration_and_adaptive_rounds(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})
    tmp_db.upsert_book({"title": "Already Finished Book", "author": "Old Author", "shelf": "read"})

    prompts: list[str] = []

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        prompts.append(user_prompt)
        return json.dumps(
            [
                {
                    "title": "Already Finished Book",
                    "author": "Old Author",
                    "quote": "Should be filtered out.",
                    "blurb": "Already read.",
                    "tropes": ["Fantasy"],
                    "vibe": "Epic",
                    "spice_level": "none / closed door",
                },
                {
                    "title": "The Night Circus",
                    "author": "Erin Morgenstern",
                    "quote": "“The circus arrives without warning.”",
                    "blurb": "Two rival magicians duel inside a black-and-white magical circus.",
                    "tropes": ["Atmospheric", "Slow Burn", "Magical Realism"],
                    "vibe": "Dreamy gothic wonder",
                    "spice_level": "mild / fade to black",
                },
                {
                    "title": "Book Lovers",
                    "author": "Emily Henry",
                    "quote": "Sometimes, even when you start with the last page and you think you know everything, a book finds a way to surprise you.",
                    "blurb": "A cutthroat literary agent keeps running into her brooding editor rival in a small town.",
                    "tropes": ["Enemies to Lovers", "Witty Banter", "Small Town Romance"],
                    "vibe": "Sharp witty rom-com",
                    "spice_level": "medium / open door",
                },
            ]
        )

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": "9780385534635",
            "published_year": 2011,
            "page_count": 387,
            "cover_url": f"https://covers.example/{title.lower().replace(' ', '_')}.jpg",
            "description": "Longer catalog description.",
            "genres": ["Fantasy"],
            "verified": True,
        }

    monkeypatch.setattr(swiper_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(swiper_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(swiper_mod, "schedule_swipe_pool_topup", lambda db: None)

    # Round 1: calibration
    resp1 = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, SwipeDeckRequest(count=2)))
    assert "ROUND 1 (Calibration)" in prompts[0]
    assert [c.title for c in resp1.cards] == ["The Night Circus", "Book Lovers"]
    # Outer smart quotes stripped cleanly for typographic blockquote rendering
    assert resp1.cards[0].quote == "The circus arrives without warning."
    assert resp1.cards[0].cover_url.endswith("the_night_circus.jpg")
    assert resp1.cards[0].verified is True

    # Round 2: adaptive with super/no votes + explicit pinned/vetoed tropes
    resp2 = asyncio.run(
        swiper_mod.generate_swipe_deck(
            tmp_db,
            SwipeDeckRequest(
                votes=[
                    SwipeVote(
                        title="Book Lovers",
                        author="Emily Henry",
                        decision="super",
                        tropes=["Enemies to Lovers", "Witty Banter"],
                        vibe="Sharp witty rom-com",
                        spice_level="medium / open door",
                    ),
                    SwipeVote(
                        title="The Night Circus",
                        author="Erin Morgenstern",
                        decision="no",
                        tropes=["Atmospheric", "Magical Realism"],
                        vibe="Dreamy gothic wonder",
                        spice_level="mild / fade to black",
                    ),
                ],
                pinned_tropes=["Witty Banter"],
                vetoed_tropes=["Magical Realism"],
                count=2,
            ),
        )
    )
    assert "ADAPTIVE ROUND" in prompts[1]
    assert "STRONG YES (saved to TBR)" in prompts[1]
    assert "Explicitly VETOED tropes" in prompts[1]
    assert "Magical Realism" in prompts[1]
    # Both voted titles are excluded from appearing again
    assert resp2.cards == []


def test_swipe_synthesize_respects_vetoed_tropes_and_saves_mood(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})
    monkeypatch.setattr(main_module, "db", tmp_db)

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            {
                "suggested_name": "Sharp Banter Rom-Com",
                "vibe_summary": "You want clever banter and warmth tonight, with zero bleak grimdark.",
                "tropes": ["Witty Banter", "Enemies to Lovers", "Grimdark"],
                "avoid_tropes": ["Dark Romance"],
                "avoid_warnings": ["Love Triangle"],
                "mood_prompt": "Give me witty, high-chemistry banter and steer clear of bleak grimdark.",
                "spice_level": "medium / open door",
                "length_pref": "medium",
                "standalone_only": True,
                "completed_series_only": False,
            }
        )

    monkeypatch.setattr(swiper_mod, "_call_llm", fake_llm)

    with TestClient(main_module.app) as client:
        res = client.post(
            "/api/swipe/synthesize",
            json={
                "votes": [
                    {
                        "title": "Book Lovers",
                        "author": "Emily Henry",
                        "decision": "super",
                        "tropes": ["Witty Banter", "Enemies to Lovers"],
                        "vibe": "Sharp rom-com",
                        "spice_level": "medium / open door",
                    },
                    {
                        "title": "Bleak Tower",
                        "author": "Dark Author",
                        "decision": "no",
                        "tropes": ["Grimdark", "Dark Romance"],
                        "vibe": "Bleak tragedy",
                        "spice_level": "high / spicy",
                    },
                ],
                "pinned_tropes": ["Witty Banter"],
                "vetoed_tropes": ["Grimdark"],
            },
        )
        assert res.status_code == 200
        profile = res.json()
        assert profile["suggested_name"] == "Sharp Banter Rom-Com"
        # Explicitly vetoed trope must never appear in winning tropes, and must be in avoid_tropes
        assert "Grimdark" not in profile["tropes"]
        assert "Grimdark" in profile["avoid_tropes"]
        assert "Book Lovers" in profile["similar_books"]
        assert "Emily Henry" in profile["similar_authors"]

        # Save synthesized mood into /api/moods and confirm avoid_tropes round-trips
        saved = client.post(
            "/api/moods",
            json={
                "name": profile["suggested_name"],
                "tropes": profile["tropes"],
                "avoid_tropes": profile["avoid_tropes"],
                "avoid_warnings": profile["avoid_warnings"],
                "mood_prompt": profile["mood_prompt"],
                "spice_level": profile["spice_level"],
                "length_pref": profile["length_pref"],
                "similar_books": profile["similar_books"],
                "similar_authors": profile["similar_authors"],
                "standalone_only": profile["standalone_only"],
                "completed_series_only": profile["completed_series_only"],
            },
        )
        assert saved.status_code == 200
        saved_mood = saved.json()
        assert "Grimdark" in saved_mood["avoid_tropes"]

        moods = client.get("/api/moods").json()
        found = next(m for m in moods if m["name"] == "Sharp Banter Rom-Com")
        assert "Grimdark" in found["avoid_tropes"]


def test_swipe_synthesize_heuristic_fallback_without_llm(tmp_db: Database) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "none"})
    out = asyncio.run(
        swiper_mod.synthesize_swipe_mood(
            tmp_db,
            SwipeSynthesizeRequest(
                votes=[
                    SwipeVote(
                        title="Legends & Lattes",
                        author="Travis Baldree",
                        decision="super",
                        tropes=["Cozy Fantasy", "Found Family"],
                        vibe="Warm coffee shop",
                        spice_level="none / closed door",
                    ),
                    SwipeVote(
                        title="Sharp Knives",
                        author="Thriller Writer",
                        decision="no",
                        tropes=["Psychological Thriller", "Unreliable Narrator"],
                        vibe="Tense thriller",
                        spice_level="any",
                    ),
                ],
                vetoed_tropes=["Psychological Thriller"],
            ),
        )
    )
    assert out.provider_used == "heuristic"
    assert "Cozy Fantasy" in out.tropes
    assert "Psychological Thriller" in out.avoid_tropes
    assert out.spice_level == "none / closed door"
    assert out.similar_books == ["Legends & Lattes"]


def test_swipe_pool_serves_instant_round_one_and_filters_newly_read_books(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.add_swipe_pool_cards(
        [
            {
                "title": "Fourth Wing",
                "author": "Rebecca Yarros",
                "cover_url": "https://covers.example/fw.jpg",
                "quote": "A dragon without its rider is a tragedy.",
                "blurb": "Dragon war college.",
                "tropes": ["Enemies to Lovers"],
                "vibe": "High-stakes fantasy",
                "spice_level": "high / spicy",
                "verified": True,
            },
            {
                "title": "The Night Circus",
                "author": "Erin Morgenstern",
                "cover_url": "https://covers.example/nc.jpg",
                "quote": "The circus arrives without warning.",
                "blurb": "Magical rivalry.",
                "tropes": ["Atmospheric"],
                "vibe": "Dreamy gothic",
                "spice_level": "mild / fade to black",
                "verified": True,
            },
            {
                "title": "Book Lovers",
                "author": "Emily Henry",
                "cover_url": "https://covers.example/bl.jpg",
                "quote": "Books can surprise you.",
                "blurb": "Sharp rom-com.",
                "tropes": ["Witty Banter"],
                "vibe": "Witty rom-com",
                "spice_level": "medium / open door",
                "verified": True,
            },
        ],
        provider_used="gemini",
    )

    # Mark one pooled book as already read — pool serving must skip it
    tmp_db.upsert_book({"title": "The Night Circus", "author": "Erin Morgenstern", "shelf": "read"})

    async def fail_if_called(*args: Any, **kwargs: Any) -> str:
        raise AssertionError("LLM should not be called when swipe_pool has enough cards")

    monkeypatch.setattr(swiper_mod, "_call_llm", fail_if_called)
    monkeypatch.setattr(swiper_mod, "schedule_swipe_pool_topup", lambda db: None)

    resp = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, SwipeDeckRequest(count=2)))
    assert resp.provider_used == "gemini+pool"
    titles = {c.title for c in resp.cards}
    assert titles == {"Fourth Wing", "Book Lovers"}
    assert "The Night Circus" not in titles


def test_swipe_card_preserves_richer_back_cover_blurb(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})

    short_hook = "A sharp rival-to-lovers story inside a magical tournament."
    rich_catalog_blurb = (
        "When nineteen-year-old Violet Sorrengail is ordered by her commanding-general mother to join "
        "hundreds of candidates striving to become the elite of Navarre: dragon riders, she expects to "
        "die on the parapet. Dragons do not bond to fragile humans—they incinerate them. With fewer "
        "dragons willing to bond than cadets, most riders would kill Violet to better their own chances, "
        "especially the ruthless wingleader Xaden Riorson."
    )
    assert 350 < len(rich_catalog_blurb) < 550

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        return json.dumps(
            [
                {
                    "title": "Fourth Wing",
                    "author": "Rebecca Yarros",
                    "quote": "A dragon without its rider is a tragedy.",
                    "blurb": short_hook,
                    "tropes": ["Dragons", "Enemies to Lovers"],
                    "vibe": "High-stakes fantasy",
                    "spice_level": "high / spicy",
                }
            ]
        )

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": "9781649374042",
            "published_year": 2023,
            "page_count": 500,
            "cover_url": "https://covers.openlibrary.org/b/id/1-M.jpg",
            "description": rich_catalog_blurb,
            "genres": ["Romantasy"],
            "verified": True,
        }

    monkeypatch.setattr(swiper_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(swiper_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(swiper_mod, "schedule_swipe_pool_topup", lambda db: None)

    resp = asyncio.run(swiper_mod.generate_swipe_deck(tmp_db, SwipeDeckRequest(count=2)))
    assert len(resp.cards) == 1
    assert resp.cards[0].blurb == rich_catalog_blurb
    assert len(resp.cards[0].blurb) > 350

    # Long blurb (> 550 chars) trims cleanly on a word boundary without trailing double punctuation
    very_long = ("A sprawling atmospheric fantasy tale of court intrigue and forbidden vows. " * 12).strip()
    trimmed = swiper_mod._short_blurb(very_long)
    assert len(trimmed) <= 551
    assert trimmed.endswith("…")
    assert not trimmed.endswith(".…")

