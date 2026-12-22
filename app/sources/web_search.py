"""Opt-in web-search fallback for openly hosted direct .epub links.

Disabled unless ``web_search_enabled`` is set. Searches DuckDuckGo's HTML
endpoint for ``filetype:epub`` results and only follows links that point
directly at an ``.epub`` file — returned bytes are still structurally
validated (and title-matched) by the caller before being served.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.epub_language import effective_epub_language, has_foreign_edition_marker
from app.services.matching import match_score, text_score
from app.sources.base import BookQuery, BookSource
from app.sources.mirror import _filename_from_response, _looks_like_epub, parse_links

_UA = "Mozilla/5.0 (compatible; FOIR-Book-Fetcher/1.0)"


def _unwrap_duckduckgo(href: str) -> str:
    parsed = urlparse(href)
    qs = parse_qs(parsed.query)
    if "uddg" in qs and qs["uddg"]:
        return unquote(qs["uddg"][0])
    return href


class WebSearchSource(BookSource):
    source_id = "web_search"
    display_name = "Web Search (direct EPUB links)"
    description = (
        "Opt-in fallback: finds openly hosted direct .epub links via web search. "
        "Enable with web_search_enabled."
    )
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        return bool(get_effective_setting(db, "web_search_enabled"))

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        term = f"{query.title} {query.author}".strip() or (query.code or query.isbn or "").strip()
        if not term:
            return []
        try:
            resp = await client.get(
                "https://html.duckduckgo.com/html/",
                params={"q": f"{term} filetype:epub"},
                headers={"User-Agent": _UA},
                timeout=10.0,
                follow_redirects=True,
            )
            if resp.status_code != 200:
                return []
        except Exception:
            return []

        parsed = parse_links(resp.text)
        lang_filter = effective_epub_language(db, self.source_id)
        scored: list[tuple[float, str, str]] = []
        for href, text in parsed.links:
            full = _unwrap_duckduckgo(href)
            path = urlparse(full).path.lower()
            if not (path.endswith(".epub") or ".epub" in path):
                continue
            candidate = text or re.sub(r"[^\w\s]", " ", urlparse(path).path.rsplit("/", 1)[-1])
            if lang_filter and has_foreign_edition_marker(candidate, lang_filter):
                continue
            if query.title:
                score = match_score(query.title, query.author, candidate, "")
                if query.author.strip():
                    combined_q = f"{query.title} {query.author}".strip()
                    score = max(score, text_score(combined_q, candidate))
            else:
                score = 0.9
            if score >= 0.4:
                scored.append((score, full, candidate))
        scored.sort(key=lambda x: x[0], reverse=True)

        options: list[SourceOption] = []
        seen: set[str] = set()
        for _, full, candidate in scored:
            if full in seen:
                continue
            seen.add(full)
            options.append(
                SourceOption(
                    source_id=self.source_id,
                    source_name=self.display_name,
                    kind="epub",
                    label="EPUB via Web Search",
                    url=full,
                    file_id=full,
                    format="epub",
                    can_send_to_kindle=True,
                    details=candidate,
                )
            )
            if len(options) >= 3:
                break
        return options

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        target = (url or file_id or "").strip()
        if not target:
            raise ValueError("Web-search download URL is required.")
        resp = await client.get(
            target, headers={"User-Agent": _UA}, timeout=30.0, follow_redirects=True
        )
        resp.raise_for_status()
        if not _looks_like_epub(resp):
            raise ValueError("Web-search result did not return an EPUB file.")
        return resp.content, _filename_from_response(resp, target)
