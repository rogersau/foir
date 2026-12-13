"""Book metadata lookup, blurb fetching, and publication verification via Open Library and Google Books."""

from __future__ import annotations

import asyncio
import difflib
import html
import re
from datetime import datetime
from typing import Any

import httpx

from app.config import settings
from app.services.matching import normalize_text, token_set

USER_AGENT = "FOIR-Book-Finder/1.0 (https://github.com/local/foir)"


def _extract_year(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw if 1400 <= raw <= 2100 else None
    m = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", str(raw))
    return int(m.group(1)) if m else None


def _clean_isbn(raw: str) -> str:
    return re.sub(r"[^0-9Xx]", "", raw or "")


def _canonical_title(text: str) -> str:
    """Normalized title with a leading article removed, so 'The Dune' == 'Dune'."""
    norm = normalize_text(text)
    for article in ("the ", "a ", "an "):
        if norm.startswith(article):
            return norm[len(article) :]
    return norm


def _titles_match(requested: str, found: str) -> bool:
    """True when a catalog title plausibly is the requested title.

    Tolerates leading articles and subtitle/series suffixes, but not a
    genuinely different title that merely shares the first word (so a
    search for "Dune" cannot borrow "Dune Messiah"'s cover).
    """
    req_raw = (requested or "").strip().lower()
    found_raw = (found or "").strip().lower()
    if not req_raw or not found_raw:
        return False

    req_norm = _canonical_title(requested)
    found_norm = _canonical_title(found)
    if req_norm == found_norm:
        return True

    # An explicitly separated subtitle/series suffix is the same work.
    if found_raw.startswith(req_raw):
        remainder = found_raw[len(req_raw) :].lstrip()
        if remainder[:1] in ":(-–—" or remainder.startswith("- "):
            return True

    req_tokens, found_tokens = token_set(requested), token_set(found)
    if (
        req_tokens
        and found_tokens
        and (req_tokens <= found_tokens or found_tokens <= req_tokens)
        and min(len(req_tokens), len(found_tokens)) >= 2
    ):
        return True

    return difflib.SequenceMatcher(None, req_norm, found_norm).ratio() >= 0.9


def _authors_match(requested: str, found: str) -> bool:
    """Author is a soft signal: catalogs add co-authors or initials.

    Token overlap only — character similarity would confuse relatives who
    share a surname (Frank Herbert vs Brian Herbert).
    """
    if not requested.strip() or not found.strip():
        return True
    req_tokens, found_tokens = token_set(requested), token_set(found)
    if not req_tokens or not found_tokens:
        return True
    overlap = len(req_tokens & found_tokens) / min(len(req_tokens), len(found_tokens))
    if overlap >= 0.8:
        return True
    # Spelling/spacing variants of the same name ("Le Guin" vs "LeGuin").
    return (
        difflib.SequenceMatcher(
            None, normalize_text(requested), normalize_text(found)
        ).ratio()
        >= 0.9
    )


def _is_same_work(
    title: str,
    author: str,
    found_title: str,
    found_author: str,
    *,
    requested_isbn: str = "",
    found_isbns: tuple[str, ...] | list[str] = (),
) -> bool:
    """Decide whether a catalog hit is the requested book, not just any hit."""
    cleaned = _clean_isbn(requested_isbn)
    if cleaned and cleaned in {_clean_isbn(str(i)) for i in found_isbns if i}:
        return True
    if not title.strip():
        return True  # ISBN/code-only lookup: the query itself is the identifier
    return _titles_match(title, found_title) and _authors_match(author, found_author)


def clean_blurb(raw: Any, max_len: int = 900) -> str:
    """Normalize book blurbs from Open Library / Google Books into clean readable prose."""
    if not raw:
        return ""
    if isinstance(raw, dict):
        text = str(raw.get("value") or "")
    elif isinstance(raw, list):
        text = " ".join(str(x) for x in raw if x)
    else:
        text = str(raw)

    text = html.unescape(text)
    # Remove HTML tags
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    # Strip Open Library markdown reference footers like "----------\n[1]: https://..."
    text = re.split(r"\n\s*-{3,}\s*\n", text)[0]
    text = re.sub(r"\[\d+\]:\s*https?://\S+", "", text)
    # Replace markdown links [text](url) or [text][1] with plain text
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\[\d+\]", r"\1", text)
    # Collapse excessive whitespace while preserving paragraphs
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()

    if len(text) > max_len:
        cut = text[:max_len].rsplit(" ", 1)[0].rstrip(",;:")
        text = cut + "…"
    return text


async def _fetch_open_library_work_blurb(
    client: httpx.AsyncClient, work_key: str
) -> str:
    """Fetch the back-cover blurb from Open Library's /works/{id}.json endpoint."""
    if not work_key or not work_key.startswith("/works/"):
        return ""
    try:
        resp = await client.get(
            f"https://openlibrary.org{work_key}.json",
            headers={"User-Agent": USER_AGENT},
            timeout=5.0,
        )
        if resp.status_code != 200:
            return ""
        data = resp.json()
        return clean_blurb(data.get("description"))
    except Exception:
        return ""


async def lookup_google_books(
    client: httpx.AsyncClient,
    title: str = "",
    author: str = "",
    isbn: str = "",
    query: str = "",
) -> dict[str, Any] | None:
    """Query Google Books Volumes API for a single best match."""
    q_parts: list[str] = []
    cleaned_isbn = _clean_isbn(isbn)
    if cleaned_isbn:
        q_parts.append(f"isbn:{cleaned_isbn}")
    elif query:
        q_parts.append(query)
    else:
        if title:
            q_parts.append(f'intitle:"{title}"')
        if author:
            q_parts.append(f'inauthor:"{author}"')
    if not q_parts:
        return None

    async def _run(q: str) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"q": q, "maxResults": 3}
        if settings.google_books_api_key:
            params["key"] = settings.google_books_api_key
        resp = await client.get(
            "https://www.googleapis.com/books/v1/volumes",
            params=params,
            timeout=8.0,
        )
        if resp.status_code != 200:
            return []
        return resp.json().get("items") or []

    try:
        items = await _run(" ".join(q_parts))
        if not items and title and not cleaned_isbn and not query:
            items = await _run(f"{title} {author}".strip())
        if not items:
            return None

        def _info(item: dict[str, Any]) -> dict[str, Any]:
            return item.get("volumeInfo") or {}

        # Only accept a volume that is actually the requested book; a
        # partial query can return a same-title-by-someone-else hit.
        matching = [
            it
            for it in items
            if _is_same_work(
                title,
                author,
                _info(it).get("title") or "",
                ", ".join(_info(it).get("authors") or []),
                requested_isbn=cleaned_isbn,
                found_isbns=[
                    str(i.get("identifier") or "")
                    for i in _info(it).get("industryIdentifiers") or []
                ],
            )
        ]
        if not matching:
            return None

        # Prefer an item that actually has a description
        chosen = next(
            (it for it in matching if _info(it).get("description")),
            matching[0],
        )
        info = chosen.get("volumeInfo") or {}
        found_isbn = ""
        for ident in info.get("industryIdentifiers") or []:
            if ident.get("type") == "ISBN_13":
                found_isbn = ident.get("identifier", "")
                break
            if ident.get("type") == "ISBN_10" and not found_isbn:
                found_isbn = ident.get("identifier", "")

        image_links = info.get("imageLinks") or {}
        cover = (
            image_links.get("thumbnail")
            or image_links.get("smallThumbnail")
            or ""
        )
        if cover.startswith("http://"):
            cover = "https://" + cover[len("http://") :]

        authors = info.get("authors") or []
        return {
            "title": info.get("title") or title,
            "author": ", ".join(authors) if authors else author,
            "isbn": found_isbn or cleaned_isbn,
            "published_year": _extract_year(info.get("publishedDate")),
            "page_count": info.get("pageCount"),
            "cover_url": cover,
            "description": clean_blurb(info.get("description")),
            "genres": (info.get("categories") or [])[:5],
            "verified": True,
        }
    except Exception:
        return None


