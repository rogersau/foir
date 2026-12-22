"""Recommendation engine supporting OpenAI, Anthropic, Gemini, Ollama, and free metadata fallback."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import json
import random
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

import httpx

from app.db import Database, get_effective_setting, normalize_key
from app.models import (
    BookRecommendation,
    RecommendationRequest,
    RecommendationResponse,
    TbrPickRequest,
)
from app.services.epub_covers import ensure_epub_cover
from app.services.hardcover import discover_hardcover_candidates, is_hardcover_configured
from app.services.metadata import search_catalog, verify_and_enrich_book
from app.services.profile import (
    build_taste_profile,
    format_live_signals_for_prompt,
    format_profile_for_prompt,
)
from app.sources.base import BookQuery
from app.sources.registry import find_all_options


def _resolve_opencode_bin(db: Database) -> str:
    explicit = (get_effective_setting(db, "opencode_cli_path") or "").strip()
    if explicit and Path(explicit).is_file():
        return explicit
    found = shutil.which("opencode")
    if found:
        return found
    for candidate in (
        Path("/usr/local/bin/opencode"),
        Path.home() / ".opencode" / "bin" / "opencode",
    ):
        if candidate.is_file():
            return str(candidate)
    return ""


def resolve_llm_provider(db: Database) -> str:
    """Determine which LLM provider to use based on settings and available keys."""
    pref = (get_effective_setting(db, "llm_provider") or "auto").strip().lower()
    if pref in ("openai", "anthropic", "gemini", "ollama", "opencode", "none"):
        return pref

    # auto mode: pick first configured provider
    if (get_effective_setting(db, "openai_api_key") or "").strip():
        return "openai"
    if (get_effective_setting(db, "anthropic_api_key") or "").strip():
        return "anthropic"
    if (get_effective_setting(db, "gemini_api_key") or "").strip():
        return "gemini"
    if _resolve_opencode_bin(db):
        return "opencode"
    return "none"


def _extract_json_payload(raw_text: str) -> Any:
    text = raw_text.strip()
    # Strip markdown fences if present
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try extracting first JSON array or object
        arr = re.search(r"(\[[\s\S]*\]|\{[\s\S]*\})", text)
        if arr:
            return json.loads(arr.group(1))
        raise


async def _call_openai(db: Database, system_prompt: str, user_prompt: str) -> str:
    api_key = (get_effective_setting(db, "openai_api_key") or "").strip()
    base_url = (get_effective_setting(db, "openai_base_url") or "https://api.openai.com/v1").rstrip("/")
    model = (get_effective_setting(db, "openai_model") or "gpt-4o-mini").strip()
    reasoning_effort = (get_effective_setting(db, "openai_reasoning_effort") or "").strip().lower()
    if not api_key:
        raise ValueError("OpenAI API key is not configured.")

    payload: dict[str, Any] = {
        "model": model,
        "temperature": 0.7,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if reasoning_effort in ("none", "minimal", "low", "medium", "high"):
        payload["reasoning_effort"] = reasoning_effort

    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            f"{base_url}/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
        resp.raise_for_status()
        return resp.json()["choices"][0]["message"]["content"]


async def _call_anthropic(db: Database, system_prompt: str, user_prompt: str) -> str:
    api_key = (get_effective_setting(db, "anthropic_api_key") or "").strip()
    model = (get_effective_setting(db, "anthropic_model") or "claude-3-5-sonnet-latest").strip()
    if not api_key:
        raise ValueError("Anthropic API key is not configured.")

    async with httpx.AsyncClient(timeout=45.0) as client:
        resp = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            json={
                "model": model,
                "max_tokens": 2000,
                "temperature": 0.7,
                "system": system_prompt,
                "messages": [{"role": "user", "content": user_prompt}],
            },
        )
        resp.raise_for_status()
        parts = resp.json().get("content") or []
        return "".join(p.get("text", "") for p in parts if p.get("type") == "text")


DEFAULT_GEMINI_MODEL = "gemini-flash-latest"


async def _call_gemini(db: Database, system_prompt: str, user_prompt: str) -> str:
    api_key = (get_effective_setting(db, "gemini_api_key") or "").strip()
    configured = (
        get_effective_setting(db, "gemini_model") or DEFAULT_GEMINI_MODEL
    ).strip()
    model = configured.removeprefix("models/") or DEFAULT_GEMINI_MODEL
    if not api_key:
        raise ValueError("Gemini API key is not configured.")

    body: dict[str, Any] = {
        "system_instruction": {"parts": [{"text": system_prompt}]},
        "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
        "generationConfig": {
            "temperature": 0.7,
            # Bound thinking on Gemini 2.5+/3 Flash models so structured JSON
            # batches don't burn 45s+ reasoning and trigger fallbacks.
            "thinkingConfig": {"thinkingBudget": 512},
        },
    }

    async with httpx.AsyncClient(timeout=90.0) as client:
        active_model = model
        resp = await client.post(
            f"https://generativelanguage.googleapis.com/v1beta/models/{active_model}:generateContent",
            params={"key": api_key},
            json=body,
        )
        # If a previously saved model ID has been retired (404), fall back once
        # to Google's current Flash alias.
        if resp.status_code == 404 and active_model != DEFAULT_GEMINI_MODEL:
            active_model = DEFAULT_GEMINI_MODEL
            resp = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{active_model}:generateContent",
                params={"key": api_key},
                json=body,
            )
        # Older Gemini models reject thinkingConfig with 400; retry cleanly without it.
        if resp.status_code == 400 and "thinking" in resp.text.lower():
            fallback_body = {
                **body,
                "generationConfig": {"temperature": 0.7},
            }
            resp = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{active_model}:generateContent",
                params={"key": api_key},
                json=fallback_body,
            )
        resp.raise_for_status()
        candidates = resp.json().get("candidates") or []
        if not candidates:
            raise RuntimeError("Gemini returned no candidates.")
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(
            p.get("text", "")
            for p in parts
            if isinstance(p, dict) and not p.get("thought")
        ).strip()
        if not text:
            raise RuntimeError("Gemini returned empty output.")
        return text


async def _call_ollama(db: Database, system_prompt: str, user_prompt: str) -> str:
    base_url = (
        get_effective_setting(db, "ollama_base_url") or "http://host.docker.internal:11434"
    ).rstrip("/")
    model = (get_effective_setting(db, "ollama_model") or "llama3.1").strip()

    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(
            f"{base_url}/api/chat",
            json={
                "model": model,
                "stream": False,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
        )
        resp.raise_for_status()
        return resp.json()["message"]["content"]


def _parse_opencode_json_output(raw_stdout: str) -> str:
    """Extract assistant text from `opencode run --format json` NDJSON output."""
    chunks: list[str] = []
    for line in (raw_stdout or "").splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(evt, dict) and evt.get("type") == "text":
            part = evt.get("part")
            if isinstance(part, dict) and part.get("text"):
                chunks.append(str(part["text"]))
    if chunks:
        return "".join(chunks).strip()
    return (raw_stdout or "").strip()


async def _call_opencode(db: Database, system_prompt: str, user_prompt: str) -> str:
    binary = _resolve_opencode_bin(db)
    if not binary:
        raise ValueError("OpenCode CLI binary was not found.")
    model = (
        get_effective_setting(db, "opencode_model")
        or "opencode-go/deepseek-v4.1-flash#low"
    ).strip()

    prompt = (
        f"Instructions:\n{system_prompt.strip()}\n\n"
        f"Task:\n{user_prompt.strip()}\n\n"
        "Answer directly from your own knowledge. Do not call tools, browse the "
        "web, or read/write files. Return ONLY the requested output."
    )

    proc = await asyncio.create_subprocess_exec(
        binary,
        "run",
        "--standalone",
        "--archived",
        "--model",
        model,
        "--format",
        "json",
        prompt,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd="/tmp",
    )
    try:
        stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=60.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        raise RuntimeError("OpenCode CLI timed out.")
    except asyncio.CancelledError:
        try:
            proc.kill()
            await proc.communicate()
        except ProcessLookupError:
            pass
        raise

    stdout = stdout_b.decode("utf-8", errors="replace")
    stderr = stderr_b.decode("utf-8", errors="replace").strip()
    if proc.returncode != 0:
        raise RuntimeError(f"OpenCode CLI exited {proc.returncode}: {stderr[:300]}")
    text = _parse_opencode_json_output(stdout)
    if not text:
        raise RuntimeError("OpenCode CLI returned empty output.")
    return text


async def _call_llm(db: Database, provider: str, system_prompt: str, user_prompt: str) -> str:
    if provider == "openai":
        return await _call_openai(db, system_prompt, user_prompt)
    if provider == "anthropic":
        return await _call_anthropic(db, system_prompt, user_prompt)
    if provider == "gemini":
        return await _call_gemini(db, system_prompt, user_prompt)
    if provider == "ollama":
        return await _call_ollama(db, system_prompt, user_prompt)
    if provider == "opencode":
        return await _call_opencode(db, system_prompt, user_prompt)
    raise ValueError(f"Unsupported LLM provider: {provider}")


def _norm_title(title: str) -> str:
    t = re.sub(r"\([^)]*\)", "", (title or "").lower())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _is_author_as_title(title: str, author: str) -> bool:
    """Reject hallucinated candidates where the model emitted the author name as the title."""
    tn = _norm_title(title)
    an = _norm_title(author)
    return bool(tn and an and tn == an)


async def _metadata_fallback_candidates(
    req: RecommendationRequest,
    profile_authors: list[str],
    exclude_keys: set[str],
    exclude_titles_norm: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Free metadata-only recommendation fallback using Open Library + Google Books."""
    queries: list[str] = []
    if req.similar_authors:
        for a in req.similar_authors[:3]:
            queries.append(a)
    if req.similar_books:
        for b in req.similar_books[:2]:
            queries.append(b)
    if req.tropes:
        queries.append(" ".join(req.tropes[:3]) + " fiction")
    if req.mood_prompt:
        queries.append(req.mood_prompt[:80])
    if not queries and profile_authors:
        queries.extend(profile_authors[:3])
    if not queries:
        queries = ["bestselling romance fantasy fiction", "cozy fantasy fiction"]

    candidates: list[dict[str, Any]] = []
    seen: set[str] = set()
    excluded_norm = exclude_titles_norm or set()
    for q in queries[:4]:
        hits = await search_catalog(q, limit=max(6, req.count + len(excluded_norm)))
        for h in hits:
            k = normalize_key(h["title"], h["author"])
            tn = _norm_title(h["title"])
            if k in exclude_keys or tn in excluded_norm or k in seen:
                continue
            seen.add(k)
            reason_bits = []
            if req.tropes:
                reason_bits.append(f"Matched against your mood/tropes ({', '.join(req.tropes[:3])})")
            elif req.similar_authors:
                reason_bits.append(f"Related to authors you enjoy ({', '.join(req.similar_authors[:2])})")
            else:
                reason_bits.append("Matched from Open Library & Google Books catalog")
            candidates.append(
                {
                    "title": h["title"],
                    "author": h["author"],
                    "isbn": h.get("isbn", ""),
                    "blurb": h.get("description", ""),
                    "reason": ". ".join(reason_bits) + ". (Add an LLM API key in Settings for deep trope-aware pitches!)",
                    "matched_tropes": req.tropes[:3],
                }
            )
    return candidates[: req.count]


