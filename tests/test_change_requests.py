"""Tests for in-app T3 Code change requests and the host bridge helpers."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.services import t3_requests
from app.services.t3_requests import build_change_request_prompt


def _load_bridge_module():
    bridge_path = Path(__file__).resolve().parent.parent / "scripts" / "t3_bridge.py"
    spec = importlib.util.spec_from_file_location("t3_bridge", bridge_path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    test_db = Database(db_path=tmp_path / "test_change_req.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "t3_bridge_url", "")
    monkeypatch.setattr(main_module.settings, "t3_bridge_token", "")
    monkeypatch.setattr(main_module.settings, "t3_provider", "")
    monkeypatch.setattr(main_module.settings, "t3_model", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    return TestClient(main_module.app)


def test_build_change_request_prompt() -> None:
    prompt = build_change_request_prompt(
        "Make the shelf cards slightly larger on mobile.",
        page_context="My Shelves",
        requested_by="Sarah",
    )
    assert "Requested by: Sarah" in prompt
    assert "Submitted from screen: My Shelves" in prompt
    assert "Make the shelf cards slightly larger on mobile." in prompt
    assert "docker compose up -d --build foir" in prompt
    assert "AGENTS.md" in prompt


def test_bridge_normalizers_and_cli_resolution(tmp_path: Path) -> None:
    bridge = _load_bridge_module()

    started = bridge.normalize_thread_start(
        {
            "threadId": "thr-123",
            "title": "Bigger shelf cards",
            "link": "https://app.t3.codes/threads/env/thr-123",
            "status": "running",
        }
    )
    assert started == {
        "thread_id": "thr-123",
        "title": "Bigger shelf cards",
        "link": "https://app.t3.codes/threads/env/thr-123",
        "status": "running",
    }

    shown = bridge.normalize_thread_show(
        {
            "thread": {
                "threadId": "thr-123",
                "title": "Bigger shelf cards",
                "link": "https://app.t3.codes/threads/env/thr-123",
                "status": "completed",
                "waitingForInput": False,
            },
            "messages": [
                {"role": "user", "text": "Make shelf cards bigger"},
                {"role": "assistant", "text": "Done! Shelf cards are now larger on mobile."},
            ],
            "error": None,
        },
        "thr-123",
    )
    assert shown["status"] == "completed"
    assert shown["last_reply"] == "Done! Shelf cards are now larger on mobile."
    assert shown["waiting_for_input"] is False

    # Version sorting picks the newest runtime binary
    v_old = tmp_path / "runtime" / "versions" / "0.1.2-nightly.20261022.3541"
    v_new = tmp_path / "runtime" / "versions" / "0.1.16-nightly.20261212.6106"
    v_old.mkdir(parents=True)
    v_new.mkdir(parents=True)
    (v_old / "t3").write_text("#!/bin/sh\n")
    (v_new / "t3").write_text("#!/bin/sh\n")
    assert bridge.resolve_t3_cli(t3_home=tmp_path) == str(v_new / "t3")


def test_change_requests_unconfigured(client: TestClient) -> None:
    r = client.get("/api/change-requests/status")
    assert r.status_code == 200
    body = r.json()
    assert body["configured"] is False
    assert body["reachable"] is False

    r2 = client.post(
        "/api/change-requests",
        json={"description": "Add a star filter on My Shelves", "page_context": "My Shelves"},
    )
    assert r2.status_code == 502
    assert "not configured" in r2.json()["detail"].lower()


def test_change_requests_full_lifecycle(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Configure bridge via settings API and verify secret masking
    put_res = client.put(
        "/api/settings",
        json={
            "reader_name": "Sarah",
            "t3_bridge_url": "http://t3-bridge.test:3774",
            "t3_bridge_token": "super-secret-token",
        },
    )
    assert put_res.status_code == 200
    s = put_res.json()
    assert s["t3_bridge_url"] == "http://t3-bridge.test:3774"
    assert s["t3_bridge_token"] == ""
    assert s["t3_bridge_token_set"] is True
    assert s["t3_configured"] is True

    calls: list[tuple[str, str, dict[str, Any] | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("Authorization") == "Bearer super-secret-token"
        body = None
        if request.content:
            import json as _json

            body = _json.loads(request.content.decode("utf-8"))
        calls.append((request.method, str(request.url), body))

        if request.method == "GET" and request.url.path == "/health":
            return httpx.Response(200, json={"ok": True, "project": "/foir"})
        if request.method == "POST" and request.url.path == "/threads":
            return httpx.Response(
                201,
                json={
                    "thread_id": "thr-abc",
                    "title": "Add 5-star filter",
                    "link": "https://app.t3.codes/threads/env/thr-abc",
                    "status": "running",
                },
            )
        if request.method == "GET" and request.url.path == "/threads/thr-abc":
            return httpx.Response(
                200,
                json={
                    "thread_id": "thr-abc",
                    "title": "Add 5-star filter",
                    "link": "https://app.t3.codes/threads/env/thr-abc",
                    "status": "completed",
                    "waiting_for_input": False,
                    "last_reply": "Added a 5-star filter pill to My Shelves and rebuilt FOIR!",
                    "error": "",
                },
            )
        if request.method == "POST" and request.url.path == "/threads/thr-abc/messages":
            return httpx.Response(200, json={"ok": True, "thread_id": "thr-abc", "status": "running"})
        return httpx.Response(404, json={"detail": "not found"})

    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def _patched_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = transport
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(t3_requests.httpx, "AsyncClient", _patched_client)

    # 1. Status check
    st = client.get("/api/change-requests/status")
    assert st.status_code == 200
    assert st.json()["reachable"] is True

    # 2. Submit change request
    created = client.post(
        "/api/change-requests",
        json={
            "description": "Add a 5-star filter button on My Shelves",
            "page_context": "My Shelves",
        },
    )
    assert created.status_code == 201
    item = created.json()
    assert item["thread_id"] == "thr-abc"
    assert item["status"] == "running"
    assert item["requested_by"] == "Sarah"

    # 3. List with refresh=true updates status & last_reply
    listed = client.get("/api/change-requests?refresh=true")
    assert listed.status_code == 200
    items = listed.json()
    assert len(items) == 1
    assert items[0]["status"] == "completed"
    assert "5-star filter pill" in items[0]["last_reply"]

    # 4. Follow-up message
    fu = client.post(
        f"/api/change-requests/{item['id']}/follow-up",
        json={"message": "Can you also add a 4+ star option?"},
    )
    assert fu.status_code == 200
    assert fu.json()["status"] == "running"
