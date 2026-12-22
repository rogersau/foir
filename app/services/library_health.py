"""Admin Library Health diagnostics and one-click auto-repair engine.

Audits every reader library across five actionable dimensions:
1. Broken covers (missing cover URL, missing local custom/extracted cover file,
   disallowed/malformed URL, or invalid cached cover).
2. Duplicate ISBNs (including ISBN-10 <-> ISBN-13 canonical equivalence) with
   safe non-destructive merge into a chosen keeper record.
3. Series gaps (missing installments detected from Hardcover series cache AND
   internal numeric sequence gaps across owned series books) with one-click
   TBR / Watchlist repair.
4. EPUB formatting score trends (live score distribution + chronological trend
   history from ``epub_quality_history`` + single/batch auto-reflow repair).
5. Non-English EPUB audit & one-click English re-grab for removed non-English
   titles.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from datetime import datetime, timezone
import os
import re
from typing import Any

import httpx

from app.db import Database, _merge_str_lists, _now_iso
from app.services.artwork import (
    get_book_custom_cover_path,
    get_book_source_cover_path,
    maybe_patch_epub_for_book,
)
from app.services.cover_cache import (
    CoverCacheError,
    MIN_COVER_BYTES,
    get_cover_cache_dir,
    validate_cover_url,
)
from app.services.ebook_library import (
    delete_saved_epub,
    resolve_book_for_library,
    save_epub_to_library,
    saved_epub_path,
)
from app.services.epub_covers import ensure_epub_cover
from app.services.epub_language import epub_matches_language
from app.services.epub_quality import (
    analyze_epub_formatting,
    repair_epub_formatting,
)
from app.services.epub_validation import validate_epub
from app.services.epub_words import generate_initial_word_stats_sync
from app.services.matching import match_score, passes_strict_match
from app.services.metadata import verify_and_enrich_book
from app.services.series import build_series_overview
from app.services.users import get_user_db, list_all_user_dbs
from app.sources.base import BookQuery
from app.sources.registry import fetch_order_sources


def canonical_isbn_key(raw: str) -> str:
    """Normalize ISBN-10 and ISBN-13 to a shared 13-digit equivalence key."""
    cleaned = re.sub(r"[^0-9Xx]", "", raw or "").upper()
    if len(cleaned) == 13 and cleaned.isdigit():
        return cleaned
    if len(cleaned) == 10 and re.fullmatch(r"\d{9}[\dX]", cleaned):
        core = "978" + cleaned[:9]
        total = sum(
            int(ch) * (1 if idx % 2 == 0 else 3) for idx, ch in enumerate(core)
        )
        check = (10 - (total % 10)) % 10
        return f"{core}{check}"
    return ""


def _inspect_cover_issue(book: dict[str, Any]) -> tuple[str, str] | None:
    """Return ``(issue_type, detail)`` if a book's cover is missing or broken."""
    cover_url = str(book.get("cover_url") or "").strip()
    book_id = int(book["id"])
    if not cover_url:
        return "missing_cover", "Book has no cover URL."

    # Check local custom/source cover endpoints on disk.
    if cover_url.startswith("/api/book-covers/"):
        path = get_book_custom_cover_path(book_id)
        if not path or not path.is_file() or path.stat().st_size < MIN_COVER_BYTES:
            return "missing_local_file", "Custom cover image file is missing or empty on disk."
        return None
    if cover_url.startswith("/api/epub-covers/"):
        path = get_book_source_cover_path(book_id)
        if not path or not path.is_file() or path.stat().st_size < MIN_COVER_BYTES:
            return "missing_local_file", "Extracted EPUB cover file is missing or empty on disk."
        return None
    if cover_url.startswith("/"):
        # Any other internal relative path is treated as valid.
        return None

    # Validate external cover URL against FOIR's strict cover host allowlist.
    try:
        validate_cover_url(cover_url)
    except CoverCacheError as exc:
        return "invalid_url", exc.detail

    return None


def _keeper_sort_key(book: dict[str, Any]) -> tuple[Any, ...]:
    shelf_rank = {"read": 4, "currently-reading": 3, "to-read": 2, "dnf": 1, "dismissed": 0}
    return (
        1 if book.get("has_epub") else 0,
        shelf_rank.get(str(book.get("shelf") or ""), 0),
        float(book.get("rating") or 0.0),
        1 if (book.get("cover_url") or "").strip() else 0,
        len(str(book.get("notes") or "")),
        len(str(book.get("description") or "")),
        -int(book["id"]),
    )


