"""Taste profile computation and Year-in-Review stats from reading history and preferences."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from app.db import Database, get_effective_setting
from app.models import TasteProfileOut, TasteProfilePreferences

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _parse_year_month(date_str: str) -> tuple[int | None, int | None]:
    """Parse YYYY-MM-DD, YYYY/MM/DD, or YYYY from Goodreads/Amazon date_read strings."""
    s = (date_str or "").strip()
    if not s:
        return None, None
    m = re.match(r"^(19\d{2}|20\d{2})(?:[-/](\d{1,2}))?", s)
    if not m:
        return None, None
    year = int(m.group(1))
    month = int(m.group(2)) if m.group(2) else None
    if month is not None and not (1 <= month <= 12):
        month = None
    return year, month


def _build_year_in_review(
    read_books: list[dict[str, Any]], requested_year: int | None = None
) -> dict[str, Any]:
    """Build Year-in-Review reading statistics from read books' date_read values."""
    by_year: dict[int, list[tuple[dict[str, Any], int | None]]] = defaultdict(list)
    for b in read_books:
        y, m = _parse_year_month(b.get("date_read") or "")
        if y is not None:
            by_year[y].append((b, m))

    available_years = sorted(by_year.keys(), reverse=True)
    current_year = datetime.now().year

    if requested_year and requested_year in by_year:
        target_year = requested_year
    elif current_year in by_year:
        target_year = current_year
    elif available_years:
        target_year = available_years[0]
    else:
        target_year = current_year

    entries = by_year.get(target_year, [])
    books_in_year = [b for b, _ in entries]
    pages_read = sum((b.get("page_count") or 0) for b in books_in_year)
    rated = [b["rating"] for b in books_in_year if b.get("rating") is not None]
    avg_rating = round(sum(rated) / len(rated), 2) if rated else None
    spiced = [b["spice_rating"] for b in books_in_year if b.get("spice_rating") is not None]
    avg_spice = round(sum(spiced) / len(spiced), 2) if spiced else None

    monthly = [0] * 12
    for _, month in entries:
        if month is not None:
            monthly[month - 1] += 1

    author_counts = Counter(b["author"] for b in books_in_year if b.get("author"))
    top_author_pair = author_counts.most_common(1)
    top_author = (
        {"author": top_author_pair[0][0], "count": top_author_pair[0][1]}
        if top_author_pair
        else None
    )

    hall_of_fame = [
        {
            "id": b["id"],
            "title": b["title"],
            "author": b["author"],
            "rating": b["rating"],
            "spice_rating": b.get("spice_rating"),
            "cover_url": b["cover_url"],
            "date_read": b["date_read"],
        }
        for b in books_in_year
        if (b.get("rating") or 0) >= 5
    ][:8]

    return {
        "year": target_year,
        "available_years": available_years or [current_year],
        "books_read": len(books_in_year),
        "pages_read": pages_read,
        "avg_rating": avg_rating,
        "avg_spice": avg_spice,
        "top_author": top_author,
        "hall_of_fame": hall_of_fame,
        "monthly": [
            {"month": MONTH_LABELS[i], "count": monthly[i]} for i in range(12)
        ],
    }


