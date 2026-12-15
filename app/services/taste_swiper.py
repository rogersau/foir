"""Tinder-style Taste Generator ('Mood Swipe') deck generation & mood synthesis."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from datetime import datetime
import random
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
from app.services.hardcover import is_hardcover_configured, search_hardcover_books
from app.services.metadata import _is_same_work, search_catalog, verify_and_enrich_book
from app.services.profile import build_taste_profile, format_profile_for_prompt
from app.services.recommender import (
    _call_llm,
    _extract_json_payload,
    _norm_title,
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

SWIPE_POOL_TARGET = 12
SWIPE_POOL_MIN_READY = 8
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


def _library_exclusion_sets(db: Database) -> tuple[list[dict[str, Any]], set[str], set[str]]:
    all_books = db.list_books(limit=5000)
    excluded_books = [
        b for b in all_books if b["shelf"] in ("read", "currently-reading", "dnf", "dismissed")
    ]
    exclude_keys = {normalize_key(b["title"], b["author"]) for b in excluded_books}
    exclude_titles_norm = {_norm_title(b["title"]) for b in excluded_books}
    exclude_titles_norm.discard("")
    return excluded_books, exclude_keys, exclude_titles_norm


async def _generate_live_swipe_deck(
    db: Database, req: SwipeDeckRequest
) -> SwipeDeckResponse:
    """Call LLM/catalog + parallel cover hydration to generate a fresh batch of swipe cards."""
    excluded_books, exclude_keys, lib_titles_norm = _library_exclusion_sets(db)
    voted_titles = [v.title.strip() for v in req.votes if v.title.strip()]
    session_excludes = [t.strip() for t in req.exclude_titles if t and t.strip()]

    exclude_titles_norm = (
        set(lib_titles_norm)
        | {_norm_title(t) for t in voted_titles}
        | {_norm_title(t) for t in session_excludes}
    )
    exclude_titles_norm.discard("")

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
            "Respond ONLY with a valid JSON array of objects with keys: "
            '"title" (string), "author" (string), '
            '"quote" (a real, iconic, widely-quoted spoiler-free line from this book — 1-2 sentences, '
            'the kind of memorable line BookTok readers highlight and fall in love with; '
            'leave as "" if you are not confident of an accurate quote from the book rather than making one up), '
            '"blurb" (engaging 2-4 sentence back-cover jacket blurb, 220-500 chars, no spoilers), '
            '"tropes" (array of 3-4 crisp trope tags), '
            '"vibe" (2-4 word vibe tag, e.g. "Witty slow-burn", "Dark gothic intrigue", "Cozy rainy-day"), '
            '"spice_level" (one of: "none / closed door", "mild / fade to black", "medium / open door", "high / spicy").'
        )

        user_parts: list[str] = [f"Return {req.count + 2} distinct books for the next swipe deck."]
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

        profile_text = format_profile_for_prompt(profile)
        if profile_text:
            user_parts.append(f"\nBackground reader taste profile:\n{profile_text}")

        all_excl_display = list(dict.fromkeys(voted_titles + session_excludes))[:80]
        if all_excl_display:
            user_parts.append(
                "\nALREADY SHOWN IN SWIPE SESSION (DO NOT REPEAT): "
                + ", ".join(f'"{t}"' for t in all_excl_display)
            )
        if excluded_books:
            user_parts.append(
                "\nALREADY READ / EXCLUDE (DO NOT PICK): "
                + ", ".join(f'"{b["title"]}"' for b in excluded_books[:100])
            )

        try:
            raw_text = await _call_llm(db, provider, system_prompt, "\n".join(user_parts))
            parsed = _extract_json_payload(raw_text)
            if isinstance(parsed, dict):
                parsed = parsed.get("cards") or parsed.get("books") or parsed.get("recommendations") or []
            if isinstance(parsed, list):
                raw_candidates = [item for item in parsed if isinstance(item, dict) and item.get("title")]
        except Exception as exc:
            warning = f"Swipe deck AI call failed ({exc}); using open catalog picks."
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
    filtered = filtered[: req.count]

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

        if not cover_url or not verified:
            try:
                meta = await verify_and_enrich_book(client, title=title, author=author, isbn=isbn)
                cover_url = cover_url or meta.get("cover_url") or ""
                isbn = isbn or meta.get("isbn") or ""
                pub_year = pub_year or meta.get("published_year")
                pages = pages or meta.get("page_count")
                verified = verified or bool(meta.get("verified"))
                if meta.get("description"):
                    blurb = _pick_richer_blurb(blurb, str(meta["description"]))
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
                        break
            except Exception:
                pass

        return SwipeCard(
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
        )

    async with httpx.AsyncClient() as client:
        cards = list(await asyncio.gather(*(hydrate_card(client, c) for c in filtered)))

    return SwipeDeckResponse(
        provider_used=provider,
        cards=cards,
        warning=warning,
    )


async def refresh_swipe_pool(db: Database, *, force: bool = False) -> int:
    """Keep a pre-warmed calibration pile in SQLite so opening Mood Swipe is instant."""
    _, exclude_keys, lib_titles_norm = _library_exclusion_sets(db)
    db.prune_swipe_pool(max_age_hours=SWIPE_POOL_MAX_AGE_HOURS, exclude_keys=exclude_keys)

    existing_rows = db.list_swipe_pool_cards(limit=36)
    usable = [
        r
        for r in existing_rows
        if r["norm_key"] not in exclude_keys
        and _norm_title(r["card"].get("title") or "") not in lib_titles_norm
    ]
    if not force and len(usable) >= SWIPE_POOL_TARGET:
        return 0

    existing_titles = [str(r["card"].get("title") or "").strip() for r in usable]
    needed = min(10, max(6, SWIPE_POOL_TARGET - len(usable)))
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


async def generate_swipe_deck(
    db: Database, req: SwipeDeckRequest
) -> SwipeDeckResponse:
    """Return an instant pre-warmed pile on round 1, or an adaptive live deck on round 2+."""
    is_cold_round = (
        not req.votes and not req.pinned_tropes and not req.vetoed_tropes
    )
    if is_cold_round:
        _, exclude_keys, lib_titles_norm = _library_exclusion_sets(db)
        session_excl_norm = {
            _norm_title(t) for t in req.exclude_titles if t and t.strip()
        }
        blocked_norm = lib_titles_norm | session_excl_norm

        pool_rows = db.list_swipe_pool_cards(limit=36)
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

            return SwipeDeckResponse(
                provider_used=f"{provider_base}+pool",
                cards=cards,
                warning="",
            )

        # Pool wasn't ready yet — generate live now and seed the pool in the background
        live = await _generate_live_swipe_deck(db, req)
        if live.cards:
            db.add_swipe_pool_cards(
                [c.model_dump() for c in live.cards],
                provider_used=live.provider_used,
            )
            schedule_swipe_pool_topup(db)
        return live

    return await _generate_live_swipe_deck(db, req)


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
