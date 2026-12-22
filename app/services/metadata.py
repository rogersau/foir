"""Book metadata lookup, blurb fetching, and publication verification via Open Library and Google Books."""

from __future__ import annotations

import asyncio
import difflib
import html
import json
import os
import re
import time
import unicodedata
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
    r"(?:https?://)?(?:(?:www|m)\.)?goodreads\.com/(?:[a-z]{2}(?:-[a-z]{2})?/)?book/show/(\d+[^\s?#]*)",
    re.IGNORECASE,
)

# Non-Latin scripts (Cyrillic, CJK, Arabic, Hebrew, Greek, Devanagari, Thai, Hangul, etc.)
_NON_LATIN_SCRIPT_RE = re.compile(
    r"[\u0370-\u03ff\u0400-\u052f\u0590-\u06ff\u0900-\u097f\u0e00-\u0e7f"
    r"\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff]"
)

# Diacritics/characters that signal non-English tags (explicit case, NO re.IGNORECASE so Turkish 'ı' never matches ASCII 'i')
_FOREIGN_DIACRITIC_RE = re.compile(
    r"[áíóúàèìòùâêîôûäöüñçãõåøæßðþłśćźżńąęščžřůěőűğşıățș"
    r"ÁÍÓÚÀÈÌÒÙÂÊÎÔÛÄÖÜÑÇÃÕÅØÆÐÞŁŚĆŹŻŃĄĘŠČŽŘŮĚŐŰĞŞİĂȚȘ¡¿«»]"
)

_ALLOWED_ACCENTED_WORDS = frozenset({
    "ménage", "café", "naïve", "fiancé", "fiancée", "façade",
    "cliché", "soirée", "résumé", "protégé", "née", "chloé", "renée",
    "encyclopædia", "færie",
})

# ASCII-folded lowercased exact blocklist for junk Open Library / metadata / non-English tags
_JUNK_GENRE_ASCII_EXACT = frozenset({
    "book_set", "book set", "box set", "box_set", "boxed set", "omnibus",
    "accessible book", "protected daisy", "in library", "lending library",
    "overdrive", "large type books", "large print", "large print books",
    "internet archive wishlist", "open library staff picks",
    "open_syllabus_project", "long now manual for civilization",
    "new york times bestseller", "new york times reviewed",
    "bestseller", "bestsellers", "staff picks",
    "to-read", "to read", "currently-reading", "currently reading",
    "owned", "owned-books", "books i own", "my library", "wishlist",
    "default", "favorites", "favourites", "dnf", "did not finish",
    "read", "unread", "library", "borrowed", "ebook", "ebooks",
    "kindle", "audiobook", "audiobooks", "audio", "paperback", "hardcover",
    "english", "english language", "translations into english",
    "translated into english", "non-classifiable", "uncategorized", "unknown",
    # Non-English genre / subject terms
    "anarquismo", "ciencia-ficcion", "ciencia ficcion",
    "ficcion", "ficciones", "fantasia", "novela", "novelas",
    "romantica", "romance juvenil", "literatura", "cuentos",
    "historia", "misterio", "suspenso", "terror", "aventura", "aventuras",
    "juvenil", "infantil", "politica", "distopia", "magia", "amor", "guerra",
    "espanol", "en espanol",
    "roman", "romans", "litterature", "fantastique", "bande dessinee",
    "jeunesse", "policier", "nouvelles", "francais", "en francais",
    "recit", "contes", "poesie", "histoires",
    "romane", "belletristik", "erzahlung", "erzahlungen", "geschichte",
    "geschichten", "jugendbuch", "kinderbuch", "krimi", "liebesroman",
    "liebesromane", "fantasyroman", "wissenschaft", "deutsch", "marchen",
    "sachbuch",
    "romanzo", "romanzi", "fantascienza", "narrativa", "giallo", "italiano",
    "ficcao", "ficcao cientifica", "literatura brasileira", "portugues",
    "nederlands", "dansk", "svenska", "norsk", "polski", "powiesc",
    "karlek", "skonlitteratur", "boger", "bocker", "romaner",
})

