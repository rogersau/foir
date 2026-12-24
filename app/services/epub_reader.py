"""Offline-ready in-browser EPUB reader package parser and sanitizer.

Parses DRM-free EPUB 2 & EPUB 3 archives into a clean, self-contained chapter
structure safe to render inside the FOIR PWA and store in IndexedDB for full
offline reading:

- Resolves OPF manifest + reading spine order + NCX / EPUB 3 NAV table of contents.
- Strictly sanitizes XHTML chapters (strips ``<script>``, ``<style>``, ``<iframe>``,
  ``<object>``, ``<embed>``, ``<form>``, inline event handlers, and ``javascript:``
  URLs) while preserving literary typography (paragraphs, headings, italics, bold,
  blockquotes, lists, dividers, and figures).
- Inlines referenced raster images (PNG/JPEG/WebP/GIF) as safe ``data:`` URIs up
  to a generous per-book cap so cached books render completely offline.
- Annotates block elements with stable ``data-p="N"`` paragraph anchors so reading
  progress and highlights restore accurately across screen sizes and font changes.
"""

from __future__ import annotations

import base64
import hashlib
from html import escape as html_escape
from html.parser import HTMLParser
import io
import posixpath
import re
from typing import Any
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zipfile

from app.db import Database
from app.services.epub_validation import has_adobe_drm

_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"

_ALLOWED_TAGS: frozenset[str] = frozenset(
    {
        "p",
        "div",
        "section",
        "article",
        "header",
        "footer",
        "aside",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "pre",
        "code",
        "ul",
        "ol",
        "li",
        "dl",
        "dt",
        "dd",
        "em",
        "i",
        "strong",
        "b",
        "u",
        "s",
        "small",
        "sup",
        "sub",
        "span",
        "br",
        "hr",
        "figure",
        "figcaption",
        "img",
        "a",
        "table",
        "thead",
        "tbody",
        "tr",
        "th",
        "td",
        "caption",
        "cite",
        "q",
        "abbr",
    }
)

_VOID_TAGS: frozenset[str] = frozenset({"br", "hr", "img"})
_STRIP_WITH_CONTENT_TAGS: frozenset[str] = frozenset(
    {"head", "script", "style", "noscript", "iframe", "object", "embed", "form", "input", "button", "select", "textarea", "audio", "video", "canvas"}
)
_BLOCK_ANCHOR_TAGS: frozenset[str] = frozenset(
    {"p", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "li", "figcaption"}
)

_IMAGE_MIME_BY_EXT: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
}

MAX_INLINE_IMAGE_BYTES = 750_000
MAX_TOTAL_INLINE_IMAGES_BYTES = 6_000_000
WORDS_PER_MINUTE = 240

_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_SAFE_ID_RE = re.compile(r"^[A-Za-z0-9_:\-.]{1,120}$")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _detect_raster_mime(data: bytes, filename: str = "") -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    ext = posixpath.splitext(filename.lower())[1]
    return _IMAGE_MIME_BY_EXT.get(ext, "")


