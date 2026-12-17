"""LibGen book source modeled on obsfx/libgen-downloader (v3.4.0).

Implements the same mirror-discovery, search, failover, self-healing HTML
resolution, and dual-backend download pipeline as
https://github.com/obsfx/libgen-downloader in pure Python using ``httpx`` and
the standard library ``html.parser`` (no Node.js runtime or TUI binary needed):

1. **Remote mirror configuration**: fetches ``config.v3.json`` from the
   ``obsfx/libgen-downloader`` configuration branch (cached in memory, with
   built-in fallback mirrors if GitHub is unreachable and optional custom
   mirrors via the ``libgen_mirrors`` setting).
2. **Search (``libgen-plus`` mirrors)**: queries ``/index.php?req=...&page=1&res=25``
   across healthy mirrors, detects ``.alert-danger`` / database overload
   messages, locates ``#tablelibgen`` (falling back to a self-healing table
   heuristic when layout changes), dynamically maps columns from table headers,
   extracts MD5s, filters for EPUBs (and optional language), and scores matches.
3. **Download (``libgen-plus`` + ``libgen-spa`` failover)**: tries every
   ``libgen-plus`` mirror (``/ads.php?md5=...`` → direct file or heuristic
   download-link resolution) and then falls back to ``libgen-spa`` mirrors
   (``/api/download/links-by-id?id=...`` → ``POST /api/decrypt?l=...`` → file).
   Per-mirror health & exponential cooldown backoff keep unhealthy mirrors out
   of the fast path.
"""

from __future__ import annotations

import asyncio
import difflib
import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urljoin, urlparse

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.book_code import BookCode, detect_book_code
from app.services.epub_language import (
    effective_epub_language,
    has_foreign_edition_marker,
    language_matches,
)
from app.services.epub_validation import MAX_EPUB_BYTES
from app.services.matching import match_score, normalize_text
from app.sources.base import BookQuery, BookSource

CONFIGURATION_URL = (
    "https://raw.githubusercontent.com/obsfx/libgen-downloader/configuration/config.v3.json"
)
LIBGEN_USER_AGENT = "libgen-downloader/3.4.0"

# Built-in fallback matching obsfx/libgen-downloader config.v3.json so FOIR
# still works if GitHub raw content is temporarily unreachable.
FALLBACK_SEARCH_MIRRORS: tuple[str, ...] = (
    "https://libgen.li/",
    "https://libgen.vg/",
    "https://libgen.gl/",
    "https://libgen.bz/",
    "https://libgen.la/",
)
FALLBACK_DOWNLOAD_MIRRORS: tuple[str, ...] = (
    "https://randombook.org/",
    "https://libgen.pw/",
    "https://libgen.me/",
    "https://libgen.xyz/",
)

CONFIG_CACHE_TTL_SECONDS = 30 * 60.0
SEARCH_PAGE_SIZE = 25
SEARCH_TIMEOUT_SECONDS = 15.0
DOWNLOAD_TIMEOUT_SECONDS = 35.0
DOWNLOAD_ATTEMPTS_PER_MIRROR = 2
MIN_CANDIDATE_SCORE = 0.5
MAX_OPTIONS = 5
MIN_RESULT_COLUMNS = 5
MIN_LINKED_ROW_RATIO = 0.5
COOLDOWN_INITIAL_SECONDS = 15.0
COOLDOWN_MAX_SECONDS = 300.0

MD5_RE = re.compile(r"[a-f0-9]{32}", re.I)
FILE_ENDPOINT_HREF_RE = re.compile(
    r"(?:get|file|download)\.php\?[^\"']*md5=[a-f0-9]{32}", re.I
)
KEY_PARAM_RE = re.compile(r"[?&]key=", re.I)
DOWNLOAD_TEXT_RE = re.compile(r"^(get|download)$", re.I)
NON_NAVIGABLE_HREF_RE = re.compile(r"^\s*(#|javascript:|mailto:)", re.I)
BACKEND_OVERLOAD_RE = re.compile(
    r"could not connect to the database|max_user_connections|too many connections"
    r"|database error|database is unavailable",
    re.I,
)
TEXT_CONTENT_TYPE_RE = re.compile(r"^text/", re.I)

DEFAULT_COLUMN_MAP: dict[str, int] = {
    "title": 0,
    "authors": 1,
    "publisher": 2,
    "year": 3,
    "language": 4,
    "pages": 5,
    "size": 6,
    "extension": 7,
    "mirrors": 8,
}

HEADER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("authors", re.compile(r"author", re.I)),
    ("publisher", re.compile(r"publisher", re.I)),
    ("year", re.compile(r"^\s*year", re.I)),
    ("language", re.compile(r"language", re.I)),
    ("pages", re.compile(r"pages", re.I)),
    ("size", re.compile(r"^\s*size", re.I)),
    ("extension", re.compile(r"^\s*ext", re.I)),
    ("mirrors", re.compile(r"mirror", re.I)),
    ("title", re.compile(r"title", re.I)),
)


class LibgenError(RuntimeError):
    """LibGen search or download could not be completed."""


class _MirrorUnavailableError(LibgenError):
    """This book is missing from a specific mirror (do not retry same mirror)."""


class _TransientMirrorError(LibgenError):
    """Temporary server/network/DB error (retryable and triggers cooldown)."""


# ---------------------------------------------------------------------------
# Mirror configuration & health tracking
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class MirrorConfig:
    search_mirrors: tuple[str, ...]
    download_mirrors: tuple[str, ...]
    latest_version: str = ""
    source: str = "fallback"  # "remote" | "fallback" | "custom"


