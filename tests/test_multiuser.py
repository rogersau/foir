"""Hermetic multi-user tests: readers, pairing isolation, shared EPUBs, wishes, catalog."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.services import recommender, t3_requests
from app.services import kindle_delivery
from app.services.auth import generate_pair_code, reset_pair_rate_limits
from app.services.ebook_library import saved_epub_path
from app.services.users import clear_user_db_cache, get_user_db


def _make_epub(title: str, creator: str, identifier: str = "urn:isbn:9780141439518") -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{creator}</dc:creator>"
        f"<dc:identifier>{identifier}</dc:identifier>"
        "<dc:language>en</dc:language>"
        "</metadata>"
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
        "</package>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/c1.xhtml", "<html><body><p>hello shared reader</p></body></html>")
    return buf.getvalue()


@pytest.fixture()
def multi_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(main_module.settings, "reader_name", "Stef")
    monkeypatch.setattr(main_module.settings, "gift_note", "env gift")
    monkeypatch.setattr(main_module.settings, "gift_note_from", "env from")
    monkeypatch.setattr(main_module.settings, "kindle_email", "stef.env@kindle.com")
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", True)
    monkeypatch.setattr(main_module.settings, "device_session_days", 365)
    monkeypatch.setattr(main_module.settings, "pair_code_ttl_minutes", 15)
    monkeypatch.setattr(main_module.settings, "public_url", "https://books.example.com")
    monkeypatch.setattr(main_module.settings, "t3_bridge_url", "")
    monkeypatch.setattr(main_module.settings, "t3_bridge_token", "")
    monkeypatch.setattr(main_module.settings, "t3_provider", "")
    monkeypatch.setattr(main_module.settings, "t3_model", "")
    monkeypatch.setattr(main_module.settings, "llm_provider", "none")
    monkeypatch.setattr(main_module.settings, "nightmail_api_key", "")
    monkeypatch.setattr(main_module.settings, "nightmail_from_email", "")
    monkeypatch.setattr(main_module.settings, "smtp_host", "")
    monkeypatch.setattr(main_module.settings, "smtp_username", "")
    monkeypatch.setattr(main_module.settings, "smtp_from_email", "")
    monkeypatch.setattr(main_module.settings, "smtp_password", "")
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
    central: Database,
    primary: TestClient,
    name: str,
    *,
    require_approval: bool = True,
    gift_note: str = "",
) -> dict[str, Any]:
    resp = primary.post(
        "/api/admin/users",
        json={
            "display_name": name,
            "change_requests_require_approval": require_approval,
            "gift_note": gift_note,
        },
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _pair_friend(
    primary: TestClient,
    user_id: int,
    device_name: str,
) -> tuple[TestClient, dict[str, Any], dict[str, Any]]:
    code_resp = primary.post(
        "/api/auth/pair-codes",
        json={"label": device_name, "user_id": user_id},
    )
    assert code_resp.status_code == 200, code_resp.text
    code_body = code_resp.json()
    assert code_body["user_id"] == user_id
    assert code_body.get("user_name")

    client = _new_client()
    pair_resp = client.post(
        "/api/auth/pair",
        json={"code": code_body["code"], "device_name": device_name},
    )
    assert pair_resp.status_code == 200, pair_resp.text
    assert pair_resp.json()["device"]["user_id"] == user_id
    return client, code_body, pair_resp.json()


def test_primary_auto_seeded_and_unpaired_flows_route_to_primary(
    multi_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    central, _ = multi_env
    monkeypatch.setattr(settings, "device_auth_enabled", False)
    client = _new_client()

    users = central.list_users()
    assert len(users) == 1
    assert users[0]["is_primary"] is True
    assert users[0]["slug"] == "primary"

    status = client.get("/api/auth/status").json()
    assert status["user"]["id"] == users[0]["id"]
    assert status["user"]["is_primary"] is True
    assert status["user"]["display_name"] == "Stef"

    created = client.post(
        "/api/books",
        json={"title": "Primary Shelf Book", "author": "Primary Author", "shelf": "read"},
    )
    assert created.status_code == 200, created.text
    assert [b["id"] for b in client.get("/api/books").json()] == [created.json()["id"]]
    assert [b["title"] for b in central.list_books()] == ["Primary Shelf Book"]


def test_admin_users_crud_and_primary_protection(multi_env) -> None:
    central, _ = multi_env
    primary = _primary_client(central)
    primary_id = central.ensure_primary_user()["id"]

    assert primary.get("/api/admin/users").status_code == 200
    initial = primary.get("/api/admin/users").json()
    assert len(initial) == 1
    assert initial[0]["is_primary"] is True
    assert initial[0]["book_count"] == 0

    friend = _create_friend(central, primary, "Friend A", gift_note="Welcome!")
    friend_id = friend["id"]
    assert friend["slug"] == "friend-a"
    assert friend["gift_note"] == "Welcome!"
    assert friend["change_requests_require_approval"] is True
    assert friend["book_count"] == 0
    assert friend["device_count"] == 0

    listed = primary.get("/api/admin/users").json()
    assert {u["id"] for u in listed} == {primary_id, friend_id}

    patched = primary.patch(
        f"/api/admin/users/{friend_id}",
        json={
            "display_name": "Alex",
            "change_requests_require_approval": False,
            "gift_note": "Updated note",
        },
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["display_name"] == "Alex"
    assert patched.json()["change_requests_require_approval"] is False
    assert patched.json()["gift_note"] == "Updated note"
    assert central.get_user(friend_id)["display_name"] == "Alex"
    friend_settings = get_user_db(central, friend_id).get_settings_overrides()
    assert friend_settings["reader_name"] == "Alex"
    assert friend_settings["gift_note"] == "Updated note"

    # Pair a device for the friend, then delete the friend -> devices revoked.
    friend_client, _, pair_body = _pair_friend(primary, friend_id, "Alex Phone")
    assert friend_client.get("/api/books").status_code == 200
    assert primary.get("/api/admin/users").json()[1]["device_count"] == 1

    deleted = primary.delete(f"/api/admin/users/{friend_id}")
    assert deleted.status_code == 200
    assert deleted.json() == {"deleted": True}
    assert central.get_user(friend_id) is None
    assert friend_client.get("/api/books").status_code == 401
    assert pair_body["device"]["id"] > 0
    assert friend_id not in {u["id"] for u in primary.get("/api/admin/users").json()}

    # Primary reader cannot be deleted; missing users return 404.
    assert primary.delete(f"/api/admin/users/{primary_id}").status_code == 400
    assert primary.patch("/api/admin/users/99999", json={"display_name": "Nope"}).status_code == 404
    assert primary.delete("/api/admin/users/99999").status_code == 404

    # Pairing code for a missing user id is rejected.
    missing_code = primary.post(
        "/api/auth/pair-codes",
        json={"label": "Ghost", "user_id": 99999},
    )
    assert missing_code.status_code == 404


def test_device_pairing_isolation_and_reader_settings(
    multi_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    central, _ = multi_env
    primary = _primary_client(central)
    friend_a = _create_friend(central, primary, "Friend A")
    friend_b = _create_friend(central, primary, "Friend B")
    client_a, code_a, pair_a = _pair_friend(primary, friend_a["id"], "Friend A Phone")
    client_b, code_b, pair_b = _pair_friend(primary, friend_b["id"], "Friend B Phone")
    assert code_a["user_name"] == "Friend A"
    assert code_b["user_name"] == "Friend B"
    assert pair_a["user"]["id"] == friend_a["id"]
    assert pair_b["user"]["id"] == friend_b["id"]

    status_a = client_a.get("/api/auth/status").json()
    assert status_a["user"]["id"] == friend_a["id"]
    assert status_a["user"]["display_name"] == "Friend A"
    assert status_a["user"]["is_primary"] is False
    assert status_a["user"]["change_requests_require_approval"] is True

    # Separate SQLite databases for books, shelves, clippings, and profile stats.
    book_a = client_a.post(
        "/api/books",
        json={
            "title": "Friend A's Book",
            "author": "Author A",
            "shelf": "read",
            "rating": 5,
        },
    ).json()
    client_b.post(
        "/api/books",
        json={"title": "Friend B's Book", "author": "Author B", "shelf": "currently-reading"},
    )
    primary.post(
        "/api/books",
        json={"title": "Stef's Book", "author": "Author S", "shelf": "read"},
    )

    assert [b["title"] for b in client_a.get("/api/books").json()] == ["Friend A's Book"]
    assert [b["title"] for b in client_b.get("/api/books").json()] == ["Friend B's Book"]
    assert [b["title"] for b in primary.get("/api/books").json()] == ["Stef's Book"]
    assert [b["title"] for b in client_a.get("/api/books", params={"shelf": "read"}).json()] == [
        "Friend A's Book"
    ]
    assert client_b.get("/api/books", params={"shelf": "read"}).json() == []
    assert primary.get("/api/books", params={"shelf": "currently-reading"}).json() == []

    # Clippings live per reader as well.
    db_a = get_user_db(central, friend_a["id"])
    db_b = get_user_db(central, friend_b["id"])
    assert db_a.upsert_clipping(
        dedup_hash="hash-a",
        book_title="Friend A's Book",
        book_author="Author A",
        quote="A secret quote only for Friend A.",
    )
    assert db_b.upsert_clipping(
        dedup_hash="hash-b",
        book_title="Friend B's Book",
        book_author="Author B",
        quote="A different quote only for Friend B.",
    )
    clipping_a = client_a.get("/api/clippings/random").json()
    clipping_b = client_b.get("/api/clippings/random").json()
    assert clipping_a["total"] == 1
    assert clipping_a["clipping"]["quote"].startswith("A secret quote")
    assert clipping_b["total"] == 1
    assert clipping_b["clipping"]["quote"].startswith("A different quote")
    assert primary.get("/api/clippings/random").json()["total"] == 0
    assert client_a.get(f"/api/books/{book_a['id']}/clippings").json() != []

    assert client_a.get("/api/profile").json()["stats"]["total_books"] == 1
    assert client_b.get("/api/profile").json()["stats"]["total_books"] == 1
    assert primary.get("/api/profile").json()["stats"]["total_books"] == 1

    # Friend A never inherits .env personal settings.
    monkeypatch.setattr(settings, "smtp_from_email", "")
    monkeypatch.setattr(settings, "smtp_username", "foir-sender@example.com")
    settings_a = client_a.get("/api/settings").json()
    assert settings_a["reader_name"] == "Friend A"
    assert settings_a["gift_note"] == ""
    assert settings_a["gift_note_from"] == ""
    assert settings_a["kindle_email"] == ""
    assert settings_a["smtp_from_email"] == "foir-sender@example.com"
    assert settings_a["current_user"]["id"] == friend_a["id"]
    assert "t3_bridge_url" not in settings_a
    assert "openai_api_key_set" not in settings_a
    assert "smtp_host" not in settings_a

    # Friend A cannot read/write admin settings even when no admin password is set.
    assert client_a.get("/api/admin/settings").status_code in (401, 403)
    assert client_a.put("/api/admin/settings", json={"reader_name": "Hijack"}).status_code in (
        401,
        403,
    )
    assert client_a.get("/api/admin/users").status_code == 403
    assert client_a.get("/api/auth/devices").status_code == 403
    assert client_a.put(
        "/api/settings", json={"t3_bridge_url": "http://evil.example"}
    ).status_code == 403

    # Friend A can set their own personal settings, and reader_name syncs display_name.
    updated = client_a.put(
        "/api/settings",
        json={"kindle_email": "friend-a@kindle.com", "reader_name": "Aria"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["kindle_email"] == "friend-a@kindle.com"
    assert body["reader_name"] == "Aria"
    assert body["current_user"]["display_name"] == "Aria"
    assert central.get_user(friend_a["id"])["display_name"] == "Aria"
    assert client_a.get("/api/auth/status").json()["user"]["display_name"] == "Aria"
    assert client_b.get("/api/settings").json()["kindle_email"] == ""
    assert primary.get("/api/settings").json()["kindle_email"] == "stef.env@kindle.com"
    assert db_a.get_settings_overrides()["kindle_email"] == "friend-a@kindle.com"
    assert "kindle_email" not in db_b.get_settings_overrides()


def test_shared_epub_single_file_and_safe_delete(multi_env, monkeypatch: pytest.MonkeyPatch) -> None:
    central, books_dir = multi_env
    primary = _primary_client(central)
    friend_a = _create_friend(central, primary, "Friend A")
    friend_b = _create_friend(central, primary, "Friend B")
    client_a, _, _ = _pair_friend(primary, friend_a["id"], "Friend A Phone")
    client_b, _, _ = _pair_friend(primary, friend_b["id"], "Friend B Phone")
    primary.put("/api/settings", json={"kindle_email": "stef.env@kindle.com"})
    client_a.put("/api/settings", json={"kindle_email": "friend-a@kindle.com"})
    client_b.put("/api/settings", json={"kindle_email": "friend-b@kindle.com"})

    epub_bytes = _make_epub("Shared Story", "Shared Author")
    upload = client_a.post(
        "/api/import/epubs",
        files={"files": ("Shared Story.epub", epub_bytes, "application/epub+zip")},
        data={"shelf": "read"},
    )
    assert upload.status_code == 200, upload.text
    assert upload.json()["imported"] == 1
    assert len(list(books_dir.glob("*.epub"))) == 1
    shared_row = central.find_shared_epub(title="Shared Story", author="Shared Author")
    assert shared_row is not None
    shared_id = shared_row["id"]
    disk_path = saved_epub_path(shared_row["rel_path"])
    assert disk_path is not None and disk_path.is_file()

    shared_a = client_a.get("/api/books").json()[0]
    assert shared_a["has_epub"] is True

    listed_b = client_b.get("/api/shared-epubs")
    assert listed_b.status_code == 200, listed_b.text
    items_b = listed_b.json()
    assert len(items_b) == 1
    item = items_b[0]
    assert item["id"] == shared_id
    assert item["title"] == "Shared Story"
    assert item["filename"] == disk_path.name
    assert item["in_my_library"] is False
    assert item["my_book_id"] is None
    assert "added_by_user_id" not in item

    added = client_b.post(
        f"/api/shared-epubs/{shared_id}/add",
        json={"shelf": "to-read"},
    )
    assert added.status_code == 200, added.text
    book_b = added.json()
    assert book_b["title"] == "Shared Story"
    assert book_b["shelf"] == "to-read"
    assert book_b["has_epub"] is True
    assert book_b["epub_filename"] == disk_path.name
    assert book_b["source_origin"] == "shared"

    # Zero file duplication: both readers point at the same single file.
    assert len(list(books_dir.glob("*.epub"))) == 1
    db_a = get_user_db(central, friend_a["id"])
    db_b = get_user_db(central, friend_b["id"])
    book_a_row = db_a.list_books()[0]
    book_b_row = db_b.get_book(book_b["id"])
    assert book_a_row["epub_path"] == book_b_row["epub_path"]
    assert book_b_row["epub_path"] == shared_row["rel_path"]

    listed_after = client_b.get("/api/shared-epubs").json()[0]
    assert listed_after["in_my_library"] is True
    assert listed_after["my_book_id"] == book_b["id"]
    assert listed_after["my_shelf"] == "to-read"

    # Friend A removing their copy must not unlink the shared file from Friend B.
    deleted = client_a.delete(f"/api/books/{shared_a['id']}")
    assert deleted.status_code == 200
    assert client_a.get("/api/books").json() == []
    assert len(list(books_dir.glob("*.epub"))) == 1
    assert disk_path.is_file()

    download_b = client_b.get(f"/api/books/{book_b['id']}/epub")
    assert download_b.status_code == 200
    assert download_b.content == epub_bytes
    shared_download = client_b.get(f"/api/shared-epubs/{shared_id}/download")
    assert shared_download.status_code == 200
    assert shared_download.headers["content-type"].startswith("application/epub+zip")
    assert shared_download.content == epub_bytes

    # Send-to-Kindle uses Friend B's own kindle email and the shared bytes.
    sent_calls: list[dict[str, Any]] = []

    def fake_send_email(**kwargs: Any) -> None:
        sent_calls.append(kwargs)

    monkeypatch.setattr(kindle_delivery, "_send_email_sync", fake_send_email)
    monkeypatch.setattr(settings, "smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "smtp_username", "foir-sender@example.com")
    monkeypatch.setattr(settings, "smtp_from_email", "foir-sender@example.com")
    monkeypatch.setattr(settings, "smtp_password", "secret")
    sent = client_b.post(f"/api/shared-epubs/{shared_id}/send-to-kindle")
    assert sent.status_code == 200, sent.text
    assert sent.json()["status"] == "sent"
    assert sent.json()["to"] == "friend-b@kindle.com"
    assert len(sent_calls) == 1
    assert sent_calls[0]["to_email"] == "friend-b@kindle.com"
    assert sent_calls[0]["from_email"] == "foir-sender@example.com"
    assert sent_calls[0]["epub_bytes"] == epub_bytes


def test_gated_change_requests_isolated_and_approved_or_declined(
    multi_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    central, _ = multi_env
    primary = _primary_client(central)
    friend_a = _create_friend(central, primary, "Friend A")
    friend_b = _create_friend(central, primary, "Friend B")
    client_a, _, _ = _pair_friend(primary, friend_a["id"], "Friend A Phone")
    client_b, _, _ = _pair_friend(primary, friend_b["id"], "Friend B Phone")

    primary.put(
        "/api/settings",
        json={
            "t3_bridge_url": "http://t3-bridge.test:3774",
            "t3_bridge_token": "bridge-token",
        },
    )

    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/health":
            return httpx.Response(200, json={"ok": True, "wishes_branch": "wishes"})
        if request.method == "POST" and request.url.path == "/threads":
            import json as _json

            body = _json.loads(request.content.decode("utf-8"))
            calls.append({"method": request.method, "url": str(request.url), "json": body})
            n = len(calls)
            return httpx.Response(
                201,
                json={
                    "thread_id": f"thr-{n}",
                    "title": body["title"],
                    "link": f"https://app.t3.codes/threads/env/thr-{n}",
                    "status": "starting",
                    "git_branch": "wishes",
                    "base_sha": "abc123",
                },
            )
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(t3_requests.httpx, "AsyncClient", patched_client)

    # Primary user's wish is dispatched immediately.
    primary_resp = primary.post(
        "/api/change-requests",
        json={"description": "Primary wish: tweak the header", "page_context": "Header"},
    )
    assert primary_resp.status_code == 201, primary_resp.text
    primary_wish = primary_resp.json()
    assert primary_wish["status"] == "starting"
    assert primary_wish["thread_id"] == "thr-1"
    assert primary_wish["user_id"] == central.ensure_primary_user()["id"]
    assert len(calls) == 1

    # Friends' wishes stay pending_approval and never hit the T3 bridge.
    a_resp = client_a.post(
        "/api/change-requests",
        json={"description": "Friend A wish: bigger covers", "page_context": "Shelves"},
    )
    assert a_resp.status_code == 201, a_resp.text
    wish_a = a_resp.json()
    assert wish_a["status"] == "pending_approval"
    assert wish_a["thread_id"] == ""
    assert wish_a["user_id"] == friend_a["id"]
    assert wish_a["requested_by"] == "Friend A"
    assert len(calls) == 1

    b_resp = client_b.post(
        "/api/change-requests",
        json={"description": "Friend B wish: add a reading timer"},
    )
    assert b_resp.status_code == 201, b_resp.text
    wish_b = b_resp.json()
    assert wish_b["status"] == "pending_approval"
    assert wish_b["user_id"] == friend_b["id"]
    assert len(calls) == 1

    # Wish isolation per reader.
    assert [w["id"] for w in primary.get("/api/change-requests").json()] == [primary_wish["id"]]
    assert [w["id"] for w in client_a.get("/api/change-requests").json()] == [wish_a["id"]]
    assert [w["id"] for w in client_b.get("/api/change-requests").json()] == [wish_b["id"]]

    # Cross-reader refresh/follow-up is hidden; pending follow-up is rejected.
    assert client_a.post(f"/api/change-requests/{wish_b['id']}/refresh").status_code == 404
    assert client_a.post(
        f"/api/change-requests/{wish_b['id']}/follow-up", json={"message": "sneaky"}
    ).status_code == 404
    pending_followup = client_a.post(
        f"/api/change-requests/{wish_a['id']}/follow-up",
        json={"message": "Any update yet?"},
    )
    assert pending_followup.status_code == 400
    assert "not linked to an active thread" in pending_followup.json()["detail"].lower()

    # Admin sees every reader's wish with ownership metadata.
    admin_list = primary.get("/api/admin/change-requests")
    assert admin_list.status_code == 200, admin_list.text
    admin_items = admin_list.json()
    assert {w["id"] for w in admin_items} == {
        primary_wish["id"],
        wish_a["id"],
        wish_b["id"],
    }
    by_id = {w["id"]: w for w in admin_items}
    assert by_id[wish_a["id"]]["user_id"] == friend_a["id"]
    assert by_id[wish_a["id"]]["user_name"] == "Friend A"
    assert by_id[wish_b["id"]]["user_id"] == friend_b["id"]
    assert by_id[wish_b["id"]]["user_name"] == "Friend B"

    # Status endpoint reports approval requirement for each reader.
    assert primary.get("/api/change-requests/status").json()["requires_approval"] is False
    assert client_a.get("/api/change-requests/status").json()["requires_approval"] is True

    # Approve Friend A's wish -> dispatches to bridge and transitions out of pending.
    approved = primary.post(f"/api/admin/change-requests/{wish_a['id']}/approve")
    assert approved.status_code == 200, approved.text
    approved_body = approved.json()
    assert approved_body["id"] == wish_a["id"]
    assert approved_body["status"] == "starting"
    assert approved_body["thread_id"] == "thr-2"
    assert approved_body["user_id"] == friend_a["id"]
    assert len(calls) == 2
    dispatched = calls[-1]["json"]
    assert dispatched["request_id"] == wish_a["id"]
    assert "Friend A wish: bigger covers" in dispatched["prompt"]
    assert "Requested by: Friend A" in dispatched["prompt"]

    # Declining Friend B's wish stores the custom reason and makes no bridge call.
    declined = primary.post(
        f"/api/admin/change-requests/{wish_b['id']}/decline",
        json={"reason": "Maybe next week — great idea!"},
    )
    assert declined.status_code == 200, declined.text
    declined_body = declined.json()
    assert declined_body["status"] == "declined"
    assert declined_body["reader_summary"] == "Maybe next week — great idea!"
    assert len(calls) == 2

    assert client_b.get("/api/change-requests").json()[0]["status"] == "declined"
    # Approving/declining a non-pending wish is rejected.
    assert primary.post(f"/api/admin/change-requests/{wish_b['id']}/approve").status_code == 400
    assert primary.post(
        f"/api/admin/change-requests/{wish_b['id']}/decline", json={"reason": "dup"}
    ).status_code == 400

    # Friends cannot approve their own wishes/admin list.
    assert client_a.post(f"/api/admin/change-requests/{wish_a['id']}/approve").status_code == 403
    assert client_a.get("/api/admin/change-requests").status_code == 403


def test_shared_catalog_books_cache_populates_cleanly(
    multi_env, monkeypatch: pytest.MonkeyPatch
) -> None:
    central, _ = multi_env
    primary = _primary_client(central)
    friend = _create_friend(central, primary, "Friend A")
    friend_client, _, _ = _pair_friend(primary, friend["id"], "Friend A Phone")

    created = friend_client.post(
        "/api/books",
        json={
            "title": "Catalog Cache Book",
            "author": "Shared Author",
            "isbn": "9780141439518",
            "cover_url": "https://covers.example/cache.jpg",
            "description": "A richly described book that belongs in the shared cache.",
            "genres": ["Fantasy", "Romance"],
            "shelf": "to-read",
        },
    )
    assert created.status_code == 200, created.text
    book = created.json()

    cached = central.get_catalog_book("Catalog Cache Book", "Shared Author")
    assert cached is not None
    assert cached["cover_url"] == "https://covers.example/cache.jpg"
    assert cached["description"].startswith("A richly described")
    assert cached["genres"] == ["Fantasy", "Romance"]
    assert cached["isbn"] == "9780141439518"
    assert cached["verified"] is True

    # Rich imports also populate the same central catalog without failing.
    uploaded = primary.post(
        "/api/books",
        json={
            "title": "Second Shared Cache Book",
            "author": "Other Author",
            "description": "From the primary reader's library.",
            "shelf": "read",
        },
    )
    assert uploaded.status_code == 200
    assert central.count_catalog_books() == 2

    # The recommender enrichment hook populates the catalog too.
    async def fake_verify(_client, *, title: str, author: str, isbn: str = "") -> dict[str, Any]:
        return {
            "title": title,
            "author": author,
            "isbn": isbn or "9780141439587",
            "cover_url": "https://covers.example/enriched.jpg",
            "description": "Enriched description for the catalog.",
            "published_year": 2020,
            "page_count": 320,
            "genres": ["Adventure"],
            "verified": True,
        }

    monkeypatch.setattr(recommender, "verify_and_enrich_book", fake_verify)
    plain = friend_client.post(
        "/api/books",
        json={
            "title": "Needs Enrichment",
            "author": "Enriched Author",
            "isbn": "9780141439587",
            "shelf": "to-read",
        },
    )
    assert plain.status_code == 200
    enriched = friend_client.post("/api/books/enrich", params={"limit": 5})
    assert enriched.status_code == 200, enriched.text
    assert enriched.json()["enriched"] >= 1
    enriched_cached = central.get_catalog_book("Needs Enrichment", "Enriched Author")
    assert enriched_cached is not None
    assert enriched_cached["cover_url"] == "https://covers.example/enriched.jpg"
    assert enriched_cached["genres"] == ["Adventure"]
    # The original rich book remains intact and readable.
    assert friend_client.get("/api/books").status_code == 200
    assert book["title"] == "Catalog Cache Book"
