"""Local EPUB library: keep fetched books on disk and link them to catalog records."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from app.config import settings
from app.db import Database


def sanitize_epub_filename(title: str, author: str = "", fallback: str = "book.epub") -> str:
    """Turn a title/author into a safe, human-readable EPUB filename."""
    base = f"{title} - {author}".strip(" -") if title.strip() else ""
    if not base:
        base = Path(fallback or "book.epub").stem
    # Keep letters (including accents), numbers, spaces, dots, hyphens and
    # underscores; everything else (slashes, quotes, colons…) is dropped.
    base = re.sub(r"[^\w\s\-.]", "", base, flags=re.UNICODE)
    base = re.sub(r"\s+", " ", base).strip(" .-_")
    if not base:
        base = "book"
    if base.lower().endswith(".epub"):
        base = base[:-5]
    return f"{base[:150].rstrip(' .-_') or 'book'}.epub"


def saved_epub_path(rel_path: str) -> Path | None:
    """Resolve a stored relative EPUB path, refusing anything outside books_dir."""
    rel = (rel_path or "").strip()
    if not rel:
        return None
    root = settings.books_dir.resolve()
    candidate = (root / rel).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        return None
    return candidate


def resolve_book_for_library(
    db: Database,
    *,
    book_id: int | None = None,
    title: str = "",
    author: str = "",
    epub_title: str = "",
    epub_creator: str = "",
    series_name: str = "",
    series_position: float | None = None,
    series_id: int | None = None,
    cover_url: str = "",
    published_year: int | None = None,
    page_count: int | None = None,
) -> dict[str, Any]:
    """Find the catalog record for a saved EPUB, creating one when it is new.

    Request metadata is tried first (it usually matches the shelf), then the
    metadata read from inside the EPUB. A brand-new item lands on To Be Read so
    the library stays complete even when the EPUB came from a recommendation.
    """
    book = db.get_book(book_id) if book_id else None

    if not book:
        candidates = [(title, author)]
        if epub_title:
            candidates.append((epub_title, epub_creator))
        for candidate_title, candidate_author in candidates:
            if not (candidate_title or "").strip():
                continue
            book = db.find_book_by_title_author(candidate_title, candidate_author)
            if book:
                break

    if book:
        patch: dict[str, Any] = {}
        if series_name and not (book.get("series_name") or "").strip():
            patch["series_name"] = series_name
            if series_position is not None:
                patch["series_position"] = series_position
            if series_id is not None:
                patch["series_id"] = series_id
        if cover_url and not (book.get("cover_url") or "").strip():
            patch["cover_url"] = cover_url
        if patch:
            updated = db.update_book(book["id"], patch)
            if updated:
                book = updated
        return book

    record_title = (title or epub_title or "Untitled").strip()
    record_author = (author or epub_creator or "").strip()
    created, _ = db.upsert_book(
        {
            "title": record_title,
            "author": record_author,
            "shelf": "to-read",
            "cover_url": cover_url,
            "published_year": published_year,
            "page_count": page_count,
            "series_name": series_name,
            "series_position": series_position,
            "series_id": series_id,
            "source_origin": "grab",
        }
    )
    return created


def _unique_rel_path(db: Database, books_dir: Path, filename: str, exclude_book_id: int) -> str:
    stem = filename[:-5] if filename.lower().endswith(".epub") else filename
    for attempt in range(1, 100):
        candidate = f"{stem}.epub" if attempt == 1 else f"{stem} ({attempt}).epub"
        if db.epub_path_in_use(candidate, exclude_book_id=exclude_book_id):
            continue
        if not (books_dir / candidate).exists():
            return candidate
    raise ValueError("Could not find a free filename for this EPUB.")


def save_epub_to_library(
    db: Database,
    book: dict[str, Any],
    epub_bytes: bytes,
    *,
    title: str,
    author: str = "",
    fallback_filename: str = "",
) -> dict[str, Any]:
    """Write EPUB bytes into the books directory and point the book at them."""
    if not epub_bytes:
        raise ValueError("EPUB file is empty.")

    books_dir = settings.books_dir
    books_dir.mkdir(parents=True, exist_ok=True)

    existing_rel = (book.get("epub_path") or "").strip()
    existing_path = saved_epub_path(existing_rel) if existing_rel else None

    if existing_path and existing_path.is_file():
        # Re-grabbing the same book keeps its stable filename. Identical
        # bytes simply refresh the timestamp; a different candidate replaces
        # the old file in place.
        if existing_path.read_bytes() == epub_bytes:
            db.set_book_epub(book["id"], existing_rel)
            if not db.get_book_word_stats(book["id"]):
                from app.services.epub_words import (
                    generate_initial_word_stats_sync,
                    schedule_book_word_analysis,
                )

                generate_initial_word_stats_sync(db, book["id"], epub_bytes)
                schedule_book_word_analysis(db, book["id"])
            return {
                "book_id": book["id"],
                "rel_path": existing_rel,
                "filename": existing_path.name,
                "size_bytes": len(epub_bytes),
                "replaced": False,
                "unchanged": True,
            }
        target = existing_path
        rel_path = existing_rel
        replaced = True
    else:
        filename = sanitize_epub_filename(
            title, author, fallback=fallback_filename or "book.epub"
        )
        rel_path = _unique_rel_path(db, books_dir, filename, exclude_book_id=book["id"])
        target = books_dir / rel_path
        replaced = bool(existing_rel)

    temp_path = target.with_name(f".{target.name}.part")
    try:
        temp_path.write_bytes(epub_bytes)
        os.replace(temp_path, target)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)

    db.set_book_epub(book["id"], rel_path)
    from app.services.epub_words import (
        generate_initial_word_stats_sync,
        schedule_book_word_analysis,
    )

    generate_initial_word_stats_sync(db, book["id"], epub_bytes)
    schedule_book_word_analysis(db, book["id"])
    return {
        "book_id": book["id"],
        "rel_path": rel_path,
        "filename": target.name,
        "size_bytes": len(epub_bytes),
        "replaced": replaced,
        "unchanged": False,
    }


def delete_saved_epub(db: Database, book: dict[str, Any]) -> bool:
    """Delete a book's stored file (if any) and clear the link on the record."""
    rel_path = (book.get("epub_path") or "").strip()
    removed = False
    path = saved_epub_path(rel_path)
    if path and path.is_file():
        path.unlink()
        removed = True
    if rel_path:
        db.clear_book_epub(book["id"])
    return removed


def delete_library_file_for_book(book: dict[str, Any]) -> None:
    """Delete a stored EPUB without touching the database (used on book delete)."""
    path = saved_epub_path((book.get("epub_path") or "").strip())
    if path and path.is_file():
        path.unlink()