@dataclass
class _MirrorHealth:
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_error: str = ""
    last_ok: float = 0.0


class _MirrorHealthRegistry:
    """Per-host health & exponential cooldown backoff (mirrors libgen-downloader)."""

    def __init__(self) -> None:
        self._hosts: dict[str, _MirrorHealth] = {}

    @staticmethod
    def host_key(url: str) -> str:
        return (urlparse(url).netloc or url).lower()

    def record_success(self, url: str) -> None:
        key = self.host_key(url)
        state = self._hosts.setdefault(key, _MirrorHealth())
        state.consecutive_failures = 0
        state.cooldown_until = 0.0
        state.last_error = ""
        state.last_ok = time.monotonic()

    def record_failure(self, url: str, reason: str) -> None:
        key = self.host_key(url)
        state = self._hosts.setdefault(key, _MirrorHealth())
        state.consecutive_failures += 1
        delay = min(
            COOLDOWN_MAX_SECONDS,
            COOLDOWN_INITIAL_SECONDS * (2 ** (state.consecutive_failures - 1)),
        )
        state.cooldown_until = time.monotonic() + delay
        state.last_error = reason[:200]

    def is_cooling_down(self, url: str) -> bool:
        state = self._hosts.get(self.host_key(url))
        if not state:
            return False
        return time.monotonic() < state.cooldown_until

    def order(self, urls: list[str]) -> list[str]:
        """Put healthy/untried mirrors first and cooling-down mirrors last."""
        healthy: list[str] = []
        cooling: list[tuple[float, str]] = []
        now = time.monotonic()
        for url in urls:
            state = self._hosts.get(self.host_key(url))
            if state and now < state.cooldown_until:
                cooling.append((state.cooldown_until, url))
            else:
                healthy.append(url)
        cooling.sort(key=lambda pair: pair[0])
        return healthy + [url for _, url in cooling]

    def snapshot(self, urls: list[str]) -> list[dict[str, Any]]:
        now = time.monotonic()
        out: list[dict[str, Any]] = []
        for url in urls:
            key = self.host_key(url)
            state = self._hosts.get(key)
            if state and now < state.cooldown_until:
                status = "cooling_down"
                retry_in = max(1, int(state.cooldown_until - now))
            elif state and state.last_ok > 0:
                status = "healthy"
                retry_in = 0
            else:
                status = "ready"
                retry_in = 0
            out.append(
                {
                    "url": url,
                    "host": key,
                    "status": status,
                    "retry_in_seconds": retry_in,
                    "last_error": state.last_error if state else "",
                }
            )
        return out

    def reset(self) -> None:
        self._hosts.clear()


_health = _MirrorHealthRegistry()
_cached_remote_config: MirrorConfig | None = None
_cached_remote_config_at: float = 0.0


def reset_libgen_state() -> None:
    """Clear cached remote config and mirror health (used by tests)."""
    global _cached_remote_config, _cached_remote_config_at
    _cached_remote_config = None
    _cached_remote_config_at = 0.0
    _health.reset()


def _normalize_mirror_url(raw: str) -> str:
    url = (raw or "").strip()
    if not url:
        return ""
    if "://" not in url:
        url = f"https://{url}"
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return f"{parsed.scheme}://{parsed.netloc}/"


def custom_mirrors_from_db(db: Database) -> list[str]:
    raw = (get_effective_setting(db, "libgen_mirrors") or "").strip()
    if not raw:
        return []
    out: list[str] = []
    for token in re.split(r"[,\s;]+", raw):
        norm = _normalize_mirror_url(token)
        if norm and norm not in out:
            out.append(norm)
    return out


def _parse_remote_config(payload: Any) -> MirrorConfig | None:
    if not isinstance(payload, dict):
        return None
    search: list[str] = []
    download: list[str] = []

    for entry in payload.get("mirrors") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") != "libgen-plus":
            continue
        norm = _normalize_mirror_url(str(entry.get("src") or ""))
        if norm and norm not in search:
            search.append(norm)

    for entry in payload.get("download_mirrors") or []:
        if not isinstance(entry, dict):
            continue
        if entry.get("type") != "libgen-spa":
            continue
        norm = _normalize_mirror_url(str(entry.get("src") or ""))
        if norm and norm not in download:
            download.append(norm)

    if not search and not download:
        return None
    return MirrorConfig(
        search_mirrors=tuple(search) or FALLBACK_SEARCH_MIRRORS,
        download_mirrors=tuple(download) or FALLBACK_DOWNLOAD_MIRRORS,
        latest_version=str(payload.get("latest_version") or "").strip(),
        source="remote",
    )


