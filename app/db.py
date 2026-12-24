"""SQLite database layer for FOIR."""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import settings
from app.services.matching import authors_match


def normalize_key(title: str, author: str = "") -> str:
    """Create a normalized deduplication key from title + primary author."""
    t = re.sub(r"\([^)]*\)", "", title.lower())
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    a = re.sub(r"[^a-z0-9]+", " ", author.lower()).strip()
    return f"{t}::{a}"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalized_title(title: str) -> str:
    t = re.sub(r"\([^)]*\)", "", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _parse_str_list(value: Any) -> list[str]:
    """Coerce a JSON string or list into a clean list of strings."""
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError):
            return []
        return _parse_str_list(parsed)
    if isinstance(value, (list, tuple, set)):
        out: list[str] = []
        for item in value:
            text = str(item or "").strip()
            if text and text not in out:
                out.append(text)
        return out
    return []


def _merge_str_lists(*values: Any) -> list[str]:
    merged: list[str] = []
    for value in values:
        for item in _parse_str_list(value):
            if item not in merged:
                merged.append(item)
    return merged


def _normalize_isbn(isbn: str) -> str:
    return re.sub(r"[^0-9Xx]", "", isbn or "").upper()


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
    def __init__(
        self,
        db_path: Path | None = None,
        *,
        global_db: Database | None = None,
        is_primary: bool = True,
        user_id: int = 1,
    ) -> None:
        self.db_path = db_path or settings.db_path
        self.global_db = global_db
        self.is_primary = is_primary
        self.user_id = user_id
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @property
    def central_db(self) -> Database:
        """The database that owns shared/cross-user tables."""
        return self.global_db if self.global_db is not None else self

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
                    epub_path TEXT NOT NULL DEFAULT '',
                    epub_saved_at TEXT NOT NULL DEFAULT '',
                    word_stats_json TEXT NOT NULL DEFAULT '',
                    epub_quality_json TEXT NOT NULL DEFAULT '',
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
                    user_id INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    used_at TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS paired_devices (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    token_hash TEXT NOT NULL UNIQUE,
                    name TEXT NOT NULL DEFAULT 'Paired Device',
                    user_id INTEGER NOT NULL DEFAULT 1,
                    user_agent TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_paired_devices_token ON paired_devices(token_hash);

                CREATE TABLE IF NOT EXISTS change_requests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL DEFAULT 1,
                    title TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    page_context TEXT NOT NULL DEFAULT '',
                    requested_by TEXT NOT NULL DEFAULT '',
                    thread_id TEXT NOT NULL DEFAULT '',
                    thread_link TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'starting',
                    last_reply TEXT NOT NULL DEFAULT '',
                    reader_summary TEXT NOT NULL DEFAULT '',
                    technical_details TEXT NOT NULL DEFAULT '',
                    git_branch TEXT NOT NULL DEFAULT '',
                    base_sha TEXT NOT NULL DEFAULT '',
                    commit_sha TEXT NOT NULL DEFAULT '',
                    files_changed_json TEXT NOT NULL DEFAULT '[]',
                    diff_stat TEXT NOT NULL DEFAULT '',
                    git_state TEXT NOT NULL DEFAULT '',
                    reverted_commit_sha TEXT NOT NULL DEFAULT '',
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

                CREATE TABLE IF NOT EXISTS recommendation_jobs (
                    id TEXT PRIMARY KEY,
                    status TEXT NOT NULL DEFAULT 'queued',
                    stage TEXT NOT NULL DEFAULT 'queued',
                    stage_message TEXT NOT NULL DEFAULT '',
                    request_json TEXT NOT NULL DEFAULT '{}',
                    provider_used TEXT NOT NULL DEFAULT '',
                    warning TEXT NOT NULL DEFAULT '',
                    recommendations_json TEXT NOT NULL DEFAULT '[]',
                    enriched_count INTEGER NOT NULL DEFAULT 0,
                    total_count INTEGER NOT NULL DEFAULT 0,
                    recommendation_id INTEGER,
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_rec_jobs_created ON recommendation_jobs(created_at DESC);

                CREATE TABLE IF NOT EXISTS swipe_pool (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norm_key TEXT NOT NULL UNIQUE,
                    card_json TEXT NOT NULL,
                    provider_used TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_swipe_pool_created ON swipe_pool(created_at DESC);

                CREATE TABLE IF NOT EXISTS swipe_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norm_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    decision TEXT NOT NULL,
                    tropes_json TEXT NOT NULL DEFAULT '[]',
                    vibe TEXT NOT NULL DEFAULT '',
                    spice_level TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_swipe_events_created ON swipe_events(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_swipe_events_norm_key ON swipe_events(norm_key);

                CREATE TABLE IF NOT EXISTS release_alerts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    dedup_key TEXT NOT NULL UNIQUE,
                    alert_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    release_date TEXT NOT NULL DEFAULT '',
                    published_year INTEGER,
                    series_name TEXT NOT NULL DEFAULT '',
                    series_position REAL,
                    trigger_label TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'new',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_release_alerts_status ON release_alerts(status, created_at DESC);

                CREATE TABLE IF NOT EXISTS monitored_series (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    series_key TEXT NOT NULL UNIQUE,
                    series_name TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    series_id INTEGER,
                    cover_url TEXT NOT NULL DEFAULT '',
                    auto_download INTEGER NOT NULL DEFAULT 1,
                    include_novellas INTEGER NOT NULL DEFAULT 0,
                    paused INTEGER NOT NULL DEFAULT 0,
                    last_checked_at TEXT NOT NULL DEFAULT '',
                    last_check_note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_monitored_series_name ON monitored_series(series_name);

                CREATE TABLE IF NOT EXISTS watchlist_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norm_key TEXT NOT NULL UNIQUE,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    release_date TEXT NOT NULL DEFAULT '',
                    published_year INTEGER,
                    series_name TEXT NOT NULL DEFAULT '',
                    series_position REAL,
                    series_id INTEGER,
                    monitored_series_id INTEGER,
                    notes TEXT NOT NULL DEFAULT '',
                    auto_download INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'watching',
                    book_id INTEGER,
                    last_checked_at TEXT NOT NULL DEFAULT '',
                    last_check_note TEXT NOT NULL DEFAULT '',
                    downloaded_at TEXT NOT NULL DEFAULT '',
                    downloaded_source TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_watchlist_items_status ON watchlist_items(status, release_date ASC);
                CREATE INDEX IF NOT EXISTS idx_watchlist_items_series ON watchlist_items(monitored_series_id);

                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    slug TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL,
                    is_primary INTEGER NOT NULL DEFAULT 0,
                    change_requests_require_approval INTEGER NOT NULL DEFAULT 1,
                    daily_auto_fetch_limit INTEGER NOT NULL DEFAULT 3,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auto_fetch_usage (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL DEFAULT 1,
                    book_title TEXT NOT NULL DEFAULT '',
                    source_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_auto_fetch_usage_user_date
                    ON auto_fetch_usage(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS shared_epubs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    rel_path TEXT NOT NULL UNIQUE,
                    norm_key TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    published_year INTEGER,
                    page_count INTEGER,
                    genres_json TEXT NOT NULL DEFAULT '[]',
                    tropes_json TEXT NOT NULL DEFAULT '[]',
                    series_name TEXT NOT NULL DEFAULT '',
                    series_position REAL,
                    series_id INTEGER,
                    series_total INTEGER,
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    added_by_user_id INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_shared_epubs_norm_key ON shared_epubs(norm_key);
                CREATE INDEX IF NOT EXISTS idx_shared_epubs_isbn ON shared_epubs(isbn);

                CREATE TABLE IF NOT EXISTS catalog_books (
                    norm_key TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    published_year INTEGER,
                    page_count INTEGER,
                    genres_json TEXT NOT NULL DEFAULT '[]',
                    tropes_json TEXT NOT NULL DEFAULT '[]',
                    series_name TEXT NOT NULL DEFAULT '',
                    series_position REAL,
                    series_id INTEGER,
                    series_total INTEGER,
                    spice_level TEXT NOT NULL DEFAULT '',
                    vibe TEXT NOT NULL DEFAULT '',
                    comp_hook TEXT NOT NULL DEFAULT '',
                    series_status TEXT NOT NULL DEFAULT '',
                    community_rating REAL,
                    verified INTEGER NOT NULL DEFAULT 0,
                    source TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_catalog_books_isbn ON catalog_books(isbn);

                CREATE TABLE IF NOT EXISTS reading_progress (
                    book_id INTEGER PRIMARY KEY,
                    chapter_index INTEGER NOT NULL DEFAULT 0,
                    chapter_href TEXT NOT NULL DEFAULT '',
                    chapter_title TEXT NOT NULL DEFAULT '',
                    scroll_ratio REAL NOT NULL DEFAULT 0.0,
                    percent REAL NOT NULL DEFAULT 0.0,
                    anchor TEXT NOT NULL DEFAULT '',
                    font_size INTEGER NOT NULL DEFAULT 18,
                    theme TEXT NOT NULL DEFAULT 'inherit',
                    reading_seconds INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reader_highlights (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    book_id INTEGER NOT NULL,
                    book_title TEXT NOT NULL,
                    book_author TEXT NOT NULL DEFAULT '',
                    chapter_index INTEGER NOT NULL DEFAULT 0,
                    chapter_title TEXT NOT NULL DEFAULT '',
                    quote TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    color TEXT NOT NULL DEFAULT 'eucalyptus',
                    mood_tags_json TEXT NOT NULL DEFAULT '[]',
                    anchor TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_reader_highlights_book
                    ON reader_highlights(book_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS epub_quality_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL DEFAULT 1,
                    book_id INTEGER NOT NULL,
                    book_title TEXT NOT NULL DEFAULT '',
                    epub_path TEXT NOT NULL DEFAULT '',
                    score INTEGER NOT NULL,
                    status TEXT NOT NULL DEFAULT 'ok',
                    event_type TEXT NOT NULL DEFAULT 'scan',
                    issues_json TEXT NOT NULL DEFAULT '[]',
                    recorded_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_epub_quality_history_time
                    ON epub_quality_history(recorded_at DESC);
                CREATE INDEX IF NOT EXISTS idx_epub_quality_history_user_book
                    ON epub_quality_history(user_id, book_id);

                CREATE TABLE IF NOT EXISTS removed_non_english_titles (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL DEFAULT 1,
                    book_id INTEGER,
                    norm_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    detected_language TEXT NOT NULL DEFAULT '',
                    original_filename TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'pending',
                    regrabbed_book_id INTEGER,
                    regrabbed_source TEXT NOT NULL DEFAULT '',
                    regrabbed_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, norm_key)
                );

                CREATE INDEX IF NOT EXISTS idx_removed_non_english_status
                    ON removed_non_english_titles(status, updated_at DESC);

                CREATE TABLE IF NOT EXISTS buddy_reads (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    norm_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    isbn TEXT NOT NULL DEFAULT '',
                    cover_url TEXT NOT NULL DEFAULT '',
                    series_name TEXT NOT NULL DEFAULT '',
                    series_position REAL,
                    status TEXT NOT NULL DEFAULT 'active',
                    target_date TEXT NOT NULL DEFAULT '',
                    created_by_user_id INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_buddy_reads_status
                    ON buddy_reads(status, updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_buddy_reads_norm_key
                    ON buddy_reads(norm_key);

                CREATE TABLE IF NOT EXISTS buddy_read_members (
                    buddy_read_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    book_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'joined',
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    current_chapter TEXT NOT NULL DEFAULT '',
                    joined_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (buddy_read_id, user_id)
                );

                CREATE INDEX IF NOT EXISTS idx_buddy_read_members_user
                    ON buddy_read_members(user_id);

                CREATE TABLE IF NOT EXISTS buddy_read_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    buddy_read_id INTEGER NOT NULL,
                    user_id INTEGER NOT NULL,
                    progress_pct INTEGER NOT NULL DEFAULT 0,
                    chapter_label TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL,
                    quote TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_buddy_read_notes_read
                    ON buddy_read_notes(buddy_read_id, created_at ASC);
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
            if "epub_path" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN epub_path TEXT NOT NULL DEFAULT ''"
                )
            if "epub_saved_at" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN epub_saved_at TEXT NOT NULL DEFAULT ''"
                )
            if "word_stats_json" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN word_stats_json TEXT NOT NULL DEFAULT ''"
                )
            if "epub_quality_json" not in book_cols:
                conn.execute(
                    "ALTER TABLE books ADD COLUMN epub_quality_json TEXT NOT NULL DEFAULT ''"
                )
            if "spice_rating" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN spice_rating INTEGER")
            if "tears_rating" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN tears_rating INTEGER")
            if "would_reread" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN would_reread INTEGER NOT NULL DEFAULT 0")
            if "progress_pct" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN progress_pct INTEGER NOT NULL DEFAULT 0")
            if "date_started" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN date_started TEXT NOT NULL DEFAULT ''")
            if "reread_count" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN reread_count INTEGER NOT NULL DEFAULT 0")
            if "read_dates_json" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN read_dates_json TEXT NOT NULL DEFAULT '[]'")
            if "dnf_type" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN dnf_type TEXT NOT NULL DEFAULT ''")
            if "dnf_reason" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN dnf_reason TEXT NOT NULL DEFAULT ''")
            if "book_format" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN book_format TEXT NOT NULL DEFAULT ''")
            if "custom_tags_json" not in book_cols:
                conn.execute("ALTER TABLE books ADD COLUMN custom_tags_json TEXT NOT NULL DEFAULT '[]'")
            change_req_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(change_requests)").fetchall()
            }
            for col_name, col_def in (
                ("reader_summary", "TEXT NOT NULL DEFAULT ''"),
                ("technical_details", "TEXT NOT NULL DEFAULT ''"),
                ("git_branch", "TEXT NOT NULL DEFAULT ''"),
                ("base_sha", "TEXT NOT NULL DEFAULT ''"),
                ("commit_sha", "TEXT NOT NULL DEFAULT ''"),
                ("files_changed_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("diff_stat", "TEXT NOT NULL DEFAULT ''"),
                ("git_state", "TEXT NOT NULL DEFAULT ''"),
                ("reverted_commit_sha", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in change_req_cols:
                    conn.execute(
                        f"ALTER TABLE change_requests ADD COLUMN {col_name} {col_def}"
                    )
            for table_name in ("device_pair_codes", "paired_devices", "change_requests"):
                existing_cols = {
                    row["name"]
                    for row in conn.execute(f"PRAGMA table_info({table_name})").fetchall()
                }
                if "user_id" not in existing_cols:
                    conn.execute(
                        f"ALTER TABLE {table_name} ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1"
                    )
            user_cols = {
                row["name"]
                for row in conn.execute("PRAGMA table_info(users)").fetchall()
            }
            if "daily_auto_fetch_limit" not in user_cols:
                conn.execute(
                    "ALTER TABLE users ADD COLUMN daily_auto_fetch_limit INTEGER NOT NULL DEFAULT 3"
                )
                conn.execute(
                    "UPDATE users SET daily_auto_fetch_limit = 0 WHERE is_primary = 1"
                )
            if self.is_primary:
                user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                if user_count == 0:
                    display_name = (settings.reader_name or "").strip() or "Primary Reader"
                    conn.execute(
                        """
                        INSERT INTO users (
                            slug, display_name, is_primary,
                            change_requests_require_approval, daily_auto_fetch_limit,
                            created_at, updated_at
                        ) VALUES ('primary', ?, 1, 0, 0, ?, ?)
                        """,
                        (display_name, now, now),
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

        # Shared verified catalog cache: lightweight migrations for older databases.
        central = self.central_db
        with central.connect() as catalog_conn:
            catalog_cols = {
                row["name"]
                for row in catalog_conn.execute("PRAGMA table_info(catalog_books)").fetchall()
            }
            for col_name, col_def in (
                ("comp_hook", "TEXT NOT NULL DEFAULT ''"),
                ("series_status", "TEXT NOT NULL DEFAULT ''"),
                ("community_rating", "REAL"),
            ):
                if col_name not in catalog_cols:
                    catalog_conn.execute(
                        f"ALTER TABLE catalog_books ADD COLUMN {col_name} {col_def}"
                    )

    @staticmethod
    def _row_to_book(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        raw_rating = row["rating"]
        rating_val: float | None = None
        if raw_rating is not None:
            try:
                rating_val = round(float(raw_rating) * 2) / 2
            except (TypeError, ValueError):
                rating_val = None
        return {
            "id": row["id"],
            "title": row["title"],
            "author": row["author"],
            "isbn": row["isbn"],
            "asin": row["asin"],
            "shelf": row["shelf"],
            "rating": rating_val,
            "spice_rating": row["spice_rating"] if "spice_rating" in keys else None,
            "tears_rating": row["tears_rating"] if "tears_rating" in keys else None,
            "would_reread": bool(row["would_reread"]) if "would_reread" in keys else False,
            "progress_pct": int(row["progress_pct"] or 0) if "progress_pct" in keys else 0,
            "date_started": row["date_started"] if "date_started" in keys else "",
            "date_read": row["date_read"],
            "reread_count": int(row["reread_count"] or 0) if "reread_count" in keys else 0,
            "read_dates": json.loads(row["read_dates_json"] or "[]") if "read_dates_json" in keys else [],
            "dnf_type": row["dnf_type"] if "dnf_type" in keys else "",
            "dnf_reason": row["dnf_reason"] if "dnf_reason" in keys else "",
            "book_format": row["book_format"] if "book_format" in keys else "",
            "custom_tags": json.loads(row["custom_tags_json"] or "[]") if "custom_tags_json" in keys else [],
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
            "epub_path": row["epub_path"] if "epub_path" in keys else "",
            "epub_saved_at": row["epub_saved_at"] if "epub_saved_at" in keys else "",
            "has_epub": bool((row["epub_path"] if "epub_path" in keys else "") or ""),
            "has_word_stats": bool(
                (row["word_stats_json"] if "word_stats_json" in keys else "") or ""
            ),
            "epub_filename": (
                Path(row["epub_path"]).name
                if "epub_path" in keys and row["epub_path"]
                else ""
            ),
            **Database._epub_quality_summary(
                row["epub_quality_json"] if "epub_quality_json" in keys else ""
            ),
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
                    norm_key, title, author, isbn, asin, shelf, rating,
                    spice_rating, tears_rating, would_reread, progress_pct,
                    date_started, date_read, reread_count, read_dates_json,
                    dnf_type, dnf_reason, book_format, custom_tags_json,
                    cover_url, description, published_year, page_count,
                    genres_json, tropes_json, notes, source_origin,
                    series_name, series_position, series_id, series_total,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_key,
                    title,
                    author,
                    (data.get("isbn") or "").strip(),
                    (data.get("asin") or "").strip(),
                    data.get("shelf") or "to-read",
                    data.get("rating"),
                    data.get("spice_rating"),
                    data.get("tears_rating"),
                    1 if data.get("would_reread") else 0,
                    int(data.get("progress_pct") or 0),
                    (data.get("date_started") or "").strip(),
                    (data.get("date_read") or "").strip(),
                    int(data.get("reread_count") or 0),
                    json.dumps(data.get("read_dates") or []),
                    (data.get("dnf_type") or "").strip(),
                    (data.get("dnf_reason") or "").strip(),
                    (data.get("book_format") or "").strip(),
                    json.dumps(data.get("custom_tags") or []),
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
        sort: str | None = None,
        tag: str | None = None,
        book_format: str | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM books WHERE 1=1"
        params: list[Any] = []
        if shelf == "downloaded":
            query += " AND epub_path != ''"
        elif shelf and shelf != "all":
            query += " AND shelf = ?"
            params.append(shelf)
        if book_format:
            query += " AND book_format = ?"
            params.append(book_format.strip().lower())
        if tag:
            tag_like = f'%"{tag.strip()}"%'
            query += " AND LOWER(custom_tags_json) LIKE LOWER(?)"
            params.append(tag_like)
        if search:
            like = f"%{search.strip()}%"
            query += (
                " AND (title LIKE ? OR author LIKE ? OR genres_json LIKE ? "
                "OR tropes_json LIKE ? OR series_name LIKE ? OR notes LIKE ? "
                "OR custom_tags_json LIKE ? OR dnf_reason LIKE ?)"
            )
            params.extend([like, like, like, like, like, like, like, like])

        sort_clauses = {
            "recent": "updated_at DESC, id DESC",
            "rating_desc": "CASE WHEN rating IS NULL THEN 1 ELSE 0 END, rating DESC, updated_at DESC",
            "spice_desc": "CASE WHEN spice_rating IS NULL THEN 1 ELSE 0 END, spice_rating DESC, rating DESC, updated_at DESC",
            "date_read_desc": "CASE WHEN date_read = '' THEN 1 ELSE 0 END, date_read DESC, updated_at DESC",
            "pages_asc": "CASE WHEN page_count IS NULL OR page_count <= 0 THEN 1 ELSE 0 END, page_count ASC, title ASC",
            "pages_desc": "CASE WHEN page_count IS NULL OR page_count <= 0 THEN 1 ELSE 0 END, page_count DESC, title ASC",
            "title_asc": "LOWER(title) ASC, id DESC",
            "unrated": "CASE WHEN rating IS NULL THEN 0 ELSE 1 END, updated_at DESC",
        }
        order_by = sort_clauses.get((sort or "recent").strip().lower(), sort_clauses["recent"])
        query += f" ORDER BY {order_by} LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_book(r) for r in rows]

    def list_custom_tags(self) -> list[dict[str, Any]]:
        """Return all custom tags across the library with book counts."""
        counts: dict[str, int] = {}
        display_names: dict[str, str] = {}
        with self.connect() as conn:
            rows = conn.execute("SELECT custom_tags_json FROM books WHERE custom_tags_json != '[]'").fetchall()
        for row in rows:
            try:
                tags = json.loads(row["custom_tags_json"] or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(tags, list):
                continue
            seen: set[str] = set()
            for t in tags:
                cleaned = str(t or "").strip()
                if not cleaned:
                    continue
                key = cleaned.lower()
                if key in seen:
                    continue
                seen.add(key)
                counts[key] = counts.get(key, 0) + 1
                display_names.setdefault(key, cleaned)
        return [
            {"tag": display_names[k], "count": c}
            for k, c in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]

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
                rows = conn.execute(
                    "SELECT * FROM books WHERE LOWER(TRIM(title)) = LOWER(TRIM(?))",
                    (title,),
                ).fetchall()
                want_author = (author or "").strip()
                for row in rows:
                    row_author = (row["author"] or "").strip()
                    if not want_author or not row_author or authors_match(want_author, row_author):
                        return self._row_to_book(row)
        return None

    def find_book_by_isbn(self, isbn: str) -> dict[str, Any] | None:
        """Find a book by ISBN, ignoring punctuation/case differences."""
        normalized = re.sub(r"[^0-9Xx]", "", isbn or "").upper()
        if not normalized:
            return None
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM books
                WHERE REPLACE(REPLACE(UPPER(isbn), '-', ''), ' ', '') = ?
                LIMIT 1
                """,
                (normalized,),
            ).fetchone()
            return self._row_to_book(row) if row else None

    def update_book(self, book_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_book(book_id)
        if not existing:
            return None
        fields: list[str] = []
        params: list[Any] = []
        for col in (
            "title",
            "author",
            "shelf",
            "date_started",
            "date_read",
            "notes",
            "series_name",
            "cover_url",
            "original_cover_url",
            "dnf_type",
            "dnf_reason",
            "book_format",
        ):
            if col in patch and patch[col] is not None:
                val = patch[col].strip() if col in ("series_name", "dnf_type", "book_format") and isinstance(patch[col], str) else patch[col]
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
            r_val = round(float(patch["rating"]) * 2) / 2
            fields.append("rating = ?")
            params.append(None if r_val <= 0 else r_val)
        if "spice_rating" in patch and patch["spice_rating"] is not None:
            s_val = int(patch["spice_rating"])
            fields.append("spice_rating = ?")
            params.append(None if s_val < 0 else max(0, min(5, s_val)))
        if "tears_rating" in patch and patch["tears_rating"] is not None:
            t_val = int(patch["tears_rating"])
            fields.append("tears_rating = ?")
            params.append(None if t_val < 0 else max(0, min(5, t_val)))
        if "would_reread" in patch and patch["would_reread"] is not None:
            fields.append("would_reread = ?")
            params.append(1 if patch["would_reread"] else 0)
        if "progress_pct" in patch and patch["progress_pct"] is not None:
            fields.append("progress_pct = ?")
            params.append(max(0, min(100, int(patch["progress_pct"]))))
        if "reread_count" in patch and patch["reread_count"] is not None:
            fields.append("reread_count = ?")
            params.append(max(0, int(patch["reread_count"])))
        if "read_dates" in patch and patch["read_dates"] is not None:
            cleaned_dates = [str(d).strip() for d in patch["read_dates"] if str(d).strip()]
            fields.append("read_dates_json = ?")
            params.append(json.dumps(cleaned_dates))
        if "custom_tags" in patch and patch["custom_tags"] is not None:
            cleaned_tags = list(dict.fromkeys(str(t).strip() for t in patch["custom_tags"] if str(t).strip()))
            fields.append("custom_tags_json = ?")
            params.append(json.dumps(cleaned_tags))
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

    def set_book_epub(self, book_id: int, epub_path: str) -> None:
        """Point a book at its stored EPUB and refresh the save timestamp."""
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE books SET epub_path = ?, epub_saved_at = ?, updated_at = ? WHERE id = ?",
                (epub_path, now, now, book_id),
            )

    def clear_book_epub(self, book_id: int) -> None:
        """Forget a book's stored EPUB without deleting the catalog record."""
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                "UPDATE books SET epub_path = '', epub_saved_at = '', word_stats_json = '', epub_quality_json = '', updated_at = ? WHERE id = ?",
                (now, book_id),
            )

    @staticmethod
    def _epub_quality_summary(raw_json: str | None) -> dict[str, Any]:
        text = (raw_json or "").strip()
        if not text:
            return {
                "epub_quality_status": "",
                "epub_quality_score": None,
                "epub_quality_issues": [],
                "epub_quality_repairable": False,
            }
        try:
            parsed = json.loads(text)
            if not isinstance(parsed, dict):
                raise ValueError("not dict")
        except Exception:
            return {
                "epub_quality_status": "",
                "epub_quality_score": None,
                "epub_quality_issues": [],
                "epub_quality_repairable": False,
            }
        status = str(parsed.get("status") or "").strip().lower()
        if status not in ("ok", "warning", "poor"):
            status = ""
        score_raw = parsed.get("score")
        score = int(score_raw) if isinstance(score_raw, (int, float)) else None
        raw_issues = parsed.get("issues")
        issues = (
            [str(i) for i in raw_issues[:4] if str(i or "").strip()]
            if isinstance(raw_issues, list)
            else []
        )
        return {
            "epub_quality_status": status,
            "epub_quality_score": score,
            "epub_quality_issues": issues,
            "epub_quality_repairable": bool(parsed.get("repairable")),
        }

    def get_book_epub_quality(self, book_id: int) -> dict[str, Any] | None:
        """Return stored EPUB formatting quality report for a book, if any."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT epub_quality_json FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if not row:
                return None
            raw = (row["epub_quality_json"] or "").strip()
            if not raw:
                return None
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None

    def set_book_epub_quality(
        self,
        book_id: int,
        report: dict[str, Any],
        *,
        event_type: str = "scan",
    ) -> None:
        """Persist EPUB formatting quality JSON for a book and append a trend sample."""
        now = _now_iso()
        payload = json.dumps(report, ensure_ascii=False)
        book_title = ""
        epub_path = ""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT title, epub_path FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if row:
                book_title = str(row["title"] or "")
                epub_path = str(row["epub_path"] or "")
            conn.execute(
                "UPDATE books SET epub_quality_json = ?, updated_at = ? WHERE id = ?",
                (payload, now, book_id),
            )
        try:
            score_raw = report.get("score")
            score = int(score_raw) if score_raw is not None else 100
            status = str(report.get("status") or "ok")
            issues = [str(i) for i in (report.get("issues") or [])[:5]]
            self.central_db.record_epub_quality_history(
                user_id=self.user_id,
                book_id=book_id,
                book_title=book_title,
                epub_path=epub_path,
                score=score,
                status=status,
                event_type=event_type,
                issues=issues,
                recorded_at=str(report.get("checked_at") or now),
            )
        except Exception:
            pass

    def set_epub_quality_by_path(self, epub_path: str, report: dict[str, Any]) -> None:
        """Update cached quality report on every book record pointing at epub_path."""
        clean_path = (epub_path or "").strip()
        if not clean_path:
            return
        now = _now_iso()
        payload = json.dumps(report, ensure_ascii=False)
        with self.connect() as conn:
            conn.execute(
                "UPDATE books SET epub_quality_json = ?, updated_at = ? WHERE epub_path = ?",
                (payload, now, clean_path),
            )

    def get_book_word_stats(self, book_id: int) -> dict[str, Any] | None:
        """Return stored EPUB word-frequency analysis for a book, if any."""
        with self.connect() as conn:
            row = conn.execute(
                "SELECT word_stats_json FROM books WHERE id = ?",
                (book_id,),
            ).fetchone()
            if not row:
                return None
            raw = (row["word_stats_json"] or "").strip()
            if not raw:
                return None
            try:
                parsed = json.loads(raw)
                return parsed if isinstance(parsed, dict) else None
            except Exception:
                return None

    def set_book_word_stats(self, book_id: int, stats: dict[str, Any]) -> None:
        """Persist EPUB word-frequency analysis JSON for a book."""
        now = _now_iso()
        payload = json.dumps(stats, ensure_ascii=False)
        with self.connect() as conn:
            conn.execute(
                "UPDATE books SET word_stats_json = ?, updated_at = ? WHERE id = ?",
                (payload, now, book_id),
            )

    def epub_path_in_use(self, epub_path: str, exclude_book_id: int | None = None) -> bool:
        """Whether another catalog record already uses this relative EPUB path."""
        query = "SELECT 1 FROM books WHERE epub_path = ?"
        params: list[Any] = [epub_path]
        if exclude_book_id is not None:
            query += " AND id != ?"
            params.append(exclude_book_id)
        with self.connect() as conn:
            return conn.execute(query, params).fetchone() is not None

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
                        "avoid_tropes": payload.get("avoid_tropes") or [],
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
                "avoid_tropes": p.get("avoid_tropes") or [],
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
        """Return (books missing cover/description/genres/pages up to limit, total needing enrichment)."""
        missing = (
            "(cover_url = '' OR description = '' OR page_count IS NULL "
            "OR genres_json = '[]' OR genres_json = '')"
        )
        where = f"WHERE {missing}" if include_attempted else f"WHERE {missing} AND enrichment_attempted_at = ''"
        with self.connect() as conn:
            total = conn.execute(f"SELECT COUNT(*) FROM books {where}").fetchone()[0]
            rows = conn.execute(
                f"""
                SELECT * FROM books {where}
                ORDER BY
                    CASE shelf
                        WHEN 'currently-reading' THEN 0
                        WHEN 'to-read' THEN 1
                        ELSE 2
                    END,
                    id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [self._row_to_book(r) for r in rows], total

    def list_books_missing_description(
        self,
        limit: int = 20,
        *,
        include_attempted: bool = False,
        shelves: tuple[str, ...] | None = None,
    ) -> list[dict[str, Any]]:
        """Return books with an empty blurb, prioritizing currently-reading and TBR shelves."""
        clauses = ["TRIM(description) = ''"]
        params: list[Any] = []
        if not include_attempted:
            clauses.append("enrichment_attempted_at = ''")
        if shelves:
            placeholders = ",".join("?" for _ in shelves)
            clauses.append(f"shelf IN ({placeholders})")
            params.extend(shelves)
        where = "WHERE " + " AND ".join(clauses)
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM books {where}
                ORDER BY
                    CASE shelf
                        WHEN 'currently-reading' THEN 0
                        WHEN 'to-read' THEN 1
                        ELSE 2
                    END,
                    id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [self._row_to_book(r) for r in rows]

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

    def reset_enrichment_attempts_for_missing_descriptions(self) -> int:
        """Clear enrichment_attempted_at only on books still missing a blurb."""
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE books SET enrichment_attempted_at = '' "
                "WHERE TRIM(description) = '' AND enrichment_attempted_at != ''"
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
        existing_desc = (existing.get("description") or "").strip()
        incoming_desc = (meta.get("description") or "").strip()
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
                    existing_desc or incoming_desc,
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

    # ---------- Users (Multi-User Data Layer) ----------

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        default_limit = 0 if bool(row["is_primary"]) else 3
        limit_val = (
            int(row["daily_auto_fetch_limit"])
            if "daily_auto_fetch_limit" in keys and row["daily_auto_fetch_limit"] is not None
            else default_limit
        )
        return {
            "id": int(row["id"]),
            "slug": row["slug"],
            "display_name": row["display_name"],
            "is_primary": bool(row["is_primary"]),
            "change_requests_require_approval": bool(
                row["change_requests_require_approval"]
            ),
            "daily_auto_fetch_limit": max(0, limit_val),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def ensure_primary_user(self) -> dict[str, Any]:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE is_primary = 1 ORDER BY id ASC LIMIT 1"
            ).fetchone()
            if row:
                return self._row_to_user(row)
            count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count == 0:
                now = _now_iso()
                display_name = (settings.reader_name or "").strip() or "Primary Reader"
                cur = conn.execute(
                    """
                    INSERT INTO users (
                        slug, display_name, is_primary,
                        change_requests_require_approval, daily_auto_fetch_limit,
                        created_at, updated_at
                    ) VALUES ('primary', ?, 1, 0, 0, ?, ?)
                    """,
                    (display_name, now, now),
                )
                row = conn.execute(
                    "SELECT * FROM users WHERE id = ?", (cur.lastrowid,)
                ).fetchone()
                return self._row_to_user(row)
            row = conn.execute(
                "SELECT * FROM users ORDER BY is_primary DESC, id ASC LIMIT 1"
            ).fetchone()
            return self._row_to_user(row)

    def list_users(self) -> list[dict[str, Any]]:
        central = self.central_db
        with central.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM users ORDER BY is_primary DESC, id ASC"
            ).fetchall()
            return [self._row_to_user(r) for r in rows]

    def count_users(self) -> int:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM users").fetchone()
            return int(row[0]) if row else 0

    def get_user(self, user_id: int) -> dict[str, Any] | None:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (int(user_id),)
            ).fetchone()
            return self._row_to_user(row) if row else None

    def get_user_by_slug(self, slug: str) -> dict[str, Any] | None:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute(
                "SELECT * FROM users WHERE slug = ?", ((slug or "").strip(),)
            ).fetchone()
            return self._row_to_user(row) if row else None

    def create_user(
        self,
        *,
        slug: str,
        display_name: str,
        is_primary: bool = False,
        change_requests_require_approval: bool = True,
        daily_auto_fetch_limit: int | None = None,
    ) -> dict[str, Any]:
        central = self.central_db
        now = _now_iso()
        clean_slug = (slug or "").strip()
        clean_name = (display_name or "").strip() or clean_slug or "Reader"
        resolved_limit = (
            max(0, int(daily_auto_fetch_limit))
            if daily_auto_fetch_limit is not None
            else (0 if is_primary else 3)
        )
        with central.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO users (
                    slug, display_name, is_primary,
                    change_requests_require_approval, daily_auto_fetch_limit,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_slug,
                    clean_name,
                    1 if is_primary else 0,
                    1 if change_requests_require_approval else 0,
                    resolved_limit,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_user(row)

    def update_user(
        self,
        user_id: int,
        *,
        display_name: str | None = None,
        change_requests_require_approval: bool | None = None,
        daily_auto_fetch_limit: int | None = None,
    ) -> dict[str, Any] | None:
        central = self.central_db
        fields: list[str] = []
        params: list[Any] = []
        if display_name is not None:
            clean_name = display_name.strip()
            if clean_name:
                fields.append("display_name = ?")
                params.append(clean_name)
        if change_requests_require_approval is not None:
            fields.append("change_requests_require_approval = ?")
            params.append(1 if change_requests_require_approval else 0)
        if daily_auto_fetch_limit is not None:
            fields.append("daily_auto_fetch_limit = ?")
            params.append(max(0, int(daily_auto_fetch_limit)))
        if not fields:
            return self.get_user(user_id)
        fields.append("updated_at = ?")
        params.append(_now_iso())
        params.append(int(user_id))
        with central.connect() as conn:
            cur = conn.execute(
                f"UPDATE users SET {', '.join(fields)} WHERE id = ?", params
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM users WHERE id = ?", (int(user_id),)
            ).fetchone()
            return self._row_to_user(row) if row else None

    def record_auto_fetch_usage(
        self,
        *,
        user_id: int,
        book_title: str = "",
        source_id: str = "",
    ) -> dict[str, Any]:
        central = self.central_db
        now = _now_iso()
        with central.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO auto_fetch_usage (user_id, book_title, source_id, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (
                    int(user_id),
                    (book_title or "").strip()[:200],
                    (source_id or "").strip()[:64],
                    now,
                ),
            )
            return {
                "id": int(cur.lastrowid),
                "user_id": int(user_id),
                "book_title": (book_title or "").strip()[:200],
                "source_id": (source_id or "").strip()[:64],
                "created_at": now,
            }

    def count_auto_fetches_today(self, user_id: int) -> int:
        central = self.central_db
        start_of_day = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        ).isoformat()
        with central.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) FROM auto_fetch_usage
                WHERE user_id = ? AND created_at >= ?
                """,
                (int(user_id), start_of_day),
            ).fetchone()
            return int(row[0] or 0) if row else 0

    def delete_user(self, user_id: int) -> bool:
        central = self.central_db
        now = _now_iso()
        with central.connect() as conn:
            row = conn.execute(
                "SELECT id, is_primary FROM users WHERE id = ?", (int(user_id),)
            ).fetchone()
            if not row or bool(row["is_primary"]):
                return False
            conn.execute(
                """
                UPDATE paired_devices SET revoked_at = ?
                WHERE user_id = ? AND revoked_at = ''
                """,
                (now, int(user_id)),
            )
            conn.execute(
                "DELETE FROM device_pair_codes WHERE user_id = ? AND used_at = ''",
                (int(user_id),),
            )
            cur = conn.execute("DELETE FROM users WHERE id = ?", (int(user_id),))
            return cur.rowcount > 0

    # ---------- Shared EPUB Registry ----------

    @staticmethod
    def _row_to_shared_epub(row: sqlite3.Row) -> dict[str, Any]:
        rel_path = row["rel_path"] or ""
        return {
            "id": int(row["id"]),
            "rel_path": rel_path,
            "filename": Path(rel_path).name if rel_path else "",
            "norm_key": row["norm_key"] or "",
            "title": row["title"] or "",
            "author": row["author"] or "",
            "isbn": row["isbn"] or "",
            "cover_url": row["cover_url"] or "",
            "description": row["description"] or "",
            "published_year": row["published_year"],
            "page_count": row["page_count"],
            "genres": _parse_str_list(row["genres_json"]),
            "tropes": _parse_str_list(row["tropes_json"]),
            "series_name": row["series_name"] or "",
            "series_position": row["series_position"],
            "series_id": row["series_id"],
            "series_total": row["series_total"],
            "size_bytes": int(row["size_bytes"] or 0),
            "added_by_user_id": int(row["added_by_user_id"] or 1),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_shared_epub(self, data: dict[str, Any]) -> dict[str, Any]:
        central = self.central_db
        rel_path = str(data.get("rel_path") or "").strip()
        if not rel_path:
            raise ValueError("rel_path is required for a shared EPUB.")
        title = str(data.get("title") or "").strip()
        author = str(data.get("author") or "").strip()
        isbn = str(data.get("isbn") or "").strip()
        cover_url = str(data.get("cover_url") or "").strip()
        description = str(data.get("description") or "").strip()
        series_name = str(data.get("series_name") or "").strip()
        new_genres = _merge_str_lists(data.get("genres"), data.get("genres_json"))
        new_tropes = _merge_str_lists(data.get("tropes"), data.get("tropes_json"))
        now = _now_iso()

        with central.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM shared_epubs WHERE rel_path = ?", (rel_path,)
            ).fetchone()
            if existing:
                merged_title = title or existing["title"]
                merged_author = author or existing["author"]
                if data.get("norm_key"):
                    norm_key = str(data["norm_key"]).strip()
                elif merged_title:
                    norm_key = normalize_key(merged_title, merged_author)
                else:
                    norm_key = existing["norm_key"] or ""
                merged_genres = _merge_str_lists(existing["genres_json"], new_genres)
                merged_tropes = _merge_str_lists(existing["tropes_json"], new_tropes)
                size_val = data.get("size_bytes")
                if size_val is None or int(size_val or 0) <= 0:
                    size_val = existing["size_bytes"]
                conn.execute(
                    """
                    UPDATE shared_epubs SET
                        norm_key = ?,
                        title = ?,
                        author = ?,
                        isbn = ?,
                        cover_url = ?,
                        description = ?,
                        published_year = ?,
                        page_count = ?,
                        genres_json = ?,
                        tropes_json = ?,
                        series_name = ?,
                        series_position = ?,
                        series_id = ?,
                        series_total = ?,
                        size_bytes = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        norm_key,
                        merged_title,
                        merged_author,
                        isbn or existing["isbn"],
                        cover_url or existing["cover_url"],
                        description or existing["description"],
                        (
                            data.get("published_year")
                            if data.get("published_year") is not None
                            else existing["published_year"]
                        ),
                        (
                            data.get("page_count")
                            if data.get("page_count") is not None
                            else existing["page_count"]
                        ),
                        json.dumps(merged_genres),
                        json.dumps(merged_tropes),
                        series_name or existing["series_name"],
                        (
                            data.get("series_position")
                            if data.get("series_position") is not None
                            else existing["series_position"]
                        ),
                        (
                            data.get("series_id")
                            if data.get("series_id") is not None
                            else existing["series_id"]
                        ),
                        (
                            data.get("series_total")
                            if data.get("series_total") is not None
                            else existing["series_total"]
                        ),
                        int(size_val or 0),
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM shared_epubs WHERE id = ?", (existing["id"],)
                ).fetchone()
                return self._row_to_shared_epub(row)

            norm_key = str(data.get("norm_key") or "").strip()
            if not norm_key and title:
                norm_key = normalize_key(title, author)
            size_val = data.get("size_bytes")
            cur = conn.execute(
                """
                INSERT INTO shared_epubs (
                    rel_path, norm_key, title, author, isbn, cover_url,
                    description, published_year, page_count,
                    genres_json, tropes_json, series_name, series_position,
                    series_id, series_total, size_bytes, added_by_user_id,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rel_path,
                    norm_key,
                    title,
                    author,
                    isbn,
                    cover_url,
                    description,
                    data.get("published_year"),
                    data.get("page_count"),
                    json.dumps(new_genres),
                    json.dumps(new_tropes),
                    series_name,
                    data.get("series_position"),
                    data.get("series_id"),
                    data.get("series_total"),
                    int(size_val or 0),
                    int(data.get("added_by_user_id") or 1),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM shared_epubs WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_shared_epub(row)

    def list_shared_epubs(self, search: str = "", limit: int = 1000) -> list[dict[str, Any]]:
        central = self.central_db
        query = "SELECT * FROM shared_epubs WHERE 1=1"
        params: list[Any] = []
        if (search or "").strip():
            like = f"%{search.strip()}%"
            query += (
                " AND (title LIKE ? OR author LIKE ? OR isbn LIKE ? "
                "OR series_name LIKE ? OR rel_path LIKE ?)"
            )
            params.extend([like, like, like, like, like])
        query += " ORDER BY updated_at DESC, id DESC LIMIT ?"
        params.append(int(limit))
        with central.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_shared_epub(r) for r in rows]

    def get_shared_epub(self, shared_id: int) -> dict[str, Any] | None:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute(
                "SELECT * FROM shared_epubs WHERE id = ?", (int(shared_id),)
            ).fetchone()
            return self._row_to_shared_epub(row) if row else None

    def find_shared_epub(
        self,
        *,
        rel_path: str = "",
        title: str = "",
        author: str = "",
        isbn: str = "",
    ) -> dict[str, Any] | None:
        central = self.central_db
        with central.connect() as conn:
            clean_rel = (rel_path or "").strip()
            if clean_rel:
                row = conn.execute(
                    "SELECT * FROM shared_epubs WHERE rel_path = ?", (clean_rel,)
                ).fetchone()
                if row:
                    return self._row_to_shared_epub(row)

            norm_isbn = _normalize_isbn(isbn)
            if norm_isbn:
                rows = conn.execute(
                    "SELECT * FROM shared_epubs WHERE isbn != ''"
                ).fetchall()
                for row in rows:
                    if _normalize_isbn(row["isbn"]) == norm_isbn:
                        return self._row_to_shared_epub(row)

            if (title or "").strip():
                norm_key = normalize_key(title, author)
                row = conn.execute(
                    "SELECT * FROM shared_epubs WHERE norm_key = ? LIMIT 1",
                    (norm_key,),
                ).fetchone()
                if row:
                    return self._row_to_shared_epub(row)
                wanted_title = _normalized_title(title)
                want_author = (author or "").strip()
                if wanted_title:
                    rows = conn.execute(
                        "SELECT * FROM shared_epubs WHERE title != ''"
                    ).fetchall()
                    for row in rows:
                        if _normalized_title(row["title"]) != wanted_title:
                            continue
                        row_author = (row["author"] or "").strip()
                        if want_author and row_author and not authors_match(want_author, row_author):
                            continue
                        return self._row_to_shared_epub(row)
        return None

    def delete_shared_epub_by_path(self, rel_path: str) -> bool:
        central = self.central_db
        clean_rel = (rel_path or "").strip()
        if not clean_rel:
            return False
        with central.connect() as conn:
            cur = conn.execute(
                "DELETE FROM shared_epubs WHERE rel_path = ?", (clean_rel,)
            )
            return cur.rowcount > 0

    def count_shared_epubs(self) -> int:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM shared_epubs").fetchone()
            return int(row[0]) if row else 0

    # ---------- Shared Verified Catalog Cache ----------

    @staticmethod
    def _row_to_catalog_book(row: sqlite3.Row) -> dict[str, Any]:
        keys = row.keys()
        return {
            "norm_key": row["norm_key"] or "",
            "title": row["title"] or "",
            "author": row["author"] or "",
            "isbn": row["isbn"] or "",
            "cover_url": row["cover_url"] or "",
            "description": row["description"] or "",
            "published_year": row["published_year"],
            "page_count": row["page_count"],
            "genres": _parse_str_list(row["genres_json"]),
            "tropes": _parse_str_list(row["tropes_json"]),
            "series_name": row["series_name"] or "",
            "series_position": row["series_position"],
            "series_id": row["series_id"],
            "series_total": row["series_total"],
            "spice_level": row["spice_level"] or "",
            "vibe": row["vibe"] or "",
            "comp_hook": (row["comp_hook"] or "") if "comp_hook" in keys else "",
            "series_status": (row["series_status"] or "") if "series_status" in keys else "",
            "community_rating": row["community_rating"] if "community_rating" in keys else None,
            "verified": bool(row["verified"]),
            "source": row["source"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_catalog_book(self, data: dict[str, Any]) -> dict[str, Any] | None:
        central = self.central_db
        title = str(data.get("title") or "").strip()
        if not title:
            return None
        author = str(data.get("author") or "").strip()
        norm_key = normalize_key(title, author)
        new_genres = _merge_str_lists(data.get("genres"), data.get("genres_json"))
        new_tropes = _merge_str_lists(data.get("tropes"), data.get("tropes_json"))
        now = _now_iso()

        def _pick_str(old: str, new: Any) -> str:
            text = str(new or "").strip()
            return text or (old or "")

        with central.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM catalog_books WHERE norm_key = ?", (norm_key,)
            ).fetchone()
            if existing:
                old_desc = existing["description"] or ""
                new_desc = str(data.get("description") or "").strip()
                merged_desc = new_desc if len(new_desc) > len(old_desc) else old_desc
                merged_genres = _merge_str_lists(existing["genres_json"], new_genres)
                merged_tropes = _merge_str_lists(existing["tropes_json"], new_tropes)
                verified = bool(existing["verified"]) or bool(data.get("verified"))
                existing_keys = existing.keys()
                old_comp_hook = existing["comp_hook"] if "comp_hook" in existing_keys else ""
                old_series_status = (
                    existing["series_status"] if "series_status" in existing_keys else ""
                )
                old_community_rating = (
                    existing["community_rating"] if "community_rating" in existing_keys else None
                )
                conn.execute(
                    """
                    UPDATE catalog_books SET
                        title = ?,
                        author = ?,
                        isbn = ?,
                        cover_url = ?,
                        description = ?,
                        published_year = ?,
                        page_count = ?,
                        genres_json = ?,
                        tropes_json = ?,
                        series_name = ?,
                        series_position = ?,
                        series_id = ?,
                        series_total = ?,
                        spice_level = ?,
                        vibe = ?,
                        comp_hook = ?,
                        series_status = ?,
                        community_rating = ?,
                        verified = ?,
                        source = ?,
                        updated_at = ?
                    WHERE norm_key = ?
                    """,
                    (
                        _pick_str(existing["title"], title),
                        _pick_str(existing["author"], author),
                        _pick_str(existing["isbn"], data.get("isbn")),
                        _pick_str(existing["cover_url"], data.get("cover_url")),
                        merged_desc,
                        (
                            data.get("published_year")
                            if data.get("published_year") is not None
                            else existing["published_year"]
                        ),
                        (
                            data.get("page_count")
                            if data.get("page_count") is not None
                            else existing["page_count"]
                        ),
                        json.dumps(merged_genres),
                        json.dumps(merged_tropes),
                        _pick_str(existing["series_name"], data.get("series_name")),
                        (
                            data.get("series_position")
                            if data.get("series_position") is not None
                            else existing["series_position"]
                        ),
                        (
                            data.get("series_id")
                            if data.get("series_id") is not None
                            else existing["series_id"]
                        ),
                        (
                            data.get("series_total")
                            if data.get("series_total") is not None
                            else existing["series_total"]
                        ),
                        _pick_str(existing["spice_level"], data.get("spice_level")),
                        _pick_str(existing["vibe"], data.get("vibe")),
                        _pick_str(old_comp_hook, data.get("comp_hook")),
                        _pick_str(old_series_status, data.get("series_status")),
                        (
                            data.get("community_rating")
                            if data.get("community_rating") is not None
                            else old_community_rating
                        ),
                        1 if verified else 0,
                        _pick_str(existing["source"], data.get("source")),
                        now,
                        norm_key,
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM catalog_books WHERE norm_key = ?", (norm_key,)
                ).fetchone()
                return self._row_to_catalog_book(row)

            conn.execute(
                """
                INSERT INTO catalog_books (
                    norm_key, title, author, isbn, cover_url, description,
                    published_year, page_count, genres_json, tropes_json,
                    series_name, series_position, series_id, series_total,
                    spice_level, vibe, comp_hook, series_status, community_rating,
                    verified, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_key,
                    title,
                    author,
                    str(data.get("isbn") or "").strip(),
                    str(data.get("cover_url") or "").strip(),
                    str(data.get("description") or "").strip(),
                    data.get("published_year"),
                    data.get("page_count"),
                    json.dumps(new_genres),
                    json.dumps(new_tropes),
                    str(data.get("series_name") or "").strip(),
                    data.get("series_position"),
                    data.get("series_id"),
                    data.get("series_total"),
                    str(data.get("spice_level") or "").strip(),
                    str(data.get("vibe") or "").strip(),
                    str(data.get("comp_hook") or "").strip(),
                    str(data.get("series_status") or "").strip(),
                    data.get("community_rating"),
                    1 if data.get("verified") else 0,
                    str(data.get("source") or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM catalog_books WHERE norm_key = ?", (norm_key,)
            ).fetchone()
            return self._row_to_catalog_book(row) if row else None

    def get_catalog_book(
        self, title: str, author: str = "", isbn: str = ""
    ) -> dict[str, Any] | None:
        central = self.central_db
        with central.connect() as conn:
            if (title or "").strip():
                norm_key = normalize_key(title, author)
                row = conn.execute(
                    "SELECT * FROM catalog_books WHERE norm_key = ?", (norm_key,)
                ).fetchone()
                if row:
                    return self._row_to_catalog_book(row)
            norm_isbn = _normalize_isbn(isbn)
            if norm_isbn:
                rows = conn.execute(
                    "SELECT * FROM catalog_books WHERE isbn != ''"
                ).fetchall()
                for row in rows:
                    if _normalize_isbn(row["isbn"]) == norm_isbn:
                        return self._row_to_catalog_book(row)
            if (title or "").strip():
                wanted_title = _normalized_title(title)
                if wanted_title:
                    rows = conn.execute(
                        "SELECT * FROM catalog_books WHERE title != ''"
                    ).fetchall()
                    for row in rows:
                        if _normalized_title(row["title"]) == wanted_title:
                            return self._row_to_catalog_book(row)
        return None

    def count_catalog_books(self) -> int:
        central = self.central_db
        with central.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM catalog_books").fetchone()
            return int(row[0]) if row else 0

    # ---------- Device Pairing & Sessions ----------

    def create_pair_code(
        self, code_hash: str, label: str, expires_at: str, user_id: int = 1
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.central_db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO device_pair_codes (code_hash, label, user_id, created_at, expires_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (code_hash, label.strip(), int(user_id or 1), now, expires_at),
            )
            row = conn.execute(
                "SELECT id, label, user_id, created_at, expires_at, used_at FROM device_pair_codes WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return dict(row)

    def consume_pair_code(self, code_hash: str, now_iso: str | None = None) -> dict[str, Any] | None:
        now = now_iso or _now_iso()
        with self.central_db.connect() as conn:
            row = conn.execute(
                """
                SELECT id, label, user_id, created_at, expires_at, used_at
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
        with self.central_db.connect() as conn:
            rows = conn.execute(
                """
                SELECT c.id, c.label, c.user_id, c.created_at, c.expires_at,
                       COALESCE(u.display_name, '') AS user_name
                FROM device_pair_codes c
                LEFT JOIN users u ON u.id = c.user_id
                WHERE c.used_at = '' AND c.expires_at > ?
                ORDER BY c.created_at DESC
                """,
                (now,),
            ).fetchall()
            return [dict(r) for r in rows]

    def revoke_pair_code(self, code_id: int) -> bool:
        with self.central_db.connect() as conn:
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
        user_id: int = 1,
    ) -> dict[str, Any]:
        now = _now_iso()
        clean_name = name.strip() or "Paired Device"
        with self.central_db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO paired_devices (token_hash, name, user_id, user_agent, created_at, last_seen_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    token_hash,
                    clean_name,
                    int(user_id or 1),
                    user_agent[:240],
                    now,
                    now,
                    expires_at,
                ),
            )
            row = conn.execute(
                """
                SELECT id, name, user_id, user_agent, created_at, last_seen_at, expires_at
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
        with self.central_db.connect() as conn:
            row = conn.execute(
                """
                SELECT id, name, user_id, user_agent, created_at, last_seen_at, expires_at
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
        with self.central_db.connect() as conn:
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

    def list_paired_devices(
        self,
        user_id: int | None = None,
        now_iso: str | None = None,
    ) -> list[dict[str, Any]]:
        if isinstance(user_id, str) and now_iso is None:
            now_iso, user_id = user_id, None
        now = now_iso or _now_iso()
        query = """
            SELECT d.id, d.name, d.user_id, d.user_agent, d.created_at,
                   d.last_seen_at, d.expires_at,
                   COALESCE(u.display_name, '') AS user_name
            FROM paired_devices d
            LEFT JOIN users u ON u.id = d.user_id
            WHERE d.revoked_at = '' AND d.expires_at > ?
        """
        params: list[Any] = [now]
        if user_id is not None:
            query += " AND d.user_id = ?"
            params.append(int(user_id))
        query += " ORDER BY d.last_seen_at DESC"
        with self.central_db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [dict(r) for r in rows]

    def revoke_paired_device(self, device_id: int) -> bool:
        now = _now_iso()
        with self.central_db.connect() as conn:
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

    @staticmethod
    def _row_to_change_request(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        raw_files = item.pop("files_changed_json", "[]")
        try:
            parsed_files = json.loads(raw_files or "[]")
            if not isinstance(parsed_files, list):
                parsed_files = []
        except json.JSONDecodeError:
            parsed_files = []
        item["files_changed"] = [str(f) for f in parsed_files if str(f).strip()]
        for key in (
            "reader_summary",
            "technical_details",
            "git_branch",
            "base_sha",
            "commit_sha",
            "diff_stat",
            "git_state",
            "reverted_commit_sha",
        ):
            item.setdefault(key, "")
        item.setdefault("user_id", 1)
        item.setdefault("user_name", "")
        return item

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
        reader_summary: str = "",
        technical_details: str = "",
        git_branch: str = "",
        base_sha: str = "",
        commit_sha: str = "",
        files_changed: list[str] | None = None,
        diff_stat: str = "",
        git_state: str = "",
        reverted_commit_sha: str = "",
        error: str = "",
        user_id: int = 1,
    ) -> dict[str, Any]:
        now = _now_iso()
        files_json = json.dumps([str(f) for f in (files_changed or []) if str(f).strip()])
        with self.central_db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO change_requests (
                    user_id, title, description, page_context, requested_by,
                    thread_id, thread_link, status, last_reply,
                    reader_summary, technical_details,
                    git_branch, base_sha, commit_sha, files_changed_json,
                    diff_stat, git_state, reverted_commit_sha, error,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id or 1),
                    title.strip(),
                    description.strip(),
                    page_context.strip(),
                    requested_by.strip(),
                    thread_id.strip(),
                    thread_link.strip(),
                    status.strip() or "starting",
                    last_reply.strip(),
                    reader_summary.strip(),
                    technical_details.strip(),
                    git_branch.strip(),
                    base_sha.strip(),
                    commit_sha.strip(),
                    files_json,
                    diff_stat.strip(),
                    git_state.strip(),
                    reverted_commit_sha.strip(),
                    error.strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                """
                SELECT cr.*, COALESCE(u.display_name, '') AS user_name
                FROM change_requests cr
                LEFT JOIN users u ON u.id = cr.user_id
                WHERE cr.id = ?
                """,
                (cur.lastrowid,),
            ).fetchone()
            return self._row_to_change_request(row)

    def delete_change_request(self, request_id: int) -> None:
        with self.central_db.connect() as conn:
            conn.execute("DELETE FROM change_requests WHERE id = ?", (request_id,))

    def get_change_request(self, request_id: int) -> dict[str, Any] | None:
        with self.central_db.connect() as conn:
            row = conn.execute(
                """
                SELECT cr.*, COALESCE(u.display_name, '') AS user_name
                FROM change_requests cr
                LEFT JOIN users u ON u.id = cr.user_id
                WHERE cr.id = ?
                """,
                (request_id,),
            ).fetchone()
            return self._row_to_change_request(row) if row else None

    def list_change_requests(
        self, limit: int = 20, user_id: int | None = None
    ) -> list[dict[str, Any]]:
        query = """
            SELECT cr.*, COALESCE(u.display_name, '') AS user_name
            FROM change_requests cr
            LEFT JOIN users u ON u.id = cr.user_id
        """
        params: list[Any] = []
        if user_id is not None:
            query += " WHERE cr.user_id = ?"
            params.append(int(user_id))
        query += " ORDER BY cr.id DESC LIMIT ?"
        params.append(int(limit))
        with self.central_db.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_change_request(r) for r in rows]

    def update_change_request(
        self,
        request_id: int,
        *,
        title: str | None = None,
        thread_id: str | None = None,
        thread_link: str | None = None,
        status: str | None = None,
        last_reply: str | None = None,
        reader_summary: str | None = None,
        technical_details: str | None = None,
        git_branch: str | None = None,
        base_sha: str | None = None,
        commit_sha: str | None = None,
        files_changed: list[str] | None = None,
        diff_stat: str | None = None,
        git_state: str | None = None,
        reverted_commit_sha: str | None = None,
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
        if reader_summary is not None:
            fields["reader_summary"] = reader_summary.strip()
        if technical_details is not None:
            fields["technical_details"] = technical_details.strip()
        if git_branch is not None:
            fields["git_branch"] = git_branch.strip()
        if base_sha is not None:
            fields["base_sha"] = base_sha.strip()
        if commit_sha is not None:
            fields["commit_sha"] = commit_sha.strip()
        if files_changed is not None:
            fields["files_changed_json"] = json.dumps(
                [str(f) for f in files_changed if str(f).strip()]
            )
        if diff_stat is not None:
            fields["diff_stat"] = diff_stat.strip()
        if git_state is not None:
            fields["git_state"] = git_state.strip()
        if reverted_commit_sha is not None:
            fields["reverted_commit_sha"] = reverted_commit_sha.strip()
        if error is not None:
            fields["error"] = error.strip()
        if not fields:
            return self.get_change_request(request_id)
        fields["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [request_id]
        with self.central_db.connect() as conn:
            conn.execute(f"UPDATE change_requests SET {cols} WHERE id = ?", vals)
            row = conn.execute(
                """
                SELECT cr.*, COALESCE(u.display_name, '') AS user_name
                FROM change_requests cr
                LEFT JOIN users u ON u.id = cr.user_id
                WHERE cr.id = ?
                """,
                (request_id,),
            ).fetchone()
            return self._row_to_change_request(row) if row else None

    @staticmethod
    def _row_to_recommendation_job(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "status": row["status"],
            "stage": row["stage"],
            "stage_message": row["stage_message"],
            "request": json.loads(row["request_json"] or "{}"),
            "provider_used": row["provider_used"],
            "warning": row["warning"],
            "recommendations": json.loads(row["recommendations_json"] or "[]"),
            "enriched_count": int(row["enriched_count"] or 0),
            "total_count": int(row["total_count"] or 0),
            "recommendation_id": row["recommendation_id"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def create_recommendation_job(
        self,
        job_id: str,
        req: dict[str, Any],
        *,
        stage_message: str = "Starting search…",
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO recommendation_jobs (
                    id, status, stage, stage_message, request_json,
                    provider_used, warning, recommendations_json,
                    enriched_count, total_count, recommendation_id, error,
                    created_at, updated_at
                ) VALUES (?, 'queued', 'queued', ?, ?, '', '', '[]', 0, 0, NULL, '', ?, ?)
                """,
                (job_id, stage_message, json.dumps(req), now, now),
            )
            # Keep the jobs table tidy (retain most recent 30 jobs)
            conn.execute(
                """
                DELETE FROM recommendation_jobs
                WHERE id NOT IN (
                    SELECT id FROM recommendation_jobs
                    ORDER BY created_at DESC LIMIT 30
                )
                """
            )
            row = conn.execute(
                "SELECT * FROM recommendation_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            return self._row_to_recommendation_job(row)

    def get_recommendation_job(self, job_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM recommendation_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            return self._row_to_recommendation_job(row) if row else None

    def get_latest_active_recommendation_job(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM recommendation_jobs
                WHERE status IN ('queued', 'running', 'enriching')
                ORDER BY created_at DESC LIMIT 1
                """
            ).fetchone()
            return self._row_to_recommendation_job(row) if row else None

    def list_active_recommendation_jobs(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM recommendation_jobs
                WHERE status IN ('queued', 'running', 'enriching')
                ORDER BY created_at DESC
                """
            ).fetchall()
            return [self._row_to_recommendation_job(r) for r in rows]

    def update_recommendation_job(
        self,
        job_id: str,
        *,
        status: str | None = None,
        stage: str | None = None,
        stage_message: str | None = None,
        provider_used: str | None = None,
        warning: str | None = None,
        recommendations: list[dict[str, Any]] | None = None,
        enriched_count: int | None = None,
        total_count: int | None = None,
        recommendation_id: int | None = None,
        error: str | None = None,
    ) -> dict[str, Any] | None:
        fields: dict[str, Any] = {}
        if status is not None:
            fields["status"] = status
        if stage is not None:
            fields["stage"] = stage
        if stage_message is not None:
            fields["stage_message"] = stage_message
        if provider_used is not None:
            fields["provider_used"] = provider_used
        if warning is not None:
            fields["warning"] = warning
        if recommendations is not None:
            fields["recommendations_json"] = json.dumps(recommendations)
        if enriched_count is not None:
            fields["enriched_count"] = int(enriched_count)
        if total_count is not None:
            fields["total_count"] = int(total_count)
        if recommendation_id is not None:
            fields["recommendation_id"] = recommendation_id
        if error is not None:
            fields["error"] = error
        if not fields:
            return self.get_recommendation_job(job_id)
        fields["updated_at"] = _now_iso()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [job_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE recommendation_jobs SET {cols} WHERE id = ?", vals)
            row = conn.execute(
                "SELECT * FROM recommendation_jobs WHERE id = ?",
                (job_id,),
            ).fetchone()
            return self._row_to_recommendation_job(row) if row else None

    def add_swipe_pool_cards(
        self, cards: list[dict[str, Any]], provider_used: str = ""
    ) -> int:
        if not cards:
            return 0
        now = _now_iso()
        added = 0
        with self.connect() as conn:
            for card in cards:
                title = str(card.get("title") or "").strip()
                author = str(card.get("author") or "").strip()
                if not title:
                    continue
                nk = normalize_key(title, author)
                conn.execute(
                    """
                    INSERT INTO swipe_pool (norm_key, card_json, provider_used, created_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(norm_key) DO UPDATE SET
                        card_json = excluded.card_json,
                        provider_used = excluded.provider_used,
                        created_at = excluded.created_at
                    """,
                    (nk, json.dumps(card), provider_used, now),
                )
                added += 1
            # Keep pool bounded to the 36 freshest cards
            conn.execute(
                """
                DELETE FROM swipe_pool
                WHERE id NOT IN (
                    SELECT id FROM swipe_pool ORDER BY created_at DESC, id DESC LIMIT 36
                )
                """
            )
        return added

    def list_swipe_pool_cards(self, limit: int = 36) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, norm_key, card_json, provider_used, created_at
                FROM swipe_pool
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                try:
                    card = json.loads(r["card_json"] or "{}")
                except (TypeError, ValueError):
                    continue
                if isinstance(card, dict) and card.get("title"):
                    out.append(
                        {
                            "id": r["id"],
                            "norm_key": r["norm_key"],
                            "card": card,
                            "provider_used": r["provider_used"] or "",
                            "created_at": r["created_at"],
                        }
                    )
            return out

    def prune_swipe_pool(
        self,
        *,
        max_age_hours: float = 48.0,
        exclude_keys: set[str] | None = None,
    ) -> int:
        from datetime import timedelta

        cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).isoformat()
        removed = 0
        with self.connect() as conn:
            cur = conn.execute("DELETE FROM swipe_pool WHERE created_at < ?", (cutoff,))
            removed += cur.rowcount or 0
            if exclude_keys:
                rows = conn.execute("SELECT id, norm_key FROM swipe_pool").fetchall()
                to_del = [(r["id"],) for r in rows if r["norm_key"] in exclude_keys]
                if to_del:
                    conn.executemany("DELETE FROM swipe_pool WHERE id = ?", to_del)
                    removed += len(to_del)
        return removed

    # ---------- Cross-session swipe memory ----------

    def record_swipe_event(
        self,
        *,
        title: str,
        author: str = "",
        decision: str,
        tropes: list[str] | None = None,
        vibe: str = "",
        spice_level: str = "",
    ) -> dict[str, Any]:
        """Persist one swipe decision so later sessions remember cross-session taste."""
        clean_title = (title or "").strip()
        clean_author = (author or "").strip()
        clean_decision = (decision or "").strip().lower()
        clean_tropes = _parse_str_list(tropes)
        now = _now_iso()
        norm_key = normalize_key(clean_title, clean_author)
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO swipe_events (
                    norm_key, title, author, decision, tropes_json, vibe, spice_level, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    norm_key,
                    clean_title,
                    clean_author,
                    clean_decision,
                    json.dumps(clean_tropes),
                    (vibe or "").strip(),
                    (spice_level or "").strip(),
                    now,
                ),
            )
            return {
                "id": int(cur.lastrowid),
                "norm_key": norm_key,
                "title": clean_title,
                "author": clean_author,
                "decision": clean_decision,
                "tropes": clean_tropes,
                "vibe": (vibe or "").strip(),
                "spice_level": (spice_level or "").strip(),
                "created_at": now,
            }

    def list_recent_swipe_events(
        self, *, days: int = 90, limit: int = 250
    ) -> list[dict[str, Any]]:
        """Return the newest swipe events (optionally bounded to the last N days)."""
        params: list[Any] = []
        where = ""
        if days and days > 0:
            cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
            where = "WHERE created_at >= ?"
            params.append(cutoff)
        params.append(max(1, limit))
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT id, norm_key, title, author, decision, tropes_json, vibe,
                       spice_level, created_at
                FROM swipe_events
                {where}
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                tuple(params),
            ).fetchall()
            return [
                {
                    "id": r["id"],
                    "norm_key": r["norm_key"] or "",
                    "title": r["title"] or "",
                    "author": r["author"] or "",
                    "decision": (r["decision"] or "").strip().lower(),
                    "tropes": _parse_str_list(r["tropes_json"]),
                    "vibe": r["vibe"] or "",
                    "spice_level": r["spice_level"] or "",
                    "created_at": r["created_at"] or "",
                }
                for r in rows
            ]

    def get_swipe_exclusion_keys(
        self, *, cooldown_days: int = 30
    ) -> tuple[set[str], set[str]]:
        """Return (excluded_norm_keys, excluded_titles) for swipe memory.

        'hide' decisions are permanent. Every other decision only excludes a book
        for the cooldown window so "Not tonight" passes don't nuke a favorite book
        forever (and cooldown_days <= 0 returns only the permanent hides).
        """
        cutoff = (
            (datetime.now(timezone.utc) - timedelta(days=cooldown_days)).isoformat()
            if cooldown_days and cooldown_days > 0
            else ""
        )
        cooldown_decisions = {"no", "yes", "super", "skip-read"}
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT norm_key, title, decision, created_at FROM swipe_events"
            ).fetchall()
        keys: set[str] = set()
        titles: set[str] = set()
        for r in rows:
            decision = (r["decision"] or "").strip().lower()
            if decision == "hide":
                include = True
            elif decision in cooldown_decisions:
                include = bool(cutoff) and (r["created_at"] or "") >= cutoff
            else:
                include = False
            if not include:
                continue
            if r["norm_key"]:
                keys.add(r["norm_key"])
            raw_title = (r["title"] or "").strip()
            if raw_title:
                titles.add(raw_title.lower())
            normalized = _normalized_title(raw_title)
            if normalized:
                titles.add(normalized)
        return keys, titles

    def list_recent_recommendation_feedback(
        self, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, recommendation_id, title, author, action, rating,
                       book_json, created_at
                FROM recommendation_feedback
                ORDER BY created_at DESC, id DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                try:
                    book = json.loads(r["book_json"] or "{}")
                except (TypeError, ValueError):
                    book = {}
                out.append(
                    {
                        "id": r["id"],
                        "recommendation_id": r["recommendation_id"],
                        "title": r["title"] or "",
                        "author": r["author"] or "",
                        "action": (r["action"] or "").strip(),
                        "rating": r["rating"],
                        "book": book if isinstance(book, dict) else {},
                        "created_at": r["created_at"] or "",
                    }
                )
            return out

    # ---------- Clippings for a specific book ----------

    def list_clippings_for_book(self, title: str, author: str = "", limit: int = 20) -> list[dict[str, Any]]:
        """Return Kindle highlights matching a specific book title."""
        clean_title = (title or "").strip()
        if not clean_title:
            return []
        like_title = f"%{clean_title}%"
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id, book_title, book_author, quote, metadata_line, created_at
                FROM clippings
                WHERE LOWER(book_title) LIKE LOWER(?)
                ORDER BY id DESC
                LIMIT ?
                """,
                (like_title, limit),
            ).fetchall()
            return [dict(r) for r in rows]

    # ---------- Release Radar Alerts ----------

    @staticmethod
    def _row_to_release_alert(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "alert_type": row["alert_type"],
            "title": row["title"],
            "author": row["author"],
            "isbn": row["isbn"],
            "cover_url": row["cover_url"],
            "release_date": row["release_date"],
            "published_year": row["published_year"],
            "series_name": row["series_name"],
            "series_position": row["series_position"],
            "trigger_label": row["trigger_label"],
            "status": row["status"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_release_alert(self, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Insert a release alert if unseen; update metadata without reviving dismissed/added alerts."""
        title = (data.get("title") or "").strip()
        author = (data.get("author") or "").strip()
        alert_type = data.get("alert_type") or "author_new"
        dedup_key = f"{alert_type}::{normalize_key(title, author)}"
        now = _now_iso()

        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM release_alerts WHERE dedup_key = ?", (dedup_key,)
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE release_alerts SET
                        isbn = COALESCE(NULLIF(?, ''), isbn),
                        cover_url = COALESCE(NULLIF(?, ''), cover_url),
                        release_date = COALESCE(NULLIF(?, ''), release_date),
                        published_year = COALESCE(?, published_year),
                        series_name = COALESCE(NULLIF(?, ''), series_name),
                        series_position = COALESCE(?, series_position),
                        trigger_label = COALESCE(NULLIF(?, ''), trigger_label),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        (data.get("isbn") or "").strip(),
                        (data.get("cover_url") or "").strip(),
                        (data.get("release_date") or "").strip(),
                        data.get("published_year"),
                        (data.get("series_name") or "").strip(),
                        data.get("series_position"),
                        (data.get("trigger_label") or "").strip(),
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM release_alerts WHERE id = ?", (existing["id"],)
                ).fetchone()
                return self._row_to_release_alert(row), False

            cur = conn.execute(
                """
                INSERT INTO release_alerts (
                    dedup_key, alert_type, title, author, isbn, cover_url,
                    release_date, published_year, series_name, series_position,
                    trigger_label, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'new', ?, ?)
                """,
                (
                    dedup_key,
                    alert_type,
                    title,
                    author,
                    (data.get("isbn") or "").strip(),
                    (data.get("cover_url") or "").strip(),
                    (data.get("release_date") or "").strip(),
                    data.get("published_year"),
                    (data.get("series_name") or "").strip(),
                    data.get("series_position"),
                    (data.get("trigger_label") or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM release_alerts WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_release_alert(row), True

    def list_release_alerts(self, include_dismissed: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        query = "SELECT * FROM release_alerts"
        params: list[Any] = []
        if not include_dismissed:
            query += " WHERE status IN ('new', 'seen')"
        query += (
            " ORDER BY CASE status WHEN 'new' THEN 0 WHEN 'seen' THEN 1 ELSE 2 END, "
            "CASE alert_type WHEN 'series_next' THEN 0 ELSE 1 END, "
            "release_date DESC, created_at DESC LIMIT ?"
        )
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_release_alert(r) for r in rows]

    def get_release_alert(self, alert_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM release_alerts WHERE id = ?", (alert_id,)).fetchone()
            return self._row_to_release_alert(row) if row else None

    def count_unread_release_alerts(self) -> int:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM release_alerts WHERE status = 'new'"
            ).fetchone()
            return int(row[0] or 0) if row else 0

    def mark_release_alerts_seen(self) -> int:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE release_alerts SET status = 'seen', updated_at = ? WHERE status = 'new'",
                (now,),
            )
            return cur.rowcount or 0

    def update_release_alert_status(self, alert_id: int, status: str) -> dict[str, Any] | None:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                "UPDATE release_alerts SET status = ?, updated_at = ? WHERE id = ?",
                (status, now, alert_id),
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute("SELECT * FROM release_alerts WHERE id = ?", (alert_id,)).fetchone()
            return self._row_to_release_alert(row) if row else None

    def reconcile_release_alerts_with_library(self) -> int:
        """Mark any active release alerts as 'added' if the book is now in the library."""
        now = _now_iso()
        with self.connect() as conn:
            lib_rows = conn.execute("SELECT title, author, norm_key FROM books").fetchall()
            lib_keys = {r["norm_key"] for r in lib_rows}
            lib_titles = {re.sub(r"[^a-z0-9]+", " ", (r["title"] or "").lower()).strip() for r in lib_rows if r["title"]}
            alerts = conn.execute(
                "SELECT id, title, author FROM release_alerts WHERE status IN ('new', 'seen')"
            ).fetchall()
            updated = 0
            for a in alerts:
                nk = normalize_key(a["title"], a["author"])
                nt = re.sub(r"[^a-z0-9]+", " ", (a["title"] or "").lower()).strip()
                if nk in lib_keys or (nt and nt in lib_titles):
                    conn.execute(
                        "UPDATE release_alerts SET status = 'added', updated_at = ? WHERE id = ?",
                        (now, a["id"]),
                    )
                    updated += 1
            return updated

    # ---------- Watch List & Monitored Series ----------

    @staticmethod
    def _row_to_monitored_series(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "series_key": row["series_key"],
            "series_name": row["series_name"],
            "author": row["author"],
            "series_id": row["series_id"],
            "cover_url": row["cover_url"],
            "auto_download": bool(row["auto_download"]),
            "include_novellas": bool(row["include_novellas"]),
            "paused": bool(row["paused"]),
            "last_checked_at": row["last_checked_at"],
            "last_check_note": row["last_check_note"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_watchlist_item(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "author": row["author"],
            "isbn": row["isbn"],
            "cover_url": row["cover_url"],
            "release_date": row["release_date"],
            "published_year": row["published_year"],
            "series_name": row["series_name"],
            "series_position": row["series_position"],
            "series_id": row["series_id"],
            "monitored_series_id": row["monitored_series_id"],
            "notes": row["notes"],
            "auto_download": bool(row["auto_download"]),
            "status": row["status"],
            "book_id": row["book_id"],
            "last_checked_at": row["last_checked_at"],
            "last_check_note": row["last_check_note"],
            "downloaded_at": row["downloaded_at"],
            "downloaded_source": row["downloaded_source"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def upsert_monitored_series(self, data: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Insert or update a monitored series. Returns (record, created)."""
        series_name = (data.get("series_name") or "").strip()
        series_key = (data.get("series_key") or "").strip().lower()
        series_id = data.get("series_id")
        now = _now_iso()

        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM monitored_series WHERE series_key = ?", (series_key,)
            ).fetchone()
            if not existing and series_id is not None:
                existing = conn.execute(
                    "SELECT * FROM monitored_series WHERE series_id = ?", (int(series_id),)
                ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE monitored_series SET
                        series_name = COALESCE(NULLIF(?, ''), series_name),
                        author = COALESCE(NULLIF(?, ''), author),
                        series_id = COALESCE(?, series_id),
                        cover_url = COALESCE(NULLIF(?, ''), cover_url),
                        auto_download = ?,
                        include_novellas = ?,
                        paused = 0,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        series_name,
                        (data.get("author") or "").strip(),
                        int(series_id) if series_id is not None else None,
                        (data.get("cover_url") or "").strip(),
                        1 if data.get("auto_download", True) else 0,
                        1 if data.get("include_novellas", False) else 0,
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM monitored_series WHERE id = ?", (existing["id"],)
                ).fetchone()
                return self._row_to_monitored_series(row), False

            cur = conn.execute(
                """
                INSERT INTO monitored_series (
                    series_key, series_name, author, series_id, cover_url,
                    auto_download, include_novellas, paused,
                    last_checked_at, last_check_note, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, '', '', ?, ?)
                """,
                (
                    series_key,
                    series_name,
                    (data.get("author") or "").strip(),
                    int(series_id) if series_id is not None else None,
                    (data.get("cover_url") or "").strip(),
                    1 if data.get("auto_download", True) else 0,
                    1 if data.get("include_novellas", False) else 0,
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM monitored_series WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_monitored_series(row), True

    def list_monitored_series(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM monitored_series
                ORDER BY paused ASC, LOWER(series_name) ASC
                """
            ).fetchall()
            return [self._row_to_monitored_series(r) for r in rows]

    def get_monitored_series(self, series_row_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM monitored_series WHERE id = ?", (series_row_id,)
            ).fetchone()
            return self._row_to_monitored_series(row) if row else None

    def find_monitored_series(
        self, series_key: str = "", series_id: int | None = None
    ) -> dict[str, Any] | None:
        with self.connect() as conn:
            if series_id is not None:
                row = conn.execute(
                    "SELECT * FROM monitored_series WHERE series_id = ?", (int(series_id),)
                ).fetchone()
                if row:
                    return self._row_to_monitored_series(row)
            key = (series_key or "").strip().lower()
            if key:
                row = conn.execute(
                    "SELECT * FROM monitored_series WHERE series_key = ?", (key,)
                ).fetchone()
                if row:
                    return self._row_to_monitored_series(row)
            return None

    def update_monitored_series(
        self, series_row_id: int, patch: dict[str, Any]
    ) -> dict[str, Any] | None:
        fields: list[str] = []
        params: list[Any] = []
        for col in ("series_name", "author", "cover_url", "last_checked_at", "last_check_note"):
            if col in patch and patch[col] is not None:
                fields.append(f"{col} = ?")
                params.append(str(patch[col]).strip())
        if "series_id" in patch and patch["series_id"] is not None:
            fields.append("series_id = ?")
            params.append(int(patch["series_id"]))
        for bcol in ("auto_download", "include_novellas", "paused"):
            if bcol in patch and patch[bcol] is not None:
                fields.append(f"{bcol} = ?")
                params.append(1 if patch[bcol] else 0)
        if not fields:
            return self.get_monitored_series(series_row_id)
        fields.append("updated_at = ?")
        params.append(_now_iso())
        params.append(series_row_id)
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE monitored_series SET {', '.join(fields)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM monitored_series WHERE id = ?", (series_row_id,)
            ).fetchone()
            return self._row_to_monitored_series(row) if row else None

    def delete_monitored_series(self, series_row_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM monitored_series WHERE id = ?", (series_row_id,)
            )
            if cur.rowcount == 0:
                return False
            # Clean up auto-added items that haven't been downloaded yet; unlink downloaded ones
            conn.execute(
                """
                DELETE FROM watchlist_items
                WHERE monitored_series_id = ? AND status IN ('watching', 'paused', 'dismissed')
                """,
                (series_row_id,),
            )
            conn.execute(
                """
                UPDATE watchlist_items SET monitored_series_id = NULL
                WHERE monitored_series_id = ?
                """,
                (series_row_id,),
            )
            return True

    def upsert_watchlist_item(
        self,
        data: dict[str, Any],
        *,
        revive_dismissed: bool = True,
    ) -> tuple[dict[str, Any], bool]:
        """Insert or update a watched book. Returns (item, created)."""
        title = (data.get("title") or "").strip()
        author = (data.get("author") or "").strip()
        norm_key = normalize_key(title, author)
        now = _now_iso()

        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM watchlist_items WHERE norm_key = ?", (norm_key,)
            ).fetchone()
            if not existing and title:
                existing = conn.execute(
                    "SELECT * FROM watchlist_items WHERE LOWER(TRIM(title)) = LOWER(TRIM(?)) AND (? = '' OR LOWER(TRIM(author)) = LOWER(TRIM(?))) LIMIT 1",
                    (title, author, author),
                ).fetchone()

            if existing:
                if existing["status"] == "dismissed" and not revive_dismissed:
                    return self._row_to_watchlist_item(existing), False
                next_status = existing["status"]
                if existing["status"] == "dismissed" and revive_dismissed:
                    next_status = "watching"
                if data.get("status"):
                    next_status = str(data["status"])

                auto_dl = (
                    1 if data["auto_download"] else 0
                    if "auto_download" in data and data["auto_download"] is not None
                    else existing["auto_download"]
                )
                conn.execute(
                    """
                    UPDATE watchlist_items SET
                        title = COALESCE(NULLIF(?, ''), title),
                        author = COALESCE(NULLIF(?, ''), author),
                        isbn = COALESCE(NULLIF(?, ''), isbn),
                        cover_url = COALESCE(NULLIF(?, ''), cover_url),
                        release_date = COALESCE(NULLIF(?, ''), release_date),
                        published_year = COALESCE(?, published_year),
                        series_name = COALESCE(NULLIF(?, ''), series_name),
                        series_position = COALESCE(?, series_position),
                        series_id = COALESCE(?, series_id),
                        monitored_series_id = COALESCE(?, monitored_series_id),
                        notes = COALESCE(NULLIF(?, ''), notes),
                        auto_download = ?,
                        status = ?,
                        book_id = COALESCE(?, book_id),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        title,
                        author,
                        (data.get("isbn") or "").strip(),
                        (data.get("cover_url") or "").strip(),
                        (data.get("release_date") or "").strip(),
                        data.get("published_year"),
                        (data.get("series_name") or "").strip(),
                        data.get("series_position"),
                        data.get("series_id"),
                        data.get("monitored_series_id"),
                        (data.get("notes") or "").strip(),
                        auto_dl,
                        next_status,
                        data.get("book_id"),
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM watchlist_items WHERE id = ?", (existing["id"],)
                ).fetchone()
                return self._row_to_watchlist_item(row), False

            cur = conn.execute(
                """
                INSERT INTO watchlist_items (
                    norm_key, title, author, isbn, cover_url,
                    release_date, published_year, series_name, series_position,
                    series_id, monitored_series_id, notes, auto_download,
                    status, book_id, last_checked_at, last_check_note,
                    downloaded_at, downloaded_source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?, ?, ?, ?)
                """,
                (
                    norm_key,
                    title,
                    author,
                    (data.get("isbn") or "").strip(),
                    (data.get("cover_url") or "").strip(),
                    (data.get("release_date") or "").strip(),
                    data.get("published_year"),
                    (data.get("series_name") or "").strip(),
                    data.get("series_position"),
                    data.get("series_id"),
                    data.get("monitored_series_id"),
                    (data.get("notes") or "").strip(),
                    1 if data.get("auto_download", True) else 0,
                    data.get("status") or "watching",
                    data.get("book_id"),
                    (data.get("last_check_note") or "").strip(),
                    (data.get("downloaded_at") or "").strip(),
                    (data.get("downloaded_source") or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM watchlist_items WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_watchlist_item(row), True

    def list_watchlist_items(self, include_dismissed: bool = False) -> list[dict[str, Any]]:
        query = "SELECT * FROM watchlist_items"
        if not include_dismissed:
            query += " WHERE status != 'dismissed'"
        query += (
            " ORDER BY CASE status WHEN 'watching' THEN 0 WHEN 'paused' THEN 1 "
            "WHEN 'downloaded' THEN 2 ELSE 3 END, "
            "CASE WHEN release_date = '' THEN 1 ELSE 0 END, "
            "release_date ASC, created_at DESC"
        )
        with self.connect() as conn:
            rows = conn.execute(query).fetchall()
            return [self._row_to_watchlist_item(r) for r in rows]

    def get_watchlist_item(self, item_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM watchlist_items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_watchlist_item(row) if row else None

    def find_watchlist_item_by_title_author(
        self, title: str, author: str = ""
    ) -> dict[str, Any] | None:
        nk = normalize_key(title, author)
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM watchlist_items WHERE norm_key = ? AND status != 'dismissed'",
                (nk,),
            ).fetchone()
            if row:
                return self._row_to_watchlist_item(row)
            if title.strip():
                row = conn.execute(
                    "SELECT * FROM watchlist_items WHERE LOWER(TRIM(title)) = LOWER(TRIM(?)) AND status != 'dismissed' LIMIT 1",
                    (title,),
                ).fetchone()
                if row:
                    return self._row_to_watchlist_item(row)
            return None

    def update_watchlist_item(
        self, item_id: int, patch: dict[str, Any]
    ) -> dict[str, Any] | None:
        fields: list[str] = []
        params: list[Any] = []
        for col in (
            "title",
            "author",
            "isbn",
            "cover_url",
            "release_date",
            "series_name",
            "notes",
            "status",
            "last_checked_at",
            "last_check_note",
            "downloaded_at",
            "downloaded_source",
        ):
            if col in patch and patch[col] is not None:
                fields.append(f"{col} = ?")
                params.append(str(patch[col]).strip())
        for icol in ("published_year", "series_id", "monitored_series_id", "book_id"):
            if icol in patch:
                fields.append(f"{icol} = ?")
                params.append(int(patch[icol]) if patch[icol] is not None else None)
        if "series_position" in patch:
            pos = patch["series_position"]
            fields.append("series_position = ?")
            params.append(float(pos) if pos is not None and float(pos) > 0 else None)
        if "auto_download" in patch and patch["auto_download"] is not None:
            fields.append("auto_download = ?")
            params.append(1 if patch["auto_download"] else 0)
        if not fields:
            return self.get_watchlist_item(item_id)
        fields.append("updated_at = ?")
        params.append(_now_iso())
        params.append(item_id)
        with self.connect() as conn:
            cur = conn.execute(
                f"UPDATE watchlist_items SET {', '.join(fields)} WHERE id = ?",
                params,
            )
            if cur.rowcount == 0:
                return None
            row = conn.execute(
                "SELECT * FROM watchlist_items WHERE id = ?", (item_id,)
            ).fetchone()
            return self._row_to_watchlist_item(row) if row else None

    def delete_watchlist_item(self, item_id: int, *, soft_if_monitored: bool = True) -> bool:
        """Delete a watched book; soft-dismiss active series-tracked items so scans don't re-add them."""
        now = _now_iso()
        with self.connect() as conn:
            row = conn.execute(
                "SELECT id, monitored_series_id, status FROM watchlist_items WHERE id = ?",
                (item_id,),
            ).fetchone()
            if not row:
                return False
            if soft_if_monitored and row["monitored_series_id"] is not None and row["status"] in ("watching", "paused"):
                conn.execute(
                    "UPDATE watchlist_items SET status = 'dismissed', updated_at = ? WHERE id = ?",
                    (now, item_id),
                )
                return True
            cur = conn.execute("DELETE FROM watchlist_items WHERE id = ?", (item_id,))
            return cur.rowcount > 0

    def reconcile_watchlist_with_library(self) -> int:
        """Mark active watched items as downloaded if their book already has a saved EPUB in the library."""
        now = _now_iso()
        with self.connect() as conn:
            books = conn.execute(
                "SELECT id, title, author, norm_key, epub_path, epub_saved_at FROM books"
            ).fetchall()
            by_id = {b["id"]: b for b in books}
            by_key = {b["norm_key"]: b for b in books}
            by_title: dict[str, sqlite3.Row] = {}
            for b in books:
                nt = re.sub(r"[^a-z0-9]+", " ", (b["title"] or "").lower()).strip()
                if nt and nt not in by_title:
                    by_title[nt] = b

            items = conn.execute(
                "SELECT * FROM watchlist_items WHERE status IN ('watching', 'paused')"
            ).fetchall()
            updated = 0
            for item in items:
                matched = by_id.get(item["book_id"]) if item["book_id"] else None
                if not matched:
                    matched = by_key.get(item["norm_key"])
                if not matched:
                    nt = re.sub(r"[^a-z0-9]+", " ", (item["title"] or "").lower()).strip()
                    cand = by_title.get(nt) if nt else None
                    if cand:
                        # Only accept title-only match if author is blank or shares at least one token
                        ia = set(re.findall(r"[a-z]+", (item["author"] or "").lower()))
                        ca = set(re.findall(r"[a-z]+", (cand["author"] or "").lower()))
                        if not ia or not ca or (ia & ca):
                            matched = cand
                if not matched:
                    continue
                if (matched["epub_path"] or "").strip():
                    conn.execute(
                        """
                        UPDATE watchlist_items SET
                            status = 'downloaded',
                            book_id = ?,
                            downloaded_at = CASE WHEN downloaded_at = '' THEN ? ELSE downloaded_at END,
                            last_check_note = CASE WHEN last_check_note = '' THEN 'Already in library with EPUB' ELSE last_check_note END,
                            updated_at = ?
                        WHERE id = ?
                        """,
                        (matched["id"], matched["epub_saved_at"] or now, now, item["id"]),
                    )
                    updated += 1
                elif not item["book_id"]:
                    conn.execute(
                        "UPDATE watchlist_items SET book_id = ?, updated_at = ? WHERE id = ?",
                        (matched["id"], now, item["id"]),
                    )
            return updated

    # ---------- In-Browser EPUB Reader Progress & Highlights ----------

    @staticmethod
    def _row_to_reading_progress(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "book_id": int(row["book_id"]),
            "chapter_index": int(row["chapter_index"] or 0),
            "chapter_href": str(row["chapter_href"] or ""),
            "chapter_title": str(row["chapter_title"] or ""),
            "scroll_ratio": float(row["scroll_ratio"] or 0.0),
            "percent": float(row["percent"] or 0.0),
            "anchor": str(row["anchor"] or ""),
            "font_size": int(row["font_size"] or 18),
            "theme": str(row["theme"] or "inherit"),
            "reading_seconds": int(row["reading_seconds"] or 0),
            "updated_at": str(row["updated_at"] or ""),
        }

    def get_reading_progress(self, book_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM reading_progress WHERE book_id = ?",
                (int(book_id),),
            ).fetchone()
            return self._row_to_reading_progress(row) if row else None

    def list_reading_progress(self, limit: int = 200) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM reading_progress ORDER BY updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [self._row_to_reading_progress(r) for r in rows]

    def upsert_reading_progress(
        self,
        book_id: int,
        *,
        chapter_index: int = 0,
        chapter_href: str = "",
        chapter_title: str = "",
        scroll_ratio: float = 0.0,
        percent: float = 0.0,
        anchor: str = "",
        font_size: int | None = None,
        theme: str | None = None,
        add_reading_seconds: int = 0,
    ) -> dict[str, Any]:
        now = _now_iso()
        bid = int(book_id)
        clamped_scroll = max(0.0, min(1.0, float(scroll_ratio)))
        clamped_pct = max(0.0, min(100.0, float(percent)))
        add_sec = max(0, int(add_reading_seconds or 0))
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM reading_progress WHERE book_id = ?",
                (bid,),
            ).fetchone()
            eff_font = (
                max(12, min(32, int(font_size)))
                if font_size is not None
                else (int(existing["font_size"]) if existing else 18)
            )
            eff_theme = (
                str(theme).strip()
                if theme is not None and str(theme).strip()
                else (str(existing["theme"]) if existing else "inherit")
            )
            total_sec = (int(existing["reading_seconds"]) if existing else 0) + add_sec
            conn.execute(
                """
                INSERT INTO reading_progress (
                    book_id, chapter_index, chapter_href, chapter_title,
                    scroll_ratio, percent, anchor, font_size, theme,
                    reading_seconds, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(book_id) DO UPDATE SET
                    chapter_index = excluded.chapter_index,
                    chapter_href = excluded.chapter_href,
                    chapter_title = excluded.chapter_title,
                    scroll_ratio = excluded.scroll_ratio,
                    percent = excluded.percent,
                    anchor = excluded.anchor,
                    font_size = excluded.font_size,
                    theme = excluded.theme,
                    reading_seconds = excluded.reading_seconds,
                    updated_at = excluded.updated_at
                """,
                (
                    bid,
                    max(0, int(chapter_index)),
                    (chapter_href or "").strip(),
                    (chapter_title or "").strip(),
                    round(clamped_scroll, 4),
                    round(clamped_pct, 2),
                    (anchor or "").strip(),
                    eff_font,
                    eff_theme,
                    total_sec,
                    now,
                ),
            )
            # Sync books.progress_pct and move to-read -> currently-reading when reading begins
            pct_int = max(0, min(100, int(round(clamped_pct))))
            book_row = conn.execute(
                "SELECT shelf, date_started, progress_pct FROM books WHERE id = ?",
                (bid,),
            ).fetchone()
            if book_row:
                next_shelf = book_row["shelf"]
                next_started = book_row["date_started"] or ""
                if next_shelf == "to-read" and pct_int > 0:
                    next_shelf = "currently-reading"
                    if not next_started:
                        next_started = now[:10]
                elif next_shelf == "currently-reading" and not next_started and pct_int > 0:
                    next_started = now[:10]
                conn.execute(
                    """
                    UPDATE books
                    SET progress_pct = ?, shelf = ?, date_started = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (pct_int, next_shelf, next_started, now, bid),
                )
            row = conn.execute(
                "SELECT * FROM reading_progress WHERE book_id = ?",
                (bid,),
            ).fetchone()
            return self._row_to_reading_progress(row)

    @staticmethod
    def _row_to_reader_highlight(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "book_id": int(row["book_id"]),
            "book_title": str(row["book_title"] or ""),
            "book_author": str(row["book_author"] or ""),
            "chapter_index": int(row["chapter_index"] or 0),
            "chapter_title": str(row["chapter_title"] or ""),
            "quote": str(row["quote"] or ""),
            "note": str(row["note"] or ""),
            "color": str(row["color"] or "eucalyptus"),
            "mood_tags": _parse_str_list(row["mood_tags_json"]),
            "anchor": str(row["anchor"] or ""),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def create_reader_highlight(
        self,
        *,
        book_id: int,
        book_title: str,
        book_author: str = "",
        chapter_index: int = 0,
        chapter_title: str = "",
        quote: str,
        note: str = "",
        color: str = "eucalyptus",
        mood_tags: list[str] | None = None,
        anchor: str = "",
    ) -> dict[str, Any]:
        now = _now_iso()
        clean_quote = " ".join((quote or "").split()).strip()
        clean_tags = _parse_str_list(mood_tags or [])[:8]
        clean_color = color if color in ("eucalyptus", "amber", "rose", "ink") else "eucalyptus"
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO reader_highlights (
                    book_id, book_title, book_author, chapter_index, chapter_title,
                    quote, note, color, mood_tags_json, anchor, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(book_id),
                    (book_title or "").strip(),
                    (book_author or "").strip(),
                    max(0, int(chapter_index)),
                    (chapter_title or "").strip(),
                    clean_quote,
                    (note or "").strip(),
                    clean_color,
                    json.dumps(clean_tags, ensure_ascii=False),
                    (anchor or "").strip(),
                    now,
                    now,
                ),
            )
            hid = int(cur.lastrowid)
            row = conn.execute(
                "SELECT * FROM reader_highlights WHERE id = ?",
                (hid,),
            ).fetchone()
            return self._row_to_reader_highlight(row)

    def get_reader_highlight(self, highlight_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM reader_highlights WHERE id = ?",
                (int(highlight_id),),
            ).fetchone()
            return self._row_to_reader_highlight(row) if row else None

    def list_reader_highlights(
        self,
        *,
        book_id: int | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if book_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM reader_highlights
                    WHERE book_id = ?
                    ORDER BY chapter_index ASC, id ASC
                    LIMIT ?
                    """,
                    (int(book_id), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM reader_highlights
                    ORDER BY created_at DESC, id DESC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            return [self._row_to_reader_highlight(r) for r in rows]

    def update_reader_highlight(
        self,
        highlight_id: int,
        *,
        note: str | None = None,
        color: str | None = None,
        mood_tags: list[str] | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM reader_highlights WHERE id = ?",
                (int(highlight_id),),
            ).fetchone()
            if not existing:
                return None
            next_note = (note or "").strip() if note is not None else existing["note"]
            next_color = (
                color
                if color in ("eucalyptus", "amber", "rose", "ink")
                else existing["color"]
            )
            next_tags = (
                json.dumps(_parse_str_list(mood_tags)[:8], ensure_ascii=False)
                if mood_tags is not None
                else existing["mood_tags_json"]
            )
            conn.execute(
                """
                UPDATE reader_highlights
                SET note = ?, color = ?, mood_tags_json = ?, updated_at = ?
                WHERE id = ?
                """,
                (next_note, next_color, next_tags, now, int(highlight_id)),
            )
            row = conn.execute(
                "SELECT * FROM reader_highlights WHERE id = ?",
                (int(highlight_id),),
            ).fetchone()
            return self._row_to_reader_highlight(row) if row else None

    def delete_reader_highlight(self, highlight_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM reader_highlights WHERE id = ?",
                (int(highlight_id),),
            )
            return cur.rowcount > 0

    def count_reader_highlights(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) FROM reader_highlights").fetchone()
            return int(row[0]) if row else 0

    def reassign_reader_data(self, from_book_id: int, to_book_id: int) -> None:
        """Transfer reader highlights and reading progress when merging duplicate books."""
        src = int(from_book_id)
        dst = int(to_book_id)
        if src == dst:
            return
        with self.connect() as conn:
            conn.execute(
                "UPDATE reader_highlights SET book_id = ? WHERE book_id = ?",
                (dst, src),
            )
            src_prog = conn.execute(
                "SELECT * FROM reading_progress WHERE book_id = ?", (src,)
            ).fetchone()
            dst_prog = conn.execute(
                "SELECT * FROM reading_progress WHERE book_id = ?", (dst,)
            ).fetchone()
            if src_prog:
                if not dst_prog or float(src_prog["percent"] or 0.0) > float(
                    dst_prog["percent"] or 0.0
                ):
                    conn.execute(
                        "DELETE FROM reading_progress WHERE book_id = ?", (dst,)
                    )
                    conn.execute(
                        "UPDATE reading_progress SET book_id = ? WHERE book_id = ?",
                        (dst, src),
                    )
                else:
                    conn.execute(
                        "DELETE FROM reading_progress WHERE book_id = ?", (src,)
                    )

    # ---------- EPUB Quality History (Central DB) ----------

    def record_epub_quality_history(
        self,
        *,
        user_id: int,
        book_id: int,
        book_title: str = "",
        epub_path: str = "",
        score: int,
        status: str = "ok",
        event_type: str = "scan",
        issues: list[str] | None = None,
        recorded_at: str = "",
    ) -> dict[str, Any]:
        ts = (recorded_at or "").strip() or _now_iso()
        clean_event = (event_type or "scan").strip().lower()
        if clean_event not in ("download", "scan", "repair", "regrab"):
            clean_event = "scan"
        clean_status = status if status in ("ok", "warning", "poor") else "ok"
        clean_score = max(0, min(100, int(score)))
        with self.connect() as conn:
            # Avoid spamming identical back-to-back scan entries for the same book/score
            if clean_event == "scan":
                latest = conn.execute(
                    """
                    SELECT id, score, status, event_type, recorded_at
                    FROM epub_quality_history
                    WHERE user_id = ? AND book_id = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (int(user_id), int(book_id)),
                ).fetchone()
                if (
                    latest
                    and int(latest["score"]) == clean_score
                    and str(latest["status"]) == clean_status
                    and str(latest["event_type"]) == "scan"
                    and str(latest["recorded_at"] or "")[:10] == ts[:10]
                ):
                    return {
                        "id": int(latest["id"]),
                        "user_id": int(user_id),
                        "book_id": int(book_id),
                        "book_title": book_title,
                        "epub_path": epub_path,
                        "score": clean_score,
                        "status": clean_status,
                        "event_type": clean_event,
                        "issues": _parse_str_list(issues or []),
                        "recorded_at": str(latest["recorded_at"]),
                    }
            cur = conn.execute(
                """
                INSERT INTO epub_quality_history (
                    user_id, book_id, book_title, epub_path,
                    score, status, event_type, issues_json, recorded_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id),
                    int(book_id),
                    (book_title or "").strip(),
                    (epub_path or "").strip(),
                    clean_score,
                    clean_status,
                    clean_event,
                    json.dumps(_parse_str_list(issues or [])[:5], ensure_ascii=False),
                    ts,
                ),
            )
            return {
                "id": int(cur.lastrowid),
                "user_id": int(user_id),
                "book_id": int(book_id),
                "book_title": (book_title or "").strip(),
                "epub_path": (epub_path or "").strip(),
                "score": clean_score,
                "status": clean_status,
                "event_type": clean_event,
                "issues": _parse_str_list(issues or [])[:5],
                "recorded_at": ts,
            }

    def list_epub_quality_history(
        self,
        *,
        user_id: int | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if user_id is not None:
                rows = conn.execute(
                    """
                    SELECT * FROM epub_quality_history
                    WHERE user_id = ?
                    ORDER BY recorded_at ASC, id ASC
                    LIMIT ?
                    """,
                    (int(user_id), int(limit)),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT * FROM epub_quality_history
                    ORDER BY recorded_at ASC, id ASC
                    LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "user_id": int(r["user_id"]),
                    "book_id": int(r["book_id"]),
                    "book_title": str(r["book_title"] or ""),
                    "epub_path": str(r["epub_path"] or ""),
                    "score": int(r["score"]),
                    "status": str(r["status"] or "ok"),
                    "event_type": str(r["event_type"] or "scan"),
                    "issues": _parse_str_list(r["issues_json"]),
                    "recorded_at": str(r["recorded_at"] or ""),
                }
                for r in rows
            ]

    # ---------- Removed Non-English Titles (Central DB) ----------

    @staticmethod
    def _row_to_removed_non_english(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "user_id": int(row["user_id"]),
            "book_id": int(row["book_id"]) if row["book_id"] is not None else None,
            "title": str(row["title"] or ""),
            "author": str(row["author"] or ""),
            "isbn": str(row["isbn"] or ""),
            "detected_language": str(row["detected_language"] or ""),
            "original_filename": str(row["original_filename"] or ""),
            "reason": str(row["reason"] or ""),
            "status": str(row["status"] or "pending"),
            "regrabbed_book_id": (
                int(row["regrabbed_book_id"])
                if row["regrabbed_book_id"] is not None
                else None
            ),
            "regrabbed_source": str(row["regrabbed_source"] or ""),
            "regrabbed_at": str(row["regrabbed_at"] or ""),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    def upsert_removed_non_english(
        self,
        *,
        user_id: int = 1,
        book_id: int | None = None,
        title: str,
        author: str = "",
        isbn: str = "",
        detected_language: str = "",
        original_filename: str = "",
        reason: str = "",
        revive_if_dismissed: bool = False,
    ) -> dict[str, Any]:
        clean_title = (title or "").strip()
        clean_author = (author or "").strip()
        nkey = normalize_key(clean_title, clean_author)
        now = _now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                """
                SELECT * FROM removed_non_english_titles
                WHERE user_id = ? AND norm_key = ?
                """,
                (int(user_id), nkey),
            ).fetchone()
            if existing:
                next_status = str(existing["status"] or "pending")
                if revive_if_dismissed and next_status == "dismissed":
                    next_status = "pending"
                elif next_status == "regrabbed" and revive_if_dismissed:
                    next_status = "pending"
                conn.execute(
                    """
                    UPDATE removed_non_english_titles SET
                        book_id = COALESCE(?, book_id),
                        isbn = CASE WHEN ? != '' THEN ? ELSE isbn END,
                        detected_language = CASE WHEN ? != '' THEN ? ELSE detected_language END,
                        original_filename = CASE WHEN ? != '' THEN ? ELSE original_filename END,
                        reason = CASE WHEN ? != '' THEN ? ELSE reason END,
                        status = ?,
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        book_id,
                        (isbn or "").strip(),
                        (isbn or "").strip(),
                        (detected_language or "").strip(),
                        (detected_language or "").strip(),
                        (original_filename or "").strip(),
                        (original_filename or "").strip(),
                        (reason or "").strip(),
                        (reason or "").strip(),
                        next_status,
                        now,
                        existing["id"],
                    ),
                )
                row = conn.execute(
                    "SELECT * FROM removed_non_english_titles WHERE id = ?",
                    (existing["id"],),
                ).fetchone()
                return self._row_to_removed_non_english(row)

            cur = conn.execute(
                """
                INSERT INTO removed_non_english_titles (
                    user_id, book_id, norm_key, title, author, isbn,
                    detected_language, original_filename, reason, status,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                """,
                (
                    int(user_id),
                    book_id,
                    nkey,
                    clean_title,
                    clean_author,
                    (isbn or "").strip(),
                    (detected_language or "").strip(),
                    (original_filename or "").strip(),
                    (reason or "").strip(),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM removed_non_english_titles WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
            return self._row_to_removed_non_english(row)

    def get_removed_non_english(self, item_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM removed_non_english_titles WHERE id = ?",
                (int(item_id),),
            ).fetchone()
            return self._row_to_removed_non_english(row) if row else None

    def list_removed_non_english(
        self,
        *,
        user_id: int | None = None,
        include_dismissed: bool = False,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if user_id is not None:
            clauses.append("user_id = ?")
            params.append(int(user_id))
        if not include_dismissed:
            clauses.append("status != 'dismissed'")
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM removed_non_english_titles
                {where}
                ORDER BY
                    CASE status WHEN 'pending' THEN 0 WHEN 'regrabbed' THEN 1 ELSE 2 END,
                    updated_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
            return [self._row_to_removed_non_english(r) for r in rows]

    def update_removed_non_english(
        self,
        item_id: int,
        *,
        status: str | None = None,
        regrabbed_book_id: int | None = None,
        regrabbed_source: str | None = None,
        regrabbed_at: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM removed_non_english_titles WHERE id = ?",
                (int(item_id),),
            ).fetchone()
            if not existing:
                return None
            conn.execute(
                """
                UPDATE removed_non_english_titles SET
                    status = ?,
                    regrabbed_book_id = ?,
                    regrabbed_source = ?,
                    regrabbed_at = ?,
                    reason = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    status if status is not None else existing["status"],
                    (
                        regrabbed_book_id
                        if regrabbed_book_id is not None
                        else existing["regrabbed_book_id"]
                    ),
                    (
                        regrabbed_source
                        if regrabbed_source is not None
                        else existing["regrabbed_source"]
                    ),
                    (
                        regrabbed_at
                        if regrabbed_at is not None
                        else existing["regrabbed_at"]
                    ),
                    reason if reason is not None else existing["reason"],
                    now,
                    int(item_id),
                ),
            )
            row = conn.execute(
                "SELECT * FROM removed_non_english_titles WHERE id = ?",
                (int(item_id),),
            ).fetchone()
            return self._row_to_removed_non_english(row) if row else None

    # ---------- Shared Household Buddy Reads (Central DB) ----------

    @staticmethod
    def _row_to_buddy_read(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "norm_key": str(row["norm_key"] or ""),
            "title": str(row["title"] or ""),
            "author": str(row["author"] or ""),
            "isbn": str(row["isbn"] or ""),
            "cover_url": str(row["cover_url"] or ""),
            "series_name": str(row["series_name"] or ""),
            "series_position": row["series_position"],
            "status": str(row["status"] or "active"),
            "target_date": str(row["target_date"] or ""),
            "created_by_user_id": int(row["created_by_user_id"] or 1),
            "created_at": str(row["created_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    @staticmethod
    def _row_to_buddy_member(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "buddy_read_id": int(row["buddy_read_id"]),
            "user_id": int(row["user_id"]),
            "book_id": int(row["book_id"]) if row["book_id"] is not None else None,
            "status": str(row["status"] or "joined"),
            "progress_pct": int(row["progress_pct"] or 0),
            "current_chapter": str(row["current_chapter"] or ""),
            "joined_at": str(row["joined_at"] or ""),
            "updated_at": str(row["updated_at"] or ""),
        }

    @staticmethod
    def _row_to_buddy_note(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "buddy_read_id": int(row["buddy_read_id"]),
            "user_id": int(row["user_id"]),
            "progress_pct": int(row["progress_pct"] or 0),
            "chapter_label": str(row["chapter_label"] or ""),
            "note": str(row["note"] or ""),
            "quote": str(row["quote"] or ""),
            "created_at": str(row["created_at"] or ""),
        }

    def create_buddy_read(
        self,
        *,
        title: str,
        author: str = "",
        isbn: str = "",
        cover_url: str = "",
        series_name: str = "",
        series_position: float | None = None,
        target_date: str = "",
        created_by_user_id: int = 1,
    ) -> dict[str, Any]:
        now = _now_iso()
        clean_title = (title or "").strip()
        clean_author = (author or "").strip()
        nkey = normalize_key(clean_title, clean_author)
        with self.connect() as conn:
            # Reuse an active buddy read for the exact same book if one already exists
            existing = conn.execute(
                """
                SELECT * FROM buddy_reads
                WHERE norm_key = ? AND status = 'active'
                ORDER BY id DESC LIMIT 1
                """,
                (nkey,),
            ).fetchone()
            if existing:
                if target_date and not (existing["target_date"] or "").strip():
                    conn.execute(
                        "UPDATE buddy_reads SET target_date = ?, updated_at = ? WHERE id = ?",
                        (target_date.strip(), now, existing["id"]),
                    )
                    existing = conn.execute(
                        "SELECT * FROM buddy_reads WHERE id = ?", (existing["id"],)
                    ).fetchone()
                return self._row_to_buddy_read(existing)

            cur = conn.execute(
                """
                INSERT INTO buddy_reads (
                    norm_key, title, author, isbn, cover_url,
                    series_name, series_position, status, target_date,
                    created_by_user_id, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)
                """,
                (
                    nkey,
                    clean_title,
                    clean_author,
                    (isbn or "").strip(),
                    (cover_url or "").strip(),
                    (series_name or "").strip(),
                    series_position,
                    (target_date or "").strip(),
                    int(created_by_user_id),
                    now,
                    now,
                ),
            )
            row = conn.execute(
                "SELECT * FROM buddy_reads WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_buddy_read(row)

    def get_buddy_read(self, buddy_read_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM buddy_reads WHERE id = ?",
                (int(buddy_read_id),),
            ).fetchone()
            return self._row_to_buddy_read(row) if row else None

    def list_buddy_reads(
        self,
        *,
        include_archived: bool = False,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        where = "" if include_archived else "WHERE status != 'archived'"
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT * FROM buddy_reads
                {where}
                ORDER BY
                    CASE status WHEN 'active' THEN 0 WHEN 'completed' THEN 1 ELSE 2 END,
                    updated_at DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
            return [self._row_to_buddy_read(r) for r in rows]

    def update_buddy_read(
        self,
        buddy_read_id: int,
        *,
        status: str | None = None,
        target_date: str | None = None,
    ) -> dict[str, Any] | None:
        now = _now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM buddy_reads WHERE id = ?", (int(buddy_read_id),)
            ).fetchone()
            if not existing:
                return None
            next_status = (
                status
                if status in ("active", "completed", "archived")
                else existing["status"]
            )
            next_target = (
                target_date.strip()
                if target_date is not None
                else existing["target_date"]
            )
            conn.execute(
                "UPDATE buddy_reads SET status = ?, target_date = ?, updated_at = ? WHERE id = ?",
                (next_status, next_target, now, int(buddy_read_id)),
            )
            row = conn.execute(
                "SELECT * FROM buddy_reads WHERE id = ?", (int(buddy_read_id),)
            ).fetchone()
            return self._row_to_buddy_read(row) if row else None

    def upsert_buddy_read_member(
        self,
        buddy_read_id: int,
        user_id: int,
        *,
        book_id: int | None = None,
        status: str = "joined",
        progress_pct: int | None = None,
        current_chapter: str | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        bid = int(buddy_read_id)
        uid = int(user_id)
        clean_status = status if status in ("invited", "joined", "finished") else "joined"
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT * FROM buddy_read_members WHERE buddy_read_id = ? AND user_id = ?",
                (bid, uid),
            ).fetchone()
            eff_book = book_id if book_id is not None else (existing["book_id"] if existing else None)
            eff_pct = (
                max(0, min(100, int(progress_pct)))
                if progress_pct is not None
                else (int(existing["progress_pct"]) if existing else 0)
            )
            eff_chapter = (
                (current_chapter or "").strip()
                if current_chapter is not None
                else (str(existing["current_chapter"] or "") if existing else "")
            )
            if eff_pct >= 100 and clean_status == "joined":
                clean_status = "finished"
            if existing:
                conn.execute(
                    """
                    UPDATE buddy_read_members
                    SET book_id = ?, status = ?, progress_pct = ?, current_chapter = ?, updated_at = ?
                    WHERE buddy_read_id = ? AND user_id = ?
                    """,
                    (eff_book, clean_status, eff_pct, eff_chapter, now, bid, uid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO buddy_read_members (
                        buddy_read_id, user_id, book_id, status,
                        progress_pct, current_chapter, joined_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (bid, uid, eff_book, clean_status, eff_pct, eff_chapter, now, now),
                )
            conn.execute(
                "UPDATE buddy_reads SET updated_at = ? WHERE id = ?",
                (now, bid),
            )
            row = conn.execute(
                "SELECT * FROM buddy_read_members WHERE buddy_read_id = ? AND user_id = ?",
                (bid, uid),
            ).fetchone()
            return self._row_to_buddy_member(row)

    def list_buddy_read_members(self, buddy_read_id: int) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM buddy_read_members
                WHERE buddy_read_id = ?
                ORDER BY joined_at ASC
                """,
                (int(buddy_read_id),),
            ).fetchall()
            return [self._row_to_buddy_member(r) for r in rows]

    def sync_buddy_read_member_progress(
        self,
        *,
        user_id: int,
        book_id: int | None = None,
        title: str = "",
        author: str = "",
        progress_pct: int,
        current_chapter: str | None = None,
        finished: bool = False,
    ) -> int:
        """Keep active household buddy-read progress aligned with a reader's book progress."""
        now = _now_iso()
        pct = max(0, min(100, int(progress_pct)))
        nkey = normalize_key(title, author) if title else ""
        updated = 0
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT m.buddy_read_id, m.status, m.current_chapter, b.norm_key
                FROM buddy_read_members m
                JOIN buddy_reads b ON b.id = m.buddy_read_id
                WHERE m.user_id = ? AND b.status = 'active'
                  AND (
                    (? IS NOT NULL AND m.book_id = ?)
                    OR (? != '' AND b.norm_key = ?)
                  )
                """,
                (int(user_id), book_id, book_id, nkey, nkey),
            ).fetchall()
            for r in rows:
                next_status = "finished" if (finished or pct >= 100) else (
                    "joined" if r["status"] == "invited" and pct > 0 else r["status"]
                )
                next_ch = (
                    (current_chapter or "").strip()
                    if current_chapter is not None
                    else str(r["current_chapter"] or "")
                )
                conn.execute(
                    """
                    UPDATE buddy_read_members
                    SET progress_pct = ?, current_chapter = ?, status = ?,
                        book_id = COALESCE(book_id, ?), updated_at = ?
                    WHERE buddy_read_id = ? AND user_id = ?
                    """,
                    (pct, next_ch, next_status, book_id, now, r["buddy_read_id"], int(user_id)),
                )
                conn.execute(
                    "UPDATE buddy_reads SET updated_at = ? WHERE id = ?",
                    (now, r["buddy_read_id"]),
                )
                updated += 1
        return updated

    def create_buddy_read_note(
        self,
        *,
        buddy_read_id: int,
        user_id: int,
        progress_pct: int = 0,
        chapter_label: str = "",
        note: str,
        quote: str = "",
    ) -> dict[str, Any]:
        now = _now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO buddy_read_notes (
                    buddy_read_id, user_id, progress_pct, chapter_label,
                    note, quote, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(buddy_read_id),
                    int(user_id),
                    max(0, min(100, int(progress_pct))),
                    (chapter_label or "").strip(),
                    (note or "").strip(),
                    (quote or "").strip(),
                    now,
                ),
            )
            conn.execute(
                "UPDATE buddy_reads SET updated_at = ? WHERE id = ?",
                (now, int(buddy_read_id)),
            )
            row = conn.execute(
                "SELECT * FROM buddy_read_notes WHERE id = ?", (cur.lastrowid,)
            ).fetchone()
            return self._row_to_buddy_note(row)

    def list_buddy_read_notes(
        self, buddy_read_id: int, *, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM buddy_read_notes
                WHERE buddy_read_id = ?
                ORDER BY progress_pct ASC, created_at ASC, id ASC
                LIMIT ?
                """,
                (int(buddy_read_id), int(limit)),
            ).fetchall()
            return [self._row_to_buddy_note(r) for r in rows]

    def delete_buddy_read_note(self, note_id: int, *, user_id: int) -> bool:
        with self.connect() as conn:
            cur = conn.execute(
                "DELETE FROM buddy_read_notes WHERE id = ? AND user_id = ?",
                (int(note_id), int(user_id)),
            )
            return cur.rowcount > 0


USER_SCOPED_SETTING_KEYS = frozenset(
    {
        "reader_name",
        "gift_note",
        "gift_note_from",
        "christmas_greeting_enabled",
        "show_random_clipping",
        "share_favorites_with_friends",
        "share_name_on_favorites",
        "kindle_email",
        "amazon_domain",
        "borrowbox_url",
        "borrowbox_username",
        "borrowbox_pin",
        "indyreads_enabled",
        "indyreads_url",
    }
)

_USER_BOOL_SETTING_KEYS = frozenset(
    {
        "christmas_greeting_enabled",
        "show_random_clipping",
        "share_favorites_with_friends",
        "share_name_on_favorites",
        "indyreads_enabled",
    }
)


def _parse_bool_setting(raw: Any) -> bool:
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def get_effective_setting(db: Database, key: str) -> Any:
    """Return the effective setting for this reader's database.

    Reader-personal keys resolve from the reader DB first, then fall back to
    primary .env defaults (primary reader) or neutral per-reader defaults
    (secondary readers) so one reader never inherits another's personal data.
    Technical/global keys resolve from the central DB overrides and .env.
    """
    if key in USER_SCOPED_SETTING_KEYS:
        overrides = db.get_settings_overrides()
        if key in overrides and str(overrides[key]) != "":
            raw = overrides[key]
            if key in _USER_BOOL_SETTING_KEYS:
                return _parse_bool_setting(raw)
            return raw
        if db.is_primary:
            return getattr(settings, key, "")
        if key == "reader_name":
            user = db.central_db.get_user(db.user_id)
            return (user or {}).get("display_name") or ""
        if key in (
            "gift_note",
            "gift_note_from",
            "kindle_email",
            "borrowbox_url",
            "borrowbox_username",
            "borrowbox_pin",
        ):
            return ""
        if key in (
            "christmas_greeting_enabled",
            "show_random_clipping",
            "share_favorites_with_friends",
        ):
            return True
        if key in ("share_name_on_favorites", "indyreads_enabled"):
            return False
        if key == "amazon_domain":
            return "amazon.com"
        if key == "indyreads_url":
            return "https://indyreads.libraries.nsw.gov.au"
        return ""

    overrides = db.central_db.get_settings_overrides()
    if key in overrides and str(overrides[key]) != "":
        raw = overrides[key]
        default_val = getattr(settings, key, "")
        if isinstance(default_val, bool):
            return _parse_bool_setting(raw)
        if isinstance(default_val, int):
            try:
                return int(raw)
            except (TypeError, ValueError):
                return default_val
        return raw
    return getattr(settings, key, "")
