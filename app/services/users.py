"""Multi-user lifecycle helpers and per-user database routing."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.db import Database, get_effective_setting

_RESERVED_SLUGS = frozenset({"primary", "admin", "shared", "system"})
_MAX_SLUG_LENGTH = 32

# (central_db_path, user_id) -> per-user Database instance
_user_db_cache: dict[tuple[str, int], Database] = {}


def slugify_username(name: str) -> str:
    """Turn a display name into a safe, unique-friendly user slug."""
    raw = (name or "").strip().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", raw)
    slug = re.sub(r"-{2,}", "-", slug).strip("-")
    if not slug:
        slug = "reader"
    if slug in _RESERVED_SLUGS:
        slug = f"{slug[: _MAX_SLUG_LENGTH - 2].rstrip('-')}-2"
    slug = slug[:_MAX_SLUG_LENGTH].rstrip("-")
    if not slug:
        slug = "reader"
    if slug in _RESERVED_SLUGS:
        slug = f"{slug[: _MAX_SLUG_LENGTH - 2].rstrip('-')}-2"
    return slug


def user_db_path(central_db: Database, slug: str) -> Path:
    """Path to an individual reader's SQLite database."""
    return central_db.db_path.parent / "users" / slug / "foir.db"


def _cache_key(central_db: Database, user_id: int) -> tuple[str, int]:
    return (str(central_db.db_path.resolve()), int(user_id))


def clear_user_db_cache() -> None:
    """Drop cached per-user Database handles (useful in tests)."""
    _user_db_cache.clear()


def get_user_db(central_db: Database, user_id: int) -> Database:
    """Return the Database for a user, routing the primary reader to central."""
    primary = central_db.ensure_primary_user()
    user = central_db.get_user(int(user_id))
    if not user or user.get("is_primary") or int(user["id"]) == int(primary["id"]):
        return central_db

    key = _cache_key(central_db, int(user["id"]))
    cached = _user_db_cache.get(key)
    if cached is not None:
        return cached

    user_db = Database(
        user_db_path(central_db, user["slug"]),
        global_db=central_db,
        is_primary=False,
        user_id=int(user["id"]),
    )
    _user_db_cache[key] = user_db
    return user_db


def list_all_user_dbs(central_db: Database) -> list[tuple[dict[str, Any], Database]]:
    """Return every (user, database) pair, primary reader first."""
    return [
        (user, get_user_db(central_db, int(user["id"])))
        for user in central_db.list_users()
    ]


def create_reader_user(
    central_db: Database,
    *,
    display_name: str,
    slug: str = "",
    gift_note: str = "",
    gift_note_from: str = "",
    change_requests_require_approval: bool = True,
    daily_auto_fetch_limit: int = 3,
) -> dict[str, Any]:
    """Create a secondary reader and seed their personal DB settings."""
    clean_name = (display_name or "").strip() or "Reader"
    base = slugify_username(slug or clean_name)
    candidate = base
    suffix_num = 2
    while central_db.get_user_by_slug(candidate) is not None:
        suffix = f"-{suffix_num}"
        trimmed = base[: _MAX_SLUG_LENGTH - len(suffix)].rstrip("-") or "reader"
        candidate = f"{trimmed}{suffix}"
        suffix_num += 1

    user = central_db.create_user(
        slug=candidate,
        display_name=clean_name,
        is_primary=False,
        change_requests_require_approval=change_requests_require_approval,
        daily_auto_fetch_limit=daily_auto_fetch_limit,
    )
    user_db = get_user_db(central_db, int(user["id"]))
    updates: dict[str, Any] = {"reader_name": clean_name}
    if gift_note:
        updates["gift_note"] = gift_note
    if gift_note_from:
        updates["gift_note_from"] = gift_note_from
    user_db.set_settings_overrides(updates)
    return user


def update_reader_user(
    central_db: Database,
    user_id: int,
    *,
    display_name: str | None = None,
    change_requests_require_approval: bool | None = None,
    daily_auto_fetch_limit: int | None = None,
    gift_note: str | None = None,
    gift_note_from: str | None = None,
) -> dict[str, Any] | None:
    """Update a reader's central row and sync personal overrides to their DB."""
    existing = central_db.get_user(int(user_id))
    if not existing:
        return None
    updated = central_db.update_user(
        int(user_id),
        display_name=display_name,
        change_requests_require_approval=change_requests_require_approval,
        daily_auto_fetch_limit=daily_auto_fetch_limit,
    )
    if not updated:
        return None
    user_db = get_user_db(central_db, int(user_id))
    updates: dict[str, Any] = {}
    if display_name is not None:
        updates["reader_name"] = updated["display_name"]
    if gift_note is not None:
        updates["gift_note"] = gift_note
    if gift_note_from is not None:
        updates["gift_note_from"] = gift_note_from
    if updates:
        user_db.set_settings_overrides(updates)
    return updated


def delete_reader_user(central_db: Database, user_id: int) -> bool:
    """Delete a secondary reader, archiving their personal DB on disk."""
    user = central_db.get_user(int(user_id))
    if not user or user.get("is_primary"):
        return False
    db_path = user_db_path(central_db, user["slug"])
    key = _cache_key(central_db, int(user_id))
    _user_db_cache.pop(key, None)
    if not central_db.delete_user(int(user_id)):
        return False
    if db_path.exists():
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        archive = db_path.with_name(f"{db_path.name}.deleted-{stamp}")
        try:
            db_path.replace(archive)
            for suffix in ("-wal", "-shm"):
                sidecar = db_path.with_name(f"{db_path.name}{suffix}")
                if sidecar.exists():
                    sidecar.replace(
                        db_path.with_name(f"{archive.name}{suffix}")
                    )
        except OSError:
            pass
    return True


def build_admin_user_summary(
    central_db: Database, user: dict[str, Any]
) -> dict[str, Any]:
    """Enrich a user row with per-reader stats for the admin console."""
    summary = dict(user)
    user_db = get_user_db(central_db, int(user["id"]))
    summary["book_count"] = len(user_db.list_books(limit=100000))
    summary["device_count"] = len(
        central_db.list_paired_devices(user_id=int(user["id"]))
    )
    terminal_statuses = {
        "completed",
        "cancelled",
        "declined",
        "failed",
        "interrupted",
        "reverted",
        "merged",
        "done",
    }
    summary["pending_wish_count"] = sum(
        1
        for req in central_db.list_change_requests(
            limit=10000, user_id=int(user["id"])
        )
        if str(req.get("status") or "").lower() not in terminal_statuses
    )
    kindle_email = str(get_effective_setting(user_db, "kindle_email") or "").strip()
    summary["kindle_email"] = kindle_email
    summary["kindle_email_set"] = bool(kindle_email)
    summary["gift_note"] = str(get_effective_setting(user_db, "gift_note") or "")
    summary["gift_note_from"] = str(
        get_effective_setting(user_db, "gift_note_from") or ""
    )
    summary["daily_auto_fetch_limit"] = int(
        user.get("daily_auto_fetch_limit", 0 if user.get("is_primary") else 3)
    )
    summary["auto_fetches_today"] = central_db.count_auto_fetches_today(int(user["id"]))
    return summary
