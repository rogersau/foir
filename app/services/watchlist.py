"""Watch List & Monitored Series: track upcoming books and auto-download EPUBs on release."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from datetime import date, datetime, timezone
from typing import Any

import httpx

from app.db import Database, normalize_key
from app.services.artwork import get_series_banner_url, maybe_patch_epub_for_book
from app.services.ebook_library import resolve_book_for_library, save_epub_to_library
from app.services.epub_language import effective_epub_language, epub_matches_language
from app.services.epub_quality import (
    EpubQualityReport,
    analyze_epub_formatting,
    effective_epub_formatting_mode,
)
from app.services.epub_validation import validate_epub
from app.services.hardcover import (
    fetch_hardcover_series_books,
    is_hardcover_configured,
    search_hardcover_books,
)
from app.services.matching import match_score, normalize_text, passes_strict_match
from app.services.metadata import clean_blurb, search_catalog
from app.services.series import (
    _series_canonical_key,
    clean_search_title,
    filter_series_catalog_books,
    normalize_author,
    parse_series_from_title,
)
from app.sources.base import BookQuery
from app.sources.registry import fetch_order_sources

logger = logging.getLogger(__name__)

_WATCHLIST_CHECK_INTERVAL_HOURS = 6.0
_SERIES_CACHE_MAX_AGE_HOURS = 24.0
_TBA_RETRY_COOLDOWN_HOURS = 12.0

_check_lock = asyncio.Lock()


def parse_release_date(
    release_date: str | None,
    published_year: int | None = None,
) -> tuple[date | None, str]:
    """Parse release_date / published_year into (comparable_date, precision)."""
    rd = (release_date or "").strip()
    if rd:
        m_full = re.match(r"^(\d{4})-(\d{1,2})-(\d{1,2})", rd)
        if m_full:
            try:
                return (
                    date(int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))),
                    "day",
                )
            except ValueError:
                pass
        m_ym = re.match(r"^(\d{4})-(\d{1,2})$", rd)
        if m_ym:
            try:
                return date(int(m_ym.group(1)), int(m_ym.group(2)), 1), "month"
            except ValueError:
                pass
        m_y = re.match(r"^(\d{4})$", rd)
        if m_y:
            try:
                return date(int(m_y.group(1)), 1, 1), "year"
            except ValueError:
                pass
    if published_year is not None:
        try:
            y = int(published_year)
            if 1400 <= y <= 2100:
                return date(y, 1, 1), "year"
        except (TypeError, ValueError):
            pass
    return None, "unknown"


def is_item_released(
    release_date: str | None,
    published_year: int | None = None,
    *,
    today: date | None = None,
) -> bool:
    """Return True when the book's known publication date is on or before today."""
    ref = today or date.today()
    parsed, precision = parse_release_date(release_date, published_year)
    if parsed is None:
        return False
    if precision == "day":
        return ref >= parsed
    if precision == "month":
        return (ref.year, ref.month) >= (parsed.year, parsed.month)
    if precision == "year":
        return ref.year >= parsed.year
    return False


def is_item_future(
    release_date: str | None,
    published_year: int | None = None,
    *,
    today: date | None = None,
) -> bool:
    """Return True when the book has a known publication date strictly in the future."""
    ref = today or date.today()
    parsed, precision = parse_release_date(release_date, published_year)
    if parsed is None:
        return False
    if precision == "day":
        return parsed > ref
    if precision == "month":
        return (parsed.year, parsed.month) > (ref.year, ref.month)
    if precision == "year":
        return parsed.year > ref.year
    return False