class _ChapterSanitizer(HTMLParser):
    """Strict allowlist XHTML sanitizer that indexes readable blocks with data-p."""

    def __init__(
        self,
        *,
        resolve_image: Any,
        chapter_href: str,
        chapter_href_to_index: dict[str, int],
    ) -> None:
        super().__init__(convert_charrefs=False)
        self._resolve_image = resolve_image
        self._chapter_href = chapter_href
        self._chapter_href_to_index = chapter_href_to_index
        self._skip_depth = 0
        self._in_body = False
        self._saw_body = False
        self._open_tags: list[str] = []
        self._out: list[str] = []
        self._plain_parts: list[str] = []
        self._first_heading_parts: list[str] = []
        self._capturing_heading = False
        self._heading_done = False
        self._para_index = 0

    def _active(self) -> bool:
        if self._skip_depth > 0:
            return False
        return self._in_body or not self._saw_body

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t == "body":
            self._saw_body = True
            self._in_body = True
            return
        if t in _STRIP_WITH_CONTENT_TAGS:
            self._skip_depth += 1
            return
        if not self._active():
            return
        # Convert SVG <image xlink:href="..."> to standard <img> if possible.
        if t == "image":
            t = "img"
        if t not in _ALLOWED_TAGS:
            return

        attr_map: dict[str, str] = {}
        for k, v in attrs:
            if not k:
                continue
            kl = k.lower()
            if kl.startswith("on"):
                continue
            attr_map[kl] = v or ""

        safe_attrs: list[str] = []
        raw_id = attr_map.get("id", "").strip()
        if raw_id and _SAFE_ID_RE.match(raw_id):
            safe_attrs.append(f'id="{html_escape(raw_id, quote=True)}"')

        if t in _BLOCK_ANCHOR_TAGS:
            safe_attrs.append(f'data-p="{self._para_index}"')
            self._para_index += 1

        if t in ("h1", "h2", "h3") and not self._heading_done:
            self._capturing_heading = True

        if t == "img":
            src = (
                attr_map.get("src")
                or attr_map.get("xlink:href")
                or attr_map.get("href")
                or ""
            ).strip()
            data_uri = self._resolve_image(self._chapter_href, src) if src else ""
            if not data_uri:
                return
            safe_attrs.append(f'src="{data_uri}"')
            alt = attr_map.get("alt", "").strip()
            safe_attrs.append(f'alt="{html_escape(alt, quote=True)}"')
            safe_attrs.append('loading="lazy"')
        elif t == "a":
            href = attr_map.get("href", "").strip()
            if href and not href.lower().startswith(("javascript:", "vbscript:", "data:")):
                if href.startswith("#"):
                    safe_attrs.append(f'href="{html_escape(href, quote=True)}"')
                elif href.lower().startswith(("http://", "https://")):
                    safe_attrs.append(f'href="{html_escape(href, quote=True)}"')
                    safe_attrs.append('target="_blank"')
                    safe_attrs.append('rel="noopener noreferrer"')
                else:
                    # Internal chapter link -> annotate with data-chapter-index when resolvable
                    base_dir = posixpath.dirname(self._chapter_href)
                    path_part, _, frag = href.partition("#")
                    clean_path = unquote(path_part).replace("\\", "/")
                    resolved = (
                        posixpath.normpath(posixpath.join(base_dir, clean_path)).lstrip("/")
                        if clean_path
                        else self._chapter_href
                    )
                    target_idx = self._chapter_href_to_index.get(resolved.lower())
                    if target_idx is not None:
                        safe_attrs.append(f'data-chapter-index="{target_idx}"')
                        if frag and _SAFE_ID_RE.match(frag):
                            safe_attrs.append(f'href="#{html_escape(frag, quote=True)}"')
                        else:
                            safe_attrs.append('href="#"')
        elif t in ("td", "th"):
            for span_attr in ("colspan", "rowspan"):
                val = attr_map.get(span_attr, "").strip()
                if val.isdigit():
                    safe_attrs.append(f'{span_attr}="{val}"')

        attr_str = (" " + " ".join(safe_attrs)) if safe_attrs else ""
        if t in _VOID_TAGS:
            self._out.append(f"<{t}{attr_str} />")
        else:
            self._out.append(f"<{t}{attr_str}>")
            self._open_tags.append(t)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t == "body":
            self._in_body = False
            return
        if t in _STRIP_WITH_CONTENT_TAGS:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if not self._active():
            return
        if t in ("h1", "h2", "h3") and self._capturing_heading:
            self._capturing_heading = False
            if "".join(self._first_heading_parts).strip():
                self._heading_done = True
        if t in _VOID_TAGS or t not in _ALLOWED_TAGS:
            return
        if t in self._open_tags:
            while self._open_tags:
                popped = self._open_tags.pop()
                self._out.append(f"</{popped}>")
                if popped == t:
                    break
        if t in _BLOCK_ANCHOR_TAGS or t in ("div", "section", "tr"):
            self._plain_parts.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._active() or not data:
            return
        self._out.append(html_escape(data, quote=False))
        self._plain_parts.append(data)
        if self._capturing_heading:
            self._first_heading_parts.append(data)

    def handle_entityref(self, name: str) -> None:
        if not self._active():
            return
        self._out.append(f"&{name};")
        if name == "nbsp":
            self._plain_parts.append(" ")
            if self._capturing_heading:
                self._first_heading_parts.append(" ")

    def handle_charref(self, name: str) -> None:
        if not self._active():
            return
        self._out.append(f"&#{name};")
        try:
            code = int(name[1:], 16) if name.lower().startswith("x") else int(name)
            ch = chr(code)
            self._plain_parts.append(ch)
            if self._capturing_heading:
                self._first_heading_parts.append(ch)
        except Exception:
            pass

    def finalize(self) -> tuple[str, str, str, int]:
        while self._open_tags:
            popped = self._open_tags.pop()
            self._out.append(f"</{popped}>")
        html = "".join(self._out).strip()
        plain = " ".join("".join(self._plain_parts).split()).strip()
        heading = " ".join("".join(self._first_heading_parts).split()).strip()
        return html, plain, heading, self._para_index


