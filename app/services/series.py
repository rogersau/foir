"""Intelligent multi-layer book series detection, fuzzy matching, LLM ranking, and next-in-series lookup."""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from typing import Any

import httpx

from app.db import Database, get_effective_setting
from app.services.hardcover import (
    fetch_hardcover_series_books,
    is_hardcover_configured,
    search_hardcover_books,
)
from app.services.matching import normalize_text, text_score

_WORD_NUMS: dict[str, float] = {
    "zero": 0.0,
    "one": 1.0,
    "two": 2.0,
    "three": 3.0,
    "four": 4.0,
    "five": 5.0,
    "six": 6.0,
    "seven": 7.0,
    "eight": 8.0,
    "nine": 9.0,
    "ten": 10.0,
    "eleven": 11.0,
    "twelve": 12.0,
    "i": 1.0,
    "ii": 2.0,
    "iii": 3.0,
    "iv": 4.0,
    "v": 5.0,
    "vi": 6.0,
    "vii": 7.0,
    "viii": 8.0,
    "ix": 9.0,
    "x": 10.0,
}

_SERIES_NOISE_SUFFIXES = re.compile(
    r"\b(?:series|trilogy|duology|quartet|saga|chronicles|novels|books|cycle)\s*$",
    re.IGNORECASE,
)


def _parse_number(raw: str) -> float | None:
    s = (raw or "").strip().lower().lstrip("#")
    if not s:
        return None
    if s in _WORD_NUMS:
        return _WORD_NUMS[s]
    try:
        val = float(s)
        return val if 0.0 <= val <= 100.0 else None
    except ValueError:
        return None


def normalize_author(author: str) -> str:
    """Normalize 'Last, First' author strings like 'Tomforde, Liz' -> 'Liz Tomforde'.

    Preserves multi-author lists like 'Caroline Peckham, Susanne Valenti'.
    """
    raw = (author or "").strip()
    if not raw or "," not in raw:
        return raw
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) != 2:
        return raw
    left, right = parts
    left_words = left.split()
    right_words = right.split()
    # "Tomforde, Liz" or "Maas, Sarah J." -> left is 1 word (surname), right is 1-2 words (first/middle)
    if len(left_words) == 1 and 1 <= len(right_words) <= 2:
        # Avoid flipping "Name, Jr." or "Name, PhD"
        if right_words[0].rstrip(".").lower() in {"jr", "sr", "ii", "iii", "phd", "md"}:
            return raw
        return f"{right} {left}".strip()
    return raw


def clean_search_title(title: str) -> str:
    """Strip Z-Library / Goodreads series tags and promo clutter for cleaner catalog lookup."""
    t = (title or "").strip()
    # Strip trailing parentheticals containing series/edition hints
    t = re.sub(
        r"\s*\([^)]*(?:#\s*\d|book\s+\w+|vol\.?\s*\d|part\s+\d|trilogy|series|saga|edition|kindle)[^)]*\)\s*$",
        "",
        t,
        flags=re.IGNORECASE,
    )
    t = re.sub(r"\s*\[[^\]]*\]\s*$", "", t)
    # Strip leading "Series Name 05.0 - Actual Title"
    m_lead = re.match(r"^[A-Za-z][A-Za-z0-9\s'&:,-]{2,45}?\s+\d+(?:\.\d+)?\s*[-–—:]\s*(.+)$", t)
    if m_lead and len(m_lead.group(1).strip()) >= 3:
        t = m_lead.group(1).strip()
    # Strip trailing " - Series Name 01"
    m_trail = re.match(r"^(.+?)\s+[-–—]\s+[A-Za-z][A-Za-z0-9\s'&]{2,40}?\s+#?\d+(?:\.\d+)?\s*$", t)
    if m_trail and len(m_trail.group(1).strip()) >= 3:
        t = m_trail.group(1).strip()
    # Strip TikTok / promo subtitles after colon
    if ":" in t:
        head, tail = t.split(":", 1)
        if len(head.strip()) >= 3 and re.search(
            r"tiktok|bestsell|book\s+\w+|novel|series|trilogy|saga|edition|sizzling|bonus",
            tail,
            re.IGNORECASE,
        ):
            t = head.strip()
    return re.sub(r"\s+", " ", t).strip() or (title or "").strip()