def _candidate_to_initial_recommendation(
    cand: dict[str, Any], *, enriching: bool = True
) -> BookRecommendation:
    return BookRecommendation(
        title=str(cand.get("title") or "").strip(),
        author=str(cand.get("author") or "").strip(),
        isbn=str(cand.get("isbn") or "").strip(),
        published_year=cand.get("published_year"),
        page_count=cand.get("page_count"),
        cover_url=str(cand.get("cover_url") or "").strip(),
        description=str(cand.get("blurb") or cand.get("description") or "").strip(),
        reason=str(cand.get("reason") or "").strip(),
        matched_tropes=[str(t) for t in (cand.get("matched_tropes") or [])][:6],
        genres=[str(g) for g in (cand.get("genres") or [])][:6],
        verified=bool(cand.get("verified")),
        sources=[],
        enriching=enriching,
    )


def _record_catalog_book_safe(db: Database, data: dict[str, Any]) -> None:
    """Quietly mirror enriched book metadata into the shared verified catalog."""
    title = str(data.get("title") or "").strip()
    if not title:
        return
    has_details = bool(
        str(data.get("cover_url") or "").strip()
        or str(data.get("description") or "").strip()
        or (data.get("genres") or [])
    )
    if not has_details:
        return
    try:
        db.central_db.upsert_catalog_book(data)
    except Exception:
        pass


