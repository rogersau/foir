"""Libby / OverDrive library borrow link source."""

from __future__ import annotations

from urllib.parse import quote

import httpx

from app.db import Database
from app.models import SourceOption
from app.sources.base import BookQuery, BookSource


class LibbySource(BookSource):
    source_id = "libby"
    display_name = "Libby (Public Library)"
    description = "Search for free ebook borrows through your local public library on Libby."
    supports_epub_download = False

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        term = quote(f"{query.title} {query.author}".strip())
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="link",
                label="Check Libby",
                url=f"https://libbyapp.com/search/query-{term}/page-1",
                can_send_to_kindle=False,
                details="Borrow via local library",
            )
        ]
