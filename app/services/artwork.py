"""Series banner & custom book cover generation (Gemini / Nano Banana) + EPUB cover patching."""

from __future__ import annotations

import base64
import io
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.db import Database, get_effective_setting
from app.services.epub_validation import EPUB_MIMETYPE
from app.services.kindle_delivery import _sanitize_filename

DEFAULT_GEMINI_IMAGE_MODEL = "gemini-2.5-flash-image"

COVER_STYLE_PRESETS: dict[str, str] = {
    "collectors": (
        "Boutique collector's-edition hardback dust jacket: rich painterly scene illustration, "
        "elevated fine-art texture, and crisp foil-stamped serif display typography."
    ),
    "discreet": (
        "Discreet, minimalist modern romance/fiction cover: tasteful abstract, botanical, or symbolic "
        "editorial artwork with refined clean typography, zero people or shirtless figures, subtle enough to read in public."
    ),
    "romcom": (
        "Charming modern illustrated rom-com paperback style: warm, vibrant hand-illustrated gouache/vector "
        "aesthetic with playful scenic motifs and stylish contemporary display lettering."
    ),
    "dark_fantasy": (
        "Moody dark fantasy special edition cover: atmospheric shadow and jewel-tone lighting, ornate antique "
        "gold or silver filigree framing elements, and dramatic metallic serif typography."
    ),
    "bookplate": (
        "Classic vintage linen & parchment bookplate edition: fine charcoal ink engraving with muted botanical "
        "accents, warm textured paper tones, and timeless literary serif typography."
    ),
}
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
_MIME_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}
_EXT_TO_MIME = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}


class ArtworkError(RuntimeError):
    """Raised when image generation or cover patching fails."""


def series_art_dir() -> Path:
    return settings.data_dir / "series-art"


def book_covers_dir() -> Path:
    return settings.data_dir / "covers"


def series_slug(series_name: str) -> str:
    """Deterministic filesystem/URL-safe slug for a series name."""
    cleaned = (series_name or "").strip().lower()
    cleaned = re.sub(r"['’]", "", cleaned)
    cleaned = re.sub(r"[^a-z0-9]+", "-", cleaned).strip("-")
    return cleaned or "series"


def get_series_banner_path(series_name: str) -> Path | None:
    slug = series_slug(series_name)
    base = series_art_dir()
    if not base.exists():
        return None
    for ext in _IMAGE_EXTS:
        candidate = base / f"{slug}{ext}"
        if candidate.is_file():
            return candidate
    return None


def get_series_banner_url(series_name: str) -> str | None:
    path = get_series_banner_path(series_name)
    if path is None:
        return None
    slug = series_slug(series_name)
    mtime = int(path.stat().st_mtime)
    return f"/api/series-art/{slug}?v={mtime}"


def get_series_banner_file_by_slug(slug: str) -> Path | None:
    safe_slug = re.sub(r"[^a-z0-9-]+", "", (slug or "").lower())
    if not safe_slug:
        return None
    base = series_art_dir()
    if not base.exists():
        return None
    for ext in _IMAGE_EXTS:
        candidate = base / f"{safe_slug}{ext}"
        if candidate.is_file():
            return candidate
    return None


def get_book_custom_cover_path(book_id: int) -> Path | None:
    base = book_covers_dir()
    if not base.exists():
        return None
    for ext in _IMAGE_EXTS:
        candidate = base / f"{int(book_id)}{ext}"
        if candidate.is_file():
            return candidate
    return None


def get_book_custom_cover_url(book_id: int) -> str | None:
    path = get_book_custom_cover_path(book_id)
    if path is None:
        return None
    mtime = int(path.stat().st_mtime)
    return f"/api/book-covers/{int(book_id)}?v={mtime}"


def get_book_source_cover_path(book_id: int) -> Path | None:
    """Locate the real cover extracted from this book's EPUB, if any."""
    base = book_covers_dir()
    if not base.exists():
        return None
    for ext in _IMAGE_EXTS:
        candidate = base / f"{int(book_id)}-source{ext}"
        if candidate.is_file():
            return candidate
    return None


def get_book_source_cover_url(book_id: int) -> str | None:
    path = get_book_source_cover_path(book_id)
    if path is None:
        return None
    mtime = int(path.stat().st_mtime)
    return f"/api/epub-covers/{int(book_id)}?v={mtime}"


