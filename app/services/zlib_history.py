"""Import Z-Library download history into FOIR through the zlib CLI.

`zlib history --json` lists what the account downloaded (title, authors, ISBN,
format, download date) and never touches a file again. This module turns those
pages into library books. The CLI owns the session, so no credential ever
reaches FOIR — the same arrangement as the `zlib_cli` book source.

A download is not a finished book, so the default shelf is To Be Read; the
import never downgrades a book that is already marked Read.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.db import Database, get_effective_setting, normalize_key
from app.models import ImportResult
from app.sources.zlib_cli import fetch_history_page, zlib_binary

# The CLI lists 50 downloads per page; 20 pages cover the most recent 1,000.
DEFAULT_MAX_PAGES = 20
MAX_PAGES_LIMIT = 50

SHELF_LABELS = {
    "read": "Read",
    "to-read": "To Be Read",
    "currently-reading": "Currently Reading",
    "dnf": "Did Not Finish",
    "dismissed": "Dismissed",
}

# Z-Library reports dates year-first (e.g. "2026-08-23"); anything else is
# left out rather than guessed, since a wrong date skews Year-in-Review.
_YEAR_FIRST_DATE_RE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})")
# The raw `isbn` field can list several editions in one string.
_ISBN_SEPARATOR_RE = re.compile(r"[,;|\n]")


def _clean_isbn(value: Any) -> str:
    return re.sub(r"[\s\-]", "", str(value or "")).upper()


def _valid_isbn10(value: str) -> bool:
    if not re.fullmatch(r"\d{9}[\dX]", value):
        return False
    total = sum(int(value[i]) * (10 - i) for i in range(9))
    return (total + (10 if value[9] == "X" else int(value[9]))) % 11 == 0


def _valid_isbn13(value: str) -> bool:
    if not re.fullmatch(r"\d{13}", value):
        return False
    return sum(int(ch) * (3 if i % 2 else 1) for i, ch in enumerate(value)) % 10 == 0


def _pick_isbn(item: dict[str, Any]) -> str:
    """The book's ISBN, or "" — the raw field can hold ASINs or several editions."""
    for key in ("isbn_13", "isbn_10"):
        candidate = _clean_isbn(item.get(key))
        if _valid_isbn13(candidate) or _valid_isbn10(candidate):
            return candidate
    for value in _ISBN_SEPARATOR_RE.split(str(item.get("isbn") or "")):
        candidate = _clean_isbn(value)
        if _valid_isbn13(candidate) or _valid_isbn10(candidate):
            return candidate
    return ""


def _normalize_date(raw: Any) -> str:
    """A Z-Library download date as YYYY-MM-DD, or "" when it is not readable."""
    match = _YEAR_FIRST_DATE_RE.match(str(raw or "").strip())
    if not match:
        return ""
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
    except ValueError:
        return ""


def _author(item: dict[str, Any]) -> str:
    authors = item.get("authors") or []
    names = dict.fromkeys(str(a).strip() for a in authors if str(a).strip())
    return ", ".join(names)[:120]


def _record(item: dict[str, Any]) -> dict[str, str]:
    return {
        "title": str(item.get("name") or "").strip(),
        "author": _author(item),
        "isbn": _pick_isbn(item),
        "date": _normalize_date(item.get("date")),
    }


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


async def sync_zlib_history(
    db: Database,
    *,
    shelf: str = "to-read",
    max_pages: int = DEFAULT_MAX_PAGES,
) -> ImportResult:
    """Import the account's Z-Library download history, newest pages first."""
    if shelf not in SHELF_LABELS:
        raise ValueError(f"Unknown shelf '{shelf}'.")
    if not get_effective_setting(db, "zlib_cli_enabled"):
        raise ValueError(
            "The zlib CLI is disabled. Turn Z-Library on in Settings, then retry."
        )
    binary = zlib_binary(db)
    if not binary:
        raise ValueError(
            "The zlib CLI was not found. Install it or set its path in Settings."
        )
    page_limit = max(1, min(int(max_pages), MAX_PAGES_LIMIT))

    total_seen = 0
    skipped = 0
    merged = 0
    total_pages = 0
    pages_read = 0
    records: dict[str, dict[str, str]] = {}

    for page in range(1, page_limit + 1):
        result = await fetch_history_page(binary, page)
        items = [i for i in (result.get("items") or []) if isinstance(i, dict)]
        pages_read = page
        total_seen += len(items)
        total_pages = max(total_pages, _as_int(result.get("total_pages")))

        for item in items:
            record = _record(item)
            if not record["title"]:
                skipped += 1
                continue
            key = str(item.get("id") or "").strip() or normalize_key(
                record["title"], record["author"]
            )
            first = records.get(key)
            if first is None:
                records[key] = record
                continue
            # The same book downloaded again: keep the first download's date.
            merged += 1
            if record["date"] and (not first["date"] or record["date"] < first["date"]):
                first["date"] = record["date"]

        if not items or (total_pages and page >= total_pages):
            break

    imported = updated = 0
    samples: list[str] = []
    for record in records.values():
        book, status = db.upsert_book(
            {
                "title": record["title"],
                "author": record["author"],
                "isbn": record["isbn"],
                "shelf": shelf,
                # A download date is only a reading date when the shelf says so.
                "date_read": record["date"] if shelf == "read" else "",
                "source_origin": "zlib",
            }
        )
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(
                f"{book['title']} — {book['author']}" if book["author"] else book["title"]
            )

    notes = [f"Imported as {SHELF_LABELS[shelf]}."]
    if shelf == "read":
        notes.append("Read dates are the Z-Library download dates.")
    if merged:
        notes.append(f"{merged} repeat download(s) of a book already listed were merged.")
    if total_pages > pages_read:
        notes.append(
            f"Only the {pages_read} most recent of {total_pages} history pages were "
            "imported; raise max_pages to reach the rest."
        )

    return ImportResult(
        source="zlib",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=total_seen,
        sample_titles=samples,
        notes=notes,
    )
