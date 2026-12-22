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


def _build_minimal_epub_bytes(chapter_xhtml: str) -> bytes:
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            "</container>",
        )
        zf.writestr(
            "OEBPS/content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<manifest>'
            '<item id="copy" href="copyright.xhtml" media-type="application/xhtml+xml"/>'
            '<item id="ch1" href="chapter1.xhtml" media-type="application/xhtml+xml"/>'
            '</manifest>'
            '<spine><itemref idref="copy"/><itemref idref="ch1"/></spine>'
            "</package>",
        )
        zf.writestr(
            "OEBPS/copyright.xhtml",
            "<html><body><p>Copyright 2026 All rights reserved. ISBN 978-0-00-000000-0.</p></body></html>",
        )
        zf.writestr("OEBPS/chapter1.xhtml", chapter_xhtml)
    return buf.getvalue()


def test_extract_epub_opening_excerpt_and_swipe_red_flag(
    tmp_db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services import epub_words as epub_words_mod

    epub_bytes = _build_minimal_epub_bytes(
        "<html><body>"
        "<h1>Chapter One</h1>"
        "<p>Copyright 2026 All rights reserved.</p>"
        "<p>The lantern went out three minutes before the thief stepped onto the wet cobblestones of Briar Lane.</p>"
        "<p>Mara did not reach for her knife; she reached for the ledger tucked inside her coat.</p>"
        "</body></html>"
    )
    excerpt = epub_words_mod.extract_epub_opening_excerpt_from_bytes(epub_bytes)
    assert "The lantern went out three minutes before the thief" in excerpt
    assert "Copyright" not in excerpt
    assert "Chapter One" not in excerpt

    epub_file = tmp_path / "briar_lane.epub"
    epub_file.write_bytes(epub_bytes)

    # TBR swipe card with a local EPUB automatically pulls Page-1 opening prose
    saved_tbr, _ = tmp_db.upsert_book(
        {
            "title": "Briar Lane",
            "author": "A. Writer",
            "shelf": "to-read",
            "tropes": ["Found Family", "Slow Burn"],
        }
    )
    tmp_db.set_book_epub(saved_tbr["id"], "briar_lane.epub")
    monkeypatch.setattr(swiper_mod, "saved_epub_path", lambda rel: epub_file if rel else None)

    tbr_resp = asyncio.run(
        swiper_mod.generate_swipe_deck(tmp_db, SwipeDeckRequest(mode="tbr", count=4))
    )
    assert len(tbr_resp.cards) == 1
    assert tbr_resp.cards[0].has_epub is True
    assert "The lantern went out" in tbr_resp.cards[0].opening_line

    # Discover swipe card preserves honest red_flag from LLM
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        assert '"red_flag"' in system_prompt
        return json.dumps(
            [
                {
                    "title": "The Starless Crown",
                    "author": "James Rollins",
                    "quote": "",
                    "blurb": "A dark fantasy quest across a world that never sleeps.",
                    "comp_hook": "Game of Thrones meets a ticking astronomical apocalypse.",
                    "red_flag": "Slow world-building in the first 70 pages.",
                    "tropes": ["Epic Fantasy", "Found Family"],
                    "vibe": "Dark mythic quest",
                    "spice_level": "mild / fade to black",
                }
            ]
        )

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "cover_url": "https://covers.example/starless.jpg",
            "verified": True,
        }

    monkeypatch.setattr(swiper_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(swiper_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(swiper_mod, "schedule_swipe_pool_topup", lambda db: None)
    monkeypatch.setattr(swiper_mod, "saved_epub_path", lambda rel: None)

    disc_resp = asyncio.run(
        swiper_mod.generate_swipe_deck(tmp_db, SwipeDeckRequest(count=2))
    )
    assert len(disc_resp.cards) == 1
    assert disc_resp.cards[0].red_flag == "Slow world-building in the first 70 pages."


def test_refresh_swipe_pool_skips_caching_fallback_when_llm_configured(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides({"llm_provider": "gemini", "gemini_api_key": "test-key"})

    async def failing_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        raise httpx.ReadTimeout("")

    async def fake_fallback(req: SwipeDeckRequest, exclude_keys: set[str], exclude_titles_norm: set[str]) -> list[dict[str, Any]]:
        return [
            {
                "title": "Sparse Catalog Entry",
                "author": "Some Author",
                "cover_url": "https://covers.example/sparse.jpg",
                "blurb": "",
                "tropes": ["Romantasy"],
                "vibe": "Romantasy",
                "spice_level": "any",
                "verified": True,
            }
        ]

    async def fake_verify(client: httpx.AsyncClient, *, title: str, author: str = "", isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "cover_url": "https://covers.example/sparse.jpg",
            "description": "Enriched jacket blurb from catalog lookup.",
            "verified": True,
        }

    monkeypatch.setattr(swiper_mod, "_call_llm", failing_llm)
    monkeypatch.setattr(swiper_mod, "_fallback_swipe_candidates", fake_fallback)
    monkeypatch.setattr(swiper_mod, "verify_and_enrich_book", fake_verify)

    # Direct deck call enriches missing blurb even on fallback and surfaces exception type.
    live = asyncio.run(swiper_mod._generate_live_swipe_deck(tmp_db, SwipeDeckRequest(count=2)))
    assert live.provider_used == "metadata-fallback"
    assert "ReadTimeout" in live.warning
    assert live.cards[0].blurb == "Enriched jacket blurb from catalog lookup."

    # Warm pool refresh must NOT store those fallback cards when an LLM is configured.
    added = asyncio.run(swiper_mod.refresh_swipe_pool(tmp_db, force=True))
    assert added == 0
    assert tmp_db.list_swipe_pool_cards(limit=10) == []



