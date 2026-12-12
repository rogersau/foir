"""Pluggable book source interface for FOIR.

A BookSource connects a recommended book to legitimate ways to read or obtain it:
- Store / library links (e.g., Amazon Kindle Store, Libby)
- Self-hosted catalogs (e.g., OPDS / Calibre-Web / Kavita)
- Local DRM-free EPUB folders
- Public-domain catalogs (e.g., Project Gutenberg / Gutendex)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import httpx

from app.db import Database
from app.models import SourceOption


@dataclass(frozen=True)
class BookQuery:
    title: str = ""
    author: str = ""
    isbn: str = ""
    # Optional direct record code: ISBN, MD5/hash id, numeric id, or ASIN.
    # See app.services.book_code.detect_book_code. Empty for title searches.
    code: str = ""


class BookSource(ABC):
    """Base class for all FOIR book sources."""

    source_id: str = ""
    display_name: str = ""
    description: str = ""
    supports_epub_download: bool = False

    def is_configured(self, db: Database) -> bool:
        """Return True if this source has the config/files it needs to run."""
        return True

    @abstractmethod
    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        """Return zero or more reading/download options for the given book."""

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        """Fetch raw EPUB bytes and a clean filename for Send-to-Kindle delivery."""
        raise NotImplementedError(
            f"Source '{self.source_id}' does not provide downloadable EPUB files."
        )
