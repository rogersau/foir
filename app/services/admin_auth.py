"""Admin console password verification and session cookie handling."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Request, Response

from app.config import settings
from app.db import Database

ADMIN_COOKIE_NAME = "foir_admin_session"
ADMIN_PASSWORD_HASH_KEY = "_admin_password_hash"
_PBKDF2_ITERATIONS = 210_000

_LOGIN_ATTEMPTS: dict[str, list[float]] = defaultdict(list)
_LOGIN_WINDOW_SECONDS = 900
_LOGIN_MAX_ATTEMPTS = 10


def _hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def hash_password(password: str) -> str:
    """Create a salted PBKDF2-HMAC-SHA256 password hash string."""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt_b64}${dk_b64}"


def verify_password_hash(password: str, stored: str) -> bool:
    try:
        algo, iters_s, salt_b64, dk_b64 = stored.split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iters_s)
        salt = base64.b64decode(salt_b64.encode("ascii"))
        expected = base64.b64decode(dk_b64.encode("ascii"))
    except Exception:
        return False
    actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return hmac.compare_digest(actual, expected)


def admin_password_source(db: Database) -> str:
    """Return 'env', 'db', or 'none'."""
    if (settings.admin_password or "").strip():
        return "env"
    stored = db.get_settings_overrides().get(ADMIN_PASSWORD_HASH_KEY, "")
    if stored:
        return "db"
    return "none"


def is_admin_password_configured(db: Database) -> bool:
    return admin_password_source(db) != "none"


def set_db_admin_password(db: Database, password: str) -> None:
    db.set_settings_overrides({ADMIN_PASSWORD_HASH_KEY: hash_password(password)})


def verify_admin_password(db: Database, password: str) -> bool:
    env_pw = (settings.admin_password or "").strip()
    if env_pw:
        return hmac.compare_digest(password, env_pw)
    stored = db.get_settings_overrides().get(ADMIN_PASSWORD_HASH_KEY, "")
    if not stored:
        return False
    return verify_password_hash(password, stored)


def check_admin_login_rate_limit(client_ip: str) -> bool:
    now = time.monotonic()
    cutoff = now - _LOGIN_WINDOW_SECONDS
    recent = [t for t in _LOGIN_ATTEMPTS[client_ip] if t >= cutoff]
    if len(recent) >= _LOGIN_MAX_ATTEMPTS:
        _LOGIN_ATTEMPTS[client_ip] = recent
        return False
    recent.append(now)
    _LOGIN_ATTEMPTS[client_ip] = recent
    return True


def reset_admin_login_rate_limit() -> None:
    _LOGIN_ATTEMPTS.clear()


def _is_https_request(request: Request) -> bool:
    if request.headers.get("x-forwarded-proto", "").lower() == "https":
        return True
    if request.url.scheme == "https":
        return True
    return settings.public_url.lower().startswith("https://")


def create_admin_session_cookie(
    db: Database,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    raw_token = secrets.token_urlsafe(32)
    expires_at = (
        datetime.now(timezone.utc) + timedelta(days=settings.admin_session_days)
    ).isoformat()
    session = db.create_admin_session(
        token_hash=_hash_token(raw_token),
        user_agent=request.headers.get("user-agent", ""),
        expires_at=expires_at,
    )
    response.set_cookie(
        key=ADMIN_COOKIE_NAME,
        value=raw_token,
        max_age=settings.admin_session_days * 86400,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )
    return session


def clear_admin_session_cookie(request: Request, response: Response) -> None:
    response.delete_cookie(
        key=ADMIN_COOKIE_NAME,
        httponly=True,
        samesite="lax",
        secure=_is_https_request(request),
        path="/",
    )


def verify_admin_session(db: Database, request: Request) -> dict[str, Any] | None:
    raw = request.cookies.get(ADMIN_COOKIE_NAME)
    if not raw:
        return None
    return db.get_admin_session_by_token_hash(_hash_token(raw))