# Raw lowercased blocklist for accented words whose unaccented form is English (e.g. utopía vs utopia)
_JUNK_GENRE_RAW_EXACT = frozenset({
    "utopía", "distopía", "série", "édition", "edición", "poésie", "récit",
})

_FOREIGN_GENRE_WORDS_RE = re.compile(
    r"\b(?:anarquismo|ciencia|ficci[oó]n|ficciones|fantas[ií]a|novelas?|rom[aá]ntica|"
    r"juvenil|espa[nñ]ol|fran[cç]ais|deutsch|italiano|portugu[eê]s|romane|"
    r"liebesromane?|litt[eé]rature|fantascienza|sk[oöø]nlitteratur|belletristik|"
    r"erz[aä]hlung(?:en)?|kinderbuch|jugendbuch|m[aä]rchen|romanzo|romanzi|"
    r"fic[cç][aã]o|powie[sś][cć]|nederlands|svenska|dansk|polski)\b",
    re.IGNORECASE,
)

_GENERIC_GENRE_TAGS = frozenset({
    "fiction", "general", "fiction / general", "fiction, general",
    "juvenile fiction", "children's fiction", "childrens fiction",
    "literature & fiction", "literature and fiction",
    "books", "novel", "novels", "stories", "literature",
})

# Non-book merchandise, split audiobooks, and multi-book box-set patterns for catalog search
_NOISE_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "audio": [
        re.compile(r"\bgraphic\s*audio\b", re.IGNORECASE),
        re.compile(r"\bdramatized\s+adaptation\b", re.IGNORECASE),
        re.compile(r"\bpart\s+\d+\s+of\s+\d+\b", re.IGNORECASE),
        re.compile(r"\(\s*(?:audiobook|audio\s+cd|unabridged\s+audio)\s*\)", re.IGNORECASE),
    ],
    "tarot": [
        re.compile(r"\btarot\b", re.IGNORECASE),
        re.compile(r"\boracle\s+deck\b", re.IGNORECASE),
        re.compile(r"\b(?:card\s+deck|playing\s+cards|sticker\s+book|wall\s+calendar|jigsaw\s+puzzle)\b", re.IGNORECASE),
    ],
    "coloring": [
        re.compile(r"\bcolou?ring\s+book\b", re.IGNORECASE),
        re.compile(r"\b(?:activity|trivia|quiz)\s+book\b", re.IGNORECASE),
        re.compile(r"\b(?:word\s+search|crossword)\s+(?:book|puzzles?)\b", re.IGNORECASE),
    ],
    "journal": [
        re.compile(
            r"\b(?:lined|blank|guided|bullet|dot\s+grid|reading|writing|daily|gratitude)\s+(?:journal|notebook|diary)\b",
            re.IGNORECASE,
        ),
        re.compile(r"\b(?:notebook|planner|sketchbook|composition\s+book)\b", re.IGNORECASE),
        re.compile(r"\bjournal\b.*\b(?:lined|blank|pages|gift|notebook|diary)\b", re.IGNORECASE),
    ],
    "guide": [
        re.compile(r"\b(?:study|reading|reader'?s|companion)\s+guide\b", re.IGNORECASE),
        re.compile(r"\b(?:book|chapter)\s+summary\b", re.IGNORECASE),
        re.compile(r"\bsummary\s+(?:of|&|and)\b", re.IGNORECASE),
        re.compile(r"^\s*summary\s*:", re.IGNORECASE),
        re.compile(r"\bunofficial\s+(?:guide|companion)\b", re.IGNORECASE),
        re.compile(r"\bworkbook\s+(?:for|to)\b", re.IGNORECASE),
        re.compile(r"\b(?:cliffs?\s*notes|sparknotes|supersummary|bookrags|instaread)\b", re.IGNORECASE),
    ],
    "boxset": [
        re.compile(r"\bbox(?:ed)?\s*set\b", re.IGNORECASE),
        re.compile(r"\bboxset\b", re.IGNORECASE),
        re.compile(r"\bomnibus\b", re.IGNORECASE),
        re.compile(r"\b\d+\s*[-–—]?\s*books?\s+(?:collection|set|box|bundle|pack)\b", re.IGNORECASE),
        re.compile(r"\bbooks?\s+\d+\s*(?:[-–—]|to)\s*\d+\b", re.IGNORECASE),
        re.compile(r"\bcollection\s+set\b", re.IGNORECASE),
        re.compile(r"\bcomplete\s+(?:series|trilogy|duology|quartet|saga)\b", re.IGNORECASE),
        re.compile(r"\b(?:series|trilogy|duology)\s+(?:bundle|collection|box|set)\b", re.IGNORECASE),
        re.compile(r"\b\d+\s*[-–—]?\s*book\s+bundle\b", re.IGNORECASE),
    ],
}

