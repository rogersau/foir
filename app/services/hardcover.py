"""Hardcover.app GraphQL API client for live book discovery, new releases, and shelf sync."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

import httpx

from app.db import Database, get_effective_setting, normalize_key
from app.models import ImportResult, RecommendationRequest
from app.services.metadata import _is_same_work, _primary_author, clean_blurb, clean_genres

HARDCOVER_GRAPHQL_URL = "https://api.hardcover.app/v1/graphql"
HARDCOVER_TIMEOUT = 20.0

# Hardcover user_books.status_id -> FOIR shelf
STATUS_MAP: dict[int, str] = {
    1: "to-read",
    2: "currently-reading",
    3: "read",
    4: "currently-reading",  # Paused
    5: "dnf",
    6: "dismissed",
}


def _normalize_token(raw: str) -> str:
    token = (raw or "").strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token


def get_hardcover_token(db: Database) -> str:
    return _normalize_token(str(get_effective_setting(db, "hardcover_api_key") or ""))


def is_hardcover_configured(db: Database) -> bool:
    return bool(get_hardcover_token(db))


async def _graphql(
    token: str,
    query: str,
    variables: dict[str, Any] | None = None,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "User-Agent": "FOIR-Book-Finder/1.0",
    }
    payload: dict[str, Any] = {"query": query}
    if variables:
        payload["variables"] = variables

    async def _post(c: httpx.AsyncClient) -> dict[str, Any]:
        resp = await c.post(
            HARDCOVER_GRAPHQL_URL,
            headers=headers,
            json=payload,
            timeout=HARDCOVER_TIMEOUT,
        )
        resp.raise_for_status()
        body = resp.json()
        if isinstance(body, dict) and body.get("errors"):
            msgs = [str(e.get("message") or e) for e in body["errors"] if isinstance(e, dict)]
            raise RuntimeError("; ".join(msgs) or "Hardcover GraphQL error")
        return body.get("data") or {}

    if client is not None:
        return await _post(client)
    async with httpx.AsyncClient(timeout=HARDCOVER_TIMEOUT) as c:
        return await _post(c)


def _extract_year(release_date: Any, release_year: Any = None) -> int | None:
    if isinstance(release_year, int) and 1400 <= release_year <= 2100:
        return release_year
    if not release_date:
        return None
    m = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", str(release_date))
    return int(m.group(1)) if m else None


def _extract_cached_tags(cached_tags: Any) -> tuple[list[str], list[str], list[str]]:
    """Extract (genres, moods_and_tags, content_warnings) from Hardcover cached_tags JSONB."""
    genres: list[str] = []
    moods: list[str] = []
    warnings: list[str] = []
    if not isinstance(cached_tags, dict):
        return genres, moods, warnings

    for category, items in cached_tags.items():
        if not isinstance(items, list):
            continue
        cat_lower = str(category).lower()
        for item in items:
            if isinstance(item, dict):
                name = str(item.get("tag") or item.get("name") or "").strip()
            else:
                name = str(item).strip()
            if not name:
                continue
            if "genre" in cat_lower:
                genres.append(name)
            elif "warning" in cat_lower or "content" in cat_lower:
                warnings.append(name)
            else:
                moods.append(name)

    return list(dict.fromkeys(genres))[:8], list(dict.fromkeys(moods))[:10], list(dict.fromkeys(warnings))[:10]


def _extract_author(book: dict[str, Any]) -> str:
    contribs = book.get("contributions") or []
    names: list[str] = []
    for c in contribs:
        if isinstance(c, dict):
            author = c.get("author")
            if isinstance(author, dict) and author.get("name"):
                names.append(str(author["name"]).strip())
    if names:
        return ", ".join(dict.fromkeys(names))[:120]
    if book.get("author_names") and isinstance(book["author_names"], list):
        return ", ".join(str(a).strip() for a in book["author_names"] if a)[:120]
    return ""


def _extract_isbn(book: dict[str, Any]) -> str:
    for ed in book.get("editions") or []:
        if isinstance(ed, dict):
            isbn = str(ed.get("isbn_13") or ed.get("isbn_10") or "").strip()
            if isbn:
                return isbn
    isbns = book.get("isbns")
    if isinstance(isbns, list):
        for val in isbns:
            s = str(val or "").strip()
            if len(s) == 13:
                return s
        for val in isbns:
            s = str(val or "").strip()
            if s:
                return s
    return ""


def _extract_series_info(book: dict[str, Any]) -> tuple[str, float | None, int | None, int | None]:
    """Extract (series_name, position, series_id, series_total) from Hardcover book/search node."""
    # 1. Typesense search doc: featured_series object
    fs = book.get("featured_series")
    if isinstance(fs, dict):
        s_obj = fs.get("series") if isinstance(fs.get("series"), dict) else {}
        s_name = str(s_obj.get("name") or "").strip()
        s_id = s_obj.get("id")
        s_total = s_obj.get("primary_books_count") or s_obj.get("books_count")
        pos = fs.get("position")
        if pos is None:
            pos = book.get("featured_series_position")
        try:
            pos_f = float(pos) if pos is not None and str(pos).strip() != "" else None
        except (TypeError, ValueError):
            pos_f = None
        if s_name:
            return (
                s_name,
                pos_f,
                int(s_id) if isinstance(s_id, (int, float)) else None,
                int(s_total) if isinstance(s_total, (int, float)) and s_total > 0 else None,
            )

    # 2. Hasura GraphQL node: book_series list
    bs_list = book.get("book_series")
    if isinstance(bs_list, list) and bs_list:
        chosen = next(
            (b for b in bs_list if isinstance(b, dict) and b.get("featured")),
            bs_list[0],
        )
        if isinstance(chosen, dict):
            s_obj = chosen.get("series") if isinstance(chosen.get("series"), dict) else {}
            s_name = str(s_obj.get("name") or "").strip()
            s_id = s_obj.get("id")
            s_total = s_obj.get("primary_books_count") or s_obj.get("books_count")
            pos = chosen.get("position")
            try:
                pos_f = float(pos) if pos is not None and str(pos).strip() != "" else None
            except (TypeError, ValueError):
                pos_f = None
            if s_name:
                return (
                    s_name,
                    pos_f,
                    int(s_id) if isinstance(s_id, (int, float)) else None,
                    int(s_total) if isinstance(s_total, (int, float)) and s_total > 0 else None,
                )

    # 3. Fallback to Typesense series_names array
    s_names = book.get("series_names")
    if isinstance(s_names, list) and s_names:
        s_name = str(s_names[0] or "").strip()
        s_ids = book.get("series_ids")
        s_id = s_ids[0] if isinstance(s_ids, list) and s_ids else None
        pos = book.get("featured_series_position")
        try:
            pos_f = float(pos) if pos is not None and str(pos).strip() != "" else None
        except (TypeError, ValueError):
            pos_f = None
        if s_name:
            return (
                s_name,
                pos_f,
                int(s_id) if isinstance(s_id, (int, float)) else None,
                None,
            )

    return "", None, None, None


def _normalize_book_node(book: dict[str, Any]) -> dict[str, Any]:
    title = str(book.get("title") or "").strip()
    author = _extract_author(book)
    img = book.get("image")
    cover_url = str(img.get("url") or "").strip() if isinstance(img, dict) else str(img or "").strip()
    genres, moods, warnings = _extract_cached_tags(book.get("cached_tags"))
    if not genres and isinstance(book.get("genres"), list):
        genres = [str(g).strip() for g in book["genres"] if g][:8]
    if not moods and isinstance(book.get("moods"), list):
        moods = [str(m).strip() for m in book["moods"] if m][:10]
    if isinstance(book.get("tags"), list):
        for t in book["tags"]:
            ts = str(t).strip()
            if ts and ts not in moods:
                moods.append(ts)

    series_name, series_position, series_id, series_total = _extract_series_info(book)

    return {
        "hardcover_id": int(book["id"]) if str(book.get("id") or "").isdigit() else None,
        "title": title,
        "author": author,
        "isbn": _extract_isbn(book),
        "published_year": _extract_year(book.get("release_date"), book.get("release_year")),
        "release_date": str(book.get("release_date") or "").strip(),
        "page_count": int(book["pages"]) if isinstance(book.get("pages"), (int, float)) and book["pages"] else None,
        "cover_url": cover_url,
        "blurb": clean_blurb(book.get("description") or ""),
        "genres": genres[:6],
        "moods": moods[:8],
        "warnings": warnings[:8],
        "rating": float(book["rating"]) if isinstance(book.get("rating"), (int, float)) else None,
        "users_count": int(book["users_count"]) if isinstance(book.get("users_count"), (int, float)) else 0,
        "series_name": series_name,
        "series_position": series_position,
        "series_id": series_id,
        "series_total": series_total,
        "verified": True,
    }


async def test_hardcover_connection(db: Database) -> dict[str, Any]:
    """Verify the configured Hardcover API token and return basic account info."""
    token = get_hardcover_token(db)
    if not token:
        return {"configured": False, "ok": False, "error": "Hardcover API key is not configured."}

    query = """
    query MeStatus {
      me {
        id
        username
        name
        books_count
      }
    }
    """
    try:
        data = await _graphql(token, query)
        me = data.get("me")
        if isinstance(me, list):
            me = me[0] if me else None
        if not isinstance(me, dict):
            return {"configured": True, "ok": False, "error": "Unexpected response from Hardcover API."}
        return {
            "configured": True,
            "ok": True,
            "username": str(me.get("username") or ""),
            "name": str(me.get("name") or ""),
            "books_count": int(me.get("books_count") or 0),
        }
    except Exception as exc:
        return {"configured": True, "ok": False, "error": str(exc)}


async def sync_hardcover_library(db: Database) -> ImportResult:
    """Import/sync the authenticated user's Hardcover shelves into FOIR."""
    token = get_hardcover_token(db)
    if not token:
        raise ValueError("Hardcover API key is not configured. Add it in Settings first.")

    query = """
    query SyncUserBooks {
      me {
        username
        user_books(limit: 500, order_by: { updated_at: desc }) {
          status_id
          rating
          date_added
          updated_at
          book {
            id
            title
            release_date
            pages
            description
            cached_tags
            image { url }
            contributions { author { name } }
            editions(limit: 2) { isbn_13 isbn_10 }
            book_series(limit: 3) {
              position
              featured
              series { id name primary_books_count books_count }
            }
          }
        }
      }
    }
    """
    data = await _graphql(token, query)
    me = data.get("me")
    if isinstance(me, list):
        me = me[0] if me else {}
    if not isinstance(me, dict):
        me = {}
    user_books = me.get("user_books") or []

    imported = 0
    updated = 0
    skipped = 0
    samples: list[str] = []

    for ub in user_books:
        if not isinstance(ub, dict):
            skipped += 1
            continue
        book = ub.get("book")
        if not isinstance(book, dict) or not book.get("title"):
            skipped += 1
            continue

        norm = _normalize_book_node(book)
        if not norm["title"]:
            skipped += 1
            continue

        status_id = int(ub.get("status_id") or 1)
        shelf = STATUS_MAP.get(status_id, "to-read")
        raw_rating = ub.get("rating")
        rating: int | None = None
        if isinstance(raw_rating, (int, float)) and raw_rating > 0:
            rating = max(1, min(5, int(round(raw_rating))))

        date_read = ""
        if shelf == "read":
            raw_dt = str(ub.get("updated_at") or ub.get("date_added") or "")
            date_read = raw_dt[:10] if len(raw_dt) >= 10 else ""

        _, action = db.upsert_book(
            {
                "title": norm["title"],
                "author": norm["author"],
                "isbn": norm["isbn"],
                "shelf": shelf,
                "rating": rating,
                "date_read": date_read,
                "cover_url": norm["cover_url"],
                "description": norm["blurb"],
                "published_year": norm["published_year"],
                "page_count": norm["page_count"],
                "genres": norm["genres"],
                "tropes": norm["moods"][:6],
                "series_name": norm.get("series_name") or "",
                "series_position": norm.get("series_position"),
                "series_id": norm.get("series_id"),
                "series_total": norm.get("series_total"),
                "source_origin": "hardcover",
            }
        )
        if action == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 8:
            samples.append(norm["title"])

    username = str(me.get("username") or "").strip()
    notes = [f"Synced from Hardcover account @{username}." if username else "Synced from Hardcover."]
    return ImportResult(
        source="hardcover",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=len(user_books),
        sample_titles=samples,
        notes=notes,
    )


