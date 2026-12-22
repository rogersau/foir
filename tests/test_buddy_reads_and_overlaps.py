"""Hermetic tests for shared household buddy reads and profile overlap discovery.

Covers:
- Household taste compatibility scoring, shared TBR, shared reading, mutual favorites,
  and overlap recommendations
- Strict privacy controls (`share_favorites_with_friends` opt-out and
  `share_name_on_favorites` anonymous vs named labels)
- Buddy read creation, joining, shared EPUB auto-linking, live progress sync from
  both book PATCH and EPUB reader progress PUT
- Spoiler-safe check-in notes gated by each reader's current progress %
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.services.auth import generate_pair_code, reset_pair_rate_limits
from app.services.ebook_library import save_epub_to_library
from app.services.users import clear_user_db_cache, get_user_db


def _minimal_epub(title: str, author: str) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
        "</container>"
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title><dc:creator>{author}</dc:creator><dc:language>en</dc:language>"
        "</metadata>"
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
        '<spine><itemref idref="c1"/></spine></package>'
    )
    ch = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Chapter 1</h1>'
        "<p>A shared buddy read begins on a rainy evening with two mugs of tea.</p></body></html>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/c1.xhtml", ch)
    return buf.getvalue()


@pytest.fixture()
def household_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main_module.settings, "reader_name", "Alex")
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", True)
    monkeypatch.setattr(main_module.settings, "device_session_days", 365)
    monkeypatch.setattr(main_module.settings, "pair_code_ttl_minutes", 15)
    monkeypatch.setattr(main_module.settings, "public_url", "https://books.example.com")
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")
    (tmp_path / "books").mkdir(parents=True, exist_ok=True)
    central = Database(db_path=tmp_path / "central.db")
    monkeypatch.setattr(main_module, "db", central)
    reset_pair_rate_limits()
    clear_user_db_cache()
    yield central
    reset_pair_rate_limits()
    clear_user_db_cache()


def _new_client() -> TestClient:
    return TestClient(main_module.app, base_url="https://books.example.com")


def _pair_user(central: Database, user_id: int, label: str) -> TestClient:
    code = generate_pair_code(central, label=label, user_id=user_id)["code"]
    client = _new_client()
    resp = client.post("/api/auth/pair", json={"code": code, "device_name": label})
    assert resp.status_code == 200, resp.text
    return client


def _create_member(primary: TestClient, name: str) -> dict[str, Any]:
    resp = primary.post(
        "/api/admin/users",
        json={"display_name": name, "change_requests_require_approval": False},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_household_overlaps_and_privacy_controls(household_env: Database) -> None:
    central = household_env
    alex = _pair_user(central, 1, "Alex Phone")

    # Single-reader graceful state
    solo = alex.get("/api/household/overlaps").json()
    assert solo["household_size"] == 1
    assert solo["members"] == []

    sam_user = _create_member(alex, "Sam")
    casey_user = _create_member(alex, "Casey")
    stealth_user = _create_member(alex, "Stealth")

    sam = _pair_user(central, sam_user["id"], "Sam Phone")
    casey = _pair_user(central, casey_user["id"], "Casey Phone")
    stealth = _pair_user(central, stealth_user["id"], "Stealth Phone")

    # Privacy toggles: Sam shares name, Casey stays anonymous, Stealth opts out entirely
    sam.put("/api/settings", json={"share_name_on_favorites": True})
    stealth.put("/api/settings", json={"share_favorites_with_friends": False})

    # Populate books
    alex.post(
        "/api/books",
        json={
            "title": "Shared Destiny",
            "author": "Morgan Vance",
            "shelf": "to-read",
            "tropes": ["Slow Burn", "Romantasy"],
        },
    )
    alex.post(
        "/api/books",
        json={
            "title": "Our Mutual Gem",
            "author": "Morgan Vance",
            "shelf": "read",
            "rating": 5.0,
            "tropes": ["Slow Burn", "Found Family"],
        },
    )

    sam.post(
        "/api/books",
        json={
            "title": "Shared Destiny",
            "author": "Morgan Vance",
            "shelf": "to-read",
            "tropes": ["Slow Burn", "Romantasy"],
        },
    )
    sam.post(
        "/api/books",
        json={
            "title": "Our Mutual Gem",
            "author": "Morgan Vance",
            "shelf": "read",
            "rating": 4.5,
            "tropes": ["Slow Burn", "Found Family"],
        },
    )
    sam.post(
        "/api/books",
        json={
            "title": "Sam's 5-Star Rec",
            "author": "Elena Rose",
            "shelf": "read",
            "rating": 5.0,
            "tropes": ["Slow Burn"],
        },
    )

    casey.post(
        "/api/books",
        json={
            "title": "Shared Destiny",
            "author": "Morgan Vance",
            "shelf": "to-read",
            "tropes": ["Slow Burn"],
        },
    )

    stealth.post(
        "/api/books",
        json={
            "title": "Secret Book",
            "author": "Hidden Author",
            "shelf": "read",
            "rating": 5.0,
        },
    )

    ov = alex.get("/api/household/overlaps").json()
    assert ov["household_size"] == 4
    assert ov["sharing_readers_count"] == 2  # Sam + Casey only (Stealth opted out)

    names = [m["display_name"] for m in ov["members"]]
    assert "Sam" in names
    assert "Casey" not in names  # Anonymized!
    assert any(n.startswith("Household Reader #") for n in names)
    assert all("Stealth" not in n for n in names)

    sam_summary = next(m for m in ov["members"] if m["display_name"] == "Sam")
    assert sam_summary["compatibility_pct"] >= 40
    assert "Morgan Vance" in sam_summary["shared_authors"]
    assert "Slow Burn" in sam_summary["shared_tropes"]

    assert any(b["title"] == "Shared Destiny" for b in ov["shared_tbr"])
    shared_tbr_book = next(b for b in ov["shared_tbr"] if b["title"] == "Shared Destiny")
    assert len(shared_tbr_book["other_readers"]) == 2
    assert any(b["title"] == "Our Mutual Gem" for b in ov["mutual_favorites"])
    assert any(b["title"] == "Sam's 5-Star Rec" for b in ov["overlap_recommendations"])


def test_buddy_read_progress_sync_and_spoiler_safe_notes(household_env: Database) -> None:
    central = household_env
    alex = _pair_user(central, 1, "Alex Phone")
    sam_user = _create_member(alex, "Sam")
    sam = _pair_user(central, sam_user["id"], "Sam Phone")

    # Alex has book with saved EPUB
    alex_book = alex.post(
        "/api/books",
        json={
            "title": "Winter Harbor",
            "author": "Claire Vale",
            "shelf": "to-read",
        },
    ).json()
    save_epub_to_library(
        central,
        alex_book,
        _minimal_epub("Winter Harbor", "Claire Vale"),
        title="Winter Harbor",
        author="Claire Vale",
    )

    # Alex starts buddy read and invites Sam
    created = alex.post(
        "/api/buddy-reads",
        json={
            "book_id": alex_book["id"],
            "target_date": "2027-01-15",
            "invite_user_ids": [sam_user["id"]],
        },
    )
    assert created.status_code == 201, created.text
    br = created.json()
    assert br["joined"] is True
    assert br["has_epub"] is True
    assert len(br["members"]) == 2

    # Sam joins -> gets book added & shared EPUB linked automatically!
    joined = sam.post(f"/api/buddy-reads/{br['id']}/join")
    assert joined.status_code == 200, joined.text
    sam_br = joined.json()
    assert sam_br["joined"] is True
    assert sam_br["viewer_has_epub"] is True
    sam_book_id = sam_br["my_book_id"]
    assert sam_book_id is not None

    # Alex reads to 72% inside the EPUB reader -> auto-syncs buddy read progress!
    alex.put(
        f"/api/books/{alex_book['id']}/reader/progress",
        json={"chapter_index": 0, "chapter_title": "Chapter 14", "percent": 72.0},
    )
    # Sam updates progress to 20% via normal book PATCH -> auto-syncs too!
    sam.patch(f"/api/books/{sam_book_id}", json={"progress_pct": 20})

    # Alex posts an early note (15%) and a late spoiler note (72%)
    early = alex.post(
        f"/api/buddy-reads/{br['id']}/notes",
        json={"note": "Loving the opening atmosphere!", "progress_pct": 15, "chapter_label": "Ch 3"},
    )
    late = alex.post(
        f"/api/buddy-reads/{br['id']}/notes",
        json={"note": "THAT BETRAYAL IN CHAPTER 14!", "progress_pct": 72, "chapter_label": "Ch 14"},
    )
    assert early.status_code == 201
    assert late.status_code == 201

    # From Sam's perspective (at 20%), early note is unlocked and late note is spoiler-locked!
    sam_list = sam.get("/api/buddy-reads").json()
    notes_for_sam = {n["id"]: n for n in sam_list[0]["notes"]}
    assert notes_for_sam[early.json()["id"]]["spoiler_locked"] is False
    assert notes_for_sam[late.json()["id"]]["spoiler_locked"] is True

    # Members progress reflects synced values
    members_by_uid = {m["user_id"]: m for m in sam_list[0]["members"]}
    assert members_by_uid[1]["progress_pct"] == 72
    assert members_by_uid[1]["current_chapter"] == "Chapter 14"
    assert members_by_uid[sam_user["id"]]["progress_pct"] == 20

    # Once Sam catches up to 75%, Alex's 72% note automatically unlocks!
    sam.patch(f"/api/buddy-reads/{br['id']}", json={"progress_pct": 75})
    sam_list_after = sam.get("/api/buddy-reads").json()
    notes_after = {n["id"]: n for n in sam_list_after[0]["notes"]}
    assert notes_after[late.json()["id"]]["spoiler_locked"] is False

    # Sam cannot delete Alex's note; Alex can delete their own note
    assert sam.delete(f"/api/buddy-reads/{br['id']}/notes/{late.json()['id']}").status_code == 404
    assert alex.delete(f"/api/buddy-reads/{br['id']}/notes/{late.json()['id']}").status_code == 200
