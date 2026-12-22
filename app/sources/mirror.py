"""Configured-mirror book source (Z-Lib / Anna's Archive-style hosts).

This source only ever contacts hosts the operator explicitly configured via
``mirror_url`` / ``mirror_urls`` settings (or the Settings UI), using the
operator's own account credentials (cookie, basic auth, or API key) when
supplied. It does not hardcode any public mirror, solve captchas, or bypass
paywalls/DRM — if the configured host demands that, the lookup simply fails
and the next source is tried.

Search strategy (per configured base URL):
1. Direct route for MD5 / numeric record codes (``/md5/<code>``,
   ``/book/<code>``).
2. Otherwise probe search pages (configurable ``mirror_search_path``
   template, else common path shapes), parse result links from HTML (or
   JSON when the host answers with JSON), and keep links whose text
   fuzzily matches the requested title/author.
3. ``fetch_epub`` follows a detail page to its EPUB/download link, or
   downloads a direct .epub URL. The caller validates the bytes with
   ``app.services.epub_validation.validate_epub`` before returning them.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import quote, quote_plus, urljoin, urlparse

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.book_code import detect_book_code
from app.services.epub_language import (
    effective_epub_language,
    has_foreign_edition_marker,
    language_matches,
)
from app.services.matching import match_score, text_score
from app.sources.base import BookQuery, BookSource

_DOWNLOAD_HINTS = ("epub", "download", "get.php", "dl=", "download=", "/dl", "ebook")
_SKIP_HINTS = ("login", "sign up", "signup", "register", "donate", "cart", "checkout")


def mirror_base_urls(db: Database) -> list[str]:
    """Configured mirror base URLs (primary + comma-separated extras), deduped."""
    raw_parts: list[str] = []
    primary = (get_effective_setting(db, "mirror_url") or "").strip()
    if primary:
        raw_parts.append(primary)
    extras = (get_effective_setting(db, "mirror_urls") or "").strip()
    if extras:
        raw_parts.extend(p.strip() for p in re.split(r"[,\s;]+", extras) if p.strip())
    out: list[str] = []
    for part in raw_parts:
        part = part.strip().rstrip("/")
        if part and part not in out:
            out.append(part)
    return out


def _mirror_headers(db: Database) -> dict[str, str]:
    headers = {"User-Agent": "FOIR-Book-Fetcher/1.0"}
    cookie = (get_effective_setting(db, "mirror_cookie") or "").strip()
    if cookie:
        headers["Cookie"] = cookie
    api_key = (get_effective_setting(db, "mirror_api_key") or "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        headers["X-API-Key"] = api_key
    accept = (get_effective_setting(db, "mirror_api_key") or "").strip()
    if accept:
        headers["Accept"] = "application/json, text/html;q=0.9, */*;q=0.8"
    return headers


def _mirror_auth(db: Database) -> tuple[str, str] | None:
    user = (get_effective_setting(db, "mirror_username") or "").strip()
    pw = (get_effective_setting(db, "mirror_password") or "").strip()
    return (user, pw) if user else None


class _LinkExtractor(HTMLParser):
    """Collect (href, visible text) for every <a> tag, plus the <title>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []
        self.page_title = ""
        self._href: str | None = None
        self._text: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a":
            self._href = dict(attrs).get("href") or ""
            self._text = []
        elif tag == "title":
            self._in_title = True

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.page_title += data
        if self._href is not None:
            self._text.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._href is not None:
            text = re.sub(r"\s+", " ", "".join(self._text)).strip()
            self.links.append((self._href, text))
            self._href = None
            self._text = []
        elif tag == "title":
            self._in_title = False


def parse_links(html: str) -> _LinkExtractor:
    parser = _LinkExtractor()
    try:
        parser.feed(html or "")
    except Exception:
        pass
    return parser


def _is_direct_epub(url: str) -> bool:
    path = urlparse(url).path.lower()
    return path.endswith(".epub") or ".epub" in path


def _looks_like_epub(resp: httpx.Response) -> bool:
    ctype = (resp.headers.get("content-type") or "").lower()
    if "epub" in ctype or "application/zip" in ctype or "octet-stream" in ctype:
        return bool(resp.content)
    if "text/html" in ctype or "application/json" in ctype:
        return False
    return resp.content[:4] == b"PK\x03\x04"


def _slug_from_url(url: str) -> str:
    name = urlparse(url).path.rstrip("/").rsplit("/", 1)[-1] or "book"
    name = re.sub(r"\.[a-z0-9]+$", "", name, flags=re.I)
    name = re.sub(r"[^\w\s\-]", " ", name).strip()
    return name or "book"


def _filename_from_response(resp: httpx.Response, fallback_url: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    m = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd)
    if m:
        name = m.group(1).strip().strip('"')
        if name:
            return name if name.lower().endswith(".epub") else f"{name}.epub"
    slug = _slug_from_url(fallback_url)
    return slug if slug.lower().endswith(".epub") else f"{slug}.epub"