async def fetch_hardcover_new_releases(
    db: Database,
    *,
    months_back: int = 18,
    limit: int = 30,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Fetch popular recently published books directly from Hardcover."""
    token = get_hardcover_token(db)
    if not token:
        return []

    today = date.today()
    cutoff = today - timedelta(days=months_back * 30)
    query = """
    query RecentReleases($since: date!, $today: date!, $limit: Int!) {
      books(
        where: {
          release_date: { _gte: $since, _lte: $today }
          users_count: { _gte: 5 }
        }
        order_by: { users_count: desc }
        limit: $limit
      ) {
        id
        title
        release_date
        pages
        description
        rating
        users_count
        cached_tags
        image { url }
        contributions { author { name } }
        editions(limit: 2) { isbn_13 isbn_10 }
      }
    }
    """
    try:
        data = await _graphql(
            token,
            query,
            variables={"since": cutoff.isoformat(), "today": today.isoformat(), "limit": limit},
            client=client,
        )
        return [_normalize_book_node(b) for b in (data.get("books") or []) if isinstance(b, dict) and b.get("title")]
    except Exception:
        return []


async def search_hardcover_books(
    db: Database,
    query_text: str,
    *,
    limit: int = 12,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Search Hardcover's live catalog using its Typesense-backed search query (with SQL fallback)."""
    token = get_hardcover_token(db)
    q = (query_text or "").strip()
    if not token or not q:
        return []

    search_gql = """
    query SearchHardcover($q: String!, $limit: Int!) {
      search(query: $q, query_type: "Book", per_page: $limit, page: 1) {
        results
      }
    }
    """
    try:
        data = await _graphql(token, search_gql, variables={"q": q, "limit": limit}, client=client)
        results = (data.get("search") or {}).get("results") or {}
        hits = results.get("hits") if isinstance(results, dict) else []
        out: list[dict[str, Any]] = []
        for h in hits or []:
            doc = h.get("document") if isinstance(h, dict) else None
            if isinstance(doc, dict) and doc.get("title"):
                out.append(_normalize_book_node(doc))
        if out:
            return out
    except Exception:
        pass

    # Fallback to Hasura title/author ilike search
    fallback_gql = """
    query FallbackBooks($pattern: String!, $limit: Int!) {
      books(
        where: {
          _or: [
            { title: { _ilike: $pattern } }
            { contributions: { author: { name: { _ilike: $pattern } } } }
          ]
        }
        order_by: { users_count: desc }
        limit: $limit
      ) {
        id
        title
        release_date
        pages
        description
        rating
        users_count
        cached_tags
        image { url }
        contributions { author { name } }
        editions(limit: 2) { isbn_13 isbn_10 }
      }
    }
    """
    try:
        data = await _graphql(
            token,
            fallback_gql,
            variables={"pattern": f"%{q}%", "limit": limit},
            client=client,
        )
        return [_normalize_book_node(b) for b in (data.get("books") or []) if isinstance(b, dict) and b.get("title")]
    except Exception:
        return []


async def lookup_hardcover_book(
    db: Database,
    *,
    title: str = "",
    author: str = "",
    isbn: str = "",
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    """Find a single strictly verified book on Hardcover for metadata/blurb enrichment."""
    if not is_hardcover_configured(db):
        return None
    clean_title = (title or "").strip()
    clean_author = (author or "").strip()
    clean_isbn = re.sub(r"[^0-9Xx]", "", isbn or "")
    if not clean_title and not clean_isbn:
        return None

    primary_author = _primary_author(clean_author)

    async def _search_and_match(q: str) -> dict[str, Any] | None:
        hits = await search_hardcover_books(db, q, limit=6, client=client)
        matching = [
            h
            for h in hits
            if _is_same_work(
                clean_title,
                clean_author,
                h.get("title") or "",
                h.get("author") or "",
                requested_isbn=clean_isbn,
                found_isbns=[h["isbn"]] if h.get("isbn") else (),
            )
        ]
        if not matching:
            return None
        chosen = next((m for m in matching if (m.get("blurb") or "").strip()), matching[0])
        return {
            "title": chosen.get("title") or clean_title,
            "author": chosen.get("author") or clean_author,
            "isbn": chosen.get("isbn") or clean_isbn,
            "published_year": chosen.get("published_year"),
            "page_count": chosen.get("page_count"),
            "cover_url": chosen.get("cover_url") or "",
            "description": clean_blurb(chosen.get("blurb") or ""),
            "genres": clean_genres(chosen.get("genres") or [], limit=6),
            "verified": True,
        }

    q_primary = (
        f"{clean_title} {primary_author}".strip()
        if clean_title
        else clean_isbn
    )
    found = await _search_and_match(q_primary)
    if found is None and clean_title and primary_author:
        found = await _search_and_match(clean_title)
    return found


def _matches_length(pages: int | None, length_pref: str) -> bool:
    if not length_pref or length_pref == "any" or not pages:
        return True
    if length_pref == "short":
        return pages < 300
    if length_pref == "medium":
        return 280 <= pages <= 460
    if length_pref == "long":
        return pages >= 440
    return True


async def discover_hardcover_candidates(
    db: Database,
    req: RecommendationRequest,
    profile_authors: list[str],
    exclude_keys: set[str],
    exclude_titles_lower: set[str] | None = None,
    *,
    limit: int | None = None,
) -> list[dict[str, Any]]:
    """Fetch and rank live Hardcover books matching the user's request & taste profile."""
    if not is_hardcover_configured(db):
        return []

    target_limit = limit or req.count
    excl_titles = exclude_titles_lower or set()
    queries: list[str] = []
    for a in req.similar_authors[:2]:
        queries.append(a)
    for b in req.similar_books[:2]:
        queries.append(b)
    if req.tropes:
        queries.append(" ".join(req.tropes[:3]))
    if req.mood_prompt:
        queries.append(req.mood_prompt[:80])
    if not queries and profile_authors:
        queries.extend(profile_authors[:2])

    pool: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=HARDCOVER_TIMEOUT) as client:
        # Always pull recent releases so fresh titles are in the pool
        recent = await fetch_hardcover_new_releases(
            db,
            months_back=12 if req.new_releases_only else 18,
            limit=40 if req.new_releases_only else 20,
            client=client,
        )
        pool.extend(recent)

        for q in queries[:3]:
            hits = await search_hardcover_books(db, q, limit=12, client=client)
            pool.extend(hits)

    current_year = date.today().year
    min_new_year = current_year - 1
    want_tokens = set(
        re.findall(
            r"[a-z0-9]+",
            " ".join(req.tropes + req.similar_authors + [req.mood_prompt]).lower(),
        )
    )
    avoid_tokens = [w.strip().lower() for w in req.avoid_warnings if w.strip()]

    scored: list[tuple[float, dict[str, Any]]] = []
    seen: set[str] = set()

    for book in pool:
        title = book.get("title") or ""
        author = book.get("author") or ""
        k = normalize_key(title, author)
        if not title or k in exclude_keys or title.lower() in excl_titles or k in seen:
            continue
        seen.add(k)

        pub_year = book.get("published_year")
        if req.new_releases_only and (not pub_year or pub_year < min_new_year):
            continue

        hay = " ".join(
            [title, author, book.get("blurb") or ""]
            + (book.get("genres") or [])
            + (book.get("moods") or [])
            + (book.get("warnings") or [])
        ).lower()

        # Respect avoid / content warnings
        if any(aw in hay for aw in avoid_tokens):
            continue

        score = 0.0
        matched_tags: list[str] = []
        for t in req.tropes:
            if t.lower() in hay:
                score += 3.0
                matched_tags.append(t)
        for tok in want_tokens:
            if len(tok) >= 4 and tok in hay:
                score += 0.8

        if _matches_length(book.get("page_count"), req.length_pref):
            score += 1.0
        elif req.length_pref != "any":
            score -= 2.0

        rating = book.get("rating")
        if isinstance(rating, (int, float)) and rating > 0:
            score += min(rating, 5.0) * 0.4
        users_count = book.get("users_count") or 0
        if users_count >= 50:
            score += 0.8
        if pub_year and pub_year >= min_new_year:
            score += 1.5 if req.new_releases_only else 0.6

        # Build an informative human-readable reason
        reason_bits: list[str] = []
        if pub_year and pub_year >= min_new_year:
            reason_bits.append(f"Recent {pub_year} release on Hardcover")
        else:
            reason_bits.append("Trending on Hardcover")
        if isinstance(rating, (int, float)) and rating > 0:
            reason_bits.append(f"rated {rating:.1f}★")
        if matched_tags:
            reason_bits.append(f"matches {', '.join(matched_tags[:3])}")
        elif book.get("moods"):
            reason_bits.append(f"vibes: {', '.join(book['moods'][:3])}")

        candidate = dict(book)
        candidate["reason"] = " · ".join(reason_bits) + "."
        candidate["matched_tropes"] = (matched_tags or book.get("moods") or book.get("genres") or [])[:5]
        scored.append((score, candidate))

    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:target_limit]]