def build_taste_profile(db: Database, year: int | None = None) -> TasteProfileOut:
    """Aggregate reading history + saved preferences into a structured taste profile."""
    books = db.list_books(limit=5000)
    prefs_dict, ai_summary = db.get_profile_prefs()
    prefs = TasteProfilePreferences(**prefs_dict) if prefs_dict else TasteProfilePreferences()
    reader_name = (get_effective_setting(db, "reader_name") or "").strip()

    read_books = [b for b in books if b["shelf"] == "read"]
    tbr_books = [b for b in books if b["shelf"] == "to-read"]
    reading_books = [b for b in books if b["shelf"] == "currently-reading"]
    dnf_books = [b for b in books if b["shelf"] in ("dnf", "dismissed")]

    rated = [b for b in read_books if b["rating"] is not None]
    avg_rating = (
        round(sum(b["rating"] for b in rated) / len(rated), 2) if rated else None
    )
    total_pages_read = sum((b.get("page_count") or 0) for b in read_books)

    # Top authors weighted by count + star ratings
    author_books: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for b in read_books:
        if b["author"]:
            author_books[b["author"]].append(b)

    author_scores: list[dict[str, Any]] = []
    for author, blist in author_books.items():
        ratings = [b["rating"] for b in blist if b["rating"] is not None]
        avg_a = round(sum(ratings) / len(ratings), 2) if ratings else None
        weight = len(blist) * (avg_a if avg_a is not None else 3.8)
        if avg_a is not None and avg_a < 3.0:
            continue
        author_scores.append(
            {
                "author": author,
                "count": len(blist),
                "avg_rating": avg_a,
                "score": round(weight, 2),
            }
        )
    author_scores.sort(key=lambda x: (x["score"], x["count"]), reverse=True)

    loved = [b for b in read_books if (b["rating"] or 0) >= 4]
    loved.sort(key=lambda b: (b["rating"] or 0, b["date_read"] or b["updated_at"]), reverse=True)
    if not loved and read_books:
        loved = read_books[:15]

    disliked = [
        b
        for b in books
        if b["shelf"] in ("dnf", "dismissed")
        or (b["rating"] is not None and b["rating"] <= 2)
    ]

    genre_counter: Counter[str] = Counter()
    for b in loved or read_books:
        for g in (b["genres"] or []) + (b["tropes"] or []):
            cleaned = g.strip()
            if cleaned:
                genre_counter[cleaned] += 1

    top_genres = [
        {"name": name, "count": cnt}
        for name, cnt in genre_counter.most_common(12)
    ]

    series_names = {
        (b.get("series_name") or "").strip().lower()
        for b in books
        if (b.get("series_name") or "").strip()
    }

    return TasteProfileOut(
        preferences=prefs,
        ai_summary=ai_summary,
        reader_name=reader_name,
        stats={
            "total_books": len(books),
            "read": len(read_books),
            "to_read": len(tbr_books),
            "currently_reading": len(reading_books),
            "dnf_or_dismissed": len(dnf_books),
            "rated": len(rated),
            "avg_rating": avg_rating,
            "total_pages_read": total_pages_read,
            "series_count": len(series_names),
        },
        year_in_review=_build_year_in_review(read_books, requested_year=year),
        top_authors=author_scores[:12],
        loved_books=[
            {
                "id": b["id"],
                "title": b["title"],
                "author": b["author"],
                "rating": b["rating"],
                "spice_rating": b.get("spice_rating"),
                "tears_rating": b.get("tears_rating"),
                "would_reread": bool(b.get("would_reread")),
                "notes": (b.get("notes") or "")[:160],
                "cover_url": b["cover_url"],
            }
            for b in loved[:15]
        ],
        disliked_books=[
            {
                "id": b["id"],
                "title": b["title"],
                "author": b["author"],
                "rating": b["rating"],
                "shelf": b["shelf"],
                "dnf_type": b.get("dnf_type") or "",
                "dnf_reason": (b.get("dnf_reason") or "")[:120],
                "notes": (b.get("notes") or "")[:120],
            }
            for b in disliked[:10]
        ],
        top_genres=top_genres,
    )


def format_profile_for_prompt(profile: TasteProfileOut) -> str:
    """Produce a concise summary of the reader's taste profile for LLM prompts."""
    lines: list[str] = []
    if profile.loved_books:
        loved_parts: list[str] = []
        for b in profile.loved_books[:12]:
            bits: list[str] = []
            if b.get("rating"):
                bits.append(f"{b['rating']}★")
            if b.get("spice_rating") is not None:
                bits.append(f"{b['spice_rating']}🌶️")
            if b.get("would_reread"):
                bits.append("would re-read")
            tag_str = f" ({', '.join(bits)})" if bits else ""
            note = (b.get("notes") or "").strip()
            note_str = f' — note: "{note[:90]}"' if note else ""
            loved_parts.append(f'"{b["title"]}" by {b["author"]}{tag_str}{note_str}')
        lines.append(f"Books she loved: {'; '.join(loved_parts)}")
    if profile.top_authors:
        authors_str = ", ".join(a["author"] for a in profile.top_authors[:8])
        lines.append(f"Favorite authors from history: {authors_str}")
    if profile.preferences.favorite_authors:
        lines.append(
            f"Explicit favorite authors: {', '.join(profile.preferences.favorite_authors)}"
        )
    if profile.preferences.favorite_tropes:
        lines.append(
            f"All-time favorite tropes: {', '.join(profile.preferences.favorite_tropes)}"
        )
    if profile.top_genres:
        lines.append(
            f"Frequent genres/shelves: {', '.join(g['name'] for g in profile.top_genres[:8])}"
        )
    if profile.disliked_books:
        dis_parts: list[str] = []
        for b in profile.disliked_books[:8]:
            reason = (b.get("dnf_reason") or b.get("notes") or "").strip()
            suffix = f" ({b['dnf_type']} DNF: {reason[:80]})" if reason and b.get("dnf_type") else (f" ({reason[:80]})" if reason else "")
            dis_parts.append(f'"{b["title"]}" by {b["author"]}{suffix}')
        lines.append(f"Disliked / DNF books (avoid similar vibes): {'; '.join(dis_parts)}")
    avoid_all = list(
        dict.fromkeys(
            (profile.preferences.avoid_tropes or [])
            + (profile.preferences.avoid_warnings or [])
        )
    )
    if avoid_all:
        lines.append(
            f"Hard NOs / avoid tropes & content warnings: {', '.join(avoid_all)}"
        )
    if profile.preferences.preferred_spice != "any":
        lines.append(f"Preferred spice level: {profile.preferences.preferred_spice}")
    if profile.preferences.preferred_pacing != "any":
        lines.append(f"Preferred pacing: {profile.preferences.preferred_pacing}")
    if profile.preferences.preferred_length != "any":
        lines.append(f"Preferred book length: {profile.preferences.preferred_length}")
    if profile.preferences.extra_notes:
        lines.append(f"Reader notes: {profile.preferences.extra_notes}")
    return "\n".join(lines)
