"""BorrowBox (local library) live catalog & availability BookSource."""

from __future__ import annotations

import logging
from urllib.parse import quote_plus, urlparse

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.borrowbox import (
    match_borrowbox_products,
    normalize_borrowbox_url,
    search_borrowbox_catalog,
)
from app.sources.base import BookQuery, BookSource

logger = logging.getLogger(__name__)


class BorrowBoxSource(BookSource):
    source_id = "borrowbox"
    display_name = "BorrowBox (Local Library)"
    description = (
        "Live eBook & eAudiobook availability and direct borrow links from your "
        "local library's BorrowBox catalog (e.g. bluemountains.borrowbox.com)."
    )
    supports_epub_download = False

    def is_configured(self, db: Database) -> bool:
        return bool(normalize_borrowbox_url(get_effective_setting(db, "borrowbox_url")))

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        base_url = normalize_borrowbox_url(get_effective_setting(db, "borrowbox_url"))
        if not base_url:
            return []

        search_term = f"{query.title} {query.author}".strip() or (query.isbn or query.code).strip()
        if not search_term:
            return []

        try:
            products, site_name = await search_borrowbox_catalog(base_url, search_term, client)
        except Exception as exc:
            logger.debug("BorrowBox live lookup failed for %r: %s", search_term, exc)
            host = urlparse(base_url).hostname or "BorrowBox"
            return [
                SourceOption(
                    source_id=self.source_id,
                    source_name=self.display_name,
                    kind="link",
                    label="Check BorrowBox",
                    url=f"{base_url}/search?q={quote_plus(search_term)}",
                    can_send_to_kindle=False,
                    details=f"Search {host} on BorrowBox",
                )
            ]

        matches = match_borrowbox_products(query, products)
        if not matches and query.title and query.author:
            # Retry with title only in case author formatting prevented a hit
            try:
                title_products, title_site = await search_borrowbox_catalog(
                    base_url, query.title, client
                )
                site_name = site_name or title_site
                matches = match_borrowbox_products(query, title_products)
            except Exception:
                pass

        if not matches:
            return []

        library_label = site_name or urlparse(base_url).hostname or "your library"
        options: list[SourceOption] = []
        for match in matches:
            is_ebook = match["kind"] == "ebook"
            fmt_short = "eBook" if is_ebook else "Audio"
            fmt_long = "eBook" if is_ebook else "eAudiobook"
            url = f"{base_url}/product/{match['product_id']}"

            if match["available"]:
                label = f"BorrowBox · {fmt_short} Available"
                details = f"Available now at {library_label} ({fmt_long})"
            elif match["next_available_label"]:
                label = f"BorrowBox · {fmt_short} (Avail {match['next_available_label']})"
                details = (
                    f"On loan at {library_label} ({fmt_long}) — "
                    f"next available {match['next_available_label']}"
                )
            else:
                label = f"BorrowBox · {fmt_short} (On loan)"
                details = f"On loan at {library_label} ({fmt_long}) — reserve on BorrowBox"

            options.append(
                SourceOption(
                    source_id=self.source_id,
                    source_name=self.display_name,
                    kind="link",
                    label=label,
                    url=url,
                    file_id=match["product_id"],
                    format="ebook" if is_ebook else "audiobook",
                    can_send_to_kindle=False,
                    details=details,
                )
            )

        return options
