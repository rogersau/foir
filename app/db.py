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


# Canonical trope (lowercased, as shown in the picker) -> raw tags, also
# lowercased, that mean the same thing in this library. Imports split one
# concept across fields and names (e.g. a "Fantasy Romance" genre beside a
# "Romantasy" mood), so trope counts merge these and count each book once.
# Deliberately NOT merged: "Western Romance" into "Cowboy / Ranch Romance" —
# in this library the Western genre tag also lands on Chicago hockey books,
# so it is not a clean synonym and merging it would inflate the cowboy count.
TROPE_COUNT_ALIASES: dict[str, tuple[str, ...]] = {
    "enemies to lovers": ("enemies to lovers", "rivals to lovers"),
    "friends to lovers": ("friends to lovers", "friends to lover"),
    "mm romance": ("mm romance", "m m romance"),
    "romantasy": ("romantasy", "romantsy", "fantasy romance"),
    "funny / rom-com": ("funny / rom-com", "romantic comedy", "funny"),
    "why choose / reverse harem": ("why choose / reverse harem", "why choose"),
    "sports romance": ("sports romance", "sports"),
    "hockey romance": ("hockey romance", "hockey"),
    "college / new adult": ("college / new adult", "new adult"),
    "young adult": ("young adult", "ya"),
    "lgbtq+ romance": ("lgbtq+ romance", "lgbtq", "lgtbi"),
}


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
                    original_cover_url TEXT NOT NULL DEFAULT '',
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

                CREATE TABLE IF NOT EXISTS device_pair_codes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    code_hash TEXT NOT NULL UNIQUE,
                    label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS paired_devices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token_hash TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL DEFAULT 'Paired Device',
                    user_agent TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_paired_devices_token ON paired_devices(token_hash);

                CREATE TABLE IF NOT EXISTS change_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    page_context TEXT NOT NULL DEFAULT '',
                    requested_by TEXT NOT NULL DEFAULT '',
                    thread_id TEXT NOT NULL DEFAULT '',
                    thread_link TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'starting',
                    last_reply TEXT NOT NULL DEFAULT '',
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_change_requests_created ON change_requests(created_at DESC);

                CREATE TABLE IF NOT EXISTS admin_sessions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token_hash TEXT NOT NULL UNIQUE,
                    user_agent TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_admin_sessions_token ON admin_sessions(token_hash);

                CREATE TABLE IF NOT EXISTS clippings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_hash TEXT NOT NULL UNIQUE,
                    book_title TEXT NOT NULL,
                    book_author TEXT NOT NULL DEFAULT '',
                    quote TEXT NOT NULL,
                    metadata_line TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS series_cache (
                    series_key TEXT PRIMARY KEY,
                    series_id INTEGER,
                    series_name TEXT NOT NULL,
                    books_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS recommendation_feedback (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recommendation_id INTEGER,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    rating INTEGER,
                    book_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_rec_feedback_rec_id ON recommendation_feedback(recommendation_id);
                """
            )
            now = _now_iso()
            # Lightweight migrations for existing databases
            book_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(books)").fetchall()
            }
            if "enrichment_attempted_at" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN enrichment_attempted_at TEXT NOT NULL DEFAULT ''"
                )
            if "series_name" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN series_name TEXT NOT NULL DEFAULT ''"
                )
            if "series_position" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN series_position REAL"
                )
            if "series_id" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN series_id INTEGER"
                )
            if "series_total" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN series_total INTEGER"
                )
            if "series_checked_at" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN series_checked_at TEXT NOT NULL DEFAULT ''"
                )
            if "original_cover_url" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN original_cover_url TEXT NOT NULL DEFAULT ''"
                )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_books_series_name ON books(series_name)"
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
        keys = row.keys()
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
            "original_cover_url": row["original_cover_url"] if "original_cover_url" in keys else "",
            "description": row["description"],
            "published_year": row["published_year"],
            "page_count": row["page_count"],
            "genres": json.loads(row["genres_json"] or "[]"),
            "tropes": json.loads(row["tropes_json"] or "[]"),
            "notes": row["notes"],
            "source_origin": row["source_origin"],
            "series_name": row["series_name"] if "series_name" in keys else "",
            "series_position": row["series_position"] if "series_position" in keys else None,
            "series_id": row["series_id"] if "series_id" in keys else None,
            "series_total": row["series_total"] if "series_total" in keys else None,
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
                        series_name = ?,
                        series_position = ?,
                        series_id = ?,
                        series_total = ?,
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
                        (data.get("series_name") or "").strip() or existing["series_name"],
                        data["series_position"] if data.get("series_position") is not None else existing["series_position"],
                        data["series_id"] if data.get("series_id") is not None else existing["series_id"],
                        data["series_total"] if data.get("series_total") is not None else existing["series_total"],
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
                    series_name, series_position, series_id, series_total,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                    (data.get("series_name") or "").strip(),
                    data.get("series_position"),
                    data.get("series_id"),
                    data.get("series_total"),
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
            query += " AND (title LIKE ? OR author LIKE ? OR genres_json LIKE ? OR tropes_json LIKE ? OR series_name LIKE ?)"
            params.extend([like, like, like, like, like])
        query += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_book(r) for r in rows]

    def trope_counts(self) -> dict[str, Any]:
        """Count library books per trope/genre tag, keyed by lowercased tag.

        A book counts once per tag even if it appears in both genres and
        tropes or in different cases. Alias groups in TROPE_COUNT_ALIASES
        are additionally merged under their canonical name as a per-book
        union, so a book tagged only with the genre "Fantasy Romance"
        still counts toward "romantasy".
        """
        counts: dict[str, int] = {}
        alias_counts: dict[str, int] = {name: 0 for name in TROPE_COUNT_ALIASES}
        total = 0
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT genres_json, tropes_json FROM books"
            ).fetchall()
        for row in rows:
            tags: set[str] = set()
            for raw in (row["genres_json"], row["tropes_json"]):
                try:
                    parsed = json.loads(raw or "[]")
                except (TypeError, ValueError):
                    continue
                if not isinstance(parsed, list):
                    continue
                for tag in parsed:
                    if isinstance(tag, str) and tag.strip():
                        tags.add(tag.strip().lower())
            total += 1
            for tag in tags:
                counts[tag] = counts.get(tag, 0) + 1
            for canonical, aliases in TROPE_COUNT_ALIASES.items():
                if tags.intersection(aliases):
                    alias_counts[canonical] += 1
        for canonical, count in alias_counts.items():
            if count:
                counts[canonical] = count
        counts = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
        return {"total_books": total, "counts": counts}

    def get_book(self, book_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return self._row_to_book(row) if row else None

    def find_book_by_title_author(self, title: str, author: str = "") -> dict[str, Any] | None:
        norm = normalize_key(title, author)
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM books WHERE norm_key = ?", (norm,)).fetchone()
            if row:
                return self._row_to_book(row)
            if title.strip():
                row = conn.execute(
                    "SELECT * FROM books WHERE LOWER(TRIM(title)) = LOWER(TRIM(?)) LIMIT 1",
                    (title,),
                ).fetchone()
                if row:
                    return self._row_to_book(row)
        return None

    def update_book(self, book_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_book(book_id)
        if not existing:
            return None
        fields: list[str] = []
        params: list[Any] = []
        for col in ("title", "author", "shelf", "date_read", "notes", "series_name", "cover_url", "original_cover_url"):
            if col in patch and patch[col] is not None:
                val = patch[col].strip() if col == "series_name" and isinstance(patch[col], str) else patch[col]
                fields.append(f"{col} = ?")
                params.append(val)
        if "series_position" in patch:
            # Allow clearing series_position when series_name is cleared or explicitly <= 0
            pos = patch["series_position"]
            if pos is not None:
                fields.append("series_position = ?")
                params.append(None if pos <= 0 else float(pos))
        if "series_name" in patch and patch["series_name"] == "":
            if "series_position" not in patch:
                fields.append("series_position = ?")
                params.append(None)
            fields.append("series_id = ?")
            params.append(None)
            fields.append("series_total = ?")
            params.append(None)
        if "series_id" in patch and patch["series_id"] is not None:
            fields.append("series_id = ?")
            params.append(patch["series_id"])
        if "series_total" in patch and patch["series_total"] is not None:
            fields.append("series_total = ?")
            params.append(patch["series_total"])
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

    def log_recommendation(self, req: dict[str, Any], resp: dict[str, Any]) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO recommendation_history (request_json, response_json, created_at)
                VALUES (?, ?, ?)
                """,
                (json.dumps(req), json.dumps(resp), _now_iso()),
            )
            return int(cur.lastrowid)

    def log_recommendation_feedback(
        self,
        *,
        recommendation_id: int | None,
        title: str,
        author: str = "",
        action: str,
        rating: int | None = None,
        book: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO recommendation_feedback (
                    recommendation_id, title, author, action, rating, book_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    recommendation_id,
                    title.strip(),
                    author.strip(),
                    action.strip(),
                    rating,
                    json.dumps(book or {}),
                    now,
                ),
            )
            return {
                "id": int(cur.lastrowid),
                "recommendation_id": recommendation_id,
                "title": title.strip(),
                "author": author.strip(),
                "action": action.strip(),
                "rating": rating,
                "created_at": now,
            }

    def export_training_records(self) -> list[dict[str, Any]]:
        """Export SFT, DPO preference pairs, and series-pairing records for model post-training."""
        records: list[dict[str, Any]] = []
        prefs, ai_summary = self.get_profile_prefs()
        books = self.list_books(limit=5000)

        with self.connect() as conn:
            rec_rows = conn.execute(
                "SELECT id, request_json, response_json, created_at FROM recommendation_history ORDER BY id ASC"
            ).fetchall()
            fb_rows = conn.execute(
                "SELECT id, recommendation_id, title, author, action, rating, book_json, created_at "
                "FROM recommendation_feedback ORDER BY id ASC"
            ).fetchall()
            clip_rows = conn.execute(
                "SELECT book_title, book_author, quote, created_at FROM clippings ORDER BY id ASC"
            ).fetchall()

        fb_by_rec: dict[int, list[dict[str, Any]]] = {}
        for f in fb_rows:
            item = {
                "id": f["id"],
                "recommendation_id": f["recommendation_id"],
                "title": f["title"],
                "author": f["author"],
                "action": f["action"],
                "rating": f["rating"],
                "book": json.loads(f["book_json"] or "{}"),
                "created_at": f["created_at"],
            }
            if f["recommendation_id"] is not None:
                fb_by_rec.setdefault(int(f["recommendation_id"]), []).append(item)

        # 1. Recommendation session logs + linked DPO preference pairs
        positive_actions = {"to-read", "currently-reading", "grab"}
        negative_actions = {"dismissed", "dnf"}
        for r in rec_rows:
            rec_id = int(r["id"])
            req = json.loads(r["request_json"] or "{}")
            resp = json.loads(r["response_json"] or "{}")
            feedback = fb_by_rec.get(rec_id, [])
            records.append(
                {
                    "type": "recommendation_session",
                    "recommendation_id": rec_id,
                    "created_at": r["created_at"],
                    "request": req,
                    "response": resp,
                    "feedback": feedback,
                    "profile_preferences": prefs,
                }
            )
            positives = [f for f in feedback if f["action"] in positive_actions]
            negatives = [f for f in feedback if f["action"] in negative_actions]
            for pos in positives:
                for neg in negatives:
                    records.append(
                        {
                            "type": "dpo_preference_pair",
                            "source": "recommendation_feedback",
                            "recommendation_id": rec_id,
                            "prompt": {"request": req, "profile_preferences": prefs},
                            "chosen": pos["book"] or {"title": pos["title"], "author": pos["author"]},
                            "rejected": neg["book"] or {"title": neg["title"], "author": neg["author"]},
                        }
                    )

        # 2. Library books + ratings + series ground truth (useful for series-matching SFT & taste modeling)
        for b in books:
            records.append(
                {
                    "type": "library_book",
                    "title": b["title"],
                    "author": b["author"],
                    "shelf": b["shelf"],
                    "rating": b["rating"],
                    "genres": b["genres"],
                    "tropes": b["tropes"],
                    "description": b["description"],
                    "page_count": b["page_count"],
                    "published_year": b["published_year"],
                    "series_name": b["series_name"],
                    "series_position": b["series_position"],
                    "series_total": b["series_total"],
                    "notes": b["notes"],
                }
            )

        # 3. Kindle clippings (high-signal prose/vibe/voice examples)
        for c in clip_rows:
            records.append(
                {
                    "type": "kindle_clipping",
                    "book_title": c["book_title"],
                    "book_author": c["book_author"],
                    "quote": c["quote"],
                    "created_at": c["created_at"],
                }
            )

        # 4. Reader profile snapshot
        records.append(
            {
                "type": "taste_profile_snapshot",
                "preferences": prefs,
                "ai_summary": ai_summary,
            }
        )
        return records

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

    # ---------- Series Detection & Cache ----------

    def list_books_needing_series(
        self, limit: int = 25, include_checked: bool = False
    ) -> tuple[list[dict[str, Any]], int]:
        """Return (books needing series check up to limit, total needing check)."""
        where = (
            "WHERE series_name = ''"
            if include_checked
            else "WHERE series_name = '' AND series_checked_at = ''"
        )
        with self.connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM books {where}").fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM books {where} ORDER BY id ASC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_book(r) for r in rows], total

    def apply_book_series(
        self,
        book_id: int,
        *,
        series_name: str,
        series_position: float | None = None,
        series_id: int | None = None,
        series_total: int | None = None,
        author: str | None = None,
        cover_url: str | None = None,
    ) -> dict[str, Any] | None:
        existing = self.get_book(book_id)
        if not existing:
            return None
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE books SET
                    series_name = ?,
                    series_position = ?,
                    series_id = ?,
                    series_total = ?,
                    author = ?,
                    cover_url = ?,
                    series_checked_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    series_name.strip(),
                    series_position if series_position is not None else existing["series_position"],
                    series_id if series_id is not None else existing["series_id"],
                    series_total if series_total is not None else existing["series_total"],
                    author if author else existing["author"],
                    existing["cover_url"] or (cover_url or ""),
                    now,
                    now,
                    book_id,
                ),
            )
            row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
            return self._row_to_book(row)

    def mark_book_series_checked(self, book_id: int) -> None:
        with self.connect() as conn:
            conn.execute(
                "UPDATE books SET series_checked_at = ? WHERE id = ?",
                (_now_iso(), book_id),
            )

    def reset_series_checks(self) -> int:
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE books SET series_checked_at = '' WHERE series_checked_at != ''"
            )
            return cur.rowcount

    def rename_series(
        self,
        old_name: str,
        new_name: str,
        *,
        series_id: int | None = None,
        series_total: int | None = None,
    ) -> int:
        now = _now_iso()
        with self.connect() as conn:
            if series_id is not None or series_total is not None:
                cur = conn.execute(
                    """
                    UPDATE books SET
                        series_name = ?,
                        series_id = COALESCE(series_id, ?),
                        series_total = COALESCE(series_total, ?),
                        updated_at = ?
                    WHERE LOWER(series_name) = LOWER(?)
                    """,
                    (new_name.strip(), series_id, series_total, now, old_name.strip()),
                )
            else:
                cur = conn.execute(
                    "UPDATE books SET series_name = ?, updated_at = ? WHERE LOWER(series_name) = LOWER(?)",
                    (new_name.strip(), now, old_name.strip()),
                )
            return cur.rowcount

    def get_series_cache(self, series_key: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM series_cache WHERE series_key = ?", (series_key,)
            ).fetchone()
            if not row:
                return None
            return {
                "series_key": row["series_key"],
                "series_id": row["series_id"],
                "series_name": row["series_name"],
                "books": json.loads(row["books_json"] or "[]"),
                "updated_at": row["updated_at"],
            }

    def upsert_series_cache(
        self,
        series_key: str,
        series_name: str,
        books: list[dict[str, Any]],
        *,
        series_id: int | None = None,
    ) -> None:
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO series_cache (series_key, series_id, series_name, books_json, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(series_key) DO UPDATE SET
                    series_id = COALESCE(excluded.series_id, series_cache.series_id),
                    series_name = excluded.series_name,
                    books_json = excluded.books_json,
                    updated_at = excluded.updated_at
                """,
                (series_key, series_id, series_name.strip(), json.dumps(books), now),
            )

    def list_series_caches(self) -> dict[str, dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute("SELECT * FROM series_cache").fetchall()
            out: dict[str, dict[str, Any]] = {}
            for row in rows:
                out[row["series_key"]] = {
                    "series_key": row["series_key"],
                    "series_id": row["series_id"],
                    "series_name": row["series_name"],
                    "books": json.loads(row["books_json"] or "[]"),
                    "updated_at": row["updated_at"],
                }
            return out

    # ---------- Device Pairing & Sessions ----------

    def create_pair_code(self, code_hash: str, label: str, expires_at: str) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO device_pair_codes (code_hash, label, created_at, expires_at)
                VALUES (?, ?, ?, ?)
                """,
                (code_hash, label.strip(), now, expires_at),
            )
            row = conn.execute(
                "SELECT id, label, created_at, expires_at, used_at FROM device_pair_codes WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return dict(row)

    def consume_pair_code(self, code_hash: str, now_iso: str | None = None) -> dict[str, Any] | None:
        now = now_iso or _now_iso()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, label, created_at, expires_at, used_at
                FROM device_pair_codes
                WHERE code_hash = ? AND used_at = '' AND expires_at > ?
                """,
                (code_hash, now),
            ).fetchone()
            if not row:
                return None
            cur = conn.execute(
                "UPDATE device_pair_codes SET used_at = ? WHERE id = ? AND used_at = ''",
                (now, row["id"]),
            )
            if cur.rowcount == 0:
                return None
            return dict(row)

    def list_active_pair_codes(self, now_iso: str | None = None) -> list[dict[str, Any]]:
        now = now_iso or _now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, label, created_at, expires_at
                FROM device_pair_codes
                WHERE used_at = '' AND expires_at > ?
                ORDER BY created_at DESC
                """,
                (now,),
            ).fetchall()
            return [dict(r) for r in rows]

    def revoke_pair_code(self, code_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM device_pair_codes WHERE id = ? AND used_at = ''",
                (code_id,),
            )
            return cur.rowcount > 0

    def create_paired_device(
        self,
        token_hash: str,
        name: str,
        user_agent: str,
        expires_at: str,
    ) -> dict[str, Any]:
        now = _now_iso()
        clean_name = name.strip() or "Paired Device"
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO paired_devices (token_hash, name, user_agent, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (token_hash, clean_name, user_agent[:240], now, now, expires_at),
            )
            row = conn.execute(
                """
                SELECT id, name, user_agent, created_at, last_seen_at, expires_at
                FROM paired_devices WHERE id = ?
                """,
                (cur.lastrowid,),
            ).fetchone()
            return dict(row)

    def get_paired_device_by_token_hash(
        self,
        token_hash: str,
        now_iso: str | None = None,
    ) -> dict[str, Any] | None:
        now = now_iso or _now_iso()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, name, user_agent, created_at, last_seen_at, expires_at
                FROM paired_devices
                WHERE token_hash = ? AND revoked_at = '' AND expires_at > ?
                """,
                (token_hash, now),
            ).fetchone()
            return dict(row) if row else None

    def touch_paired_device(
        self,
        device_id: int,
        expires_at: str,
        user_agent: str = "",
    ) -> None:
        now = _now_iso()
        with self.connect() as conn:
            if user_agent:
                conn.execute(
                    """
                    UPDATE paired_devices
                    SET last_seen_at = ?, expires_at = ?, user_agent = ?
                    WHERE id = ?
                    """,
                    (now, expires_at, user_agent[:240], device_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE paired_devices
                    SET last_seen_at = ?, expires_at = ?
                    WHERE id = ?
                    """,
                    (now, expires_at, device_id),
                )

    def list_paired_devices(self, now_iso: str | None = None) -> list[dict[str, Any]]:
        now = now_iso or _now_iso()
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, name, user_agent, created_at, last_seen_at, expires_at
                FROM paired_devices
                WHERE revoked_at = '' AND expires_at > ?
                ORDER BY last_seen_at DESC
                """,
                (now,),
            ).fetchall()
            return [dict(r) for r in rows]

    def revoke_paired_device(self, device_id: int) -> bool:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE paired_devices SET revoked_at = ? WHERE id = ? AND revoked_at = ''",
                (now, device_id),
            )
            return cur.rowcount > 0

    # ---------- Admin Sessions ----------

    def create_admin_session(
        self,
        token_hash: str,
        user_agent: str,
        expires_at: str,
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO admin_sessions (token_hash, user_agent, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (token_hash, user_agent[:240], now, now, expires_at),
            )
            row = conn.execute(
                "SELECT id, user_agent, created_at, last_seen_at, expires_at FROM admin_sessions WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return dict(row)

    def get_admin_session_by_token_hash(
        self,
        token_hash: str,
        now_iso: str | None = None,
    ) -> dict[str, Any] | None:
        now = now_iso or _now_iso()
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT id, user_agent, created_at, last_seen_at, expires_at
                FROM admin_sessions
                WHERE token_hash = ? AND revoked_at = '' AND expires_at > ?
                """,
                (token_hash, now),
            ).fetchone()
            return dict(row) if row else None

    def revoke_admin_session(self, session_id: int) -> bool:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE admin_sessions SET revoked_at = ? WHERE id = ? AND revoked_at = ''",
                (now, session_id),
            )
            return cur.rowcount > 0

    def revoke_all_admin_sessions(self) -> None:
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE admin_sessions SET revoked_at = ? WHERE revoked_at = ''",
                (now,),
            )

    # ---------- Kindle Clippings (Highlights) ----------

    def upsert_clipping(
        self,
        *,
        dedup_hash: str,
        book_title: str,
        book_author: str = "",
        quote: str,
        metadata_line: str = "",
    ) -> bool:
        """Insert a Kindle highlight if not already stored. Returns True if newly inserted."""
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO clippings (
                    dedup_hash, book_title, book_author, quote, metadata_line, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    dedup_hash,
                    book_title.strip(),
                    book_author.strip(),
                    quote.strip(),
                    metadata_line.strip(),
                    now,
                ),
            )
            return cur.rowcount > 0

    def count_clippings(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM clippings").fetchone()
            return int(row[0]) if row else 0

    def get_random_clipping(self, exclude_id: int | None = None) -> dict[str, Any] | None:
        with self.connect() as conn:
            if exclude_id is not None:
                row = conn.execute(
                    "SELECT id, book_title, book_author, quote, metadata_line, created_at "
                    "FROM clippings WHERE id != ? ORDER BY RANDOM() LIMIT 1",
                    (exclude_id,),
                ).fetchone()
                if row:
                    return dict(row)
            row = conn.execute(
                "SELECT id, book_title, book_author, quote, metadata_line, created_at "
                "FROM clippings ORDER BY RANDOM() LIMIT 1"
            ).fetchone()
            return dict(row) if row else None

    # ---------- Change Requests (T3 Code) ----------

    def create_change_request(
        self,
        *,
        title: str,
        description: str,
        page_context: str = "",
        requested_by: str = "",
        thread_id: str = "",
        thread_link: str = "",
        status: str = "starting",
        last_reply: str = "",
        error: str = "",
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO change_requests (
                    title, description, page_context, requested_by,
                    thread_id, thread_link, status, last_reply, error,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    title.strip(),
                    description.strip(),
                    page_context.strip(),
                    requested_by.strip(),
                    thread_id.strip(),
                    thread_link.strip(),
                    status.strip() or "starting",
                    last_reply.strip(),
                    error.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM change_requests WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return dict(row)

    def get_change_request(self, request_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM change_requests WHERE id = ?",
                (request_id,),
            ).fetchone()
            return dict(row) if row else None

    def list_change_requests(self, limit: int = 20) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM change_requests ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_change_request(
        self,
        request_id: int,
        *,
        title: str | None = None,
        thread_id: str | None = None,
        thread_link: str | None = None,
        status: str | None = None,
        last_reply: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        fields: dict[str, Any] = {}
        if title is not None and title.strip():
            fields["title"] = title.strip()
        if thread_id is not None and thread_id.strip():
            fields["thread_id"] = thread_id.strip()
        if thread_link is not None and thread_link.strip():
            fields["thread_link"] = thread_link.strip()
        if status is not None and status.strip():
            fields["status"] = status.strip()
        if last_reply is not None:
            fields["last_reply"] = last_reply.strip()
        if error is not None:
            fields["error"] = error.strip()
        if not fields:
            return self.get_change_request(request_id)
        fields["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [request_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE change_requests SET {cols} WHERE id = ?", vals)
            row = conn.execute(
                "SELECT * FROM change_requests WHERE id = ?",
                (request_id,),
            ).fetchone()
            return dict(row) if row else None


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