def _options_from_json(
    data: Any,
    query: BookQuery,
    base_url: str,
    page_url: str,
    lang_filter: str = "",
) -> list[SourceOption]:
    """Best-effort extraction from JSON search responses of API-style mirrors."""
    found: list[dict[str, Any]] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            low_keys = {str(k).lower(): k for k in node.keys()}
            title = next(
                (str(node[low_keys[k]]) for k in ("title", "name", "book_title") if k in low_keys and node[low_keys[k]]),
                "",
            )
            url_val = next(
                (
                    str(node[low_keys[k]])
                    for k in ("epub_url", "download_url", "download_link", "url", "link", "href")
                    if k in low_keys and node[low_keys[k]]
                ),
                "",
            )
            if title or url_val:
                found.append({"title": title, "url": url_val, "raw": node})
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(data)
    options: list[SourceOption] = []
    for item in found:
        raw: dict[str, Any] = item["raw"]  # type: ignore[assignment]
        cand_title = str(item["title"] or "")
        cand_lang = str(raw.get("language") or raw.get("lang") or "").strip()
        if lang_filter:
            if not language_matches(cand_lang, lang_filter, allow_unknown=True):
                continue
            if has_foreign_edition_marker(cand_title, lang_filter):
                continue
        cand_author = str(
            raw.get("author") or raw.get("creator") or raw.get("authors") or ""
        )
        href = str(item["url"] or "")
        if not href:
            record = str(raw.get("md5") or raw.get("id") or raw.get("hash") or "")
            if record:
                href = f"/md5/{record}"
            else:
                continue
        full_url = urljoin(page_url, href)
        if query.title.strip() and cand_title:
            score = match_score(query.title, query.author, cand_title, cand_author)
            if score < 0.5:
                continue
        options.append(
            SourceOption(
                source_id="mirror",
                source_name="Configured Mirror",
                kind="epub",
                label="EPUB from Mirror",
                url=full_url,
                file_id=full_url,
                format="epub" if _is_direct_epub(full_url) else "",
                can_send_to_kindle=True,
                details=cand_title,
            )
        )
        if len(options) >= 3:
            break
    return options