def save_book_source_cover(book_id: int, image_bytes: bytes, mime: str) -> str:
    """Persist an EPUB's embedded cover and return its local URL."""
    out_dir = book_covers_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_existing_files(out_dir, f"{int(book_id)}-source")
    ext = _MIME_TO_EXT.get((mime or "").lower(), ".jpg")
    out_path = out_dir / f"{int(book_id)}-source{ext}"
    out_path.write_bytes(image_bytes)
    return get_book_source_cover_url(int(book_id)) or ""


def _clear_existing_files(directory: Path, stem: str) -> None:
    if not directory.exists():
        return
    for ext in _IMAGE_EXTS:
        p = directory / f"{stem}{ext}"
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass


def build_series_banner_prompt(
    series_name: str,
    *,
    author: str = "",
    titles: list[str] | None = None,
    description: str = "",
    genres: list[str] | None = None,
    custom_hint: str = "",
) -> str:
    """Build a rich painterly full-bleed 16:9 banner prompt tailored to the series."""
    parts = [
        f'Generate a wide 16:9 full-bleed atmospheric banner illustration for the book series "{series_name}"'
        + (f" by {author}." if author else "."),
    ]
    if titles:
        sample = ", ".join(titles[:5])
        parts.append(f"Books in this series include: {sample}.")
    if genres:
        parts.append(f"Genres / mood: {', '.join(genres[:6])}.")
    if description:
        snippet = re.sub(r"\s+", " ", description).strip()[:320]
        parts.append(f"Story atmosphere context: {snippet}")
    if custom_hint.strip():
        parts.append(f"Reader's art direction: {custom_hint.strip()}")

    parts.append(
        "\nVisual style & composition:\n"
        "- Rich painterly collector's-edition book-endpaper illustration with distinct setting, lighting, and color mood unique to this series\n"
        "- Full-bleed edge-to-edge panoramic scene (no borders, no white margins, no frames)\n"
        "- Slightly deeper atmospheric shadow/vignette across the bottom-left so cream serif title text can sit cleanly over it\n"
        "- STRICTLY NO TEXT, NO LETTERS, NO NUMBERS, NO WORDS, NO LOGOS anywhere in the image"
    )
    return "\n".join(parts)


def build_book_cover_prompt(
    title: str,
    author: str = "",
    *,
    series_name: str = "",
    description: str = "",
    genres: list[str] | None = None,
    custom_hint: str = "",
    style_preset: str = "",
    reference_book_title: str = "",
) -> str:
    """Build a vertical 2:3 collector's-edition book cover prompt including Title & Author."""
    parts = [
        f'Design a vertical 2:3 book cover for "{title}"'
        + (f' by "{author}".' if author else "."),
    ]
    if series_name:
        parts.append(f"Part of the {series_name} series.")
    if genres:
        parts.append(f"Genres / vibe: {', '.join(genres[:6])}.")
    if description:
        snippet = re.sub(r"\s+", " ", description).strip()[:360]
        parts.append(f"Book blurb context: {snippet}")
    preset_desc = COVER_STYLE_PRESETS.get((style_preset or "").strip().lower())
    if preset_desc:
        parts.append(f"Chosen cover aesthetic: {preset_desc}")
    if reference_book_title:
        parts.append(
            f'Style reference image attached (from "{reference_book_title}"): '
            "Closely match the attached reference cover's artistic medium, color grading, layout rhythm, "
            "border/ornament language, and typography style so this cover looks like it belongs on the exact same shelf or edition set. "
            f'Do NOT copy the reference cover\'s title, author name, or exact subjects — create fresh artwork tailored to "{title}".'
        )
    if custom_hint.strip():
        parts.append(f"Reader's custom art request: {custom_hint.strip()}")

    author_line = f'and the author name "{author}" cleanly styled near the bottom' if author else "with no extra tagline text"
    default_style_line = (
        ""
        if (preset_desc or reference_book_title)
        else "- Rich painterly / illustrated boutique hardback aesthetic (like a special collector's edition) with evocative imagery related to the story\n"
    )
    parts.append(
        "\nCover design requirements:\n"
        f'- Include the exact book title "{title}" in elegant, legible display typography, {author_line}\n'
        "- Full-bleed 2:3 vertical book cover artwork (flat front cover only — no 3D mockup, no hands, no table, no spine, no barcode, no review blurbs or stickers)\n"
        f"{default_style_line}"
        "- Clean, high-contrast typography so the title and author read effortlessly even as a small Kindle thumbnail"
    )
    return "\n".join(parts)


