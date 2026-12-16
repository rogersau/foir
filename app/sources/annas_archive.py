"""Anna's Archive book source (search scraping + fast-download proxy).

Native Python port of the core logic from
https://github.com/bitesized/annas-archive-api:

- Anna's Archive has no public search API, so search results are scraped from
  the ``/search`` HTML page and reduced to a stable shape anchored on each
  result's ``/md5/<32-hex>`` link.
- Anonymous ``/search`` requests are challenged by DDoS-Guard, so a signed-in
  session is required. The account secret key is exchanged once for ``aa_*``
  session cookies via ``POST /account/`` and only those cookies are cached in
  memory (keyed by a hash of key + mirror); the key itself is never persisted.
- Downloads resolve an MD5 through ``/dyn/api/fast_download.json`` using the
  account secret key, then fetch the returned time-limited URL.

All scraped fields are treated as untrusted text: they are only used as data
labels, and the MD5 is validated as 32 lowercase hex characters before it can
become a file id or URL path segment.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urljoin, urlencode, urlparse

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.book_code import detect_book_code
from app.services.matching import match_score
from app.sources.base import BookQuery, BookSource

DEFAULT_BASE_URL = "https://annas-archive.gd"
MIN_CANDIDATE_SCORE = 0.5
MAX_OPTIONS = 3
SEARCH_TIMEOUT_SECONDS = 30.0
LOGIN_TIMEOUT_SECONDS = 15.0
DOWNLOAD_TIMEOUT_SECONDS = 120.0
SESSION_TTL_SECONDS = 6 * 60 * 60
MAX_SESSIONS = 100
MAX_REDIRECTS = 5

MD5_RE = re.compile(r"^[a-f0-9]{32}$")
SIZE_RE = re.compile(r"^\d+(?:\.\d+)?\s*(?:B|KB|MB|GB|TB)$", re.I)
YEAR_RE = re.compile(r"^\d{4}$")
LANGUAGE_RE = re.compile(r"\[[a-z]{2,3}(?:-[a-z0-9]+)?\]", re.I)
CHECK_CHALLENGE_RE = re.compile(r"[?&]check=1(?:&|$)")

# A browser-like UA keeps DDoS-Guard from serving a challenge page.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


class AnnasArchiveError(RuntimeError):
    """Anna's Archive could not satisfy a search or download request."""

    def __init__(self, message: str, *, code: str = "", status: int = 0) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class _Session:
    cookie: str
    expires_at: float


_sessions: dict[str, _Session] = {}


def reset_annas_archive_state() -> None:
    """Forget cached login cookies (used by tests)."""
    _sessions.clear()


# ---------------------------------------------------------------------------
# Settings helpers
# ---------------------------------------------------------------------------


def _annas_key(db: Database) -> str:
    return str(get_effective_setting(db, "annas_archive_secret_key") or "").strip()


def resolve_base_url(db: Database) -> str:
    """Validate and normalize the configured mirror URL.

    The account key is posted to this host and sent as a fast-download query
    parameter, so plain HTTP is refused rather than leaking it in cleartext.
    """
    raw = str(get_effective_setting(db, "annas_archive_url") or "").strip()
    if not raw:
        raw = DEFAULT_BASE_URL
    parsed = urlparse(raw)
    if parsed.scheme != "https" or not parsed.netloc:
        raise AnnasArchiveError(
            "Anna's Archive mirror URL must be an https:// URL.",
            code="BAD_URL",
            status=400,
        )
    return f"{parsed.scheme}://{parsed.netloc}"


# ---------------------------------------------------------------------------
# Lightweight HTML tree (stdlib only) for parsing search result cards
# ---------------------------------------------------------------------------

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