async def load_mirror_config(
    client: httpx.AsyncClient,
    db: Database,
    *,
    force_refresh: bool = False,
) -> MirrorConfig:
    """Resolve active search & download mirrors (custom + remote config + fallback)."""
    global _cached_remote_config, _cached_remote_config_at

    custom = custom_mirrors_from_db(db)

    now = time.monotonic()
    remote = _cached_remote_config
    if (
        force_refresh
        or remote is None
        or (now - _cached_remote_config_at) >= CONFIG_CACHE_TTL_SECONDS
    ):
        try:
            resp = await client.get(
                CONFIGURATION_URL,
                headers={"User-Agent": LIBGEN_USER_AGENT},
                timeout=8.0,
                follow_redirects=True,
            )
            if resp.status_code == 200:
                parsed = _parse_remote_config(resp.json())
                if parsed is not None:
                    remote = parsed
                    _cached_remote_config = parsed
                    _cached_remote_config_at = now
        except Exception:
            pass

    base = remote or MirrorConfig(
        search_mirrors=FALLBACK_SEARCH_MIRRORS,
        download_mirrors=FALLBACK_DOWNLOAD_MIRRORS,
        source="fallback",
    )

    if custom:
        merged_search = list(custom)
        for m in base.search_mirrors:
            if m not in merged_search:
                merged_search.append(m)
        return MirrorConfig(
            search_mirrors=tuple(merged_search),
            download_mirrors=base.download_mirrors,
            latest_version=base.latest_version,
            source="custom",
        )
    return base


# ---------------------------------------------------------------------------
# Lightweight DOM / HTML parsers (matching obsfx/libgen-downloader heuristics)
# ---------------------------------------------------------------------------


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list[_Node] = field(default_factory=list)
    text_parts: list[str] = field(default_factory=list)
    parent: _Node | None = None

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name.lower(), default)

    def has_class(self, class_name: str) -> bool:
        classes = self.attr("class").split()
        return class_name in classes

    def full_text(self, *, skip_tags: frozenset[str] = frozenset()) -> str:
        if self.tag in skip_tags:
            return ""
        parts: list[str] = list(self.text_parts)
        for child in self.children:
            if child.tag in skip_tags:
                continue
            parts.append(child.full_text(skip_tags=skip_tags))
        return _clean_text(" ".join(p for p in parts if p))

    def iter_descendants(self, tag: str | None = None) -> list[_Node]:
        out: list[_Node] = []
        stack = list(reversed(self.children))
        while stack:
            node = stack.pop()
            if tag is None or node.tag == tag:
                out.append(node)
            if node.children:
                stack.extend(reversed(node.children))
        return out


_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _SimpleDOMParser(HTMLParser):
    """Lenient HTML-to-tree parser resilient to LibGen's quirky HTML."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node(tag="document")
        self._current = self.root

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs if k}
        # Auto-close unclosed cells/rows inside tables (common in legacy HTML).
        if tag_l in ("td", "th") and self._current.tag in ("td", "th"):
            self._current = self._current.parent or self.root
        elif tag_l == "tr":
            while self._current.tag in ("td", "th", "tr"):
                self._current = self._current.parent or self.root
        node = _Node(tag=tag_l, attrs=attr_map, parent=self._current)
        self._current.children.append(node)
        if tag_l not in _VOID_TAGS:
            self._current = node

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        cursor: _Node | None = self._current
        while cursor is not None and cursor is not self.root:
            if cursor.tag == tag_l:
                self._current = cursor.parent or self.root
                return
            cursor = cursor.parent

    def handle_data(self, data: str) -> None:
        if data and self._current.tag not in ("script", "style"):
            self._current.text_parts.append(data)


def _parse_dom(html: str) -> _Node:
    parser = _SimpleDOMParser()
    try:
        parser.feed(html or "")
        parser.close()
    except Exception:
        pass
    return parser.root


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def extract_md5(href: str, base_url: str) -> str:
    """Extract a 32-char lowercase MD5 hash from a query param or URL path."""
    if not href:
        return ""
    full = urljoin(base_url, href)
    parsed = urlparse(full)
    qs = parse_qs(parsed.query)
    md5_vals = qs.get("md5") or qs.get("MD5")
    if md5_vals:
        cand = md5_vals[0].strip()
        if re.fullmatch(r"[a-f0-9]{32}", cand, re.I):
            return cand.lower()
    m = MD5_RE.search(href)
    return m.group(0).lower() if m else ""


def _is_same_host(href: str, base_url: str) -> bool:
    try:
        full = urljoin(base_url, href)
        return urlparse(full).netloc.lower() == urlparse(base_url).netloc.lower()
    except Exception:
        return False


def detect_connection_error(doc: _Node, raw_html: str) -> str:
    """Detect LibGen+ ``.alert-danger`` or database overload notices."""
    for node in doc.iter_descendants():
        if node.has_class("alert-danger"):
            msg = node.full_text()
            if msg:
                return msg
    m = BACKEND_OVERLOAD_RE.search(raw_html or "")
    if m:
        return m.group(0)
    return ""


# ---------------------------------------------------------------------------
# Search table parsing & self-healing resolution
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class LibgenEntry:
    title: str
    edition_title: str
    authors: str
    publisher: str
    year: str
    language: str
    pages: str
    size: str
    extension: str
    md5: str
    mirror_url: str


def _direct_rows(table: _Node) -> list[_Node]:
    """Return data rows (<tr>) of a table without descending into nested tables."""
    rows: list[_Node] = []
    for child in table.children:
        if child.tag == "tbody":
            rows.extend(c for c in child.children if c.tag == "tr")
        elif child.tag == "tr":
            if not any(cell.tag == "th" for cell in child.children):
                rows.append(child)
    if rows:
        return rows
    # Fallback when tbody is absent or rows are slightly deeper.
    return [
        tr
        for tr in table.iter_descendants("tr")
        if not any(cell.tag == "th" for cell in tr.children)
        and (tr.parent is None or tr.parent.tag != "thead")
    ]


def _header_row(table: _Node) -> _Node | None:
    for child in table.children:
        if child.tag == "thead":
            for tr in child.children:
                if tr.tag == "tr":
                    return tr
    for tr in table.iter_descendants("tr"):
        if any(cell.tag == "th" for cell in tr.children):
            return tr
    return None


def _column_map_from_table(table: _Node) -> dict[str, int]:
    header = _header_row(table)
    if header is None:
        return dict(DEFAULT_COLUMN_MAP)
    cells = [c for c in header.children if c.tag in ("th", "td")]
    if not cells:
        return dict(DEFAULT_COLUMN_MAP)
    header_texts = [_clean_text(c.full_text()) for c in cells]
    col_map = dict(DEFAULT_COLUMN_MAP)
    claimed: set[int] = set()
    for col_name, pattern in HEADER_PATTERNS:
        found = -1
        for idx, text in enumerate(header_texts):
            if idx not in claimed and pattern.search(text):
                found = idx
                break
        if found == -1:
            return dict(DEFAULT_COLUMN_MAP)
        col_map[col_name] = found
        claimed.add(found)
    return col_map


def _validate_results_table(table: _Node) -> bool:
    """Validate a candidate results table (mirrors ResultsTableValidator)."""
    if table.tag != "table":
        return False
    body_rows = _direct_rows(table)
    if not body_rows:
        header = _header_row(table)
        header_cells = [c for c in (header.children if header else []) if c.tag == "th"]
        return len(header_cells) >= MIN_RESULT_COLUMNS
    wide_rows = [
        tr
        for tr in body_rows
        if len([c for c in tr.children if c.tag in ("td", "th")]) >= MIN_RESULT_COLUMNS
    ]
    linked_rows = [
        tr
        for tr in wide_rows
        if any(a.attr("href") for a in tr.iter_descendants("a"))
    ]
    if len(wide_rows) / len(body_rows) < MIN_LINKED_ROW_RATIO:
        return False
    if len(linked_rows) / len(body_rows) < MIN_LINKED_ROW_RATIO:
        return False
    return True


def _score_results_table(table: _Node) -> int:
    """Score a candidate table by MD5-linked result rows (ResultsTableHeuristicRanker)."""
    score = 0
    for tr in _direct_rows(table):
        cells = [c for c in tr.children if c.tag in ("td", "th")]
        if len(cells) < MIN_RESULT_COLUMNS:
            continue
        if any(MD5_RE.search(a.attr("href")) for a in tr.iter_descendants("a")):
            score += 1
    return score


def resolve_results_table(doc: _Node) -> _Node | None:
    """Find the LibGen+ results table: known ``#tablelibgen`` first, else heuristic."""
    tables = doc.iter_descendants("table")
    # Stage 1: known selector #tablelibgen
    for table in tables:
        if table.attr("id").lower() == "tablelibgen" and _validate_results_table(table):
            return table

    # Stage 2: self-healing heuristic ranker + validator
    ranked: list[tuple[int, _Node]] = []
    for table in tables:
        score = _score_results_table(table)
        if score > 0 and _validate_results_table(table):
            ranked.append((score, table))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return ranked[0][1] if ranked else None


