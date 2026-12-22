"""OPDS 1.2 catalog book source (Calibre-Web, Kavita, Project Gutenberg, etc.).

Supports three search shapes, in order:
1. A configured URL containing ``{searchTerms}`` (e.g. Gutenberg's
   ``https://gutenberg.org/ebooks/search.opds/?query={searchTerms}``).
2. A root feed advertising a templated ``rel="search"`` link.
3. The Calibre/Calibre-Web convention ``<base>/search?query=...``.

And two entry shapes:
- Acquisition entries carrying a direct EPUB link (Calibre-Web etc.).
- Navigation entries whose ``rel="subsection"`` link points at a per-book
  entry document that in turn carries the EPUB link (Project Gutenberg).
  Those documents are followed (max a few per search) to reach the file.

Multiple catalogs may be configured comma-separated via ``opds_urls``
in addition to the primary ``opds_url``.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus, urljoin

import httpx

from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.epub_language import (
    effective_epub_language,
    has_foreign_edition_marker,
    language_matches,
    normalize_language_code,
)
from app.services.matching import authors_match
from app.sources.base import BookQuery, BookSource

ATOM_NS = {"atom": "http://www.w3.org/2005/Atom"}


def opds_base_urls(db: Database) -> list[str]:
    """Configured OPDS catalog URLs (primary + comma-separated extras)."""
    parts: list[str] = []
    for key in ("opds_url", "opds_urls"):
        raw = (get_effective_setting(db, key) or "").strip()
        if raw:
            parts.extend(p.strip() for p in re.split(r"[,\s;]+", raw) if p.strip())
    out: list[str] = []
    for part in parts:
        if part not in out:
            out.append(part)
    return out


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (text or "").lower())


def _entry_authors(entry: ET.Element) -> str:
    names: list[str] = []
    for author_el in entry.findall("atom:author", ATOM_NS):
        name = (author_el.findtext("atom:name", default="", namespaces=ATOM_NS) or "").strip()
        if name and name not in names:
            names.append(name)
    if not names:
        for el in entry.iter():
            if el.tag.rsplit("}", 1)[-1].lower() == "creator":
                val = (el.text or "").strip()
                if val and val not in names:
                    names.append(val)
    return ", ".join(names)


def _entry_languages(entry: ET.Element) -> list[str]:
    langs: list[str] = []
    for el in entry.iter():
        if el.tag.rsplit("}", 1)[-1].lower() == "language":
            val = (el.text or "").strip()
            if val and val not in langs:
                langs.append(val)
    return langs


def _epub_href(entry: ET.Element, page_url: str) -> str | None:
    """Direct EPUB acquisition/enclosure link in an OPDS entry, if any."""
    fallback: str | None = None
    for link in entry.findall("atom:link", ATOM_NS):
        ltype = (link.attrib.get("type") or "").lower()
        rel = (link.attrib.get("rel") or "").lower()
        href = (link.attrib.get("href") or "").strip()
        if not href or href.startswith("data:"):
            continue
        if "epub" not in ltype and ".epub" not in href.lower():
            continue
        full = urljoin(page_url, href)
        if "acquisition" in rel or "enclosure" in rel or not rel:
            return full
        fallback = fallback or full
    return fallback


def _section_href(entry: ET.Element, page_url: str) -> str | None:
    """Per-book entry-document link (rel=subsection) in an OPDS entry."""
    for link in entry.findall("atom:link", ATOM_NS):
        rel = (link.attrib.get("rel") or "").lower()
        ltype = (link.attrib.get("type") or "").lower()
        href = (link.attrib.get("href") or "").strip()
        if not href or href.startswith("data:"):
            continue
        if rel == "subsection" or "opds-catalog" in ltype or href.lower().split("?")[0].endswith(".opds"):
            return urljoin(page_url, href)
    return None


class OPDSSource(BookSource):
    source_id = "opds"
    display_name = "OPDS Catalog (Calibre-Web / Kavita / Gutenberg)"
    description = "Search OPDS 1.2 catalogs (your Calibre-Web/Kavita, Project Gutenberg, ...) for EPUBs."
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        return bool(opds_base_urls(db))

    def _auth(self, db: Database) -> tuple[str, str] | None:
        user = (get_effective_setting(db, "opds_username") or "").strip()
        pw = (get_effective_setting(db, "opds_password") or "").strip()
        return (user, pw) if user else None

    async def _discover_search_url(
        self, base_url: str, search_term: str, client: httpx.AsyncClient, db: Database
    ) -> str:
        if "{searchTerms}" in base_url:
            return base_url.replace("{searchTerms}", search_term)
        # Root-feed search template discovery (OPDS 1.2 §search).
        try:
            resp = await client.get(
                base_url, auth=self._auth(db), timeout=8.0, follow_redirects=True
            )
            if resp.status_code == 200:
                root = ET.fromstring(resp.text)
                for link in root.findall("atom:link", ATOM_NS):
                    if (link.attrib.get("rel") or "").lower() != "search":
                        continue
                    template = link.attrib.get("template") or link.attrib.get("href") or ""
                    if "{searchTerms}" in template:
                        return urljoin(str(resp.url), template).replace("{searchTerms}", search_term)
        except Exception:
            pass
        # Calibre / Calibre-Web convention.
        sep = "&" if "?" in base_url else "?"
        joiner = "" if base_url.endswith("/") or "?" in base_url else "/"
        if "?" in base_url:
            return f"{base_url}{sep}query={search_term}"
        return f"{base_url.rstrip('/')}{joiner or '/'}search?query={search_term}"

    async def _follow_section(
        self,
        section_url: str,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> str | None:
        """Fetch a per-book entry document and return its EPUB href."""
        try:
            resp = await client.get(
                section_url, auth=self._auth(db), timeout=8.0, follow_redirects=True
            )
            if resp.status_code != 200:
                return None
            root = ET.fromstring(resp.text)
        except Exception:
            return None
        page_url = str(resp.url)
        entries = root.findall("atom:entry", ATOM_NS)
        # Prefer a title-matching entry; otherwise the first entry.
        norm_target = _norm(query.title)
        ordered = sorted(
            entries,
            key=lambda e: 0
            if norm_target
            and norm_target in _norm(e.findtext("atom:title", default="", namespaces=ATOM_NS) or "")
            else 1,
        )
        for entry in ordered:
            href = _epub_href(entry, page_url)
            if href:
                return href
        # Fallback: any EPUB link anywhere in the document.
        for link in root.iter():
            if link.tag.rsplit("}", 1)[-1] == "link":
                ltype = (link.attrib.get("type") or "").lower()
                href = (link.attrib.get("href") or "").strip()
                if href and not href.startswith("data:") and "epub" in ltype:
                    return urljoin(page_url, href)
        return None

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        bases = opds_base_urls(db)
        if not bases:
            return []

        term_raw = (query.title or query.code or query.isbn or "").strip()
        if query.author.strip() and query.title.strip():
            term_raw = f"{query.title} {query.author}".strip()
        search_term = quote_plus(term_raw)
        norm_target = _norm(query.title)
        lang_filter = effective_epub_language(db, self.source_id)

        options: list[SourceOption] = []
        seen: set[str] = set()

        for base_url in bases:
            search_url = await self._discover_search_url(base_url, search_term, client, db)
            try:
                resp = await client.get(
                    search_url, auth=self._auth(db), timeout=8.0, follow_redirects=True
                )
                if resp.status_code != 200:
                    continue
                root = ET.fromstring(resp.text)
            except Exception:
                continue
            page_url = str(resp.url)

            follows = 0
            per_base = 0
            for entry in root.findall("atom:entry", ATOM_NS):
                entry_title = (entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "").strip()
                if lang_filter:
                    if has_foreign_edition_marker(entry_title, lang_filter):
                        continue
                    entry_langs = [l for l in _entry_languages(entry) if normalize_language_code(l)]
                    if entry_langs and not any(
                        language_matches(l, lang_filter, allow_unknown=False) for l in entry_langs
                    ):
                        continue
                norm_entry = _norm(entry_title)
                if norm_target and norm_target not in norm_entry and norm_entry not in norm_target:
                    continue
                if query.author.strip():
                    entry_author = _entry_authors(entry)
                    if entry_author and not authors_match(query.author, entry_author):
                        continue

                full_url = _epub_href(entry, page_url)
                if not full_url:
                    section = _section_href(entry, page_url)
                    if section and follows < 3:
                        follows += 1
                        full_url = await self._follow_section(section, query, client, db)
                if not full_url or full_url in seen:
                    continue
                seen.add(full_url)
                options.append(
                    SourceOption(
                        source_id=self.source_id,
                        source_name=self.display_name,
                        kind="epub",
                        label="EPUB from OPDS catalog",
                        url=full_url,
                        file_id=full_url,
                        format="epub",
                        can_send_to_kindle=True,
                        details=entry_title,
                    )
                )
                per_base += 1
                if per_base >= 2:
                    break
            if len(options) >= 4:
                break
        return options

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        if not url:
            raise ValueError("OPDS download URL is required.")
        resp = await client.get(url, auth=self._auth(db), follow_redirects=True, timeout=30.0)
        resp.raise_for_status()
        filename = "book.epub"
        cd = resp.headers.get("content-disposition", "")
        m = re.search(r'filename="?([^";]+)"?', cd)
        if m:
            filename = m.group(1)
        elif url.lower().split("?")[0].rstrip("/").endswith(".epub"):
            filename = url.lower().split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        if not filename.lower().endswith(".epub"):
            filename += ".epub"
        return resp.content, filename
