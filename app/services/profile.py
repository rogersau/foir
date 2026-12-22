"""Taste profile computation, author/genre cleanup, trope counts, and Year-in-Review stats."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any

from app.db import Database, TROPE_COUNT_ALIASES, get_effective_setting
from app.models import TasteProfileOut, TasteProfilePreferences
from app.services.metadata import is_generic_genre_tag, is_junk_genre_tag

MONTH_LABELS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

_AUTHOR_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "phd", "md", "esq"})
_SURNAME_PARTICLES = frozenset({"le", "la", "de", "del", "di", "da", "van", "von", "st", "st.", "mc", "mac"})


def _author_tokens(name: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (name or "").lower())


def _is_same_author_person(a: str, b: str) -> bool:
    """True when two single-author strings refer to the same person (e.g. 'Julie Saman' vs 'J. Saman')."""
    ta = _author_tokens(a)
    tb = _author_tokens(b)
    if not ta or not tb:
        return False
    if ta == tb:
        return True
    if len(ta) < 2 or len(tb) < 2:
        return False
    # Must share the exact same surname (last token)
    if ta[-1] != tb[-1]:
        return False
    ga, gb = ta[:-1], tb[:-1]
    # Exact prefix/subset of given names (e.g. 'Sarah Maas' vs 'Sarah J. Maas')
    if ga[0] == gb[0] and (set(ga) <= set(gb) or set(gb) <= set(ga)):
        return True
    # Initial match on first name (e.g. 'J. Saman' vs 'Julie Saman', or 'S. J. Maas' vs 'Sarah J. Maas')
    if (len(ga[0]) == 1 and gb[0].startswith(ga[0])) or (
        len(gb[0]) == 1 and ga[0].startswith(gb[0])
    ):
        # If both have middle tokens, verify middle token initials agree too
        if len(ga) >= 2 and len(gb) >= 2:
            if not (ga[1][0] == gb[1][0]):
                return False
        return True
    return False


def _split_and_clean_authors(raw: str) -> list[str]:
    """Parse messy author strings into a deduplicated list of clean 'First Last' names."""
    s = " ".join((raw or "").split()).strip()
    if not s:
        return []

    # Strip bracketed duplicates like "Kate Meader [Meader, Kate]"
    without_brackets = re.sub(r"\s*\[[^\]]*\]", "", s).strip()
    if without_brackets:
        s = without_brackets
    else:
        s = s.strip("[] ").strip()
    if not s:
        return []

    # Split top-level co-author separators: ';' first, then '&' / 'and' (including Oxford comma)
    raw_chunks: list[str] = []
    for semi_part in s.split(";"):
        semi_part = semi_part.strip()
        if not semi_part:
            continue
        for sub in re.split(r"\s*(?:,\s*(?:&|and)\s+|\s+(?:&|and)\s+)", semi_part, flags=re.IGNORECASE):
            sub = sub.strip(" ,")
            if sub:
                raw_chunks.append(sub)

    parsed: list[str] = []
    for chunk in raw_chunks:
        if "," not in chunk:
            parsed.append(chunk)
            continue
        parts = [p.strip() for p in chunk.split(",") if p.strip()]
        if not parts:
            continue
        if len(parts) == 1:
            parsed.append(parts[0])
            continue

        i = 0
        while i < len(parts):
            cur = parts[i]
            cur_words = cur.split()
            if i + 1 < len(parts):
                nxt = parts[i + 1]
                nxt_words = nxt.split()
                nxt_first_clean = nxt_words[0].rstrip(".").lower() if nxt_words else ""
                # Keep name suffixes attached ("Martin Luther King, Jr.")
                if nxt_first_clean in _AUTHOR_SUFFIXES and len(nxt_words) <= 2:
                    parsed.append(f"{cur}, {nxt}")
                    i += 2
                    continue
                # Pair "Last, First [Middle]" (including compound surnames like "Le Guin, Ursula K.")
                is_single_surname = len(cur_words) == 1
                is_particle_surname = (
                    len(cur_words) == 2 and cur_words[0].lower() in _SURNAME_PARTICLES
                )
                if (is_single_surname or is_particle_surname) and 1 <= len(nxt_words) <= 3:
                    parsed.append(f"{nxt} {cur}".strip())
                    i += 2
                    continue
            parsed.append(cur)
            i += 1

    # Deduplicate exact & initial-variant repeats within the same book's author list
    deduped: list[str] = []
    for name in parsed:
        cleaned = re.sub(r"\s+", " ", name).strip(" ,;")
        if not cleaned:
            continue
        matched_idx: int | None = None
        for idx, existing in enumerate(deduped):
            if _is_same_author_person(existing, cleaned):
                matched_idx = idx
                break
        if matched_idx is not None:
            # Prefer the fuller/more complete name (more alphabetic chars)
            existing = deduped[matched_idx]
            existing_alpha = sum(c.isalpha() for c in existing)
            cleaned_alpha = sum(c.isalpha() for c in cleaned)
            if cleaned_alpha > existing_alpha:
                deduped[matched_idx] = cleaned
        else:
            deduped.append(cleaned)

    return deduped


def normalize_author_display(raw: str) -> str:
    """Return a clean reader-friendly author string with brackets/duplicates/separators normalized."""
    authors = _split_and_clean_authors(raw)
    if not authors:
        return ""
    if len(authors) == 1:
        return authors[0]
    if len(authors) == 2:
        return f"{authors[0]} & {authors[1]}"
    return ", ".join(authors[:-1]) + f" & {authors[-1]}"


def author_group_key(raw: str) -> str:
    """Return a canonical grouping key unifying co-author separators and formatting variants."""
    authors = _split_and_clean_authors(raw)
    if not authors:
        return ""
    keys = sorted(" ".join(_author_tokens(a)) for a in authors if _author_tokens(a))
    return "|".join(keys)


def _pick_display_name(display_counts: Counter[str]) -> str:
    """Pick the most frequent clean display name (tie-breaking on fuller punctuation/length)."""
    if not display_counts:
        return ""
    return sorted(
        display_counts.items(),
        key=lambda kv: (kv[1], "." in kv[0], len(kv[0]), kv[0].lower()),
        reverse=True,
    )[0][0]


def _pick_genre_display(casing_counts: Counter[str]) -> str:
    """Pick the nicest display casing for a genre/trope tag."""
    if not casing_counts:
        return ""
    return sorted(
        casing_counts.items(),
        key=lambda kv: (not (kv[0].islower() or kv[0].isupper()), kv[1], kv[0]),
        reverse=True,
    )[0][0]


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

    author_key_counts: Counter[str] = Counter()
    author_key_displays: dict[str, Counter[str]] = defaultdict(Counter)
    for b in books_in_year:
        raw_author = b.get("author") or ""
        gkey = author_group_key(raw_author)
        if not gkey:
            continue
        author_key_counts[gkey] += 1
        disp = normalize_author_display(raw_author)
        if disp:
            author_key_displays[gkey][disp] += 1

    top_author_pair = author_key_counts.most_common(1)
    top_author = (
        {
            "author": _pick_display_name(author_key_displays[top_author_pair[0][0]]),
            "count": top_author_pair[0][1],
        }
        if top_author_pair
        else None
    )

    hall_of_fame = [
        {
            "id": b["id"],
            "title": b["title"],
            "author": normalize_author_display(b.get("author") or ""),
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

    # Top authors grouped by canonical key (deduplicating separators, brackets & reversed lists)
    author_books: dict[str, list[dict[str, Any]]] = defaultdict(list)
    author_displays: dict[str, Counter[str]] = defaultdict(Counter)
    for b in read_books:
        raw_author = b.get("author") or ""
        gkey = author_group_key(raw_author)
        if not gkey:
            continue
        author_books[gkey].append(b)
        disp = normalize_author_display(raw_author)
        if disp:
            author_displays[gkey][disp] += 1

    author_scores: list[dict[str, Any]] = []
    for gkey, blist in author_books.items():
        ratings = [b["rating"] for b in blist if b["rating"] is not None]
        avg_a = round(sum(ratings) / len(ratings), 2) if ratings else None
        weight = len(blist) * (avg_a if avg_a is not None else 3.8)
        if avg_a is not None and avg_a < 3.0:
            continue
        author_scores.append(
            {
                "author": _pick_display_name(author_displays[gkey]),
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

    # Frequent genres across ALL read books (giving 4-5★ books 2x ranking weight, excluding <=2★)
    genre_source_books = [
        b for b in read_books if b.get("rating") is None or b["rating"] >= 3
    ] or read_books

    specific_counts: Counter[str] = Counter()
    specific_weights: Counter[str] = Counter()
    specific_casings: dict[str, Counter[str]] = defaultdict(Counter)
    generic_counts: Counter[str] = Counter()
    generic_weights: Counter[str] = Counter()
    generic_casings: dict[str, Counter[str]] = defaultdict(Counter)

    for b in genre_source_books:
        weight = 2 if (b.get("rating") or 0) >= 4 else 1
        seen_specific: dict[str, str] = {}
        seen_generic: dict[str, str] = {}
        for g in (b.get("genres") or []) + (b.get("tropes") or []):
            cleaned = " ".join(str(g or "").split()).strip()
            if not cleaned or is_junk_genre_tag(cleaned):
                continue
            gkey = cleaned.lower()
            if is_generic_genre_tag(cleaned):
                seen_generic.setdefault(gkey, cleaned)
            else:
                seen_specific.setdefault(gkey, cleaned)
        for gkey, disp in seen_specific.items():
            specific_counts[gkey] += 1
            specific_weights[gkey] += weight
            specific_casings[gkey][disp] += 1
        for gkey, disp in seen_generic.items():
            generic_counts[gkey] += 1
            generic_weights[gkey] += weight
            generic_casings[gkey][disp] += 1

    if specific_counts:
        ranked_keys = sorted(
            specific_counts.keys(),
            key=lambda k: (-specific_weights[k], -specific_counts[k], k),
        )[:12]
        top_genres = [
            {"name": _pick_genre_display(specific_casings[k]), "count": specific_counts[k]}
            for k in ranked_keys
        ]
    else:
        ranked_keys = sorted(
            generic_counts.keys(),
            key=lambda k: (-generic_weights[k], -generic_counts[k], k),
        )[:12]
        top_genres = [
            {"name": _pick_genre_display(generic_casings[k]), "count": generic_counts[k]}
            for k in ranked_keys
        ]

    series_names = {
        (b.get("series_name") or "").strip().lower()
        for b in books
        if (b.get("series_name") or "").strip()
    }
    highlight_signals = summarize_highlight_signals(db)
    reading_progress_rows = db.list_reading_progress(limit=200)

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
            "highlights_count": highlight_signals["total_highlights"],
            "books_highlighted": highlight_signals["books_highlighted"],
            "in_app_reading_books": len(reading_progress_rows),
        },
        year_in_review=_build_year_in_review(read_books, requested_year=year),
        top_authors=author_scores[:12],
        loved_books=[
            {
                "id": b["id"],
                "title": b["title"],
                "author": normalize_author_display(b.get("author") or ""),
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
                "author": normalize_author_display(b.get("author") or ""),
                "rating": b["rating"],
                "shelf": b["shelf"],
                "dnf_type": b.get("dnf_type") or "",
                "dnf_reason": (b.get("dnf_reason") or "")[:120],
                "notes": (b.get("notes") or "")[:120],
            }
            for b in disliked[:10]
        ],
        top_genres=top_genres,
        highlight_signals=highlight_signals,
    )


# Curated trope matching rules for /api/tropes/counts:
# canonical lowercased trope -> (matching raw tags, high-precision keyword regex on title/series/description)
_CURATED_TROPE_RULES: dict[str, tuple[frozenset[str], re.Pattern[str] | None]] = {
    # Romance
    "enemies to lovers": (
        frozenset({
            "enemies to lovers", "enemies-to-lovers", "rivals to lovers",
            "rivals-to-lovers", "hate to love", "nemesis to lovers",
        }),
        re.compile(
            r"\b(?:enemies[- ]to[- ]lovers|rivals[- ]to[- ]lovers|hate[- ]to[- ]love|"
            r"mortal\s+enemies|bitter\s+rivals|sworn\s+enemies)\b",
            re.IGNORECASE,
        ),
    ),
    "slow burn": (
        frozenset({"slow burn", "slow-burn", "slowburn"}),
        re.compile(r"\bslow[- ]burn\b", re.IGNORECASE),
    ),
    "grumpy x sunshine": (
        frozenset({
            "grumpy x sunshine", "grumpy sunshine", "grumpy-sunshine",
            "grumpy/sunshine", "grump x sunshine", "grumpy hero",
        }),
        re.compile(r"\bgrump(?:y)?\s*(?:x|/|and|&|-|\s)\s*sunshine\b", re.IGNORECASE),
    ),
    "forced proximity": (
        frozenset({"forced proximity", "forced-proximity", "snowed in", "stuck together", "roommates"}),
        re.compile(r"\b(?:forced\s+proximity|snowed\s+in\s+together|trapped\s+together)\b", re.IGNORECASE),
    ),
    "fake dating": (
        frozenset({
            "fake dating", "fake-dating", "fake relationship", "marriage of convenience",
            "fake fiance", "fake fiancé", "fake marriage", "arranged marriage",
        }),
        re.compile(
            r"\b(?:fake\s+(?:dating|relationship|boyfriend|girlfriend|fianc[eé]e?|marriage|husband|wife)|"
            r"marriage\s+of\s+convenience|pretend\s+to\s+date)\b",
            re.IGNORECASE,
        ),
    ),
    "friends to lovers": (
        frozenset({
            "friends to lovers", "friends-to-lovers", "friends to lover",
            "best friends to lovers", "childhood friends to lovers",
        }),
        re.compile(r"\b(?:best\s+|childhood\s+)?friends[- ]to[- ]lovers\b", re.IGNORECASE),
    ),
    "second chance": (
        frozenset({"second chance", "second-chance", "second chance romance", "exes to lovers"}),
        re.compile(r"\b(?:second[- ]chance\s+romance|second\s+chance\s+at\s+love|exes[- ]to[- ]lovers)\b", re.IGNORECASE),
    ),
    "only one bed": (
        frozenset({"only one bed", "one bed", "there was only one bed"}),
        re.compile(r"\bonly\s+one\s+bed\b", re.IGNORECASE),
    ),
    "forbidden love": (
        frozenset({"forbidden love", "forbidden romance", "forbidden", "star-crossed", "star crossed", "taboo romance"}),
        re.compile(r"\b(?:forbidden\s+(?:love|romance|desire|passion|affair)|star[- ]crossed\s+lovers)\b", re.IGNORECASE),
    ),
    "morally grey mmc": (
        frozenset({
            "morally grey mmc", "morally grey", "morally gray", "morally grey hero",
            "antihero", "anti-hero", "villain romance", "villain gets the girl",
        }),
        re.compile(r"\b(?:morally\s+gr[ae]y|villain\s+romance|villain\s+gets\s+the\s+girl)\b", re.IGNORECASE),
    ),
    "brother's best friend": (
        frozenset({"brother's best friend", "brothers best friend", "best friend's brother", "sibling's best friend"}),
        re.compile(r"\b(?:brother'?s\s+best\s+friend|best\s+friend'?s\s+brother)\b", re.IGNORECASE),
    ),
    "single dad": (
        frozenset({"single dad", "single-dad", "single father", "single dad romance", "nanny romance"}),
        re.compile(r"\b(?:single\s+dad|single\s+father|widowed\s+father)\b", re.IGNORECASE),
    ),
    "workplace romance": (
        frozenset({"workplace romance", "workplace", "office romance", "boss romance", "co-workers", "coworkers"}),
        re.compile(r"\b(?:workplace\s+romance|office\s+romance|boss\s+romance|billionaire\s+boss)\b", re.IGNORECASE),
    ),
    "college / new adult": (
        frozenset({
            "college / new adult", "new adult", "college romance", "college",
            "university", "campus romance", "na romance", "new adult romance",
        }),
        re.compile(r"\b(?:new\s+adult|college\s+romance|campus\s+romance|fraternity|sorority|dorm\s+room)\b", re.IGNORECASE),
    ),
    "young adult": (
        frozenset({"young adult", "ya", "young adult fiction", "ya fantasy", "ya romance", "teen", "teen & young adult"}),
        re.compile(r"\byoung\s+adult\b", re.IGNORECASE),
    ),
    "lgbtq+ romance": (
        frozenset({
            "lgbtq+ romance", "lgbtq", "lgbtq+", "lgbt", "lgtbi", "queer", "queer romance",
            "sapphic", "ff romance", "wlw", "mm romance", "m m romance", "m/m", "f/f",
            "gay romance", "lesbian romance", "bisexual",
        }),
        re.compile(r"\b(?:lgbtq\+?|queer\s+romance|sapphic|gay\s+romance|lesbian\s+romance)\b", re.IGNORECASE),
    ),
    # Spicy / Smut
    "hockey romance": (
        frozenset({"hockey romance", "hockey", "ice hockey", "nhl"}),
        re.compile(
            r"\b(?:hockey|pucking|puck\s+(?:drop|boy|shy|wild|yes|around|off|up|me)|ice\s+hockey|nhl)\b",
            re.IGNORECASE,
        ),
    ),
    "sports romance": (
        frozenset({
            "sports romance", "sports", "hockey romance", "hockey", "ice hockey",
            "football romance", "baseball romance", "basketball romance",
            "soccer romance", "formula 1", "f1 romance", "figure skating",
        }),
        re.compile(
            r"\b(?:sports\s+romance|hockey\s+(?:romance|player|star|captain|team)|"
            r"football\s+(?:romance|player|star|quarterback)|baseball\s+(?:romance|player|star|pitcher)|"
            r"basketball\s+(?:romance|player|star)|pro\s+athlete|star\s+quarterback|"
            r"nba\s+star|nfl\s+star|f1\s+driver|formula\s+1\s+driver|pucking)\b",
            re.IGNORECASE,
        ),
    ),
    "why choose / reverse harem": (
        frozenset({
            "why choose / reverse harem", "why choose", "why-choose",
            "reverse harem", "reverse-harem", "polyamory", "polyamorous", "poly romance", "harem",
        }),
        re.compile(r"\b(?:why[- ]choose|reverse[- ]harem|polyamorous\s+romance)\b", re.IGNORECASE),
    ),
    "mmf / ménage": (
        frozenset({"mmf / ménage", "mmf", "mfm", "ménage", "menage", "mmf romance", "mfm romance", "throuple", "mmm", "mmmf"}),
        re.compile(r"\b(?:mmf|mfm|mmmf|m[eé]nage|throuple)\b", re.IGNORECASE),
    ),
    "mmf / sword crossing": (
        frozenset({"mmf / sword crossing", "sword crossing", "mmf", "mmfm", "mmf romance", "mmfm romance", "bi awakening", "polyamorous"}),
        re.compile(r"\b(?:sword[- ]crossing|mmf|mmfm|boyfriends?\s+are\s+boyfriends?)\b", re.IGNORECASE),
    ),
    "cowboy / ranch romance": (
        # Deliberately excludes "western romance" (which also tags Chicago hockey books in live libraries)
        frozenset({"cowboy / ranch romance", "cowboy", "cowboy romance", "ranch romance", "ranch", "rodeo", "bull rider"}),
        re.compile(r"\b(?:cowboys?|ranch(?:er|ing)?|rodeo|bull\s+rider|cattle\s+ranch)\b", re.IGNORECASE),
    ),
    "small town romance": (
        frozenset({
            "small town romance", "small town", "small-town", "small-town romance",
            "cowboy / ranch romance", "cowboy romance", "ranch romance",
        }),
        re.compile(r"\b(?:small[- ]town|cattle\s+ranch|ranch\s+romance|cowboy\s+romance)\b", re.IGNORECASE),
    ),
    "possessive / alpha mmc": (
        frozenset({
            "possessive / alpha mmc", "alpha male", "alpha hero", "alpha mmc",
            "possessive hero", "possessive mmc", "possessive", "touch her and die", "overprotective",
        }),
        re.compile(
            r"\b(?:possessive\s+(?:alpha|hero|billionaire|boss|mafia|mate|mmc)|"
            r"alpha\s+(?:male|hero|wolf|shifter|mate|billionaire)|touch\s+her\s+and\s+die)\b",
            re.IGNORECASE,
        ),
    ),
    "billionaire romance": (
        frozenset({"billionaire romance", "billionaire", "billionaires", "millionaire romance", "ceo romance"}),
        re.compile(r"\b(?:billionaires?|brooding\s+ceo|ruthless\s+ceo)\b", re.IGNORECASE),
    ),
    "dark romance": (
        frozenset({
            "dark romance", "dark-romance", "dark contemporary",
            "stalker romance", "captive romance", "pitch black romance",
        }),
        re.compile(r"\b(?:dark\s+romance|stalker\s+romance|captive\s+romance|masked\s+(?:stalker|stranger))\b", re.IGNORECASE),
    ),
    "mafia romance": (
        frozenset({"mafia romance", "mafia", "cartel", "bratva", "mob romance", "organized crime", "cosa nostra", "syndicate"}),
        re.compile(r"\b(?:mafia|bratva|cartel\s+boss|mob\s+boss|crime\s+family|cosa\s+nostra|underboss)\b", re.IGNORECASE),
    ),
    "bully romance": (
        frozenset({"bully romance", "bully", "high school bully", "academy bully"}),
        re.compile(r"\b(?:bully\s+romance|cruel\s+bully|academy\s+bully)\b", re.IGNORECASE),
    ),
    "age gap": (
        frozenset({"age gap", "age-gap", "age gap romance", "older man", "silver fox"}),
        re.compile(r"\b(?:age[- ]gap|dad'?s\s+best\s+friend|best\s+friend'?s\s+dad)\b", re.IGNORECASE),
    ),
    "omegaverse": (
        frozenset({"omegaverse", "omega", "alpha/omega", "sweetverse", "pack romance"}),
        re.compile(r"\b(?:omegaverse|omega\s+in\s+heat|sweetverse|alpha[- ]beta[- ]omega)\b", re.IGNORECASE),
    ),
    "mm romance": (
        frozenset({"mm romance", "m m romance", "m/m", "m/m romance", "gay romance", "mlm", "male/male"}),
        re.compile(r"\b(?:m/m\s+romance|mm\s+romance|gay\s+romance|male/male\s+romance)\b", re.IGNORECASE),
    ),
    # Fantasy
    "romantasy": (
        frozenset({"romantasy", "romantsy", "fantasy romance", "romantic fantasy", "dark romantasy"}),
        re.compile(r"\b(?:romantasy|fantasy\s+romance|romantic\s+fantasy)\b", re.IGNORECASE),
    ),
    "dark romantasy": (
        frozenset({"dark romantasy", "dark fantasy romance", "dark fantasy", "gothic fantasy"}),
        re.compile(r"\b(?:dark\s+romantasy|dark\s+fantasy\s+romance)\b", re.IGNORECASE),
    ),
    "paranormal romance": (
        frozenset({
            "paranormal romance", "paranormal", "pnr", "urban fantasy romance",
            "supernatural romance", "monster romance", "shifter romance", "vampire romance",
        }),
        re.compile(
            r"\b(?:paranormal\s+romance|supernatural\s+romance|monster\s+romance|"
            r"shifter\s+romance|vampire\s+romance)\b",
            re.IGNORECASE,
        ),
    ),
    "fae / court intrigue": (
        frozenset({
            "fae / court intrigue", "fae", "faeries", "fairies", "faerie",
            "high fae", "fae romance", "court intrigue", "fey",
        }),
        re.compile(r"\b(?:fae|faeries?|high\s+fae|fae\s+court|seelie|unseelie|prythian|faery|faefolk)\b", re.IGNORECASE),
    ),
    "fated mates": (
        frozenset({"fated mates", "fated-mates", "soulmates", "mating bond", "mate bond"}),
        re.compile(r"\b(?:fated\s+mates?|mating\s+bond|destined\s+mate|true\s+mate|soul\s*mates?)\b", re.IGNORECASE),
    ),
    "magic academy": (
        frozenset({
            "magic academy", "magical academy", "magical school", "wizard school",
            "war college", "academy fantasy", "boarding school fantasy", "arcane academy",
        }),
        re.compile(
            r"\b(?:magic(?:al)?\s+(?:academy|school|university|college)|war\s+college|"
            r"zodiac\s+academy|arcane\s+academy|school\s+of\s+magic)\b",
            re.IGNORECASE,
        ),
    ),
    "dragons": (
        frozenset({"dragons", "dragon", "dragon riders", "dragon romance", "dragon shifter"}),
        re.compile(r"\b(?:dragons?|dragon\s*riders?|wyverns?)\b", re.IGNORECASE),
    ),
    "shifters / wolves": (
        frozenset({
            "shifters / wolves", "shifters", "shifter", "shifter romance",
            "shapeshifters", "shapeshifter", "werewolves", "werewolf",
            "wolf shifter", "wolves", "lycan", "pack",
        }),
        re.compile(
            r"\b(?:shifters?|shapeshifters?|werewol(?:f|ves)|wolf\s+pack|"
            r"alpha\s+wolf|lycans?|wolf\s+shifter|bear\s+shifter|dragon\s+shifter)\b",
            re.IGNORECASE,
        ),
    ),
    "vampires": (
        frozenset({"vampires", "vampire", "vampire romance", "vampiric"}),
        re.compile(r"\b(?:vampires?|vampiric|dhampir|coven\s+of\s+vampires)\b", re.IGNORECASE),
    ),
    "deadly trials": (
        frozenset({"deadly trials", "trials", "deadly competition", "tournament", "gladiator", "survival game"}),
        re.compile(
            r"\b(?:(?:deadly|lethal|fatal|death)\s+trials?|trial\s+to\s+the\s+death|"
            r"deadly\s+(?:competition|tournament)|fight\s+to\s+the\s+death)\b",
            re.IGNORECASE,
        ),
    ),
    "found family": (
        frozenset({"found family", "found-family", "chosen family"}),
        re.compile(r"\b(?:found\s+family|chosen\s+family|ragtag\s+(?:crew|band|group))\b", re.IGNORECASE),
    ),
    "strong fmc": (
        frozenset({"strong fmc", "strong heroine", "strong female lead", "badass heroine", "kickass heroine", "fierce heroine"}),
        re.compile(r"\b(?:strong\s+(?:fmc|heroine|female\s+lead)|(?:badass|fierce)\s+heroine|deadly\s+assassin)\b", re.IGNORECASE),
    ),
    "cozy fantasy": (
        frozenset({"cozy fantasy", "cosy fantasy", "low stakes fantasy", "slice of life fantasy"}),
        re.compile(r"\b(?:co[sz]y\s+fantasy|low[- ]stakes\s+fantasy)\b", re.IGNORECASE),
    ),
    "political intrigue": (
        frozenset({"political intrigue", "court politics", "royal intrigue", "scheming", "palace intrigue"}),
        re.compile(
            r"\b(?:(?:political|court|palace)\s+intrigue|royal\s+court|"
            r"vying\s+for\s+the\s+throne|battle\s+for\s+the\s+crown)\b",
            re.IGNORECASE,
        ),
    ),
    "heist": (
        frozenset({"heist", "heists", "thieves", "con artists", "caper"}),
        re.compile(r"\b(?:heists?|master\s+thief|impossible\s+theft|daring\s+robbery)\b", re.IGNORECASE),
    ),
    "dystopian": (
        frozenset({"dystopian", "dystopia", "post-apocalyptic", "post apocalyptic", "apocalyptic"}),
        re.compile(r"\b(?:dystopian?|post[- ]apocalyptic|totalitarian\s+regime)\b", re.IGNORECASE),
    ),
    # Thriller
    "unreliable narrator": (
        frozenset({"unreliable narrator", "psychological thriller", "psychological suspense"}),
        re.compile(r"\bunreliable\s+narrator\b", re.IGNORECASE),
    ),
    "locked room": (
        frozenset({"locked room", "locked-room", "locked room mystery", "closed circle"}),
        re.compile(r"\b(?:locked[- ]room|trapped\s+in\s+a\s+(?:mansion|cabin|hotel|island))\b", re.IGNORECASE),
    ),
    "small town secrets": (
        frozenset({"small town secrets", "small-town mystery", "small town thriller"}),
        re.compile(r"\b(?:small[- ]town\s+(?:secrets?|mystery|murder|thriller))\b", re.IGNORECASE),
    ),
    "dark academia": (
        frozenset({"dark academia", "dark-academia"}),
        re.compile(r"\bdark\s+academia\b", re.IGNORECASE),
    ),
    "twisty ending": (
        frozenset({"twisty ending", "twisty", "plot twist", "mind-bending", "shocking twist"}),
        re.compile(r"\b(?:twisty|(?:jaw[- ]dropping|shocking|unpredictable)\s+twist)\b", re.IGNORECASE),
    ),
    "dual timeline": (
        frozenset({"dual timeline", "dual-timeline", "multiple timelines"}),
        re.compile(r"\b(?:dual[- ]timeline|two\s+timelines)\b", re.IGNORECASE),
    ),
    # Vibe
    "witty banter": (
        frozenset({"witty banter", "banter", "witty", "snarky", "sharp banter"}),
        re.compile(r"\b(?:(?:witty|razor[- ]sharp|sparkling|sarcastic)\s+banter)\b", re.IGNORECASE),
    ),
    "cozy & comforting": (
        frozenset({"cozy & comforting", "cozy", "cosy", "comforting", "heartwarming", "feel-good", "feel good", "wholesome", "lighthearted"}),
        re.compile(r"\b(?:heartwarming|feel[- ]good|co[sz]y\s+(?:read|romance|mystery|fantasy))\b", re.IGNORECASE),
    ),
    "emotional / tearjerker": (
        frozenset({"emotional / tearjerker", "emotional", "tearjerker", "sad", "heartbreaking", "weepy"}),
        re.compile(r"\b(?:tearjerker|(?:gut|heart)[- ]wrenching|bring\s+tissues)\b", re.IGNORECASE),
    ),
    "angsty": (
        frozenset({"angsty", "angst", "high angst", "slow-burn angst"}),
        re.compile(r"\b(?:angsty?|high[- ]angst)\b", re.IGNORECASE),
    ),
    "funny / rom-com": (
        frozenset({"funny / rom-com", "romantic comedy", "rom-com", "romcom", "funny", "humor", "humour", "comedy", "hilarious"}),
        re.compile(r"\b(?:rom[- ]?com|romantic\s+comedy|laugh[- ]out[- ]loud)\b", re.IGNORECASE),
    ),
    "atmospheric": (
        frozenset({"atmospheric", "gothic", "gothic romance", "gothic fiction", "moody", "lush"}),
        re.compile(r"\b(?:atmospheric|gothic\s+(?:romance|fantasy|novel|mystery|tale))\b", re.IGNORECASE),
    ),
    "page-turner": (
        frozenset({"page-turner", "page turner", "fast-paced", "fast paced", "unputdownable", "binge-worthy", "addictive"}),
        re.compile(r"\b(?:page[- ]turner|unputdownable|fast[- ]paced)\b", re.IGNORECASE),
    ),
}


def compute_trope_counts(db: Database) -> dict[str, Any]:
    """Count library books per trope/genre/custom-tag with synonym & metadata keyword matching.

    Preserves exact per-book deduplicated tag counting and TROPE_COUNT_ALIASES while
    also matching curated tropes against custom_tags, title, series_name, and description.
    """
    books = db.list_books(limit=5000)
    counts: dict[str, int] = {}

    for b in books:
        raw_tags: set[str] = set()
        for field in ("genres", "tropes", "custom_tags"):
            vals = b.get(field) or []
            if not isinstance(vals, list):
                continue
            for tag in vals:
                if isinstance(tag, str) and tag.strip():
                    raw_tags.add(tag.strip().lower())

        matched_for_book: set[str] = set(raw_tags)

        # Preserve all DB-level alias merges
        for canonical, aliases in TROPE_COUNT_ALIASES.items():
            if raw_tags.intersection(aliases):
                matched_for_book.add(canonical)

        # Curated trope matching against tags + title/series/description text
        text_hay = " ".join(
            part
            for part in (
                b.get("title") or "",
                b.get("series_name") or "",
                b.get("description") or "",
            )
            if part
        )
        for canonical, (tag_syns, pattern) in _CURATED_TROPE_RULES.items():
            if canonical in matched_for_book:
                continue
            if raw_tags.intersection(tag_syns):
                matched_for_book.add(canonical)
            elif pattern is not None and text_hay and pattern.search(text_hay):
                matched_for_book.add(canonical)

        for key in matched_for_book:
            counts[key] = counts.get(key, 0) + 1

    sorted_counts = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return {"total_books": len(books), "counts": sorted_counts}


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
    hl = profile.highlight_signals or {}
    if hl.get("resonance_themes"):
        lines.append(
            "Prose & quote resonance from reader highlights: "
            + ", ".join(str(t) for t in hl["resonance_themes"][:6])
        )
    if hl.get("recent_highlights"):
        excerpts = []
        for item in hl["recent_highlights"][:5]:
            q = str(item.get("quote") or "").strip()[:140]
            bt = str(item.get("book_title") or "").strip()
            note = str(item.get("note") or "").strip()[:80]
            if q:
                bit = f'"{q}" ({bt})' if bt else f'"{q}"'
                if note:
                    bit += f' — reader note: "{note}"'
                excerpts.append(bit)
        if excerpts:
            lines.append("Favorite passages highlighted in-app: " + "; ".join(excerpts))
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Reader Highlight Signals -> Reading DNA feedback loop
# ---------------------------------------------------------------------------

_HIGHLIGHT_MOTIF_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "Sharp banter & dialogue",
        re.compile(
            r'(?:["“”].+?["“”]|banter|smirk|tease|witty|snark|laugh|grin)',
            re.IGNORECASE,
        ),
    ),
    (
        "Deep emotional yearning",
        re.compile(
            r"\b(?:ache|aching|heart|breath|longing|devotion|stay|never let|forever|tears?|grief|miss(?:ed|ing)?)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Atmospheric & lyrical prose",
        re.compile(
            r"\b(?:shadow|lantern|moonlight|mist|storm|rain|velvet|silence|midnight|starlight|ember|whisper)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "High-stakes tension & danger",
        re.compile(
            r"\b(?:blade|knife|blood|betray|secret|crown|oath|enemy|hunt|survive|danger|promise)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "Warmth & found family",
        re.compile(
            r"\b(?:home|warmth|hearth|safe|belong|friend|together|comfort|kindness|gentle)\b",
            re.IGNORECASE,
        ),
    ),
)


def summarize_highlight_signals(db: Database) -> dict[str, Any]:
    """Aggregate in-app reader highlights into structured Reading DNA signals."""
    highlights = db.list_reader_highlights(limit=120)
    if not highlights:
        return {
            "total_highlights": 0,
            "books_highlighted": 0,
            "top_mood_tags": [],
            "resonance_themes": [],
            "recent_highlights": [],
            "prompt_lines": [],
        }

    tag_counts: Counter[str] = Counter()
    tag_casings: dict[str, Counter[str]] = defaultdict(Counter)
    motif_counts: Counter[str] = Counter()
    books_seen: set[int] = set()

    for h in highlights:
        books_seen.add(int(h["book_id"]))
        for tag in h.get("mood_tags") or []:
            clean = " ".join(str(tag or "").split()).strip()
            if clean:
                key = clean.lower()
                tag_counts[key] += 2
                tag_casings[key][clean] += 1
        combined = f"{h.get('quote') or ''} {h.get('note') or ''}"
        for label, pat in _HIGHLIGHT_MOTIF_PATTERNS:
            if pat.search(combined):
                motif_counts[label] += 1

    top_mood_tags = [
        sorted(tag_casings[k].items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
        for k, _ in tag_counts.most_common(6)
    ]
    resonance_themes: list[str] = list(top_mood_tags)
    for label, _cnt in motif_counts.most_common(5):
        if label.lower() not in {t.lower() for t in resonance_themes}:
            resonance_themes.append(label)
    resonance_themes = resonance_themes[:6]

    recent = [
        {
            "id": int(h["id"]),
            "book_id": int(h["book_id"]),
            "book_title": str(h.get("book_title") or ""),
            "book_author": str(h.get("book_author") or ""),
            "chapter_title": str(h.get("chapter_title") or ""),
            "quote": str(h.get("quote") or "")[:240],
            "note": str(h.get("note") or "")[:160],
            "color": str(h.get("color") or "eucalyptus"),
            "mood_tags": list(h.get("mood_tags") or []),
            "created_at": str(h.get("created_at") or ""),
        }
        for h in highlights[:8]
    ]

    prompt_lines: list[str] = []
    if resonance_themes:
        prompt_lines.append(
            "In-app reader highlight resonance themes: " + ", ".join(resonance_themes)
        )
    if recent:
        sample_bits = [
            f'"{item["quote"][:120]}" ({item["book_title"]})'
            for item in recent[:4]
            if item["quote"]
        ]
        if sample_bits:
            prompt_lines.append(
                "Passages the reader highlighted while reading: " + "; ".join(sample_bits)
            )

    return {
        "total_highlights": len(highlights),
        "books_highlighted": len(books_seen),
        "top_mood_tags": top_mood_tags,
        "resonance_themes": resonance_themes,
        "recent_highlights": recent,
        "prompt_lines": prompt_lines,
    }


# ---------------------------------------------------------------------------
# Live feedback loop: recent Mood Swipe events + recommendation feedback
# ---------------------------------------------------------------------------

_SWIPE_POSITIVE_ACTIONS = {"to-read", "grab", "currently-reading"}
_SWIPE_NEGATIVE_ACTIONS = {"dismissed", "dnf"}


def _parse_signal_timestamp(raw: str) -> datetime | None:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _signal_trope_tags(book: dict[str, Any]) -> list[str]:
    tags: list[str] = []
    for field in ("tropes", "genres"):
        values = book.get(field) or []
        if not isinstance(values, list):
            continue
        for value in values:
            text = str(value or "").strip()
            if text and text.lower() not in {t.lower() for t in tags}:
                tags.append(text)
    return tags


def _swipe_recency_weight(age_days: float) -> float:
    if age_days <= 7:
        return 2.0
    if age_days <= 30:
        return 1.0
    if age_days <= 90:
        return 0.5
    return 0.0


def summarize_live_signals(db: Database) -> dict[str, Any]:
    """Blend recent swipe decisions and recommendation feedback into live taste signals.

    Swipe decisions are recency-weighted and asymmetric on purpose: a single
    "Not tonight" pass should nudge a trope down without erasing a favorite.
    """
    swipe_events = db.list_recent_swipe_events(days=90, limit=250)
    feedback = db.list_recent_recommendation_feedback(limit=100)
    now = datetime.now(timezone.utc)

    trope_scores: Counter[str] = Counter()
    trope_casings: dict[str, Counter[str]] = defaultdict(Counter)
    liked_titles: list[str] = []
    hidden_titles: list[str] = []

    def _add_trope(raw: str, weight: float) -> None:
        text = (raw or "").strip()
        if not text or weight == 0:
            return
        key = text.lower()
        trope_scores[key] += weight
        trope_casings[key][text] += 1

    def _add_title(bucket: list[str], raw: str, max_len: int) -> None:
        text = " ".join((raw or "").split()).strip()
        if not text:
            return
        if any(existing.lower() == text.lower() for existing in bucket):
            return
        if len(bucket) < max_len:
            bucket.append(text)

    decision_weights = {
        "super": 2.0,
        "yes": 1.0,
        "hide": -2.5,
        "no": -0.75,
    }
    for event in swipe_events:
        decision = (event.get("decision") or "").strip().lower()
        if decision not in decision_weights:
            continue
        stamp = _parse_signal_timestamp(event.get("created_at") or "")
        age_days = (now - stamp).total_seconds() / 86400 if stamp else 999.0
        recency = _swipe_recency_weight(age_days)
        if recency <= 0:
            continue
        weight = recency * decision_weights[decision]
        for tag in event.get("tropes") or []:
            _add_trope(str(tag), weight)
        if decision in ("super", "yes"):
            _add_title(liked_titles, event.get("title") or "", 8)
        elif decision == "hide":
            _add_title(hidden_titles, event.get("title") or "", 15)

    for item in feedback:
        action = (item.get("action") or "").strip().lower()
        book = item.get("book") or {}
        if not isinstance(book, dict):
            book = {}
        rating = item.get("rating")
        if action in _SWIPE_POSITIVE_ACTIONS:
            weight = 1.5
        elif action in _SWIPE_NEGATIVE_ACTIONS:
            weight = -1.5
        elif action == "read":
            weight = 1.0 if (rating or 0) >= 4 else 0.0
        elif action == "rating":
            weight = 1.0 if (rating or 0) >= 4 else (-1.5 if rating and rating <= 2 else 0.0)
        else:
            weight = 0.0
        for tag in _signal_trope_tags(book):
            _add_trope(tag, weight)
        if action in _SWIPE_POSITIVE_ACTIONS:
            _add_title(liked_titles, item.get("title") or book.get("title") or "", 8)
        elif action in _SWIPE_NEGATIVE_ACTIONS:
            _add_title(hidden_titles, item.get("title") or book.get("title") or "", 15)

    def _display(key: str) -> str:
        casings = trope_casings.get(key)
        if not casings:
            return key
        return sorted(casings.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]

    liked_tropes = [
        _display(key)
        for key, score in sorted(
            trope_scores.items(), key=lambda kv: (-kv[1], kv[0])
        )
        if score > 0
    ][:6]
    avoided_tropes = [
        _display(key)
        for key, score in sorted(trope_scores.items(), key=lambda kv: (kv[1], kv[0]))
        if score < 0
    ][:5]

    prompt_lines: list[str] = []
    if liked_tropes:
        prompt_lines.append(
            f"Live swipe signals — loved/liked tropes & vibes: {', '.join(liked_tropes)}"
        )
    if avoided_tropes:
        prompt_lines.append(
            f"Live swipe signals — recently passed on / avoid: {', '.join(avoided_tropes)}"
        )
    if liked_titles:
        prompt_lines.append(
            "Recently loved or saved via swipes/feedback: "
            + ", ".join(f'"{t}"' for t in liked_titles)
        )
    if hidden_titles:
        prompt_lines.append(
            "Permanently hidden / dismissed (NEVER recommend these): "
            + ", ".join(f'"{t}"' for t in hidden_titles)
        )

    return {
        "liked_tropes": liked_tropes,
        "avoided_tropes": avoided_tropes,
        "liked_titles": liked_titles[:8],
        "hidden_titles": hidden_titles[:15],
        "prompt_lines": prompt_lines,
    }


def format_live_signals_for_prompt(db: Database) -> str:
    """Join live swipe, feedback, and in-app highlight signal lines for an LLM prompt."""
    lines = list(summarize_live_signals(db).get("prompt_lines") or [])
    hl_lines = summarize_highlight_signals(db).get("prompt_lines") or []
    lines.extend(hl_lines)
    return "\n".join(lines)