def _clean_series_label(raw: str) -> str:
    s = re.sub(r"\s+", " ", (raw or "").strip(" -–—:,;|()[]")).strip()
    # Reject generic non-series phrases
    if len(s) < 2 or s.lower() in {"book", "novel", "edition", "kindle", "kindle edition", "paperback", "hardcover"}:
        return ""
    return s


def parse_series_from_title(title: str) -> tuple[str, float | None]:
    """Extract (series_name, position) from common Goodreads / Z-Library / Kindle title patterns."""
    raw = (title or "").strip()
    if not raw:
        return "", None

    num_pat = r"(?:#?\d+(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"

    # 1. Parenthetical: "Title (Series Name #4)" or "Title (Series Name, Book 2)" or "Title (Series Name Book One)"
    m = re.search(
        rf"\(([^()]+?)(?:,\s*|\s+)(?:book\s+|vol\.?\s*|part\s+|#)?({num_pat})\)\s*$",
        raw,
        re.IGNORECASE,
    )
    if m:
        s_name = _clean_series_label(m.group(1))
        pos = _parse_number(m.group(2))
        if s_name and pos is not None:
            return s_name, pos

    # 2. Leading "Series Name 05.0 - Book Title"
    m = re.match(
        r"^([A-Za-z][A-Za-z0-9\s'&]{2,45}?)\s+#?(\d+(?:\.\d+)?)\s*[-–—:]\s*(.+)$",
        raw,
    )
    if m and len(m.group(3).strip()) >= 3:
        s_name = _clean_series_label(m.group(1))
        pos = _parse_number(m.group(2))
        if s_name and pos is not None:
            return s_name, pos

    # 3. Trailing "Book Title - Series Name 01" or "Book Title - Series Name #5"
    m = re.match(
        r"^(.+?)\s+[-–—]\s+([A-Za-z][A-Za-z0-9\s'&]{2,45}?)\s+(?:book\s+|#)?(\d+(?:\.\d+)?)\s*$",
        raw,
        re.IGNORECASE,
    )
    if m and len(m.group(1).strip()) >= 3:
        s_name = _clean_series_label(m.group(2))
        pos = _parse_number(m.group(3))
        if s_name and pos is not None:
            return s_name, pos

    # 4. Colon subtitle: "Spark of the Everflame: The Kindred's Curse Saga, Book One"
    m = re.search(
        rf":\s*([^:()]+?)(?:,\s*|\s+)(?:book\s+|vol\.?\s*|#)({num_pat})\s*$",
        raw,
        re.IGNORECASE,
    )
    if m:
        s_name = _clean_series_label(m.group(1))
        pos = _parse_number(m.group(2))
        if s_name and pos is not None:
            return s_name, pos

    return "", None


def _series_canonical_key(name: str) -> str:
    """Fuzzy canonical key for unifying series variants like 'The Powerless Trilogy' == 'Powerless'."""
    s = (name or "").strip().lower()
    s = re.sub(r"^the\s+", "", s)
    s = _SERIES_NOISE_SUFFIXES.sub("", s).strip()
    return normalize_text(s)


def _score_candidate(
    book_title: str,
    book_author: str,
    candidate: dict[str, Any],
) -> float:
    """Compute a fuzzy match score in [0, 1] between a library book and a Hardcover candidate."""
    clean_q_title = clean_search_title(book_title)
    norm_q_author = normalize_author(book_author)
    cand_title = str(candidate.get("title") or "").strip()
    cand_author = normalize_author(str(candidate.get("author") or "").strip())

    # Compare both full title and main title before colon
    t_scores = [
        text_score(clean_q_title, cand_title),
        text_score(clean_q_title.split(":")[0].strip(), cand_title.split(":")[0].strip()),
    ]
    t_score = max(t_scores)

    if norm_q_author and cand_author:
        a_score = text_score(norm_q_author, cand_author)
        # Also check primary author only (before comma)
        first_q = norm_q_author.split(",")[0].strip()
        first_c = cand_author.split(",")[0].strip()
        a_score = max(a_score, text_score(first_q, first_c))
        # Strong penalty if authors clearly don't match
        if a_score < 0.35:
            return t_score * 0.45
        base = 0.68 * t_score + 0.32 * a_score
    else:
        base = t_score

    # Slight popularity tie-breaker for canonical English editions on Hardcover
    users = int(candidate.get("users_count") or 0)
    if users >= 100:
        base = min(1.0, base + 0.04)
    elif users >= 20:
        base = min(1.0, base + 0.02)
    return round(base, 4)