async def generate_image_gemini(
    prompt: str,
    *,
    aspect_ratio: str = "16:9",
    api_key: str,
    model: str = DEFAULT_GEMINI_IMAGE_MODEL,
    reference_images: list[tuple[bytes, str]] | None = None,
) -> tuple[bytes, str]:
    """Generate an image via Google Gemini (Nano Banana) generateContent API."""
    if not api_key:
        raise ArtworkError(
            "Gemini API key is not configured. Add your Gemini API key in Admin Settings to generate artwork."
        )

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    parts: list[dict[str, Any]] = []
    for ref_bytes, ref_mime in reference_images or []:
        parts.append(
            {
                "inlineData": {
                    "mimeType": ref_mime or "image/jpeg",
                    "data": base64.b64encode(ref_bytes).decode("ascii"),
                }
            }
        )
    parts.append({"text": prompt})

    payload: dict[str, Any] = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "responseModalities": ["IMAGE"],
            "imageConfig": {"aspectRatio": aspect_ratio},
        },
    }

    async with httpx.AsyncClient(timeout=90.0) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)

    if resp.status_code >= 400:
        detail = ""
        try:
            err_json = resp.json()
            detail = err_json.get("error", {}).get("message", "")
        except Exception:
            detail = resp.text[:240]
        raise ArtworkError(f"Gemini image API error ({resp.status_code}): {detail or 'request failed'}")

    data = resp.json()
    for cand in data.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if inline and inline.get("data"):
                mime = inline.get("mimeType") or inline.get("mime_type") or "image/png"
                try:
                    img_bytes = base64.b64decode(inline["data"])
                except Exception as exc:
                    raise ArtworkError(f"Failed to decode generated image: {exc}") from exc
                return img_bytes, mime

    raise ArtworkError("Gemini returned no image data for this prompt.")


def _gather_series_context(db: Database, series_name: str) -> dict[str, Any]:
    target = series_name.strip().lower()
    books = [
        b
        for b in db.list_books(limit=5000)
        if (b.get("series_name") or "").strip().lower() == target
    ]
    author = ""
    titles: list[str] = []
    genres: list[str] = []
    seen_genres: set[str] = set()
    description = ""
    for b in books:
        if not author and b.get("author"):
            author = b["author"]
        if b.get("title"):
            titles.append(b["title"])
        if not description and b.get("description"):
            description = b["description"]
        for g in b.get("genres") or []:
            gl = str(g).strip()
            if gl and gl.lower() not in seen_genres:
                seen_genres.add(gl.lower())
                genres.append(gl)
    return {
        "author": author,
        "titles": titles,
        "genres": genres,
        "description": description,
        "count": len(books),
    }


async def generate_series_banner(
    db: Database,
    series_name: str,
    *,
    custom_hint: str = "",
) -> dict[str, Any]:
    """Generate and persist a full-bleed 16:9 banner for a series."""
    api_key = get_effective_setting(db, "gemini_api_key")
    ctx = _gather_series_context(db, series_name)
    prompt = build_series_banner_prompt(
        series_name,
        author=ctx["author"],
        titles=ctx["titles"],
        description=ctx["description"],
        genres=ctx["genres"],
        custom_hint=custom_hint,
    )
    img_bytes, mime = await generate_image_gemini(
        prompt,
        aspect_ratio="16:9",
        api_key=api_key,
    )
    out_dir = series_art_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = series_slug(series_name)
    _clear_existing_files(out_dir, slug)
    ext = _MIME_TO_EXT.get(mime.lower(), ".jpg")
    out_path = out_dir / f"{slug}{ext}"
    out_path.write_bytes(img_bytes)
    return {
        "series_name": series_name,
        "slug": slug,
        "banner_url": get_series_banner_url(series_name),
        "mime_type": mime,
    }


async def generate_series_banners_batch(
    db: Database,
    *,
    limit: int = 8,
) -> dict[str, Any]:
    """Generate banners for up to `limit` series that do not yet have one."""
    api_key = get_effective_setting(db, "gemini_api_key")
    if not api_key:
        raise ArtworkError(
            "Gemini API key is not configured. Add your Gemini API key in Admin Settings to generate series art."
        )

    books = db.list_books(limit=5000)
    counts: dict[str, tuple[str, int]] = {}
    for b in books:
        sn = (b.get("series_name") or "").strip()
        if not sn:
            continue
        k = sn.lower()
        prev_name, prev_cnt = counts.get(k, (sn, 0))
        counts[k] = (prev_name, prev_cnt + 1)

    ordered = sorted(counts.values(), key=lambda x: (-x[1], x[0].lower()))
    missing = [name for name, _ in ordered if get_series_banner_path(name) is None]

    generated: list[str] = []
    failed: list[dict[str, str]] = []
    for name in missing[: max(1, limit)]:
        try:
            await generate_series_banner(db, name)
            generated.append(name)
        except Exception as exc:
            failed.append({"series_name": name, "error": str(exc)})

    return {
        "generated": len(generated),
        "series": generated,
        "failed": failed,
        "remaining": max(0, len(missing) - len(generated)),
    }