def _parse_title_cell(cell: _Node | None) -> tuple[str, str]:
    """Extract (full_title_without_badges, edition_link_title) from the title cell."""
    if cell is None:
        return "", ""
    edition_title = ""
    for a in cell.iter_descendants("a"):
        href = a.attr("href").lower()
        # Skip badge links nested inside <nobr>
        parent = a.parent
        in_nobr = False
        while parent is not None and parent is not cell:
            if parent.tag == "nobr":
                in_nobr = True
                break
            parent = parent.parent
        if in_nobr:
            continue
        text = a.full_text()
        if text and ("edition.php" in href or not edition_title):
            edition_title = text
            if "edition.php" in href:
                break

    # Match obsfx/libgen-downloader: direct non-<nobr> child segments joined with " / "
    segments: list[str] = []
    for child in cell.children:
        if child.tag == "nobr":
            continue
        seg = child.full_text(skip_tags=frozenset({"nobr"}))
        if seg and seg not in segments:
            segments.append(seg)
    full_title = _clean_text(" / ".join(segments)) if segments else cell.full_text(
        skip_tags=frozenset({"nobr"})
    )
    return full_title, edition_title or full_title


def _extract_mirror_and_md5(cell: _Node | None, row: _Node, base_url: str) -> tuple[str, str]:
    """Find the preferred mirror link and 32-char MD5 from the mirrors cell (or row)."""
    hrefs: list[str] = []
    if cell is not None:
        hrefs.extend(a.attr("href") for a in cell.iter_descendants("a") if a.attr("href"))
    if not hrefs:
        hrefs.extend(a.attr("href") for a in row.iter_descendants("a") if a.attr("href"))

    # Prefer same-host link carrying an MD5 (typically /ads.php?md5=...).
    for href in hrefs:
        md5 = extract_md5(href, base_url)
        if md5 and _is_same_host(href, base_url):
            return urljoin(base_url, href), md5

    # Otherwise accept any link carrying a 32-char MD5 (e.g. randombook.org/book/<md5>).
    for href in hrefs:
        md5 = extract_md5(href, base_url)
        if md5:
            return urljoin(base_url, f"/ads.php?md5={md5}"), md5

    return "", ""


