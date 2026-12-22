"""Tinder-style Taste Generator ('Mood Swipe') deck generation & mood synthesis."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import datetime
import os
import random
import re
from typing import Any

import httpx

from app.db import Database, normalize_key
from app.models import (
    SwipeCard,
    SwipeDeckRequest,
    SwipeDeckResponse,
    SwipeMoodProfileOut,
    SwipeSynthesizeRequest,
    SwipeVote,
)
from app.services.ebook_library import saved_epub_path
from app.services.epub_validation import validate_epub
from app.services.epub_words import extract_epub_opening_excerpt
from app.services.friend_signals import (
    collect_friend_favorites,
    list_loved_by_friends,
    lookup_friend_signal,
)
from app.services.hardcover import is_hardcover_configured, search_hardcover_books
from app.services.metadata import (
    _is_same_work,
    clean_blurb,
    search_catalog,
    verify_and_enrich_book,
)
from app.services.profile import (
    build_taste_profile,
    format_live_signals_for_prompt,
    format_profile_for_prompt,
)
from app.services.recommender import (
    _call_llm,
    _extract_json_payload,
    _norm_title,
    enrich_single_book,
    resolve_llm_provider,
)

VALID_SPICE_LEVELS = (
    "any",
    "none / closed door",
    "mild / fade to black",
    "medium / open door",
    "high / spicy",
)
VALID_LENGTH_PREFS = ("any", "short", "medium", "long")

SWIPE_POOL_TARGET = 24
SWIPE_POOL_MIN_READY = 14
SWIPE_POOL_REFRESH_SECONDS = 6 * 3600
SWIPE_POOL_MAX_AGE_HOURS = 48.0

_pool_topup_task: asyncio.Task[Any] | None = None


def _normalize_spice(raw: str | None) -> str:
    val = (raw or "").strip().lower()
    if val in VALID_SPICE_LEVELS:
        return val
    if any(k in val for k in ("none", "closed", "clean", "no spice", "zero")):
        return "none / closed door"
    if any(k in val for k in ("mild", "fade", "low", "sweet")):
        return "mild / fade to black"
    if any(k in val for k in ("high", "spicy", "smut", "explicit", "steamy", "hot")):
        return "high / spicy"
    if any(k in val for k in ("medium", "open", "moderate")):
        return "medium / open door"
    return "any"


def _normalize_length(raw: str | None) -> str:
    val = (raw or "").strip().lower()
    if val in VALID_LENGTH_PREFS:
        return val
    if any(k in val for k in ("short", "quick", "novella", "snappy")):
        return "short"
    if any(k in val for k in ("long", "chunky", "doorstopper", "epic")):
        return "long"
    if "medium" in val:
        return "medium"
    return "any"


SWIPE_BLURB_MAX_CHARS = 550


def _short_blurb(text: str, max_chars: int = SWIPE_BLURB_MAX_CHARS) -> str:
    clean = " ".join((text or "").split()).strip()
    if len(clean) <= max_chars:
        return clean
    cut = clean[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:-–—")
    return f"{cut}…"


def _pick_richer_blurb(
    current: str,
    candidate: str,
    *,
    max_chars: int = SWIPE_BLURB_MAX_CHARS,
) -> str:
    """Keep the fuller jacket blurb when catalog metadata offers a richer synopsis."""
    cand = _short_blurb(candidate, max_chars=max_chars)
    if not cand:
        return current
    if not current:
        return cand
    if len(cand) >= max(len(current) + 60, 180):
        return cand
    return current


def _strip_inline_markdown(text: str) -> str:
    """Strip inline Markdown markers (**bold**, *italic*, __bold__) for 1-line hooks/quotes."""
    clean = re.sub(r"\*\*\*([^*]+)\*\*\*", r"\1", text or "")
    clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", clean)
    clean = re.sub(r"__([^_]+)__", r"\1", clean)
    clean = re.sub(r"\*([^*\n]+)\*", r"\1", clean)
    clean = clean.replace("**", "").replace("__", "")
    return clean


def _first_sentence(text: str, max_chars: int = 140) -> str:
    """Return one crisp sentence (or a clean truncation) for comp hooks."""
    clean = " ".join(_strip_inline_markdown(text or "").split()).strip()
    if not clean:
        return ""
    match = re.search(r"(.+?[.!?])(?:\s|$)", clean)
    sentence = match.group(1).strip() if match else clean
    if len(sentence) > max_chars:
        cut = sentence[:max_chars].rsplit(" ", 1)[0].rstrip(".,;:-–—")
        return f"{cut}…" if cut else ""
    return sentence


def _coerce_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coerce_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _clean_series_status(raw: Any) -> str:
    value = str(raw or "").strip().lower()
    return value if value in ("standalone", "completed", "ongoing") else ""


def _is_mid_series_spoiler(
    card: SwipeCard, read_series_max_pos: dict[str, float]
) -> bool:
    """True when a card starts mid-series and the reader hasn't reached that point."""
    position = card.series_position
    if position is None or position <= 1.0:
        return False
    series_key = _norm_title(card.series_name)
    if not series_key:
        return False
    max_read = read_series_max_pos.get(series_key)
    if max_read is None:
        return True
    return position > max_read + 1.5


def _finalize_deck_cards(
    cards: list[SwipeCard],
    *,
    read_series_max_pos: dict[str, float],
    provider: str,
    count: int,
) -> list[SwipeCard]:
    """Apply the mid-series guard, hallucination filter, and cover-first ordering."""
    kept = [c for c in cards if not _is_mid_series_spoiler(c, read_series_max_pos)]
    if provider != "metadata-fallback":
        verified = [c for c in kept if c.verified]
        if verified:
            kept = verified
    with_covers = [c for c in kept if c.cover_url]
    without_covers = [c for c in kept if not c.cover_url]
    return (with_covers + without_covers)[:count]


def _clean_quote(text: str, max_chars: int = 240) -> str:
    clean = " ".join((text or "").split()).strip()
    clean = clean.strip('"\'“”‘’').strip()
    if not clean:
        return ""
    if len(clean) <= max_chars:
        return clean
    cut = clean[:max_chars].rsplit(" ", 1)[0].rstrip(",;:-")
    return f"{cut}…"