@dataclass
class _Node:
    tag: str
    attrs: dict[str, str] = field(default_factory=dict)
    children: list["_Node | str"] = field(default_factory=list)
    parent: "_Node | None" = None

    @property
    def classes(self) -> set[str]:
        return set((self.attrs.get("class") or "").split())


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _Node(tag="#document")
        self._stack: list[_Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        node = _Node(
            tag=tag,
            attrs={str(k).lower(): (v or "") for k, v in attrs},
            parent=self._stack[-1],
        )
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        node = _Node(
            tag=tag,
            attrs={str(k).lower(): (v or "") for k, v in attrs},
            parent=self._stack[-1],
        )
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _VOID_TAGS:
            return
        for idx in range(len(self._stack) - 1, 0, -1):
            if self._stack[idx].tag == tag:
                del self._stack[idx:]
                return
        # Stray closing tag: ignore.

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(data)


def _parse_html(html: str) -> _Node:
    builder = _TreeBuilder()
    try:
        builder.feed(html or "")
        builder.close()
    except Exception:
        pass
    return builder.root


def _walk(node: _Node):
    yield node
    for child in node.children:
        if isinstance(child, _Node):
            yield from _walk(child)


def _text(node: _Node) -> str:
    parts: list[str] = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        else:
            parts.append(_text(child))
    return "".join(parts)


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _closest(node: _Node, tag: str) -> _Node | None:
    current: _Node | None = node
    while current is not None:
        if current.tag == tag:
            return current
        current = current.parent
    return None


def _has_descendant_div(node: _Node) -> bool:
    return any(
        isinstance(child, _Node) and child.tag == "div" for child in node.children
    )


# ---------------------------------------------------------------------------
# Search result parsing
# ---------------------------------------------------------------------------


def _as_format(segment: str) -> str | None:
    if "[" in segment:
        return None
    token = segment.strip().lower()
    stripped = token.replace("-", "")
    if (
        stripped
        and re.fullmatch(r"[a-z][a-z0-9]*", stripped)
        and len(token) <= 6
    ):
        return token
    return None


def _parse_meta(meta_text: str) -> dict[str, str | None]:
    segs = [s.strip() for s in (meta_text or "").split("·")]
    size_at = next((i for i, s in enumerate(segs) if SIZE_RE.match(s)), -1)
    fmt: str | None = None
    if size_at > 0:
        fmt = _as_format(segs[size_at - 1])
    if not fmt:
        for seg in segs:
            fmt = _as_format(seg)
            if fmt:
                break
    language = next((s for s in segs if LANGUAGE_RE.search(s)), None)
    return {
        "language": language,
        "format": fmt,
        "size": re.sub(r"\s+", "", segs[size_at]) if size_at >= 0 else None,
        "year": next((s for s in segs if YEAR_RE.match(s)), None),
    }


def _find_meta_div(card: _Node) -> _Node | None:
    for node in _walk(card):
        if node.tag != "div" or _has_descendant_div(node):
            continue
        text = _text(node)
        has_signature = any(
            token in text for token in ("📕", "📘", "📗", "GB", "MB", "KB")
        )
        if "·" in text and has_signature:
            return node
    return None


def _icon_link_text(card: _Node, icon: str) -> str:
    marker = f"icon-[mdi--{icon}]"
    span = next(
        (
            node
            for node in _walk(card)
            if node.tag == "span" and marker in (node.attrs.get("class") or "")
        ),
        None,
    )
    if span is None:
        return ""
    link = _closest(span, "a") or span
    return _clean(_text(link))


def parse_search_results(
    html: str, base_url: str = DEFAULT_BASE_URL
) -> list[dict[str, Any]]:
    """Extract search results from an Anna's Archive search page's HTML."""
    doc = _parse_html(html)
    base = base_url.rstrip("/")
    results: list[dict[str, Any]] = []

    for link in _walk(doc):
        if link.tag != "a":
            continue
        href = link.attrs.get("href") or ""
        if not href.startswith("/md5/"):
            continue
        if "js-vim-focus" not in link.classes:
            continue
        md5 = href.split("/")[-1].split("?")[0].strip().lower()
        if not MD5_RE.match(md5):
            continue
        title = _clean(_text(link))

        card = link
        found_card = False
        for _ in range(6):
            parent = card.parent
            if parent is None:
                break
            card = parent
            classes = card.classes
            if "flex" in classes and "pt-3" in classes:
                found_card = True
                break
        if not found_card:
            card = link

        author = _icon_link_text(card, "user-edit")
        publisher = _icon_link_text(card, "company") or None

        cover_url: str | None = None
        cover_div = next(
            (
                node
                for node in _walk(card)
                if node.tag == "div"
                and (node.attrs.get("id") or "").startswith("list_cover_aarecord_id__")
            ),
            None,
        )
        if cover_div is not None:
            img = next(
                (node for node in _walk(cover_div) if node.tag == "img"), None
            )
            src = (img.attrs.get("src") or "").strip() if img is not None else ""
            if src:
                resolved = urljoin(base + "/", src)
                if urlparse(resolved).scheme in ("http", "https"):
                    cover_url = resolved

        meta_div = next(
            (
                node
                for node in _walk(card)
                if node.tag == "div"
                and "font-semibold" in (node.attrs.get("class") or "")
                and "text-sm" in classes_of(node)
                and "leading-[1.2]" in (node.attrs.get("class") or "")
            ),
            None,
        )
        if meta_div is None:
            meta_div = _find_meta_div(card)
        meta = (
            _parse_meta(_text(meta_div))
            if meta_div is not None
            else {"language": None, "format": None, "size": None, "year": None}
        )

        results.append(
            {
                "title": title,
                "author": author,
                "format": meta["format"],
                "year": meta["year"],
                "language": meta["language"],
                "size": meta["size"],
                "publisher": publisher,
                "downloads": None,
                "cover_url": cover_url,
                "url": f"{base}/md5/{md5}",
                "md5": md5,
            }
        )
    return results


def classes_of(node: _Node) -> set[str]:
    return node.classes


# ---------------------------------------------------------------------------
# HTTP: login, session cache, search, fast download
# ---------------------------------------------------------------------------


def _scrub(text: str, key: str) -> str:
    if key and key in text:
        return text.replace(key, "***")
    return text


def _is_challenge(resp: httpx.Response) -> bool:
    if resp.status_code == 403 and "ddos-guard" in (
        resp.headers.get("server") or ""
    ).lower():
        return True
    loc = resp.headers.get("location") or ""
    return 300 <= resp.status_code < 400 and bool(CHECK_CHALLENGE_RE.search(loc))


def _challenge_error() -> AnnasArchiveError:
    return AnnasArchiveError(
        "Anna's Archive served a bot check instead of results. Check the "
        "account secret key in Admin settings — signed-in searches skip the check.",
        code="CHALLENGE",
        status=401,
    )


def _session_id(key: str, base_url: str) -> str:
    return hashlib.sha256(f"{key}\n{base_url}".encode()).hexdigest()


async def _login(
    client: httpx.AsyncClient, base_url: str, key: str
) -> str:
    try:
        resp = await client.post(
            f"{base_url}/account/",
            headers={
                **_HEADERS,
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={"key": key},
            follow_redirects=False,
            timeout=LOGIN_TIMEOUT_SECONDS,
        )
    except Exception as exc:
        raise AnnasArchiveError(
            f"Failed to reach Anna's Archive: {_scrub(str(exc), key)}"
        ) from None

    if _is_challenge(resp):
        raise _challenge_error()

    cookie_parts: list[str] = []
    for raw_cookie in resp.headers.get_list("set-cookie"):
        pair = raw_cookie.split(";", 1)[0].strip()
        if pair.startswith("aa_") and "=" in pair:
            cookie_parts.append(pair)
    cookie = "; ".join(cookie_parts)
    if not cookie:
        raise AnnasArchiveError(
            "Anna's Archive rejected the account secret key — check it in Admin settings.",
            code="BAD_KEY",
            status=401,
        )
    return cookie


async def _ensure_session(
    client: httpx.AsyncClient,
    base_url: str,
    key: str,
    *,
    force: bool = False,
) -> str:
    sid = _session_id(key, base_url)
    now = time.monotonic()
    hit = _sessions.get(sid)
    if hit and not force and now < hit.expires_at:
        return hit.cookie
    if force:
        _sessions.pop(sid, None)
    try:
        cookie = await _login(client, base_url, key)
    except Exception:
        _sessions.pop(sid, None)
        raise
    _sessions[sid] = _Session(cookie=cookie, expires_at=now + SESSION_TTL_SECONDS)
    while len(_sessions) > MAX_SESSIONS:
        _sessions.pop(next(iter(_sessions)))
    return cookie


def _origin(url: str) -> str:
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}"


async def _fetch_following(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    *,
    timeout: float,
) -> httpx.Response:
    """GET while following redirects by hand so a ``check=1`` hop is detected."""
    origin = _origin(url)
    current = url
    req_headers = dict(headers)
    for _ in range(MAX_REDIRECTS + 1):
        if _origin(current) != origin:
            req_headers.pop("Cookie", None)
        resp = await client.get(
            current,
            headers=req_headers,
            follow_redirects=False,
            timeout=timeout,
        )
        if _is_challenge(resp):
            raise _challenge_error()
        if resp.status_code < 300 or resp.status_code >= 400:
            return resp
        loc = resp.headers.get("location")
        if not loc:
            return resp
        nxt = urljoin(current, loc)
        if urlparse(nxt).scheme != "https":
            raise AnnasArchiveError(
                "Anna's Archive redirected to an insecure URL.", code="BAD_URL"
            )
        current = nxt
    raise AnnasArchiveError("Too many redirects from Anna's Archive.")


async def search(
    query: str,
    *,
    client: httpx.AsyncClient,
    key: str,
    base_url: str,
    limit: int = 20,
) -> list[dict[str, Any]]:
    """Fetch and parse one search page, signing in with ``key`` when given."""
    url = f"{base_url}/search?{urlencode({'q': query})}"

    async def fetch_page(force_login: bool = False) -> str:
        headers = dict(_HEADERS)
        if key:
            headers["Cookie"] = await _ensure_session(
                client, base_url, key, force=force_login
            )
        try:
            resp = await _fetch_following(
                client, url, headers, timeout=SEARCH_TIMEOUT_SECONDS
            )
        except AnnasArchiveError:
            raise
        except Exception as exc:
            raise AnnasArchiveError(
                f"Failed to reach Anna's Archive: {_scrub(str(exc), key)}"
            ) from None
        if resp.status_code != 200:
            raise AnnasArchiveError(
                f"Failed to reach Anna's Archive: HTTP {resp.status_code}",
                status=resp.status_code,
            )
        return resp.text

    try:
        html = await fetch_page(force_login=False)
    except AnnasArchiveError as exc:
        # A cached session that expired looks like being logged out: retry
        # once with a fresh login before giving up.
        if exc.code == "CHALLENGE" and key:
            html = await fetch_page(force_login=True)
        else:
            raise
    return parse_search_results(html, base_url)[:limit]


async def fast_download(
    md5: str,
    key: str,
    *,
    client: httpx.AsyncClient,
    base_url: str,
) -> dict[str, Any]:
    """Resolve an MD5 to a time-limited download URL via the account key."""
    url = (
        f"{base_url}/dyn/api/fast_download.json?"
        + urlencode({"md5": md5, "key": key})
    )
    try:
        resp = await client.get(
            url, headers=_HEADERS, follow_redirects=True, timeout=SEARCH_TIMEOUT_SECONDS
        )
    except Exception as exc:
        raise AnnasArchiveError(
            f"Failed to reach Anna's Archive: {_scrub(str(exc), key)}"
        ) from None

    if _is_challenge(resp):
        raise _challenge_error()
    try:
        data = resp.json()
    except Exception:
        data = None
    if resp.status_code >= 400:
        detail = ""
        if isinstance(data, dict):
            detail = str(data.get("error") or "").strip()
        raise AnnasArchiveError(
            f"Anna's Archive fast download failed: {_scrub(detail or f'HTTP {resp.status_code}', key)}",
            status=resp.status_code,
        )
    if not isinstance(data, dict):
        raise AnnasArchiveError(
            "Anna's Archive returned an unexpected response (not JSON).", status=502
        )
    download_url = data.get("download_url")
    if not download_url:
        raise AnnasArchiveError(
            _scrub(str(data.get("error") or "Anna's Archive returned no download URL."), key),
            status=502,
        )
    parsed = urlparse(str(download_url))
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise AnnasArchiveError(
            "Anna's Archive returned an invalid download URL.", status=502
        )
    return data


# ---------------------------------------------------------------------------
# BookSource
# ---------------------------------------------------------------------------


def _slug_from_url(url: str) -> str:
    name = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1] or "book"
    name = unquote(name)
    name = re.sub(r"\.[a-z0-9]+$", "", name, flags=re.I)
    name = re.sub(r"[^\w\s\-]", " ", name).strip()
    return name or "book"


