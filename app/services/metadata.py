"""Book metadata lookup, blurb fetching, and publication verification via Open Library and Google Books."""

from __future__ import annotations

import asyncio
import difflib
import html
import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from app.config import settings
from app.services.matching import normalize_text, token_set

USER_AGENT = "FOIR-Book-Finder/1.0 (https://github.com/local/foir)"
BROWSER_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
GOODREADS_BOOK_URL_RE = re.compile(
    r"https?://(?:www\.)?goodreads\.com/(?:[a-z]{2}/)?book/show/(\d+[^\s?#]*)",
    re.IGNORECASE,
)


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


def _extract_query_isbn(query: str) -> str:
    """Return a normalized ISBN-10/13 if the entire query is an ISBN, else ''."""
    cleaned = re.sub(r"[\s\-]", "", (query or "").strip())
    if re.fullmatch(r"(?:978|979)\d{10}", cleaned):
        return cleaned
    if re.fullmatch(r"\d{9}[\dXx]", cleaned):
        return cleaned.upper()
    return ""


def _parse_goodreads_url(query: str) -> tuple[str, str, str]:
    """Return (canonical_url, book_id, slug_title) if query contains a Goodreads book URL."""
    m = GOODREADS_BOOK_URL_RE.search((query or "").strip())
    if not m:
        return "", "", ""
    raw_slug = m.group(1).rstrip("/")
    canonical = f"https://www.goodreads.com/book/show/{raw_slug}"
    m_parts = re.match(r"^(\d+)(?:[.\-_](.*))?$", raw_slug)
    if not m_parts:
        return canonical, "", ""
    book_id = m_parts.group(1)
    slug_raw = m_parts.group(2) or ""
    slug_title = re.sub(r"[-_]+", " ", slug_raw).strip()
    return canonical, book_id, slug_title


def _extract_goodreads_url(query: str) -> str:
    """Extract a canonical Goodreads book URL if present in query."""
    canonical, _, _ = _parse_goodreads_url(query)
    return canonical


def _clean_goodreads_cover(url: str) -> str:
    """Upgrade Goodreads thumbnail URLs to full-res and drop nophoto placeholders."""
    raw = (url or "").strip()
    if not raw or "nophoto/book" in raw:
        return ""
    if raw.startswith("http://"):
        raw = "https://" + raw[len("http://") :]
    return re.sub(r"\._S[XY]\d+_(?=\.[a-z]+$)", "", raw, flags=re.IGNORECASE)


def _strip_goodreads_series_suffix(title: str) -> str:
    """Remove trailing '(Series Name, #1)' from Goodreads JSON-LD names."""
    return re.sub(r"\s*\([^()]*#\d+(?:\.\d+)?\)\s*$", "", title).strip()


def _year_from_epoch_ms(raw: Any) -> int | None:
    if raw is None:
        return None
    try:
        ms = int(raw)
    except (TypeError, ValueError):
        return None
    try:
        year = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).year
        return year if 1400 <= year <= 2100 else None
    except (OverflowError, OSError, ValueError):
        return None