async def _fallback_swipe_candidates(
    req: SwipeDeckRequest,
    exclude_keys: set[str],
    exclude_titles_norm: set[str],
) -> list[dict[str, Any]]:
    yes_tropes: list[str] = list(req.pinned_tropes)
    for v in req.votes:
        if v.decision in ("yes", "super"):
            yes_tropes.extend(v.tropes)
    if yes_tropes:
        top = [t for t, _ in Counter(yes_tropes).most_common(3)]
        queries = [f"{t} fiction" for t in top]
    else:
        queries = [
            "cozy fantasy fiction",
            "romantasy enemies to lovers",
            "witty romantic comedy",
            "psychological thriller mystery",
        ]

    out: list[dict[str, Any]] = []
    seen_norm: set[str] = set()
    for q in queries[:4]:
        hits = await search_catalog(q, limit=4)
        for h in hits:
            title = (h.get("title") or "").strip()
            author = (h.get("author") or "").strip()
            k = normalize_key(title, author)
            tn = _norm_title(title)
            if not title or k in exclude_keys or tn in exclude_titles_norm or tn in seen_norm:
                continue
            seen_norm.add(tn)
            out.append(
                {
                    "title": title,
                    "author": author,
                    "isbn": h.get("isbn", ""),
                    "cover_url": h.get("cover_url", ""),
                    "blurb": _short_blurb(h.get("description") or ""),
                    "tropes": (h.get("genres") or [])[:4] or [q.replace(" fiction", "").title()],
                    "vibe": q.replace(" fiction", "").title(),
                    "spice_level": "any",
                    "published_year": h.get("published_year"),
                    "page_count": h.get("page_count"),
                    "verified": True,
                }
            )
            if len(out) >= req.count:
                return out
    return out[: req.count]


def _library_exclusion_sets(
    db: Database,
    *,
    exclude_tbr: bool = True,
    include_swipe_history: bool = True,
) -> tuple[list[dict[str, Any]], set[str], set[str], dict[str, float]]:
    """Return excluded library books + normalized keys/titles + series read positions."""
    all_books = db.list_books(limit=5000)
    hard_excluded_shelves = ("read", "currently-reading", "dnf", "dismissed")
    excluded_books = [b for b in all_books if b["shelf"] in hard_excluded_shelves]
    exclusion_source = list(excluded_books)
    if exclude_tbr:
        exclusion_source += [b for b in all_books if b["shelf"] == "to-read"]

    exclude_keys = {normalize_key(b["title"], b["author"]) for b in exclusion_source}
    exclude_titles_norm = {_norm_title(b["title"]) for b in exclusion_source}

    read_series_max_pos: dict[str, float] = {}
    for b in all_books:
        if b["shelf"] not in ("read", "currently-reading"):
            continue
        series_key = _norm_title(b.get("series_name") or "")
        position = b.get("series_position")
        if not series_key or position is None:
            continue
        try:
            numeric = float(position)
        except (TypeError, ValueError):
            continue
        read_series_max_pos[series_key] = max(
            read_series_max_pos.get(series_key, 0.0), numeric
        )

    if include_swipe_history:
        try:
            swipe_keys, swipe_titles = db.get_swipe_exclusion_keys(cooldown_days=30)
        except Exception:
            swipe_keys, swipe_titles = set(), set()
        exclude_keys |= swipe_keys
        exclude_titles_norm |= swipe_titles

    exclude_titles_norm.discard("")
    return excluded_books, exclude_keys, exclude_titles_norm, read_series_max_pos