async def _enrich_candidate(
    client: httpx.AsyncClient, db: Database, cand: dict[str, Any]
) -> BookRecommendation:
    if cand.get("verified") and cand.get("cover_url") and cand.get("blurb"):
        meta = {
            "title": str(cand.get("title") or "").strip(),
            "author": str(cand.get("author") or "").strip(),
            "isbn": str(cand.get("isbn") or "").strip(),
            "published_year": cand.get("published_year"),
            "page_count": cand.get("page_count"),
            "cover_url": str(cand.get("cover_url") or "").strip(),
            "description": str(cand.get("blurb") or "").strip(),
            "genres": list(cand.get("genres") or [])[:6],
            "verified": True,
        }
    else:
        meta = await verify_and_enrich_book(
            client,
            title=str(cand.get("title") or "").strip(),
            author=str(cand.get("author") or "").strip(),
            isbn=str(cand.get("isbn") or "").strip(),
        )
        if cand.get("cover_url") and not meta["cover_url"]:
            meta["cover_url"] = str(cand["cover_url"]).strip()
        if cand.get("published_year") and not meta["published_year"]:
            meta["published_year"] = cand["published_year"]
        if cand.get("page_count") and not meta["page_count"]:
            meta["page_count"] = cand["page_count"]
        if cand.get("genres") and not meta["genres"]:
            meta["genres"] = list(cand["genres"])[:6]
        if cand.get("verified"):
            meta["verified"] = True
    description = meta["description"] or str(cand.get("blurb") or "").strip()
    _record_catalog_book_safe(
        db,
        {
            "title": meta["title"],
            "author": meta["author"],
            "isbn": meta["isbn"],
            "cover_url": meta["cover_url"],
            "description": description,
            "published_year": meta["published_year"],
            "page_count": meta["page_count"],
            "genres": meta["genres"],
            "verified": meta["verified"],
            "source": "recommendation",
        },
    )
    sources = await find_all_options(
        BookQuery(
            title=meta["title"],
            author=meta["author"],
            isbn=meta["isbn"],
        ),
        client,
        db,
    )
    return BookRecommendation(
        title=meta["title"],
        author=meta["author"],
        isbn=meta["isbn"],
        published_year=meta["published_year"],
        page_count=meta["page_count"],
        cover_url=meta["cover_url"],
        description=description,
        reason=str(cand.get("reason") or "").strip(),
        matched_tropes=[str(t) for t in (cand.get("matched_tropes") or [])][:6],
        genres=meta["genres"],
        verified=meta["verified"],
        sources=sources,
        enriching=False,
    )