def _filename_from_response(
    resp: httpx.Response, fallback_url: str, md5: str
) -> str:
    cd = resp.headers.get("content-disposition", "")
    match = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, re.I)
    if match:
        name = unquote(match.group(1).strip().strip('"'))
        if name:
            return name if name.lower().endswith(".epub") else f"{name}.epub"
    slug = _slug_from_url(fallback_url)
    if not slug or slug == "book":
        slug = f"annas-{md5}"
    return slug if slug.lower().endswith(".epub") else f"{slug}.epub"


def _describe(result: dict[str, Any]) -> str:
    parts: list[str] = []
    title = str(result.get("title") or "").strip()
    if title:
        parts.append(title)
    author = str(result.get("author") or "").strip()
    if author:
        parts.append(author)
    for key in ("year", "language", "size"):
        value = str(result.get(key) or "").strip()
        if value and value != "0":
            parts.append(value)
    return " · ".join(parts)


class AnnasArchiveSource(BookSource):
    source_id = "annas_archive"
    display_name = "Anna's Archive"
    description = (
        "Searches Anna's Archive with your account secret key and downloads "
        "EPUBs through its fast-download API."
    )
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        if not bool(get_effective_setting(db, "annas_archive_enabled")):
            return False
        if not _annas_key(db):
            return False
        try:
            resolve_base_url(db)
        except AnnasArchiveError:
            return False
        return True

    def _option(self, md5: str, details: str, *, url: str) -> SourceOption:
        return SourceOption(
            source_id=self.source_id,
            source_name=self.display_name,
            kind="epub",
            label="EPUB from Anna's Archive",
            url=url,
            file_id=md5,
            format="epub",
            can_send_to_kindle=True,
            details=details,
        )

    # -- search -----------------------------------------------------------

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        if not self.is_configured(db):
            return []
        base_url = resolve_base_url(db)
        key = _annas_key(db)

        raw_code = (query.code or query.isbn or "").strip()
        code = detect_book_code(raw_code)
        if code.kind == "md5":
            # A complete record hash needs no search: fast_download takes it.
            return [
                self._option(
                    code.value,
                    query.title or code.value,
                    url=f"{base_url}/md5/{code.value}",
                )
            ]

        term = f"{query.title} {query.author}".strip() or raw_code
        if not term:
            return []

        results = await search(
            term, client=client, key=key, base_url=base_url, limit=20
        )
        scored: list[tuple[float, dict[str, Any]]] = []
        seen_md5: set[str] = set()
        for result in results:
            md5 = str(result.get("md5") or "").strip().lower()
            if not MD5_RE.match(md5) or md5 in seen_md5:
                continue
            seen_md5.add(md5)
            if str(result.get("format") or "").strip().lower() != "epub":
                continue
            if query.title.strip():
                score = match_score(
                    query.title,
                    query.author,
                    str(result.get("title") or ""),
                    str(result.get("author") or ""),
                )
            else:
                score = 0.9  # code-only search; strict validation happens on fetch
            if score >= MIN_CANDIDATE_SCORE:
                scored.append((score, result))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        return [
            self._option(
                str(result["md5"]).strip().lower(),
                _describe(result),
                url=str(result.get("url") or f"{base_url}/md5/{result['md5']}"),
            )
            for _, result in scored[:MAX_OPTIONS]
        ]

    # -- download ----------------------------------------------------------

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        base_url = resolve_base_url(db)
        key = _annas_key(db)
        if not key:
            raise AnnasArchiveError(
                "Anna's Archive account secret key is not configured.", code="BAD_KEY"
            )
        md5 = (file_id or "").strip().lower()
        if not MD5_RE.match(md5):
            match = re.search(r"/md5/([a-f0-9]{32})", url or "", re.I)
            md5 = match.group(1).lower() if match else ""
        if not MD5_RE.match(md5):
            raise ValueError(
                "A 32-character MD5 record hash is required (the file_id from "
                "an Anna's Archive search result)."
            )

        data = await fast_download(md5, key, client=client, base_url=base_url)
        download_url = str(data["download_url"])
        try:
            resp = await client.get(
                download_url,
                headers=_HEADERS,
                follow_redirects=True,
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
            )
        except Exception as exc:
            raise AnnasArchiveError(
                f"Failed to download from Anna's Archive: {_scrub(str(exc), key)}"
            ) from None
        if resp.status_code >= 400:
            raise AnnasArchiveError(
                f"Anna's Archive download failed: HTTP {resp.status_code}",
                status=resp.status_code,
            )
        if not resp.content:
            raise AnnasArchiveError("Anna's Archive returned an empty download.")
        ctype = (resp.headers.get("content-type") or "").lower()
        if (
            "text/html" in ctype
            and resp.content[:4] != b"PK\x03\x04"
        ):
            raise ValueError(
                "Anna's Archive returned an HTML page instead of an EPUB "
                "(the fast-download link may have expired)."
            )
        return resp.content, _filename_from_response(resp, download_url, md5)
