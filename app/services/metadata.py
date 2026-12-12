"""Book metadata lookup and publication verification via Open Library and Google Books."""

from __future__ import annotations

import asyncio
import re
from datetime import datetime
from typing import Any

import httpx

from app.config import settings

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

    params: dict[str, Any] = {"q": " ".join(q_parts), "maxResults": 3}
    if settings.google_books_api_key:
        params["key"] = settings.google_books_api_key

    try:
        resp = await client.get(
            "https://www.googleapis.com/books/v1/volumes",
            params=params,
            timeout=8.0,
        )
        if resp.status_code != 200:
            return None
        data = resp.json()
        items = data.get("items") or []
        if not items:
            return None

        info = items[0].get("volumeInfo") or {}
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
            "description": (info.get("description") or "")[:900],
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
) -> dict[str, Any] | None:
    """Query Open Library Search API for book metadata and cover."""
    params: dict[str, Any] = {"limit": 3}
    cleaned_isbn = _clean_isbn(isbn)
    if cleaned_isbn:
        params["isbn"] = cleaned_isbn
    else:
        if title:
            params["title"] = title
        if author:
            params["author"] = author
    if len(params) == 1:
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
        docs = (resp.json().get("docs") or [])
        if not docs:
            return None
        doc = docs[0]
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
        return {
            "title": doc.get("title") or title,
            "author": ", ".join(authors[:2]) if authors else author,
            "isbn": isbn13,
            "published_year": _extract_year(doc.get("first_publish_year")),
            "page_count": doc.get("number_of_pages_median"),
            "cover_url": cover_url,
            "description": "",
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
    """Enrich a book from Open Library + Google Books and verify it is published."""
    ol_task = lookup_open_library(client, title=title, author=author, isbn=isbn)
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

    # Prefer Google Books cover/description when present because it's higher quality
    if gb:
        if gb.get("description"):
            merged["description"] = gb["description"]
        if gb.get("cover_url") and not merged["cover_url"]:
            merged["cover_url"] = gb["cover_url"]

    current_year = datetime.now().year
    if merged["published_year"] and merged["published_year"] > current_year:
        merged["verified"] = False

    return merged


async def search_catalog(query: str, limit: int = 8) -> list[dict[str, Any]]:
    """Search Open Library + Google Books for manual 'Add Book' search."""
    if not query.strip():
        return []
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    async with httpx.AsyncClient() as client:
        # Query Open Library first (generous rate limits, no key needed)
        try:
            resp = await client.get(
                "https://openlibrary.org/search.json",
                params={"q": query.strip(), "limit": limit},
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
                            "description": "",
                            "genres": [
                                s for s in (doc.get("subject") or [])[:8] if len(s) < 40
                            ][:4],
                        }
                    )
        except Exception:
            pass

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
                                "description": (info.get("description") or "")[:400],
                                "genres": (info.get("categories") or [])[:4],
                            }
                        )
            except Exception:
                pass
    return results[:limit]