async def run_recommendations_pipeline(
    db: Database,
    req: RecommendationRequest,
    *,
    on_stage: Callable[[str, str], None] | None = None,
    on_picks: Callable[[list[BookRecommendation], str, str], None] | None = None,
    on_book_enriched: Callable[[int, BookRecommendation, int, int], None] | None = None,
) -> RecommendationResponse:
    """Generate picks first, then progressively verify, enrich, and attach sources."""
    all_books = db.list_books(limit=5000)
    excluded_books = [
        b for b in all_books if b["shelf"] in ("read", "currently-reading", "dnf", "dismissed")
    ]
    session_exclude_titles = [t.strip() for t in (req.exclude_titles or []) if t and t.strip()]
    exclude_keys = {normalize_key(b["title"], b["author"]) for b in excluded_books}
    exclude_titles_lower = {b["title"].strip().lower() for b in excluded_books} | {
        t.lower() for t in session_exclude_titles
    }
    exclude_titles_norm = {_norm_title(b["title"]) for b in excluded_books} | {
        _norm_title(t) for t in session_exclude_titles
    }
    # "Hide forever" swipes are permanent exclusions across every Discover session.
    hidden_keys, hidden_titles = db.get_swipe_exclusion_keys(cooldown_days=0)
    exclude_keys |= hidden_keys
    exclude_titles_lower |= hidden_titles
    exclude_titles_norm |= hidden_titles
    exclude_titles_norm.discard("")

    profile = build_taste_profile(db)
    provider = resolve_llm_provider(db)
    hardcover_active = is_hardcover_configured(db)
    warning = ""
    raw_candidates: list[dict[str, Any]] = []
    hardcover_candidates: list[dict[str, Any]] = []
    hardcover_by_key: dict[str, dict[str, Any]] = {}

    mood_query = (req.mood_prompt or "").strip()
    has_explicit_query = bool(
        mood_query or req.tropes or req.similar_books or req.similar_authors
    )
    # When an LLM is handling a specific free-text mood/trope search (and the user
    # didn't ask for new releases only), skip pre-fetching generic Hardcover
    # recent releases so unrelated catalog titles don't drown out the search prompt.
    skip_hardcover_prefetch = (
        provider != "none" and bool(mood_query) and not req.new_releases_only
    )

    if hardcover_active and not skip_hardcover_prefetch:
        if on_stage:
            on_stage("catalog", "Checking live Hardcover catalog…")
        try:
            hardcover_candidates = await discover_hardcover_candidates(
                db,
                req,
                [a["author"] for a in profile.top_authors],
                exclude_keys,
                exclude_titles_lower,
                limit=max(req.count * 2, 16),
            )
            for hc in hardcover_candidates:
                hardcover_by_key[normalize_key(hc["title"], hc["author"])] = hc
        except Exception as exc:
            warning = f"Hardcover live lookup failed ({exc})."

    if provider != "none":
        if on_stage:
            on_stage(
                "picking",
                "Digging deeper for more picks…"
                if session_exclude_titles
                else "Picking books to match your mood & taste…",
            )
        current_year = datetime.now().year
        system_prompt = (
            "You are an expert, enthusiastic book concierge for FOIR (Fuck Off I'm Reading). "
            "Recommend REAL, ALREADY PUBLISHED books (published in or before "
            f"{current_year}, never unreleased or invented books). "
            "Never recommend any book on the reader's excluded list, and NEVER output an author's name as the book title. "
            "CRITICAL PRIORITY RULE: Whenever the reader provides a specific mood/trope search prompt, requested tropes, "
            "or similar books/authors, EVERY SINGLE book you recommend MUST genuinely satisfy that explicit request. "
            "Treat the Reader's Taste Profile and live swipe signals as SECONDARY tie-breakers for writing style, spice, "
            "and subgenre—NEVER let the general taste profile override or dilute the reader's explicit search request. "
            "Interpret romance & BookTok trope shorthand accurately: for example, 'when her boyfriends are boyfriends', "
            "'sword crossing', or 'MMF / MMFM' specifically means polyamorous / why-choose romance where the male love "
            "interests are romantically or sexually involved with EACH OTHER as well as the heroine—do NOT recommend plain MF "
            "monogamous romances or MFM reverse harems where the men only interact with the heroine. "
            "Prefer standalones or Book #1 of a series unless the reader has already read "
            "earlier books in that series. "
            "Respond ONLY with valid JSON: an array of objects with keys: "
            '"title" (string — real published book title, distinct from author), "author" (string), '
            '"blurb" (2-3 sentence engaging back-cover plot summary without spoilers), '
            '"reason" (2 crisp sentences explaining specifically how this book delivers on their exact requested mood/tropes), and '
            '"matched_tropes" (array of 2-5 short trope strings).'
        )

        user_parts = [f"Please recommend {req.count + 3} distinct books."]
        if mood_query:
            user_parts.append(
                f"PRIMARY SEARCH REQUEST (NON-NEGOTIABLE — EVERY SINGLE BOOK MUST MATCH THIS): {mood_query}"
            )
        if req.tropes:
            user_parts.append(
                f"REQUIRED TROPES / TAGS (every pick must fit these): {', '.join(req.tropes)}"
            )
        if req.similar_books:
            user_parts.append(f"Books she's been loving lately: {', '.join(req.similar_books)}")
        if req.similar_authors:
            user_parts.append(f"Authors she's been enjoying: {', '.join(req.similar_authors)}")
        if req.discovery_dial == "comfort":
            user_parts.append(
                "DISCOVERY DIAL — COMFORT: Favor beloved, widely acclaimed crowd-pleasers and "
                "comfort-hit authors readers reliably adore. Prioritize high-rated, satisfying, "
                "warmly reviewed books over obscure or challenging picks."
            )
        elif req.discovery_dial == "hidden_gems":
            user_parts.append(
                "DISCOVERY DIAL — HIDDEN GEMS: STRICTLY AVOID ubiquitous BookTok top-50 "
                "mega-bestsellers (e.g. Fourth Wing, ACOTAR, Colleen Hoover, Emily Henry, "
                "Twisted Love). Dig up underrated indie, Kindle Unlimited, backlist cult hits, "
                "and lesser-known authors with strong reviews instead of mainstream bestsellers."
            )
        if req.spice_level and req.spice_level != "any":
            user_parts.append(f"Spice / heat level: {req.spice_level}")
        if req.length_pref and req.length_pref != "any":
            length_desc = {
                "short": "Short & snappy (under 300 pages)",
                "medium": "Medium length (roughly 300–450 pages)",
                "long": "Chunky / immersive doorstopper (450+ pages)",
            }.get(req.length_pref, req.length_pref)
            user_parts.append(f"Preferred book length: {length_desc}")
        if req.avoid_warnings:
            user_parts.append(
                f"STRICTLY AVOID these content warnings / tropes: {', '.join(req.avoid_warnings)}"
            )
        if req.avoid_tropes:
            user_parts.append(
                f"STRICTLY AVOID these tropes / vibes (not in the mood for them): {', '.join(req.avoid_tropes)}"
            )
        if req.standalone_only:
            user_parts.append("Constraint: Standalone books ONLY (not part of an ongoing series).")
        if req.completed_series_only:
            user_parts.append("Constraint: If it's a series, it MUST be a completed series or standalone.")
        if req.new_releases_only:
            user_parts.append(
                f"Constraint: NEW RELEASES ONLY (published in {current_year - 1}–{current_year})."
            )

        if hardcover_candidates:
            hc_lines = []
            for hc in hardcover_candidates[:16]:
                yr = f" ({hc['published_year']})" if hc.get("published_year") else ""
                tags = ", ".join((hc.get("genres") or [])[:3] + (hc.get("moods") or [])[:3])
                tag_str = f" [{tags}]" if tags else ""
                hc_lines.append(f'- "{hc["title"]}" by {hc["author"] or "Unknown"}{yr}{tag_str}')
            if req.new_releases_only:
                user_parts.append(
                    "\nLive Hardcover New Releases (prefer picking from this verified list of recent books):\n"
                    + "\n".join(hc_lines)
                )
            else:
                user_parts.append(
                    "\nLive Hardcover Recent & Trending Candidates (you may include any great fits from here alongside your own picks):\n"
                    + "\n".join(hc_lines)
                )

        if req.use_taste_profile:
            profile_text = format_profile_for_prompt(profile)
            if profile_text:
                if has_explicit_query:
                    user_parts.append(
                        "\nReader's Taste Profile (SECONDARY tie-breaker for style, spice, and subgenre ONLY — "
                        "NEVER override the primary search request above):\n"
                        + profile_text
                    )
                else:
                    user_parts.append(f"\nReader's Taste Profile:\n{profile_text}")
            live_signals = format_live_signals_for_prompt(db)
            if live_signals:
                if has_explicit_query:
                    user_parts.append(
                        "\nLive feedback & swipe signals (secondary context ONLY — "
                        "do NOT override the primary search request):\n"
                        + live_signals
                    )
                else:
                    user_parts.append(f"\nLive feedback & swipe signals:\n{live_signals}")

        if session_exclude_titles:
            shown_sample = ", ".join(
                f'"{t}"' for t in session_exclude_titles[:100]
            )
            user_parts.append(
                "\nALREADY SHOWN IN THIS SESSION (DO NOT REPEAT ANY OF THESE — dig deeper for fresh, distinct recommendations): "
                + shown_sample
            )

        if excluded_books:
            excl_sample = ", ".join(
                f'"{b["title"]}"' for b in excluded_books[:250]
            )
            user_parts.append(
                f"\nALREADY READ / EXCLUDE (DO NOT RECOMMEND ANY OF THESE): {excl_sample}"
            )

        if mood_query or req.tropes:
            reminder_bits: list[str] = []
            if mood_query:
                reminder_bits.append(f'mood/trope search "{mood_query}"')
            if req.tropes:
                reminder_bits.append(f"tropes [{', '.join(req.tropes)}]")
            user_parts.append(
                "\nFINAL CHECK BEFORE RESPONDING: Verify that ALL recommended books genuinely satisfy the "
                + " and ".join(reminder_bits)
                + " (not just the general taste profile), have real book titles distinct from their authors, "
                "and are not on the excluded list."
            )

        try:
            raw_text = await _call_llm(db, provider, system_prompt, "\n".join(user_parts))
            parsed = _extract_json_payload(raw_text)
            if isinstance(parsed, dict):
                parsed = parsed.get("recommendations") or parsed.get("books") or []
            if isinstance(parsed, list):
                for item in parsed:
                    if isinstance(item, dict) and item.get("title"):
                        # Merge live Hardcover metadata if this title came from Hardcover
                        hc_match = hardcover_by_key.get(
                            normalize_key(str(item.get("title") or ""), str(item.get("author") or ""))
                        )
                        if hc_match:
                            merged = dict(hc_match)
                            merged.update({k: v for k, v in item.items() if v})
                            raw_candidates.append(merged)
                        else:
                            raw_candidates.append(item)
            if raw_candidates and hardcover_candidates:
                provider = f"{provider}+hardcover"
        except Exception as exc:
            if not hardcover_candidates and hardcover_active and skip_hardcover_prefetch:
                try:
                    hardcover_candidates = await discover_hardcover_candidates(
                        db,
                        req,
                        [a["author"] for a in profile.top_authors],
                        exclude_keys,
                        exclude_titles_lower,
                        limit=max(req.count * 2, 16),
                    )
                except Exception:
                    hardcover_candidates = []
            if hardcover_candidates:
                warning = f"LLM provider '{provider}' failed ({exc}); fell back to live Hardcover catalog."
                provider = "hardcover"
                raw_candidates = hardcover_candidates
            else:
                warning = (
                    f"LLM provider '{provider}' failed ({exc}); fell back to free catalog search."
                )
                provider = "metadata-fallback"

    if not raw_candidates:
        if hardcover_candidates:
            provider = "hardcover"
            raw_candidates = hardcover_candidates
        else:
            if on_stage:
                on_stage("picking", "Searching open book catalogs…")
            if provider == "none":
                provider = "metadata-fallback"
                warning = (
                    "Running in free catalog search mode (Open Library + Google Books). "
                    "Add a Hardcover API key (for live new releases) or an LLM key in Settings for deeper recommendations."
                )
            raw_candidates = await _metadata_fallback_candidates(
                req,
                [a["author"] for a in profile.top_authors],
                exclude_keys,
                exclude_titles_norm=exclude_titles_norm,
            )

    # Deduplicate against already read / dismissed / already shown in session
    filtered: list[dict[str, Any]] = []
    seen_rec: set[str] = set()
    seen_titles: set[str] = set()
    for c in raw_candidates:
        title = str(c.get("title") or "").strip()
        author = str(c.get("author") or "").strip()
        k = normalize_key(title, author)
        tn = _norm_title(title)
        if (
            not title
            or _is_author_as_title(title, author)
            or k in exclude_keys
            or title.lower() in exclude_titles_lower
            or tn in exclude_titles_norm
            or k in seen_rec
            or tn in seen_titles
        ):
            continue
        seen_rec.add(k)
        if tn:
            seen_titles.add(tn)
        filtered.append(c)

    filtered = filtered[: req.count]

    recommendations: list[BookRecommendation] = [
        _candidate_to_initial_recommendation(c, enriching=True) for c in filtered
    ]
    if on_picks:
        on_picks(list(recommendations), provider, warning)

    if filtered:
        enriched_done = 0
        total = len(filtered)

        async def _enrich_indexed(
            client: httpx.AsyncClient, idx: int, cand: dict[str, Any]
        ) -> None:
            nonlocal enriched_done
            try:
                enriched = await _enrich_candidate(client, db, cand)
            except Exception:
                enriched = _candidate_to_initial_recommendation(cand, enriching=False)
            recommendations[idx] = enriched
            enriched_done += 1
            if on_book_enriched:
                on_book_enriched(idx, enriched, enriched_done, total)

        async with httpx.AsyncClient() as client:
            await asyncio.gather(
                *(_enrich_indexed(client, i, c) for i, c in enumerate(filtered))
            )

    if recommendations:
        try:
            if db.central_db.count_users() > 1:
                from app.services.friend_signals import (
                    collect_friend_favorites,
                    lookup_friend_signal,
                )

                by_norm, by_isbn = collect_friend_favorites(
                    db.central_db,
                    exclude_user_id=int(getattr(db, "user_id", 1) or 1),
                )
                if by_norm or by_isbn:
                    for rec in recommendations:
                        count, label = lookup_friend_signal(
                            by_norm,
                            by_isbn,
                            title=rec.title,
                            author=rec.author,
                            isbn=rec.isbn,
                        )
                        rec.friend_loved_count = count
                        rec.friend_loved_label = label
        except Exception:
            pass

    response = RecommendationResponse(
        provider_used=provider,
        recommendations=recommendations,
        warning=warning,
    )
    if not session_exclude_titles:
        rec_id = db.log_recommendation(req.model_dump(), response.model_dump())
        response.recommendation_id = rec_id
    return response