def _build_formatting_trends(
    history_rows: list[dict[str, Any]],
    current_epubs: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Bucket quality history by date and extract recent repair score deltas."""
    by_day: dict[str, dict[str, Any]] = {}
    last_score_by_book: dict[tuple[int, int], int] = {}
    recent_repairs: list[dict[str, Any]] = []

    for row in history_rows:
        day = str(row.get("recorded_at") or "")[:10] or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        bucket = by_day.setdefault(
            day,
            {
                "date": day,
                "scores": [],
                "ok_count": 0,
                "warning_count": 0,
                "poor_count": 0,
                "repair_count": 0,
            },
        )
        score = int(row.get("score") or 0)
        status = str(row.get("status") or "ok")
        event_type = str(row.get("event_type") or "scan")
        bucket["scores"].append(score)
        if status == "poor":
            bucket["poor_count"] += 1
        elif status == "warning":
            bucket["warning_count"] += 1
        else:
            bucket["ok_count"] += 1
        if event_type in ("repair", "regrab"):
            bucket["repair_count"] += 1

        book_key = (int(row.get("user_id") or 1), int(row.get("book_id") or 0))
        prev_score = last_score_by_book.get(book_key)
        if event_type in ("repair", "regrab") and prev_score is not None:
            recent_repairs.append(
                {
                    "user_id": book_key[0],
                    "book_id": book_key[1],
                    "book_title": str(row.get("book_title") or ""),
                    "event_type": event_type,
                    "before_score": prev_score,
                    "after_score": score,
                    "delta": score - prev_score,
                    "recorded_at": str(row.get("recorded_at") or ""),
                }
            )
        last_score_by_book[book_key] = score

    # If no history has been recorded yet but books already have cached quality scores,
    # synthesize today's snapshot so the trend chart always has a starting point.
    if not by_day and current_epubs:
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        bucket = {
            "date": today,
            "scores": [int(item["score"]) for item in current_epubs],
            "ok_count": sum(1 for i in current_epubs if i["status"] == "ok"),
            "warning_count": sum(1 for i in current_epubs if i["status"] == "warning"),
            "poor_count": sum(1 for i in current_epubs if i["status"] == "poor"),
            "repair_count": 0,
        }
        by_day[today] = bucket

    trend_points: list[dict[str, Any]] = []
    for day in sorted(by_day.keys())[-30:]:
        b = by_day[day]
        scores = b["scores"]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 100.0
        trend_points.append(
            {
                "date": day,
                "avg_score": avg_score,
                "min_score": min(scores) if scores else 100,
                "max_score": max(scores) if scores else 100,
                "sample_count": len(scores),
                "ok_count": b["ok_count"],
                "warning_count": b["warning_count"],
                "poor_count": b["poor_count"],
                "repair_count": b["repair_count"],
            }
        )

    recent_repairs.sort(key=lambda r: r["recorded_at"], reverse=True)
    return trend_points, recent_repairs[:15]


def _target_user_dbs(
    central_db: Database, user_id: int | None = None
) -> list[tuple[dict[str, Any], Database]]:
    pairs = list_all_user_dbs(central_db)
    if user_id is None:
        return pairs
    return [(u, udb) for u, udb in pairs if int(u["id"]) == int(user_id)]


def _compute_internal_series_gaps(
    owned_books: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect missing integer positions inside owned series even without Hardcover cache."""
    int_positions = sorted(
        {
            int(round(float(b["series_position"])))
            for b in owned_books
            if b.get("series_position") is not None
            and abs(float(b["series_position"]) - round(float(b["series_position"]))) < 0.01
            and float(b["series_position"]) >= 1.0
        }
    )
    if not int_positions:
        return []
    max_pos = max(int_positions)
    # Also check series_total if explicitly set and reasonable (<= 30).
    declared_totals = [
        int(b["series_total"])
        for b in owned_books
        if b.get("series_total") and 1 <= int(b["series_total"]) <= 30
    ]
    upper = max(max_pos, max(declared_totals) if declared_totals else max_pos)
    owned_set = set(int_positions)
    missing: list[dict[str, Any]] = []
    for pos in range(1, upper + 1):
        if pos not in owned_set:
            missing.append(
                {
                    "title": f"Book #{pos}",
                    "position": float(pos),
                    "isbn": "",
                    "cover_url": "",
                    "release_date": "",
                    "published_year": None,
                }
            )
    return missing


def build_library_health_report(
    central_db: Database,
    *,
    user_id: int | None = None,
    include_dismissed: bool = False,
    scan_active_non_english: bool = False,
) -> dict[str, Any]:
    """Assemble the complete /admin Library Health & Auto-Repair snapshot."""
    user_pairs = _target_user_dbs(central_db, user_id=user_id)
    user_name_map = {int(u["id"]): str(u.get("display_name") or f"Reader #{u['id']}") for u, _ in user_pairs}

    total_books = 0
    total_epubs = 0
    broken_covers: list[dict[str, Any]] = []
    duplicate_isbns: list[dict[str, Any]] = []
    series_gaps: list[dict[str, Any]] = []
    formatting_flagged: list[dict[str, Any]] = []
    scored_epubs: list[dict[str, Any]] = []
    unscanned_epubs = 0
    active_non_english_epubs: list[dict[str, Any]] = []

    shared_by_norm: set[str] = set()
    try:
        for se in central_db.list_shared_epubs(limit=10000):
            if se.get("norm_key"):
                shared_by_norm.add(str(se["norm_key"]))
    except Exception:
        pass

    for user, udb in user_pairs:
        uid = int(user["id"])
        uname = user_name_map[uid]
        books = udb.list_books(limit=10000)
        total_books += len(books)

        # 1. Broken covers + 2. ISBN grouping + 4. Formatting quality + optional 5. Language check
        isbn_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for book in books:
            bid = int(book["id"])
            title = str(book.get("title") or "")
            author = str(book.get("author") or "")
            raw_isbn = str(book.get("isbn") or "").strip()

            # Broken covers
            cover_issue = _inspect_cover_issue(book)
            if cover_issue is not None:
                issue_type, detail = cover_issue
                broken_covers.append(
                    {
                        "user_id": uid,
                        "user_name": uname,
                        "book_id": bid,
                        "title": title,
                        "author": author,
                        "isbn": raw_isbn,
                        "cover_url": str(book.get("cover_url") or ""),
                        "issue_type": issue_type,
                        "detail": detail,
                        "has_epub": bool(book.get("has_epub")),
                    }
                )

            # Duplicate ISBN buckets
            ikey = canonical_isbn_key(raw_isbn)
            if ikey:
                isbn_groups[ikey].append(book)

            # EPUB formatting + optional language check
            if book.get("has_epub"):
                rel_path = str(book.get("epub_path") or "").strip()
                path = saved_epub_path(rel_path)
                if path and path.is_file():
                    total_epubs += 1
                    report = udb.get_book_epub_quality(bid)
                    if report:
                        status = str(report.get("status") or "ok")
                        score = int(report.get("score") if report.get("score") is not None else 100)
                        repairable = bool(report.get("repairable"))
                        issues = [str(i) for i in (report.get("issues") or [])[:4]]
                        entry = {
                            "user_id": uid,
                            "user_name": uname,
                            "book_id": bid,
                            "title": title,
                            "author": author,
                            "epub_filename": str(book.get("epub_filename") or path.name),
                            "status": status,
                            "score": score,
                            "repairable": repairable,
                            "issues": issues,
                            "checked_at": str(report.get("checked_at") or ""),
                        }
                        scored_epubs.append(entry)
                        if status != "ok":
                            formatting_flagged.append(entry)
                    else:
                        unscanned_epubs += 1

                    if scan_active_non_english:
                        try:
                            data = path.read_bytes()
                            val = validate_epub(data, strict=False)
                            if val.valid:
                                lang_ok, detected_lang, reason = epub_matches_language(
                                    val, data, "english"
                                )
                                if not lang_ok:
                                    active_non_english_epubs.append(
                                        {
                                            "user_id": uid,
                                            "user_name": uname,
                                            "book_id": bid,
                                            "title": title,
                                            "author": author,
                                            "isbn": raw_isbn,
                                            "epub_filename": str(book.get("epub_filename") or path.name),
                                            "detected_language": detected_lang or "foreign",
                                            "reason": reason,
                                        }
                                    )
                        except Exception:
                            pass

        for ikey, group in isbn_groups.items():
            if len(group) < 2:
                continue
            ordered = sorted(group, key=_keeper_sort_key, reverse=True)
            keeper = ordered[0]
            duplicate_isbns.append(
                {
                    "user_id": uid,
                    "user_name": uname,
                    "isbn": ikey,
                    "suggested_keep_book_id": int(keeper["id"]),
                    "books": [
                        {
                            "book_id": int(b["id"]),
                            "title": str(b.get("title") or ""),
                            "author": str(b.get("author") or ""),
                            "isbn": str(b.get("isbn") or ""),
                            "shelf": str(b.get("shelf") or ""),
                            "rating": b.get("rating"),
                            "has_epub": bool(b.get("has_epub")),
                            "cover_url": str(b.get("cover_url") or ""),
                            "notes_length": len(str(b.get("notes") or "")),
                        }
                        for b in ordered
                    ],
                }
            )

        # 3. Series gaps (cached Hardcover gaps + internal integer sequence gaps)
        overview = build_series_overview(udb)
        watched_keys = {
            str(w.get("norm_key") or "")
            for w in udb.list_watchlist_items()
            if str(w.get("status") or "") in ("watching", "paused")
        }
        for series in overview:
            missing_list: list[dict[str, Any]] = list(series.get("missing_books") or [])
            if not missing_list:
                missing_list = _compute_internal_series_gaps(series.get("books") or [])
            if not missing_list:
                continue
            series_name = str(series.get("series_name") or "")
            series_author = str(series.get("author") or "")
            formatted_missing: list[dict[str, Any]] = []
            for m in missing_list[:12]:
                m_title = str(m.get("title") or "").strip() or (
                    f"{series_name} #{m.get('position')}"
                    if m.get("position") is not None
                    else series_name
                )
                from app.db import normalize_key

                nkey = normalize_key(m_title, series_author)
                formatted_missing.append(
                    {
                        "title": m_title,
                        "position": m.get("position"),
                        "isbn": str(m.get("isbn") or ""),
                        "cover_url": str(m.get("cover_url") or ""),
                        "release_date": str(m.get("release_date") or ""),
                        "published_year": m.get("published_year"),
                        "in_shared_library": nkey in shared_by_norm,
                        "on_watchlist": nkey in watched_keys,
                    }
                )
            series_gaps.append(
                {
                    "user_id": uid,
                    "user_name": uname,
                    "series_name": series_name,
                    "author": series_author,
                    "series_id": series.get("series_id"),
                    "owned_count": int(series.get("owned_count") or 0),
                    "total_books": series.get("total_books"),
                    "missing_count": len(formatted_missing),
                    "missing_books": formatted_missing,
                }
            )

    # 4. Formatting summary + score trends
    ok_count = sum(1 for item in scored_epubs if item["status"] == "ok")
    warning_count = sum(1 for item in scored_epubs if item["status"] == "warning")
    poor_count = sum(1 for item in scored_epubs if item["status"] == "poor")
    repairable_count = sum(1 for item in formatting_flagged if item["repairable"])
    avg_score = (
        round(sum(item["score"] for item in scored_epubs) / len(scored_epubs), 1)
        if scored_epubs
        else None
    )
    formatting_flagged.sort(key=lambda item: (item["score"], item["title"].lower()))
    history_rows = central_db.list_epub_quality_history(user_id=user_id, limit=500)
    trend_points, recent_repairs = _build_formatting_trends(history_rows, scored_epubs)

    # 5. Removed non-English titles queue
    removed_rows = central_db.list_removed_non_english(
        user_id=user_id,
        include_dismissed=include_dismissed,
        limit=200,
    )
    all_users_by_id = {int(u["id"]): str(u.get("display_name") or f"Reader #{u['id']}") for u in central_db.list_users()}
    non_english_titles = [
        {
            **row,
            "user_name": all_users_by_id.get(int(row["user_id"]), f"Reader #{row['user_id']}"),
        }
        for row in removed_rows
    ]
    pending_non_english = sum(1 for r in non_english_titles if r["status"] == "pending")

    # Compute overall composite library health score (0..100)
    penalty = 0.0
    if total_books > 0:
        penalty += min(30.0, (len(broken_covers) / max(1, total_books)) * 55.0)
        penalty += min(20.0, len(duplicate_isbns) * 5.0)
        penalty += min(15.0, len(series_gaps) * 2.5)
    if scored_epubs:
        penalty += min(25.0, max(0.0, (100.0 - (avg_score or 100.0)) * 0.5))
    penalty += min(15.0, (pending_non_english + len(active_non_english_epubs)) * 5.0)
    health_score = max(0, min(100, int(round(100.0 - penalty))))

    series_gaps.sort(key=lambda g: (-g["missing_count"], g["series_name"].lower()))
    broken_covers.sort(key=lambda b: (b["issue_type"] != "missing_local_file", b["title"].lower()))

    return {
        "generated_at": _now_iso(),
        "summary": {
            "health_score": health_score,
            "total_books": total_books,
            "total_epubs": total_epubs,
            "broken_covers_count": len(broken_covers),
            "duplicate_isbn_groups_count": len(duplicate_isbns),
            "series_gaps_count": sum(g["missing_count"] for g in series_gaps),
            "series_with_gaps_count": len(series_gaps),
            "avg_formatting_score": avg_score,
            "formatting_flagged_count": len(formatting_flagged),
            "formatting_repairable_count": repairable_count,
            "unscanned_epubs_count": unscanned_epubs,
            "pending_non_english_count": pending_non_english,
            "active_non_english_count": len(active_non_english_epubs),
        },
        "broken_covers": broken_covers,
        "duplicate_isbns": duplicate_isbns,
        "series_gaps": series_gaps,
        "formatting": {
            "total_epubs": total_epubs,
            "scored_epubs": len(scored_epubs),
            "unscanned_epubs": unscanned_epubs,
            "avg_score": avg_score,
            "ok_count": ok_count,
            "warning_count": warning_count,
            "poor_count": poor_count,
            "repairable_count": repairable_count,
            "flagged": formatting_flagged,
            "trends": trend_points,
            "recent_repairs": recent_repairs,
        },
        "non_english_titles": non_english_titles,
        "active_non_english_epubs": active_non_english_epubs,
    }


async def run_library_health_audit(
    central_db: Database,
    *,
    user_id: int | None = None,
    refresh_formatting: bool = False,
    scan_language: bool = True,
) -> dict[str, Any]:
    """Scan unscanned (or all) EPUBs for formatting quality + language, then return fresh report."""
    user_pairs = _target_user_dbs(central_db, user_id=user_id)
    for _user, udb in user_pairs:
        books_with_epub = udb.list_books(shelf="downloaded", limit=5000)
        for book in books_with_epub:
            bid = int(book["id"])
            rel_path = str(book.get("epub_path") or "").strip()
            path = saved_epub_path(rel_path)
            if not path or not path.is_file():
                continue
            cached = udb.get_book_epub_quality(bid)
            if refresh_formatting or cached is None:
                try:
                    data = await asyncio.to_thread(path.read_bytes)
                    report = (
                        await asyncio.to_thread(analyze_epub_formatting, data)
                    ).to_dict()
                    udb.set_book_epub_quality(bid, report, event_type="scan")
                except Exception:
                    continue
    return build_library_health_report(
        central_db,
        user_id=user_id,
        scan_active_non_english=scan_language,
    )


async def repair_broken_covers(
    central_db: Database,
    *,
    user_id: int | None = None,
    book_id: int | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Auto-repair missing or broken covers from embedded EPUBs or metadata verification."""
    user_pairs = _target_user_dbs(central_db, user_id=user_id)
    targets: list[tuple[int, Database, dict[str, Any]]] = []

    for user, udb in user_pairs:
        uid = int(user["id"])
        if book_id is not None:
            book = udb.get_book(int(book_id))
            if book:
                targets.append((uid, udb, book))
            continue
        for book in udb.list_books(limit=5000):
            if _inspect_cover_issue(book) is not None:
                targets.append((uid, udb, book))
                if len(targets) >= max(1, min(limit, 100)):
                    break

    repaired = 0
    failed = 0
    results: list[dict[str, Any]] = []

    async with httpx.AsyncClient() as client:
        for uid, udb, book in targets:
            bid = int(book["id"])
            new_cover = ""
            method = ""

            # Clear broken cover_url temporarily so ensure_epub_cover can extract fresh artwork
            temp_book = dict(book)
            temp_book["cover_url"] = ""
            if book.get("has_epub"):
                try:
                    extracted = await asyncio.to_thread(ensure_epub_cover, udb, temp_book)
                    if extracted:
                        new_cover = extracted
                        method = "epub_embedded"
                except Exception:
                    pass

            if not new_cover:
                try:
                    meta = await verify_and_enrich_book(
                        client,
                        title=str(book.get("title") or ""),
                        author=str(book.get("author") or ""),
                        isbn=str(book.get("isbn") or ""),
                    )
                    candidate = str(meta.get("cover_url") or "").strip()
                    if candidate:
                        try:
                            validate_cover_url(candidate)
                            udb.update_book(bid, {"cover_url": candidate})
                            new_cover = candidate
                            method = "catalog_lookup"
                        except CoverCacheError:
                            pass
                except Exception:
                    pass

            if new_cover:
                repaired += 1
                results.append(
                    {
                        "user_id": uid,
                        "book_id": bid,
                        "title": str(book.get("title") or ""),
                        "repaired": True,
                        "cover_url": new_cover,
                        "method": method,
                    }
                )
            else:
                failed += 1
                results.append(
                    {
                        "user_id": uid,
                        "book_id": bid,
                        "title": str(book.get("title") or ""),
                        "repaired": False,
                        "cover_url": "",
                        "method": "not_found",
                    }
                )

    return {
        "checked": len(targets),
        "repaired": repaired,
        "failed": failed,
        "results": results,
    }


def merge_duplicate_isbn_books(
    central_db: Database,
    *,
    user_id: int,
    keep_book_id: int,
    merge_book_ids: list[int],
) -> dict[str, Any]:
    """Safely merge duplicate ISBN book records into ``keep_book_id`` without losing data."""
    udb = get_user_db(central_db, int(user_id))
    keeper = udb.get_book(int(keep_book_id))
    if not keeper:
        raise ValueError("Target keeper book not found.")

    duplicates = [
        udb.get_book(int(mid))
        for mid in merge_book_ids
        if int(mid) != int(keep_book_id)
    ]
    valid_dups = [d for d in duplicates if d is not None]
    if not valid_dups:
        raise ValueError("No valid duplicate books specified to merge.")

    shelf_rank = {"read": 4, "currently-reading": 3, "to-read": 2, "dnf": 1, "dismissed": 0}
    patch: dict[str, Any] = {}

    merged_genres = list(keeper.get("genres") or [])
    merged_tropes = list(keeper.get("tropes") or [])
    merged_tags = list(keeper.get("custom_tags") or [])
    merged_read_dates = list(keeper.get("read_dates") or [])
    notes_parts = [str(keeper.get("notes") or "").strip()] if str(keeper.get("notes") or "").strip() else []

    best_shelf = str(keeper.get("shelf") or "to-read")
    best_rating = keeper.get("rating")
    best_spice = keeper.get("spice_rating")
    best_tears = keeper.get("tears_rating")
    best_progress = int(keeper.get("progress_pct") or 0)
    best_cover = str(keeper.get("cover_url") or "").strip()
    best_desc = str(keeper.get("description") or "").strip()
    best_date_read = str(keeper.get("date_read") or "").strip()
    best_date_started = str(keeper.get("date_started") or "").strip()
    best_epub_path = str(keeper.get("epub_path") or "").strip()
    best_series_name = str(keeper.get("series_name") or "").strip()
    best_series_pos = keeper.get("series_position")
    best_series_id = keeper.get("series_id")
    best_series_total = keeper.get("series_total")
    would_reread = bool(keeper.get("would_reread"))

    merged_ids: list[int] = []
    for dup in valid_dups:
        dup_id = int(dup["id"])
        merged_ids.append(dup_id)

        merged_genres = _merge_str_lists(merged_genres, dup.get("genres"))
        merged_tropes = _merge_str_lists(merged_tropes, dup.get("tropes"))
        merged_tags = _merge_str_lists(merged_tags, dup.get("custom_tags"))
        merged_read_dates = _merge_str_lists(merged_read_dates, dup.get("read_dates"))

        d_note = str(dup.get("notes") or "").strip()
        if d_note and d_note not in notes_parts:
            notes_parts.append(d_note)

        d_shelf = str(dup.get("shelf") or "to-read")
        if shelf_rank.get(d_shelf, 0) > shelf_rank.get(best_shelf, 0):
            best_shelf = d_shelf
        if dup.get("rating") is not None and (
            best_rating is None or float(dup["rating"]) > float(best_rating)
        ):
            best_rating = dup["rating"]
        if best_spice is None and dup.get("spice_rating") is not None:
            best_spice = dup["spice_rating"]
        if best_tears is None and dup.get("tears_rating") is not None:
            best_tears = dup["tears_rating"]
        best_progress = max(best_progress, int(dup.get("progress_pct") or 0))
        if not best_cover and str(dup.get("cover_url") or "").strip():
            best_cover = str(dup["cover_url"]).strip()
        if len(str(dup.get("description") or "").strip()) > len(best_desc):
            best_desc = str(dup["description"]).strip()
        if not best_date_read and str(dup.get("date_read") or "").strip():
            best_date_read = str(dup["date_read"]).strip()
        if not best_date_started and str(dup.get("date_started") or "").strip():
            best_date_started = str(dup["date_started"]).strip()
        if not best_series_name and str(dup.get("series_name") or "").strip():
            best_series_name = str(dup["series_name"]).strip()
            best_series_pos = dup.get("series_position")
            best_series_id = dup.get("series_id")
            best_series_total = dup.get("series_total")
        if dup.get("would_reread"):
            would_reread = True

        # Preserve EPUB link if keeper didn't have one
        dup_epub = str(dup.get("epub_path") or "").strip()
        if not best_epub_path and dup_epub:
            best_epub_path = dup_epub

        # Transfer highlights and reading progress before deleting duplicate row
        udb.reassign_reader_data(dup_id, int(keep_book_id))

    patch.update(
        {
            "shelf": best_shelf,
            "rating": best_rating,
            "spice_rating": best_spice,
            "tears_rating": best_tears,
            "would_reread": would_reread,
            "progress_pct": best_progress,
            "cover_url": best_cover,
            "description": best_desc,
            "date_read": best_date_read,
            "date_started": best_date_started,
            "genres": merged_genres,
            "tropes": merged_tropes,
            "custom_tags": merged_tags,
            "read_dates": merged_read_dates,
            "notes": "\n\n".join(notes_parts),
            "series_name": best_series_name,
            "series_position": best_series_pos,
            "series_id": best_series_id,
            "series_total": best_series_total,
        }
    )
    udb.update_book(int(keep_book_id), patch)
    if best_epub_path and best_epub_path != str(keeper.get("epub_path") or "").strip():
        udb.set_book_epub(int(keep_book_id), best_epub_path)

    for dup_id in merged_ids:
        udb.delete_book(dup_id)

    updated_keeper = udb.get_book(int(keep_book_id))
    return {
        "user_id": int(user_id),
        "kept_book_id": int(keep_book_id),
        "merged_book_ids": merged_ids,
        "merged_count": len(merged_ids),
        "book": updated_keeper,
    }


def repair_series_gap(
    central_db: Database,
    *,
    user_id: int,
    series_name: str,
    title: str,
    author: str = "",
    position: float | None = None,
    series_id: int | None = None,
    isbn: str = "",
    cover_url: str = "",
    action: str = "tbr",
) -> dict[str, Any]:
    """Add a missing series installment to TBR (linking shared EPUB if available) or Watchlist."""
    udb = get_user_db(central_db, int(user_id))
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Missing book title is required.")

    if action == "watchlist":
        item, _created = udb.upsert_watchlist_item(
            {
                "title": clean_title,
                "author": author.strip(),
                "isbn": isbn.strip(),
                "cover_url": cover_url.strip(),
                "series_name": series_name.strip(),
                "series_position": position,
                "series_id": series_id,
                "auto_download": True,
                "status": "watching",
            }
        )
        return {
            "user_id": int(user_id),
            "action": "watchlist",
            "title": clean_title,
            "watchlist_item_id": int(item["id"]),
            "book_id": None,
            "linked_shared_epub": False,
        }

    # Default: add to TBR and attach shared EPUB if one already exists in FOIR
    book, _ = udb.upsert_book(
        {
            "title": clean_title,
            "author": author.strip(),
            "isbn": isbn.strip(),
            "cover_url": cover_url.strip(),
            "shelf": "to-read",
            "series_name": series_name.strip(),
            "series_position": position,
            "series_id": series_id,
            "source_origin": "health-series-gap",
        }
    )
    linked_shared = False
    shared = central_db.find_shared_epub(title=clean_title, author=author, isbn=isbn)
    if shared and not book.get("has_epub"):
        rel_path = str(shared.get("rel_path") or "").strip()
        path = saved_epub_path(rel_path)
        if path and path.is_file():
            udb.set_book_epub(int(book["id"]), rel_path)
            linked_shared = True
    return {
        "user_id": int(user_id),
        "action": "tbr",
        "title": clean_title,
        "watchlist_item_id": None,
        "book_id": int(book["id"]),
        "linked_shared_epub": linked_shared,
    }


async def repair_formatting_issues(
    central_db: Database,
    *,
    user_id: int | None = None,
    book_id: int | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    """Auto-repair one or all repairable poorly formatted EPUBs and record trend improvements."""
    user_pairs = _target_user_dbs(central_db, user_id=user_id)
    targets: list[tuple[int, Database, dict[str, Any]]] = []

    for user, udb in user_pairs:
        uid = int(user["id"])
        if book_id is not None:
            book = udb.get_book(int(book_id))
            if book and book.get("has_epub"):
                targets.append((uid, udb, book))
            continue
        for book in udb.list_books(shelf="downloaded", limit=5000):
            report = udb.get_book_epub_quality(int(book["id"]))
            if report and report.get("status") != "ok" and report.get("repairable"):
                targets.append((uid, udb, book))
                if len(targets) >= max(1, min(limit, 100)):
                    break

    repaired_count = 0
    results: list[dict[str, Any]] = []

    for uid, udb, book in targets:
        bid = int(book["id"])
        rel_path = str(book.get("epub_path") or "").strip()
        path = saved_epub_path(rel_path)
        if not path or not path.is_file():
            continue
        epub_bytes = await asyncio.to_thread(path.read_bytes)
        repaired_bytes, res = await asyncio.to_thread(repair_epub_formatting, epub_bytes)
        before_score = res.before.score if res.before else 0
        after_score = res.after.score if res.after else before_score
        if res.repaired:
            temp_path = path.with_name(f".{path.name}.repair.part")
            try:
                await asyncio.to_thread(temp_path.write_bytes, repaired_bytes)
                os.replace(temp_path, path)
            finally:
                if temp_path.exists():
                    temp_path.unlink(missing_ok=True)
            after_dict = (
                res.after.to_dict()
                if res.after
                else analyze_epub_formatting(repaired_bytes).to_dict()
            )
            # Ensure a "before" baseline exists in history so trend deltas are accurate
            if res.before:
                central_db.record_epub_quality_history(
                    user_id=uid,
                    book_id=bid,
                    book_title=str(book.get("title") or ""),
                    epub_path=rel_path,
                    score=res.before.score,
                    status=res.before.status,
                    event_type="scan",
                    issues=list(res.before.issues[:4]),
                )
            udb.set_book_epub_quality(bid, after_dict, event_type="repair")
            for _u, other_db in list_all_user_dbs(central_db):
                if other_db.db_path != udb.db_path:
                    other_db.set_epub_quality_by_path(rel_path, after_dict)
            central_db.upsert_shared_epub(
                {
                    "rel_path": rel_path,
                    "title": str(book.get("title") or ""),
                    "author": str(book.get("author") or ""),
                    "size_bytes": len(repaired_bytes),
                }
            )
            await asyncio.to_thread(
                generate_initial_word_stats_sync, udb, bid, repaired_bytes
            )
            repaired_count += 1
        results.append(
            {
                "user_id": uid,
                "book_id": bid,
                "title": str(book.get("title") or ""),
                "repaired": bool(res.repaired),
                "before_score": before_score,
                "after_score": after_score,
                "merged_paragraphs": res.merged_paragraphs,
                "rejoined_hyphens": res.rejoined_hyphens,
                "removed_page_numbers": res.removed_page_numbers,
                "reason": res.reason,
            }
        )

    return {
        "checked": len(targets),
        "repaired": repaired_count,
        "results": results,
    }


def quarantine_non_english_epub(
    central_db: Database,
    *,
    user_id: int,
    book_id: int,
    detected_language: str = "",
    reason: str = "",
) -> dict[str, Any]:
    """Remove a non-English EPUB file from a book and queue it for one-click English re-grab."""
    udb = get_user_db(central_db, int(user_id))
    book = udb.get_book(int(book_id))
    if not book:
        raise ValueError("Book not found.")

    orig_filename = str(book.get("epub_filename") or "")
    lang = (detected_language or "").strip()
    detail = (reason or "").strip()

    if book.get("has_epub"):
        rel_path = str(book.get("epub_path") or "").strip()
        path = saved_epub_path(rel_path)
        if path and path.is_file() and (not lang or not detail):
            try:
                data = path.read_bytes()
                val = validate_epub(data, strict=False)
                if val.valid:
                    _ok, dlang, dreason = epub_matches_language(val, data, "english")
                    lang = lang or dlang
                    detail = detail or dreason
            except Exception:
                pass
        delete_saved_epub(udb, book)

    return central_db.upsert_removed_non_english(
        user_id=int(user_id),
        book_id=int(book_id),
        title=str(book.get("title") or ""),
        author=str(book.get("author") or ""),
        isbn=str(book.get("isbn") or ""),
        detected_language=lang or "foreign",
        original_filename=orig_filename,
        reason=detail or "Removed non-English EPUB edition.",
        revive_if_dismissed=True,
    )


async def regrab_english_for_removed_title(
    central_db: Database,
    item_id: int,
) -> dict[str, Any]:
    """Search configured EPUB sources for a verified English copy and save it to the library."""
    item = central_db.get_removed_non_english(int(item_id))
    if not item:
        raise ValueError("Removed non-English title record not found.")

    uid = int(item["user_id"])
    udb = get_user_db(central_db, uid)
    title = str(item.get("title") or "").strip()
    author = str(item.get("author") or "").strip()
    isbn = str(item.get("isbn") or "").strip()
    query = BookQuery(title=title, author=author, isbn=isbn)
    ordered = fetch_order_sources(udb)

    tried: list[dict[str, Any]] = []
    best_match: tuple[Any, Any, bytes, str, Any, Any] | None = None

    async with httpx.AsyncClient() as client:
        for src in ordered:
            try:
                options = await src.find_options(query, client, udb)
            except Exception as exc:
                tried.append({"source": src.source_id, "status": "error", "detail": str(exc)})
                continue
            if not options:
                tried.append({"source": src.source_id, "status": "no_match"})
                continue

            for opt in options[:4]:
                try:
                    epub_bytes, filename = await src.fetch_epub(
                        opt.file_id, opt.url, client, udb
                    )
                except Exception as exc:
                    tried.append(
                        {"source": src.source_id, "status": "download_failed", "detail": str(exc)}
                    )
                    continue

                validation = validate_epub(epub_bytes)
                if not validation.valid:
                    tried.append(
                        {"source": src.source_id, "status": "invalid_epub", "errors": validation.errors}
                    )
                    continue

                # Strict English verification!
                lang_ok, detected_lang, lang_reason = epub_matches_language(
                    validation, epub_bytes, "english"
                )
                if not lang_ok:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "language_mismatch",
                            "detected_language": detected_lang,
                            "detail": lang_reason,
                        }
                    )
                    continue

                cand_title = validation.title or opt.details or title
                cand_author = validation.creator or ""
                score = match_score(title, author, cand_title, cand_author)
                if not passes_strict_match(title, author, cand_title, cand_author) or (
                    validation.title
                    and not passes_strict_match(title, author, validation.title, validation.creator)
                ):
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "metadata_mismatch",
                            "score": round(score, 3),
                        }
                    )
                    continue

                quality = await asyncio.to_thread(analyze_epub_formatting, epub_bytes)
                if quality.is_unreadable:
                    tried.append(
                        {"source": src.source_id, "status": "image_only", "score": quality.score}
                    )
                    continue

                if quality.is_clean:
                    best_match = (src, opt, epub_bytes, filename, validation, quality)
                    break
                if best_match is None or quality.score > best_match[5].score:
                    best_match = (src, opt, epub_bytes, filename, validation, quality)

            if best_match is not None and best_match[5].is_clean:
                break

    if best_match is None:
        return {
            "success": False,
            "item": item,
            "book_id": item.get("book_id"),
            "source_name": "",
            "filename": "",
            "formatting_score": None,
            "message": "No verified English EPUB found across configured sources.",
            "tried": tried,
        }

    src, _opt, epub_bytes, filename, validation, quality = best_match
    patched_bytes, _ = maybe_patch_epub_for_book(
        udb,
        epub_bytes,
        title=validation.title or title,
        author=validation.creator or author,
    )
    library_book = resolve_book_for_library(
        udb,
        book_id=item.get("book_id"),
        title=title,
        author=author,
        epub_title=validation.title or "",
        epub_creator=validation.creator or "",
    )
    saved = save_epub_to_library(
        udb,
        library_book,
        patched_bytes,
        title=validation.title or title or library_book["title"],
        author=validation.creator or author or library_book["author"],
        fallback_filename=filename or "book.epub",
        quality_report=quality.to_dict(),
    )
    udb.set_book_epub_quality(int(saved["book_id"]), quality.to_dict(), event_type="regrab")
    try:
        ensure_epub_cover(udb, library_book, patched_bytes)
    except Exception:
        pass

    updated_item = central_db.update_removed_non_english(
        int(item_id),
        status="regrabbed",
        regrabbed_book_id=int(saved["book_id"]),
        regrabbed_source=src.display_name or src.source_id,
        regrabbed_at=_now_iso(),
    )
    return {
        "success": True,
        "item": updated_item or item,
        "book_id": int(saved["book_id"]),
        "source_name": src.display_name or src.source_id,
        "filename": str(saved["filename"]),
        "formatting_score": quality.score,
        "message": f"Re-grabbed verified English EPUB from {src.display_name or src.source_id} (formatting {quality.score}/100).",
        "tried": tried,
    }
