"""Tests for device pairing authentication and Cloudflare Tunnel headers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app import pair as pair_cli
from app.config import settings
from app.db import Database
from app.services.auth import (
    SESSION_COOKIE_NAME,
    generate_pair_code,
    hash_secret,
    normalize_pair_code,
    reset_pair_rate_limits,
)


CF_HEADERS = {
    "CF-Connecting-IP": "203.0.113.42",
    "X-Forwarded-Proto": "https",
    "User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)",
}


@pytest.fixture()
def auth_client(tmp_path, monkeypatch):
    test_db = Database(tmp_path / "auth_test.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "device_auth_enabled", True)
    monkeypatch.setattr(settings, "device_session_days", 365)
    monkeypatch.setattr(settings, "pair_code_ttl_minutes", 15)
    monkeypatch.setattr(settings, "public_url", "https://books.example.com")
    reset_pair_rate_limits()
    with TestClient(main_module.app, base_url="https://books.example.com") as client:
        yield client, test_db
    reset_pair_rate_limits()


def test_unpaired_remote_request_is_blocked(auth_client):
    client, _ = auth_client

    r_home = client.get("/", headers=CF_HEADERS, follow_redirects=False)
    assert r_home.status_code == 302
    assert r_home.headers["location"] == "/pair"

    r_api = client.get("/api/books", headers=CF_HEADERS)
    assert r_api.status_code == 401

    r_health = client.get("/api/health", headers=CF_HEADERS)
    assert r_health.status_code == 200
    assert r_health.json() == {"status": "ok"}

    # Public pairing & PWA shell assets remain reachable
    assert client.get("/pair", headers=CF_HEADERS).status_code == 200
    assert client.get("/manifest.json", headers=CF_HEADERS).status_code == 200
    assert client.get("/sw.js", headers=CF_HEADERS).status_code == 200

    st = client.get("/api/auth/status", headers=CF_HEADERS).json()
    assert st["auth_enabled"] is True
    assert st["authenticated"] is False


def test_pair_code_lifecycle_and_revoke(auth_client):
    client, test_db = auth_client

    created = generate_pair_code(test_db, label="Wife's iPhone")
    raw_code = created["code"]
    assert "-" in raw_code

    # Redeem with lowercase + no hyphen to verify flexible input normalization
    messy_code = raw_code.replace("-", " ").lower()
    r_pair = client.post(
        "/api/auth/pair",
        json={"code": messy_code, "device_name": ""},
        headers=CF_HEADERS,
    )
    assert r_pair.status_code == 200
    body = r_pair.json()
    assert body["ok"] is True
    assert body["device"]["name"] == "Wife's iPhone"

    # Cookie must be HttpOnly, Secure (under HTTPS), and 1-year Max-Age
    set_cookie = r_pair.headers.get("set-cookie", "")
    assert f"{SESSION_COOKIE_NAME}=" in set_cookie
    assert "HttpOnly" in set_cookie
    assert "Secure" in set_cookie
    assert f"Max-Age={365 * 86400}" in set_cookie

    # Code is single-use
    r_reuse = client.post(
        "/api/auth/pair",
        json={"code": raw_code},
        headers=CF_HEADERS,
    )
    assert r_reuse.status_code == 401

    # Paired client can now access app and API
    assert client.get("/", headers=CF_HEADERS, follow_redirects=False).status_code == 200
    assert client.get("/api/books", headers=CF_HEADERS).status_code == 200

    # Paired client can generate another pairing code from Settings
    r_new = client.post(
        "/api/auth/pair-codes",
        json={"label": "iPad"},
        headers=CF_HEADERS,
    )
    assert r_new.status_code == 200
    new_code = r_new.json()
    assert new_code["pair_url"] == f"https://books.example.com/pair?code={new_code['code']}"

    # Revoking the device immediately locks it out
    device_id = body["device"]["id"]
    assert client.delete(f"/api/auth/devices/{device_id}", headers=CF_HEADERS).status_code == 200
    assert client.get("/api/books", headers=CF_HEADERS).status_code == 401


def test_expired_pair_code_rejected(auth_client):
    client, test_db = auth_client

    past = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    test_db.create_pair_code(
        code_hash=hash_secret(normalize_pair_code("ABCD-2345")),
        label="Old",
        expires_at=past,
    )
    r = client.post("/api/auth/pair", json={"code": "ABCD-2345"}, headers=CF_HEADERS)
    assert r.status_code == 401


def test_pair_rate_limit(auth_client):
    client, _ = auth_client
    for _ in range(10):
        r = client.post("/api/auth/pair", json={"code": "ZZZZ-9999"}, headers=CF_HEADERS)
        assert r.status_code == 401

    r_limited = client.post("/api/auth/pair", json={"code": "ZZZZ-9999"}, headers=CF_HEADERS)
    assert r_limited.status_code == 429


def test_pair_cli(tmp_path, monkeypatch, capsys):
    test_db_path = tmp_path / "cli_test.db"
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    # Database() uses settings.db_path -> settings.data_dir / "foir.db"
    monkeypatch.setattr(settings, "public_url", "https://books.example.com")

    rc = pair_cli.main(["--label", "Kindle Scribe"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "FOIR Pairing Code:" in out
    assert "https://books.example.com/pair?code=" in out

    # List when empty
    assert pair_cli.main(["--list"]) == 0
    assert "No paired devices." in capsys.readouterr().out


def test_self_pair_code_transfers_session_for_non_primary_reader(auth_client):
    client, test_db = auth_client

    # Unpaired remote client is rejected
    assert (
        client.post("/api/auth/self-pair-code", json={}, headers=CF_HEADERS).status_code
        == 401
    )

    # Create a secondary reader and pair their Safari session
    friend = test_db.create_user(display_name="Sarah", slug="sarah")
    friend_code = generate_pair_code(
        test_db,
        label="Sarah Safari",
        user_id=int(friend["id"]),
    )
    r_pair = client.post(
        "/api/auth/pair",
        json={"code": friend_code["code"]},
        headers=CF_HEADERS,
    )
    assert r_pair.status_code == 200
    assert r_pair.json()["user"]["id"] == int(friend["id"])

    # Secondary reader cannot call the admin/primary pair-codes endpoint
    assert (
        client.post(
            "/api/auth/pair-codes",
            json={"label": "Sneaky", "user_id": 1},
            headers=CF_HEADERS,
        ).status_code
        == 403
    )

    # Secondary reader CAN mint a short-lived self-transfer code for their own Home Screen app
    r_self = client.post(
        "/api/auth/self-pair-code",
        json={"label": "Home Screen app"},
        headers=CF_HEADERS,
    )
    assert r_self.status_code == 200
    body = r_self.json()
    assert body["user_name"] == "Sarah"
    assert int(body["user_id"]) == int(friend["id"])
    assert "-" in body["code"]

    # Redeeming that code on a fresh client pairs strictly as Sarah
    with TestClient(main_module.app, base_url="https://books.example.com") as pwa_client:
        r_pwa = pwa_client.post(
            "/api/auth/pair",
            json={"code": body["code"]},
            headers=CF_HEADERS,
        )
        assert r_pwa.status_code == 200
        assert r_pwa.json()["user"]["id"] == int(friend["id"])
        assert r_pwa.json()["device"]["name"] == "Home Screen app"