def _extract_toc_titles(
    zf: zipfile.ZipFile,
    resolve_entry: Any,
    opf_dir: str,
    manifest: dict[str, tuple[str, str, str]],
    spine_toc_id: str,
) -> dict[str, str]:
    """Return ``{lower_archive_path: chapter_title}`` from EPUB 3 nav or EPUB 2 NCX."""
    titles: dict[str, str] = {}

    # 1. EPUB 3 nav document (item with properties containing "nav")
    nav_entry = None
    for _item_id, (actual, _mt, props) in manifest.items():
        if "nav" in props.split():
            nav_entry = actual
            break
    if nav_entry:
        try:
            nav_root = ET.fromstring(zf.read(nav_entry))
            nav_dir = posixpath.dirname(nav_entry)
            for nav_el in nav_root.iter():
                if _local_name(nav_el.tag) != "nav":
                    continue
                for a_el in nav_el.iter():
                    if _local_name(a_el.tag) != "a":
                        continue
                    href = (a_el.attrib.get("href") or "").strip()
                    label = " ".join("".join(a_el.itertext()).split()).strip()
                    if not href or not label:
                        continue
                    clean_href = unquote(href.split("#", 1)[0]).replace("\\", "/")
                    rel = (
                        posixpath.normpath(posixpath.join(nav_dir, clean_href))
                        if nav_dir
                        else posixpath.normpath(clean_href)
                    )
                    actual = resolve_entry(rel)
                    if actual:
                        titles.setdefault(actual.lower(), label)
        except Exception:
            pass

    # 2. EPUB 2 NCX table of contents
    ncx_entry = None
    if spine_toc_id and spine_toc_id in manifest:
        ncx_entry = manifest[spine_toc_id][0]
    if not ncx_entry:
        for _item_id, (actual, mt, _props) in manifest.items():
            if "dtbncx" in mt or actual.lower().endswith(".ncx"):
                ncx_entry = actual
                break
    if ncx_entry:
        try:
            ncx_root = ET.fromstring(zf.read(ncx_entry))
            ncx_dir = posixpath.dirname(ncx_entry)
            for point in ncx_root.iter():
                if _local_name(point.tag) != "navPoint":
                    continue
                label = ""
                src = ""
                for child in point:
                    lname = _local_name(child.tag)
                    if lname == "navLabel":
                        label = " ".join("".join(child.itertext()).split()).strip()
                    elif lname == "content":
                        src = (child.attrib.get("src") or "").strip()
                if not label or not src:
                    continue
                clean_src = unquote(src.split("#", 1)[0]).replace("\\", "/")
                rel = (
                    posixpath.normpath(posixpath.join(ncx_dir, clean_src))
                    if ncx_dir
                    else posixpath.normpath(clean_src)
                )
                actual = resolve_entry(rel)
                if actual:
                    titles.setdefault(actual.lower(), label)
        except Exception:
            pass

    return titles


