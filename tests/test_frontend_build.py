"""Tests for the built Preact frontend served by FastAPI.

These assume `npm --prefix frontend run build` has produced
`app/static/dist/` (the Docker image always does; the local checklist does too).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database

ASSET_RE = re.compile(r'(?:src|href)="(/static/dist/assets/[^"]+)"')


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    test_db = Database(db_path=tmp_path / "frontend_build.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    return TestClient(main_module.app)


@pytest.mark.parametrize("route", ["/", "/admin", "/pair"])
def test_page_routes_serve_vite_shell(client: TestClient, route: str) -> None:
    response = client.get(route, follow_redirects=False)

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert '<div id="app"></div>' in response.text
    assert "no-cache" in response.headers["cache-control"]

    assets = ASSET_RE.findall(response.text)
    assert assets, f"{route} should link Vite build assets"
    assert any(asset.endswith(".js") for asset in assets)
    assert any(asset.endswith(".css") for asset in assets)

    for asset in assets:
        asset_response = client.get(asset)
        assert asset_response.status_code == 200, asset
        assert "immutable" in asset_response.headers["cache-control"], asset


def test_pwa_shell_and_icons_are_served(client: TestClient) -> None:
    for path in (
        "/sw.js",
        "/manifest.json",
        "/static/icon.svg",
        "/static/icon-192.png",
        "/static/favicon.png?v=2",
        "/static/logo-mark.png?v=2",
    ):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "no-cache" in response.headers["cache-control"], path

    service_worker = client.get("/sw.js").text
    assert "foir-shell-v29" in service_worker
    assert '"/manifest.json"' in service_worker
    assert "app.js" not in service_worker
    assert "styles.css" not in service_worker
    assert "/static/dist/assets/" in service_worker

    manifest = client.get("/manifest.json").json()
    assert manifest["id"] == "/"
    assert manifest["display"] == "standalone"
    purposes = {icon["purpose"] for icon in manifest["icons"]}
    assert "any" in purposes
    assert "maskable" in purposes
    assert "any maskable" not in purposes