async def fetch_hardcover_series_books(
    db: Database,
    series_id: int,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any] | None:
    """Fetch canonical ordered books in a Hardcover series, deduplicating translations & audio splits."""
    token = get_hardcover_token(db)
    if not token or not series_id:
        return None

    query = """
    query SeriesBooks($sid: Int!) {
      series_by_pk(id: $sid) {
        id
        name
        primary_books_count
        book_series(
          where: { featured: { _eq: true }, book: { compilation: { _eq: false } } }
          order_by: [{ position: asc }, { book: { users_count: desc } }]
          limit: 80
        ) {
          position
          details
          featured
          book {
            id
            title
            release_date
            pages
            description
            users_count
            image { url }
            contributions { author { name } }
          }
        }
      }
    }
    """
    try:
        data = await _graphql(token, query, variables={"sid": int(series_id)}, client=client)
        series = data.get("series_by_pk")
        if not isinstance(series, dict) or not series.get("name"):
            return None

        # Deduplicate by position, keeping the highest users_count canonical edition.
        # Skip GraphicAudio split entries like ".1"/".2" ("Part 1 of 2").
        by_pos: dict[float, dict[str, Any]] = {}
        for item in series.get("book_series") or []:
            if not isinstance(item, dict):
                continue
            raw_pos = item.get("position")
            book = item.get("book")
            if raw_pos is None or not isinstance(book, dict) or not book.get("title"):
                continue
            try:
                pos = round(float(raw_pos), 2)
            except (TypeError, ValueError):
                continue
            if pos < 0:
                continue
            title = str(book.get("title") or "").strip()
            # Filter out GraphicAudio multi-part splits (e.g., 1.1 "Part 1 of 2")
            frac = round(pos - int(pos), 2)
            if frac not in (0.0, 0.5) and re.search(r"\bpart\s+\d+\s+of\s+\d+\b", title, re.IGNORECASE):
                continue
            users_count = int(book.get("users_count") or 0)
            existing = by_pos.get(pos)
            if existing is None or users_count > existing["users_count"]:
                img = book.get("image")
                cover_url = str(img.get("url") or "").strip() if isinstance(img, dict) else ""
                by_pos[pos] = {
                    "position": pos,
                    "title": title,
                    "author": _extract_author(book),
                    "release_date": str(book.get("release_date") or "").strip(),
                    "published_year": _extract_year(book.get("release_date")),
                    "page_count": int(book["pages"]) if isinstance(book.get("pages"), (int, float)) and book["pages"] else None,
                    "cover_url": cover_url,
                    "description": clean_blurb(book.get("description") or ""),
                    "users_count": users_count,
                }

        ordered = [by_pos[p] for p in sorted(by_pos.keys())]
        # Drop low-signal non-integer noise entries if there are already clean primary books
        cleaned: list[dict[str, Any]] = []
        for entry in ordered:
            frac = round(entry["position"] - int(entry["position"]), 2)
            if frac not in (0.0, 0.5) and entry["users_count"] < 25:
                continue
            cleaned.append(entry)

        return {
            "series_id": int(series["id"]),
            "series_name": str(series["name"]).strip(),
            "primary_books_count": int(series.get("primary_books_count") or len([b for b in cleaned if b["position"] == int(b["position"])])),
            "books": cleaned,
        }
    except Exception:
        return None
