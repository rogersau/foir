"""Local DRM-free EPUB folder source (e.g., mounted /books or Calibre export directory)."""

from __future__ import annotations

import re
from pathlib import Path

import httpx

from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services.ebook_library import saved_epub_path
from app.services.matching import match_score, passes_strict_match
from app.sources.base import BookQuery, BookSource


def _tokens(text: str) -> set[str]:
    return {
        t
        for t in re.findall(r"[a-z0-9]+", (text or "").lower())
        if len(t) >= 3 and t not in {"the", "and", "for", "with", "from"}
    }


class LocalFolderSource(BookSource):
    source_id = "local_folder"
    display_name = "Local EPUB Library"
    description = "Matches DRM-free .epub files placed in the mounted /books directory."
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        return settings.books_dir.exists() and any(settings.books_dir.rglob("*.epub"))

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        root = settings.books_dir
        if not root.exists():
            return []

        shared = db.central_db.find_shared_epub(
            title=query.title,
            author=query.author,
            isbn=query.isbn,
        )
        if shared:
            shared_rel = str(shared.get("rel_path") or "").strip()
            shared_path = saved_epub_path(shared_rel) if shared_rel else None
            if shared_path and shared_path.is_file():
                label = (
                    "Send Shared EPUB to Kindle"
                    if db.central_db.count_users() > 1
                    else "Send Local EPUB to Kindle"
                )
                return [
                    SourceOption(
                        source_id=self.source_id,
                        source_name=self.display_name,
                        kind="epub",
                        label=label,
                        file_id=shared_rel,
                        format="epub",
                        can_send_to_kindle=True,
                        details=shared_path.name,
                    )
                ]

        title_toks = _tokens(query.title)
        author_toks = _tokens(query.author)
        if not title_toks:
            return []

        matches: list[tuple[float, Path]] = []
        for epub_path in root.rglob("*.epub"):
            stem = epub_path.stem.strip()
            if " - " in stem:
                left, right = (part.strip() for part in stem.split(" - ", 1))
                # Local folders use both "Title - Author.epub" and "Author - Title.epub".
                best_pair = 0.0
                for cand_title, cand_author in ((left, right), (right, left)):
                    if passes_strict_match(query.title, query.author, cand_title, cand_author):
                        best_pair = max(
                            best_pair,
                            match_score(query.title, query.author, cand_title, cand_author),
                        )
                if best_pair > 0.0:
                    matches.append((best_pair, epub_path))
                continue
            rel = str(epub_path.relative_to(root))
            path_toks = _tokens(rel)
            title_overlap = len(title_toks & path_toks) / max(len(title_toks), 1)
            author_overlap = (
                len(author_toks & path_toks) / max(len(author_toks), 1)
                if author_toks
                else 0.5
            )
            if title_overlap >= 0.7 and (not author_toks or author_overlap >= 0.5):
                score = title_overlap * 0.7 + author_overlap * 0.3
                matches.append((score, epub_path))

        matches.sort(key=lambda x: x[0], reverse=True)
        options: list[SourceOption] = []
        for _, path in matches[:2]:
            rel_id = str(path.relative_to(root))
            options.append(
                SourceOption(
                    source_id=self.source_id,
                    source_name=self.display_name,
                    kind="epub",
                    label="Send Local EPUB to Kindle",
                    file_id=rel_id,
                    format="epub",
                    can_send_to_kindle=True,
                    details=path.name,
                )
            )
        return options

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        root = settings.books_dir.resolve()
        candidate = (root / file_id).resolve()
        if not str(candidate).startswith(str(root)) or not candidate.is_file():
            raise FileNotFoundError("Requested local EPUB file was not found.")
        return candidate.read_bytes(), candidate.name
