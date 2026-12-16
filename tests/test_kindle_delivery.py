"""Unit tests for Send-to-Kindle delivery (Nightmail API + SMTP fallback)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import pytest

from app import config as config_module
from app.db import Database
from app.services import kindle_delivery


@pytest.fixture()
def isolated_email_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Database:
    for key in (
        "kindle_email",
        "nightmail_api_key",
        "nightmail_from_email",
        "smtp_host",
        "smtp_username",
        "smtp_password",
        "smtp_from_email",
    ):
        monkeypatch.setattr(config_module.settings, key, "")
    monkeypatch.setattr(config_module.settings, "nightmail_base_url", "https://nightmail.dev")
    return Database(db_path=tmp_path / "email.db")


@pytest.mark.asyncio
async def test_send_epub_via_nightmail_uploads_raw_and_sends(
    isolated_email_db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated_email_db.set_settings_overrides(
        {
            "kindle_email": "reader@kindle.com",
            "nightmail_api_key": "nm_test_key_123",
            "nightmail_from_email": "books@foir.maybalco.com",
            "nightmail_base_url": "https://nightmail.dev",
        }
    )

    assert kindle_delivery.is_kindle_delivery_configured(isolated_email_db) is True
    assert kindle_delivery.get_kindle_sender_email(isolated_email_db) == "books@foir.maybalco.com"

    captured: list[tuple[str, str, dict[str, str], bytes]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append((request.method, str(request.url), dict(request.headers), request.content))
        if request.url.path == "/v1/attachments/upload":
            return httpx.Response(201, json={"id": "att_abc123", "size": len(request.content)})
        if request.url.path == "/v1/emails/send":
            return httpx.Response(202, json={"id": "em_xyz789", "status": "queued"})
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "not found"}})

    real_async_client = httpx.AsyncClient

    def patched_async_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(kindle_delivery.httpx, "AsyncClient", patched_async_client)

    payload = b"PK\x03\x04fake-epub-content"
    res = await kindle_delivery.send_epub_to_kindle(
        isolated_email_db,
        epub_bytes=payload,
        title="The Left Hand of Darkness",
        author="Ursula K. Le Guin",
    )

    assert res["status"] == "sent"
    assert res["to"] == "reader@kindle.com"
    assert res["filename"] == "The Left Hand of Darkness - Ursula K. Le Guin.epub"
    assert len(captured) == 2

    up_method, up_url, up_headers, up_body = captured[0]
    assert up_method == "POST"
    assert up_url == "https://nightmail.dev/v1/attachments/upload"
    assert up_headers["authorization"] == "Bearer nm_test_key_123"
    assert up_headers["content-type"] == "application/epub+zip"
    assert up_headers["x-nightmail-disposition"] == "attachment"
    assert "The%20Left%20Hand%20of%20Darkness" in up_headers["x-nightmail-filename"]
    assert up_headers["user-agent"].startswith("FOIR/")
    assert up_body == payload

    send_method, send_url, send_headers, send_body = captured[1]
    assert send_method == "POST"
    assert send_url == "https://nightmail.dev/v1/emails/send"
    assert send_headers["authorization"] == "Bearer nm_test_key_123"
    import json

    body_json = json.loads(send_body.decode())
    assert body_json["from"] == "books@foir.maybalco.com"
    assert body_json["to"] == "reader@kindle.com"
    assert body_json["kind"] == "transactional"
    assert body_json["attachments"] == ["att_abc123"]
    assert "The Left Hand of Darkness" in body_json["subject"]


@pytest.mark.asyncio
async def test_nightmail_error_is_surfaced_cleanly(
    isolated_email_db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated_email_db.set_settings_overrides(
        {
            "kindle_email": "reader@kindle.com",
            "nightmail_api_key": "nm_test_key_123",
            "nightmail_from_email": "books@foir.maybalco.com",
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422,
            json={
                "error": {
                    "code": "ATTACHMENT_METADATA_INVALID",
                    "message": "Invalid filename header",
                }
            },
        )

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        kindle_delivery.httpx,
        "AsyncClient",
        lambda *a, **kw: real_async_client(*a, transport=httpx.MockTransport(handler), **kw),
    )

    with pytest.raises(RuntimeError, match="ATTACHMENT_METADATA_INVALID"):
        await kindle_delivery.send_epub_to_kindle(
            isolated_email_db,
            epub_bytes=b"PK\x03\x04test",
            title="Dune",
        )


@pytest.mark.asyncio
async def test_nightmail_rejects_oversized_epub(isolated_email_db: Database) -> None:
    isolated_email_db.set_settings_overrides(
        {
            "kindle_email": "reader@kindle.com",
            "nightmail_api_key": "nm_test_key_123",
            "nightmail_from_email": "books@foir.maybalco.com",
        }
    )
    oversized = b"x" * (kindle_delivery.NIGHTMAIL_MAX_ATTACHMENT_BYTES + 1)
    with pytest.raises(ValueError, match="25 MiB"):
        await kindle_delivery.send_epub_to_kindle(
            isolated_email_db,
            epub_bytes=oversized,
            title="Huge Book",
        )


@pytest.mark.asyncio
async def test_smtp_fallback_still_works_without_nightmail_key(
    isolated_email_db: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    isolated_email_db.set_settings_overrides(
        {
            "kindle_email": "reader@kindle.com",
            "smtp_host": "smtp.example.com",
            "smtp_from_email": "books@example.com",
        }
    )
    assert kindle_delivery.is_kindle_delivery_configured(isolated_email_db) is True
    assert kindle_delivery.get_kindle_sender_email(isolated_email_db) == "books@example.com"

    called: dict[str, Any] = {}

    def fake_smtp(**kwargs: Any) -> None:
        called.update(kwargs)

    monkeypatch.setattr(kindle_delivery, "_send_email_sync", fake_smtp)

    res = await kindle_delivery.send_epub_to_kindle(
        isolated_email_db,
        epub_bytes=b"PK\x03\x04smtp-book",
        title="Hyperion",
    )
    assert res["status"] == "sent"
    assert called["smtp_host"] == "smtp.example.com"
    assert called["from_email"] == "books@example.com"
    assert called["to_email"] == "reader@kindle.com"
