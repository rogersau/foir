"""Tests for Swipe Super-Fetch (Shared Library fast-link, external fetch & daily quota)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services.ebook_library import save_epub_to_library
from app.services.users import clear_user_db_cache
from app.sources.base import BookQuery, BookSource


def _make_valid_epub(title: str = "Starlight Heist", author: str = "Jane Doe") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?>'
            '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            "<rootfiles>"
            '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/>'
            "</rootfiles></container>",
        )
        zf.writestr(
            "content.opf",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            f"<dc:title>{title}</dc:title>"
            f"<dc:creator>{author}</dc:creator>"
            "<dc:language>en</dc:language>"
            "</metadata>"
            '<manifest><item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/></manifest>'
            '<spine><itemref idref="ch1"/></spine>'
            "</package>",
        )
        zf.writestr(
            "ch1.xhtml",
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch 1</title></head>'
            "<body><h1>Chapter 1</h1><p>" + ("Once upon a midnight dreary. " * 40) + "</p></body></html>",
        )
    return buf.getvalue()


class _FakeExternalSource(BookSource):
    source_id = "fake_zlib"
    display_name = "Fake Z-Library"
    description = "Test double external EPUB source"
    supports_epub_download = True

    def __init__(self, books_by_title: dict[str, bytes]) -> None:
        self.books_by_title = {k.lower(): v for k, v in books_by_title.items()}
        self.fetch_calls: list[str] = []

    def is_configured(self, db: Database) -> bool:
        return True

    async def find_options(self, query: BookQuery, client, db: Database) -> list[SourceOption]:
        key = query.title.strip().lower()
        if key not in self.books_by_title:
            return []
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label="Download EPUB",
                file_id=key,
                format="epub",
                can_send_to_kindle=True,
                details=f"{query.title} - {query.author}",
            )
        ]

    async def fetch_epub(self, file_id: str, url: str, client, db: Database) -> tuple[bytes, str]:
        self.fetch_calls.append(file_id)
        return self.books_by_title[file_id], f"{file_id}.epub"


def _setup_env(tmp_path: Path, monkeypatch):
    clear_user_db_cache()
    db_path = tmp_path / "foir.db"
    books_dir = tmp_path / "books"
    books_dir.mkdir(parents=True, exist_ok=True)
    test_db = Database(db_path)
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(settings, "device_auth_enabled", True)
    monkeypatch.setattr(settings, "allow_localhost_bypass", False)
    monkeypatch.setattr(settings, "nightmail_api_key", "")
    monkeypatch.setattr(settings, "nightmail_from_email", "")
    return test_db, books_dir


def _pair_user(client: TestClient, central: Database, user_id: int, label: str) -> str:
    from app.services.auth import generate_pair_code

    created = generate_pair_code(central, label=label, user_id=user_id)
    resp = client.post(
        "/api/auth/pair",
        json={"code": created["code"], "device_name": label},
    )
    assert resp.status_code == 200
    cookie = resp.cookies.get("foir_device")
    assert cookie
    return cookie


def test_user_daily_auto_fetch_limits_and_admin_update(tmp_path: Path, monkeypatch) -> None:
    test_db, _ = _setup_env(tmp_path, monkeypatch)
    monkeypatch.setattr(settings, "device_auth_enabled", False)

    with TestClient(main_module.app) as client:
        users = client.get("/api/admin/users").json()
        assert len(users) == 1
        assert users[0]["is_primary"] is True
        assert users[0]["daily_auto_fetch_limit"] == 0
        assert users[0]["auto_fetches_today"] == 0

        created = client.post(
            "/api/admin/users",
            json={"display_name": "Sarah"},
        )
        assert created.status_code == 201
        sarah = created.json()
        assert sarah["daily_auto_fetch_limit"] == 3
        assert sarah["auto_fetches_today"] == 0

        updated = client.patch(
            f"/api/admin/users/{sarah['id']}",
            json={"daily_auto_fetch_limit": 5},
        )
        assert updated.status_code == 200
        assert updated.json()["daily_auto_fetch_limit"] == 5


def test_super_fetch_links_shared_library_with_zero_quota(tmp_path: Path, monkeypatch) -> None:
    test_db, _ = _setup_env(tmp_path, monkeypatch)
    epub_bytes = _make_valid_epub("Velvet Crown", "Ava Lin")

    # Primary user saves the book & EPUB into the shared pool.
    primary_book, _ = test_db.upsert_book(
        {"title": "Velvet Crown", "author": "Ava Lin", "shelf": "read"}
    )
    save_epub_to_library(test_db, primary_book, epub_bytes, title="Velvet Crown", author="Ava Lin")

    from app.services.users import create_reader_user

    friend = create_reader_user(test_db, display_name="Sarah", daily_auto_fetch_limit=1)
    # Put Sarah at her daily external limit already — Shared Library must STILL work!
    test_db.record_auto_fetch_usage(user_id=friend["id"], book_title="Earlier Book", source_id="fake_zlib")

    fake_source = _FakeExternalSource({"velvet crown": epub_bytes})
    monkeypatch.setattr(main_module, "fetch_order_sources", lambda _db: [fake_source])

    with TestClient(main_module.app) as client:
        cookie = _pair_user(client, test_db, friend["id"], "Sarah Phone")
        resp = client.post(
            "/api/swipe/super-fetch",
            json={"title": "Velvet Crown", "author": "Ava Lin"},
            cookies={"foir_device": cookie},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "linked_shared"
        assert data["has_epub"] is True
        assert data["used_quota"] is False
        assert data["book"]["has_epub"] is True
        assert fake_source.fetch_calls == []
        assert test_db.count_auto_fetches_today(friend["id"]) == 1


def test_super_fetch_external_enforces_daily_cap_and_skips_quota_on_miss(
    tmp_path: Path, monkeypatch
) -> None:
    test_db, _ = _setup_env(tmp_path, monkeypatch)
    book1_bytes = _make_valid_epub("Starlight Heist", "Jane Doe")
    book2_bytes = _make_valid_epub("Midnight Crown", "Jane Doe")

    from app.services.users import create_reader_user

    friend = create_reader_user(test_db, display_name="Maya", daily_auto_fetch_limit=1)
    fake_source = _FakeExternalSource(
        {
            "starlight heist": book1_bytes,
            "midnight crown": book2_bytes,
        }
    )
    monkeypatch.setattr(main_module, "fetch_order_sources", lambda _db: [fake_source])

    with TestClient(main_module.app) as client:
        cookie = _pair_user(client, test_db, friend["id"], "Maya Phone")

        # 1. Missing book returns not_found and does NOT burn quota.
        miss = client.post(
            "/api/swipe/super-fetch",
            json={"title": "Nonexistent Novel", "author": "Nobody"},
            cookies={"foir_device": cookie},
        )
        assert miss.status_code == 200
        assert miss.json()["status"] == "not_found"
        assert miss.json()["used_quota"] is False
        assert miss.json()["remaining_today"] == 1
        assert test_db.count_auto_fetches_today(friend["id"]) == 0

        # 2. First real external fetch succeeds and uses 1 quota.
        hit = client.post(
            "/api/swipe/super-fetch",
            json={"title": "Starlight Heist", "author": "Jane Doe"},
            cookies={"foir_device": cookie},
        )
        assert hit.status_code == 200
        hit_data = hit.json()
        assert hit_data["status"] == "fetched"
        assert hit_data["has_epub"] is True
        assert hit_data["used_quota"] is True
        assert hit_data["remaining_today"] == 0
        assert hit_data["book"]["has_epub"] is True
        assert fake_source.fetch_calls == ["starlight heist"]
        # Saved to shared pool so other readers can reuse it free!
        assert test_db.find_shared_epub(title="Starlight Heist", author="Jane Doe") is not None

        # 3. Second external fetch is cleanly capped (still saved to TBR, source NOT called).
        capped = client.post(
            "/api/swipe/super-fetch",
            json={"title": "Midnight Crown", "author": "Jane Doe"},
            cookies={"foir_device": cookie},
        )
        assert capped.status_code == 200
        capped_data = capped.json()
        assert capped_data["status"] == "quota_reached"
        assert capped_data["has_epub"] is False
        assert capped_data["used_quota"] is False
        assert capped_data["remaining_today"] == 0
        assert capped_data["book"]["shelf"] == "to-read"
        assert fake_source.fetch_calls == ["starlight heist"]


def test_primary_user_has_unlimited_super_fetches_and_book_send_to_kindle(
    tmp_path: Path, monkeypatch
) -> None:
    test_db, _ = _setup_env(tmp_path, monkeypatch)
    book1_bytes = _make_valid_epub("First Gem", "Author A")
    book2_bytes = _make_valid_epub("Second Gem", "Author B")

    fake_source = _FakeExternalSource(
        {"first gem": book1_bytes, "second gem": book2_bytes}
    )
    monkeypatch.setattr(main_module, "fetch_order_sources", lambda _db: [fake_source])

    sent_payloads: list[dict] = []
    from app.services import kindle_delivery

    monkeypatch.setattr(
        kindle_delivery,
        "_send_email_sync",
        lambda **kwargs: sent_payloads.append(kwargs),
    )
    test_db.set_settings_overrides(
        {
            "kindle_email": "stef@kindle.com",
            "smtp_host": "smtp.example.com",
            "smtp_from_email": "books@example.com",
        }
    )

    with TestClient(main_module.app) as client:
        primary = test_db.ensure_primary_user()
        cookie = _pair_user(client, test_db, primary["id"], "Stef Phone")

        r1 = client.post(
            "/api/swipe/super-fetch",
            json={"title": "First Gem", "author": "Author A"},
            cookies={"foir_device": cookie},
        )
        r2 = client.post(
            "/api/swipe/super-fetch",
            json={"title": "Second Gem", "author": "Author B"},
            cookies={"foir_device": cookie},
        )
        assert r1.status_code == 200 and r1.json()["status"] == "fetched"
        assert r2.status_code == 200 and r2.json()["status"] == "fetched"
        assert r2.json()["daily_limit"] == 0
        assert r2.json()["remaining_today"] is None

        # Verify POST /api/books/{id}/send-to-kindle works directly on the fetched book!
        book_id = r1.json()["book"]["id"]
        send_resp = client.post(
            f"/api/books/{book_id}/send-to-kindle",
            cookies={"foir_device": cookie},
        )
        assert send_resp.status_code == 200
        assert send_resp.json()["status"] == "sent"
        assert len(sent_payloads) == 1
        assert sent_payloads[0]["to_email"] == "stef@kindle.com"
