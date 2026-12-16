"""Privacy-first friend-circle 5-star discovery signals.

Only books a reader rated 4.5+ on their ``read`` shelf are ever shared, and
only when their per-reader ``share_favorites_with_friends`` toggle is on.
Names are anonymous unless the reader explicitly enables
``share_name_on_favorites``.
"""

from __future__ import annotations

import re
from typing import Any

from app.db import Database, get_effective_setting, normalize_key
from app.services.ebook_library import saved_epub_path

FRIEND_LOVE_MIN_RATING = 4.5


def _isbn_key(isbn: str) -> str:
    return re.sub(r"[^0-9Xx]", "", isbn or "").upper()


def _merge_list(existing: list[str], incoming: Any) -> list[str]:
    merged = list(existing)
    for item in incoming or []:
        clean = str(item or "").strip()
        if clean and clean not in merged:
            merged.append(clean)
    return merged


def format_friend_badge(friend_count: int, named_friends: list[str]) -> str:
    """Build a natural-language friend-love badge.

    Anonymous unless friends explicitly opted into name sharing.
    """
    try:
        count = int(friend_count or 0)
    except (TypeError, ValueError):
        count = 0
    if count <= 0:
        return ""

    names: list[str] = []
    for raw in named_friends or []:
        clean = str(raw or "").strip()
        if clean and clean not in names:
            names.append(clean)

    if not names:
        return "Loved by 1 friend" if count == 1 else f"Loved by {count} friends"

    anon = max(0, count - len(names))
    if anon == 0:
        if len(names) == 1:
            return f"Loved by {names[0]}"
        if len(names) == 2:
            return f"Loved by {names[0]} & {names[1]}"
        return f"Loved by {names[0]}, {names[1]} & {len(names) - 2} more"

    if len(names) == 1:
        unit = "friend" if anon == 1 else "friends"
        return f"Loved by {names[0]} & {anon} {unit}"
    return f"Loved by {names[0]}, {names[1]} & {anon + len(names) - 2} more"


def _has_shared_epub(
    central_db: Database, *, title: str, author: str, isbn: str
) -> bool:
    try:
        shared = central_db.find_shared_epub(
            title=title, author=author, isbn=isbn
        )
    except Exception:
        shared = None
    if not shared:
        return False
    path = saved_epub_path(str(shared.get("rel_path") or ""))
    return bool(path and path.is_file())