# ---------- EPUB Cover Patching ----------


def _detect_media_type(data: bytes, fallback: str = "image/jpeg") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return fallback


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _find_opf_path(zf: zipfile.ZipFile) -> str | None:
    names = set(zf.namelist())
    if "META-INF/container.xml" in names:
        try:
            root = ET.fromstring(zf.read("META-INF/container.xml"))
            for elem in root.iter():
                if _local_name(elem.tag) == "rootfile":
                    full_path = elem.attrib.get("full-path")
                    if full_path and full_path in names:
                        return full_path
        except ET.ParseError:
            pass
    for name in zf.namelist():
        if name.lower().endswith(".opf"):
            return name
    return None


def patch_epub_cover(
    epub_bytes: bytes,
    cover_bytes: bytes,
    cover_media_type: str | None = None,
) -> bytes:
    """Replace or inject a cover image inside an EPUB (EPUB 2 & EPUB 3 / Kindle compatible).

    Preserves the uncompressed ``mimetype`` first entry so the output remains a
    strictly valid ``application/epub+zip`` archive.
    """
    if not epub_bytes or not cover_bytes:
        return epub_bytes

    media_type = cover_media_type or _detect_media_type(cover_bytes)
    ext = _MIME_TO_EXT.get(media_type.lower(), ".jpg")

    with zipfile.ZipFile(io.BytesIO(epub_bytes), "r") as zin:
        opf_path = _find_opf_path(zin)
        if not opf_path:
            raise ArtworkError("EPUB is missing a package (.opf) file.")

        opf_dir = posixpath.dirname(opf_path)
        opf_raw = zin.read(opf_path)

        try:
            opf_root = ET.fromstring(opf_raw)
        except ET.ParseError as exc:
            raise ArtworkError(f"EPUB OPF XML is malformed: {exc}") from exc

        # Register default OPF namespace so serialized XML stays clean for Kindle
        opf_ns = ""
        if opf_root.tag.startswith("{") and "}" in opf_root.tag:
            opf_ns = opf_root.tag[1 : opf_root.tag.index("}")]
            ET.register_namespace("", opf_ns)
        ET.register_namespace("dc", "http://purl.org/dc/elements/1.1/")
        ET.register_namespace("opf", "http://www.idpf.org/2007/opf")

        metadata_el = None
        manifest_el = None
        for child in opf_root:
            lname = _local_name(child.tag)
            if lname == "metadata":
                metadata_el = child
            elif lname == "manifest":
                manifest_el = child

        if manifest_el is None:
            raise ArtworkError("EPUB OPF has no <manifest> section.")

        # 1. Locate existing cover item (EPUB 3 properties="cover-image" or EPUB 2 <meta name="cover">)
        meta_cover_id: str | None = None
        if metadata_el is not None:
            for m in metadata_el:
                if _local_name(m.tag) == "meta" and (m.attrib.get("name") or "").lower() == "cover":
                    meta_cover_id = (m.attrib.get("content") or "").strip()
                    break

        cover_item = None
        for item in manifest_el:
            if _local_name(item.tag) != "item":
                continue
            props = (item.attrib.get("properties") or "").split()
            if "cover-image" in props:
                cover_item = item
                break
        if cover_item is None and meta_cover_id:
            for item in manifest_el:
                if _local_name(item.tag) == "item" and item.attrib.get("id") == meta_cover_id:
                    cover_item = item
                    break
        if cover_item is None:
            for item in manifest_el:
                if _local_name(item.tag) != "item":
                    continue
                item_id = (item.attrib.get("id") or "").lower()
                item_mt = (item.attrib.get("media-type") or "").lower()
                if item_mt.startswith("image/") and "cover" in item_id:
                    cover_item = item
                    break

        replace_target_path: str | None = None
        new_cover_zip_path: str

        if cover_item is not None and cover_item.attrib.get("href"):
            old_href = cover_item.attrib["href"]
            old_zip_path = posixpath.normpath(posixpath.join(opf_dir, old_href)) if opf_dir else old_href
            replace_target_path = old_zip_path
            new_cover_zip_path = old_zip_path
            cover_item.set("media-type", media_type)
            props = (cover_item.attrib.get("properties") or "").split()
            if "cover-image" not in props:
                props.append("cover-image")
                cover_item.set("properties", " ".join(props))
            cover_id = cover_item.attrib.get("id") or "foir-cover-image"
            cover_item.set("id", cover_id)
        else:
            cover_id = "foir-cover-image"
            new_href = f"foir-cover{ext}"
            new_cover_zip_path = posixpath.normpath(posixpath.join(opf_dir, new_href)) if opf_dir else new_href
            item_tag = f"{{{opf_ns}}}item" if opf_ns else "item"
            cover_item = ET.SubElement(
                manifest_el,
                item_tag,
                {
                    "id": cover_id,
                    "href": new_href,
                    "media-type": media_type,
                    "properties": "cover-image",
                },
            )

        # Ensure EPUB 2 <meta name="cover" content="..."/> exists for Kindle compatibility
        if metadata_el is not None:
            meta_el = None
            for m in metadata_el:
                if _local_name(m.tag) == "meta" and (m.attrib.get("name") or "").lower() == "cover":
                    meta_el = m
                    break
            if meta_el is not None:
                meta_el.set("content", cover_id)
            else:
                meta_tag = f"{{{opf_ns}}}meta" if opf_ns else "meta"
                ET.SubElement(metadata_el, meta_tag, {"name": "cover", "content": cover_id})

        new_opf_bytes = ET.tostring(opf_root, encoding="utf-8", xml_declaration=True)

        out_buf = io.BytesIO()
        with zipfile.ZipFile(out_buf, "w") as zout:
            # EPUB spec: mimetype MUST be first and uncompressed (ZIP_STORED)
            zout.writestr("mimetype", EPUB_MIMETYPE, compress_type=zipfile.ZIP_STORED)

            wrote_cover = False
            for info in zin.infolist():
                if info.filename == "mimetype":
                    continue
                if info.filename == opf_path:
                    zout.writestr(opf_path, new_opf_bytes, compress_type=zipfile.ZIP_DEFLATED)
                    continue
                if replace_target_path and info.filename == replace_target_path:
                    zout.writestr(new_cover_zip_path, cover_bytes, compress_type=zipfile.ZIP_DEFLATED)
                    wrote_cover = True
                    continue
                zout.writestr(info.filename, zin.read(info.filename), compress_type=info.compress_type)

            if not wrote_cover:
                zout.writestr(new_cover_zip_path, cover_bytes, compress_type=zipfile.ZIP_DEFLATED)

        return out_buf.getvalue()


