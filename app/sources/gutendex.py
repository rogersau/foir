"""Project Gutenberg public-domain EPUB source via Gutendex API."""

from __future__ import annotations

import re

import httpx

from app.db import Database
from app.models import SourceOption
from app.sources.base import BookQuery, BookSource


class GutendexSource(BookSource):
    source_id = "gutendex"
    display_name = "Project Gutenberg (Public Domain)"
    description = "Free DRM-free public-domain EPUBs via Gutendex API."
    supports_epub_download = True

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        # Only query Gutendex when title is non-empty; quick timeout so recommendations stay fast
        if not query.title.strip():
            return []
        try:
            resp = await client.get(
                "https://gutendex.com/books",
                params={"search": f"{query.title} {query.author}".strip()},
                timeout=4.0,
            )
            if resp.status_code != 200:
                return []
            results = resp.json().get("results") or []
        except Exception:
            return []

        norm_target = re.sub(r"[^a-z0-9]+", "", query.title.lower())
        for item in results[:3]:
            item_title = item.get("title") or ""
            norm_item = re.sub(r"[^a-z0-9]+", "", item_title.lower())
            if norm_target != norm_item and norm_target not in norm_item:
                continue
            formats = item.get("formats") or {}
            epub_url = (
                formats.get("application/epub+zip")
                or formats.get("application/epub+zip; charset=utf-8")
            )
            if epub_url:
                return [
                    SourceOption(
                        source_id=self.source_id,
                        source_name=self.display_name,
                        kind="epub",
                        label="Free EPUB (Gutenberg)",
                        url=epub_url,
                        format="epub",
                        can_send_to_kindle=True,
                        details="Public domain EPUB",
                    )
                ]
        return []

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        if not url:
            raise ValueError("EPUB URL is required.")
        resp = await client.get(url, follow_redirects=True, timeout=30.0)
        resp.raise_for_status()
        return resp.content, "gutenberg-book.epub"