def format_watch_timing(
    release_date: str | None,
    published_year: int | None = None,
    *,
    status: str = "watching",
    today: date | None = None,
) -> str:
    """Return a concise E-Ink timing badge for a watched book."""
    if status == "downloaded":
        return "Downloaded"
    ref = today or date.today()
    parsed, precision = parse_release_date(release_date, published_year)
    if parsed is None:
        return "Release date TBA"
    if precision == "day":
        delta = (parsed - ref).days
        if delta > 0:
            if delta == 1:
                return "Coming tomorrow"
            if delta <= 30:
                return f"Coming {parsed.strftime('%b %d, %Y')} · in {delta}d"
            return f"Coming {parsed.strftime('%b %d, %Y')}"
        if delta == 0:
            return "Out today"
        return f"Out {parsed.strftime('%b %d, %Y')}"
    if precision == "month":
        if (parsed.year, parsed.month) > (ref.year, ref.month):
            return f"Coming {parsed.strftime('%b %Y')}"
        return f"Out {parsed.strftime('%b %Y')}"
    if precision == "year":
        if parsed.year > ref.year:
            return f"Coming {parsed.year}"
        if parsed.year == ref.year:
            return f"Out {parsed.year}"
        return f"Out ({parsed.year})"
    return "Release date TBA"


def decorate_watchlist_item(item: dict[str, Any], *, today: date | None = None) -> dict[str, Any]:
    """Attach computed release timing fields to a watchlist DB row."""
    out = dict(item)
    rd = out.get("release_date") or ""
    py = out.get("published_year")
    out["is_released"] = is_item_released(rd, py, today=today)
    out["timing_label"] = format_watch_timing(
        rd, py, status=out.get("status") or "watching", today=today
    )
    return out


def has_auto_download_sources(db: Database) -> bool:
    """Return True when at least one downloadable EPUB source is configured."""
    return len(fetch_order_sources(db)) > 0


def build_watchlist_overview(db: Database) -> dict[str, Any]:
    """Return the full Watch List + Monitored Series overview with live counts."""
    db.reconcile_watchlist_with_library()
    today = date.today()
    raw_items = db.list_watchlist_items(include_dismissed=False)
    items = [decorate_watchlist_item(i, today=today) for i in raw_items]

    raw_series = db.list_monitored_series()
    # Count tracked/downloaded items per monitored series
    tracked_by_series: dict[int, int] = {}
    downloaded_by_series: dict[int, int] = {}
    for it in items:
        msid = it.get("monitored_series_id")
        if msid is None:
            continue
        if it["status"] in ("watching", "paused"):
            tracked_by_series[msid] = tracked_by_series.get(msid, 0) + 1
        elif it["status"] == "downloaded":
            downloaded_by_series[msid] = downloaded_by_series.get(msid, 0) + 1

    series_list: list[dict[str, Any]] = []
    for s in raw_series:
        ms = dict(s)
        ms["banner_url"] = get_series_banner_url(ms["series_name"]) or ""
        ms["tracked_count"] = tracked_by_series.get(ms["id"], 0)
        ms["downloaded_count"] = downloaded_by_series.get(ms["id"], 0)
        series_list.append(ms)

    watching_count = sum(1 for i in items if i["status"] == "watching")
    downloaded_count = sum(1 for i in items if i["status"] == "downloaded")
    overrides = db.get_settings_overrides()

    return {
        "items": items,
        "monitored_series": series_list,
        "watching_count": watching_count,
        "downloaded_count": downloaded_count,
        "monitored_series_count": len(series_list),
        "last_checked_at": overrides.get("watchlist_last_checked_at") or "",
        "auto_download_configured": has_auto_download_sources(db),
    }


def _series_key_for(series_name: str) -> str:
    return _series_canonical_key(series_name) or (series_name or "").strip().lower()


def _hours_since(iso_ts: str | None) -> float | None:
    if not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - dt).total_seconds() / 3600.0
    except ValueError:
        return None


def _is_novella_position(pos: Any) -> bool:
    if pos is None:
        return False
    try:
        f = float(pos)
    except (TypeError, ValueError):
        return False
    return abs(f - round(f)) > 0.01