class MirrorSource(BookSource):
    source_id = "mirror"
    display_name = "Configured Mirror"
    description = (
        "Searches the mirror host(s) configured in Settings (your Z-Lib / "
        "Anna's Archive-style instance or account) and downloads EPUBs from there."
    )
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        return bool(mirror_base_urls(db))

    # -- search -----------------------------------------------------------

    def _search_templates(self, db: Database) -> list[str]:
        custom = (get_effective_setting(db, "mirror_search_path") or "").strip()
        if custom:
            return [custom]
        return [
            "/search?q={query}",
            "/search?query={query}",
            "/s/{query_path}",
            "/books/search?q={query}",
            "/search/{query_path}",
        ]

    def _render(self, template: str, query_term: str) -> str:
        return template.replace("{query_path}", quote(query_term)).replace(
            "{query}", quote_plus(query_term)
        )

    def _direct_paths(self, code_value: str, kind: str) -> list[str]:
        if kind == "md5":
            return [f"/md5/{code_value}", f"/book/{code_value}"]
        if kind == "numeric_id":
            return [f"/book/{code_value}", f"/books/{code_value}"]
        return []

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        bases = mirror_base_urls(db)
        if not bases:
            return []
        headers = _mirror_headers(db)
        auth = _mirror_auth(db)
        lang_filter = effective_epub_language(db, self.source_id)
        code = detect_book_code(query.code or query.isbn or "")
        search_term = (
            f"{query.title} {query.author}".strip() or (query.code or query.isbn or "").strip()
        )

        options: list[SourceOption] = []
        seen_urls: set[str] = set()

        def add(opt: SourceOption) -> None:
            if opt.url not in seen_urls:
                seen_urls.add(opt.url)
                options.append(opt)

        for base in bases:
            # 1) Direct record lookup for hash / numeric codes.
            for path in self._direct_paths(code.value, code.kind):
                url = f"{base}{path}"
                try:
                    resp = await client.get(
                        url, headers=headers, auth=auth, timeout=10.0, follow_redirects=True
                    )
                except Exception:
                    continue
                if resp.status_code != 200:
                    continue
                detail = query.title or code.value
                add(
                    SourceOption(
                        source_id=self.source_id,
                        source_name=self.display_name,
                        kind="epub",
                        label=f"EPUB via {code.kind} lookup",
                        url=str(resp.url),
                        file_id=str(resp.url),
                        format="epub" if _is_direct_epub(str(resp.url)) else "",
                        can_send_to_kindle=True,
                        details=detail,
                    )
                )
                break

            # 2) Search pages.
            if not search_term:
                continue
            for template in self._search_templates(db):
                url = f"{base}{self._render(template, search_term)}"
                try:
                    resp = await client.get(
                        url, headers=headers, auth=auth, timeout=10.0, follow_redirects=True
                    )
                except Exception:
                    continue
                if resp.status_code != 200:
                    continue
                page_url = str(resp.url)
                ctype = (resp.headers.get("content-type") or "").lower()
                if "json" in ctype:
                    try:
                        payload = resp.json()
                    except Exception:
                        continue
                    for opt in _options_from_json(payload, query, base, page_url, lang_filter):
                        add(opt)
                    if options:
                        break
                    continue

                parsed = parse_links(resp.text)
                scored: list[tuple[float, str, str]] = []
                for href, text in parsed.links:
                    if not href or href.startswith(("#", "javascript:", "mailto:")):
                        continue
                    full = urljoin(page_url, href)
                    if urlparse(full).netloc != urlparse(page_url).netloc and not _is_direct_epub(full):
                        continue
                    candidate = text or _slug_from_url(full).replace("_", " ").replace("-", " ")
                    if lang_filter and has_foreign_edition_marker(candidate, lang_filter):
                        continue
                    low_href = href.lower()
                    if code.value and code.value.lower() in low_href:
                        scored.append((1.0, full, candidate))
                        continue
                    if query.title.strip():
                        score = match_score(query.title, query.author, candidate, "")
                        if query.author.strip():
                            combined_q = f"{query.title} {query.author}".strip()
                            score = max(score, text_score(combined_q, candidate))
                        if score >= 0.5:
                            scored.append((score, full, candidate))
                    elif search_term:
                        # Code-only search: keep links mentioning the code.
                        if search_term.lower() in candidate.lower() or search_term.lower() in low_href:
                            scored.append((0.9, full, candidate))
                scored.sort(key=lambda x: x[0], reverse=True)
                for _, full, candidate in scored[:3]:
                    add(
                        SourceOption(
                            source_id=self.source_id,
                            source_name=self.display_name,
                            kind="epub",
                            label="EPUB from Mirror",
                            url=full,
                            file_id=full,
                            format="epub" if _is_direct_epub(full) else "",
                            can_send_to_kindle=True,
                            details=candidate,
                        )
                    )
                if scored:
                    break  # this base searched successfully; next base
            if len(options) >= 4:
                break
        return options[:4]

    # -- download ----------------------------------------------------------

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        target = (url or file_id or "").strip()
        if not target:
            raise ValueError("Mirror download URL is required.")
        headers = _mirror_headers(db)
        auth = _mirror_auth(db)

        resp = await client.get(
            target, headers=headers, auth=auth, timeout=30.0, follow_redirects=True
        )
        if resp.status_code in (401, 403):
            raise ValueError(
                "Configured mirror refused the download "
                f"(HTTP {resp.status_code}). Check the configured mirror URL/credentials."
            )
        resp.raise_for_status()

        if _looks_like_epub(resp) or _is_direct_epub(str(resp.url)):
            if _looks_like_epub(resp):
                return resp.content, _filename_from_response(resp, str(resp.url))

        content_type = (resp.headers.get("content-type") or "").lower()
        if "json" in content_type:
            # Some API-style mirrors answer the record URL with JSON links.
            try:
                payload = resp.json()
            except Exception as exc:
                raise ValueError("Mirror returned a non-EPUB JSON response.") from exc
            opts = _options_from_json(payload, BookQuery(title=""), str(resp.url), str(resp.url))
            for opt in opts:
                if _is_direct_epub(opt.url):
                    dl = await client.get(
                        opt.url, headers=headers, auth=auth, timeout=30.0, follow_redirects=True
                    )
                    dl.raise_for_status()
                    if _looks_like_epub(dl):
                        return dl.content, _filename_from_response(dl, opt.url)
            raise ValueError("Mirror JSON response contained no direct EPUB link.")

        # HTML detail page: find the best download candidate and follow it.
        parsed = parse_links(resp.text)
        candidates: list[tuple[float, str]] = []
        for href, text in parsed.links:
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            full = urljoin(str(resp.url), href)
            haystack = f"{href} {text}".lower()
            if any(s in haystack for s in _SKIP_HINTS) and "epub" not in haystack:
                continue
            score = 0.0
            if _is_direct_epub(full):
                score += 3.0
            if "epub" in haystack:
                score += 2.0
            if "download" in haystack or "get.php" in haystack or "/dl" in haystack:
                score += 1.0
            if score > 0:
                candidates.append((score, full))
        candidates.sort(key=lambda x: x[0], reverse=True)

        last_exc: Exception | None = None
        for _, dl_url in candidates[:3]:
            try:
                dl = await client.get(
                    dl_url, headers=headers, auth=auth, timeout=30.0, follow_redirects=True
                )
                dl.raise_for_status()
            except Exception as exc:  # try the next candidate
                last_exc = exc
                continue
            if _looks_like_epub(dl):
                return dl.content, _filename_from_response(dl, dl_url)
        if last_exc is not None:
            raise ValueError(f"Mirror EPUB download failed: {last_exc}") from last_exc
        raise ValueError(
            "No EPUB download link found on the mirror detail page "
            f"({resp.url}). The configured host's page layout may differ — "
            "set mirror_search_path or point mirror_url at an API-style mirror."
        )
