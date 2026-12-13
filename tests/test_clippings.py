"""Tests for personalization defaults, Christmas greeting, and Kindle clippings."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    test_db = Database(db_path=tmp_path / "test_clippings.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    return TestClient(main_module.app)


def test_personalization_defaults_and_greeting_toggle(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main_module.settings, "reader_name", "Alex")
    monkeypatch.setattr(main_module.settings, "gift_note", "Enjoy your quiet reading corner, Alex!")
    monkeypatch.setattr(main_module.settings, "gift_note_from", "Love, Sam.")
    monkeypatch.setattr(main_module.settings, "admin_name", "Sam")

    s = client.get("/api/settings").json()
    assert s["reader_name"] == "Alex"
    assert s["gift_note_from"] == "Love, Sam."
    assert s["admin_name"] == "Sam"
    assert s["christmas_greeting_enabled"] is True
    assert s["show_random_clipping"] is True
    assert s["clippings_count"] == 0
    assert "Alex" in s["gift_note"]

    # Toggle Christmas greeting and random clipping preference
    updated = client.put(
        "/api/settings",
        json={"christmas_greeting_enabled": False, "show_random_clipping": False},
    )
    assert updated.status_code == 200
    body = updated.json()
    assert body["christmas_greeting_enabled"] is False
    assert body["show_random_clipping"] is False


def test_kindle_clippings_import_and_random_endpoint(client: TestClient) -> None:
    # Empty state returns null clipping
    empty = client.get("/api/clippings/random").json()
    assert empty == {"clipping": None, "total": 0}

    clippings_txt = (
        "The Night Circus (Morgenstern, Erin)\n"
        "- Your Highlight on page 42 | Location 612-615 | Added on Sunday, December 1, 2024\n"
        "\n"
        "The circus arrives without warning. No announcements precede it.\n"
        "==========\n"
        "The Night Circus (Morgenstern, Erin)\n"
        "- Your Bookmark on page 55 | Location 700 | Added on Sunday, December 1, 2024\n"
        "\n"
        "==========\n"
        "Fourth Wing (Rebecca Yarros)\n"
        "- Your Highlight on page 120 | Location 1840-1844 | Added on Monday, December 2, 2024\n"
        "\n"
        "A dragon without its rider is a tragedy. A rider without their dragon is dead.\n"
        "==========\n"
    ).encode("utf-8")

    res = client.post(
        "/api/import/clippings",
        files={"file": ("My Clippings.txt", clippings_txt, "text/plain")},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["imported"] == 2
    assert "2 new highlights saved" in body["notes"][0]

    # Re-uploading deduplicates highlights
    res2 = client.post(
        "/api/import/clippings",
        files={"file": ("My Clippings.txt", clippings_txt, "text/plain")},
    )
    assert res2.status_code == 200
    assert "0 new highlights saved, 2 total" in res2.json()["notes"][0]

    # Random endpoint returns a clipping and respects exclude_id
    first = client.get("/api/clippings/random").json()
    assert first["total"] == 2
    assert first["clipping"]["quote"]
    assert first["clipping"]["book_title"] in {"The Night Circus", "Fourth Wing"}

    second = client.get(f"/api/clippings/random?exclude_id={first['clipping']['id']}").json()
    assert second["total"] == 2
    assert second["clipping"]["id"] != first["clipping"]["id"]

    # Settings reflects clippings_count
    assert client.get("/api/settings").json()["clippings_count"] == 2