async def _generate_live_swipe_deck(
    db: Database,
    req: SwipeDeckRequest,
    *,
    seed_book: dict[str, Any] | None = None,
) -> SwipeDeckResponse:
    """Call LLM/catalog + parallel cover hydration to generate a fresh batch of swipe cards."""
    (
        excluded_books,
        exclude_keys,
        lib_titles_norm,
        read_series_max_pos,
    ) = _library_exclusion_sets(
        db, exclude_tbr=req.exclude_tbr, include_swipe_history=True
    )
    voted_titles = [v.title.strip() for v in req.votes if v.title.strip()]
    session_excludes = [t.strip() for t in req.exclude_titles if t and t.strip()]

    exclude_titles_norm = (
        set(lib_titles_norm)
        | {_norm_title(t) for t in voted_titles}
        | {_norm_title(t) for t in session_excludes}
    )
    exclude_titles_norm.discard("")

    if req.seed_book_id and not seed_book:
        try:
            seed_book = db.get_book(req.seed_book_id)
        except Exception:
            seed_book = None

    profile = build_taste_profile(db)
    provider = resolve_llm_provider(db)
    warning = ""
    raw_candidates: list[dict[str, Any]] = []

    if provider != "none":
        current_year = datetime.now().year
        yes_votes = [v for v in req.votes if v.decision in ("yes", "super")]
        no_votes = [v for v in req.votes if v.decision == "no"]

        system_prompt = (
            "You are FOIR's Mood Swipe curator — 'Tinder for books' to help a reader figure out "
            "what she is in the mood for right now (especially when she knows what she DOESN'T want). "
            f"Choose REAL, well-known, ALREADY PUBLISHED books (in or before {current_year}) that have "
            "covers in standard book catalogs. Never invent books and never repeat excluded titles. "
            "ONLY pick standalones or Book #1 of a series unless the reader has already read earlier "
            "books in that series — never hand her a mid-series spoiler. "
            "Respond ONLY with a valid JSON array of objects with keys: "
            '"title" (string), "author" (string), '
            '"quote" (a real, iconic, widely-quoted spoiler-free line from this book — 1-2 sentences, '
            'the kind of memorable line BookTok readers highlight and fall in love with; '
            'leave as "" if you are not confident of an accurate quote from the book rather than making one up), '
            '"blurb" (engaging 2-4 sentence back-cover jacket blurb, 220-500 chars, no spoilers), '
            '"comp_hook" (crisp 1-line "X meets Y" or punchy premise hook, <=140 chars, always populated), '
            '"why_for_you" (short 1-line personalized bridge tying to her loved books/tropes or the seed '
            'book, <=140 chars), '
            '"red_flag" (honest 1-line heads-up or potential dealbreaker a blunt bookish friend would '
            'warn about, e.g. "Slow first 80 pages", "Ends on a cliffhanger", "Heavy angst", '
            '"Insta-love" — <=90 chars, or "" if none obvious), '
            '"tropes" (array of 3-4 crisp trope tags), '
            '"vibe" (2-4 word vibe tag, e.g. "Witty slow-burn", "Dark gothic intrigue", "Cozy rainy-day"), '
            '"series_name" (string, "" if standalone), '
            '"series_position" (number or null), '
            '"series_status" ("standalone" | "completed" | "ongoing" | ""), '
            '"spice_level" (one of: "none / closed door", "mild / fade to black", "medium / open door", "high / spicy").'
        )

        user_parts: list[str] = [f"Return {req.count + 4} distinct books for the next swipe deck."]
        if not req.votes and not req.pinned_tropes and not req.vetoed_tropes:
            user_parts.append(
                "ROUND 1 (Calibration): Pick a WIDE, CONTRASTING spread of vibes and subgenres so "
                "saying yes or no quickly reveals her current mood — e.g., mix cozy/low-stakes fantasy, "
                "high-tension romantasy, witty contemporary rom-com, twisty thriller/mystery, "
                "dark/angsty or gothic romance, and emotional/atmospheric sci-fi or historical fiction."
            )
        else:
            user_parts.append(
                "ADAPTIVE ROUND: Use her swipes and trope signals below to home in on tonight's mood. "
                "About 70% of picks should lean strongly into what she swiped YES / LOVED on while STRICTLY "
                "avoiding the vibes, genres, tones, and spice levels she swiped NO on or vetoed. "
                "About 30% can gently probe adjacent boundaries (e.g., spice level, darkness, or pacing) "
                "to sharpen the profile further."
            )
            if req.pinned_tropes:
                user_parts.append(
                    f"\nExplicitly WANTED tropes (she tapped to lock these in): {', '.join(req.pinned_tropes)}"
                )
            if req.vetoed_tropes:
                user_parts.append(
                    f"\nExplicitly VETOED tropes (STRICTLY AVOID these): {', '.join(req.vetoed_tropes)}"
                )
            if yes_votes:
                yes_lines = [
                    f'- {"STRONG YES (saved to TBR)" if v.decision == "super" else "YES"}: '
                    f'"{v.title}" by {v.author or "Unknown"} '
                    f'[{", ".join(v.tropes[:4])}]'
                    + (f" ({v.vibe})" if v.vibe else "")
                    + (f" spice={v.spice_level}" if v.spice_level else "")
                    for v in yes_votes[-15:]
                ]
                user_parts.append("\nBooks she swiped YES on:\n" + "\n".join(yes_lines))
            if no_votes:
                no_lines = [
                    f'- NO: "{v.title}" by {v.author or "Unknown"} '
                    f'[{", ".join(v.tropes[:4])}]'
                    + (f" ({v.vibe})" if v.vibe else "")
                    + (f" spice={v.spice_level}" if v.spice_level else "")
                    for v in no_votes[-20:]
                ]
                user_parts.append(
                    "\nBooks she swiped NO on (steer AWAY from these vibes/tropes):\n"
                    + "\n".join(no_lines)
                )

        if req.seed_book_id:
            if seed_book:
                seed_genres = ", ".join((seed_book.get("genres") or [])[:5]) or "n/a"
                seed_tropes = ", ".join(
                    (seed_book.get("tropes") or [])[:6]
                ) or "n/a"
                seed_spice = seed_book.get("spice_rating")
                seed_notes = (seed_book.get("notes") or "").strip()
                seed_desc = _short_blurb(seed_book.get("description") or "", max_chars=280)
                user_parts.append(
                    "\nBOOK HANGOVER CURE — she just finished a book that wrecked her and wants the "
                    "exact same feeling again.\n"
                    f'Seed book: "{seed_book["title"]}" by {seed_book.get("author") or "Unknown"}\n'
                    f"Genres: {seed_genres}\n"
                    f"Tropes: {seed_tropes}\n"
                    + (f"Spice rating: {seed_spice}/5\n" if seed_spice is not None else "")
                    + (f'Her personal notes: "{seed_notes[:220]}"\n' if seed_notes else "")
                    + (f"Description: {seed_desc}\n" if seed_desc else "")
                    + "Deliver books that capture what made that exact book unforgettable (voice, "
                    "chemistry, tension, world, emotional gut-punch) — not just the same genre. In "
                    'every "why_for_you", explain the connection in one line, e.g. '
                    f'\'Same banter & tension as "{seed_book["title"]}"\'.'
                )
            else:
                user_parts.append(
                    "\nBOOK HANGOVER CURE: She asked for books like a recent favorite, but it could "
                    "not be found in her library. Fall back to her loved books and tropes above."
                )

        if req.discovery_dial == "comfort":
            user_parts.append(
                "\nDISCOVERY DIAL — COMFORT: Steer toward beloved, widely acclaimed crowd-pleasers and "
                "comfort hits that readers reliably adore. Favor warm, high-rated, satisfying picks "
                "over obscure or challenging ones."
            )
        elif req.discovery_dial == "hidden_gems":
            user_parts.append(
                "\nDISCOVERY DIAL — HIDDEN GEMS: STRICTLY AVOID ubiquitous BookTok top-50 "
                "mega-bestsellers (e.g. Fourth Wing, ACOTAR, Colleen Hoover, Emily Henry, "
                "Twisted Love). Dig up underrated indie, Kindle Unlimited, backlist cult hits, "
                "and lesser-known authors with strong reviews instead."
            )

        profile_text = format_profile_for_prompt(profile)
        if profile_text:
            user_parts.append(f"\nBackground reader taste profile:\n{profile_text}")
        live_signals = format_live_signals_for_prompt(db)
        if live_signals:
            user_parts.append(f"\nLive feedback & swipe signals:\n{live_signals}")

        all_excl_display = list(dict.fromkeys(voted_titles + session_excludes))[:80]
        if all_excl_display:
            user_parts.append(
                "\nALREADY SHOWN IN SWIPE SESSION (DO NOT REPEAT): "
                + ", ".join(f'"{t}"' for t in all_excl_display)
            )
        if excluded_books:
            user_parts.append(
                "\nALREADY READ / EXCLUDE (DO NOT PICK): "
                + ", ".join(f'"{b["title"]}"' for b in excluded_books[:250])
            )

        try:
            raw_text = await _call_llm(db, provider, system_prompt, "\n".join(user_parts))
            parsed = _extract_json_payload(raw_text)
            if isinstance(parsed, dict):
                parsed = parsed.get("cards") or parsed.get("books") or parsed.get("recommendations") or []
            if isinstance(parsed, list):
                raw_candidates = [item for item in parsed if isinstance(item, dict) and item.get("title")]
        except Exception as exc:
            detail = f"{type(exc).__name__}: {exc}" if str(exc) else type(exc).__name__
            warning = f"Swipe deck AI call failed ({detail}); using open catalog picks."
            provider = "metadata-fallback"

    if not raw_candidates:
        if provider == "none":
            provider = "metadata-fallback"
        raw_candidates = await _fallback_swipe_candidates(req, exclude_keys, exclude_titles_norm)

    # Deduplicate
    filtered: list[dict[str, Any]] = []
    seen_norm: set[str] = set()
    for c in raw_candidates:
        title = str(c.get("title") or "").strip()
        author = str(c.get("author") or "").strip()
        k = normalize_key(title, author)
        tn = _norm_title(title)
        if not title or k in exclude_keys or tn in exclude_titles_norm or tn in seen_norm:
            continue
        seen_norm.add(tn)
        filtered.append(c)

    hardcover_active = is_hardcover_configured(db)

    # Parallel cover + metadata lookup (skip slow download-source checks!)
    async def hydrate_card(client: httpx.AsyncClient, cand: dict[str, Any]) -> SwipeCard:
        title = str(cand.get("title") or "").strip()
        author = str(cand.get("author") or "").strip()
        cover_url = str(cand.get("cover_url") or "").strip()
        isbn = str(cand.get("isbn") or "").strip()
        pub_year = cand.get("published_year")
        pages = cand.get("page_count")
        verified = bool(cand.get("verified"))
        blurb = _short_blurb(str(cand.get("blurb") or cand.get("description") or ""))
        quote = _clean_quote(str(cand.get("quote") or ""))
        comp_hook = _first_sentence(str(cand.get("comp_hook") or ""), 140)
        why_for_you = _first_sentence(str(cand.get("why_for_you") or ""), 140)
        red_flag = _first_sentence(str(cand.get("red_flag") or ""), 95)
        opening_line = _clean_quote(str(cand.get("opening_line") or ""), max_chars=230)
        series_name = str(cand.get("series_name") or "").strip()
        series_position = _coerce_float(cand.get("series_position"))
        series_total = _coerce_int(cand.get("series_total"))
        series_status = _clean_series_status(cand.get("series_status"))
        community_rating = _coerce_float(
            cand.get("community_rating") or cand.get("rating")
        )
        genres = [str(g).strip() for g in (cand.get("genres") or []) if str(g).strip()]

        # Shared verified catalog first: reuse rich, already-verified metadata.
        cached: dict[str, Any] | None = None
        try:
            cached = db.central_db.get_catalog_book(title, author, isbn=isbn)
        except Exception:
            cached = None
        if cached:
            cover_url = cover_url or str(cached.get("cover_url") or "").strip()
            isbn = isbn or str(cached.get("isbn") or "").strip()
            pub_year = pub_year or cached.get("published_year")
            pages = pages or cached.get("page_count")
            if cached.get("description"):
                blurb = _pick_richer_blurb(blurb, str(cached["description"]))
            series_name = series_name or str(cached.get("series_name") or "").strip()
            if series_position is None:
                series_position = _coerce_float(cached.get("series_position"))
            series_total = series_total or _coerce_int(cached.get("series_total"))
            series_status = series_status or _clean_series_status(cached.get("series_status"))
            community_rating = community_rating or _coerce_float(
                cached.get("community_rating")
            )
            verified = verified or bool(cached.get("verified"))
            if not genres:
                genres = [str(g) for g in (cached.get("genres") or []) if str(g).strip()]

        skip_external = bool(cached and cached.get("verified") and cover_url and blurb)
        if not skip_external and (not cover_url or not verified or not blurb):
            try:
                meta = await verify_and_enrich_book(client, title=title, author=author, isbn=isbn)
                cover_url = cover_url or meta.get("cover_url") or ""
                isbn = isbn or meta.get("isbn") or ""
                pub_year = pub_year or meta.get("published_year")
                pages = pages or meta.get("page_count")
                verified = verified or bool(meta.get("verified"))
                if meta.get("description"):
                    blurb = _pick_richer_blurb(blurb, str(meta["description"]))
                if not genres:
                    genres = [str(g) for g in (meta.get("genres") or []) if str(g).strip()]
                series_name = series_name or str(meta.get("series_name") or "").strip()
                if series_position is None:
                    series_position = _coerce_float(meta.get("series_position"))
                if series_total is None:
                    series_total = _coerce_int(meta.get("series_total"))
                if not series_status:
                    series_status = _clean_series_status(meta.get("series_status"))
                if community_rating is None:
                    community_rating = _coerce_float(
                        meta.get("community_rating") or meta.get("rating")
                    )
            except Exception:
                pass

        if not cover_url and hardcover_active:
            try:
                hc_hits = await search_hardcover_books(
                    db, f"{title} {author}".strip(), limit=4, client=client
                )
                for hit in hc_hits:
                    if not hit.get("cover_url"):
                        continue
                    if _is_same_work(
                        title, author, hit.get("title") or "", hit.get("author") or ""
                    ):
                        cover_url = str(hit["cover_url"]).strip()
                        isbn = isbn or str(hit.get("isbn") or "").strip()
                        pub_year = pub_year or hit.get("published_year")
                        pages = pages or hit.get("page_count")
                        verified = True
                        if hit.get("blurb"):
                            blurb = _pick_richer_blurb(blurb, str(hit["blurb"]))
                        series_name = series_name or str(hit.get("series_name") or "").strip()
                        if series_position is None:
                            series_position = _coerce_float(hit.get("series_position"))
                        if series_total is None:
                            series_total = _coerce_int(hit.get("series_total"))
                        if community_rating is None:
                            community_rating = _coerce_float(
                                hit.get("community_rating") or hit.get("rating")
                            )
                        break
            except Exception:
                pass

        shared = None
        try:
            shared = db.central_db.find_shared_epub(title=title, author=author, isbn=isbn)
        except Exception:
            shared = None
        shared_path = saved_epub_path(shared.get("rel_path") or "") if shared else None
        has_epub = bool(shared_path and shared_path.is_file())
        if has_epub and not opening_line:
            opening_line = extract_epub_opening_excerpt(shared_path)

        if not comp_hook and blurb:
            comp_hook = _first_sentence(blurb, 140)

        card = SwipeCard(
            title=title,
            author=author,
            isbn=isbn,
            cover_url=cover_url,
            quote=quote,
            blurb=blurb,
            tropes=[str(t).strip() for t in (cand.get("tropes") or []) if str(t).strip()][:5],
            vibe=str(cand.get("vibe") or "").strip(),
            spice_level=_normalize_spice(cand.get("spice_level")),
            published_year=pub_year,
            page_count=pages,
            verified=verified,
            comp_hook=comp_hook,
            why_for_you=why_for_you,
            opening_line=opening_line,
            red_flag=red_flag,
            series_name=series_name,
            series_position=series_position,
            series_total=series_total,
            series_status=series_status,
            community_rating=community_rating,
            has_epub=has_epub,
        )

        try:
            db.central_db.upsert_catalog_book(
                {
                    "title": title,
                    "author": author,
                    "isbn": isbn,
                    "cover_url": cover_url,
                    "description": blurb,
                    "published_year": pub_year,
                    "page_count": pages,
                    "genres": genres or card.tropes,
                    "tropes": card.tropes,
                    "series_name": series_name,
                    "series_position": series_position,
                    "series_total": series_total,
                    "series_status": series_status,
                    "community_rating": community_rating,
                    "spice_level": card.spice_level,
                    "vibe": card.vibe,
                    "comp_hook": comp_hook,
                    "verified": verified,
                    "source": "swipe",
                }
            )
        except Exception:
            pass

        return card

    async with httpx.AsyncClient() as client:
        cards = list(await asyncio.gather(*(hydrate_card(client, c) for c in filtered)))

    cards = _finalize_deck_cards(
        cards,
        read_series_max_pos=read_series_max_pos,
        provider=provider,
        count=req.count,
    )

    return SwipeDeckResponse(
        provider_used=provider,
        cards=cards,
        warning=warning,
        seed_book_title=str((seed_book or {}).get("title") or "").strip(),
    )