def _resolve_series_llm(db: Database) -> str:
    """Return configured LLM provider for intelligent ranking/clustering."""
    pref = (get_effective_setting(db, "llm_provider") or "auto").strip().lower()
    if pref in ("opencode", "ollama", "openai", "anthropic", "gemini"):
        return pref
    if pref == "none":
        return "none"
    # In auto mode, check OpenCode CLI, Ollama, then cloud keys
    from app.services.recommender import _resolve_opencode_bin

    if _resolve_opencode_bin(db):
        return "opencode"
    if (get_effective_setting(db, "ollama_model") or "").strip() and (
        get_effective_setting(db, "ollama_base_url") or ""
    ).strip():
        return "ollama"
    if (get_effective_setting(db, "openai_api_key") or "").strip():
        return "openai"
    if (get_effective_setting(db, "anthropic_api_key") or "").strip():
        return "anthropic"
    if (get_effective_setting(db, "gemini_api_key") or "").strip():
        return "gemini"
    return "none"


async def _call_series_llm(db: Database, system_prompt: str, user_prompt: str) -> Any | None:
    """Call configured LLM (including local Ollama) with JSON-friendly prompting; return parsed JSON or None."""
    provider = _resolve_series_llm(db)
    if provider == "none":
        return None
    try:
        from app.services.recommender import _call_llm, _extract_json_payload

        raw = await _call_llm(db, provider, system_prompt, user_prompt)
        return _extract_json_payload(raw)
    except Exception:
        return None


