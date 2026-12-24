"""Bulk EPUB import: link uploaded files to existing books or add new ones."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Iterable

from app.config import settings
from app.db import Database
from app.models import ImportResult
from app.services.ebook_library import save_epub_to_library, saved_epub_path
from app.services.epub_covers import ensure_epub_cover
from app.services.epub_validation import EpubValidation, validate_epub
from app.services.matching import match_score, passes_strict_match
from app.services.metadata import clean_blurb
from app.services.series import normalize_author

VALID_IMPORT_SHELVES = {"read", "to-read", "currently-reading", "dnf", "dismissed"}


def _safe_shelf(shelf: str) -> str:
    value = (shelf or "").strip()
    return value if value in VALID_IMPORT_SHELVES else "to-read"


def _isbn_from_identifiers(identifiers: Iterable[str]) -> str:
    """Pull a plausible ISBN-10/13 out of OPF dc:identifier values."""
    for raw in identifiers:
        cleaned = re.sub(r"[^0-9Xx]", "", raw or "").upper()
        if len(cleaned) == 13 and cleaned.isdigit() and cleaned.startswith(("978", "979")):
            return cleaned
        if len(cleaned) == 10 and re.fullmatch(r"\d{9}[\dX]", cleaned):
            return cleaned
        match = re.search(r"(97[89]\d{10}|\d{9}[\dX])", cleaned)
        if match:
            return match.group(1)
    return ""


def _fallback_title_author(filename: str) -> tuple[str, str]:
    stem = Path(filename or "book.epub").stem.strip()
    stem = re.sub(r"\s+", " ", stem)
    if " - " in stem:
        title, author = stem.split(" - ", 1)
        return title.strip(), author.strip()
    return stem, ""


def _epub_metadata(
    data: bytes, filename: str
) -> tuple[EpubValidation, str, str, str]:
    validation = validate_epub(data, strict=False)
    if not validation.valid:
        return validation, "", "", ""
    fallback_title, fallback_author = _fallback_title_author(filename)
    title = (validation.title or fallback_title).strip()
    author = normalize_author(validation.creator or fallback_author).strip()
    isbn = _isbn_from_identifiers(validation.identifiers)
    return validation, title, author, isbn


def _find_existing_book(
    db: Database, *, title: str, author: str, isbn: str
) -> dict[str, Any] | None:
    """Match by ISBN first, then exact title/author, then a careful fuzzy pass."""
    if isbn:
        by_isbn = db.find_book_by_isbn(isbn)
        if by_isbn:
            return by_isbn

    by_title_author = db.find_book_by_title_author(title, author)
    if by_title_author:
        # Keep from merging two different authors' same-titled books.
        if (
            not author
            or not (by_title_author.get("author") or "").strip()
            or passes_strict_match(title, author, by_title_author["title"], by_title_author["author"])
        ):
            return by_title_author

    best_book: dict[str, Any] | None = None
    best_score = 0.0
    for candidate in db.list_books(limit=5000):
        score = match_score(title, author, candidate["title"], candidate.get("author") or "")
        if score > best_score:
            best_score = score
            best_book = candidate
    # High bar: only link when the title/author are strongly the same work.
    return best_book if best_book is not None and best_score >= 0.82 else None


def _has_usable_epub(book: dict[str, Any]) -> bool:
    rel_path = (book.get("epub_path") or "").strip()
    path = saved_epub_path(rel_path)
    return bool(path and path.is_file())


def _create_book(
    db: Database,
    *,
    title: str,
    author: str,
    isbn: str,
    shelf: str,
    description: str = "",
) -> dict[str, Any]:
    book, _ = db.upsert_book(
        {
            "title": title or "Untitled",
            "author": author,
            "isbn": isbn,
            "description": description,
            "shelf": shelf,
            "source_origin": "epub-import",
        }
    )
    return book


def import_epub_payloads(
    db: Database,
    payloads: list[tuple[str, bytes]],
    *,
    shelf: str = "to-read",
    source: str = "epub-upload",
) -> ImportResult:
    """Import uploaded EPUB bytes, keeping every valid file locally."""
    target_shelf = _safe_shelf(shelf)
    imported = linked = skipped = 0
    samples: list[str] = []
    notes: list[str] = []

    for filename, data in payloads:
        validation, title, author, isbn = _epub_metadata(data, filename)
        if not validation.valid:
            skipped += 1
            if len(notes) < 12:
                reason = validation.errors[0] if validation.errors else "not a valid EPUB"
                notes.append(f"{filename or 'file'}: not a valid EPUB ({reason}), skipped.")
            continue

        existing = _find_existing_book(db, title=title, author=author, isbn=isbn)
        if existing and _has_usable_epub(existing):
            skipped += 1
            if len(notes) < 12:
                notes.append(f"{filename or title}: already in your library.")
            continue

        try:
            description = clean_blurb(validation.description)
            if existing:
                book = existing
                if description and not (book.get("description") or "").strip():
                    updated = db.update_book(book["id"], {"description": description})
                    if updated:
                        book = updated
                status = "linked"
            else:
                book = _create_book(
                    db,
                    title=title,
                    author=author,
                    isbn=isbn,
                    shelf=target_shelf,
                    description=description,
                )
                status = "imported"
            save_epub_to_library(
                db,
                book,
                data,
                title=title or book["title"],
                author=author or book["author"],
                fallback_filename=filename,
            )
            try:
                ensure_epub_cover(db, book, data)
            except Exception:
                pass
            if validation.has_drm and len(notes) < 12:
                notes.append(
                    f"{filename or title}: saved with Adobe DRM (download to read on a "
                    "ByteBooks / Adobe-authorized device)."
                )
        except Exception as exc:
            skipped += 1
            if len(notes) < 12:
                notes.append(f"{filename or title}: could not save ({exc}).")
            continue

        if status == "imported":
            imported += 1
        else:
            linked += 1
        if len(samples) < 8:
            samples.append(
                f"{book['title']} — {book['author']}" if book["author"] else book["title"]
            )

    return ImportResult(
        source=source,
        imported=imported,
        updated=0,
        linked=linked,
        skipped=skipped,
        total_seen=len(payloads),
        sample_titles=samples,
        notes=notes,
    )


def scan_epub_folder(db: Database, *, shelf: str = "to-read") -> ImportResult:
    """Index EPUBs already sitting in the mounted books directory.

    Files stay where they are — this links each one to a catalog record (or
    creates a new record) without making a second copy.
    """
    target_shelf = _safe_shelf(shelf)
    root = settings.books_dir
    if not root.exists():
        return ImportResult(
            source="epub-scan",
            imported=0,
            updated=0,
            linked=0,
            skipped=0,
            total_seen=0,
            notes=["Books folder does not exist yet."],
        )

    linked_paths = {
        (book.get("epub_path") or "").strip()
        for book in db.list_books(limit=5000)
        if (book.get("epub_path") or "").strip()
    }
    files = sorted(
        path
        for path in root.rglob("*")
        if path.is_file() and path.suffix.lower() == ".epub"
    )

    imported = linked = skipped = 0
    samples: list[str] = []
    notes: list[str] = []

    for path in files:
        try:
            rel_path = path.relative_to(root).as_posix()
        except ValueError:
            skipped += 1
            continue
        if rel_path in linked_paths:
            skipped += 1
            continue

        try:
            data = path.read_bytes()
        except OSError as exc:
            skipped += 1
            if len(notes) < 12:
                notes.append(f"{rel_path}: could not read ({exc}).")
            continue

        validation, title, author, isbn = _epub_metadata(data, path.name)
        if not validation.valid:
            skipped += 1
            if len(notes) < 12:
                reason = validation.errors[0] if validation.errors else "not a valid EPUB"
                notes.append(f"{rel_path}: not a valid EPUB ({reason}), skipped.")
            continue

        existing = _find_existing_book(db, title=title, author=author, isbn=isbn)
        if existing and _has_usable_epub(existing):
            skipped += 1
            if len(notes) < 12:
                notes.append(
                    f"{rel_path}: already linked to a different file for "
                    f"\"{existing['title']}\"."
                )
            continue

        try:
            description = clean_blurb(validation.description)
            if existing:
                book = existing
                if description and not (book.get("description") or "").strip():
                    updated = db.update_book(book["id"], {"description": description})
                    if updated:
                        book = updated
                status = "linked"
            else:
                book = _create_book(
                    db,
                    title=title,
                    author=author,
                    isbn=isbn,
                    shelf=target_shelf,
                    description=description,
                )
                status = "imported"
            db.set_book_epub(book["id"], rel_path)
            try:
                ensure_epub_cover(db, book, data)
            except Exception:
                pass
            if not validation.has_drm:
                from app.services.epub_words import generate_initial_word_stats_sync
                from app.services.epub_quality import analyze_epub_formatting

                generate_initial_word_stats_sync(db, book["id"], data)
                db.set_book_epub_quality(book["id"], analyze_epub_formatting(data).to_dict())
        except Exception as exc:
            skipped += 1
            if len(notes) < 12:
                notes.append(f"{rel_path}: could not link ({exc}).")
            continue

        linked_paths.add(rel_path)
        if status == "imported":
            imported += 1
        else:
            linked += 1
        if len(samples) < 8:
            samples.append(
                f"{book['title']} — {book['author']}" if book["author"] else book["title"]
            )

    return ImportResult(
        source="epub-scan",
        imported=imported,
        updated=0,
        linked=linked,
        skipped=skipped,
        total_seen=len(files),
        sample_titles=samples,
        notes=notes,
    )
