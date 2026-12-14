"""Extract the published cover image embedded in an EPUB.

EPUBs normally ship the real front cover: either an image item marked with
``properties="cover-image"`` (EPUB 3), a ``<meta name="cover">`` pointer to a
manifest image (EPUB 2), or a guide page that embeds the image. Importing a
book already gives us that artwork, so there is no reason to leave the shelf
record blank (or ask an image generator for a fake cover).
"""

from __future__ import annotations

import io
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import unquote

from app.db import Database
from app.services.artwork import save_book_source_cover
from app.services.ebook_library import saved_epub_path

_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|gif)$", re.IGNORECASE)
_XHTML_EXT_RE = re.compile(r"\.(?:xhtml|html?)$", re.IGNORECASE)
_IMG_SRC_RE = re.compile(
    r"<(?:img|image)\b[^>]*?\b(?:src|xlink:href|href)\s*=\s*[\"']([^\"']+)[\"']",
    re.IGNORECASE,
)
MIN_COVER_BYTES = 1024


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _detect_image_mime(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    return "image/jpeg"


def _resolve_entry(names: list[str], base: str, href: str) -> str | None:
    """Resolve an OPF/XHTML href to an actual archive member (case/URL tolerant)."""
    raw = unquote((href or "").strip()).replace("\\", "/").split("#", 1)[0]
    if not raw:
        return None
    target = posixpath.normpath(posixpath.join(base, raw)).lstrip("/")
    if target in names:
        return target
    lower_map = {name.replace("\\", "/").lstrip("/").lower(): name for name in names}
    return lower_map.get(target.lower())


def _opf_path(zf: zipfile.ZipFile, names: list[str]) -> str | None:
    container = _resolve_entry(names, "", "META-INF/container.xml")
    if container:
        try:
            root = ET.fromstring(zf.read(container))
            for el in root.iter():
                if _local_name(el.tag) == "rootfile":
                    full_path = (el.attrib.get("full-path") or "").strip()
                    resolved = _resolve_entry(names, "", full_path) if full_path else None
                    if resolved:
                        return resolved
        except Exception:
            pass
    return next((name for name in names if name.lower().endswith(".opf")), None)


def _image_href_from_page(
    zf: zipfile.ZipFile, names: list[str], page_entry: str
) -> str | None:
    try:
        text = zf.read(page_entry).decode("utf-8", "ignore")
    except Exception:
        return None
    match = _IMG_SRC_RE.search(text)
    if not match:
        return None
    return _resolve_entry(names, posixpath.dirname(page_entry), match.group(1))


def _cover_href(zf: zipfile.ZipFile, names: list[str], opf_entry: str) -> str | None:
    try:
        opf = ET.fromstring(zf.read(opf_entry))
    except Exception:
        return None

    opf_dir = posixpath.dirname(opf_entry)
    manifest: dict[str, ET.Element] = {}
    cover_href = ""
    guide_href = ""

    for el in opf.iter():
        lname = _local_name(el.tag)
        if lname == "item":
            item_id = (el.attrib.get("id") or "").strip()
            if item_id:
                manifest[item_id] = el
            props = (el.attrib.get("properties") or "").split()
            if not cover_href and "cover-image" in props and el.attrib.get("href"):
                cover_href = el.attrib["href"]
        elif lname == "meta" and (el.attrib.get("name") or "").lower() == "cover":
            meta_id = (el.attrib.get("content") or "").strip()
            item = manifest.get(meta_id)
            if item is not None and item.attrib.get("href") and not cover_href:
                cover_href = item.attrib["href"]
        elif lname == "reference" and (el.attrib.get("type") or "").lower() == "cover":
            guide_href = (el.attrib.get("href") or "").strip()

    # The metadata may appear after the manifest, so re-check the id pointer.
    if not cover_href:
        for el in opf.iter():
            if _local_name(el.tag) != "meta":
                continue
            if (el.attrib.get("name") or "").lower() != "cover":
                continue
            item = manifest.get((el.attrib.get("content") or "").strip())
            if item is not None and item.attrib.get("href"):
                cover_href = item.attrib["href"]
                break

    # EPUB 2 files often only name the cover item "cover" without metadata.
    if not cover_href:
        for item in manifest.values():
            href = (item.attrib.get("href") or "").strip()
            item_id = (item.attrib.get("id") or "").lower()
            media_type = (item.attrib.get("media-type") or "").lower()
            if href and (
                "cover" in item_id or "cover" in posixpath.basename(href).lower()
            ) and (media_type.startswith("image/") or _IMAGE_EXT_RE.search(href)):
                cover_href = href
                break

    for candidate in (cover_href, guide_href):
        if not candidate:
            continue
        entry = _resolve_entry(names, opf_dir, candidate)
        if not entry:
            continue
        if _XHTML_EXT_RE.search(entry):
            image_entry = _image_href_from_page(zf, names, entry)
            if image_entry:
                return image_entry
        elif _IMAGE_EXT_RE.search(entry):
            return entry

    # Last resort: an image file whose name mentions "cover".
    candidates = [
        name
        for name in names
        if _IMAGE_EXT_RE.search(name) and "cover" in posixpath.basename(name).lower()
    ]
    if candidates:
        return max(candidates, key=lambda name: zf.getinfo(name).file_size)
    return None


def extract_cover_image(data: bytes) -> tuple[bytes, str] | None:
    """Return ``(image_bytes, mime_type)`` for the cover embedded in an EPUB."""
    if not data or not zipfile.is_zipfile(io.BytesIO(data)):
        return None
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            names = zf.namelist()
            opf_entry = _opf_path(zf, names)
            if not opf_entry:
                return None
            cover_entry = _cover_href(zf, names, opf_entry)
            if not cover_entry:
                return None
            image = zf.read(cover_entry)
    except Exception:
        return None
    if len(image) < MIN_COVER_BYTES:
        return None
    return image, _detect_image_mime(image)


def ensure_epub_cover(
    db: Database,
    book: dict,
    epub_bytes: bytes | None = None,
) -> str:
    """Save the EPUB's embedded cover for a book with no cover and point it at it.

    Returns the new local cover URL, or an empty string when the book already
    has a cover, has no readable EPUB, or the EPUB has no usable cover image.
    """
    if (book.get("cover_url") or "").strip():
        return ""

    data = epub_bytes
    if data is None:
        path = saved_epub_path((book.get("epub_path") or "").strip())
        if path is None or not path.is_file():
            return ""
        try:
            data = path.read_bytes()
        except OSError:
            return ""

    extracted = extract_cover_image(data)
    if extracted is None:
        return ""
    image, mime = extracted
    url = save_book_source_cover(int(book["id"]), image, mime)
    if not url:
        return ""
    db.update_book(int(book["id"]), {"cover_url": url})
    return url


def backfill_epub_covers(db: Database, *, limit: int = 500) -> dict[str, int]:
    """Fill missing covers from the EPUB files already linked to library books."""
    books = db.list_books(limit=5000)
    candidates = [
        book
        for book in books
        if not (book.get("cover_url") or "").strip()
        and (book.get("epub_path") or "").strip()
    ]
    checked = covered = 0
    for book in candidates[: max(1, limit)]:
        checked += 1
        if ensure_epub_cover(db, book):
            covered += 1
    return {
        "checked": checked,
        "covered": covered,
        "remaining": max(0, len(candidates) - covered),
    }