async def refresh_swipe_pool(db: Database, *, force: bool = False) -> int:
    """Keep a pre-warmed calibration pile in SQLite so opening Mood Swipe is instant."""
    _, exclude_keys, lib_titles_norm, _ = _library_exclusion_sets(db)
    db.prune_swipe_pool(max_age_hours=SWIPE_POOL_MAX_AGE_HOURS, exclude_keys=exclude_keys)

    existing_rows = db.list_swipe_pool_cards(limit=60)
    usable = [
        r
        for r in existing_rows
        if r["norm_key"] not in exclude_keys
        and _norm_title(r["card"].get("title") or "") not in lib_titles_norm
    ]
    if not force and len(usable) >= SWIPE_POOL_TARGET:
        return 0

    existing_titles = [str(r["card"].get("title") or "").strip() for r in usable]
    needed = min(12, max(8, SWIPE_POOL_TARGET - len(usable)))
    resp = await _generate_live_swipe_deck(
        db,
        SwipeDeckRequest(
            votes=[],
            exclude_titles=existing_titles,
            count=needed,
        ),
    )
    if not resp.cards:
        return 0
    if resp.provider_used == "metadata-fallback" and resolve_llm_provider(db) != "none":
        # Never poison the warm pool with sparse catalog fallback cards after a
        # transient LLM timeout or error.
        return 0
    return db.add_swipe_pool_cards(
        [c.model_dump() for c in resp.cards],
        provider_used=resp.provider_used,
    )