async def _llm_rank_candidate(
    db: Database,
    book_title: str,
    book_author: str,
    candidates: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Ask a small local or configured LLM to pick the true book match from ambiguous fuzzy candidates."""
    if not candidates:
        return None
    compact = [
        {
            "idx": i,
            "title": c.get("title") or "",
            "author": c.get("author") or "",
            "series": c.get("series_name") or "",
            "pos": c.get("series_position"),
            "year": c.get("published_year"),
        }
        for i, c in enumerate(candidates[:5])
    ]
    sys_prompt = (
        "You are an expert librarian matching a reader's messy book title to the exact catalog record. "
        "Reply ONLY with valid JSON: {\"match_idx\": <int or null>}."
    )
    user_prompt = (
        f"Reader's book: title={json.dumps(book_title)}, author={json.dumps(book_author)}\n"
        f"Candidates: {json.dumps(compact)}\n"
        "Pick the index of the exact same book (ignore edition/series suffixes in the reader's title). "
        "Return {\"match_idx\": null} if none are the same book."
    )
    parsed = await _call_series_llm(db, sys_prompt, user_prompt)
    if isinstance(parsed, dict):
        idx = parsed.get("match_idx")
        if isinstance(idx, int) and 0 <= idx < len(candidates):
            return candidates[idx]
    return None


async def _llm_infer_series_for_books(
    db: Database,
    books: list[dict[str, Any]],
) -> dict[int, tuple[str, float | None]]:
    """Ask a small local or configured LLM to identify canonical series + book numbers for unmatched books."""
    if not books:
        return {}
    items = [
        {
            "id": b["id"],
            "title": clean_search_title(b["title"]),
            "author": normalize_author(b.get("author") or ""),
        }
        for b in books[:20]
    ]
    sys_prompt = (
        "You are an expert librarian specializing in fiction book series (especially romance, romantasy, fantasy, and thrillers). "
        "For each book, if it belongs to a known published book series, return its canonical series name and book number (float, e.g. 1, 2, 0.5 for prequel novella). "
        "If it is a standalone novel or you are not confident, omit it or set series to empty string. "
        "Reply ONLY with a JSON array: [{\"id\": 123, \"series\": \"Series Name\", \"position\": 1}]."
    )
    user_prompt = f"Books:\n{json.dumps(items)}"
    parsed = await _call_series_llm(db, sys_prompt, user_prompt)
    if isinstance(parsed, dict):
        parsed = parsed.get("books") or parsed.get("results") or []
    if not isinstance(parsed, list):
        return {}

    valid_ids = {b["id"] for b in books}
    out: dict[int, tuple[str, float | None]] = {}
    for entry in parsed:
        if not isinstance(entry, dict):
            continue
        bid = entry.get("id")
        s_name = _clean_series_label(str(entry.get("series") or ""))
        if bid in valid_ids and s_name:
            pos = _parse_number(str(entry.get("position") or ""))
            out[int(bid)] = (s_name, pos)
    return out


def unify_library_series(db: Database) -> dict[str, int]:
    """Unify fuzzy-duplicate series names (e.g. 'The Powerless Trilogy' + 'Powerless') and normalize 'Last, First' authors."""
    all_books = db.list_books(limit=5000)
    authors_fixed = 0
    series_merged = 0

    # 1. Normalize "Last, First" authors cleanly
    for b in all_books:
        norm_a = normalize_author(b.get("author") or "")
        if norm_a and norm_a != (b.get("author") or ""):
            db.update_book(b["id"], {"author": norm_a})
            b["author"] = norm_a
            authors_fixed += 1

    # 2. Group existing series names by canonical key (scoped by primary author when available)
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for b in all_books:
        s_name = (b.get("series_name") or "").strip()
        if not s_name:
            continue
        s_key = _series_canonical_key(s_name)
        if not s_key:
            continue
        a_key = normalize_text((b.get("author") or "").split(",")[0])
        groups.setdefault((a_key, s_key), []).append(b)

    for (_a_key, _s_key), members in groups.items():
        distinct_names = {m["series_name"] for m in members}
        # Pick canonical series name: prefer one with Hardcover series_id, then most frequent, then shortest clean name
        with_hc = [m for m in members if m.get("series_id")]
        if with_hc:
            canonical_book = with_hc[0]
            canonical_name = canonical_book["series_name"]
            canonical_id = canonical_book.get("series_id")
            canonical_total = max((m.get("series_total") or 0 for m in members), default=0) or None
        else:
            counts: dict[str, int] = {}
            for m in members:
                counts[m["series_name"]] = counts.get(m["series_name"], 0) + 1
            canonical_name = sorted(
                counts.keys(),
                key=lambda n: (-counts[n], len(n)),
            )[0]
            canonical_id = None
            canonical_total = max((m.get("series_total") or 0 for m in members), default=0) or None

        if len(distinct_names) > 1:
            for old_name in distinct_names:
                if old_name != canonical_name:
                    db.rename_series(
                        old_name,
                        canonical_name,
                        series_id=canonical_id,
                        series_total=canonical_total,
                    )
                    series_merged += 1
        elif canonical_id or canonical_total:
            # Propagate series_id / series_total to siblings in same series
            for m in members:
                if (canonical_id and not m.get("series_id")) or (
                    canonical_total and not m.get("series_total")
                ):
                    db.update_book(
                        m["id"],
                        {
                            "series_id": canonical_id,
                            "series_total": canonical_total,
                        },
                    )

    return {"authors_fixed": authors_fixed, "series_merged": series_merged}


async def detect_library_series(
    db: Database,
    *,
    limit: int = 25,
    retry: bool = False,
) -> dict[str, Any]:
    """Run multi-layer series detection (Hardcover fuzzy + LLM ranking + title parser + unification)."""
    limit = max(1, min(limit, 50))
    if retry:
        db.reset_series_checks()

    candidates, total_before = db.list_books_needing_series(limit=limit)
    if not candidates:
        unify_stats = unify_library_series(db)
        return {
            "checked": 0,
            "matched": 0,
            "remaining": 0,
            "total_needing_before": 0,
            "llm_used": False,
            **unify_stats,
        }

    hardcover_ok = is_hardcover_configured(db)
    llm_provider = _resolve_series_llm(db)
    llm_used = False
    matched = 0
    unmatched_for_llm: list[dict[str, Any]] = []
    series_ids_to_cache: set[int] = set()
    sem = asyncio.Semaphore(5)

    async def process_one(client: httpx.AsyncClient, book: dict[str, Any]) -> None:
        nonlocal matched, llm_used
        async with sem:
            norm_author = normalize_author(book.get("author") or "")
            parsed_name, parsed_pos = parse_series_from_title(book["title"])
            clean_title = clean_search_title(book["title"])

            hc_match: dict[str, Any] | None = None
            if hardcover_ok:
                q = f"{clean_title} {norm_author.split(',')[0]}".strip()
                hits = await search_hardcover_books(db, q, limit=6, client=client)
                if not hits and clean_title != book["title"]:
                    hits = await search_hardcover_books(db, clean_title, limit=6, client=client)

                if hits:
                    scored = sorted(
                        ((_score_candidate(book["title"], norm_author, h), h) for h in hits),
                        key=lambda x: x[0],
                        reverse=True,
                    )
                    best_score, best_hit = scored[0]
                    if best_score >= 0.78:
                        hc_match = best_hit
                    elif best_score >= 0.42 and llm_provider != "none":
                        # Ambiguous fuzzy zone — ask local/configured LLM to pick intelligently
                        llm_used = True
                        hc_match = await _llm_rank_candidate(
                            db, book["title"], norm_author, [h for _, h in scored[:5]]
                        )
                    elif best_score >= 0.62 and parsed_name:
                        # Title already hints at a series; accept fuzzy hit if series name aligns
                        if best_hit.get("series_name") and (
                            _series_canonical_key(best_hit["series_name"])
                            == _series_canonical_key(parsed_name)
                        ):
                            hc_match = best_hit

            if hc_match and hc_match.get("series_name"):
                db.apply_book_series(
                    book["id"],
                    series_name=hc_match["series_name"],
                    series_position=(
                        hc_match.get("series_position")
                        if hc_match.get("series_position") is not None
                        else parsed_pos
                    ),
                    series_id=hc_match.get("series_id"),
                    series_total=hc_match.get("series_total"),
                    author=norm_author if norm_author != book.get("author") else None,
                    cover_url=hc_match.get("cover_url") or None,
                )
                if hc_match.get("series_id"):
                    series_ids_to_cache.add(int(hc_match["series_id"]))
                matched += 1
                return

            # If Hardcover matched cleanly as a standalone (high confidence, no series) and title has no series hint
            if hc_match and not parsed_name:
                if norm_author and norm_author != book.get("author"):
                    db.update_book(book["id"], {"author": norm_author})
                db.mark_book_series_checked(book["id"])
                return

            # Fallback 1: Title pattern parser
            if parsed_name:
                db.apply_book_series(
                    book["id"],
                    series_name=parsed_name,
                    series_position=parsed_pos,
                    author=norm_author if norm_author != book.get("author") else None,
                )
                matched += 1
                return

            # Fallback 2: Queue for batch LLM inference if an LLM is configured
            unmatched_for_llm.append(book)

    async with httpx.AsyncClient(timeout=20.0) as client:
        await asyncio.gather(*(process_one(client, b) for b in candidates))

        # Batch LLM inference for books Hardcover & title parser couldn't place
        if unmatched_for_llm:
            if llm_provider != "none":
                llm_used = True
                inferred = await _llm_infer_series_for_books(db, unmatched_for_llm)
                for b in unmatched_for_llm:
                    if b["id"] in inferred:
                        s_name, s_pos = inferred[b["id"]]
                        db.apply_book_series(
                            b["id"],
                            series_name=s_name,
                            series_position=s_pos,
                        )
                        matched += 1
                    else:
                        db.mark_book_series_checked(b["id"])
            else:
                for b in unmatched_for_llm:
                    db.mark_book_series_checked(b["id"])

        # Pre-warm series cache for newly discovered Hardcover series (bounded concurrency)
        if hardcover_ok and series_ids_to_cache:
            async def cache_one(sid: int) -> None:
                key = f"hc:{sid}"
                if db.get_series_cache(key):
                    return
                async with sem:
                    info = await fetch_hardcover_series_books(db, sid, client=client)
                    if info and info.get("books"):
                        db.upsert_series_cache(
                            key,
                            info["series_name"],
                            info["books"],
                            series_id=sid,
                        )

            await asyncio.gather(*(cache_one(sid) for sid in list(series_ids_to_cache)[:10]))

    unify_stats = unify_library_series(db)
    _, remaining = db.list_books_needing_series(limit=1)

    return {
        "checked": len(candidates),
        "matched": matched,
        "remaining": max(0, remaining),
        "total_needing_before": total_before,
        "llm_used": llm_used,
        "llm_provider": llm_provider,
        **unify_stats,
    }


async def get_or_fetch_series_catalog(
    db: Database,
    series_name: str,
    series_id: int | None = None,
) -> dict[str, Any]:
    """Return cached canonical series book list, fetching from Hardcover if needed."""
    cache_key = f"hc:{series_id}" if series_id else f"name:{_series_canonical_key(series_name)}"
    cached = db.get_series_cache(cache_key)
    if cached and cached.get("books"):
        return cached

    if not is_hardcover_configured(db):
        return {"series_key": cache_key, "series_id": series_id, "series_name": series_name, "books": []}

    async with httpx.AsyncClient(timeout=20.0) as client:
        resolved_id = series_id
        if not resolved_id:
            # Find a book in this series from Hardcover search to get its series_id
            hits = await search_hardcover_books(db, series_name, limit=6, client=client)
            target_key = _series_canonical_key(series_name)
            for h in hits:
                if h.get("series_id") and _series_canonical_key(h.get("series_name") or "") == target_key:
                    resolved_id = int(h["series_id"])
                    break
            if not resolved_id:
                for h in hits:
                    if h.get("series_id"):
                        resolved_id = int(h["series_id"])
                        break

        if resolved_id:
            info = await fetch_hardcover_series_books(db, resolved_id, client=client)
            if info and info.get("books"):
                hc_key = f"hc:{resolved_id}"
                db.upsert_series_cache(
                    hc_key,
                    info["series_name"],
                    info["books"],
                    series_id=resolved_id,
                )
                return {
                    "series_key": hc_key,
                    "series_id": resolved_id,
                    "series_name": info["series_name"],
                    "books": info["books"],
                }

    return {"series_key": cache_key, "series_id": series_id, "series_name": series_name, "books": []}


def compute_missing_and_next(
    owned_books: list[dict[str, Any]],
    catalog_books: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Compare owned books against canonical series catalog to find missing books and the next book to read."""
    if not catalog_books:
        # Even without external catalog, see if there's an unread TBR book in the owned list
        unread = [b for b in owned_books if b.get("shelf") in ("to-read", "currently-reading")]
        if unread:
            nxt = unread[0]
            return [], {
                "title": nxt["title"],
                "author": nxt.get("author") or "",
                "position": nxt.get("series_position"),
                "cover_url": nxt.get("cover_url") or "",
                "in_library": True,
                "shelf": nxt.get("shelf"),
                "book_id": nxt["id"],
                "upcoming": False,
            }
        return [], None

    today_str = date.today().isoformat()
    owned_positions: set[float] = set()
    owned_clean_titles: list[str] = []
    for b in owned_books:
        if b.get("series_position") is not None:
            owned_positions.add(round(float(b["series_position"]), 2))
        owned_clean_titles.append(clean_search_title(b.get("title") or ""))

    missing: list[dict[str, Any]] = []
    for cb in catalog_books:
        c_pos = round(float(cb["position"]), 2) if cb.get("position") is not None else None
        c_title = cb.get("title") or ""
        is_owned = False
        if c_pos is not None and c_pos in owned_positions:
            is_owned = True
        else:
            for ot in owned_clean_titles:
                if text_score(ot, c_title) >= 0.78:
                    is_owned = True
                    break
        if not is_owned:
            rel = str(cb.get("release_date") or "").strip()
            upcoming = bool(rel and len(rel) >= 10 and rel > today_str)
            missing.append(
                {
                    "title": c_title,
                    "author": cb.get("author") or "",
                    "position": cb.get("position"),
                    "release_date": rel,
                    "published_year": cb.get("published_year"),
                    "page_count": cb.get("page_count"),
                    "cover_url": cb.get("cover_url") or "",
                    "in_library": False,
                    "upcoming": upcoming,
                }
            )

    # Determine the best "Next up" book:
    # 1. Highest read position -> find the next book after it (either on TBR or missing & released)
    read_positions = [
        float(b["series_position"])
        for b in owned_books
        if b.get("shelf") == "read" and b.get("series_position") is not None
    ]
    max_read = max(read_positions) if read_positions else 0.0

    # Collect unread owned + released missing, ordered by position
    candidates_next: list[tuple[float, dict[str, Any]]] = []
    for b in owned_books:
        if b.get("shelf") in ("to-read", "currently-reading"):
            pos = float(b["series_position"]) if b.get("series_position") is not None else 999.0
            candidates_next.append(
                (
                    pos,
                    {
                        "title": b["title"],
                        "author": b.get("author") or "",
                        "position": b.get("series_position"),
                        "cover_url": b.get("cover_url") or "",
                        "in_library": True,
                        "shelf": b.get("shelf"),
                        "book_id": b["id"],
                        "upcoming": False,
                    },
                )
            )
    for m in missing:
        if m["upcoming"]:
            continue
        pos = float(m["position"]) if m.get("position") is not None else 999.0
        # Prefer primary integer books over 0.5 novellas if primary exists, unless specifically next
        candidates_next.append((pos, m))

    candidates_next.sort(key=lambda x: x[0])
    # First pick the earliest candidate with position > max_read, else earliest candidate overall
    next_book = next((c for pos, c in candidates_next if pos > max_read), None)
    if next_book is None and candidates_next:
        next_book = candidates_next[0][1]

    return missing, next_book


def build_series_overview(db: Database, shelf: str | None = None) -> list[dict[str, Any]]:
    """Build grouped series summaries from the user's library plus cached missing/next books."""
    all_books = db.list_books(limit=5000)
    caches = db.list_series_caches()

    by_series: dict[str, list[dict[str, Any]]] = {}
    for b in all_books:
        s_name = (b.get("series_name") or "").strip()
        if not s_name:
            continue
        by_series.setdefault(s_name.lower(), []).append(b)

    groups: list[dict[str, Any]] = []
    for _key, books in by_series.items():
        # Sort books in reading order (position ascending, then title)
        books.sort(
            key=lambda x: (
                x["series_position"] is None,
                x["series_position"] if x["series_position"] is not None else 9999.0,
                (x.get("title") or "").lower(),
            )
        )
        display_name = books[0]["series_name"]
        author = next((b["author"] for b in books if b.get("author")), "")
        series_id = next((b["series_id"] for b in books if b.get("series_id")), None)
        series_total = max((b.get("series_total") or 0 for b in books), default=0) or None

        cache_entry = None
        if series_id:
            cache_entry = caches.get(f"hc:{series_id}")
        if not cache_entry:
            cache_entry = caches.get(f"name:{_series_canonical_key(display_name)}")
        catalog_books = cache_entry["books"] if cache_entry else []

        missing, next_book = compute_missing_and_next(books, catalog_books)

        # If filtering by a specific shelf, only include series that have at least one book on that shelf
        if shelf == "downloaded":
            visible_books = [b for b in books if b.get("epub_path")]
        elif shelf and shelf != "all":
            visible_books = [b for b in books if b["shelf"] == shelf]
        else:
            visible_books = books
        if not visible_books:
            continue

        read_count = sum(1 for b in books if b["shelf"] == "read")
        tbr_count = sum(1 for b in books if b["shelf"] == "to-read")
        reading_count = sum(1 for b in books if b["shelf"] == "currently-reading")

        from app.services.artwork import get_series_banner_url, series_slug

        groups.append(
            {
                "series_name": display_name,
                "series_slug": series_slug(display_name),
                "banner_url": get_series_banner_url(display_name),
                "series_id": series_id,
                "series_total": series_total or (len(catalog_books) if catalog_books else None),
                "author": author,
                "owned_count": len(books),
                "read_count": read_count,
                "tbr_count": tbr_count,
                "reading_count": reading_count,
                "books": visible_books,
                "all_owned_ids": [b["id"] for b in books],
                "missing_books": missing,
                "next_book": next_book,
                "has_catalog": bool(catalog_books),
            }
        )

    # Sort series groups: multi-book series first, then by owned count desc, then alphabetically
    groups.sort(key=lambda g: (-g["owned_count"], g["series_name"].lower()))
    return groups