def _find_library_match_for_series_entry(
    entry: dict[str, Any],
    owned_books: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return matching library book (if any) for a series catalog entry."""
    c_pos = entry.get("position")
    c_title = str(entry.get("title") or "").strip()
    c_clean = clean_search_title(c_title)
    c_norm = normalize_text(c_clean)
    for b in owned_books:
        b_pos = b.get("series_position")
        if c_pos is not None and b_pos is not None:
            try:
                if abs(float(c_pos) - float(b_pos)) < 0.01:
                    return b
            except (TypeError, ValueError):
                pass
        b_norm = normalize_text(clean_search_title(b.get("title") or ""))
        if c_norm and b_norm and c_norm == b_norm:
            return b
    return None


async def sync_monitored_series(
    db: Database,
    series_row: dict[str, Any],
    *,
    client: httpx.AsyncClient,
    force_refresh: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Refresh catalog for one monitored series and track upcoming / newly released books."""
    ref_today = today or date.today()
    series_name = series_row["series_name"]
    series_key = series_row["series_key"]
    series_id = series_row.get("series_id")

    all_books = db.list_books(limit=5000)
    owned_in_series = [
        b
        for b in all_books
        if _series_key_for(b.get("series_name") or "") == series_key
        or (series_id and b.get("series_id") == series_id)
    ]
    if not series_id:
        series_id = next((b.get("series_id") for b in owned_in_series if b.get("series_id")), None)
    series_total = max((b.get("series_total") or 0 for b in owned_in_series), default=0) or None

    # Resolve cache key
    cache_entry = None
    if series_id:
        cache_entry = db.get_series_cache(f"hc:{series_id}")
    if not cache_entry:
        cache_entry = db.get_series_cache(f"name:{series_key}") or db.get_series_cache(series_name.lower())

    cache_age = _hours_since(cache_entry.get("updated_at") if cache_entry else None)
    need_fetch = force_refresh or not cache_entry or not cache_entry.get("books") or (
        cache_age is not None and cache_age >= _SERIES_CACHE_MAX_AGE_HOURS
    )

    raw_catalog: list[dict[str, Any]] = list(cache_entry.get("books") or []) if cache_entry else []
    resolved_id = series_id or (cache_entry.get("series_id") if cache_entry else None)

    if need_fetch and is_hardcover_configured(db):
        if not resolved_id:
            q = f"{series_name} {series_row.get('author') or ''}".strip()
            hits = await search_hardcover_books(db, q, limit=6, client=client)
            for h in hits:
                if h.get("series_id") and _series_key_for(h.get("series_name") or "") == series_key:
                    resolved_id = int(h["series_id"])
                    break
            if not resolved_id:
                for h in hits:
                    if h.get("series_id"):
                        resolved_id = int(h["series_id"])
                        break
        if resolved_id:
            fetched = await fetch_hardcover_series_books(db, int(resolved_id), client=client)
            if fetched and fetched.get("books"):
                raw_catalog = filter_series_catalog_books(
                    fetched["books"],
                    owned_books=owned_in_series,
                    series_total=fetched.get("primary_books_count") or series_total,
                )
                db.upsert_series_cache(
                    f"hc:{resolved_id}",
                    fetched["series_name"],
                    raw_catalog,
                    series_id=int(resolved_id),
                )

    catalog_books = filter_series_catalog_books(
        raw_catalog,
        owned_books=owned_in_series,
        series_total=series_total,
    )

    now_iso = datetime.now(timezone.utc).isoformat()
    monitored_since_str = (series_row.get("created_at") or "")[:10]
    include_novellas = bool(series_row.get("include_novellas"))
    owned_positions = [
        float(b["series_position"])
        for b in owned_in_series
        if b.get("series_position") is not None
    ]
    max_owned_pos = max(owned_positions) if owned_positions else 0.0

    added_count = 0
    tracked_upcoming = 0
    author_found = series_row.get("author") or ""
    cover_found = series_row.get("cover_url") or ""

    for entry in catalog_books:
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        author = normalize_author(str(entry.get("author") or series_row.get("author") or ""))
        if not author_found and author:
            author_found = author
        if not cover_found and entry.get("cover_url"):
            cover_found = str(entry["cover_url"])

        pos = entry.get("position")
        if _is_novella_position(pos) and not include_novellas:
            continue

        owned_match = _find_library_match_for_series_entry(entry, owned_in_series)
        if owned_match and owned_match.get("has_epub"):
            continue

        rel = str(entry.get("release_date") or "").strip()
        pub_year = entry.get("published_year")
        future = is_item_future(rel, pub_year, today=ref_today)

        # Also catch newly released installments that dropped on/after monitoring began
        newly_released_after_monitor = False
        if not future and rel and len(rel) >= 10 and monitored_since_str and rel >= monitored_since_str:
            pos_f = float(pos) if pos is not None else None
            if pos_f is None or pos_f > max_owned_pos or not owned_match:
                newly_released_after_monitor = True

        if not (future or newly_released_after_monitor):
            continue

        _, created = db.upsert_watchlist_item(
            {
                "title": title,
                "author": author,
                "cover_url": entry.get("cover_url") or "",
                "release_date": rel,
                "published_year": pub_year,
                "series_name": series_name,
                "series_position": pos,
                "series_id": resolved_id,
                "monitored_series_id": series_row["id"],
                "auto_download": bool(series_row.get("auto_download", True)),
                "book_id": owned_match["id"] if owned_match else None,
            },
            revive_dismissed=False,
        )
        tracked_upcoming += 1
        if created:
            added_count += 1

    if not catalog_books:
        note = (
            "No series catalog yet — configure Hardcover to auto-discover upcoming books"
            if not is_hardcover_configured(db)
            else "No upcoming installments listed yet"
        )
    elif tracked_upcoming > 0:
        note = f"Tracking {tracked_upcoming} upcoming installment{'s' if tracked_upcoming != 1 else ''}"
    else:
        note = "Caught up — watching for new announcements"

    patch: dict[str, Any] = {
        "last_checked_at": now_iso,
        "last_check_note": note,
    }
    if resolved_id and not series_row.get("series_id"):
        patch["series_id"] = int(resolved_id)
    if author_found and not series_row.get("author"):
        patch["author"] = author_found
    if cover_found and not series_row.get("cover_url"):
        patch["cover_url"] = cover_found
    updated_series = db.update_monitored_series(series_row["id"], patch) or series_row

    return {
        "series": updated_series,
        "added_books": added_count,
        "tracked_upcoming": tracked_upcoming,
    }


async def _refresh_item_release_date(
    db: Database,
    item: dict[str, Any],
    *,
    client: httpx.AsyncClient,
) -> dict[str, Any]:
    """If a watched book is missing a release date (or still waiting), refresh it from Hardcover."""
    if not is_hardcover_configured(db):
        return item
    # Only query if release_date is empty or last checked > 24h ago
    age = _hours_since(item.get("last_checked_at"))
    if item.get("release_date") and age is not None and age < _SERIES_CACHE_MAX_AGE_HOURS:
        return item

    q = f"{clean_search_title(item['title'])} {normalize_author(item.get('author') or '')}".strip()
    hits = await search_hardcover_books(db, q, limit=5, client=client)
    if not hits:
        return item

    best: dict[str, Any] | None = None
    best_score = 0.0
    for h in hits:
        s = match_score(item["title"], item.get("author") or "", h.get("title") or "", h.get("author") or "")
        if s > best_score:
            best_score = s
            best = h

    if not best or best_score < 0.72:
        return item

    patch: dict[str, Any] = {}
    rd = str(best.get("release_date") or "").strip()
    if rd and len(rd) >= len(item.get("release_date") or ""):
        if rd != (item.get("release_date") or ""):
            patch["release_date"] = rd
    if best.get("published_year") and not item.get("published_year"):
        patch["published_year"] = best["published_year"]
    if best.get("cover_url") and not item.get("cover_url"):
        patch["cover_url"] = best["cover_url"]
    if best.get("isbn") and not item.get("isbn"):
        patch["isbn"] = best["isbn"]
    if best.get("series_name") and not item.get("series_name"):
        patch["series_name"] = best["series_name"]
        if best.get("series_position") is not None:
            patch["series_position"] = best["series_position"]
        if best.get("series_id") is not None:
            patch["series_id"] = best["series_id"]

    if patch:
        updated = db.update_watchlist_item(item["id"], patch)
        if updated:
            return updated
    return item


async def try_download_watchlist_item(
    db: Database,
    item: dict[str, Any],
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """Attempt to fetch, strictly validate, and save the EPUB for a watched book."""
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Check if already in library with a saved EPUB
    existing_book = db.get_book(item["book_id"]) if item.get("book_id") else None
    if not existing_book:
        existing_book = db.find_book_by_title_author(item["title"], item.get("author") or "")
    if existing_book and existing_book.get("has_epub"):
        updated = db.update_watchlist_item(
            item["id"],
            {
                "status": "downloaded",
                "book_id": existing_book["id"],
                "downloaded_at": existing_book.get("epub_saved_at") or now_iso,
                "last_checked_at": now_iso,
                "last_check_note": "Already in library with EPUB",
            },
        )
        return {
            "downloaded": True,
            "already_owned": True,
            "item": decorate_watchlist_item(updated or item),
            "book_id": existing_book["id"],
            "source": "library",
            "filename": existing_book.get("epub_filename") or "",
        }

    ordered = fetch_order_sources(db)
    if not ordered:
        note = "No downloadable EPUB sources configured yet"
        updated = db.update_watchlist_item(
            item["id"],
            {"last_checked_at": now_iso, "last_check_note": note},
        )
        return {
            "downloaded": False,
            "item": decorate_watchlist_item(updated or item),
            "detail": note,
        }

    title = (item.get("title") or "").strip()
    author = (item.get("author") or "").strip()
    isbn = (item.get("isbn") or "").strip()
    query = BookQuery(title=title, author=author, isbn=isbn, code=isbn)

    owns_client = client is None
    active_client = client or httpx.AsyncClient(timeout=25.0)
    formatting_mode = effective_epub_formatting_mode(db)
    best_fallback: tuple[Any, bytes, str, Any, EpubQualityReport] | None = None
    saw_formatting_reject = False

    def _finalize_watchlist_download(
        src: Any,
        epub_bytes: bytes,
        filename: str,
        validation: Any,
        quality: EpubQualityReport,
    ) -> dict[str, Any]:
        patched_bytes, _ = maybe_patch_epub_for_book(
            db,
            epub_bytes,
            title=validation.title or title,
            author=validation.creator or author,
        )

        library_book = resolve_book_for_library(
            db,
            book_id=item.get("book_id") or (existing_book["id"] if existing_book else None),
            title=title,
            author=author,
            epub_title=validation.title or "",
            epub_creator=validation.creator or "",
            series_name=item.get("series_name") or "",
            series_position=item.get("series_position"),
            series_id=item.get("series_id"),
            cover_url=item.get("cover_url") or "",
            epub_description=clean_blurb(validation.description),
            published_year=item.get("published_year"),
        )
        saved_info = save_epub_to_library(
            db,
            library_book,
            patched_bytes,
            title=validation.title or title or library_book["title"],
            author=validation.creator or author or library_book["author"],
            fallback_filename=filename or "book.epub",
            quality_report=quality.to_dict(),
        )
        source_label = src.display_name or src.source_id
        note = f"Auto-downloaded from {source_label}"
        if not quality.is_clean:
            note += " (formatting warning)"
        updated = db.update_watchlist_item(
            item["id"],
            {
                "status": "downloaded",
                "book_id": saved_info["book_id"],
                "downloaded_at": now_iso,
                "downloaded_source": source_label,
                "last_checked_at": now_iso,
                "last_check_note": note,
            },
        )
        db.reconcile_release_alerts_with_library()
        return {
            "downloaded": True,
            "item": decorate_watchlist_item(updated or item),
            "book_id": saved_info["book_id"],
            "source": source_label,
            "filename": saved_info["filename"],
        }

    try:
        saw_candidate = False
        for src in ordered:
            try:
                options = await src.find_options(query, active_client, db)
            except Exception as exc:
                logger.debug("Watchlist source %s lookup failed for %r: %s", src.source_id, title, exc)
                continue
            if not options:
                continue

            attempted = 0
            for opt in options:
                if attempted >= 3:
                    break
                attempted += 1
                try:
                    epub_bytes, filename = await src.fetch_epub(
                        opt.file_id, opt.url, active_client, db
                    )
                except Exception as exc:
                    logger.debug(
                        "Watchlist source %s download failed for %r: %s", src.source_id, title, exc
                    )
                    continue

                saw_candidate = True
                validation = validate_epub(epub_bytes)
                if not validation.valid:
                    continue
                lang_ok, _, _ = epub_matches_language(
                    validation, epub_bytes, effective_epub_language(db, src.source_id)
                )
                if not lang_ok:
                    continue

                cand_title = validation.title or opt.details or title
                cand_author = validation.creator or ""
                matched = passes_strict_match(title, author, cand_title, cand_author)
                if validation.title and not passes_strict_match(
                    title, author, validation.title, validation.creator
                ):
                    matched = False
                if not matched:
                    continue

                quality = await asyncio.to_thread(analyze_epub_formatting, epub_bytes)
                if formatting_mode != "off" and not quality.is_clean:
                    saw_formatting_reject = True
                    fallback_allowed = (
                        not quality.is_unreadable
                        and (formatting_mode == "prefer_clean" or quality.status == "warning")
                    )
                    if fallback_allowed and (
                        best_fallback is None or quality.score > best_fallback[4].score
                    ):
                        best_fallback = (src, epub_bytes, filename, validation, quality)
                    continue

                return _finalize_watchlist_download(
                    src, epub_bytes, filename, validation, quality
                )

        if best_fallback is not None:
            return _finalize_watchlist_download(*best_fallback)

        released = is_item_released(item.get("release_date"), item.get("published_year"))
        if saw_formatting_reject:
            note = "Candidates found had poor text formatting — waiting for a cleaner EPUB"
        elif saw_candidate:
            note = "Candidates found but didn't pass strict book match — will retry"
        elif released:
            note = "Out now — not on EPUB sources yet, will keep checking"
        else:
            note = "Not available on EPUB sources yet"
        updated = db.update_watchlist_item(
            item["id"],
            {"last_checked_at": now_iso, "last_check_note": note},
        )
        return {
            "downloaded": False,
            "item": decorate_watchlist_item(updated or item),
            "detail": note,
        }
    finally:
        if owns_client:
            await active_client.aclose()


async def check_watchlist(
    db: Database,
    *,
    force_series_refresh: bool = False,
    force_download_check: bool = False,
    today: date | None = None,
) -> dict[str, Any]:
    """Scan all monitored series and attempt auto-downloads for released watched books."""
    async with _check_lock:
        ref_today = today or date.today()
        db.reconcile_watchlist_with_library()

        checked_series = 0
        new_series_books = 0
        checked_books = 0
        downloaded = 0
        downloaded_titles: list[str] = []

        async with httpx.AsyncClient(timeout=22.0) as client:
            # 1. Sync every active monitored series
            for series_row in db.list_monitored_series():
                if series_row.get("paused"):
                    continue
                checked_series += 1
                try:
                    res = await sync_monitored_series(
                        db,
                        series_row,
                        client=client,
                        force_refresh=force_series_refresh,
                        today=ref_today,
                    )
                    new_series_books += int(res.get("added_books") or 0)
                except Exception as exc:
                    logger.warning(
                        "Monitored series sync failed for %r: %s",
                        series_row.get("series_name"),
                        exc,
                    )

            # 2. Check all actively watching books
            now_iso = datetime.now(timezone.utc).isoformat()
            for item in db.list_watchlist_items(include_dismissed=False):
                if item.get("status") != "watching":
                    continue

                item = await _refresh_item_release_date(db, item, client=client)
                rd = item.get("release_date") or ""
                py = item.get("published_year")
                future = is_item_future(rd, py, today=ref_today)
                released = is_item_released(rd, py, today=ref_today)

                if future:
                    db.update_watchlist_item(
                        item["id"],
                        {
                            "last_checked_at": now_iso,
                            "last_check_note": format_watch_timing(rd, py, today=ref_today),
                        },
                    )
                    continue

                if not item.get("auto_download"):
                    db.update_watchlist_item(
                        item["id"],
                        {
                            "last_checked_at": now_iso,
                            "last_check_note": "Out now (auto-download off)" if released else "Watching (auto-download off)",
                        },
                    )
                    continue

                # For TBA items (no release date), throttle background attempts so we don't hammer sources
                if not released and not force_download_check:
                    age = _hours_since(item.get("last_checked_at"))
                    if age is not None and age < _TBA_RETRY_COOLDOWN_HOURS:
                        continue

                checked_books += 1
                dl_res = await try_download_watchlist_item(db, item, client=client)
                if dl_res.get("downloaded"):
                    downloaded += 1
                    downloaded_titles.append(item["title"])

        finished_iso = datetime.now(timezone.utc).isoformat()
        db.set_settings_overrides({"watchlist_last_checked_at": finished_iso})
        overview = build_watchlist_overview(db)
        return {
            "checked_series": checked_series,
            "new_series_books": new_series_books,
            "checked_books": checked_books,
            "downloaded": downloaded,
            "downloaded_titles": downloaded_titles,
            "last_checked_at": finished_iso,
            "overview": overview,
        }


async def search_watchlist_candidates(
    db: Database,
    query: str,
    *,
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Search Hardcover + general catalogs for upcoming or unreleased books to watch."""
    q = (query or "").strip()
    if not q:
        return []

    async with httpx.AsyncClient(timeout=15.0) as client:
        hc_task = (
            search_hardcover_books(db, q, limit=limit, client=client)
            if is_hardcover_configured(db)
            else asyncio.sleep(0, result=[])
        )
        cat_task = search_catalog(q, limit=limit, client=client)
        hc_hits, cat_hits = await asyncio.gather(hc_task, cat_task, return_exceptions=True)

    hc_list = hc_hits if isinstance(hc_hits, list) else []
    cat_list = cat_hits if isinstance(cat_hits, list) else []

    merged: list[dict[str, Any]] = []
    by_key: dict[str, dict[str, Any]] = {}

    for h in hc_list:
        title = str(h.get("title") or "").strip()
        author = normalize_author(str(h.get("author") or ""))
        if not title:
            continue
        k = normalize_key(title, author)
        entry = {
            "title": title,
            "author": author,
            "isbn": str(h.get("isbn") or "").strip(),
            "release_date": str(h.get("release_date") or "").strip(),
            "published_year": h.get("published_year"),
            "page_count": h.get("page_count"),
            "cover_url": str(h.get("cover_url") or "").strip(),
            "description": str(h.get("blurb") or "").strip(),
            "genres": list(h.get("genres") or [])[:4],
            "series_name": str(h.get("series_name") or "").strip(),
            "series_position": h.get("series_position"),
            "series_id": h.get("series_id"),
        }
        by_key[k] = entry
        merged.append(entry)

    for h in cat_list:
        title = str(h.get("title") or "").strip()
        author = normalize_author(str(h.get("author") or ""))
        if not title:
            continue
        k = normalize_key(title, author)
        existing = by_key.get(k)
        if existing:
            for field in ("isbn", "cover_url", "description", "published_year", "page_count"):
                if not existing.get(field) and h.get(field):
                    existing[field] = h[field]
            inc_rd = str(h.get("release_date") or "").strip()
            if len(inc_rd) > len(existing.get("release_date") or ""):
                existing["release_date"] = inc_rd
            continue
        parsed_series, parsed_pos = parse_series_from_title(title)
        entry = {
            "title": title,
            "author": author,
            "isbn": str(h.get("isbn") or "").strip(),
            "release_date": str(h.get("release_date") or "").strip(),
            "published_year": h.get("published_year"),
            "page_count": h.get("page_count"),
            "cover_url": str(h.get("cover_url") or "").strip(),
            "description": str(h.get("description") or "").strip(),
            "genres": list(h.get("genres") or [])[:4],
            "series_name": parsed_series,
            "series_position": parsed_pos,
            "series_id": None,
        }
        by_key[k] = entry
        merged.append(entry)

    today = date.today()
    out: list[dict[str, Any]] = []
    for hit in merged[:limit]:
        watched = db.find_watchlist_item_by_title_author(hit["title"], hit["author"])
        lib_book = db.find_book_by_title_author(hit["title"], hit["author"])
        if not lib_book and hit.get("isbn"):
            lib_book = db.find_book_by_isbn(hit["isbn"])
        hit["in_watchlist"] = watched is not None
        hit["watchlist_id"] = watched["id"] if watched else None
        hit["watchlist_status"] = watched["status"] if watched else None
        hit["library_book_id"] = lib_book["id"] if lib_book else None
        hit["library_shelf"] = lib_book["shelf"] if lib_book else None
        hit["has_epub"] = bool(lib_book.get("has_epub")) if lib_book else False
        hit["is_released"] = is_item_released(
            hit.get("release_date"), hit.get("published_year"), today=today
        )
        hit["timing_label"] = format_watch_timing(
            hit.get("release_date"), hit.get("published_year"), today=today
        )
        out.append(hit)
    return out


async def watchlist_scheduler_loop(
    db_or_provider: Database | Callable[[], list[Database]],
) -> None:
    """Periodic background loop checking monitored series and auto-downloading released books."""
    try:
        await asyncio.sleep(75)
        while True:
            try:
                dbs = (
                    db_or_provider()
                    if callable(db_or_provider)
                    else [db_or_provider]
                )
            except Exception as exc:
                logger.warning("Watch List scheduler could not resolve reader databases: %s", exc)
                dbs = []
            for user_db in dbs:
                try:
                    overrides = user_db.get_settings_overrides()
                    last_raw = overrides.get("watchlist_last_checked_at") or ""
                    age = _hours_since(last_raw)
                    should_run = age is None or age >= _WATCHLIST_CHECK_INTERVAL_HOURS
                    if should_run:
                        has_work = bool(
                            user_db.list_monitored_series()
                            or any(
                                i.get("status") == "watching"
                                for i in user_db.list_watchlist_items(include_dismissed=False)
                            )
                        )
                        if has_work:
                            res = await check_watchlist(user_db)
                            logger.info(
                                "Watch List scan complete: %s downloaded, %s new series books (%s series, %s books checked)",
                                res["downloaded"],
                                res["new_series_books"],
                                res["checked_series"],
                                res["checked_books"],
                            )
                except Exception as exc:
                    logger.warning("Watch List background check failed: %s", exc)
            await asyncio.sleep(2 * 3600)
    except asyncio.CancelledError:
        return