def parse_search_results(html: str, base_url: str) -> tuple[list[LibgenEntry], str]:
    """Parse a LibGen+ search HTML page into ``(entries, connection_error)``."""
    doc = _parse_dom(html)
    conn_error = detect_connection_error(doc, html)
    if conn_error:
        return [], conn_error

    table = resolve_results_table(doc)
    if table is None:
        return [], ""

    columns = _column_map_from_table(table)
    entries: list[LibgenEntry] = []

    for row in _direct_rows(table):
        cells = [c for c in row.children if c.tag in ("td", "th")]
        if len(cells) < MIN_RESULT_COLUMNS:
            continue

        def cell_at(key: str) -> _Node | None:
            idx = columns.get(key, -1)
            return cells[idx] if 0 <= idx < len(cells) else None

        def cell_text(key: str) -> str:
            c = cell_at(key)
            return c.full_text() if c is not None else ""

        full_title, edition_title = _parse_title_cell(cell_at("title"))
        raw_authors = cell_text("authors")
        authors = ", ".join(a.strip() for a in raw_authors.split(";") if a.strip())
        mirror_url, md5 = _extract_mirror_and_md5(cell_at("mirrors"), row, base_url)
        if not md5:
            continue

        entries.append(
            LibgenEntry(
                title=full_title or edition_title,
                edition_title=edition_title or full_title,
                authors=authors,
                publisher=cell_text("publisher"),
                year=cell_text("year"),
                language=cell_text("language"),
                pages=cell_text("pages"),
                size=cell_text("size"),
                extension=cell_text("extension").strip().lower(),
                md5=md5,
                mirror_url=mirror_url,
            )
        )
    return entries, ""


# ---------------------------------------------------------------------------
# Download page resolution & file checks
# ---------------------------------------------------------------------------


def _is_file_response(resp: httpx.Response) -> bool:
    """True when response carries a downloadable file rather than an HTML page."""
    if resp.status_code != 200 or not resp.content:
        return False
    ctype = (resp.headers.get("content-type") or "").lower()
    if resp.headers.get("content-disposition") and not TEXT_CONTENT_TYPE_RE.match(ctype):
        return True
    if "epub" in ctype or "application/zip" in ctype or "octet-stream" in ctype:
        return True
    if TEXT_CONTENT_TYPE_RE.match(ctype) or "html" in ctype or "json" in ctype:
        return False
    return resp.content[:4] == b"PK\x03\x04"


def _filename_from_response(resp: httpx.Response, md5: str) -> str:
    cd = resp.headers.get("content-disposition") or ""
    # Prefer RFC 5987 filename*=UTF-8''...
    m_star = re.search(r"filename\*\s*=\s*(?:UTF-8''|utf-8'')([^;\r\n]+)", cd)
    if m_star:
        name = unquote(m_star.group(1).strip().strip('"'))
        if name:
            return name if name.lower().endswith(".epub") else f"{name}.epub"
    m = re.search(r'filename\s*=\s*"?([^";\r\n]+)"?', cd)
    if m:
        name = unquote(m.group(1).strip().strip('"'))
        if name:
            return name if name.lower().endswith(".epub") else f"{name}.epub"
    return f"{md5 or 'book'}.epub"


def _classify_http_status(status: int, text: str = "") -> str:
    if BACKEND_OVERLOAD_RE.search(text or ""):
        return "backend-overloaded"
    if status == 429:
        return "rate-limited"
    if status >= 500:
        return "server-error"
    return "not-available"


def extract_download_link_candidates(html: str, page_url: str) -> list[str]:
    """Rank candidate download links on a LibGen+ detail/ads page.

    Combines ``LIBGEN_PLUS_SELECTORS.downloadLink`` (``#main`` first-row anchor)
    with ``DownloadLinkHeuristicRanker`` scoring from ``obsfx/libgen-downloader``.
    """
    doc = _parse_dom(html)
    candidates: list[tuple[int, str]] = []
    seen: set[str] = set()

    # Check #main > tr:first-child > td:nth-child(2) > a first if present.
    main_link_urls: set[str] = set()
    for node in doc.iter_descendants():
        if node.attr("id").lower() == "main":
            rows = _direct_rows(node) if node.tag == "table" else node.iter_descendants("tr")
            if rows:
                tds = [c for c in rows[0].children if c.tag in ("td", "th")]
                if len(tds) >= 2:
                    for a in tds[1].iter_descendants("a"):
                        href = a.attr("href")
                        if href and not NON_NAVIGABLE_HREF_RE.match(href):
                            main_link_urls.add(urljoin(page_url, href))
            break

    for a in doc.iter_descendants("a"):
        href = a.attr("href").strip()
        if not href or NON_NAVIGABLE_HREF_RE.match(href):
            continue
        full_url = urljoin(page_url, href)
        parsed = urlparse(full_url)
        if parsed.scheme not in ("http", "https"):
            continue
        if full_url in seen:
            continue

        text = a.full_text()
        score = 0
        if FILE_ENDPOINT_HREF_RE.search(href):
            score += 3
        if MD5_RE.search(href):
            score += 1
        if KEY_PARAM_RE.search(href):
            score += 1
        if DOWNLOAD_TEXT_RE.match(text):
            score += 2
        if full_url in main_link_urls:
            score += 4

        if score >= 2:
            seen.add(full_url)
            candidates.append((score, full_url))

    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [url for _, url in candidates[:5]]