def collect_friend_favorites(
    central_db: Database, *, exclude_user_id: int
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Aggregate 5-star read-shelf favorites across every other reader.

    Returns ``(by_norm_key, by_isbn)`` maps pointing at shared aggregated dicts.
    """
    # Imported lazily to avoid any import cycle with the users service.
    from app.services.users import list_all_user_dbs

    exclude_uid = int(exclude_user_id)
    by_norm: dict[str, dict[str, Any]] = {}
    by_isbn: dict[str, dict[str, Any]] = {}
    records: list[dict[str, Any]] = []

    for user, other_db in list_all_user_dbs(central_db):
        uid = int(user.get("id") or 0)
        if uid == exclude_uid:
            continue
        if not bool(get_effective_setting(other_db, "share_favorites_with_friends")):
            continue
        show_name = bool(get_effective_setting(other_db, "share_name_on_favorites"))
        display_name = str(
            get_effective_setting(other_db, "reader_name")
            or user.get("display_name")
            or ""
        ).strip()
        try:
            books = other_db.list_books(shelf="read", limit=5000)
        except Exception:
            continue

        for book in books:
            raw_rating = book.get("rating")
            if raw_rating is None:
                continue
            try:
                rating = float(raw_rating)
            except (TypeError, ValueError):
                continue
            if rating < FRIEND_LOVE_MIN_RATING:
                continue

            title = str(book.get("title") or "").strip()
            if not title:
                continue
            author = str(book.get("author") or "").strip()
            raw_isbn = str(book.get("isbn") or "").strip()
            norm = normalize_key(title, author)
            isbn_k = _isbn_key(raw_isbn)

            record = by_norm.get(norm)
            if record is None and isbn_k:
                record = by_isbn.get(isbn_k)
            if record is None:
                record = {
                    "title": "",
                    "author": "",
                    "isbn": "",
                    "cover_url": "",
                    "description": "",
                    "published_year": None,
                    "page_count": None,
                    "genres": [],
                    "tropes": [],
                    "series_name": "",
                    "series_position": None,
                    "series_total": None,
                    "_ratings": {},
                    "_named": {},
                    "_user_ids": set(),
                    "_norm_keys": set(),
                    "_isbn_keys": set(),
                    "_latest_loved_at": "",
                }
                records.append(record)

            record["_norm_keys"].add(norm)
            if isbn_k:
                record["_isbn_keys"].add(isbn_k)
            by_norm[norm] = record
            if isbn_k:
                by_isbn[isbn_k] = record

            # Merge richer metadata from every friend, preferring non-empty values.
            for field in ("title", "author", "isbn", "cover_url", "description", "series_name"):
                incoming = str(book.get(field) or "").strip()
                if not incoming:
                    continue
                current = str(record.get(field) or "").strip()
                if not current:
                    record[field] = incoming
                elif field == "description" and len(incoming) > len(current):
                    record[field] = incoming
            for field in ("published_year", "page_count", "series_position", "series_total"):
                if record.get(field) is None and book.get(field) is not None:
                    record[field] = book.get(field)
            record["genres"] = _merge_list(record["genres"], book.get("genres"))
            record["tropes"] = _merge_list(record["tropes"], book.get("tropes"))

            if uid not in record["_user_ids"]:
                record["_user_ids"].add(uid)
                record["_ratings"][uid] = rating
            elif rating > record["_ratings"].get(uid, 0.0):
                record["_ratings"][uid] = rating

            if show_name and display_name and uid not in record["_named"]:
                record["_named"][uid] = display_name

            loved_at = (
                str(book.get("date_read") or "").strip()
                or str(book.get("updated_at") or "").strip()
                or str(book.get("created_at") or "").strip()
            )
            if loved_at > str(record["_latest_loved_at"] or ""):
                record["_latest_loved_at"] = loved_at

    final_norm: dict[str, dict[str, Any]] = {}
    final_isbn: dict[str, dict[str, Any]] = {}
    for record in records:
        ratings = list(record["_ratings"].values())
        friend_count = len(record["_user_ids"])
        if friend_count <= 0:
            continue
        avg_rating = round(sum(ratings) / len(ratings), 2) if ratings else 5.0
        named_friends = [
            record["_named"][uid]
            for uid in sorted(record["_named"].keys())
            if record["_named"].get(uid)
        ]
        title = str(record["title"] or "").strip()
        author = str(record["author"] or "").strip()
        isbn = str(record["isbn"] or "").strip()
        clean = {
            "title": title,
            "author": author,
            "isbn": isbn,
            "cover_url": str(record["cover_url"] or "").strip(),
            "description": str(record["description"] or "").strip(),
            "published_year": record["published_year"],
            "page_count": record["page_count"],
            "genres": list(record["genres"]),
            "tropes": list(record["tropes"]),
            "series_name": str(record["series_name"] or "").strip(),
            "series_position": record["series_position"],
            "series_total": record["series_total"],
            "friend_count": friend_count,
            "avg_rating": avg_rating,
            "named_friends": named_friends,
            "friend_label": format_friend_badge(friend_count, named_friends),
            "has_epub": _has_shared_epub(
                central_db, title=title, author=author, isbn=isbn
            ),
            "latest_loved_at": str(record["_latest_loved_at"] or ""),
        }
        for norm in record["_norm_keys"]:
            final_norm[norm] = clean
        for isbn_k in record["_isbn_keys"]:
            final_isbn[isbn_k] = clean

    return final_norm, final_isbn


def lookup_friend_signal(
    by_norm: dict[str, dict[str, Any]],
    by_isbn: dict[str, dict[str, Any]],
    *,
    title: str,
    author: str = "",
    isbn: str = "",
) -> tuple[int, str]:
    """Return ``(friend_count, friend_label)`` for a matching friend favorite."""
    signal = by_norm.get(normalize_key(title, author))
    if signal is None:
        isbn_k = _isbn_key(isbn)
        if isbn_k:
            signal = by_isbn.get(isbn_k)
    if not signal:
        return 0, ""
    return int(signal.get("friend_count") or 0), str(signal.get("friend_label") or "")


def list_loved_by_friends(
    user_db: Database,
    *,
    limit: int = 40,
    include_read: bool = False,
) -> list[dict[str, Any]]:
    """List friend-circle 5-star favorites annotated with the reader's library state."""
    central = user_db.central_db
    exclude_uid = int(getattr(user_db, "user_id", 1) or 1)
    by_norm, by_isbn = collect_friend_favorites(central, exclude_user_id=exclude_uid)
    if not by_norm and not by_isbn:
        return []

    try:
        my_books = user_db.list_books(limit=10000)
    except Exception:
        my_books = []
    my_by_norm: dict[str, dict[str, Any]] = {}
    my_by_isbn: dict[str, dict[str, Any]] = {}
    for book in my_books:
        norm = normalize_key(
            str(book.get("title") or ""), str(book.get("author") or "")
        )
        if norm:
            my_by_norm.setdefault(norm, book)
        isbn_k = _isbn_key(str(book.get("isbn") or ""))
        if isbn_k:
            my_by_isbn.setdefault(isbn_k, book)

    hidden_shelves = {"read", "currently-reading", "dnf", "dismissed"}
    seen_ids: set[int] = set()
    entries: list[tuple[str, dict[str, Any]]] = []
    for signal in list(by_norm.values()) + list(by_isbn.values()):
        if id(signal) in seen_ids:
            continue
        seen_ids.add(id(signal))

        norm = normalize_key(signal["title"], signal["author"])
        mine = my_by_norm.get(norm)
        if mine is None:
            isbn_k = _isbn_key(str(signal.get("isbn") or ""))
            if isbn_k:
                mine = my_by_isbn.get(isbn_k)
        my_shelf = str(mine.get("shelf") or "") if mine else ""
        if not include_read and mine and my_shelf in hidden_shelves:
            continue

        item = {
            "title": signal["title"],
            "author": signal["author"],
            "isbn": signal["isbn"],
            "cover_url": signal["cover_url"],
            "description": signal["description"],
            "published_year": signal["published_year"],
            "page_count": signal["page_count"],
            "genres": list(signal["genres"]),
            "tropes": list(signal["tropes"]),
            "series_name": signal["series_name"],
            "series_position": signal["series_position"],
            "series_total": signal["series_total"],
            "friend_count": int(signal["friend_count"]),
            "avg_rating": float(signal["avg_rating"]),
            "friend_label": str(signal["friend_label"]),
            "has_epub": bool(signal["has_epub"]),
            "in_my_library": bool(mine),
            "my_book_id": int(mine["id"]) if mine else None,
            "my_shelf": my_shelf,
        }
        entries.append((str(signal.get("latest_loved_at") or ""), item))

    # Stable sort: recency first, then most-loved, highest rated, EPUB available.
    entries.sort(key=lambda pair: pair[0], reverse=True)
    items = [item for _, item in entries]
    items.sort(
        key=lambda item: (
            -item["friend_count"],
            -item["avg_rating"],
            -int(item["has_epub"]),
        )
    )
    return items[: max(0, int(limit))]
