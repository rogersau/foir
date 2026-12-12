"""Service for sending in-app FOIR change requests to T3 Code."""

from __future__ import annotations

from typing import Any

import httpx

from app.db import Database, get_effective_setting

ACTIVE_THREAD_STATUSES = frozenset(
    {"idle", "preparing", "queued", "starting", "running", "waiting"}
)


class T3BridgeError(RuntimeError):
    """Raised when the T3 Code bridge is not configured or returns an error."""


def _bridge_config(db: Database) -> tuple[str, str, str, str]:
    url = str(get_effective_setting(db, "t3_bridge_url") or "").strip().rstrip("/")
    token = str(get_effective_setting(db, "t3_bridge_token") or "").strip()
    provider = str(get_effective_setting(db, "t3_provider") or "").strip()
    model = str(get_effective_setting(db, "t3_model") or "").strip()
    return url, token, provider, model


def is_t3_configured(db: Database) -> bool:
    url, _, _, _ = _bridge_config(db)
    return bool(url)


def _headers(token: str) -> dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def build_change_request_prompt(
    description: str,
    *,
    page_context: str = "",
    requested_by: str = "",
) -> str:
    """Wrap the reader's plain-English request with context for T3 Code."""
    lines = ["In-app change request submitted from FOIR:"]
    if requested_by.strip():
        lines.append(f"- Requested by: {requested_by.strip()}")
    if page_context.strip():
        lines.append(f"- Submitted from screen: {page_context.strip()}")
    lines.extend(
        [
            "",
            "Requested change:",
            description.strip(),
            "",
            "Please implement this change in FOIR, following AGENTS.md:",
            "- Preserve FOIR's Paperback & E-Ink visual style.",
            "- Add or update tests as appropriate and run `pytest`.",
            "- Rebuild and restart the Docker container (`docker compose up -d --build foir`) and verify `/api/health` once complete.",
            "- Finish with a short, friendly, plain-English summary of what changed.",
        ]
    )
    return "\n".join(lines)


def _short_title(description: str) -> str:
    first_line = next((ln.strip() for ln in description.splitlines() if ln.strip()), "")
    if len(first_line) <= 72:
        return first_line or "FOIR change request"
    return first_line[:69].rstrip() + "..."


async def check_t3_bridge_status(db: Database) -> dict[str, Any]:
    url, token, provider, model = _bridge_config(db)
    if not url:
        return {
            "configured": False,
            "reachable": False,
            "detail": "T3 Code bridge URL is not configured yet (set T3_BRIDGE_URL in .env or Settings).",
            "provider": provider,
            "model": model,
        }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"{url}/health", headers=_headers(token))
        if resp.status_code == 401:
            return {
                "configured": True,
                "reachable": False,
                "detail": "T3 Code bridge rejected the token (401 Unauthorized).",
                "provider": provider,
                "model": model,
            }
        resp.raise_for_status()
        payload = resp.json()
        return {
            "configured": True,
            "reachable": bool(payload.get("ok", True)),
            "detail": "Connected to T3 Code.",
            "project": payload.get("project", ""),
            "provider": provider,
            "model": model,
        }
    except Exception as exc:
        return {
            "configured": True,
            "reachable": False,
            "detail": f"Could not reach T3 Code bridge at {url}: {exc}",
            "provider": provider,
            "model": model,
        }


async def submit_change_request(
    db: Database,
    *,
    description: str,
    page_context: str = "",
    requested_by: str = "",
) -> dict[str, Any]:
    url, token, provider, model = _bridge_config(db)
    if not url:
        raise T3BridgeError(
            "T3 Code bridge is not configured yet. Set T3_BRIDGE_URL in .env or Settings."
        )

    title = _short_title(description)
    prompt = build_change_request_prompt(
        description,
        page_context=page_context,
        requested_by=requested_by,
    )
    payload: dict[str, Any] = {"prompt": prompt, "title": title}
    if provider:
        payload["provider"] = provider
    if model:
        payload["model"] = model

    try:
        async with httpx.AsyncClient(timeout=35.0) as client:
            resp = await client.post(
                f"{url}/threads",
                headers=_headers(token),
                json=payload,
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        detail = ""
        try:
            detail = str(resp.json().get("detail") or "")
        except Exception:
            detail = resp.text[:240]
        raise T3BridgeError(detail or f"T3 Code bridge returned HTTP {resp.status_code}.")

    data = resp.json()
    return db.create_change_request(
        title=str(data.get("title") or title),
        description=description,
        page_context=page_context,
        requested_by=requested_by,
        thread_id=str(data.get("thread_id") or ""),
        thread_link=str(data.get("link") or ""),
        status=str(data.get("status") or "starting"),
    )


async def refresh_change_request(db: Database, request_id: int) -> dict[str, Any] | None:
    record = db.get_change_request(request_id)
    if not record:
        return None
    thread_id = record.get("thread_id") or ""
    url, token, _, _ = _bridge_config(db)
    if not thread_id or not url:
        return record

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.get(
                f"{url}/threads/{thread_id}",
                headers=_headers(token),
            )
        if resp.status_code >= 400:
            return record
        data = resp.json()
    except Exception:
        return record

    status = str(data.get("status") or record["status"])
    if data.get("waiting_for_input"):
        status = "waiting"
    return db.update_change_request(
        request_id,
        title=str(data.get("title") or "") or None,
        thread_link=str(data.get("link") or "") or None,
        status=status,
        last_reply=str(data.get("last_reply") or ""),
        error=str(data.get("error") or ""),
    )


async def send_change_request_followup(
    db: Database,
    request_id: int,
    message: str,
) -> dict[str, Any]:
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.")
    thread_id = record.get("thread_id") or ""
    url, token, _, _ = _bridge_config(db)
    if not url:
        raise T3BridgeError("T3 Code bridge is not configured.")
    if not thread_id:
        raise T3BridgeError("This request has no linked T3 Code thread.")

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"{url}/threads/{thread_id}/messages",
                headers=_headers(token),
                json={"message": message.strip()},
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        detail = ""
        try:
            detail = str(resp.json().get("detail") or "")
        except Exception:
            detail = resp.text[:240]
        raise T3BridgeError(detail or f"T3 Code bridge returned HTTP {resp.status_code}.")

    updated = db.update_change_request(request_id, status="running", error="")
    return updated or record