def parse_epub_for_reader(
    data: bytes,
    *,
    fallback_title: str = "",
    fallback_author: str = "",
) -> dict[str, Any]:
    """Parse an EPUB into sanitized chapters, TOC, word counts, and reading estimates."""
    if not data or not zipfile.is_zipfile(io.BytesIO(data)):
        raise ValueError("File is not a valid EPUB archive.")
    if has_adobe_drm(data):
        raise ValueError(
            "This EPUB is protected by Adobe DRM and cannot be opened in the built-in "
            "browser reader. Download the file to read it on an e-reader or app "
            "authorized with your ByteBooks / Adobe ID."
        )

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        names = zf.namelist()
        name_set = set(names)
        lower_map = {n.replace("\\", "/").lstrip("/").lower(): n for n in names}

        def resolve_entry(target: str) -> str | None:
            if not target:
                return None
            if target in name_set:
                return target
            norm = target.replace("\\", "/").lstrip("/")
            if norm in name_set:
                return norm
            return lower_map.get(norm.lower())

        dc_title = ""
        dc_creator = ""
        dc_language = ""
        manifest: dict[str, tuple[str, str, str]] = {}
        spine_entries: list[str] = []
        spine_toc_id = ""
        opf_dir = ""

        container_entry = resolve_entry("META-INF/container.xml")
        opf_entry = None
        if container_entry:
            try:
                container = ET.fromstring(zf.read(container_entry))
                rootfile = container.find(f".//{_CONTAINER_NS}rootfile")
                if rootfile is None:
                    for el in container.iter():
                        if _local_name(el.tag) == "rootfile":
                            rootfile = el
                            break
                if rootfile is not None:
                    opf_raw = (rootfile.attrib.get("full-path") or "").strip()
                    opf_entry = resolve_entry(opf_raw)
            except Exception:
                opf_entry = None

        if not opf_entry:
            opf_entry = next((n for n in names if n.lower().endswith(".opf")), None)

        if opf_entry:
            try:
                opf = ET.fromstring(zf.read(opf_entry))
                opf_dir = posixpath.dirname(opf_entry)
                for el in opf.iter():
                    lname = _local_name(el.tag)
                    if lname == "title" and not dc_title:
                        dc_title = (el.text or "").strip()
                    elif lname == "creator" and not dc_creator:
                        dc_creator = (el.text or "").strip()
                    elif lname == "language" and not dc_language:
                        dc_language = (el.text or "").strip()
                    elif lname == "item":
                        item_id = (el.attrib.get("id") or "").strip()
                        href = (el.attrib.get("href") or "").strip()
                        mt = (el.attrib.get("media-type") or "").strip().lower()
                        props = (el.attrib.get("properties") or "").strip().lower()
                        if item_id and href:
                            clean_href = unquote(href.split("#", 1)[0]).replace("\\", "/")
                            rel = (
                                posixpath.normpath(posixpath.join(opf_dir, clean_href))
                                if opf_dir
                                else posixpath.normpath(clean_href)
                            )
                            actual = resolve_entry(rel)
                            if actual:
                                manifest[item_id] = (actual, mt, props)
                    elif lname == "spine":
                        spine_toc_id = (el.attrib.get("toc") or "").strip()

                for el in opf.iter():
                    if _local_name(el.tag) == "itemref":
                        idref = (el.attrib.get("idref") or "").strip()
                        if idref in manifest:
                            actual, mt, _props = manifest[idref]
                            if "html" in mt or actual.lower().endswith(
                                (".xhtml", ".html", ".htm")
                            ):
                                if actual not in spine_entries:
                                    spine_entries.append(actual)
            except Exception:
                spine_entries = []

        if not spine_entries:
            spine_entries = sorted(
                n
                for n in names
                if n.lower().endswith((".xhtml", ".html", ".htm"))
            )

        if not spine_entries:
            raise ValueError("EPUB contains no readable XHTML chapters.")

        toc_titles = _extract_toc_titles(zf, resolve_entry, opf_dir, manifest, spine_toc_id)

        image_cache: dict[str, str] = {}
        inline_image_bytes_used = 0

        def resolve_image(chapter_href: str, src: str) -> str:
            nonlocal inline_image_bytes_used
            if not src or src.lower().startswith(("http://", "https://", "javascript:", "data:")):
                return ""
            base_dir = posixpath.dirname(chapter_href)
            clean_src = unquote(src.split("#", 1)[0]).replace("\\", "/")
            rel = (
                posixpath.normpath(posixpath.join(base_dir, clean_src))
                if base_dir
                else posixpath.normpath(clean_src)
            )
            actual = resolve_entry(rel)
            if not actual:
                return ""
            if actual in image_cache:
                return image_cache[actual]
            try:
                info = zf.getinfo(actual)
                if info.file_size <= 0 or info.file_size > MAX_INLINE_IMAGE_BYTES:
                    image_cache[actual] = ""
                    return ""
                if inline_image_bytes_used + info.file_size > MAX_TOTAL_INLINE_IMAGES_BYTES:
                    image_cache[actual] = ""
                    return ""
                raw_img = zf.read(actual)
            except Exception:
                image_cache[actual] = ""
                return ""
            mime = _detect_raster_mime(raw_img, actual)
            if not mime:
                image_cache[actual] = ""
                return ""
            inline_image_bytes_used += len(raw_img)
            b64 = base64.b64encode(raw_img).decode("ascii")
            uri = f"data:{mime};base64,{b64}"
            image_cache[actual] = uri
            return uri

        # First pass: map spine paths so cross-chapter links resolve cleanly.
        raw_chapter_map = {
            entry.replace("\\", "/").lstrip("/").lower(): idx
            for idx, entry in enumerate(spine_entries)
        }

        chapters: list[dict[str, Any]] = []
        for entry in spine_entries:
            try:
                raw_html = zf.read(entry).decode("utf-8", errors="replace")
            except Exception:
                continue
            sanitizer = _ChapterSanitizer(
                resolve_image=resolve_image,
                chapter_href=entry,
                chapter_href_to_index=raw_chapter_map,
            )
            try:
                sanitizer.feed(raw_html)
                sanitizer.close()
            except Exception:
                pass
            html, plain, heading, para_count = sanitizer.finalize()
            if not html and not plain:
                continue
            word_count = len(_WORD_RE.findall(plain))
            key = entry.replace("\\", "/").lstrip("/").lower()
            title = (
                toc_titles.get(key)
                or (heading[:120] if heading else "")
                or f"Section {len(chapters) + 1}"
            )
            chapters.append(
                {
                    "index": len(chapters),
                    "href": entry,
                    "title": title,
                    "html": html,
                    "word_count": word_count,
                    "paragraph_count": para_count,
                    "est_minutes": max(1, round(word_count / WORDS_PER_MINUTE)) if word_count > 0 else 1,
                    "start_pct": 0.0,
                    "end_pct": 0.0,
                }
            )

    if not chapters:
        raise ValueError("EPUB chapters contained no readable text or images.")

    total_words = sum(ch["word_count"] for ch in chapters)
    denom = max(1, total_words)
    running = 0
    for idx, ch in enumerate(chapters):
        start_pct = (running / denom) * 100.0 if total_words > 0 else (idx / len(chapters)) * 100.0
        running += ch["word_count"]
        end_pct = (
            (running / denom) * 100.0
            if total_words > 0
            else ((idx + 1) / len(chapters)) * 100.0
        )
        ch["start_pct"] = round(start_pct, 2)
        ch["end_pct"] = round(end_pct, 2)

    toc = [
        {
            "index": ch["index"],
            "href": ch["href"],
            "title": ch["title"],
            "word_count": ch["word_count"],
            "est_minutes": ch["est_minutes"],
            "start_pct": ch["start_pct"],
        }
        for ch in chapters
    ]

    return {
        "title": dc_title or fallback_title or "Untitled",
        "author": dc_creator or fallback_author or "",
        "language": dc_language,
        "total_words": total_words,
        "total_chapters": len(chapters),
        "est_total_minutes": max(1, round(total_words / WORDS_PER_MINUTE)) if total_words > 0 else 1,
        "toc": toc,
        "chapters": chapters,
    }


def sync_highlight_to_clippings(
    db: Database,
    *,
    book_title: str,
    book_author: str,
    quote: str,
    chapter_title: str = "",
) -> bool:
    """Mirror an in-app EPUB reader highlight into clippings so it appears everywhere."""
    clean_quote = " ".join((quote or "").split()).strip()
    if not clean_quote:
        return False
    digest = hashlib.sha256(
        f"reader::{book_title.strip().lower()}::{clean_quote.lower()}".encode("utf-8")
    ).hexdigest()
    meta = f"FOIR Reader · {chapter_title}" if chapter_title else "FOIR Reader highlight"
    return db.upsert_clipping(
        dedup_hash=digest,
        book_title=book_title,
        book_author=book_author,
        quote=clean_quote,
        metadata_line=meta,
    )