def schedule_swipe_pool_topup(db: Database) -> None:
    """Trigger a background pool top-up without blocking the current request."""
    global _pool_topup_task
    if _pool_topup_task is not None and not _pool_topup_task.done():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        try:
            await refresh_swipe_pool(db)
        except Exception:
            pass

    _pool_topup_task = loop.create_task(_run())


async def swipe_pool_scheduler_loop(
    db_or_provider: Database | Callable[[], list[Database]],
) -> None:
    """Background loop that warms the swipe pile shortly after startup and every 6 hours."""
    try:
        await asyncio.sleep(3.0)
        while True:
            try:
                dbs = (
                    db_or_provider()
                    if callable(db_or_provider)
                    else [db_or_provider]
                )
            except Exception:
                dbs = []
            for user_db in dbs:
                try:
                    await refresh_swipe_pool(user_db)
                except Exception:
                    pass
            await asyncio.sleep(SWIPE_POOL_REFRESH_SECONDS)
    except asyncio.CancelledError:
        return


def _tbr_card_from_book(db: Database, book: dict[str, Any], shared_cache: dict[int, bool]) -> SwipeCard:
    """Turn a TBR shelf row into a swipe card with zero LLM calls."""
    title = str(book.get("title") or "").strip()
    author = str(book.get("author") or "").strip()
    series_name = str(book.get("series_name") or "").strip()
    description = str(book.get("description") or "").strip()
    notes = str(book.get("notes") or "").strip()
    genres = [str(g).strip() for g in (book.get("genres") or []) if str(g).strip()]
    tropes = [str(t).strip() for t in (book.get("tropes") or []) if str(t).strip()]

    book_id = int(book["id"])
    local_epub_path = saved_epub_path(str(book.get("epub_path") or ""))
    resolved_epub_path = (
        local_epub_path if (local_epub_path and local_epub_path.is_file()) else None
    )
    has_epub = bool(book.get("has_epub") or resolved_epub_path)
    if not has_epub and book_id in shared_cache:
        has_epub = shared_cache[book_id]
    if not resolved_epub_path:
        try:
            shared = db.central_db.find_shared_epub(
                title=title, author=author, isbn=str(book.get("isbn") or "")
            )
        except Exception:
            shared = None
        shared_path = saved_epub_path(shared.get("rel_path") or "") if shared else None
        if shared_path and shared_path.is_file():
            resolved_epub_path = shared_path
            has_epub = True
        shared_cache[book_id] = has_epub

    opening_line = (
        extract_epub_opening_excerpt(resolved_epub_path)
        if resolved_epub_path
        else ""
    )

    # Zero-latency blurb recovery from local catalog cache or saved EPUB OPF metadata
    if not description:
        recovered_desc = ""
        try:
            cached = db.central_db.get_catalog_book(
                title=title, author=author, isbn=str(book.get("isbn") or "")
            )
            if cached and (cached.get("description") or "").strip():
                if _is_same_work(
                    title,
                    author,
                    str(cached.get("title") or ""),
                    str(cached.get("author") or ""),
                    requested_isbn=str(book.get("isbn") or ""),
                    found_isbns=[str(cached["isbn"])] if cached.get("isbn") else (),
                ):
                    recovered_desc = clean_blurb(cached["description"])
        except Exception:
            pass
        if not recovered_desc and resolved_epub_path:
            try:
                val = validate_epub(resolved_epub_path.read_bytes(), strict=False)
                recovered_desc = clean_blurb(val.description)
            except Exception:
                pass
        if recovered_desc:
            description = recovered_desc
            try:
                db.update_book(book_id, {"description": recovered_desc})
            except Exception:
                pass

    return SwipeCard(
        title=title,
        author=author,
        isbn=str(book.get("isbn") or ""),
        cover_url=str(book.get("cover_url") or ""),
        quote="",
        blurb=_short_blurb(description),
        comp_hook=_first_sentence(notes or description, 140),
        why_for_you="Already waiting on your To Be Read shelf.",
        opening_line=opening_line,
        tropes=(tropes or genres)[:5],
        vibe=series_name if series_name else (genres[0] if genres else "On your TBR"),
        spice_level="any",
        published_year=book.get("published_year"),
        page_count=book.get("page_count"),
        verified=True,
        series_name=series_name,
        series_position=_coerce_float(book.get("series_position")),
        series_total=_coerce_int(book.get("series_total")),
        series_status="standalone" if not series_name else "",
        community_rating=None,
        book_id=book_id,
        has_epub=has_epub,
    )


