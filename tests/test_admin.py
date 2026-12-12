"""Tests for the password-protected /admin route and settings separation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.services.admin_auth import reset_admin_login_rate_limit


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    test_db = Database(db_path=tmp_path / "test_admin.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    reset_admin_login_rate_limit()
    return TestClient(main_module.app)


def test_admin_setup_login_and_settings_isolation(client: TestClient) -> None:
    # 1. /admin page loads and reports unconfigured initially
    assert client.get("/admin").status_code == 200
    st = client.get("/api/admin/status").json()
    assert st == {
        "password_configured": False,
        "password_source": "none",
        "authenticated": False,
    }

    # 2. First-run setup creates password and logs in via HttpOnly cookie
    setup_res = client.post("/api/admin/setup", json={"password": "my-strong-password"})
    assert setup_res.status_code == 200
    assert setup_res.json()["authenticated"] is True

    # Second setup attempt is rejected
    assert client.post("/api/admin/setup", json={"password": "another-password"}).status_code == 409

    # 3. Authenticated admin can read & write technical settings
    admin_put = client.put(
        "/api/admin/settings",
        json={
            "reader_name": "Sarah",
            "openai_api_key": "sk-admin-secret",
            "t3_bridge_url": "http://host.docker.internal:3774",
            "t3_bridge_token": "bridge-secret",
        },
    )
    assert admin_put.status_code == 200
    admin_body = admin_put.json()
    assert admin_body["openai_api_key_set"] is True
    assert admin_body["t3_bridge_token_set"] is True
    assert admin_body["t3_bridge_url"] == "http://host.docker.internal:3774"

    # 4. Sign out: technical settings & /api/admin/* are now locked down
    assert client.post("/api/admin/logout").status_code == 200
    assert client.get("/api/admin/settings").status_code == 401
    assert client.get("/api/auth/devices").status_code == 401

    # Normal reader GET /api/settings only sees reader preferences (no technical keys)
    reader_get = client.get("/api/settings")
    assert reader_get.status_code == 200
    reader_body = reader_get.json()
    assert reader_body["reader_name"] == "Sarah"
    assert "t3_bridge_url" not in reader_body
    assert "openai_api_key_set" not in reader_body
    assert "smtp_host" not in reader_body

    # Normal reader CAN update preferences
    pref_put = client.put(
        "/api/settings",
        json={"reader_name": "Sarah", "kindle_email": "sarah@kindle.com"},
    )
    assert pref_put.status_code == 200
    assert pref_put.json()["kindle_email"] == "sarah@kindle.com"

    # Normal reader CANNOT update technical settings
    bad_put = client.put("/api/settings", json={"t3_bridge_url": "http://evil.example"})
    assert bad_put.status_code == 403

    # 5. Wrong password fails, correct password logs back in
    assert client.post("/api/admin/login", json={"password": "wrong-password"}).status_code == 401
    login_ok = client.post("/api/admin/login", json={"password": "my-strong-password"})
    assert login_ok.status_code == 200
    assert client.get("/api/admin/settings").status_code == 200

    # 6. Change password works and requires new password afterwards
    ch = client.post(
        "/api/admin/password",
        json={"current_password": "my-strong-password", "new_password": "new-strong-password"},
    )
    assert ch.status_code == 200
    assert client.post("/api/admin/logout").status_code == 200
    assert client.post("/api/admin/login", json={"password": "my-strong-password"}).status_code == 401
    assert client.post("/api/admin/login", json={"password": "new-strong-password"}).status_code == 200


def test_admin_env_password_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_db = Database(db_path=tmp_path / "test_admin_env.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "admin_password", "env-secret-pw")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    reset_admin_login_rate_limit()
    client = TestClient(main_module.app)

    st = client.get("/api/admin/status").json()
    assert st["password_configured"] is True
    assert st["password_source"] == "env"

    assert client.post("/api/admin/login", json={"password": "env-secret-pw"}).status_code == 200
    # Cannot change password via API when controlled by .env
    ch = client.post(
        "/api/admin/password",
        json={"current_password": "env-secret-pw", "new_password": "other-password"},
    )
    assert ch.status_code == 400