def _parse_goodreads_page(html_text: str) -> dict[str, Any] | None:
    """Extract normalized book metadata from a Goodreads book page HTML."""
    title = ""
    author = ""
    isbn = ""
    published_year: int | None = None
    page_count: int | None = None
    cover_url = ""
    description = ""
    genres: list[str] = []

    # 1. Preferred: Next.js Apollo state (has blurb, genres, isbn13, pub date, pages)
    m_next = re.search(
        r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
        html_text,
        re.DOTALL | re.IGNORECASE,
    )
    if m_next:
        try:
            next_data = json.loads(m_next.group(1))
            apollo = (
                next_data.get("props", {})
                .get("pageProps", {})
                .get("apolloState")
                or {}
            )
            book_node: dict[str, Any] | None = None
            for key, val in apollo.items():
                if (
                    key.startswith("Book:kca://")
                    and isinstance(val, dict)
                    and val.get("title")
                ):
                    book_node = val
                    break
            if book_node:
                title = html.unescape(str(book_node.get("title") or "")).strip()
                description = clean_blurb(book_node.get("description"), max_len=600)
                cover_url = _clean_goodreads_cover(str(book_node.get("imageUrl") or ""))
                details = book_node.get("details") or {}
                isbn = _clean_isbn(str(details.get("isbn13") or details.get("isbn") or ""))
                if isinstance(details.get("numPages"), int) and details["numPages"] > 0:
                    page_count = details["numPages"]
                published_year = _year_from_epoch_ms(details.get("publicationTime"))
                for g in book_node.get("bookGenres") or []:
                    gname = ((g or {}).get("genre") or {}).get("name")
                    if gname and gname not in genres:
                        genres.append(str(gname))
                    if len(genres) >= 4:
                        break
                # Resolve primary author contributor reference if present
                primary = (book_node.get("primaryContributorEdge") or {}).get("node") or {}
                ref = primary.get("__ref")
                if ref and isinstance(apollo.get(ref), dict):
                    author = html.unescape(str(apollo[ref].get("name") or "")).strip()
        except Exception:
            pass

    # 2. Supplement / fallback: schema.org JSON-LD
    for m_ld in re.finditer(
        r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>',
        html_text,
        re.DOTALL | re.IGNORECASE,
    ):
        try:
            ld = json.loads(m_ld.group(1))
        except Exception:
            continue
        if isinstance(ld, list):
            ld = next((x for x in ld if isinstance(x, dict) and x.get("@type") == "Book"), None)
        if not isinstance(ld, dict) or ld.get("@type") != "Book":
            continue
        if not title and ld.get("name"):
            title = _strip_goodreads_series_suffix(html.unescape(str(ld["name"])))
        if not author:
            raw_authors = ld.get("author") or []
            if isinstance(raw_authors, dict):
                raw_authors = [raw_authors]
            names = [
                html.unescape(str(a.get("name") or "")).strip()
                for a in raw_authors
                if isinstance(a, dict) and a.get("name")
            ]
            if names:
                author = ", ".join(names[:2])
        if not isbn and ld.get("isbn"):
            isbn = _clean_isbn(str(ld["isbn"]))
        if not page_count and isinstance(ld.get("numberOfPages"), int) and ld["numberOfPages"] > 0:
            page_count = ld["numberOfPages"]
        if not cover_url and ld.get("image"):
            cover_url = _clean_goodreads_cover(str(ld["image"]))
        break

    if not title:
        return None
    return {
        "title": title,
        "author": author,
        "isbn": isbn,
        "published_year": published_year,
        "page_count": page_count,
        "cover_url": cover_url,
        "description": description,
        "genres": genres[:4],
    }


async def lookup_goodreads_url(
    client: httpx.AsyncClient,
    url: str,
    timeout: float = 8.0,
) -> dict[str, Any] | None:
    """Fetch a Goodreads book page and extract normalized catalog metadata."""
    canonical = _extract_goodreads_url(url)
    if not canonical:
        return None
    try:
        resp = await client.get(
            canonical,
            headers={"User-Agent": BROWSER_USER_AGENT},
            follow_redirects=True,
            timeout=timeout,
        )
        if resp.status_code != 200:
            return None
        return _parse_goodreads_page(resp.text)
    except Exception:
        return None