async def get_recommendations(
    db: Database, req: RecommendationRequest
) -> RecommendationResponse:
    """Generate, verify, enrich, and attach book sources for recommendations."""
    return await run_recommendations_pipeline(db, req)


async def generate_taste_summary(db: Database) -> str:
    """Use the configured LLM (or heuristic fallback) to write a fun Reading DNA summary."""
    profile = build_taste_profile(db)
    profile_text = format_profile_for_prompt(profile)
    live_signals = format_live_signals_for_prompt(db)
    if live_signals:
        profile_text = f"{profile_text}\n{live_signals}".strip()
    if not profile_text:
        summary = "Import your Goodreads or Amazon Kindle history (or add a few favorite books) to unlock your Reading DNA!"
        db.save_profile_prefs(ai_summary=summary)
        return summary

    provider = resolve_llm_provider(db)
    if provider == "none":
        parts = []
        if profile.top_authors:
            top_a = ", ".join(a["author"] for a in profile.top_authors[:3])
            parts.append(f"You gravitate toward authors like {top_a}")
        if profile.top_genres:
            top_g = ", ".join(g["name"] for g in profile.top_genres[:4])
            parts.append(f"with strong themes of {top_g}")
        if profile.preferences.favorite_tropes:
            parts.append(
                f"and a soft spot for {', '.join(profile.preferences.favorite_tropes[:4])}"
            )
        hl_themes = (profile.highlight_signals or {}).get("resonance_themes") or []
        hl_count = int((profile.highlight_signals or {}).get("total_highlights") or 0)
        if hl_count > 0 and hl_themes:
            parts.append(
                f"Your {hl_count} saved passage highlight{'s' if hl_count != 1 else ''} spotlight "
                f"{', '.join(hl_themes[:3]).lower()}"
            )
        summary = (". ".join(parts) + ".") if parts else (
            f"You have {profile.stats['read']} books logged in your reading history—ready to discover your next favorite!"
        )
        db.save_profile_prefs(ai_summary=summary)
        return summary

    system_prompt = (
        "Write a warm, playful, insightful 3-sentence 'Reading DNA' profile summary for a reader "
        "based on their book history, preferences, and highlighted passages. Address them directly as 'You'. No bullet lists."
    )
    summary = await _call_llm(db, provider, system_prompt, profile_text)
    summary = summary.strip()
    db.save_profile_prefs(ai_summary=summary)
    return summary


