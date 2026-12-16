"""Hermetic tests for Wave 3 Stage 1: Friend-Circle 5-star discovery signals.

Covers privacy defaults, opt-in name sharing, stealth opt-out, read-vs-TBR
filtering, Swipe/Discover badge annotation, friends swipe mode, settings
friend_count, and per-reader sharing toggles. Zero network calls.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.services import recommender as rec_mod
from app.services import taste_swiper as swiper_mod
from app.services.auth import generate_pair_code, reset_pair_rate_limits
from app.services.friend_signals import format_friend_badge
from app.services.users import clear_user_db_cache, get_user_db


@pytest.fixture()
def friends_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main_module.settings, "reader_name", "Stef")
    monkeypatch.setattr(main_module.settings, "gift_note", "")
    monkeypatch.setattr(main_module.settings, "gift_note_from", "")
    monkeypatch.setattr(main_module.settings, "kindle_email", "")
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", True)
    monkeypatch.setattr(main_module.settings, "device_session_days", 365)
    monkeypatch.setattr(main_module.settings, "pair_code_ttl_minutes", 15)
    monkeypatch.setattr(main_module.settings, "public_url", "https://books.example.com")
    monkeypatch.setattr(main_module.settings, "llm_provider", "none")
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")
    central = Database(db_path=tmp_path / "central.db")
    monkeypatch.setattr(main_module, "db", central)
    reset_pair_rate_limits()
    clear_user_db_cache()
    yield central, tmp_path / "books"
    reset_pair_rate_limits()
    clear_user_db_cache()


def _new_client() -> TestClient:
    return TestClient(main_module.app, base_url="https://books.example.com")


def _primary_client(central: Database) -> TestClient:
    code = generate_pair_code(central, label="Primary Laptop", user_id=1)["code"]
    client = _new_client()
    resp = client.post(
        "/api/auth/pair",
        json={"code": code, "device_name": "Primary Laptop"},
    )
    assert resp.status_code == 200, resp.text
    return client


def _create_friend(
    central: Database, primary: TestClient, name: str
) -> dict[str, Any]:
    resp = primary.post(
        "/api/admin/users",
        json={"display_name": name, "change_requests_require_approval": False},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _pair_friend(
    primary: TestClient, user_id: int, device_name: str
) -> tuple[TestClient, dict[str, Any]]:
    code_resp = primary.post(
        "/api/auth/pair-codes",
        json={"label": device_name, "user_id": user_id},
    )
    assert code_resp.status_code == 200, code_resp.text
    code_body = code_resp.json()
    client = _new_client()
    pair_resp = client.post(
        "/api/auth/pair",
        json={"code": code_body["code"], "device_name": device_name},
    )
    assert pair_resp.status_code == 200, pair_resp.text
    return client, pair_resp.json()


def _add_book(
    client: TestClient,
    *,
    title: str,
    author: str = "Author",
    shelf: str = "read",
    rating: float | None = None,
    isbn: str = "",
    genres: list[str] | None = None,
    tropes: list[str] | None = None,
    description: str = "",
    cover_url: str = "",
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": title,
        "author": author,
        "shelf": shelf,
        "isbn": isbn,
        "genres": genres or [],
        "tropes": tropes or [],
        "description": description,
        "cover_url": cover_url,
    }
    if rating is not None:
        payload["rating"] = rating
    resp = client.post("/api/books", json=payload)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _fail_if_called(*args: Any, **kwargs: Any) -> Any:
    raise AssertionError("This call should not have happened for friends mode.")


def test_format_friend_badge_all_shapes() -> None:
    assert format_friend_badge(0, []) == ""
    assert format_friend_badge(1, []) == "Loved by 1 friend"
    assert format_friend_badge(3, []) == "Loved by 3 friends"
    assert format_friend_badge(1, [" Sarah ", "Sarah"]) == "Loved by Sarah"
    assert format_friend_badge(2, ["Sarah", "Maya"]) == "Loved by Sarah & Maya"
    assert (
        format_friend_badge(3, ["Sarah", "Maya", "Alex"])
        == "Loved by Sarah, Maya & 1 more"
    )
    assert (
        format_friend_badge(4, ["Sarah", "Maya", "Alex"])
        == "Loved by Sarah, Maya & 2 more"
    )
    assert format_friend_badge(2, ["Sarah"]) == "Loved by Sarah & 1 friend"
    assert format_friend_badge(3, ["Sarah"]) == "Loved by Sarah & 2 friends"
    assert (
        format_friend_badge(4, ["Sarah", "Maya"])
        == "Loved by Sarah, Maya & 2 more"
    )


# ---------------------------------------------------------------------------
# 1. Privacy defaults: anonymous by default and only >=4.5 on read shelf
# ---------------------------------------------------------------------------


def test_privacy_defaults_only_five_star_read_books_and_anonymous(
    friends_env,
) -> None:
    central, _ = friends_env
    primary = _primary_client(central)
    sarah = _create_friend(central, primary, "Sarah")
    client_sarah, _ = _pair_friend(primary, sarah["id"], "Sarah Phone")

    _add_book(
        client_sarah,
        title="Secret Five Star",
        author="Author X",
        shelf="read",
        rating=5.0,
        isbn="978-0-14-143951-8",
        cover_url="https://covers.example/secret.jpg",
        description="A beloved read.",
        genres=["Fantasy"],
        tropes=["Enemies to Lovers"],
    )
    _add_book(
        client_sarah,
        title="Four Star Read",
        author="Author Y",
        shelf="read",
        rating=4.0,
    )
    _add_book(
        client_sarah,
        title="Five Star TBR",
        author="Author Z",
        shelf="to-read",
        rating=5.0,
    )
    _add_book(
        client_sarah,
        title="Five Star DNF",
        author="Author W",
        shelf="dnf",
        rating=5.0,
    )

    resp = primary.get("/api/friends/favorites")
    assert resp.status_code == 200, resp.text
    items = resp.json()
    assert [item["title"] for item in items] == ["Secret Five Star"]
    item = items[0]
    assert item["friend_count"] == 1
    assert item["avg_rating"] == 5.0
    assert item["friend_label"] == "Loved by 1 friend"
    assert "Sarah" not in resp.text
    assert item["genres"] == ["Fantasy"]
    assert item["tropes"] == ["Enemies to Lovers"]
    assert item["in_my_library"] is False
    assert item["my_book_id"] is None
    assert item["my_shelf"] == ""

    # A reader never sees their own favorite books.
    own = client_sarah.get("/api/friends/favorites")
    assert own.status_code == 200
    assert own.json() == []

    # ISBN lookup works even when title/author differ.
    from app.services.friend_signals import collect_friend_favorites, lookup_friend_signal

    by_norm, by_isbn = collect_friend_favorites(
        central, exclude_user_id=int(central.ensure_primary_user()["id"])
    )
    count, label = lookup_friend_signal(
        by_norm,
        by_isbn,
        title="Totally Different Edition",
        author="Unknown",
        isbn="9780141439518",
    )
    assert (count, label) == (1, "Loved by 1 friend")


# ---------------------------------------------------------------------------
# 2. Opt-in name sharing and stealth opt-out
# ---------------------------------------------------------------------------


def test_name_sharing_opt_in_and_stealth_opt_out(friends_env) -> None:
    central, _ = friends_env
    primary = _primary_client(central)
    sarah = _create_friend(central, primary, "Sarah")
    maya = _create_friend(central, primary, "Maya")
    client_sarah, _ = _pair_friend(primary, sarah["id"], "Sarah Phone")
    client_maya, _ = _pair_friend(primary, maya["id"], "Maya Phone")

    _add_book(
        client_sarah,
        title="Shared Beloved",
        author="Author X",
        shelf="read",
        rating=5.0,
    )
    initial = primary.get("/api/friends/favorites").json()
    assert initial[0]["friend_label"] == "Loved by 1 friend"
    assert "Sarah" not in json.dumps(initial)

    # Sarah opts into name sharing.
    updated = client_sarah.put("/api/settings", json={"share_name_on_favorites": True})
    assert updated.status_code == 200, updated.text
    assert updated.json()["share_name_on_favorites"] is True

    named = primary.get("/api/friends/favorites").json()
    assert named[0]["friend_label"] == "Loved by Sarah"
    assert named[0]["friend_count"] == 1

    # Maya rates the same book 4.5 while staying anonymous by default.
    _add_book(
        client_maya,
        title="Shared Beloved",
        author="Author X",
        shelf="read",
        rating=4.5,
    )
    mixed = primary.get("/api/friends/favorites").json()
    assert mixed[0]["friend_count"] == 2
    assert mixed[0]["avg_rating"] == 4.75
    assert mixed[0]["friend_label"] == "Loved by Sarah & 1 friend"
    assert "Maya" not in json.dumps(mixed)

    # Sarah turns on total stealth mode; her picks vanish immediately.
    stealth = client_sarah.put(
        "/api/settings", json={"share_favorites_with_friends": False}
    )
    assert stealth.status_code == 200, stealth.text
    assert stealth.json()["share_favorites_with_friends"] is False

    only_maya = primary.get("/api/friends/favorites").json()
    assert len(only_maya) == 1
    assert only_maya[0]["friend_count"] == 1
    assert only_maya[0]["avg_rating"] == 4.5
    assert only_maya[0]["friend_label"] == "Loved by 1 friend"
    assert "Sarah" not in json.dumps(only_maya)


# ---------------------------------------------------------------------------
# 3. Read-book filtering vs. TBR annotation
# ---------------------------------------------------------------------------


def test_read_books_hidden_by_default_and_tbr_annotated(friends_env) -> None:
    central, _ = friends_env
    primary = _primary_client(central)
    sarah = _create_friend(central, primary, "Sarah")
    client_sarah, _ = _pair_friend(primary, sarah["id"], "Sarah Phone")

    _add_book(
        client_sarah,
        title="Already Read By Stef",
        author="Author R",
        shelf="read",
        rating=5.0,
    )
    _add_book(
        client_sarah,
        title="Waiting On Stef TBR",
        author="Author T",
        shelf="read",
        rating=5.0,
    )
    _add_book(
        client_sarah,
        title="Brand New To Stef",
        author="Author N",
        shelf="read",
        rating=5.0,
    )

    stef_read = _add_book(
        primary,
        title="Already Read By Stef",
        author="Author R",
        shelf="read",
        rating=4.0,
    )
    stef_tbr = _add_book(
        primary,
        title="Waiting On Stef TBR",
        author="Author T",
        shelf="to-read",
    )

    default = primary.get("/api/friends/favorites")
    assert default.status_code == 200, default.text
    by_title = {item["title"]: item for item in default.json()}
    assert "Already Read By Stef" not in by_title
    assert set(by_title) == {"Waiting On Stef TBR", "Brand New To Stef"}

    tbr_item = by_title["Waiting On Stef TBR"]
    assert tbr_item["in_my_library"] is True
    assert tbr_item["my_book_id"] == stef_tbr["id"]
    assert tbr_item["my_shelf"] == "to-read"

    new_item = by_title["Brand New To Stef"]
    assert new_item["in_my_library"] is False
    assert new_item["my_book_id"] is None
    assert new_item["my_shelf"] == ""

    # include_read=True surfaces read books too, annotated with the read shelf.
    with_read = primary.get(
        "/api/friends/favorites", params={"include_read": True}
    )
    assert with_read.status_code == 200, with_read.text
    all_by_title = {item["title"]: item for item in with_read.json()}
    assert set(all_by_title) == {
        "Already Read By Stef",
        "Waiting On Stef TBR",
        "Brand New To Stef",
    }
    read_item = all_by_title["Already Read By Stef"]
    assert read_item["in_my_library"] is True
    assert read_item["my_book_id"] == stef_read["id"]
    assert read_item["my_shelf"] == "read"


# ---------------------------------------------------------------------------
# 4. Swipe & Discover badge annotation
# ---------------------------------------------------------------------------


def test_friends_swipe_deck_and_discover_pool_and_recommendations_badges(
    friends_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    central, _ = friends_env
    primary = _primary_client(central)
    sarah = _create_friend(central, primary, "Sarah")
    client_sarah, _ = _pair_friend(primary, sarah["id"], "Sarah Phone")

    _add_book(
        client_sarah,
        title="Shared Delight",
        author="Author Shared",
        shelf="read",
        rating=5.0,
        isbn="9781234567897",
        description="A wonderful story about shared joy. More text follows.",
        genres=["Romance"],
        tropes=["Friends to Lovers"],
    )

    # --- Friends mode: zero LLM/catalog calls, instant friend 5-star cards ---
    monkeypatch.setattr(swiper_mod, "_call_llm", _fail_if_called)
    monkeypatch.setattr(swiper_mod, "verify_and_enrich_book", _fail_if_called)
    monkeypatch.setattr(swiper_mod, "is_hardcover_configured", lambda db: False)
    monkeypatch.setattr(swiper_mod, "schedule_swipe_pool_topup", lambda db: None)
    central.set_settings_overrides(
        {"llm_provider": "gemini", "gemini_api_key": "test-key"}
    )

    friends_res = primary.post(
        "/api/swipe/deck", json={"mode": "friends", "count": 2}
    )
    assert friends_res.status_code == 200, friends_res.text
    deck = friends_res.json()
    assert deck["provider_used"] == "friends-shelf"
    assert deck["mode"] == "friends"
    assert len(deck["cards"]) == 1
    card = deck["cards"][0]
    assert card["title"] == "Shared Delight"
    assert card["verified"] is True
    assert card["friend_loved_count"] == 1
    assert card["friend_loved_label"] == "Loved by 1 friend"
    assert card["why_for_you"] == "Loved by 1 friend"
    assert card["comp_hook"] == "A wonderful story about shared joy."

    # Excluded/voted titles are filtered out of the friends deck.
    excluded_res = primary.post(
        "/api/swipe/deck",
        json={
            "mode": "friends",
            "count": 2,
            "exclude_titles": ["Shared Delight"],
        },
    )
    assert excluded_res.status_code == 200, excluded_res.text
    assert excluded_res.json()["cards"] == []

    # --- Discover mode via pre-warmed swipe_pool cards carries fresh badges ---
    central.add_swipe_pool_cards(
        [
            {
                "title": "Shared Delight",
                "author": "Author Shared",
                "isbn": "9781234567897",
                "cover_url": "https://covers.example/shared.jpg",
                "blurb": "A wonderful story about shared joy.",
                "tropes": ["Friends to Lovers"],
                "vibe": "Warm",
                "spice_level": "any",
                "verified": True,
            },
            {
                "title": "Unrelated Pool Book",
                "author": "Other Author",
                "cover_url": "https://covers.example/unrelated.jpg",
                "blurb": "Nothing to do with friends.",
                "tropes": ["Mystery"],
                "vibe": "Twisty",
                "spice_level": "any",
                "verified": True,
            },
        ],
        provider_used="gemini",
    )
    discover_res = primary.post(
        "/api/swipe/deck", json={"mode": "discover", "count": 2}
    )
    assert discover_res.status_code == 200, discover_res.text
    discover_deck = discover_res.json()
    assert discover_deck["mode"] == "discover"
    discover_by_title = {c["title"]: c for c in discover_deck["cards"]}
    assert set(discover_by_title) == {"Shared Delight", "Unrelated Pool Book"}
    shared_card = discover_by_title["Shared Delight"]
    assert shared_card["friend_loved_count"] == 1
    assert shared_card["friend_loved_label"] == "Loved by 1 friend"
    unrelated_card = discover_by_title["Unrelated Pool Book"]
    assert unrelated_card["friend_loved_count"] == 0
    assert unrelated_card["friend_loved_label"] == ""

    # --- Recommendations pipeline annotates matching books too ---
    async def fake_llm(
        db: Database, provider: str, system_prompt: str, user_prompt: str
    ) -> str:
        return json.dumps(
            [
                {
                    "title": "Shared Delight",
                    "author": "Author Shared",
                    "isbn": "9781234567897",
                    "blurb": "A wonderful story about shared joy.",
                    "reason": "Loved by your circle.",
                    "matched_tropes": ["Friends to Lovers"],
                    "cover_url": "https://covers.example/shared.jpg",
                    "verified": True,
                },
                {
                    "title": "Unrelated Recommendation",
                    "author": "Other Author",
                    "blurb": "Not a friend favorite.",
                    "reason": "Fresh pick.",
                    "matched_tropes": ["Mystery"],
                    "cover_url": "https://covers.example/other.jpg",
                    "verified": True,
                },
            ]
        )

    async def fake_verify(
        client: httpx.AsyncClient,
        *,
        title: str,
        author: str = "",
        isbn: str = "",
    ) -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": isbn,
            "published_year": 2020,
            "page_count": 300,
            "cover_url": "https://covers.example/enriched.jpg",
            "description": "Enriched description.",
            "genres": ["Romance"],
            "verified": True,
        }

    async def fake_sources(query: Any, client: httpx.AsyncClient, db: Database):
        return []

    monkeypatch.setattr(rec_mod, "_call_llm", fake_llm)
    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fake_verify)
    monkeypatch.setattr(rec_mod, "is_hardcover_configured", lambda db: False)
    monkeypatch.setattr(rec_mod, "find_all_options", fake_sources)

    rec_res = primary.post(
        "/api/recommendations", json={"tropes": ["Romance"], "count": 2}
    )
    assert rec_res.status_code == 200, rec_res.text
    recs = {r["title"]: r for r in rec_res.json()["recommendations"]}
    assert set(recs) == {"Shared Delight", "Unrelated Recommendation"}
    assert recs["Shared Delight"]["friend_loved_count"] == 1
    assert recs["Shared Delight"]["friend_loved_label"] == "Loved by 1 friend"
    assert recs["Unrelated Recommendation"]["friend_loved_count"] == 0
    assert recs["Unrelated Recommendation"]["friend_loved_label"] == ""


# ---------------------------------------------------------------------------
# 5. Settings friend_count and per-reader sharing toggles
# ---------------------------------------------------------------------------


def test_settings_friend_count_and_sharing_toggles_persist_per_reader(
    friends_env,
) -> None:
    central, _ = friends_env
    primary = _primary_client(central)

    initial = primary.get("/api/settings")
    assert initial.status_code == 200, initial.text
    initial_body = initial.json()
    assert initial_body["friend_count"] == 0
    assert initial_body["share_favorites_with_friends"] is True
    assert initial_body["share_name_on_favorites"] is False

    sarah = _create_friend(central, primary, "Sarah")
    maya = _create_friend(central, primary, "Maya")
    client_sarah, _ = _pair_friend(primary, sarah["id"], "Sarah Phone")
    client_maya, _ = _pair_friend(primary, maya["id"], "Maya Phone")

    assert primary.get("/api/settings").json()["friend_count"] == 2
    sarah_settings = client_sarah.get("/api/settings")
    assert sarah_settings.status_code == 200, sarah_settings.text
    sarah_body = sarah_settings.json()
    assert sarah_body["friend_count"] == 2
    assert sarah_body["share_favorites_with_friends"] is True
    assert sarah_body["share_name_on_favorites"] is False

    updated = client_sarah.put(
        "/api/settings",
        json={
            "share_favorites_with_friends": False,
            "share_name_on_favorites": True,
        },
    )
    assert updated.status_code == 200, updated.text
    updated_body = updated.json()
    assert updated_body["share_favorites_with_friends"] is False
    assert updated_body["share_name_on_favorites"] is True

    persisted = client_sarah.get("/api/settings").json()
    assert persisted["share_favorites_with_friends"] is False
    assert persisted["share_name_on_favorites"] is True
    sarah_overrides = get_user_db(central, sarah["id"]).get_settings_overrides()
    assert str(sarah_overrides["share_favorites_with_friends"]).lower() == "false"
    assert str(sarah_overrides["share_name_on_favorites"]).lower() == "true"

    # Other readers keep their own defaults.
    primary_after = primary.get("/api/settings").json()
    assert primary_after["share_favorites_with_friends"] is True
    assert primary_after["share_name_on_favorites"] is False
    maya_after = client_maya.get("/api/settings").json()
    assert maya_after["share_favorites_with_friends"] is True
    assert maya_after["share_name_on_favorites"] is False

    # Updating must not change the shared friend_count.
    assert persisted["friend_count"] == 2
