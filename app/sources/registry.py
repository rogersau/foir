"""Registry of active BookSource providers."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.db import Database
from app.models import SourceOption
from app.sources.amazon_kindle import AmazonKindleSource
from app.sources.base import BookQuery, BookSource
from app.sources.borrowbox import BorrowBoxSource
from app.sources.gutendex import GutendexSource
from app.sources.indyreads import IndyreadsSource
from app.sources.libby import LibbySource
from app.sources.libgen import LibgenSource
from app.sources.local_folder import LocalFolderSource
from app.sources.mirror import MirrorSource
from app.sources.opds import OPDSSource
from app.sources.web_search import WebSearchSource
from app.sources.zlib_cli import ZlibCliSource

_SOURCES: list[BookSource] = [
    MirrorSource(),
    ZlibCliSource(),
    LibgenSource(),
    LocalFolderSource(),
    OPDSSource(),
    GutendexSource(),
    WebSearchSource(),
    BorrowBoxSource(),
    IndyreadsSource(),
    AmazonKindleSource(),
    LibbySource(),
]

# Priority for one-shot EPUB fetching (/api/fetch-epub): direct/code-capable
# and already-owned copies first, public-domain next, web search last.
# Link-only sources (Amazon, Libby) are excluded there (no EPUB download).
FETCH_ORDER_IDS: list[str] = [
    "mirror",
    "zlib_cli",
    "libgen",
    "local_folder",
    "opds",
    "gutendex",
    "web_search",
]


def register_source(source: BookSource) -> None:
    """Register a custom BookSource implementation at runtime."""
    existing = [s for s in _SOURCES if s.source_id == source.source_id]
    if existing:
        _SOURCES.remove(existing[0])
    _SOURCES.insert(0, source)


def get_source(source_id: str) -> BookSource | None:
    for s in _SOURCES:
        if s.source_id == source_id:
            return s
    return None


def list_sources_info(db: Database) -> list[dict[str, Any]]:
    return [
        {
            "source_id": s.source_id,
            "display_name": s.display_name,
            "description": s.description,
            "supports_epub_download": s.supports_epub_download,
            "configured": s.is_configured(db),
        }
        for s in _SOURCES
    ]


def fetch_order_sources(db: Database) -> list[BookSource]:
    """EPUB-capable sources in /api/fetch-epub priority order (configured only)."""
    by_id = {s.source_id: s for s in _SOURCES}
    ordered: list[BookSource] = []
    seen: set[str] = set()
    for sid in FETCH_ORDER_IDS:
        src = by_id.get(sid)
        if src and src.source_id not in seen and src.is_configured(db):
            ordered.append(src)
            seen.add(src.source_id)
    # Any other EPUB-capable sources registered at runtime come next.
    for src in _SOURCES:
        if src.source_id not in seen and src.supports_epub_download and src.is_configured(db):
            ordered.append(src)
            seen.add(src.source_id)
    return ordered


async def find_all_options(
    query: BookQuery,
    client: httpx.AsyncClient,
    db: Database,
    *,
    source_ids: set[str] | None = None,
) -> list[SourceOption]:
    """Query every configured BookSource in parallel and combine their options."""
    active = [
        s
        for s in _SOURCES
        if s.is_configured(db) and (source_ids is None or s.source_id in source_ids)
    ]
    tasks = [s.find_options(query, client, db) for s in active]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    options: list[SourceOption] = []
    for res in results:
        if isinstance(res, list):
            options.extend(res)
    return options