async def _follow_to_file(
    resp: httpx.Response,
    requested_url: str,
    md5: str,
    client: httpx.AsyncClient,
) -> tuple[bytes, str]:
    """Validate a direct file response or resolve a LibGen+ download page."""
    if _is_file_response(resp):
        if len(resp.content) > MAX_EPUB_BYTES:
            raise _MirrorUnavailableError(
                f"Downloaded file exceeds {MAX_EPUB_BYTES // (1024 * 1024)} MiB limit."
            )
        return resp.content, _filename_from_response(resp, md5)

    ctype = (resp.headers.get("content-type") or "text/html").lower()
    if resp.status_code == 200 and (TEXT_CONTENT_TYPE_RE.match(ctype) or "html" in ctype):
        html = resp.text
        doc = _parse_dom(html)
        alert = detect_connection_error(doc, html)
        if alert and BACKEND_OVERLOAD_RE.search(alert):
            raise _TransientMirrorError(alert)

        page_url = str(resp.url) or requested_url
        links = extract_download_link_candidates(html, page_url)
        if not links:
            if alert:
                raise _MirrorUnavailableError(alert)
            raise _MirrorUnavailableError("no download link found on detail page")

        last_err: Exception = _MirrorUnavailableError("download link did not return a file")
        for link in links[:3]:
            try:
                dl = await client.get(
                    link,
                    headers={"User-Agent": LIBGEN_USER_AGENT},
                    timeout=DOWNLOAD_TIMEOUT_SECONDS,
                    follow_redirects=True,
                )
            except Exception as exc:
                last_err = _TransientMirrorError(f"download link failed: {exc}")
                continue

            if _is_file_response(dl):
                if len(dl.content) > MAX_EPUB_BYTES:
                    raise _MirrorUnavailableError(
                        f"Downloaded file exceeds {MAX_EPUB_BYTES // (1024 * 1024)} MiB limit."
                    )
                return dl.content, _filename_from_response(dl, md5)

            snippet = dl.text[:500] if "text" in (dl.headers.get("content-type") or "").lower() else ""
            kind = _classify_http_status(dl.status_code, snippet)
            if kind == "not-available":
                last_err = _MirrorUnavailableError(f"HTTP {dl.status_code} from download link")
            else:
                last_err = _TransientMirrorError(f"HTTP {dl.status_code} ({kind})")
        raise last_err

    snippet = resp.text[:500] if "text" in ctype or "html" in ctype else ""
    kind = _classify_http_status(resp.status_code, snippet)
    if kind == "not-available":
        raise _MirrorUnavailableError(f"HTTP {resp.status_code}")
    raise _TransientMirrorError(f"HTTP {resp.status_code} ({kind})")


async def _download_from_plus_mirror(
    mirror_url: str,
    md5: str,
    client: httpx.AsyncClient,
) -> tuple[bytes, str]:
    page_url = urljoin(mirror_url, f"/ads.php?md5={md5}")
    try:
        resp = await client.get(
            page_url,
            headers={"User-Agent": LIBGEN_USER_AGENT},
            timeout=DOWNLOAD_TIMEOUT_SECONDS,
            follow_redirects=True,
        )
    except Exception as exc:
        raise _TransientMirrorError(f"request failed: {exc}") from exc
    return await _follow_to_file(resp, page_url, md5, client)


async def _download_from_spa_mirror(
    origin: str,
    md5: str,
    client: httpx.AsyncClient,
) -> tuple[bytes, str]:
    """Download via LibGen SPA mirror (randombook.org / libgen.pw / libgen.me / libgen.xyz)."""
    links_url = urljoin(origin, f"/api/download/links-by-id?id={quote_plus(md5)}")
    try:
        resp = await client.get(
            links_url,
            headers={"User-Agent": LIBGEN_USER_AGENT},
            timeout=SEARCH_TIMEOUT_SECONDS,
            follow_redirects=True,
        )
    except Exception as exc:
        raise _TransientMirrorError(f"SPA links request failed: {exc}") from exc

    if resp.status_code != 200:
        kind = _classify_http_status(resp.status_code, resp.text[:300])
        if kind == "not-available":
            raise _MirrorUnavailableError(f"SPA HTTP {resp.status_code}")
        raise _TransientMirrorError(f"SPA HTTP {resp.status_code} ({kind})")

    try:
        envelope = resp.json()
    except Exception as exc:
        raise _TransientMirrorError("SPA returned non-JSON links response") from exc

    if not isinstance(envelope, dict) or envelope.get("isError"):
        raise _MirrorUnavailableError("not in this mirror's catalogue")
    result = envelope.get("result") or {}
    links = [str(link) for link in (result.get("links") or []) if link]
    if not links:
        raise _MirrorUnavailableError("not in this mirror's catalogue")

    last_err: Exception = _MirrorUnavailableError("no working SPA download links")
    transient_err: Exception | None = None

    for link in links:
        parsed = urlparse(link)
        token_vals = parse_qs(parsed.query).get("l")
        if not parsed.scheme or not parsed.netloc or not token_vals:
            continue
        link_origin = f"{parsed.scheme}://{parsed.netloc}"
        decrypt_url = f"{link_origin}/api/decrypt?l={quote_plus(token_vals[0])}"
        try:
            dec_resp = await client.post(
                decrypt_url,
                headers={"User-Agent": LIBGEN_USER_AGENT},
                timeout=SEARCH_TIMEOUT_SECONDS,
                follow_redirects=True,
            )
            if dec_resp.status_code != 200:
                raise _TransientMirrorError(f"SPA decrypt HTTP {dec_resp.status_code}")
            dec_data = dec_resp.json()
            dl_rel = str((dec_data or {}).get("downloadLink") or "").strip()
            if not dl_rel:
                raise _MirrorUnavailableError("SPA decrypt returned empty downloadLink")
            file_url = urljoin(f"{link_origin}/", dl_rel)
            file_resp = await client.get(
                file_url,
                headers={"User-Agent": LIBGEN_USER_AGENT},
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
                follow_redirects=True,
            )
            return await _follow_to_file(file_resp, file_url, md5, client)
        except _MirrorUnavailableError as exc:
            last_err = exc
        except Exception as exc:
            err = exc if isinstance(exc, _TransientMirrorError) else _TransientMirrorError(str(exc))
            last_err = err
            if transient_err is None:
                transient_err = err

    raise transient_err or last_err