async def _generate_tbr_swipe_deck(
    db: Database, req: SwipeDeckRequest
) -> SwipeDeckResponse:
    """Swipe through the reader's own To Be Read shelf — instant, zero LLM calls."""
    tbr_books = db.list_books(shelf="to-read", limit=5000)
    if not tbr_books:
        return SwipeDeckResponse(
            provider_used="tbr-shelf",
            mode="tbr",
            cards=[],
            warning="Your To Be Read shelf is empty — save some books to TBR first!",
        )

    excluded_titles = {
        _norm_title(t) for t in (req.exclude_titles or []) if str(t).strip()
    } | {_norm_title(v.title) for v in req.votes if v.title.strip()}
    excluded_titles.discard("")

    pinned_lower = {t.strip().lower() for t in req.pinned_tropes if t.strip()}
    veto_lower = {t.strip().lower() for t in req.vetoed_tropes if t.strip()}
    yes_tropes: Counter[str] = Counter()
    no_tropes: Counter[str] = Counter()

    for vote in req.votes:
        vote_tropes = [str(t).strip().lower() for t in vote.tropes if str(t).strip()]
        if vote.decision == "super":
            for tag in vote_tropes:
                yes_tropes[tag] += 2.5
        elif vote.decision == "yes":
            for tag in vote_tropes:
                yes_tropes[tag] += 1.5
        elif vote.decision == "no":
            for tag in vote_tropes:
                no_tropes[tag] += 1.0

    candidates: list[tuple[float, dict[str, Any]]] = []
    for book in tbr_books:
        if _norm_title(book.get("title") or "") in excluded_titles:
            continue
        tags = {
            str(t).strip().lower()
            for t in (list(book.get("tropes") or []) + list(book.get("genres") or []))
            if str(t).strip()
        }
        score = 0.0
        for tag in tags:
            if tag in pinned_lower:
                score += 3.0
            if tag in veto_lower:
                score -= 4.0
            score += yes_tropes.get(tag, 0.0)
            score -= no_tropes.get(tag, 0.0)
        if book.get("cover_url"):
            score += 0.5
        candidates.append((score + random.random() * 0.75, book))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    shortlist = candidates[: max(req.count * 3, 12)]

    shared_cache: dict[int, bool] = {}
    rescored: list[tuple[float, dict[str, Any]]] = []
    for base_score, book in shortlist:
        card = _tbr_card_from_book(db, book, shared_cache)
        bonus = 1.5 if card.has_epub else 0.0
        rescored.append((base_score + bonus, book))
    rescored.sort(key=lambda pair: pair[0], reverse=True)

    selected_books = [book for _, book in rescored[: req.count]]
    cards = [
        _tbr_card_from_book(db, book, shared_cache)
        for book in selected_books
    ]

    # Hydrate any remaining missing blurbs for the visible TBR cards concurrently
    missing_indices = [
        idx for idx, card in enumerate(cards) if not (card.blurb or "").strip()
    ][:6]
    if missing_indices and not os.environ.get("PYTEST_CURRENT_TEST"):
        async def _hydrate_tbr_cards() -> None:
            async with httpx.AsyncClient() as client:
                await asyncio.gather(
                    *(
                        enrich_single_book(
                            db, int(selected_books[idx]["id"]), client=client
                        )
                        for idx in missing_indices
                    ),
                    return_exceptions=True,
                )

        try:
            await asyncio.wait_for(_hydrate_tbr_cards(), timeout=5.0)
        except Exception:
            pass
        for idx in missing_indices:
            refreshed = db.get_book(int(selected_books[idx]["id"]))
            if refreshed and (refreshed.get("description") or "").strip():
                cards[idx] = _tbr_card_from_book(db, refreshed, shared_cache)

    return SwipeDeckResponse(
        provider_used="tbr-shelf",
        mode="tbr",
        cards=cards,
        warning="",
    )


def _annotate_cards_with_friend_signals(
    db: Database, cards: list[SwipeCard]
) -> list[SwipeCard]:
    """Attach fresh friend-circle favorite badges to deck cards (no-op single-reader)."""
    if not cards:
        return cards
    try:
        if db.central_db.count_users() <= 1:
            return cards
    except Exception:
        return cards
    exclude_uid = int(getattr(db, "user_id", 1) or 1)
    by_norm, by_isbn = collect_friend_favorites(
        db.central_db, exclude_user_id=exclude_uid
    )
    if not by_norm and not by_isbn:
        return cards
    for card in cards:
        count, label = lookup_friend_signal(
            by_norm,
            by_isbn,
            title=card.title,
            author=card.author,
            isbn=card.isbn,
        )
        card.friend_loved_count = count
        card.friend_loved_label = label
    return cards


async def _generate_friends_swipe_deck(
    db: Database, req: SwipeDeckRequest
) -> SwipeDeckResponse:
    """Swipe through 5-star favorites shared by other readers — instant, zero LLM."""
    loved = list_loved_by_friends(db, limit=100, include_read=False)
    if not loved:
        return SwipeDeckResponse(
            provider_used="friends-shelf",
            mode="friends",
            cards=[],
            warning="",
        )

    excluded_titles = {
        _norm_title(t) for t in (req.exclude_titles or []) if str(t).strip()
    } | {_norm_title(v.title) for v in req.votes if v.title.strip()}
    excluded_titles.discard("")
    excluded_keys = {
        normalize_key(t, "")
        for t in (req.exclude_titles or [])
        if str(t).strip()
    }
    for vote in req.votes:
        if vote.title.strip():
            excluded_keys.add(normalize_key(vote.title, vote.author))

    pinned_lower = {t.strip().lower() for t in req.pinned_tropes if t.strip()}
    veto_lower = {t.strip().lower() for t in req.vetoed_tropes if t.strip()}
    yes_tropes: Counter[str] = Counter()
    no_tropes: Counter[str] = Counter()
    for vote in req.votes:
        vote_tropes = [str(t).strip().lower() for t in vote.tropes if str(t).strip()]
        if vote.decision == "super":
            for tag in vote_tropes:
                yes_tropes[tag] += 2.5
        elif vote.decision == "yes":
            for tag in vote_tropes:
                yes_tropes[tag] += 1.5
        elif vote.decision == "no":
            for tag in vote_tropes:
                no_tropes[tag] += 1.0

    scored: list[tuple[float, dict[str, Any]]] = []
    for item in loved:
        title = str(item.get("title") or "").strip()
        author = str(item.get("author") or "").strip()
        if not title:
            continue
        if _norm_title(title) in excluded_titles:
            continue
        if normalize_key(title, author) in excluded_keys:
            continue
        tags = {
            str(t).strip().lower()
            for t in (
                list(item.get("tropes") or [])
                + list(item.get("genres") or [])
            )
            if str(t).strip()
        }
        score = float(item.get("friend_count") or 0) * 2.0
        score += float(item.get("avg_rating") or 0.0) * 0.5
        if item.get("has_epub"):
            score += 1.0
        for tag in tags:
            if tag in pinned_lower:
                score += 3.0
            if tag in veto_lower:
                score -= 4.0
            score += yes_tropes.get(tag, 0.0)
            score -= no_tropes.get(tag, 0.0)
        scored.append((score, item))

    scored.sort(key=lambda pair: pair[0], reverse=True)
    cards: list[SwipeCard] = []
    for _, item in scored[: req.count]:
        title = str(item.get("title") or "").strip()
        author = str(item.get("author") or "").strip()
        description = str(item.get("description") or "").strip()
        genres = [str(g).strip() for g in (item.get("genres") or []) if str(g).strip()]
        tropes = [str(t).strip() for t in (item.get("tropes") or []) if str(t).strip()]
        series_name = str(item.get("series_name") or "").strip()
        label = str(item.get("friend_label") or "")
        friend_has_epub = bool(item.get("has_epub"))
        friend_opening = ""
        if friend_has_epub:
            try:
                shared = db.central_db.find_shared_epub(
                    title=title, author=author, isbn=str(item.get("isbn") or "")
                )
            except Exception:
                shared = None
            shared_path = (
                saved_epub_path(shared.get("rel_path") or "") if shared else None
            )
            if shared_path and shared_path.is_file():
                friend_opening = extract_epub_opening_excerpt(shared_path)
        cards.append(
            SwipeCard(
                title=title,
                author=author,
                isbn=str(item.get("isbn") or ""),
                cover_url=str(item.get("cover_url") or ""),
                quote="",
                blurb=_short_blurb(description),
                comp_hook=_first_sentence(description, 140),
                why_for_you=label,
                opening_line=friend_opening,
                tropes=(tropes or genres)[:5],
                vibe="Loved by friends",
                spice_level="any",
                published_year=item.get("published_year"),
                page_count=item.get("page_count"),
                verified=True,
                series_name=series_name,
                series_position=_coerce_float(item.get("series_position")),
                series_total=_coerce_int(item.get("series_total")),
                series_status="standalone" if not series_name else "",
                community_rating=None,
                has_epub=friend_has_epub,
                friend_loved_count=int(item.get("friend_count") or 0),
                friend_loved_label=label,
            )
        )
    return SwipeDeckResponse(
        provider_used="friends-shelf",
        mode="friends",
        cards=cards,
        warning="",
    )


