"""Amazon Kindle Store link source."""

from __future__ import annotations

from urllib.parse import quote_plus

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.sources.base import BookQuery, BookSource


class AmazonKindleSource(BookSource):
    source_id = "amazon_kindle"
    display_name = "Amazon Kindle Store"
    description = "Direct link to search/buy on Amazon Kindle Store (configurable domain)."
    supports_epub_download = False

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        domain = (get_effective_setting(db, "amazon_domain") or "amazon.com").strip()
        domain = domain.removeprefix("https://").removeprefix("http://").strip("/")
        q = quote_plus(f"{query.title} {query.author}".strip())
        url = f"https://www.{domain}/s?k={q}&i=digital-text"
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="link",
                label="Kindle Store",
                url=url,
                can_send_to_kindle=False,
                details=f"Search on {domain}",
            )
        ]