def _length_matches(page_count: int | None, length_pref: str) -> bool:
    if not length_pref or length_pref == "any" or not page_count:
        return True
    if length_pref == "short":
        return page_count < 300
    if length_pref == "medium":
        return 280 <= page_count <= 460
    if length_pref == "long":
        return page_count >= 440
    return True


async def pick_from_tbr(db: Database, req: TbrPickRequest) -> RecommendationResponse:
    """Pick 1-N books already on the user's To Be Read shelf matching tonight's mood or via random spin."""
    tbr_books = db.list_books(shelf="to-read", limit=500)
    if not tbr_books:
        return RecommendationResponse(
            provider_used="tbr",
            recommendations=[],
            warning="Your To Be Read shelf is empty! Save a few books to TBR or import your Goodreads shelf first.",
        )

    provider = resolve_llm_provider(db)
    picked_items: list[tuple[dict[str, Any], str, list[str]]] = []
    warning = ""

    if req.mode == "random" or (
        not req.tropes and not req.mood_prompt and req.length_pref == "any" and req.spice_level == "any"
    ):
        pool = [b for b in tbr_books if _length_matches(b.get("page_count"), req.length_pref)] or tbr_books
        chosen = random.sample(pool, min(req.count, len(pool)))
        for b in chosen:
            picked_items.append(
                (
                    b,
                    "TBR Roulette spin — already waiting on your To Be Read shelf!",
                    (b.get("tropes") or b.get("genres") or [])[:4],
                )
            )
        provider_used = "tbr-roulette"
    elif provider != "none":
        tbr_catalog = "\n".join(
            f'- "{b["title"]}" by {b["author"] or "Unknown"}'
            + (f" ({b['page_count']}p)" if b.get("page_count") else "")
            + (f" [{', '.join((b.get('genres') or [])[:4])}]" if b.get("genres") else "")
            for b in tbr_books[:100]
        )
        system_prompt = (
            "You are FOIR's TBR concierge. Choose ONLY from the reader's provided To Be Read list — "
            "never invent titles outside the list. Respond ONLY with valid JSON: an array of objects "
            'with keys "title" (exact title from the list), "reason" (2 crisp sentences on why to pull '
            'this off their TBR tonight), and "matched_tropes" (array of 2-4 short tropes).'
        )
        parts = [f"Pick the best {min(req.count, len(tbr_books))} book(s) from this To Be Read list:"]
        if req.tropes:
            parts.append(f"Tonight's tropes: {', '.join(req.tropes)}")
        if req.mood_prompt:
            parts.append(f"Tonight's mood: {req.mood_prompt}")
        if req.spice_level != "any":
            parts.append(f"Spice preference: {req.spice_level}")
        if req.length_pref != "any":
            parts.append(f"Length preference: {req.length_pref}")
        if req.avoid_warnings:
            parts.append(f"Avoid: {', '.join(req.avoid_warnings)}")
        parts.append(f"\nReader's To Be Read shelf:\n{tbr_catalog}")

        by_title = {b["title"].strip().lower(): b for b in tbr_books}
        try:
            raw = await _call_llm(db, provider, system_prompt, "\n".join(parts))
            parsed = _extract_json_payload(raw)
            if isinstance(parsed, dict):
                parsed = parsed.get("recommendations") or parsed.get("books") or []
            if isinstance(parsed, list):
                for item in parsed:
                    if not isinstance(item, dict):
                        continue
                    t = str(item.get("title") or "").strip().lower()
                    matched_book = by_title.get(t)
                    if not matched_book:
                        matched_book = next(
                            (b for k, b in by_title.items() if t and (t in k or k in t)),
                            None,
                        )
                    if matched_book and all(p[0]["id"] != matched_book["id"] for p in picked_items):
                        picked_items.append(
                            (
                                matched_book,
                                str(item.get("reason") or "A strong match from your TBR shelf!").strip(),
                                [str(x) for x in (item.get("matched_tropes") or req.tropes[:3])][:5],
                            )
                        )
            provider_used = f"tbr-{provider}"
        except Exception as exc:
            warning = f"LLM TBR match failed ({exc}); used local TBR matching instead."
            provider_used = "tbr-local"
    else:
        provider_used = "tbr-local"

    # Local keyword/trope/length scoring fallback if needed
    if not picked_items:
        tokens = set(
            re.findall(
                r"[a-z0-9]+",
                " ".join(req.tropes + [req.mood_prompt]).lower(),
            )
        )
        scored: list[tuple[float, dict[str, Any]]] = []
        for b in tbr_books:
            hay = " ".join(
                [b["title"], b["author"], b.get("description") or ""]
                + (b.get("genres") or [])
                + (b.get("tropes") or [])
            ).lower()
            overlap = sum(1 for tok in tokens if len(tok) >= 3 and tok in hay)
            len_bonus = 1.5 if _length_matches(b.get("page_count"), req.length_pref) else 0.0
            scored.append((overlap + len_bonus + random.random() * 0.25, b))
        scored.sort(key=lambda x: x[0], reverse=True)
        for _, b in scored[: req.count]:
            picked_items.append(
                (
                    b,
                    "Picked from your To Be Read shelf to match tonight's vibe.",
                    (b.get("tropes") or b.get("genres") or req.tropes)[:4],
                )
            )

    async def hydrate_tbr(
        client: httpx.AsyncClient,
        book: dict[str, Any],
        reason: str,
        tropes: list[str],
    ) -> BookRecommendation:
        cover = book.get("cover_url") or ""
        desc = book.get("description") or ""
        year = book.get("published_year")
        pages = book.get("page_count")
        genres = book.get("genres") or []
        isbn = book.get("isbn") or ""
        if not cover or not pages:
            meta = await verify_and_enrich_book(
                client, title=book["title"], author=book["author"], isbn=isbn
            )
            cover = cover or meta["cover_url"]
            desc = desc or meta["description"]
            year = year or meta["published_year"]
            pages = pages or meta["page_count"]
            isbn = isbn or meta["isbn"]
            genres = sorted(set(genres) | set(meta["genres"]))[:6]
            db.apply_book_enrichment(book["id"], meta)
        sources = await find_all_options(
            BookQuery(title=book["title"], author=book["author"], isbn=isbn),
            client,
            db,
        )
        return BookRecommendation(
            title=book["title"],
            author=book["author"],
            isbn=isbn,
            published_year=year,
            page_count=pages,
            cover_url=cover,
            description=desc,
            reason=reason,
            matched_tropes=tropes,
            genres=genres,
            verified=True,
            sources=sources,
        )

    async with httpx.AsyncClient() as client:
        recs = list(
            await asyncio.gather(
                *(hydrate_tbr(client, b, reason, tropes) for b, reason, tropes in picked_items[: req.count])
            )
        )

    return RecommendationResponse(
        provider_used=provider_used,
        recommendations=recs,
        warning=warning,
    )