async def generate_swipe_deck(
    db: Database, req: SwipeDeckRequest
) -> SwipeDeckResponse:
    """Return an instant pre-warmed pile on round 1, or an adaptive live deck on round 2+."""
    if req.mode == "friends":
        resp = await _generate_friends_swipe_deck(db, req)
        resp.cards = _annotate_cards_with_friend_signals(db, resp.cards)
        return resp

    if req.mode == "tbr":
        resp = await _generate_tbr_swipe_deck(db, req)
        resp.cards = _annotate_cards_with_friend_signals(db, resp.cards)
        return resp

    seed_book: dict[str, Any] | None = None
    if req.seed_book_id:
        try:
            seed_book = db.get_book(req.seed_book_id)
        except Exception:
            seed_book = None

    is_cold_round = (
        not req.votes and not req.pinned_tropes and not req.vetoed_tropes
    )
    # Seed decks and Hidden Gems deliberately bypass the pre-warmed calibration pool.
    pool_allowed = (
        is_cold_round
        and seed_book is None
        and req.discovery_dial != "hidden_gems"
    )
    if pool_allowed:
        _, exclude_keys, lib_titles_norm, _ = _library_exclusion_sets(db)
        session_excl_norm = {
            _norm_title(t) for t in req.exclude_titles if t and t.strip()
        }
        blocked_norm = lib_titles_norm | session_excl_norm

        pool_rows = db.list_swipe_pool_cards(limit=60)
        usable = [
            r
            for r in pool_rows
            if r["norm_key"] not in exclude_keys
            and _norm_title(r["card"].get("title") or "") not in blocked_norm
        ]
        if len(usable) >= req.count:
            # Prefer cards with covers first, then shuffle for fresh variety each visit
            with_covers = [r for r in usable if r["card"].get("cover_url")]
            without_covers = [r for r in usable if not r["card"].get("cover_url")]
            random.shuffle(with_covers)
            random.shuffle(without_covers)
            picked = (with_covers + without_covers)[: req.count]
            cards = [SwipeCard.model_validate(r["card"]) for r in picked]
            provider_base = picked[0].get("provider_used") or "pool"

            # Keep the pool topped up in the background if getting low
            if len(usable) - len(picked) < SWIPE_POOL_MIN_READY:
                schedule_swipe_pool_topup(db)

            cards = _annotate_cards_with_friend_signals(db, cards)
            return SwipeDeckResponse(
                provider_used=f"{provider_base}+pool",
                cards=cards,
                warning="",
            )

        # Pool wasn't ready yet — generate live now and seed the pool in the background
        live = await _generate_live_swipe_deck(db, req, seed_book=seed_book)
        live.cards = _annotate_cards_with_friend_signals(db, live.cards)
        if live.cards:
            db.add_swipe_pool_cards(
                [c.model_dump() for c in live.cards],
                provider_used=live.provider_used,
            )
            schedule_swipe_pool_topup(db)
        return live

    live = await _generate_live_swipe_deck(db, req, seed_book=seed_book)
    live.cards = _annotate_cards_with_friend_signals(db, live.cards)
    return live


def _heuristic_mood_profile(
    votes: list[SwipeVote],
    provider_used: str,
    *,
    pinned_tropes: list[str] | None = None,
    vetoed_tropes: list[str] | None = None,
) -> SwipeMoodProfileOut:
    yes_votes = [v for v in votes if v.decision in ("yes", "super")]
    # Prioritize super-liked (TBR) books first
    yes_votes_sorted = sorted(yes_votes, key=lambda v: 0 if v.decision == "super" else 1)
    no_votes = [v for v in votes if v.decision == "no"]

    yes_trope_counts: Counter[str] = Counter()
    no_trope_counts: Counter[str] = Counter()
    yes_vibes: list[str] = []
    no_vibes: list[str] = []
    spice_counts: Counter[str] = Counter()

    for t in pinned_tropes or []:
        if t.strip():
            yes_trope_counts[t.strip()] += 3
    for t in vetoed_tropes or []:
        if t.strip():
            no_trope_counts[t.strip()] += 3

    for v in yes_votes:
        weight = 2 if v.decision == "super" else 1
        for t in v.tropes:
            yes_trope_counts[t.strip()] += weight
        if v.vibe.strip():
            yes_vibes.append(v.vibe.strip())
        sp = _normalize_spice(v.spice_level)
        if sp != "any":
            spice_counts[sp] += weight

    for v in no_votes:
        for t in v.tropes:
            no_trope_counts[t.strip()] += 1
        if v.vibe.strip():
            no_vibes.append(v.vibe.strip())

    veto_lower = {t.strip().lower() for t in (vetoed_tropes or []) if t.strip()}

    # Winning tropes: positively net-scored and not explicitly vetoed
    winning_tropes = [
        t
        for t, c in yes_trope_counts.most_common(10)
        if c > no_trope_counts.get(t, 0) and t.lower() not in veto_lower
    ][:6]
    if not winning_tropes:
        winning_tropes = [
            t for t, _ in yes_trope_counts.most_common(6) if t.lower() not in veto_lower
        ]

    avoid_tropes = list(
        dict.fromkeys(
            [t.strip() for t in (vetoed_tropes or []) if t.strip()]
            + [
                t
                for t, c in no_trope_counts.most_common(8)
                if c > yes_trope_counts.get(t, 0)
            ]
        )
    )[:6]

    spice = spice_counts.most_common(1)[0][0] if spice_counts else "any"
    similar_books = list(
        dict.fromkeys(v.title.strip() for v in yes_votes_sorted if v.title.strip())
    )[:4]
    similar_authors = list(
        dict.fromkeys(v.author.strip() for v in yes_votes_sorted if v.author.strip())
    )[:4]

    if winning_tropes:
        suggested_name = " · ".join(winning_tropes[:2])[:55]
    elif avoid_tropes:
        suggested_name = f"Anything But {avoid_tropes[0]}"[:55]
    else:
        suggested_name = "Tonight's Swipe Mood"

    summary_parts = []
    if winning_tropes:
        summary_parts.append(f"You're leaning into {', '.join(winning_tropes[:3])}")
    elif yes_vibes:
        summary_parts.append(f"You're gravitating toward {', '.join(yes_vibes[:2])}")
    else:
        summary_parts.append("You're in a selective mood tonight")
    if avoid_tropes:
        summary_parts.append(f"and clearly skipping {', '.join(avoid_tropes[:3])}")
    vibe_summary = " ".join(summary_parts) + "."

    prompt_bits = []
    if winning_tropes:
        prompt_bits.append(f"In the mood for {', '.join(winning_tropes[:5])}.")
    if yes_vibes:
        prompt_bits.append(f"Vibe: {', '.join(dict.fromkeys(yes_vibes[:3]))}.")
    if avoid_tropes:
        prompt_bits.append(f"Skip/avoid: {', '.join(avoid_tropes[:5])}.")

    return SwipeMoodProfileOut(
        provider_used=provider_used,
        suggested_name=suggested_name,
        vibe_summary=vibe_summary,
        tropes=winning_tropes,
        avoid_tropes=avoid_tropes,
        avoid_warnings=[],
        mood_prompt=" ".join(prompt_bits).strip(),
        spice_level=spice,
        length_pref="any",
        similar_books=similar_books,
        similar_authors=similar_authors,
    )