_GUIDE_AUTHORS_RE = re.compile(
    r"\b(?:supersummary|bookrags|instaread|sparknotes|cliffs?\s*notes|bright\s+summaries|worth\s+books|quickread|shortform)\b",
    re.IGNORECASE,
)

_NOISE_QUERY_OPT_IN: dict[str, tuple[str, ...]] = {
    "audio": ("audio", "graphicaudio", "graphic audio", "dramatized", "part 1", "part 2", "cd"),
    "tarot": ("tarot", "oracle", "deck", "sticker", "calendar", "puzzle"),
    "coloring": ("coloring", "colouring", "activity", "trivia", "quiz", "crossword"),
    "journal": ("journal", "notebook", "planner", "sketchbook"),
    "guide": ("summary", "study guide", "reading guide", "guide", "workbook", "sparknotes", "companion", "analysis"),
    "boxset": ("box set", "boxed set", "boxset", "omnibus", "collection", "bundle", "complete series", "books 1"),
}


def _strip_accents(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def is_junk_genre_tag(raw: str) -> bool:
    """Return True if a genre/subject tag is Open Library technical noise or non-English."""
    tag = " ".join((raw or "").split()).strip()
    if len(tag) < 2 or len(tag) > 48:
        return True
    low = tag.lower()
    if low in _JUNK_GENRE_RAW_EXACT:
        return True
    if _NON_LATIN_SCRIPT_RE.search(tag):
        return True
    # Technical catalog / Open Library prefixes & headings
    if ":" in tag or "_" in tag or " -- " in tag:
        return True
    if low.startswith(("reading level", "large type", "large print", "accessible ", "protected ", "nyt ")):
        return True
    folded = _strip_accents(low)
    if folded in _JUNK_GENRE_ASCII_EXACT:
        return True
    if _FOREIGN_GENRE_WORDS_RE.search(tag):
        return True
    # Check foreign diacritics unless every accented word is an English loanword
    if _FOREIGN_DIACRITIC_RE.search(tag):
        words = re.findall(r"[^\s/&,()-]+", low)
        for w in words:
            if _FOREIGN_DIACRITIC_RE.search(w) and w not in _ALLOWED_ACCENTED_WORDS:
                return True
    return False


def is_generic_genre_tag(raw: str) -> bool:
    """Return True for overly broad catch-all subjects like 'Fiction' or 'General'."""
    low = " ".join((raw or "").split()).strip().lower()
    return low in _GENERIC_GENRE_TAGS


def _pick_better_tag_casing(existing: str, candidate: str) -> str:
    """Prefer mixed/Title casing over all-lowercase or all-UPPERCASE."""
    def _score(s: str) -> int:
        if s.islower() or s.isupper():
            return 0
        return 1
    return candidate if _score(candidate) > _score(existing) else existing


def clean_genres(
    raw_genres: list[str] | None,
    *,
    limit: int = 6,
    allow_generic_fallback: bool = True,
) -> list[str]:
    """Strip junk/non-English tags, deduplicate case-insensitively, and suppress generics when specifics exist."""
    specific: dict[str, str] = {}
    generic: dict[str, str] = {}
    for item in raw_genres or []:
        tag = " ".join(str(item or "").split()).strip()
        if not tag or is_junk_genre_tag(tag):
            continue
        key = tag.lower()
        target = generic if is_generic_genre_tag(tag) else specific
        if key in target:
            target[key] = _pick_better_tag_casing(target[key], tag)
        else:
            target[key] = tag
    if specific:
        return list(specific.values())[:limit]
    if allow_generic_fallback:
        return list(generic.values())[:limit]
    return []


def _classify_search_noise(hit: dict[str, Any], raw_genres: list[str] | None = None) -> set[str]:
    """Identify non-book merchandise, split audiobooks, guides, and multi-book box sets."""
    title = str(hit.get("title") or "")
    author = str(hit.get("author") or "")
    cats: set[str] = set()
    for category, patterns in _NOISE_PATTERNS.items():
        if any(p.search(title) for p in patterns):
            cats.add(category)
    if _GUIDE_AUTHORS_RE.search(author):
        cats.add("guide")
    raw_tags = raw_genres if raw_genres is not None else (hit.get("_raw_genres") or hit.get("genres") or [])
    has_book_set_tag = any(
        str(g or "").strip().lower() in {"book_set", "box_set", "box set", "boxed set", "omnibus"}
        for g in raw_tags
    )
    # Open Library occasionally attaches "book_set" onto a single novel's work record;
    # only treat a raw book_set tag as a box-set listing when the title also hints at a multi-book set.
    if has_book_set_tag and re.search(
        r"\b(?:set|collection|series|trilogy|duology|quartet|books|pack|bundle|volumes?|omnibus)\b",
        title,
        re.IGNORECASE,
    ):
        cats.add("boxset")
    return cats


def _query_allows_noise(query: str, noise_categories: set[str]) -> bool:
    """Return True if the user's query explicitly asked for every noise category on this hit."""
    if not noise_categories:
        return True
    ql = (query or "").lower()
    for cat in noise_categories:
        opt_ins = _NOISE_QUERY_OPT_IN.get(cat, ())
        if not any(term in ql for term in opt_ins):
            return False
    return True


def _extract_year(raw: Any) -> int | None:
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw if 1400 <= raw <= 2100 else None
    m = re.search(r"\b(1[5-9]\d{2}|20\d{2})\b", str(raw))
    return int(m.group(1)) if m else None


def _clean_isbn(raw: str) -> str:
    return re.sub(r"[^0-9Xx]", "", raw or "")


def _primary_author(author: str) -> str:
    """Return the first author name from multi-author strings like 'A & B' or 'A, B, C'."""
    raw = (author or "").strip()
    if not raw:
        return ""
    parts = re.split(r"\s*(?:,|;|&|\band\b|/)\s*", raw, maxsplit=1, flags=re.IGNORECASE)
    return (parts[0] if parts else raw).strip()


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
            "genres": clean_genres(info.get("categories") or [], limit=5),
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
        subjects = clean_genres(
            [s for s in (doc.get("subject") or [])[:20] if isinstance(s, str)],
            limit=5,
        )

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


# Polite pacing & backoff for Goodreads HTML pages so bulk enrichment never triggers WAF 202 bursts
_GOODREADS_PAGE_MIN_INTERVAL_SEC = 0.85
_GOODREADS_BACKOFF_SEC = 90.0
_goodreads_last_page_ts: float = 0.0
_goodreads_cooldown_until: float = 0.0
_goodreads_page_lock: asyncio.Lock | None = None
_goodreads_page_lock_loop: asyncio.AbstractEventLoop | None = None


def _get_goodreads_page_lock() -> asyncio.Lock:
    global _goodreads_page_lock, _goodreads_page_lock_loop
    loop = asyncio.get_running_loop()
    if _goodreads_page_lock is None or _goodreads_page_lock_loop is not loop:
        _goodreads_page_lock = asyncio.Lock()
        _goodreads_page_lock_loop = loop
    return _goodreads_page_lock


def _strip_audio_edition_suffix(title: str) -> str:
    return re.sub(
        r"\s*\(\s*(?:unabridged|abridged)\s*\)\s*$",
        "",
        (title or "").strip(),
        flags=re.IGNORECASE,
    ).strip()


async def lookup_apple_books(
    client: httpx.AsyncClient,
    title: str = "",
    author: str = "",
    isbn: str = "",
) -> dict[str, Any] | None:
    """Query Apple Books (iTunes Search API) for clean publisher blurbs, covers, and genres.

    Tries ebooks first, then audiobooks (Kindle Unlimited exclusives are often
    available as Apple Audiobooks with the exact same publisher blurb).
    """
    clean_title = (title or "").strip()
    clean_author = (author or "").strip()
    cleaned_isbn = _clean_isbn(isbn)
    if not clean_title and not cleaned_isbn:
        return None

    primary_author = _primary_author(clean_author)
    term = (
        f"{clean_title} {primary_author}".strip()
        if clean_title
        else cleaned_isbn
    )

    async def _search_media(media: str) -> dict[str, Any] | None:
        try:
            resp = await client.get(
                "https://itunes.apple.com/search",
                params={
                    "term": term,
                    "media": media,
                    "country": "US",
                    "limit": 6,
                },
                headers={"User-Agent": USER_AGENT},
                timeout=7.0,
            )
            if resp.status_code != 200:
                return None
            items = resp.json().get("results") or []
            if not isinstance(items, list) or not items:
                return None

            matching: list[dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_title = str(
                    item.get("trackName") or item.get("collectionName") or ""
                ).strip()
                cand_title = (
                    _strip_audio_edition_suffix(raw_title)
                    if media == "audiobook"
                    else raw_title
                )
                cand_author = str(item.get("artistName") or "").strip()
                if not cand_title:
                    continue
                if _is_same_work(
                    clean_title,
                    clean_author,
                    cand_title,
                    cand_author,
                    requested_isbn=cleaned_isbn,
                ):
                    matching.append(item)

            if not matching:
                return None

            def _item_desc(it: dict[str, Any]) -> str:
                desc = clean_blurb(it.get("description") or "")
                # Skip Apple digital-narration boilerplate blurbs that lack a real synopsis
                if desc.lower().startswith("this is an apple books audiobook narrated"):
                    return ""
                return desc

            chosen = next((it for it in matching if _item_desc(it)), matching[0])
            desc = _item_desc(chosen)
            raw_title = str(
                chosen.get("trackName") or chosen.get("collectionName") or clean_title
            ).strip()
            found_title = (
                _strip_audio_edition_suffix(raw_title)
                if media == "audiobook"
                else raw_title
            )
            cover = str(
                chosen.get("artworkUrl100") or chosen.get("artworkUrl60") or ""
            ).strip()
            if cover:
                cover = re.sub(r"/\d+x\d+bb\.", "/600x600bb.", cover)
            raw_genres = chosen.get("genres") or (
                [chosen["primaryGenreName"]] if chosen.get("primaryGenreName") else []
            )
            return {
                "title": found_title or clean_title,
                "author": str(chosen.get("artistName") or "").strip() or clean_author,
                "isbn": cleaned_isbn,
                "published_year": _extract_year(chosen.get("releaseDate")),
                "page_count": None,
                "cover_url": cover if media == "ebook" else "",
                "description": desc,
                "genres": clean_genres([str(g) for g in raw_genres if g], limit=5),
                "verified": True,
            }
        except Exception:
            return None

    ebook_hit = await _search_media("ebook")
    if ebook_hit and ebook_hit.get("description"):
        return ebook_hit
    audio_hit = await _search_media("audiobook")
    if audio_hit and audio_hit.get("description"):
        if ebook_hit:
            if not audio_hit.get("cover_url") and ebook_hit.get("cover_url"):
                audio_hit["cover_url"] = ebook_hit["cover_url"]
            if ebook_hit.get("genres"):
                audio_hit["genres"] = clean_genres(
                    list(ebook_hit["genres"]) + list(audio_hit.get("genres") or []),
                    limit=5,
                )
        return audio_hit
    return ebook_hit or audio_hit


async def lookup_goodreads(
    client: httpx.AsyncClient,
    title: str = "",
    author: str = "",
    isbn: str = "",
    timeout: float = 6.0,
) -> dict[str, Any] | None:
    """Lookup a single verified book (with blurb, pages, genres) on Goodreads."""
    cleaned_isbn = _clean_isbn(isbn)
    clean_title = (title or "").strip()
    clean_author = (author or "").strip()
    if not cleaned_isbn and not clean_title:
        return None

    primary_author = _primary_author(clean_author)

    async def _find_match(query_str: str, *, as_isbn: str = "") -> dict[str, Any] | None:
        hits = await _search_goodreads_catalog(
            client, query_str, isbn_query=as_isbn, limit=6
        )
        matching = [
            h
            for h in hits
            if _is_same_work(
                clean_title,
                clean_author,
                h.get("title") or "",
                h.get("author") or "",
                requested_isbn=cleaned_isbn,
                found_isbns=[h["isbn"]] if h.get("isbn") else (),
            )
        ]
        if not matching:
            return None
        return next((m for m in matching if m.get("_goodreads_url")), matching[0])

    chosen: dict[str, Any] | None = None
    if cleaned_isbn:
        chosen = await _find_match(cleaned_isbn, as_isbn=cleaned_isbn)
    if chosen is None and clean_title:
        q = f"{clean_title} {primary_author}".strip() if primary_author else clean_title
        chosen = await _find_match(q)
        if chosen is None and primary_author:
            chosen = await _find_match(clean_title)
    if chosen is None:
        return None

    page: dict[str, Any] | None = None
    gr_url = str(chosen.get("_goodreads_url") or "").strip()
    if gr_url:
        candidate_page = await lookup_goodreads_url(client, gr_url, timeout=timeout)
        if candidate_page and _is_same_work(
            clean_title,
            clean_author,
            candidate_page.get("title") or "",
            candidate_page.get("author") or "",
            requested_isbn=cleaned_isbn,
            found_isbns=[candidate_page["isbn"]] if candidate_page.get("isbn") else (),
        ):
            page = candidate_page

    if page:
        return {
            "title": page.get("title") or chosen.get("title") or clean_title,
            "author": page.get("author") or chosen.get("author") or clean_author,
            "isbn": page.get("isbn") or chosen.get("isbn") or cleaned_isbn,
            "published_year": page.get("published_year"),
            "page_count": page.get("page_count"),
            "cover_url": page.get("cover_url") or chosen.get("cover_url") or "",
            "description": page.get("description") or "",
            "genres": clean_genres(page.get("genres") or [], limit=6),
            "verified": True,
        }

    return {
        "title": chosen.get("title") or clean_title,
        "author": chosen.get("author") or clean_author,
        "isbn": chosen.get("isbn") or cleaned_isbn,
        "published_year": None,
        "page_count": None,
        "cover_url": chosen.get("cover_url") or "",
        "description": "",
        "genres": [],
        "verified": True,
    }


async def verify_and_enrich_book(
    client: httpx.AsyncClient,
    title: str,
    author: str = "",
    isbn: str = "",
) -> dict[str, Any]:
    """Enrich a book from Open Library + Google Books + Apple Books (+ Goodreads fallback)."""
    ol_task = lookup_open_library(client, title=title, author=author, isbn=isbn, fetch_blurb=True)
    gb_task = lookup_google_books(client, title=title, author=author, isbn=isbn)
    ab_task = lookup_apple_books(client, title=title, author=author, isbn=isbn)
    ol, gb, ab = await asyncio.gather(ol_task, gb_task, ab_task)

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

    def _merge_source(src: dict[str, Any] | None) -> None:
        if not src:
            return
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
        if src.get("description") and len(str(src["description"])) > len(
            merged["description"]
        ):
            merged["description"] = str(src["description"])
        if src.get("genres"):
            merged["genres"] = clean_genres(
                list(merged["genres"]) + list(src["genres"]),
                limit=6,
            )

    _merge_source(ol)
    _merge_source(gb)
    _merge_source(ab)

    # Goodreads fallback only when official APIs still didn't yield a blurb or cover
    if not merged["description"] or not merged["cover_url"] or not merged["verified"]:
        gr = await lookup_goodreads(client, title=title, author=author, isbn=isbn)
        _merge_source(gr)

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
    raw_slug = m.group(1).rstrip("/.,;:!?)")
    canonical = f"https://www.goodreads.com/book/show/{raw_slug}"
    m_parts = re.match(r"^(\d+)(?:[.\-_](.*))?$", raw_slug)
    if not m_parts:
        return canonical, "", ""
    book_id = m_parts.group(1)
    slug_raw = m_parts.group(2) or ""
    slug_title = re.sub(r"[-_.]+", " ", slug_raw).strip()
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


def _iso_date_from_epoch_ms(raw: Any) -> str:
    if raw is None:
        return ""
    try:
        ms = int(raw)
    except (TypeError, ValueError):
        return ""
    try:
        dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
        if 1400 <= dt.year <= 2100:
            return dt.strftime("%Y-%m-%d")
        return ""
    except (OverflowError, OSError, ValueError):
        return ""


def _parse_goodreads_page(html_text: str) -> dict[str, Any] | None:
    """Extract normalized book metadata from a Goodreads book page HTML."""
    title = ""
    author = ""
    isbn = ""
    release_date = ""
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
                description = clean_blurb(book_node.get("description"), max_len=900)
                cover_url = _clean_goodreads_cover(str(book_node.get("imageUrl") or ""))
                details = book_node.get("details") or {}
                isbn = _clean_isbn(str(details.get("isbn13") or details.get("isbn") or ""))
                if isinstance(details.get("numPages"), int) and details["numPages"] > 0:
                    page_count = details["numPages"]
                published_year = _year_from_epoch_ms(details.get("publicationTime"))
                release_date = _iso_date_from_epoch_ms(details.get("publicationTime"))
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
        if not description and ld.get("description"):
            description = clean_blurb(ld["description"], max_len=900)
        break

    if not title:
        return None
    return {
        "title": title,
        "author": author,
        "isbn": isbn,
        "release_date": release_date,
        "published_year": published_year,
        "page_count": page_count,
        "cover_url": cover_url,
        "description": description,
        "genres": clean_genres(genres, limit=4),
    }


async def lookup_goodreads_url(
    client: httpx.AsyncClient,
    url: str,
    timeout: float = 8.0,
) -> dict[str, Any] | None:
    """Fetch a Goodreads book page and extract normalized catalog metadata."""
    global _goodreads_last_page_ts, _goodreads_cooldown_until
    canonical = _extract_goodreads_url(url)
    if not canonical:
        return None
    in_pytest = bool(os.environ.get("PYTEST_CURRENT_TEST"))
    if not in_pytest and time.monotonic() < _goodreads_cooldown_until:
        return None
    try:
        if in_pytest:
            resp = await client.get(
                canonical,
                headers={"User-Agent": BROWSER_USER_AGENT},
                follow_redirects=True,
                timeout=timeout,
            )
        else:
            async with _get_goodreads_page_lock():
                now = time.monotonic()
                if now < _goodreads_cooldown_until:
                    return None
                wait_for = _GOODREADS_PAGE_MIN_INTERVAL_SEC - (now - _goodreads_last_page_ts)
                if wait_for > 0:
                    await asyncio.sleep(wait_for)
                resp = await client.get(
                    canonical,
                    headers={"User-Agent": BROWSER_USER_AGENT},
                    follow_redirects=True,
                    timeout=timeout,
                )
                _goodreads_last_page_ts = time.monotonic()
                if resp.status_code in (202, 429):
                    _goodreads_cooldown_until = _goodreads_last_page_ts + _GOODREADS_BACKOFF_SEC
                    return None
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
            raw_subjects = [str(s) for s in (doc.get("subject") or [])[:20] if s]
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
                    "genres": clean_genres(raw_subjects, limit=4),
                    "_raw_genres": raw_subjects,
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
            raw_cats = [str(c) for c in (info.get("categories") or []) if c]
            pub_date_raw = str(info.get("publishedDate") or "").strip()
            results.append(
                {
                    "title": title,
                    "author": author,
                    "isbn": isbn13 or isbn_query,
                    "release_date": pub_date_raw,
                    "published_year": _extract_year(pub_date_raw),
                    "page_count": info.get("pageCount"),
                    "cover_url": cover,
                    "description": clean_blurb(info.get("description"), max_len=600),
                    "genres": clean_genres(raw_cats, limit=4),
                    "_raw_genres": raw_cats,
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
) -> tuple[int, int, float, int]:
    """Higher tuple = better match for the user's catalog search query."""
    cleaned_hit_isbn = _clean_isbn(hit.get("isbn") or "")
    isbn_exact = 1 if (isbn_query and cleaned_hit_isbn == isbn_query) else 0

    noise_cats = _classify_search_noise(hit)
    clean_book_rank = 1 if (isbn_exact or _query_allows_noise(query, noise_cats)) else 0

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
    return (isbn_exact, clean_book_rank, round(token_overlap, 3), richness)


def _merge_hit(existing: dict[str, Any], incoming: dict[str, Any]) -> None:
    """Fill missing fields on an existing catalog hit from another source."""
    for field in ("isbn", "release_date", "published_year", "page_count", "cover_url"):
        if not existing.get(field) and incoming.get(field):
            existing[field] = incoming[field]
    # Prefer more specific YYYY-MM-DD release_date over shorter YYYY / YYYY-MM
    inc_rd = str(incoming.get("release_date") or "").strip()
    ex_rd = str(existing.get("release_date") or "").strip()
    if len(inc_rd) > len(ex_rd):
        existing["release_date"] = inc_rd
    if incoming.get("description") and len(incoming["description"]) > len(
        existing.get("description") or ""
    ):
        existing["description"] = incoming["description"]
    if incoming.get("_raw_genres"):
        merged_raw = list(existing.get("_raw_genres") or [])
        merged_raw.extend(incoming["_raw_genres"])
        existing["_raw_genres"] = merged_raw
    if incoming.get("genres"):
        existing["genres"] = clean_genres(
            list(existing.get("genres") or []) + list(incoming["genres"]),
            limit=4,
        )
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
                hit["genres"] = clean_genres(hit.get("genres"), limit=4)
                return [hit]
            # Graceful fallback to Goodreads autocomplete using the URL slug or book ID
            fallback_query = gr_slug_title or gr_book_id
            if fallback_query:
                gr_candidates = await _search_goodreads_catalog(
                    active_client, fallback_query, limit=10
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
                    chosen.pop("_raw_genres", None)
                    chosen["genres"] = clean_genres(chosen.get("genres"), limit=4)
                    return [chosen]
            return []

        isbn_query = _extract_query_isbn(q)
        fetch_limit = limit if isbn_query else min(20, max(limit + 6, 12))

        # 2. Query Open Library, Google Books, and Goodreads concurrently
        (ol_hits, ol_work_keys), gb_hits, gr_hits = await asyncio.gather(
            _search_open_library_catalog(
                active_client, q, isbn_query=isbn_query, limit=fetch_limit
            ),
            _search_google_books_catalog(
                active_client, q, isbn_query=isbn_query, limit=fetch_limit
            ),
            _search_goodreads_catalog(
                active_client, q, isbn_query=isbn_query, limit=fetch_limit
            ),
        )

        # Concurrently hydrate real Open Library work blurbs for returned hits
        if ol_work_keys:
            blurbs = await asyncio.gather(
                *(
                    _fetch_open_library_work_blurb(active_client, wk)
                    for _, wk in ol_work_keys[:fetch_limit]
                )
            )
            for (idx, _), blurb in zip(ol_work_keys[:fetch_limit], blurbs):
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

        # 4. Filter out merchandise, split audiobooks, study guides & box sets unless requested
        if not isbn_query:
            clean_hits = [
                h for h in merged if _query_allows_noise(q, _classify_search_noise(h))
            ]
            if clean_hits:
                merged = clean_hits

        # 5. Rank by relevance to the query and trim to limit
        merged.sort(
            key=lambda h: _catalog_relevance_score(h, q, isbn_query),
            reverse=True,
        )
        top_hits = merged[:limit]

        # 6. Hydrate blurbs, page counts, and genres from Goodreads pages for top hits still missing a blurb
        gr_hydrate_targets = [
            (idx, str(hit.get("_goodreads_url") or "").strip())
            for idx, hit in enumerate(top_hits)
            if not (hit.get("description") or "").strip() and hit.get("_goodreads_url")
        ][:5]
        if gr_hydrate_targets:
            gr_pages = await asyncio.gather(
                *(
                    lookup_goodreads_url(active_client, url, timeout=4.5)
                    for _, url in gr_hydrate_targets
                )
            )
            for (idx, _), page in zip(gr_hydrate_targets, gr_pages):
                if page:
                    _merge_hit(top_hits[idx], page)

        for hit in top_hits:
            hit["genres"] = clean_genres(hit.get("genres"), limit=4)
            hit.pop("_goodreads_url", None)
            hit.pop("_goodreads_id", None)
            hit.pop("_raw_genres", None)

        return top_hits
    finally:
        if owns_client:
            await active_client.aclose()
