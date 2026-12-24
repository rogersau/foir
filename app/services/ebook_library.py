"""Local EPUB library: keep fetched books on disk and link them to catalog records."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from app.config import settings
from app.db import Database
from app.services.epub_validation import has_adobe_drm, validate_epub
from app.services.metadata import clean_blurb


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


def register_shared_epub(
    db: Database,
    rel_path: str,
    *,
    book: dict[str, Any] | None = None,
    title: str = "",
    author: str = "",
    size_bytes: int | None = None,
) -> dict[str, Any] | None:
    """Record a saved EPUB in the shared registry so every reader can reuse it."""
    clean_rel = (rel_path or "").strip()
    if not clean_rel:
        return None
    info = book or {}
    resolved_title = (title or str(info.get("title") or "")).strip()
    resolved_author = (author or str(info.get("author") or "")).strip()
    data: dict[str, Any] = {
        "rel_path": clean_rel,
        "title": resolved_title,
        "author": resolved_author,
        "isbn": str(info.get("isbn") or "").strip(),
        "cover_url": str(info.get("cover_url") or "").strip(),
        "description": str(info.get("description") or "").strip(),
        "published_year": info.get("published_year"),
        "page_count": info.get("page_count"),
        "genres": info.get("genres") or [],
        "tropes": info.get("tropes") or [],
        "series_name": str(info.get("series_name") or "").strip(),
        "series_position": info.get("series_position"),
        "series_id": info.get("series_id"),
        "series_total": info.get("series_total"),
        "added_by_user_id": getattr(db, "user_id", 1) or 1,
    }
    if size_bytes is None:
        path = saved_epub_path(clean_rel)
        if path and path.is_file():
            try:
                size_bytes = path.stat().st_size
            except OSError:
                size_bytes = 0
    if size_bytes is not None:
        data["size_bytes"] = int(size_bytes)
    return db.central_db.upsert_shared_epub(data)


def _filename_title_author(filename: str) -> tuple[str, str]:
    stem = Path(filename or "book.epub").stem.strip()
    stem = re.sub(r"\s+", " ", stem)
    if " - " in stem:
        title, author = stem.split(" - ", 1)
        return title.strip(), author.strip()
    return stem, ""


def _coerce_epub_metadata(result: Any) -> dict[str, Any]:
    if isinstance(result, dict):
        return dict(result)
    if isinstance(result, (tuple, list)):
        values = list(result)
        if len(values) >= 4 and isinstance(values[1], str):
            return {
                "title": values[1],
                "author": values[2] or "",
                "isbn": values[3] or "",
            }
        if len(values) >= 3 and isinstance(values[0], str):
            return {
                "title": values[0],
                "author": values[1] or "",
                "isbn": values[2] or "",
            }
        if len(values) >= 2 and isinstance(values[0], str):
            return {"title": values[0], "author": values[1] or ""}
    return {}


def _read_shared_epub_metadata(path: Path) -> dict[str, Any]:
    """Best-effort lightweight metadata extraction for a shared EPUB file."""
    result: dict[str, Any] = {}
    read_epub_metadata = None
    try:
        from app.services.epub_import import read_epub_metadata as _reader  # type: ignore

        read_epub_metadata = _reader
    except Exception:
        read_epub_metadata = None

    if callable(read_epub_metadata):
        for args in ((path,), (str(path),)):
            try:
                result = _coerce_epub_metadata(read_epub_metadata(*args))
            except TypeError:
                continue
            except Exception:
                result = {}
                break
            if result:
                break
        if not result:
            try:
                data = path.read_bytes()
            except OSError:
                data = b""
            if data:
                try:
                    result = _coerce_epub_metadata(
                        read_epub_metadata(data, path.name)
                    )
                except TypeError:
                    try:
                        result = _coerce_epub_metadata(read_epub_metadata(data))
                    except Exception:
                        result = {}
                except Exception:
                    result = {}

    if not result:
        try:
            from app.services import epub_import as _epub_import

            fallback_reader = getattr(_epub_import, "_epub_metadata", None)
            if callable(fallback_reader):
                validation, title, author, isbn = fallback_reader(
                    path.read_bytes(), path.name
                )
                result = {
                    "title": title,
                    "author": author,
                    "isbn": isbn,
                    "description": clean_blurb(getattr(validation, "description", "")),
                }
        except Exception:
            result = {}

    if not result.get("title"):
        fallback_title, fallback_author = _filename_title_author(path.name)
        result["title"] = fallback_title
        if not result.get("author"):
            result["author"] = fallback_author
    if not result.get("author") and result.get("creator"):
        result["author"] = result["creator"]
    return result


def sync_shared_epubs(central_db: Database) -> int:
    """Index every user's saved EPUBs and books_dir files into shared_epubs."""
    from app.services.users import list_all_user_dbs

    for _user, user_db in list_all_user_dbs(central_db):
        for book in user_db.list_books(limit=100000):
            rel_path = str(book.get("epub_path") or "").strip()
            if not rel_path:
                continue
            path = saved_epub_path(rel_path)
            if not path or not path.is_file():
                continue
            try:
                if has_adobe_drm(path.read_bytes()):
                    continue
                size_bytes = path.stat().st_size
            except OSError:
                size_bytes = None
            register_shared_epub(
                user_db,
                rel_path,
                book=book,
                title=str(book.get("title") or ""),
                author=str(book.get("author") or ""),
                size_bytes=size_bytes,
            )

    root = settings.books_dir
    if root.exists():
        root_resolved = root.resolve()
        for path in sorted(root.rglob("*.epub")):
            if not path.is_file():
                continue
            try:
                rel_path = path.resolve().relative_to(root_resolved).as_posix()
            except ValueError:
                rel_path = path.relative_to(root).as_posix()
            if not rel_path:
                continue
            if central_db.find_shared_epub(rel_path=rel_path):
                continue
            try:
                if has_adobe_drm(path.read_bytes()):
                    continue
            except OSError:
                continue
            meta = _read_shared_epub_metadata(path)
            title = str(meta.get("title") or "").strip()
            author = str(meta.get("author") or meta.get("creator") or "").strip()
            if not title:
                title, fallback_author = _filename_title_author(path.name)
                author = author or fallback_author
            book = dict(meta)
            book["title"] = title
            book["author"] = author
            try:
                size_bytes = path.stat().st_size
            except OSError:
                size_bytes = 0
            register_shared_epub(
                central_db,
                rel_path,
                book=book,
                title=title,
                author=author,
                size_bytes=size_bytes,
            )

    for shared in central_db.list_shared_epubs(limit=100000):
        rel_path = str(shared.get("rel_path") or "").strip()
        path = saved_epub_path(rel_path)
        if not path or not path.is_file():
            central_db.delete_shared_epub_by_path(rel_path)
    return central_db.count_shared_epubs()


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
    description: str = "",
    epub_description: str = "",
    published_year: int | None = None,
    page_count: int | None = None,
) -> dict[str, Any]:
    """Find the catalog record for a saved EPUB, creating one when it is new.

    Request metadata is tried first (it usually matches the shelf), then the
    metadata read from inside the EPUB. A brand-new item lands on To Be Read so
    the library stays complete even when the EPUB came from a recommendation.
    """
    book = db.get_book(book_id) if book_id else None
    resolved_description = clean_blurb(description) or clean_blurb(epub_description)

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
        if resolved_description and not (book.get("description") or "").strip():
            patch["description"] = resolved_description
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
            "description": resolved_description,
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
    quality_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write EPUB bytes into the books directory and point the book at them."""
    if not epub_bytes:
        raise ValueError("EPUB file is empty.")

    drm_protected = has_adobe_drm(epub_bytes)

    if not (book.get("description") or "").strip():
        try:
            extracted_desc = clean_blurb(validate_epub(epub_bytes, strict=False).description)
            if extracted_desc:
                updated_book = db.update_book(book["id"], {"description": extracted_desc})
                if updated_book:
                    book = updated_book
        except Exception:
            pass

    books_dir = settings.books_dir
    books_dir.mkdir(parents=True, exist_ok=True)

    existing_rel = (book.get("epub_path") or "").strip()
    existing_path = saved_epub_path(existing_rel) if existing_rel else None

    write_needed = True
    if existing_path and existing_path.is_file():
        # Re-grabbing the same book keeps its stable filename. Identical
        # bytes simply refresh the timestamp; a different candidate replaces
        # the old file in place.
        if existing_path.read_bytes() == epub_bytes:
            db.set_book_epub(book["id"], existing_rel)
            if not drm_protected:
                register_shared_epub(
                    db,
                    existing_rel,
                    book=book,
                    title=title,
                    author=author,
                    size_bytes=len(epub_bytes),
                )
                if not db.get_book_word_stats(book["id"]):
                    from app.services.epub_words import (
                        generate_initial_word_stats_sync,
                        schedule_book_word_analysis,
                    )

                    generate_initial_word_stats_sync(db, book["id"], epub_bytes)
                    schedule_book_word_analysis(db, book["id"])
                if quality_report is not None:
                    db.set_book_epub_quality(book["id"], quality_report)
                elif not db.get_book_epub_quality(book["id"]):
                    from app.services.epub_quality import analyze_epub_formatting

                    db.set_book_epub_quality(
                        book["id"], analyze_epub_formatting(epub_bytes).to_dict()
                    )
            return {
                "book_id": book["id"],
                "rel_path": existing_rel,
                "filename": existing_path.name,
                "size_bytes": len(epub_bytes),
                "replaced": False,
                "unchanged": True,
                "has_drm": drm_protected,
            }
        target = existing_path
        rel_path = existing_rel
        replaced = True
    else:
        shared = (
            None
            if drm_protected
            else db.central_db.find_shared_epub(
                title=title,
                author=author,
                isbn=str(book.get("isbn") or ""),
            )
        )
        shared_rel = str((shared or {}).get("rel_path") or "").strip()
        shared_path = saved_epub_path(shared_rel) if shared_rel else None
        reused_shared = False
        if shared and shared_path and shared_path.is_file():
            try:
                same_bytes = shared_path.read_bytes() == epub_bytes
            except OSError:
                same_bytes = False
            no_conflict = (not existing_rel) or shared_rel == existing_rel
            if same_bytes or no_conflict:
                rel_path = shared_rel
                target = shared_path
                replaced = bool(existing_rel) and existing_rel != shared_rel
                write_needed = False
                reused_shared = True
        if not reused_shared:
            filename = sanitize_epub_filename(
                title, author, fallback=fallback_filename or "book.epub"
            )
            rel_path = _unique_rel_path(
                db, books_dir, filename, exclude_book_id=book["id"]
            )
            target = books_dir / rel_path
            replaced = bool(existing_rel)

    if write_needed:
        temp_path = target.with_name(f".{target.name}.part")
        try:
            temp_path.write_bytes(epub_bytes)
            os.replace(temp_path, target)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

    db.set_book_epub(book["id"], rel_path)
    if not drm_protected:
        register_shared_epub(
            db,
            rel_path,
            book=book,
            title=title,
            author=author,
            size_bytes=len(epub_bytes),
        )
    db.reconcile_watchlist_with_library()
    if not drm_protected:
        from app.services.epub_words import (
            generate_initial_word_stats_sync,
            schedule_book_word_analysis,
        )

        generate_initial_word_stats_sync(db, book["id"], epub_bytes)
        schedule_book_word_analysis(db, book["id"])
        if quality_report is not None:
            db.set_book_epub_quality(book["id"], quality_report)
        else:
            from app.services.epub_quality import analyze_epub_formatting

            db.set_book_epub_quality(
                book["id"], analyze_epub_formatting(epub_bytes).to_dict()
            )
    return {
        "book_id": book["id"],
        "rel_path": rel_path,
        "filename": target.name,
        "size_bytes": len(epub_bytes),
        "replaced": replaced,
        "unchanged": False,
        "has_drm": drm_protected,
    }


def _is_shared_epub_protected(db: Database, rel_path: str) -> bool:
    """In multi-reader mode, never unlink a shared EPUB when one reader removes it."""
    if not (rel_path or "").strip():
        return False
    return db.central_db.count_users() > 1


def delete_saved_epub(db: Database, book: dict[str, Any]) -> bool:
    """Delete a book's stored file (if any) and clear the link on the record."""
    rel_path = (book.get("epub_path") or "").strip()
    removed = False
    protected = _is_shared_epub_protected(db, rel_path)
    if rel_path and not protected:
        path = saved_epub_path(rel_path)
        if path and path.is_file():
            path.unlink()
            removed = True
        db.central_db.delete_shared_epub_by_path(rel_path)
    db.clear_book_epub(book["id"])
    return removed


def delete_library_file_for_book(
    book: dict[str, Any], db: Database | None = None
) -> None:
    """Delete a stored EPUB without touching the database (used on book delete)."""
    rel_path = (book.get("epub_path") or "").strip()
    if not rel_path:
        return
    if db is not None and _is_shared_epub_protected(db, rel_path):
        return
    path = saved_epub_path(rel_path)
    if path and path.is_file():
        path.unlink()
    if db is not None:
        db.central_db.delete_shared_epub_by_path(rel_path)