async def lookup_open_library(
    client: httpx.AsyncClient,
    title: str = "",
    author: str = "",
    isbn: str = "",
    fetch_blurb: bool = True,
) -> dict[str, Any] | None:
    """Query Open Library Search API + Works JSON for book metadata, cover, and blurb."""
    params: dict[str, Any] = {
        "limit": 3,
        "fields": "key,title,author_name,first_publish_year,number_of_pages_median,cover_i,isbn,subject,first_sentence",
    }
    cleaned_isbn = _clean_isbn(isbn)
    if cleaned_isbn:
        params["isbn"] = cleaned_isbn
    else:
        if title:
            params["title"] = title
        if author:
            params["author"] = author
    if len(params) == 2:
        return None

    try:
        resp = await client.get(
            "https://openlibrary.org/search.json",
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return None
        docs = resp.json().get("docs") or []
        if not docs:
            return None
        doc = next(
            (
                d
                for d in docs
                if _is_same_work(
                    title,
                    author,
                    d.get("title") or "",
                    ", ".join(d.get("author_name") or []),
                    requested_isbn=cleaned_isbn,
                    found_isbns=d.get("isbn") or [],
                )
            ),
            None,
        )
        if not doc:
            return None
        cover_i = doc.get("cover_i")
        cover_url = (
            f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg"
            if cover_i
            else ""
        )
        isbns = doc.get("isbn") or []
        isbn13 = next((i for i in isbns if len(i) == 13), isbns[0] if isbns else cleaned_isbn)
        authors = doc.get("author_name") or []
        subjects = [s for s in (doc.get("subject") or [])[:8] if len(s) < 40][:5]

        blurb = ""
        work_key = doc.get("key") or ""
        if fetch_blurb and work_key:
            blurb = await _fetch_open_library_work_blurb(client, work_key)
        if not blurb and doc.get("first_sentence"):
            blurb = clean_blurb(doc.get("first_sentence"), max_len=400)

        return {
            "title": doc.get("title") or title,
            "author": ", ".join(authors[:2]) if authors else author,
            "isbn": isbn13,
            "published_year": _extract_year(doc.get("first_publish_year")),
            "page_count": doc.get("number_of_pages_median"),
            "cover_url": cover_url,
            "description": blurb,
            "genres": subjects,
            "verified": True,
        }
    except Exception:
        return None


async def verify_and_enrich_book(
    client: httpx.AsyncClient,
    title: str,
    author: str = "",
    isbn: str = "",
) -> dict[str, Any]:
    """Enrich a book from Open Library + Google Books (including blurb) and verify publication."""
    ol_task = lookup_open_library(client, title=title, author=author, isbn=isbn, fetch_blurb=True)
    gb_task = lookup_google_books(client, title=title, author=author, isbn=isbn)
    ol, gb = await asyncio.gather(ol_task, gb_task)

    merged: dict[str, Any] = {
        "title": title,
        "author": author,
        "isbn": _clean_isbn(isbn),
        "published_year": None,
        "page_count": None,
        "cover_url": "",
        "description": "",
        "genres": [],
        "verified": False,
    }

    for src in (ol, gb):
        if not src:
            continue
        merged["verified"] = True
        if not merged["author"] and src.get("author"):
            merged["author"] = src["author"]
        if not merged["isbn"] and src.get("isbn"):
            merged["isbn"] = src["isbn"]
        if not merged["published_year"] and src.get("published_year"):
            merged["published_year"] = src["published_year"]
        if not merged["page_count"] and src.get("page_count"):
            merged["page_count"] = src["page_count"]
        if not merged["cover_url"] and src.get("cover_url"):
            merged["cover_url"] = src["cover_url"]
        if not merged["description"] and src.get("description"):
            merged["description"] = src["description"]
        if src.get("genres"):
            merged["genres"] = sorted(set(merged["genres"]) | set(src["genres"]))[:6]

    # Prefer the longer / richer blurb between Google Books and Open Library
    ol_desc = (ol or {}).get("description") or ""
    gb_desc = (gb or {}).get("description") or ""
    if gb_desc and len(gb_desc) >= len(ol_desc):
        merged["description"] = gb_desc
    elif ol_desc:
        merged["description"] = ol_desc

    current_year = datetime.now().year
    if merged["published_year"] and merged["published_year"] > current_year:
        merged["verified"] = False

    return merged


async def search_catalog(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Search Open Library + Google Books with blurbs for manual 'Add Book' search."""
    if not query.strip():
        return []
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    work_keys: list[tuple[int, str]] = []

    async with httpx.AsyncClient() as client:
        # Query Open Library first (generous rate limits, no key needed)
        try:
            resp = await client.get(
                "https://openlibrary.org/search.json",
                params={
                    "q": query.strip(),
                    "limit": limit,
                    "fields": "key,title,author_name,first_publish_year,number_of_pages_median,cover_i,isbn,subject,first_sentence",
                },
                headers={"User-Agent": USER_AGENT},
                timeout=8.0,
            )
            if resp.status_code == 200:
                for doc in resp.json().get("docs") or []:
                    title = doc.get("title") or ""
                    authors = doc.get("author_name") or []
                    author = ", ".join(authors[:2])
                    if not title:
                        continue
                    key = f"{title.lower()}::{author.lower()}"
                    if key in seen:
                        continue
                    seen.add(key)
                    cover_i = doc.get("cover_i")
                    isbns = doc.get("isbn") or []
                    isbn13 = next((i for i in isbns if len(i) == 13), isbns[0] if isbns else "")
                    idx = len(results)
                    if doc.get("key"):
                        work_keys.append((idx, doc["key"]))
                    results.append(
                        {
                            "title": title,
                            "author": author,
                            "isbn": isbn13,
                            "published_year": _extract_year(doc.get("first_publish_year")),
                            "page_count": doc.get("number_of_pages_median"),
                            "cover_url": (
                                f"https://covers.openlibrary.org/b/id/{cover_i}-M.jpg"
                                if cover_i
                                else ""
                            ),
                            "description": clean_blurb(doc.get("first_sentence"), max_len=350),
                            "genres": [
                                s for s in (doc.get("subject") or [])[:8] if len(s) < 40
                            ][:4],
                        }
                    )
        except Exception:
            pass

        # Concurrently hydrate real Open Library work blurbs for returned hits
        if work_keys:
            blurbs = await asyncio.gather(
                *(_fetch_open_library_work_blurb(client, wk) for _, wk in work_keys[:limit])
            )
            for (idx, _), blurb in zip(work_keys[:limit], blurbs):
                if blurb:
                    results[idx]["description"] = blurb

        # Fallback / supplement with Google Books if few results
        if len(results) < 4:
            try:
                params: dict[str, Any] = {"q": query.strip(), "maxResults": limit}
                if settings.google_books_api_key:
                    params["key"] = settings.google_books_api_key
                resp = await client.get(
                    "https://www.googleapis.com/books/v1/volumes",
                    params=params,
                    timeout=8.0,
                )
                if resp.status_code == 200:
                    for item in resp.json().get("items") or []:
                        info = item.get("volumeInfo") or {}
                        title = info.get("title") or ""
                        author = ", ".join(info.get("authors") or [])
                        if not title:
                            continue
                        key = f"{title.lower()}::{author.lower()}"
                        if key in seen:
                            continue
                        seen.add(key)
                        image_links = info.get("imageLinks") or {}
                        cover = image_links.get("thumbnail") or ""
                        if cover.startswith("http://"):
                            cover = "https://" + cover[len("http://") :]
                        isbn13 = ""
                        for ident in info.get("industryIdentifiers") or []:
                            if ident.get("type") == "ISBN_13":
                                isbn13 = ident.get("identifier", "")
                                break
                        results.append(
                            {
                                "title": title,
                                "author": author,
                                "isbn": isbn13,
                                "published_year": _extract_year(info.get("publishedDate")),
                                "page_count": info.get("pageCount"),
                                "cover_url": cover,
                                "description": clean_blurb(info.get("description"), max_len=600),
                                "genres": (info.get("categories") or [])[:4],
                            }
                        )
            except Exception:
                pass
    return results[:limit]