async def synthesize_swipe_mood(
    db: Database, req: SwipeSynthesizeRequest
) -> SwipeMoodProfileOut:
    """Distill a swipe session's YES and NO votes into a saveable Mood Profile."""
    fallback = _heuristic_mood_profile(
        req.votes,
        "heuristic",
        pinned_tropes=req.pinned_tropes,
        vetoed_tropes=req.vetoed_tropes,
    )
    provider = resolve_llm_provider(db)
    if provider == "none":
        return fallback

    yes_votes = [v for v in req.votes if v.decision in ("yes", "super")]
    no_votes = [v for v in req.votes if v.decision == "no"]

    system_prompt = (
        "You are FOIR's book mood decoder. Given books a reader swiped YES and NO on (plus any tropes "
        "she explicitly pinned or vetoed), deduce the exact reading mood she is craving AND what she "
        "wants to avoid right now. "
        "Respond ONLY with a single valid JSON object with keys: "
        '"suggested_name" (catchy 2-5 word mood preset name, max 50 chars), '
        '"vibe_summary" (warm, insightful 1-2 sentence readout addressing her as "You"), '
        '"tropes" (array of 3-6 winning trope strings), '
        '"avoid_tropes" (array of 2-5 tropes/vibes she ruled out), '
        '"avoid_warnings" (array of applicable content warnings from: '
        '"Cheating", "Cliffhanger Ending", "Love Triangle", "Animal Death", '
        '"Miscommunication", "Pregnancy Trope", "Sad Ending", "Non-Con / Dub-Con" — empty if none clearly signaled), '
        '"mood_prompt" (2 crisp sentences describing what to recommend AND what to steer clear of), '
        '"spice_level" (one of: "any", "none / closed door", "mild / fade to black", "medium / open door", "high / spicy"), '
        '"length_pref" (one of: "any", "short", "medium", "long"), '
        '"standalone_only" (boolean), '
        '"completed_series_only" (boolean).'
    )

    lines = [
        f"Total swipes: {len(req.votes)} ({len(yes_votes)} YES, {len(no_votes)} NO)."
    ]
    if req.pinned_tropes:
        lines.append(f"Explicitly pinned (wanted) tropes: {', '.join(req.pinned_tropes)}")
    if req.vetoed_tropes:
        lines.append(f"Explicitly vetoed (avoid) tropes: {', '.join(req.vetoed_tropes)}")
    if yes_votes:
        lines.append("\nSwiped YES:")
        for v in yes_votes:
            tag = "STRONG YES (saved to TBR)" if v.decision == "super" else "YES"
            lines.append(
                f'- {tag}: "{v.title}" by {v.author or "Unknown"} | tropes: {", ".join(v.tropes)} '
                f'| vibe: {v.vibe or "n/a"} | spice: {v.spice_level or "any"}'
            )
    if no_votes:
        lines.append("\nSwiped NO (ruled out):")
        for v in no_votes:
            lines.append(
                f'- "{v.title}" by {v.author or "Unknown"} | tropes: {", ".join(v.tropes)} '
                f'| vibe: {v.vibe or "n/a"} | spice: {v.spice_level or "any"}'
            )

    try:
        raw_text = await _call_llm(db, provider, system_prompt, "\n".join(lines))
        parsed = _extract_json_payload(raw_text)
        if not isinstance(parsed, dict):
            return fallback

        veto_lower = {t.strip().lower() for t in req.vetoed_tropes if t.strip()}
        tropes = [
            str(t).strip()
            for t in (parsed.get("tropes") or [])
            if str(t).strip() and str(t).strip().lower() not in veto_lower
        ][:6]
        avoid_tropes = list(
            dict.fromkeys(
                [t.strip() for t in req.vetoed_tropes if t.strip()]
                + [str(t).strip() for t in (parsed.get("avoid_tropes") or []) if str(t).strip()]
            )
        )[:6]
        avoid_warnings = [
            str(w).strip() for w in (parsed.get("avoid_warnings") or []) if str(w).strip()
        ][:6]
        suggested_name = str(parsed.get("suggested_name") or "").strip()[:60] or fallback.suggested_name
        vibe_summary = str(parsed.get("vibe_summary") or "").strip() or fallback.vibe_summary
        mood_prompt = str(parsed.get("mood_prompt") or "").strip() or fallback.mood_prompt

        return SwipeMoodProfileOut(
            provider_used=provider,
            suggested_name=suggested_name,
            vibe_summary=vibe_summary,
            tropes=tropes or fallback.tropes,
            avoid_tropes=avoid_tropes or fallback.avoid_tropes,
            avoid_warnings=avoid_warnings,
            mood_prompt=mood_prompt,
            spice_level=_normalize_spice(parsed.get("spice_level") or fallback.spice_level),
            length_pref=_normalize_length(parsed.get("length_pref")),
            similar_books=fallback.similar_books,
            similar_authors=fallback.similar_authors,
            standalone_only=bool(parsed.get("standalone_only", False)),
            completed_series_only=bool(parsed.get("completed_series_only", False)),
        )
    except Exception:
        return fallback