# ---------------------------------------------------------------------------
# BookSource implementation
# ---------------------------------------------------------------------------


def _describe_entry(entry: LibgenEntry) -> str:
    parts = [entry.edition_title or entry.title]
    if entry.authors:
        parts.append(entry.authors)
    for val in (entry.year, entry.language, entry.size):
        cleaned = (val or "").strip()
        if cleaned and cleaned != "0":
            parts.append(cleaned)
    return " · ".join(p for p in parts if p)


def _language_matches(entry_lang: str, filter_lang: str) -> bool:
    return language_matches(entry_lang, filter_lang, allow_unknown=True)


def _entry_tiebreak(query: BookQuery, entry: LibgenEntry) -> float:
    """Prefer closer exact title/author strings when token-containment scores tie."""
    q_title = normalize_text(query.title)
    q_author = normalize_text(query.author)
    t_ratio = 0.0
    if q_title:
        t_ratio = max(
            difflib.SequenceMatcher(None, q_title, normalize_text(entry.edition_title)).ratio(),
            difflib.SequenceMatcher(None, q_title, normalize_text(entry.title)).ratio(),
        )
    a_ratio = (
        difflib.SequenceMatcher(None, q_author, normalize_text(entry.authors)).ratio()
        if q_author and entry.authors
        else 0.0
    )
    return t_ratio + 0.5 * a_ratio


def _entry_score(query: BookQuery, code: BookCode, entry: LibgenEntry) -> float:
    if code.kind == "md5" and code.value and entry.md5 == code.value.lower():
        return 1.0
    if query.title.strip():
        s1 = match_score(query.title, query.author, entry.edition_title, entry.authors)
        s2 = match_score(query.title, query.author, entry.title, entry.authors)
        return max(s1, s2)
    return 0.9


