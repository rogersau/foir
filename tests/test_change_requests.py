"""Tests for in-app T3 Code change requests and the host bridge helpers."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.services import t3_requests
from app.services.t3_requests import (
    build_change_request_prompt,
    extract_reply_parts,
    looks_technical,
    sanitize_reader_summary,
)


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
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "llm_provider", "none")
    return TestClient(main_module.app)


def test_build_change_request_prompt() -> None:
    prompt = build_change_request_prompt(
        "Make the shelf cards slightly larger on mobile.",
        page_context="My Shelves",
        requested_by="Sarah",
        request_id=42,
    )
    assert "Wish ID: #42" in prompt
    assert "FOIR-Wish-Id: 42" in prompt
    assert "Requested by: Sarah" in prompt
    assert "Submitted from screen: My Shelves" in prompt
    assert "Make the shelf cards slightly larger on mobile." in prompt
    assert "docker compose up -d --build foir" in prompt
    assert "<reader-summary>" in prompt
    assert "<technical-details>" in prompt
    assert "wishes" in prompt
    assert "AGENTS.md" in prompt


def test_extract_reply_parts_and_sanitizer() -> None:
    tagged = (
        "<reader-summary>\n"
        "You now get an Undo button whenever you remove a book from your Watch List. "
        "Tap it within a few seconds to bring the book right back.\n"
        "</reader-summary>\n\n"
        "<technical-details>\n"
        "Updated Toast.tsx and watchlist.ts; 177 tests passed.\n"
        "</technical-details>"
    )
    reader, tech = extract_reply_parts(tagged)
    assert reader.startswith("You now get an Undo button")
    assert "Toast.tsx" in tech
    assert not looks_technical(reader)

    ugly_reply = (
        "Implemented an **Undo** option when removing a book from the Watch List:\n\n"
        "- **Interactive Undo toast:** Extended [app.ts](file:///home/james/.t3/projects/foir/frontend/src/state/app.ts), "
        "[Toast.tsx](file:///home/james/.t3/projects/foir/frontend/src/components/Toast.tsx) "
        "so toasts can include a clickable action button.\n"
        "- **Backend fix & tests:** Fixed a `None` `banner_url` validation issue in "
        "[watchlist.py](file:///home/james/.t3/projects/foir/app/services/watchlist.py#L10).\n"
        "- **Verified:** `npm --prefix frontend run check`, `python3 -m pytest` (177 passed), "
        "`docker compose up -d --build foir`, and `http://localhost:8000/api/health`."
    )
    assert looks_technical(ugly_reply)
    cleaned = sanitize_reader_summary(ugly_reply)
    assert "file:///" not in cleaned
    assert "**" not in cleaned
    assert "`" not in cleaned
    assert "pytest" not in cleaned
    assert "app.ts" not in cleaned
    assert "Toast.tsx" not in cleaned
    assert "Undo" in cleaned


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


def test_bridge_wishes_worktree_commit_diff_revert_and_merge(tmp_path: Path) -> None:
    bridge = _load_bridge_module()
    repo = tmp_path / "foir"
    repo.mkdir()

    def _git(*args: str, cwd: Path = repo) -> str:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(cwd),
            text=True,
            capture_output=True,
            check=True,
        )
        return proc.stdout.strip()

    _git("init", "-b", "main")
    _git("config", "user.name", "Tester")
    _git("config", "user.email", "tester@example.com")
    (repo / "app.txt").write_text("hello\n")
    _git("add", "app.txt")
    _git("commit", "-m", "initial")

    # Simulate an uncommitted edit on main before bootstrapping wishes
    (repo / "local_uncommitted.txt").write_text("from live working tree\n")

    cfg = bridge.BridgeConfig(
        host="127.0.0.1",
        port=3774,
        token="tok",
        project_path=repo,
    )
    wt = cfg.ensure_wishes_worktree(register_t3=False)
    assert wt.is_dir()
    assert (wt / "local_uncommitted.txt").read_text() == "from live working tree\n"
    # Main checkout stays untouched on main with its uncommitted file intact
    assert _git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo) == "main"
    assert (repo / "local_uncommitted.txt").exists()

    # Simulate a wish edit on wishes branch without manually committing
    base_sha = cfg.get_head_sha(wt)
    (wt / "app.txt").write_text("hello with undo\n")
    info = cfg.ensure_commit_for_request(
        request_id=7,
        title="Add undo button",
        base_sha=base_sha,
    )
    assert info["git_branch"] == "wishes"
    assert info["commit_sha"]
    assert info["commit_sha"] != base_sha
    assert "app.txt" in info["files_changed"]

    # Diff inspection works
    diff = cfg.get_commit_diff(info["commit_sha"])
    assert "+hello with undo" in diff["diff"]
    assert diff["in_main"] is False

    # Merging into dirty main is refused safely (409 Conflict)
    with pytest.raises(bridge.GitOperationError) as exc_info:
        cfg.merge_commit_to_main(info["commit_sha"])
    assert exc_info.value.status == 409

    # Clean up main, then cherry-pick merge succeeds
    (repo / "local_uncommitted.txt").unlink()
    merged = cfg.merge_commit_to_main(info["commit_sha"])
    assert merged["ok"] is True
    assert (repo / "app.txt").read_text() == "hello with undo\n"

    # Revert on wishes works cleanly without touching main
    reverted = cfg.revert_commit(info["commit_sha"], rebuild=False)
    assert reverted["ok"] is True
    assert reverted["reverted_commit_sha"]
    assert (wt / "app.txt").read_text() == "hello\n"
    assert (repo / "app.txt").read_text() == "hello with undo\n"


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


def test_change_requests_full_lifecycle_and_admin_controls(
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
            return httpx.Response(
                200,
                json={"ok": True, "project": "/foir", "wishes_branch": "wishes"},
            )
        if request.method == "POST" and request.url.path == "/threads":
            assert body and body.get("use_wishes_branch") is True
            return httpx.Response(
                201,
                json={
                    "thread_id": "thr-abc",
                    "title": "Add 5-star filter",
                    "link": "https://app.t3.codes/threads/env/thr-abc",
                    "status": "running",
                    "git_branch": "wishes",
                    "base_sha": "1111111111111111111111111111111111111111",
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
                    "last_reply": (
                        "<reader-summary>\n"
                        "Added a 5-star filter pill to My Shelves so you can see your favorites in one tap.\n"
                        "</reader-summary>\n\n"
                        "<technical-details>\n"
                        "Updated ShelvesView.tsx and ran pytest (180 passed).\n"
                        "</technical-details>"
                    ),
                    "git_branch": "wishes",
                    "commit_sha": "abcdef1234567890abcdef1234567890abcdef12",
                    "files_changed": ["frontend/src/views/ShelvesView.tsx"],
                    "diff_stat": "abcdef12 Add 5-star filter\n frontend/src/views/ShelvesView.tsx | 12 +++",
                    "error": "",
                },
            )
        if request.method == "GET" and request.url.path == "/git/commits/abcdef1234567890abcdef1234567890abcdef12":
            return httpx.Response(
                200,
                json={
                    "git_branch": "wishes",
                    "commit_sha": "abcdef1234567890abcdef1234567890abcdef12",
                    "subject": "Wish #1: Add 5-star filter",
                    "files_changed": ["frontend/src/views/ShelvesView.tsx"],
                    "diff_stat": "abcdef12 Wish #1",
                    "diff": "diff --git a/frontend/src/views/ShelvesView.tsx b/frontend/src/views/ShelvesView.tsx\n+fiveStar",
                    "truncated": False,
                    "in_main": False,
                },
            )
        if request.method == "POST" and request.url.path == "/git/merge":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "already_merged": False,
                    "main_branch": "main",
                    "merged_sha": "9999999999999999999999999999999999999999",
                },
            )
        if request.method == "POST" and request.url.path == "/git/revert":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "git_branch": "wishes",
                    "reverted_commit_sha": "deadbeef1234567890deadbeef1234567890dead",
                    "redeploying": True,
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

    # 1. Status check includes wishes_branch
    st = client.get("/api/change-requests/status")
    assert st.status_code == 200
    assert st.json()["reachable"] is True
    assert st.json()["wishes_branch"] == "wishes"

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

    # 3. Reader list returns ONLY clean plain-English summary (no technical details)
    listed = client.get("/api/change-requests?refresh=true")
    assert listed.status_code == 200
    items = listed.json()
    assert len(items) == 1
    assert items[0]["status"] == "completed"
    assert "5-star filter pill" in items[0]["last_reply"]
    assert "5-star filter pill" in items[0]["reader_summary"]
    assert "ShelvesView.tsx" not in items[0]["last_reply"]
    assert "technical_details" not in items[0]

    # 4. Admin list exposes technical details, files changed, and git metadata
    admin_list = client.get("/api/admin/change-requests")
    assert admin_list.status_code == 200
    admin_items = admin_list.json()
    assert len(admin_items) == 1
    assert "ShelvesView.tsx" in admin_items[0]["technical_details"]
    assert admin_items[0]["git_branch"] == "wishes"
    assert admin_items[0]["commit_sha"].startswith("abcdef12")
    assert admin_items[0]["files_changed"] == ["frontend/src/views/ShelvesView.tsx"]
    assert admin_items[0]["git_state"] == "committed"

    # 5. Admin diff view
    diff_res = client.get(f"/api/admin/change-requests/{item['id']}/diff")
    assert diff_res.status_code == 200
    assert "+fiveStar" in diff_res.json()["diff"]

    # 6. Admin merge to main
    merge_res = client.post(f"/api/admin/change-requests/{item['id']}/merge")
    assert merge_res.status_code == 200
    assert merge_res.json()["request"]["git_state"] == "merged"

    # 7. Admin revert
    revert_res = client.post(f"/api/admin/change-requests/{item['id']}/revert")
    assert revert_res.status_code == 200
    rev_body = revert_res.json()
    assert rev_body["redeploying"] is True
    assert rev_body["request"]["git_state"] == "reverted"
    assert rev_body["request"]["reverted_commit_sha"].startswith("deadbeef")

    # 8. Follow-up message
    fu = client.post(
        f"/api/change-requests/{item['id']}/follow-up",
        json={"message": "Can you also add a 4+ star option?"},
    )
    assert fu.status_code == 200
    assert fu.json()["status"] == "running"


def test_legacy_technical_reply_auto_rewritten_for_reader(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Older rows with raw markdown/file-URL replies get auto-cleaned for the reader
    while preserving full technical details for /admin."""
    raw_legacy = (
        "Implemented an **Undo** option when removing a book:\n\n"
        "- **Interactive Undo toast:** Extended [Toast.tsx](file:///home/james/foir/Toast.tsx).\n"
        "- **Verified:** `pytest` (177 passed), `docker compose up -d --build foir`."
    )
    rec = main_module.db.create_change_request(
        title="Undo After Unwatching a Book",
        description="When unwatching a book it should give you an undo",
        status="completed",
        last_reply=raw_legacy,
    )

    async def fake_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
        return "You now get an Undo button for a few seconds whenever you unwatch a book, so you can bring it right back with one tap."

    monkeypatch.setattr(t3_requests, "resolve_llm_provider", lambda _db: "gemini")
    monkeypatch.setattr(t3_requests, "_call_llm", fake_llm)

    res = client.get("/api/change-requests")
    assert res.status_code == 200
    reader_row = res.json()[0]
    assert reader_row["id"] == rec["id"]
    assert "Undo button" in reader_row["reader_summary"]
    assert "file:///" not in reader_row["last_reply"]
    assert "Toast.tsx" not in reader_row["last_reply"]

    admin_res = client.get("/api/admin/change-requests")
    assert admin_res.status_code == 200
    admin_row = admin_res.json()[0]
    assert "Toast.tsx" in admin_row["technical_details"]
    assert "Undo button" in admin_row["reader_summary"]
