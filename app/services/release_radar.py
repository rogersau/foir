"""Release Radar: notifies the reader of next-in-series installments and new releases by favorite authors."""

from __future__ import annotations

import asyncio
import logging
import re
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from typing import Any

import httpx

from app.db import Database, normalize_key
from app.services.hardcover import (
    _extract_author,
    _extract_isbn,
    _extract_year,
    _graphql,
    fetch_hardcover_series_books,
    get_hardcover_token,
    is_hardcover_configured,
    search_hardcover_books,
)

logger = logging.getLogger(__name__)

_JUNK_TITLE_RE = re.compile(
    r"\b(box\s*set|boxed\s*set|collection|omnibus|summary\s+of|study\s+guide|workbook|"
    r"trivia|coloring\s+book|companion\s+guide|books?\s+\d+\s*[-–]\s*\d+|"
    r"complete\s+series|trilogy\s+set|sampler|excerpt|preview)\b",
    re.IGNORECASE,
)

_RELEASE_CHECK_INTERVAL_HOURS = 24.0


def _norm_title(title: str) -> str:
    t = re.sub(r"\([^)]*\)", "", (title or "").lower())
    t = re.sub(r"\b(a|an|the)\b", " ", t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _is_junk_release(title: str) -> bool:
    if not title or len(title.strip()) < 2:
        return True
    return bool(_JUNK_TITLE_RE.search(title))


def _format_release_timing(release_date: str, published_year: int | None) -> str:
    today = date.today()
    rd = (release_date or "").strip()
    if rd:
        m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", rd)
        if m:
            try:
                parsed = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
                if parsed > today:
                    return f"Coming {parsed.strftime('%b %d, %Y')}"
                return f"Out {parsed.strftime('%b %Y')}"
            except ValueError:
                pass
    if published_year:
        if published_year > today.year:
            return f"Coming {published_year}"
        if published_year == today.year:
            return f"Out {published_year}"
        return f"Out ({published_year})"
    return "Out now"


def _library_lookup_sets(books: list[dict[str, Any]]) -> tuple[set[str], set[str], set[str]]:
    keys: set[str] = set()
    titles: set[str] = set()
    isbns: set[str] = set()
    for b in books:
        keys.add(normalize_key(b.get("title") or "", b.get("author") or ""))
        nt = _norm_title(b.get("title") or "")
        if nt:
            titles.add(nt)
        raw_isbn = re.sub(r"[^0-9Xx]", "", b.get("isbn") or "").upper()
        if raw_isbn:
            isbns.add(raw_isbn)
    return keys, titles, isbns


def _in_library(
    title: str,
    author: str,
    isbn: str,
    lib_keys: set[str],
    lib_titles: set[str],
    lib_isbns: set[str],
) -> bool:
    if normalize_key(title, author) in lib_keys:
        return True
    nt = _norm_title(title)
    if nt and nt in lib_titles:
        return True
    clean_isbn = re.sub(r"[^0-9Xx]", "", isbn or "").upper()
    if clean_isbn and clean_isbn in lib_isbns:
        return True
    return False


async def _fetch_hardcover_author_recent_books(
    token: str,
    author_name: str,
    min_year: int,
    *,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    """Query Hardcover GraphQL for recent & upcoming books by a specific author."""
    query = """
    query AuthorRecentBooks($name: String!, $minYear: Int!) {
      authors(where: { name: { _ilike: $name } }, limit: 2) {
        id
        name
        contributions(
          where: {
            book: {
              compilation: { _eq: false }
              release_year: { _gte: $minYear }
            }
          }
          order_by: { book: { release_date: desc_nulls_last } }
          limit: 12
        ) {
          book {
            id
            title
            release_date
            release_year
            pages
            users_count
            image { url }
            contributions { author { name } }
            editions(limit: 2) { isbn_13 isbn_10 }
          }
        }
      }
    }
    """
    try:
        data = await _graphql(
            token,
            query,
            variables={"name": author_name.strip(), "minYear": min_year},
            client=client,
        )
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for a in data.get("authors") or []:
        if not isinstance(a, dict):
            continue
        for contrib in a.get("contributions") or []:
            if not isinstance(contrib, dict):
                continue
            b = contrib.get("book")
            if not isinstance(b, dict) or not b.get("title"):
                continue
            bid = b.get("id")
            if isinstance(bid, int):
                if bid in seen_ids:
                    continue
                seen_ids.add(bid)
            img = b.get("image")
            cover_url = str(img.get("url") or "").strip() if isinstance(img, dict) else ""
            out.append(
                {
                    "title": str(b.get("title") or "").strip(),
                    "author": _extract_author(b) or author_name,
                    "isbn": _extract_isbn(b),
                    "cover_url": cover_url,
                    "release_date": str(b.get("release_date") or "").strip(),
                    "published_year": _extract_year(b.get("release_date"), b.get("release_year")),
                    "users_count": int(b.get("users_count") or 0),
                }
            )
    return out


async def _fetch_google_books_author_recent(
    author_name: str,
    min_year: int,
    *,
    client: httpx.AsyncClient,
) -> list[dict[str, Any]]:
    """Fallback: query Google Books for recent books by an author when Hardcover is not configured."""
    try:
        resp = await client.get(
            "https://www.googleapis.com/books/v1/volumes",
            params={
                "q": f'inauthor:"{author_name}"',
                "orderBy": "newest",
                "printType": "books",
                "langRestrict": "en",
                "maxResults": 10,
            },
            timeout=12.0,
        )
        if resp.status_code != 200:
            return []
        items = resp.json().get("items") or []
    except Exception:
        return []

    out: list[dict[str, Any]] = []
    author_lower = author_name.lower().strip()
    for item in items:
        vi = item.get("volumeInfo") or {}
        title = str(vi.get("title") or "").strip()
        authors = [str(a).strip() for a in (vi.get("authors") or []) if a]
        if not title or not authors:
            continue
        if not any(author_lower in a.lower() or a.lower() in author_lower for a in authors):
            continue
        pub_date = str(vi.get("publishedDate") or "").strip()
        pub_year = _extract_year(pub_date)
        if not pub_year or pub_year < min_year:
            continue
        isbn = ""
        for ident in vi.get("industryIdentifiers") or []:
            if ident.get("type") == "ISBN_13" and ident.get("identifier"):
                isbn = str(ident["identifier"]).strip()
                break
            if ident.get("type") == "ISBN_10" and ident.get("identifier") and not isbn:
                isbn = str(ident["identifier"]).strip()
        img = vi.get("imageLinks") or {}
        cover_url = str(img.get("thumbnail") or img.get("smallThumbnail") or "").replace("http://", "https://")
        out.append(
            {
                "title": title,
                "author": authors[0],
                "isbn": isbn,
                "cover_url": cover_url,
                "release_date": pub_date,
                "published_year": pub_year,
                "users_count": 0,
            }
        )
    return out


def _select_tracked_series(books: list[dict[str, Any]], max_series: int) -> list[dict[str, Any]]:
    """Group library books by series and prioritize active / recently read series."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in books:
        sname = (b.get("series_name") or "").strip()
        if not sname:
            continue
        if b.get("shelf") in ("dnf", "dismissed"):
            continue
        grouped[sname.lower()].append(b)

    series_items: list[dict[str, Any]] = []
    for key, blist in grouped.items():
        has_reading = any(b.get("shelf") == "currently-reading" for b in blist)
        has_read = any(b.get("shelf") == "read" for b in blist)
        if not (has_reading or has_read):
            continue
        display_name = blist[0]["series_name"].strip()
        series_id = next((b.get("series_id") for b in blist if b.get("series_id")), None)
        positions = [
            float(b["series_position"])
            for b in blist
            if b.get("series_position") is not None
        ]
        max_pos = max(positions) if positions else 0.0
        latest_update = max((b.get("updated_at") or "" for b in blist), default="")
        primary_author = next((b.get("author") for b in blist if b.get("author")), "")
        series_items.append(
            {
                "series_key": key,
                "series_name": display_name,
                "series_id": series_id,
                "author": primary_author,
                "max_pos": max_pos,
                "owned_positions": set(positions),
                "has_reading": has_reading,
                "latest_update": latest_update,
            }
        )

    series_items.sort(
        key=lambda s: (1 if s["has_reading"] else 0, s["latest_update"]),
        reverse=True,
    )
    return series_items[:max_series]


def _select_tracked_authors(db: Database, books: list[dict[str, Any]], max_authors: int) -> list[dict[str, Any]]:
    """Select favorite authors and authors the reader has read 2+ books by."""
    prefs_dict, _ = db.get_profile_prefs()
    explicit_favs = [
        str(a).strip()
        for a in (prefs_dict.get("favorite_authors") or [])
        if str(a).strip()
    ]
    explicit_lower = {a.lower(): a for a in explicit_favs}

    by_author: dict[str, list[dict[str, Any]]] = defaultdict(list)
    display_name: dict[str, str] = {}
    for b in books:
        if b.get("shelf") not in ("read", "currently-reading"):
            continue
        author = (b.get("author") or "").strip()
        if not author:
            continue
        # Primary author if comma-separated
        primary = author.split(",")[0].strip()
        if not primary:
            continue
        k = primary.lower()
        by_author[k].append(b)
        display_name.setdefault(k, primary)

    candidates: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for k, blist in by_author.items():
        ratings = [float(b["rating"]) for b in blist if b.get("rating") is not None]
        avg_rating = (sum(ratings) / len(ratings)) if ratings else None
        is_fav = k in explicit_lower
        if not is_fav:
            if len(blist) < 2:
                continue
            if avg_rating is not None and avg_rating < 3.5:
                continue
        seen_keys.add(k)
        candidates.append(
            {
                "author": explicit_lower.get(k, display_name[k]),
                "read_count": len(blist),
                "is_fav": is_fav,
                "avg_rating": avg_rating,
            }
        )

    for k, orig in explicit_lower.items():
        if k not in seen_keys:
            candidates.append(
                {
                    "author": orig,
                    "read_count": 0,
                    "is_fav": True,
                    "avg_rating": None,
                }
            )

    candidates.sort(
        key=lambda a: (1 if a["is_fav"] else 0, a["read_count"], a["avg_rating"] or 0.0),
        reverse=True,
    )
    return candidates[:max_authors]


async def check_release_radar(
    db: Database,
    *,
    max_series: int = 20,
    max_authors: int = 12,
) -> dict[str, Any]:
    """Scan active series and favorite authors for next installments and new releases."""
    db.reconcile_release_alerts_with_library()
    books = db.list_books(limit=5000)
    lib_keys, lib_titles, lib_isbns = _library_lookup_sets(books)

    hc_configured = is_hardcover_configured(db)
    hc_token = get_hardcover_token(db) if hc_configured else ""
    today = date.today()
    min_author_year = today.year - 1

    tracked_series = _select_tracked_series(books, max_series=max_series)
    tracked_authors = _select_tracked_authors(db, books, max_authors=max_authors)

    new_alerts = 0
    checked_series = 0
    checked_authors = 0

    async with httpx.AsyncClient(timeout=18.0) as client:
        # 1. Next-in-Series scan
        for s in tracked_series:
            checked_series += 1
            series_books: list[dict[str, Any]] = []

            cached = db.get_series_cache(s["series_key"]) or db.get_series_cache(s["series_name"])
            cache_fresh = False
            if cached and cached.get("updated_at"):
                try:
                    updated_dt = datetime.fromisoformat(cached["updated_at"])
                    if datetime.now(timezone.utc) - updated_dt < timedelta(days=7):
                        cache_fresh = True
                except ValueError:
                    pass

            if cache_fresh and cached and cached.get("books"):
                series_books = cached["books"]
            elif hc_configured:
                sid = s.get("series_id") or (cached.get("series_id") if cached else None)
                if not sid:
                    hits = await search_hardcover_books(
                        db, f'{s["series_name"]} {s["author"]}'.strip(), limit=5, client=client
                    )
                    for h in hits:
                        if h.get("series_id") and (h.get("series_name") or "").lower() == s["series_name"].lower():
                            sid = h["series_id"]
                            break
                    if not sid and hits:
                        sid = next((h.get("series_id") for h in hits if h.get("series_id")), None)
                if sid:
                    fetched = await fetch_hardcover_series_books(db, int(sid), client=client)
                    if fetched and fetched.get("books"):
                        series_books = fetched["books"]
                        db.upsert_series_cache(
                            s["series_key"],
                            s["series_name"],
                            fetched.get("books") or [],
                            series_id=fetched.get("series_id"),
                        )

            if not series_books:
                continue

            # Find unowned primary books after her highest position (or missing next book)
            max_pos = s["max_pos"]
            for entry in series_books:
                pos = entry.get("position")
                title = (entry.get("title") or "").strip()
                author = (entry.get("author") or s["author"] or "").strip()
                if not title or _is_junk_release(title) or pos is None:
                    continue
                try:
                    pos_f = float(pos)
                except (TypeError, ValueError):
                    continue
                # Only alert on integer main installments (or .5 novellas if > max_pos)
                if pos_f <= max_pos:
                    continue
                if pos_f != int(pos_f) and (pos_f - int(pos_f)) != 0.5:
                    continue
                if _in_library(title, author, "", lib_keys, lib_titles, lib_isbns):
                    continue

                pos_label = f"#{int(pos_f)}" if pos_f == int(pos_f) else f"#{pos_f}"
                timing = _format_release_timing(
                    entry.get("release_date") or "", entry.get("published_year")
                )
                trigger = f"Next in {s['series_name']} ({pos_label}) · {timing}"
                _, is_new = db.upsert_release_alert(
                    {
                        "alert_type": "series_next",
                        "title": title,
                        "author": author,
                        "cover_url": entry.get("cover_url") or "",
                        "release_date": entry.get("release_date") or "",
                        "published_year": entry.get("published_year"),
                        "series_name": s["series_name"],
                        "series_position": pos_f,
                        "trigger_label": trigger,
                    }
                )
                if is_new:
                    new_alerts += 1
                # Only notify about the immediate next 2 books per series so it stays tidy
                break

        # 2. Favorite / Frequently-Read Author scan
        for a in tracked_authors:
            checked_authors += 1
            author_name = a["author"]
            candidates: list[dict[str, Any]] = []
            if hc_configured and hc_token:
                candidates = await _fetch_hardcover_author_recent_books(
                    hc_token, author_name, min_author_year, client=client
                )
            if not candidates:
                candidates = await _fetch_google_books_author_recent(
                    author_name, min_author_year, client=client
                )

            added_for_author = 0
            for c in candidates:
                title = (c.get("title") or "").strip()
                if not title or _is_junk_release(title):
                    continue
                c_author = (c.get("author") or author_name).strip()
                if _in_library(title, c_author, c.get("isbn") or "", lib_keys, lib_titles, lib_isbns):
                    continue
                pub_year = c.get("published_year")
                if pub_year and pub_year < min_author_year:
                    continue

                timing = _format_release_timing(c.get("release_date") or "", pub_year)
                count_hint = (
                    f"{a['read_count']} read" if a["read_count"] >= 2 else "Favorite author"
                )
                trigger = f"New from {author_name} ({count_hint}) · {timing}"
                _, is_new = db.upsert_release_alert(
                    {
                        "alert_type": "author_new",
                        "title": title,
                        "author": c_author,
                        "isbn": c.get("isbn") or "",
                        "cover_url": c.get("cover_url") or "",
                        "release_date": c.get("release_date") or "",
                        "published_year": pub_year,
                        "trigger_label": trigger,
                    }
                )
                if is_new:
                    new_alerts += 1
                added_for_author += 1
                if added_for_author >= 2:
                    break

    now_iso = datetime.now(timezone.utc).isoformat()
    db.set_settings_overrides({"release_radar_last_checked_at": now_iso})
    active = db.list_release_alerts(include_dismissed=False)
    return {
        "new_alerts": new_alerts,
        "total_active": len(active),
        "unread_count": db.count_unread_release_alerts(),
        "checked_series": checked_series,
        "checked_authors": checked_authors,
        "last_checked_at": now_iso,
    }


async def release_radar_scheduler_loop(
    db_or_provider: Database | Callable[[], list[Database]],
) -> None:
    """Gentle daily background check for next-in-series and favorite-author releases."""
    try:
        await asyncio.sleep(45)
        while True:
            try:
                dbs = (
                    db_or_provider()
                    if callable(db_or_provider)
                    else [db_or_provider]
                )
            except Exception as exc:
                logger.warning(
                    "Release Radar scheduler could not resolve reader databases: %s", exc
                )
                dbs = []
            for user_db in dbs:
                try:
                    overrides = user_db.get_settings_overrides()
                    last_raw = overrides.get("release_radar_last_checked_at") or ""
                    should_run = True
                    if last_raw:
                        try:
                            last_dt = datetime.fromisoformat(last_raw)
                            age_hours = (datetime.now(timezone.utc) - last_dt).total_seconds() / 3600.0
                            should_run = age_hours >= _RELEASE_CHECK_INTERVAL_HOURS
                        except ValueError:
                            should_run = True
                    if should_run:
                        res = await check_release_radar(user_db)
                        logger.info(
                            "Release Radar scan complete: %s new alerts (%s series, %s authors)",
                            res["new_alerts"],
                            res["checked_series"],
                            res["checked_authors"],
                        )
                except Exception as exc:
                    logger.warning("Release Radar background check failed: %s", exc)
            await asyncio.sleep(6 * 3600)
    except asyncio.CancelledError:
        return
