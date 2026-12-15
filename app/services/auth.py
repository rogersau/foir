"""Device pairing and long-lived cookie session helpers for FOIR."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Request, Response

from app.config import settings
from app.db import Database

SESSION_COOKIE_NAME = "foir_device"

# Unambiguous uppercase alphabet (no 0/O, 1/I/L)
_PAIR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_PAIR_LENGTH = 8

# Sliding-window rate limit for /api/auth/pair attempts per client IP
_PAIR_RATE_LIMIT_MAX = 10
_PAIR_RATE_LIMIT_WINDOW_SECONDS = 300
_pair_attempts: dict[str, deque[float]] = defaultdict(deque)


def normalize_pair_code(raw: str) -> str:
    """Strip whitespace/hyphens and uppercase so 'abcd-1234', 'abcd 1234', 'ABCD1234' all match."""
    return re.sub(r"[^A-Z0-9]", "", raw.upper())


def format_pair_code(clean: str) -> str:
    if len(clean) == 8:
        return f"{clean[:4]}-{clean[4:]}"
    return clean


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def generate_pair_code(
    db: Database,
    *,
    label: str = "",
    ttl_minutes: int | None = None,
    user_id: int = 1,
) -> dict[str, Any]:
    """Create a single-use pairing code and persist only its SHA-256 hash."""
    ttl = ttl_minutes if ttl_minutes is not None else max(1, settings.pair_code_ttl_minutes)
    raw = "".join(secrets.choice(_PAIR_ALPHABET) for _ in range(_PAIR_LENGTH))
    formatted = format_pair_code(raw)
    expires_at = (datetime.now(timezone.utc) + timedelta(minutes=ttl)).isoformat()
    record = db.create_pair_code(
        code_hash=hash_secret(raw),
        label=label,
        expires_at=expires_at,
        user_id=user_id,
    )
    return {
        "id": record["id"],
        "code": formatted,
        "label": record["label"],
        "expires_at": record["expires_at"],
        "ttl_minutes": ttl,
        "user_id": record.get("user_id", user_id),
    }


def redeem_pair_code(
    db: Database,
    *,
    code: str,
    device_name: str = "",
    user_agent: str = "",
) -> tuple[dict[str, Any], str] | None:
    """Atomically redeem a pair code and return (device_record, raw_session_token)."""
    clean = normalize_pair_code(code)
    if len(clean) != _PAIR_LENGTH:
        return None
    consumed = db.consume_pair_code(hash_secret(clean))
    if not consumed:
        return None

    raw_token = secrets.token_urlsafe(32)
    session_days = max(1, settings.device_session_days)
    expires_at = (datetime.now(timezone.utc) + timedelta(days=session_days)).isoformat()
    final_name = device_name.strip() or consumed.get("label") or _guess_device_name(user_agent)
    user_id = int(consumed.get("user_id") or 1)
    device = db.create_paired_device(
        token_hash=hash_secret(raw_token),
        name=final_name,
        user_agent=user_agent,
        expires_at=expires_at,
        user_id=user_id,
    )
    return device, raw_token


def _guess_device_name(user_agent: str) -> str:
    ua = user_agent.lower()
    if "iphone" in ua:
        return "iPhone"
    if "ipad" in ua:
        return "iPad"
    if "android" in ua:
        return "Android Phone"
    if "macintosh" in ua or "mac os" in ua:
        return "Mac"
    if "windows" in ua:
        return "Windows PC"
    if "linux" in ua:
        return "Linux"
    return "Paired Device"


def is_https_request(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    if request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https":
        return True
    cf_visitor = request.headers.get("cf-visitor", "").lower()
    if '"https"' in cf_visitor:
        return True
    return False


def get_client_ip(request: Request) -> str:
    cf_ip = request.headers.get("cf-connecting-ip", "").strip()
    if cf_ip:
        return cf_ip
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def is_local_bypass_request(request: Request) -> bool:
    """True only for direct loopback requests that did not arrive via a proxy/tunnel."""
    if not settings.allow_localhost_bypass:
        return False
    if request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for"):
        return False
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost")


def set_device_cookie(response: Response, request: Request, raw_token: str) -> None:
    max_age = max(1, settings.device_session_days) * 86400
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        max_age=max_age,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
    )


def clear_device_cookie(response: Response, request: Request) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_https_request(request),
    )


def check_pair_rate_limit(client_ip: str) -> bool:
    """Return True if the IP is allowed to attempt pairing, False if rate-limited."""
    now = time.monotonic()
    cutoff = now - _PAIR_RATE_LIMIT_WINDOW_SECONDS
    bucket = _pair_attempts[client_ip]
    while bucket and bucket[0] < cutoff:
        bucket.popleft()
    if len(bucket) >= _PAIR_RATE_LIMIT_MAX:
        return False
    bucket.append(now)
    return True


def reset_pair_rate_limits() -> None:
    _pair_attempts.clear()


def verify_request_device(
    db: Database,
    request: Request,
) -> tuple[dict[str, Any] | None, str | None, bool]:
    """Check the request's device cookie.

    Returns (device_or_none, raw_token_or_none, should_refresh_cookie).
    """
    raw_token = request.cookies.get(SESSION_COOKIE_NAME, "").strip()
    if not raw_token:
        return None, None, False
    device = db.get_paired_device_by_token_hash(hash_secret(raw_token))
    if not device:
        return None, None, False

    should_refresh = False
    try:
        last_seen = datetime.fromisoformat(device["last_seen_at"])
        if datetime.now(timezone.utc) - last_seen > timedelta(hours=24):
            should_refresh = True
    except Exception:
        should_refresh = True

    if should_refresh:
        session_days = max(1, settings.device_session_days)
        new_expiry = (datetime.now(timezone.utc) + timedelta(days=session_days)).isoformat()
        db.touch_paired_device(
            device["id"],
            expires_at=new_expiry,
            user_agent=request.headers.get("user-agent", ""),
        )
        device["expires_at"] = new_expiry

    return device, raw_token, should_refresh
