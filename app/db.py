"""SQLite database layer for FOIR."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import settings


def normalize_key(title: str, author: str = "") -> str:
    """Create a normalized deduplication key from title + primary author."""
    t = re.sub(r"\([^)]*\)", "", title.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    a = re.sub(r"[^a-z0-9]+", " ", author.lower()).strip()
    return f"{t}::{a}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or settings.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS books (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norm_key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    asin TEXT NOT NULL DEFAULT '',
                    shelf TEXT NOT NULL DEFAULT 'to-read',
                    rating INTEGER,
                    date_read TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    published_year INTEGER,
                    page_count INTEGER,
                    genres_json TEXT NOT NULL DEFAULT '[]',
                    tropes_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    source_origin TEXT NOT NULL DEFAULT 'manual',
                    enrichment_attempted_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_books_shelf ON books(shelf);
                CREATE INDEX IF NOT EXISTS idx_books_rating ON books(rating);

                CREATE TABLE IF NOT EXISTS profile_prefs (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    preferences_json TEXT NOT NULL DEFAULT '{}',
                    ai_summary TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recommendation_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_json TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS saved_moods (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL UNIQUE,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            now = _now_iso()
            # Lightweight migration for existing databases missing enrichment_attempted_at
            book_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(books)").fetchall()
            }
            if "enrichment_attempted_at" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN enrichment_attempted_at TEXT NOT NULL DEFAULT ''"
                )
            conn.execute(
                """
                INSERT OR IGNORE INTO profile_prefs (id, preferences_json, ai_summary, updated_at)
                VALUES (1, '{}', '', ?)
                """,
                (now,),
            )
            # Seed starter moods only when table is empty
            count = conn.execute("SELECT COUNT(*) FROM saved_moods").fetchone()[0]
            if count == 0:
                starters = [
                    (
                        "Cozy Sunday",
                        {
                            "tropes": ["Cozy Fantasy", "Found Family", "Cozy & Comforting"],
                            "mood_prompt": "Low-stakes, heartwarming, atmospheric read to curl up with on a rainy afternoon",
                            "spice_level": "none / closed door",
                            "length_pref": "medium",
                            "standalone_only": True,
                        },
                    ),
                    (
                        "Spicy Romantasy",
                        {
                            "tropes": ["Romantasy", "Enemies to Lovers", "Slow Burn", "Fae / Court Intrigue"],
                            "mood_prompt": "High-tension fantasy romance with strong FMC, sharp banter, and big chemistry",
                            "spice_level": "high / spicy",
                            "length_pref": "any",
                            "completed_series_only": True,
                        },
                    ),
                    (
                        "Witty Rom-Com",
                        {
                            "tropes": ["Grumpy x Sunshine", "Witty Banter", "Funny / Rom-Com"],
                            "mood_prompt": "Laugh-out-loud contemporary romance with electric dialogue and a satisfying ending",
                            "spice_level": "medium / open door",
                            "length_pref": "medium",
                            "standalone_only": True,
                        },
                    ),
                    (
                        "Unputdownable Thriller",
                        {
                            "tropes": ["Unreliable Narrator", "Twisty Ending", "Page-Turner"],
                            "mood_prompt": "Fast-paced mystery or psychological thriller I can finish in a weekend",
                            "spice_level": "any",
                            "length_pref": "short",
                            "standalone_only": True,
                        },
                    ),
                ]
                for name, payload in starters:
                    conn.execute(
                        "INSERT OR IGNORE INTO saved_moods (name, payload_json, created_at) VALUES (?, ?, ?)",
                        (name, json.dumps(payload), now),
                    )

    @staticmethod
    def _row_to_book(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "author": row["author"],
            "isbn": row["isbn"],
            "asin": row["asin"],
            "shelf": row["shelf"],
            "rating": row["rating"],
            "date_read": row["date_read"],
            "cover_url": row["cover_url"],
            "description": row["description"],
            "published_year": row["published_year"],
            "page_count": row["page_count"],
            "genres": json.loads(row["genres_json"] or "[]"),
            "tropes": json.loads(row["tropes_json"] or "[]"),
            "notes": row["notes"],
            "source_origin": row["source_origin"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_book(self, data: dict[str, Any]) -> tuple[dict[str, Any], str]:
        """Insert or update a book. Returns (book_dict, 'inserted'|'updated')."""
        title = (data.get("title") or "").strip()
        author = (data.get("author") or "").strip()
        norm_key = normalize_key(title, author)
        now = _now_iso()

        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM books WHERE norm_key = ?", (norm_key,)
            ).fetchone()

            # Also match by ISBN or ASIN if author was empty in one of the records
            if not existing and data.get("isbn"):
                existing = conn.execute(
                    "SELECT * FROM books WHERE isbn = ? AND isbn != ''",
                    (data["isbn"],),
                ).fetchone()
            if not existing and data.get("asin"):
                existing = conn.execute(
                    "SELECT * FROM books WHERE asin = ? AND asin != ''",
                    (data["asin"],),
                ).fetchone()

            if existing:
                merged_genres = sorted(
                    set(json.loads(existing["genres_json"] or "[]"))
                    | set(data.get("genres") or [])
                )
                merged_tropes = sorted(
                    set(json.loads(existing["tropes_json"] or "[]"))
                    | set(data.get("tropes") or [])
                )
                # Preserve higher-signal fields when merging imports
                shelf = data.get("shelf") or existing["shelf"]
                if existing["shelf"] == "read" and shelf == "to-read":
                    shelf = "read"

                rating = (
                    data["rating"]
                    if data.get("rating") is not None
                    else existing["rating"]
                )
                conn.execute(
                    """
                    UPDATE books SET
                        title = ?,
                        author = ?,
                        isbn = ?,
                        asin = ?,
                        shelf = ?,
                        rating = ?,
                        date_read = ?,
                        cover_url = ?,
                        description = ?,
                        published_year = ?,
                        page_count = ?,
                        genres_json = ?,
                        tropes_json = ?,
                        notes = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        title or existing["title"],
                        author or existing["author"],
                        data.get("isbn") or existing["isbn"],
                        data.get("asin") or existing["asin"],
                        shelf,
                        rating,
                        data.get("date_read") or existing["date_read"],
                        data.get("cover_url") or existing["cover_url"],
                        data.get("description") or existing["description"],
                        data.get("published_year") or existing["published_year"],
                        data.get("page_count") or existing["page_count"],
                        json.dumps(merged_genres),
                        json.dumps(merged_tropes),
                        data.get("notes") or existing["notes"],
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM books WHERE id = ?", (existing["id"],)
                ).fetchone()
                return self._row_to_book(row), "updated"

            cur = conn.execute(
                """
                INSERT INTO books (
                    norm_key, title, author, isbn, asin, shelf, rating, date_read,
                    cover_url, description, published_year, page_count,
                    genres_json, tropes_json, notes, source_origin,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_key,
                    title,
                    author,
                    (data.get("isbn") or "").strip(),
                    (data.get("asin") or "").strip(),
                    data.get("shelf") or "to-read",
                    data.get("rating"),
                    (data.get("date_read") or "").strip(),
                    (data.get("cover_url") or "").strip(),
                    (data.get("description") or "").strip(),
                    data.get("published_year"),
                    data.get("page_count"),
                    json.dumps(data.get("genres") or []),
                    json.dumps(data.get("tropes") or []),
                    (data.get("notes") or "").strip(),
                    data.get("source_origin") or "manual",
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM books WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_book(row), "inserted"

    def list_books(
        self,
        shelf: str | None = None,
        search: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM books WHERE 1=1"
        params: list[Any] = []
        if shelf and shelf != "all":
            query += " AND shelf = ?"
            params.append(shelf)
        if search:
            like = f"%{search.strip()}%"
            query += " AND (title LIKE ? OR author LIKE ? OR genres_json LIKE ? OR tropes_json LIKE ?)"
            params.extend([like, like, like, like])
        query += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_book(r) for r in rows]

    def get_book(self, book_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return self._row_to_book(row) if row else None

    def update_book(self, book_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_book(book_id)
        if not existing:
            return None
        fields: list[str] = []
        params: list[Any] = []
        for col in ("title", "author", "shelf", "date_read", "notes"):
            if col in patch and patch[col] is not None:
                fields.append(f"{col} = ?")
                params.append(patch[col])
        if "rating" in patch and patch["rating"] is not None:
            fields.append("rating = ?")
            params.append(None if patch["rating"] == 0 else patch["rating"])
        if "genres" in patch and patch["genres"] is not None:
            fields.append("genres_json = ?")
            params.append(json.dumps(patch["genres"]))
        if "tropes" in patch and patch["tropes"] is not None:
            fields.append("tropes_json = ?")
            params.append(json.dumps(patch["tropes"]))

        if not fields:
            return existing

        fields.append("updated_at = ?")
        params.append(_now_iso())
        params.append(book_id)
        with self.connect() as conn:
            conn.execute(f"UPDATE books SET {', '.join(fields)} WHERE id = ?", params)
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return self._row_to_book(row)

    def delete_book(self, book_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
            return cur.rowcount > 0

    def get_profile_prefs(self) -> tuple[dict[str, Any], str]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT preferences_json, ai_summary FROM profile_prefs WHERE id = 1"
            ).fetchone()
            if not row:
                return {}, ""
            return json.loads(row["preferences_json"] or "{}"), row["ai_summary"] or ""

    def save_profile_prefs(
        self, prefs: dict[str, Any] | None = None, ai_summary: str | None = None
    ) -> None:
        current_prefs, current_summary = self.get_profile_prefs()
        new_prefs = prefs if prefs is not None else current_prefs
        new_summary = ai_summary if ai_summary is not None else current_summary
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE profile_prefs
                SET preferences_json = ?, ai_summary = ?, updated_at = ?
                WHERE id = 1
                """,
                (json.dumps(new_prefs), new_summary, _now_iso()),
            )

    def get_settings_overrides(self) -> dict[str, str]:
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM app_settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    def set_settings_overrides(self, updates: dict[str, Any]) -> None:
        with self.connect() as conn:
            for key, value in updates.items():
                if value is None:
                    continue
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value) VALUES (?, ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (key, str(value)),
                )

    def log_recommendation(self, req: dict[str, Any], resp: dict[str, Any]) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO recommendation_history (request_json, response_json, created_at)
                VALUES (?, ?, ?)
                """,
                (json.dumps(req), json.dumps(resp), _now_iso()),
            )

    def get_recent_recommendations(self, limit: int = 10) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, request_json, response_json, created_at
                FROM recommendation_history
                ORDER BY id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "request": json.loads(r["request_json"]),
                    "response": json.loads(r["response_json"]),
                    "created_at": r["created_at"],
                }
                for r in rows
            ]

    def list_saved_moods(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, name, payload_json, created_at FROM saved_moods ORDER BY id ASC"
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                payload = json.loads(r["payload_json"] or "{}")
                out.append(
                    {
                        "id": r["id"],
                        "name": r["name"],
                        "tropes": payload.get("tropes") or [],
                        "similar_books": payload.get("similar_books") or [],
                        "similar_authors": payload.get("similar_authors") or [],
                        "mood_prompt": payload.get("mood_prompt") or "",
                        "spice_level": payload.get("spice_level") or "any",
                        "length_pref": payload.get("length_pref") or "any",
                        "avoid_warnings": payload.get("avoid_warnings") or [],
                        "standalone_only": bool(payload.get("standalone_only", False)),
                        "completed_series_only": bool(payload.get("completed_series_only", False)),
                        "created_at": r["created_at"],
                    }
                )
            return out

    def create_saved_mood(self, name: str, payload: dict[str, Any]) -> dict[str, Any]:
        clean_name = name.strip()
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO saved_moods (name, payload_json, created_at)
                VALUES (?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET payload_json = excluded.payload_json, created_at = excluded.created_at
                """,
                (clean_name, json.dumps(payload), now),
            )
            row = conn.execute(
                "SELECT id, name, payload_json, created_at FROM saved_moods WHERE name = ?",
                (clean_name,),
            ).fetchone()
            p = json.loads(row["payload_json"] or "{}")
            return {
                "id": row["id"],
                "name": row["name"],
                "tropes": p.get("tropes") or [],
                "similar_books": p.get("similar_books") or [],
                "similar_authors": p.get("similar_authors") or [],
                "mood_prompt": p.get("mood_prompt") or "",
                "spice_level": p.get("spice_level") or "any",
                "length_pref": p.get("length_pref") or "any",
                "avoid_warnings": p.get("avoid_warnings") or [],
                "standalone_only": bool(p.get("standalone_only", False)),
                "completed_series_only": bool(p.get("completed_series_only", False)),
                "created_at": row["created_at"],
            }

    def delete_saved_mood(self, mood_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM saved_moods WHERE id = ?", (mood_id,))
            return cur.rowcount > 0

    def list_books_needing_enrichment(
        self, limit: int = 20, include_attempted: bool = False
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (books missing cover/genres/pages up to limit, total needing enrichment)."""
        missing = (
            "(cover_url = '' OR page_count IS NULL "
            "OR genres_json = '[]' OR genres_json = '')"
        )
        where = f"WHERE {missing}" if include_attempted else f"WHERE {missing} AND enrichment_attempted_at = ''"
        with self.connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM books {where}").fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM books {where} ORDER BY id ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_book(r) for r in rows], total

    def mark_book_enrichment_attempted(self, book_id: int) -> None:
        """Record that metadata enrichment was attempted for a book so it is not re-checked."""
        with self.connect() as conn:
            conn.execute(
                "UPDATE books SET enrichment_attempted_at = ? WHERE id = ?",
                (_now_iso(), book_id),
            )

    def reset_enrichment_attempts(self) -> int:
        """Clear enrichment_attempted_at so previously checked books can be retried."""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE books SET enrichment_attempted_at = '' WHERE enrichment_attempted_at != ''"
            )
            return cur.rowcount

    def apply_book_enrichment(self, book_id: int, meta: dict[str, Any]) -> dict[str, Any] | None:
        """Fill missing cover, pages, year, description, isbn, and merge genres on a book."""
        existing = self.get_book(book_id)
        if not existing:
            return None
        merged_genres = sorted(
            set(existing["genres"] or []) | set(meta.get("genres") or [])
        )[:8]
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE books SET
                    isbn = ?,
                    cover_url = ?,
                    description = ?,
                    published_year = ?,
                    page_count = ?,
                    genres_json = ?,
                    enrichment_attempted_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    existing["isbn"] or meta.get("isbn") or "",
                    existing["cover_url"] or meta.get("cover_url") or "",
                    existing["description"] or meta.get("description") or "",
                    existing["published_year"] or meta.get("published_year"),
                    existing["page_count"] or meta.get("page_count"),
                    json.dumps(merged_genres),
                    now,
                    now,
                    book_id,
                ),
            )
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return self._row_to_book(row)


def get_effective_setting(db: Database, key: str) -> Any:
    """Return UI override if set and non-empty, else fallback to env settings."""
    overrides = db.get_settings_overrides()
    if key in overrides and overrides[key] != "":
        raw = overrides[key]
        default_val = getattr(settings, key, "")
        if isinstance(default_val, bool):
            return raw.lower() in ("1", "true", "yes", "on")
        if isinstance(default_val, int):
            try:
                return int(raw)
            except ValueError:
                return default_val
        return raw
    return getattr(settings, key, "")