class LibgenSource(BookSource):
    source_id = "libgen"
    display_name = "LibGen (libgen-downloader)"
    description = (
        "Searches LibGen+ mirrors and downloads EPUBs with automatic mirror "
        "failover across LibGen+ and LibGen SPA hosts (using obsfx/libgen-downloader's "
        "remote mirror configuration and self-healing resolution)."
    )
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        return bool(get_effective_setting(db, "libgen_enabled"))

    def _option(self, md5: str, details: str, url: str = "") -> SourceOption:
        return SourceOption(
            source_id=self.source_id,
            source_name=self.display_name,
            kind="epub",
            label="EPUB from LibGen",
            url=url,
            file_id=md5,
            format="epub",
            can_send_to_kindle=True,
            details=details,
        )

    async def _search_mirror_page(
        self,
        mirror_url: str,
        term: str,
        page: int,
        client: httpx.AsyncClient,
    ) -> list[LibgenEntry]:
        url = urljoin(
            mirror_url,
            f"/index.php?req={quote_plus(term)}&page={page}&res={SEARCH_PAGE_SIZE}",
        )
        try:
            resp = await client.get(
                url,
                headers={"User-Agent": LIBGEN_USER_AGENT},
                timeout=SEARCH_TIMEOUT_SECONDS,
                follow_redirects=True,
            )
        except Exception as exc:
            raise _TransientMirrorError(f"search request failed: {exc}") from exc

        if resp.status_code != 200:
            raise _TransientMirrorError(f"HTTP {resp.status_code}")

        entries, conn_error = parse_search_results(resp.text, mirror_url)
        if conn_error:
            raise _TransientMirrorError(conn_error)
        return entries

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        if not self.is_configured(db):
            return []

        raw_code = (query.code or query.isbn or "").strip()
        code = detect_book_code(raw_code)
        if code.kind == "md5" and len(code.value) == 32:
            return [self._option(code.value, query.title or code.value)]

        term = f"{query.title} {query.author}".strip() or raw_code
        if len(term) < 2:
            return []

        config = await load_mirror_config(client, db)
        mirrors = _health.order(list(config.search_mirrors))
        lang_filter = effective_epub_language(db, self.source_id)

        entries: list[LibgenEntry] = []
        working_mirror = ""
        last_error: str = ""

        for mirror in mirrors:
            try:
                page1 = await self._search_mirror_page(mirror, term, 1, client)
                _health.record_success(mirror)
                entries = page1
                working_mirror = mirror
                break
            except Exception as exc:
                last_error = f"{_health.host_key(mirror)}: {exc}"
                _health.record_failure(mirror, str(exc))
                continue

        if not working_mirror:
            raise LibgenError(f"All LibGen search mirrors failed ({last_error or 'unreachable'}).")

        def _collect_scored(batch: list[LibgenEntry]) -> list[tuple[float, LibgenEntry]]:
            out: list[tuple[float, LibgenEntry]] = []
            for entry in batch:
                if entry.extension != "epub":
                    continue
                if not _language_matches(entry.language, lang_filter):
                    continue
                if lang_filter and (
                    has_foreign_edition_marker(entry.edition_title, lang_filter)
                    or has_foreign_edition_marker(entry.title, lang_filter)
                ):
                    continue
                score = _entry_score(query, code, entry)
                if score >= MIN_CANDIDATE_SCORE:
                    out.append((score, entry))
            return out

        scored = _collect_scored(entries)

        # If page 1 was full of non-EPUB formats (PDF/MOBI/DJVU), peek at page 2 once.
        if not scored and len(entries) >= SEARCH_PAGE_SIZE:
            try:
                page2 = await self._search_mirror_page(working_mirror, term, 2, client)
                scored = _collect_scored(page2)
            except Exception:
                pass

        scored.sort(
            key=lambda pair: (
                pair[0],
                1
                if (
                    lang_filter
                    and language_matches(pair[1].language, lang_filter, allow_unknown=False)
                )
                else 0,
                _entry_tiebreak(query, pair[1]),
            ),
            reverse=True,
        )
        options: list[SourceOption] = []
        seen_md5: set[str] = set()
        for _, entry in scored:
            if entry.md5 in seen_md5:
                continue
            seen_md5.add(entry.md5)
            options.append(
                self._option(
                    entry.md5,
                    _describe_entry(entry),
                    url=entry.mirror_url or urljoin(working_mirror, f"/ads.php?md5={entry.md5}"),
                )
            )
            if len(options) >= MAX_OPTIONS:
                break
        return options

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        if not self.is_configured(db):
            raise LibgenError("LibGen source is disabled in Settings.")

        md5 = (file_id or "").strip().lower()
        if not re.fullmatch(r"[a-f0-9]{32}", md5):
            md5 = extract_md5(url or file_id, "https://libgen.li/")
        if not re.fullmatch(r"[a-f0-9]{32}", md5):
            raise ValueError("A 32-character LibGen MD5 hash is required to download.")

        config = await load_mirror_config(client, db)
        plus_mirrors = _health.order(list(config.search_mirrors))
        spa_mirrors = _health.order(list(config.download_mirrors))

        # If the caller supplied a specific mirror URL from search, try that host first.
        preferred_origin = _normalize_mirror_url(url)
        if preferred_origin and preferred_origin in plus_mirrors:
            plus_mirrors.remove(preferred_origin)
            plus_mirrors.insert(0, preferred_origin)

        failures: list[str] = []

        # 1) Try every libgen-plus mirror (with 1 retry on transient failure).
        for mirror in plus_mirrors:
            host = _health.host_key(mirror)
            for attempt_idx in range(DOWNLOAD_ATTEMPTS_PER_MIRROR):
                try:
                    data, filename = await _download_from_plus_mirror(mirror, md5, client)
                    _health.record_success(mirror)
                    return data, filename
                except _MirrorUnavailableError as exc:
                    failures.append(f"{host}: {exc}")
                    break
                except Exception as exc:
                    if attempt_idx + 1 < DOWNLOAD_ATTEMPTS_PER_MIRROR:
                        await asyncio.sleep(0.5)
                        continue
                    _health.record_failure(mirror, str(exc))
                    failures.append(f"{host}: {exc}")

        # 2) Fall back to libgen-spa download mirrors (randombook.org, libgen.pw, etc.).
        for origin in spa_mirrors:
            host = _health.host_key(origin)
            for attempt_idx in range(DOWNLOAD_ATTEMPTS_PER_MIRROR):
                try:
                    data, filename = await _download_from_spa_mirror(origin, md5, client)
                    _health.record_success(origin)
                    return data, filename
                except _MirrorUnavailableError as exc:
                    failures.append(f"{host}: {exc}")
                    break
                except Exception as exc:
                    if attempt_idx + 1 < DOWNLOAD_ATTEMPTS_PER_MIRROR:
                        await asyncio.sleep(0.5)
                        continue
                    _health.record_failure(origin, str(exc))
                    failures.append(f"{host}: {exc}")

        summary = "; ".join(failures[:4]) or "no mirrors available"
        raise LibgenError(f"LibGen download failed for {md5} across all mirrors ({summary}).")


async def libgen_status(db: Database) -> dict[str, Any]:
    """Report enabled state, mirror list, config source, and mirror health for /admin."""
    enabled = bool(get_effective_setting(db, "libgen_enabled"))
    custom = custom_mirrors_from_db(db)
    language = effective_epub_language(db, "libgen")

    if not enabled:
        return {
            "enabled": False,
            "config_source": "disabled",
            "upstream_version": "",
            "language": language,
            "custom_mirrors": custom,
            "search_mirrors": [],
            "download_mirrors": [],
            "detail": "Disabled in Settings.",
        }

    async with httpx.AsyncClient() as client:
        config = await load_mirror_config(client, db)

    search_health = _health.snapshot(list(config.search_mirrors))
    download_health = _health.snapshot(list(config.download_mirrors))
    healthy_search = sum(1 for m in search_health if m["status"] != "cooling_down")
    healthy_download = sum(1 for m in download_health if m["status"] != "cooling_down")

    return {
        "enabled": True,
        "config_source": config.source,
        "upstream_version": config.latest_version,
        "language": language,
        "custom_mirrors": custom,
        "search_mirrors": search_health,
        "download_mirrors": download_health,
        "detail": (
            f"{healthy_search}/{len(search_health)} LibGen+ search mirrors and "
            f"{healthy_download}/{len(download_health)} SPA fallback mirrors ready"
            + (f" (config v{config.latest_version})" if config.latest_version else "")
            + "."
        ),
    }
