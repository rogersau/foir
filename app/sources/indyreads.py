"""indyreads (State Library of NSW / participating public libraries) link source."""

from __future__ import annotations

import re
from urllib.parse import quote_plus, urlparse

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.sources.base import BookQuery, BookSource

DEFAULT_INDYREADS_URL = "https://indyreads.libraries.nsw.gov.au"
_COLON_RE = re.compile(r"[:]+")


def normalize_indyreads_url(raw: str | None) -> str:
    """Return a clean HTTPS indyreads base URL, falling back to the NSW portal."""
    text = str(raw or "").strip()
    if not text:
        return DEFAULT_INDYREADS_URL
    if "://" not in text:
        text = f"https://{text.lstrip('/')}"
    try:
        parsed = urlparse(text)
    except Exception:
        return DEFAULT_INDYREADS_URL
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return DEFAULT_INDYREADS_URL
    if parsed.username or parsed.password:
        return DEFAULT_INDYREADS_URL
    host = parsed.hostname.lower()
    port = f":{parsed.port}" if parsed.port else ""
    return f"https://{host}{port}"


class IndyreadsSource(BookSource):
    source_id = "indyreads"
    display_name = "indyreads (NSW Libraries)"
    description = (
        "Direct search link for eBooks & eAudiobooks on indyreads "
        "(State Library of NSW & participating public libraries)."
    )
    supports_epub_download = False

    def is_configured(self, db: Database) -> bool:
        return bool(get_effective_setting(db, "indyreads_enabled"))

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        if not self.is_configured(db):
            return []
        raw_term = f"{query.title} {query.author}".strip() or (query.isbn or query.code).strip()
        if not raw_term:
            return []
        # Strip colons so Odilo's query parser searches all fields rather than treating
        # a subtitle prefix (e.g. "Dune: Messiah") as a field specifier.
        clean_term = " ".join(_COLON_RE.sub(" ", raw_term).split())
        if not clean_term:
            return []
        base_url = normalize_indyreads_url(get_effective_setting(db, "indyreads_url"))
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="link",
                label="Check indyreads",
                url=f"{base_url}/results?query={quote_plus(clean_term)}",
                can_send_to_kindle=False,
                details="Borrow via NSW Public Libraries (indyreads)",
            )
        ]