async def _search_open_library_catalog(
    client: httpx.AsyncClient,
    query: str,
    *,
    isbn_query: str = "",
    limit: int = 8,
) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    results: list[dict[str, Any]] = []
    work_keys: list[tuple[int, str]] = []
    params: dict[str, Any] = {
        "limit": limit,
        "fields": "key,title,author_name,first_publish_year,number_of_pages_median,cover_i,isbn,subject,first_sentence",
    }
    if isbn_query:
        params["isbn"] = isbn_query
    else:
        params["q"] = query
    try:
        resp = await client.get(
            "https://openlibrary.org/search.json",
            params=params,
            headers={"User-Agent": USER_AGENT},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return results, work_keys
        for doc in resp.json().get("docs") or []:
            title = doc.get("title") or ""
            authors = doc.get("author_name") or []
            author = ", ".join(authors[:2])
            if not title:
                continue
            cover_i = doc.get("cover_i")
            isbns = doc.get("isbn") or []
            isbn13 = next((i for i in isbns if len(i) == 13), isbns[0] if isbns else "")
            if doc.get("key"):
                work_keys.append((len(results), doc["key"]))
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
    return results, work_keys


async def _search_google_books_catalog(
    client: httpx.AsyncClient,
    query: str,
    *,
    isbn_query: str = "",
    limit: int = 8,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    q = f"isbn:{isbn_query}" if isbn_query else query
    try:
        params: dict[str, Any] = {"q": q, "maxResults": limit}
        if settings.google_books_api_key:
            params["key"] = settings.google_books_api_key
        resp = await client.get(
            "https://www.googleapis.com/books/v1/volumes",
            params=params,
            timeout=8.0,
        )
        if resp.status_code != 200:
            return results
        for item in resp.json().get("items") or []:
            info = item.get("volumeInfo") or {}
            title = info.get("title") or ""
            author = ", ".join(info.get("authors") or [])
            if not title:
                continue
            image_links = info.get("imageLinks") or {}
            cover = image_links.get("thumbnail") or image_links.get("smallThumbnail") or ""
            if cover.startswith("http://"):
                cover = "https://" + cover[len("http://") :]
            isbn13 = ""
            for ident in info.get("industryIdentifiers") or []:
                if ident.get("type") == "ISBN_13":
                    isbn13 = ident.get("identifier", "")
                    break
                if ident.get("type") == "ISBN_10" and not isbn13:
                    isbn13 = ident.get("identifier", "")
            results.append(
                {
                    "title": title,
                    "author": author,
                    "isbn": isbn13 or isbn_query,
                    "published_year": _extract_year(info.get("publishedDate")),
                    "page_count": info.get("pageCount"),
                    "cover_url": cover,
                    "description": clean_blurb(info.get("description"), max_len=600),
                    "genres": (info.get("categories") or [])[:4],
                }
            )
    except Exception:
        pass
    return results


async def _search_goodreads_catalog(
    client: httpx.AsyncClient,
    query: str,
    *,
    isbn_query: str = "",
    limit: int = 8,
) -> list[dict[str, Any]]:
    """Query Goodreads public autocomplete endpoint (great coverage for indie/KU books)."""
    results: list[dict[str, Any]] = []
    q = isbn_query or query
    try:
        resp = await client.get(
            "https://www.goodreads.com/book/auto_complete",
            params={"format": "json", "q": q},
            headers={"User-Agent": BROWSER_USER_AGENT},
            timeout=8.0,
        )
        if resp.status_code != 200:
            return results
        items = resp.json()
        if not isinstance(items, list):
            return results
        for item in items[:limit]:
            if not isinstance(item, dict):
                continue
            title = html.unescape(
                str(item.get("bookTitleBare") or item.get("title") or "")
            ).strip()
            author = html.unescape(
                str((item.get("author") or {}).get("name") or "")
            ).strip()
            if not title:
                continue
            book_url = str(item.get("bookUrl") or "").strip()
            if book_url.startswith("/"):
                book_url = f"https://www.goodreads.com{book_url}"
            results.append(
                {
                    "title": title,
                    "author": author,
                    "isbn": isbn_query,
                    "published_year": None,
                    "page_count": None,
                    "cover_url": _clean_goodreads_cover(str(item.get("imageUrl") or "")),
                    "description": "",
                    "genres": [],
                    "_goodreads_id": str(item.get("bookId") or "").strip(),
                    "_goodreads_url": book_url,
                }
            )
    except Exception:
        pass
    return results


def _catalog_relevance_score(
    hit: dict[str, Any],
    query: str,
    isbn_query: str,
) -> tuple[int, float, int]:
    """Higher tuple = better match for the user's catalog search query."""
    cleaned_hit_isbn = _clean_isbn(hit.get("isbn") or "")
    isbn_exact = 1 if (isbn_query and cleaned_hit_isbn == isbn_query) else 0

    title = hit.get("title") or ""
    author = hit.get("author") or ""
    if isbn_query:
        token_overlap = 1.0 if isbn_exact else 0.5
    else:
        q_tokens = token_set(query)
        cand_tokens = token_set(f"{title} {author}")
        title_tokens = token_set(title)
        if q_tokens and cand_tokens:
            overlap = len(q_tokens & cand_tokens) / len(q_tokens)
            title_bonus = 0.25 if (q_tokens <= title_tokens or title_tokens <= q_tokens) else 0.0
            token_overlap = overlap + title_bonus
        else:
            token_overlap = 0.0

    # Penalize obvious placeholder / listing noise like "Unknown Author"
    author_quality = 0 if author.lower() in {"", "unknown author", "anonymous"} else 1
    richness = (
        author_quality * 2
        + (1 if hit.get("cover_url") else 0)
        + (1 if hit.get("description") else 0)
    )
    return (isbn_exact, round(token_overlap, 3), richness)


def _merge_hit(existing: dict[str, Any], incoming: dict[str, Any]) -> None:
    """Fill missing fields on an existing catalog hit from another source."""
    for field in ("isbn", "published_year", "page_count", "cover_url"):
        if not existing.get(field) and incoming.get(field):
            existing[field] = incoming[field]
    if incoming.get("description") and len(incoming["description"]) > len(
        existing.get("description") or ""
    ):
        existing["description"] = incoming["description"]
    if incoming.get("genres"):
        merged_genres = list(existing.get("genres") or [])
        for g in incoming["genres"]:
            if g not in merged_genres:
                merged_genres.append(g)
        existing["genres"] = merged_genres[:4]
    if not existing.get("_goodreads_url") and incoming.get("_goodreads_url"):
        existing["_goodreads_url"] = incoming["_goodreads_url"]


async def search_catalog(
    query: str,
    limit: int = 8,
    *,
    client: httpx.AsyncClient | None = None,
) -> list[dict[str, Any]]:
    """Search Open Library, Google Books, and Goodreads (plus direct Goodreads URLs)."""
    q = (query or "").strip()
    if not q:
        return []

    owns_client = client is None
    active_client = client or httpx.AsyncClient()
    try:
        # 1. Direct Goodreads book URL paste
        gr_url, gr_book_id, gr_slug_title = _parse_goodreads_url(q)
        if gr_url:
            hit = await lookup_goodreads_url(active_client, gr_url)
            if hit:
                return [hit]
            # Graceful fallback to Goodreads autocomplete using the URL slug + book ID
            if gr_slug_title:
                gr_candidates = await _search_goodreads_catalog(
                    active_client, gr_slug_title, limit=10
                )
                chosen = next(
                    (
                        c
                        for c in gr_candidates
                        if gr_book_id and c.get("_goodreads_id") == gr_book_id
                    ),
                    gr_candidates[0] if gr_candidates else None,
                )
                if chosen:
                    chosen.pop("_goodreads_url", None)
                    chosen.pop("_goodreads_id", None)
                    return [chosen]
            return []

        isbn_query = _extract_query_isbn(q)

        # 2. Query Open Library, Google Books, and Goodreads concurrently
        (ol_hits, ol_work_keys), gb_hits, gr_hits = await asyncio.gather(
            _search_open_library_catalog(
                active_client, q, isbn_query=isbn_query, limit=limit
            ),
            _search_google_books_catalog(
                active_client, q, isbn_query=isbn_query, limit=limit
            ),
            _search_goodreads_catalog(
                active_client, q, isbn_query=isbn_query, limit=limit
            ),
        )

        # Concurrently hydrate real Open Library work blurbs for returned hits
        if ol_work_keys:
            blurbs = await asyncio.gather(
                *(
                    _fetch_open_library_work_blurb(active_client, wk)
                    for _, wk in ol_work_keys[:limit]
                )
            )
            for (idx, _), blurb in zip(ol_work_keys[:limit], blurbs):
                if blurb:
                    ol_hits[idx]["description"] = blurb

        # 3. Merge and deduplicate across sources
        merged: list[dict[str, Any]] = []
        by_key: dict[str, dict[str, Any]] = {}
        by_isbn: dict[str, dict[str, Any]] = {}

        for hit in (*gr_hits, *gb_hits, *ol_hits):
            title = hit.get("title") or ""
            author = hit.get("author") or ""
            key = f"{normalize_text(title)}::{normalize_text(author)}"
            cleaned_isbn = _clean_isbn(hit.get("isbn") or "")

            existing = by_key.get(key)
            if existing is None and cleaned_isbn:
                existing = by_isbn.get(cleaned_isbn)
            if existing is not None:
                _merge_hit(existing, hit)
                if cleaned_isbn and cleaned_isbn not in by_isbn:
                    by_isbn[cleaned_isbn] = existing
                continue

            by_key[key] = hit
            if cleaned_isbn:
                by_isbn[cleaned_isbn] = hit
            merged.append(hit)

        # 4. Rank by relevance to the query and trim to limit
        merged.sort(
            key=lambda h: _catalog_relevance_score(h, q, isbn_query),
            reverse=True,
        )
        top_hits = merged[:limit]

        for hit in top_hits:
            hit.pop("_goodreads_url", None)
            hit.pop("_goodreads_id", None)

        return top_hits
    finally:
        if owns_client:
            await active_client.aclose()