async def enrich_library_books(
    db: Database, limit: int = 20, retry: bool = False
) -> dict[str, int]:
    """Backfill missing covers, page counts, and genres for imported books."""
    limit = max(1, min(limit, 50))
    if retry:
        db.reset_enrichment_attempts()
    candidates, total_before = db.list_books_needing_enrichment(limit=limit)
    if not candidates:
        return {"checked": 0, "enriched": 0, "remaining": 0, "total_needing_before": 0}

    sem = asyncio.Semaphore(5)
    enriched = 0

    async def enrich_one(client: httpx.AsyncClient, book: dict[str, Any]) -> bool:
        async with sem:
            # Prefer the real cover shipped inside the EPUB over any web lookup.
            local_cover = ""
            if not (book.get("cover_url") or "").strip():
                local_cover = await asyncio.to_thread(ensure_epub_cover, db, book)
            meta = await verify_and_enrich_book(
                client,
                title=book["title"],
                author=book["author"],
                isbn=book.get("isbn") or "",
            )
            if (
                local_cover
                or meta.get("cover_url")
                or meta.get("genres")
                or meta.get("page_count")
            ):
                updated = db.apply_book_enrichment(book["id"], meta)
                if updated:
                    _record_catalog_book_safe(
                        db,
                        {
                            "title": updated.get("title") or book.get("title") or "",
                            "author": updated.get("author") or book.get("author") or "",
                            "isbn": updated.get("isbn") or meta.get("isbn") or "",
                            "cover_url": updated.get("cover_url") or "",
                            "description": updated.get("description") or "",
                            "published_year": updated.get("published_year"),
                            "page_count": updated.get("page_count"),
                            "genres": updated.get("genres") or [],
                            "tropes": updated.get("tropes") or [],
                            "series_name": updated.get("series_name") or "",
                            "series_position": updated.get("series_position"),
                            "series_id": updated.get("series_id"),
                            "series_total": updated.get("series_total"),
                            "verified": bool(meta.get("verified")),
                            "source": "library",
                        },
                    )
                return True
            db.mark_book_enrichment_attempted(book["id"])
            return False

    async with httpx.AsyncClient() as client:
        results = await asyncio.gather(*(enrich_one(client, b) for b in candidates))
        enriched = sum(1 for r in results if r)

    _, remaining = db.list_books_needing_enrichment(limit=1)
    return {
        "checked": len(candidates),
        "enriched": enriched,
        "remaining": max(0, remaining),
        "total_needing_before": total_before,
    }