def patch_saved_local_epubs(
    title: str,
    author: str,
    cover_bytes: bytes,
    cover_media_type: str | None = None,
) -> int:
    """Patch any locally saved EPUB in settings.books_dir matching this book."""
    books_dir = settings.books_dir
    if not books_dir.exists():
        return 0

    expected_name = _sanitize_filename(title, author).lower()
    norm_title = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    patched = 0

    for epub_path in books_dir.glob("*.epub"):
        fname = epub_path.name.lower()
        norm_fname = re.sub(r"[^a-z0-9]+", "", epub_path.stem.lower())
        if fname != expected_name and not (norm_title and len(norm_title) >= 5 and norm_title in norm_fname):
            continue
        try:
            updated = patch_epub_cover(
                epub_path.read_bytes(),
                cover_bytes,
                cover_media_type=cover_media_type,
            )
            epub_path.write_bytes(updated)
            patched += 1
        except Exception:
            continue

    return patched


def maybe_patch_epub_for_book(
    db: Database,
    epub_bytes: bytes,
    *,
    book_id: int | None = None,
    title: str = "",
    author: str = "",
) -> tuple[bytes, bool]:
    """If the matching library book has a custom generated cover, embed it into epub_bytes."""
    book: dict[str, Any] | None = None
    if book_id is not None:
        book = db.get_book(book_id)
    if book is None and title.strip():
        book = db.find_book_by_title_author(title, author)
    if book is None:
        return epub_bytes, False

    cover_path = get_book_custom_cover_path(book["id"])
    if cover_path is None:
        return epub_bytes, False

    try:
        cover_bytes = cover_path.read_bytes()
        mime = _EXT_TO_MIME.get(cover_path.suffix.lower()) or _detect_media_type(cover_bytes)
        patched = patch_epub_cover(epub_bytes, cover_bytes, cover_media_type=mime)
        return patched, True
    except Exception:
        return epub_bytes, False


async def _load_reference_cover_image(
    db: Database,
    ref_book_id: int,
) -> tuple[bytes, str, dict[str, Any]]:
    """Load the cover image bytes of another library book to use as a style reference."""
    ref_book = db.get_book(ref_book_id)
    if not ref_book:
        raise ArtworkError("Reference book not found.")

    local_path = get_book_custom_cover_path(ref_book_id) or get_book_source_cover_path(
        ref_book_id
    )
    if local_path is not None:
        raw = local_path.read_bytes()
        mime = _EXT_TO_MIME.get(local_path.suffix.lower()) or _detect_media_type(raw)
        return raw, mime, ref_book

    cover_url = (ref_book.get("cover_url") or "").strip()
    if not cover_url or not cover_url.startswith(("http://", "https://")):
        raise ArtworkError(f'"{ref_book["title"]}" does not have a cover image to copy style from.')

    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
            resp = await client.get(cover_url)
    except Exception as exc:
        raise ArtworkError(f"Could not download reference cover: {exc}") from exc

    if resp.status_code >= 400 or not resp.content:
        raise ArtworkError(f"Could not fetch reference cover (HTTP {resp.status_code}).")

    ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    mime = ct if ct.startswith("image/") else _detect_media_type(resp.content)
    return resp.content, mime, ref_book


async def generate_book_cover(
    db: Database,
    book_id: int,
    *,
    custom_hint: str = "",
    style_preset: str = "",
    style_from_book_id: int | None = None,
) -> dict[str, Any]:
    """Generate a custom 2:3 book cover with Title & Author, save it, and patch local EPUBs."""
    book = db.get_book(book_id)
    if not book:
        raise ArtworkError("Book not found.")

    api_key = get_effective_setting(db, "gemini_api_key")

    reference_images: list[tuple[bytes, str]] = []
    reference_book_title = ""
    if style_from_book_id is not None:
        ref_bytes, ref_mime, ref_book = await _load_reference_cover_image(db, style_from_book_id)
        reference_images.append((ref_bytes, ref_mime))
        reference_book_title = ref_book.get("title") or ""

    prompt = build_book_cover_prompt(
        book["title"],
        book.get("author", ""),
        series_name=book.get("series_name") or "",
        description=book.get("description") or "",
        genres=book.get("genres") or [],
        custom_hint=custom_hint,
        style_preset=style_preset,
        reference_book_title=reference_book_title,
    )
    img_bytes, mime = await generate_image_gemini(
        prompt,
        aspect_ratio="2:3",
        api_key=api_key,
        reference_images=reference_images or None,
    )

    out_dir = book_covers_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    _clear_existing_files(out_dir, str(book_id))
    ext = _MIME_TO_EXT.get(mime.lower(), ".jpg")
    out_path = out_dir / f"{book_id}{ext}"
    out_path.write_bytes(img_bytes)

    # Preserve original cover URL on first custom generation so she can revert anytime
    current_cover = book.get("cover_url") or ""
    original_cover = book.get("original_cover_url") or ""
    if not original_cover and current_cover and not current_cover.startswith("/api/book-covers/"):
        original_cover = current_cover

    new_url = get_book_custom_cover_url(book_id) or ""
    updated_book = db.update_book(
        book_id,
        {
            "cover_url": new_url,
            "original_cover_url": original_cover,
        },
    )

    patched_epubs = patch_saved_local_epubs(
        book["title"],
        book.get("author", ""),
        img_bytes,
        cover_media_type=mime,
    )
    return {
        "book": updated_book,
        "cover_url": new_url,
        "patched_epubs": patched_epubs,
    }


def revert_book_cover(db: Database, book_id: int) -> dict[str, Any]:
    """Remove custom cover and restore the book's original cover URL."""
    book = db.get_book(book_id)
    if not book:
        raise ArtworkError("Book not found.")

    _clear_existing_files(book_covers_dir(), str(book_id))
    restored_url = book.get("original_cover_url") or ""
    updated_book = db.update_book(
        book_id,
        {
            "cover_url": restored_url,
            "original_cover_url": "",
        },
    )
    return {
        "book": updated_book,
        "cover_url": restored_url,
    }
