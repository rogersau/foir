"""Deterministic EPUB prose formatting analyzer and safe reflow repairer.

Catches common formatting defects from PDF-to-EPUB conversions, bad OCR rips,
and corrupted text encodings — without any external dependencies or LLM calls:

1. Mid-sentence paragraph breaks (a prose paragraph ends without terminal
   punctuation and the next paragraph begins with a lowercase letter),
2. Broken PDF word-wrap hyphenation across paragraph boundaries,
3. Stray PDF page numbers or repeated running headers/footers injected mid-text,
4. Encoding mojibake and Unicode replacement characters,
5. Wall-of-text paragraphs or ``<br>``-only chapters lacking paragraph markup,
6. Justified-PDF multiple-space artifacts inside prose (excluding standard
   double-spaces after sentence punctuation),
7. Image-only / scanned-PDF EPUBs with almost no extractable prose.

Also provides a conservative, span-based XHTML repair pass that rejoins
obvious mid-sentence paragraph splits, removes stray mid-prose page numbers,
and collapses mid-sentence PDF double-spacing while preserving the EPUB
container structure and inline formatting tags (``<i>``, ``<em>``, ``<span>``).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from html import unescape
import io
import posixpath
import re
from typing import Any
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zipfile

from app.db import Database, get_effective_setting
from app.services.epub_validation import EPUB_MIMETYPE, validate_epub

_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"

VALID_FORMATTING_MODES: frozenset[str] = frozenset({"prefer_clean", "strict", "off"})

# Front/back matter tokens skipped when evaluating narrative prose quality.
_SKIP_DOC_TOKENS = (
    "toc",
    "nav",
    "cover",
    "copyright",
    "colophon",
    "titlepage",
    "title-page",
    "title_page",
    "halftitle",
    "half-title",
    "acknowledg",
    "dedication",
    "about-author",
    "about_author",
    "abouttheauthor",
    "also-by",
    "also_by",
    "alsoby",
    "excerpt",
    "teaser",
    "newsletter",
    "backmatter",
    "frontmatter",
    "imprint",
    "legal",
    "index",
    "glossary",
    "bibliography",
)

# Non-prose containers stripped before leaf-block extraction.
_SKIP_CONTAINER_RE = re.compile(
    r"<(?P<tag>head|script|style|noscript|svg|table|blockquote|pre|code)\b[^>]*>.*?</(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
# Linear-time tag scanner for leaf block elements (zero backtracking).
_ANALYZE_TAG_RE = re.compile(
    r"<(?P<close>/?)(?P<tag>p|div|li|h[1-6])(?P<attrs>(?:\s+[^>]*)?)(?P<self>/?)>",
    re.IGNORECASE,
)
_REPAIR_TAG_RE = re.compile(
    r"<(?P<close>/?)(?P<tag>p|div)(?P<attrs>(?:\s+[^>]*)?)(?P<self>/?)>",
    re.IGNORECASE,
)
_BR_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_TAG_STRIP_RE = re.compile(r"<[^>]+>")
_HTML_TOKEN_RE = re.compile(r"(<[^>]+>|[^<]+)")
_CLASS_ATTR_RE = re.compile(r"""\bclass\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_ID_ATTR_RE = re.compile(r"""\bid\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)

# Terminal punctuation that legitimately ends a paragraph or dialogue line.
_TERMINAL_PUNCT_RE = re.compile(
    r'(?:[.!?…:;—–]|--|—)["”’\'\)\]\»\›\u201d\u2019]*$'
)
# Paragraph ending in a broken PDF hyphenated word fragment (not em-dash/--).
_BROKEN_HYPHEN_END_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ]{2,}-$")
# Paragraph ending in a word character, comma, or apostrophe (mid-sentence).
_MID_SENTENCE_END_RE = re.compile(r"[A-Za-zÀ-ÖØ-öø-ÿ0-9,'’]$")
# Next paragraph beginning with a lowercase letter.
_LOWERCASE_START_RE = re.compile(r"^[a-zà-öø-ÿ]")
# Starts with a bullet, list marker, or numbered step.
_LIST_PREFIX_RE = re.compile(
    r"^(?:[•▪◦●○■□▸▹►◆◇★☆✦✧\-–—*]|\(?[0-9]{1,3}[.)]|[a-zA-Z][.)])\s+"
)
# Boilerplate / marketing / legal / URL lines that should not count as prose breaks.
_NON_PROSE_RE = re.compile(
    r"(?:https?://|www\.|@|isbn[\s:-]*\d|copyright|all rights reserved|"
    r"sign up for|newsletter|first published|published by|printed in|"
    r"from the (?:texts?|text messages?|skype|email|chat|dm|messages?) of)",
    re.IGNORECASE,
)
# Standalone page numbers injected from PDF footers/headers.
_STRAY_PAGE_NUM_RE = re.compile(
    r"^(?:(?:page|p\.?|pg\.?)\s*)?[—–\-|\s]*\d{1,4}(?:\s*(?:/|of)\s*\d{1,4})?[—–\-|\s]*$",
    re.IGNORECASE,
)
# Running header/footer containing a page number alongside text (e.g. "Author Name 42" or "42 | Title").
_NUMBERED_HEADER_RE = re.compile(
    r"^(?:\d{1,4}\s*[|\-–—·•]?\s+[A-Za-z][^\n]{2,50}|[A-Za-z][^\n]{2,50}\s+[|\-–—·•]?\s*\d{1,4})$"
)
# Common scene-break / ornamental dividers (never running headers).
_ORNAMENT_RE = re.compile(r"^[\s*•·.~—–\-_=~#✦✧❖❦❧§†‡xX0-9ivxlcdmIVXLCDM]+$")
# Chapter-heading patterns (never running headers).
_CHAPTER_HEADING_RE = re.compile(
    r"^(?:chapter|prologue|epilogue|part|book|act|section|interlude|one|two|three|"
    r"four|five|six|seven|eight|nine|ten)\b",
    re.IGNORECASE,
)
# Classic UTF-8-as-Windows-1252 / Latin-1 mojibake patterns + replacement char.
_MOJIBAKE_RE = re.compile(
    r"\ufffd|â€[™œ\x9d\x9c\x98\x99\x94\x93¦¢]|Ã[©¨ª«¡¢£¤¥¦§±³¶º¼½¾¿]|Â(?:\s|[\u00a0.,;:!?])"
)
# Internal sentence boundary (distinguishes narrative prose from short poetry lines).
_INTERNAL_SENTENCE_RE = re.compile(r"[.!?][\"”’']?\s+[A-Z“\"‘']")
# Justified-PDF multiple ASCII space runs between mid-sentence words (NOT after . ! ?).
_MID_SENTENCE_DOUBLE_SPACE_RE = re.compile(
    r"[A-Za-zÀ-ÖØ-öø-ÿ,;:]{1} {2,}[A-Za-zÀ-ÖØ-öø-ÿ]"
)
# Image file extensions for image-only scanned-EPUB detection.
_IMAGE_EXT_RE = re.compile(r"\.(?:jpe?g|png|webp|gif|bmp|tiff?)$", re.IGNORECASE)
# Word tokenizer for prose word counts.
_WORD_RE = re.compile(r"[^\W\d_]+", re.UNICODE)


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def effective_epub_formatting_mode(db: Database | None) -> str:
    """Return the configured formatting validation mode: prefer_clean | strict | off."""
    if db is None:
        return "prefer_clean"
    raw = str(get_effective_setting(db, "epub_formatting_check") or "").strip().lower()
    if raw in VALID_FORMATTING_MODES:
        return raw
    return "prefer_clean"


@dataclass(frozen=True)
class EpubQualitySample:
    before: str
    after: str
    kind: str = "mid_sentence_break"

    def to_dict(self) -> dict[str, str]:
        return {"before": self.before, "after": self.after, "kind": self.kind}


@dataclass(frozen=True)
class EpubQualityReport:
    status: str  # "ok" | "warning" | "poor"
    score: int  # 0..100 (higher is cleaner)
    total_words: int = 0
    paragraph_count: int = 0
    paragraph_pairs: int = 0
    mid_sentence_breaks: int = 0
    mid_sentence_break_rate: float = 0.0
    broken_hyphens: int = 0
    stray_page_numbers: int = 0
    running_headers: int = 0
    mojibake_count: int = 0
    wall_of_text_count: int = 0
    br_wall_chapters: int = 0
    double_space_rate: float = 0.0
    image_only: bool = False
    repairable: bool = False
    issues: list[str] = field(default_factory=list)
    samples: list[EpubQualitySample] = field(default_factory=list)
    checked_at: str = field(default_factory=_now_iso)

    @property
    def is_clean(self) -> bool:
        return self.status == "ok"

    @property
    def is_unreadable(self) -> bool:
        return self.image_only

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "score": self.score,
            "total_words": self.total_words,
            "paragraph_count": self.paragraph_count,
            "paragraph_pairs": self.paragraph_pairs,
            "mid_sentence_breaks": self.mid_sentence_breaks,
            "mid_sentence_break_rate": round(self.mid_sentence_break_rate, 4),
            "broken_hyphens": self.broken_hyphens,
            "stray_page_numbers": self.stray_page_numbers,
            "running_headers": self.running_headers,
            "mojibake_count": self.mojibake_count,
            "wall_of_text_count": self.wall_of_text_count,
            "br_wall_chapters": self.br_wall_chapters,
            "double_space_rate": round(self.double_space_rate, 4),
            "image_only": self.image_only,
            "repairable": self.repairable,
            "issues": list(self.issues),
            "samples": [s.to_dict() for s in self.samples],
            "checked_at": self.checked_at,
        }


@dataclass(frozen=True)
class EpubRepairResult:
    repaired: bool
    merged_paragraphs: int = 0
    rejoined_hyphens: int = 0
    removed_page_numbers: int = 0
    collapsed_double_spaces: int = 0
    files_modified: int = 0
    before: EpubQualityReport | None = None
    after: EpubQualityReport | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "repaired": self.repaired,
            "merged_paragraphs": self.merged_paragraphs,
            "rejoined_hyphens": self.rejoined_hyphens,
            "removed_page_numbers": self.removed_page_numbers,
            "collapsed_double_spaces": self.collapsed_double_spaces,
            "files_modified": self.files_modified,
            "reason": self.reason,
            "before": self.before.to_dict() if self.before else None,
            "after": self.after.to_dict() if self.after else None,
        }


@dataclass
class _BlockInfo:
    tag: str
    text: str
    raw_text: str
    index_in_file: int
    is_prose: bool = False


def _is_front_or_back_matter(href: str, item_id: str = "") -> bool:
    hay = f"{href} {item_id}".lower()
    return any(tok in hay for tok in _SKIP_DOC_TOKENS)


def _collect_story_entries_and_meta(zf: zipfile.ZipFile) -> tuple[list[str], str, str]:
    """Return ``(story_html_entries, dc_title, dc_creator)`` in reading-spine order."""
    names = zf.namelist()
    name_set = set(names)
    lower_map = {n.replace("\\", "/").lstrip("/").lower(): n for n in names}

    def _resolve(target: str) -> str | None:
        if target in name_set:
            return target
        norm = target.replace("\\", "/").lstrip("/")
        if norm in name_set:
            return norm
        return lower_map.get(norm.lower())

    spine_paths: list[tuple[str, str]] = []
    dc_title = ""
    dc_creator = ""
    container_entry = _resolve("META-INF/container.xml")
    if container_entry:
        try:
            container = ET.fromstring(zf.read(container_entry))
            rootfile = container.find(f".//{_CONTAINER_NS}rootfile")
            if rootfile is None:
                for el in container.iter():
                    if el.tag.rsplit("}", 1)[-1] == "rootfile":
                        rootfile = el
                        break
            opf_raw = (
                (rootfile.attrib.get("full-path") or "").strip()
                if rootfile is not None
                else ""
            )
            opf_entry = _resolve(opf_raw) if opf_raw else None
            if opf_entry:
                opf = ET.fromstring(zf.read(opf_entry))
                opf_dir = posixpath.dirname(opf_entry)
                manifest: dict[str, tuple[str, str]] = {}
                for el in opf.iter():
                    lname = el.tag.rsplit("}", 1)[-1]
                    if lname == "title" and not dc_title:
                        dc_title = (el.text or "").strip()
                    elif lname == "creator" and not dc_creator:
                        dc_creator = (el.text or "").strip()
                    elif lname == "item":
                        item_id = (el.attrib.get("id") or "").strip()
                        href = (el.attrib.get("href") or "").strip()
                        media_type = (el.attrib.get("media-type") or "").strip().lower()
                        if item_id and href:
                            clean_href = unquote(href.split("#", 1)[0])
                            resolved_rel = (
                                posixpath.normpath(posixpath.join(opf_dir, clean_href))
                                if opf_dir
                                else posixpath.normpath(clean_href)
                            )
                            actual = _resolve(resolved_rel)
                            if actual:
                                manifest[item_id] = (actual, media_type)

                for el in opf.iter():
                    if el.tag.rsplit("}", 1)[-1] == "itemref":
                        idref = (el.attrib.get("idref") or "").strip()
                        if idref in manifest:
                            actual, media_type = manifest[idref]
                            is_html = "html" in media_type or actual.lower().endswith(
                                (".xhtml", ".html", ".htm")
                            )
                            if is_html:
                                spine_paths.append((actual, idref))
        except Exception:
            spine_paths = []

    if not spine_paths:
        for name in sorted(names):
            if name.lower().endswith((".xhtml", ".html", ".htm")):
                spine_paths.append((name, ""))

    filtered = [
        path for path, item_id in spine_paths if not _is_front_or_back_matter(path, item_id)
    ]
    return (filtered or [path for path, _ in spine_paths]), dc_title, dc_creator


def _iter_leaf_blocks(
    html_text: str,
    tag_re: re.Pattern[str],
) -> list[dict[str, Any]]:
    """Linear-time O(N) leaf-block finder (returns spans in document order)."""
    stack: list[dict[str, Any]] = []
    found: list[dict[str, Any]] = []
    for match in tag_re.finditer(html_text):
        is_close = bool(match.group("close"))
        is_self = bool(match.group("self"))
        tag = match.group("tag")
        tag_lower = tag.lower()
        if is_self and not is_close:
            if stack:
                stack[-1]["has_child"] = True
            continue
        if not is_close:
            if stack:
                stack[-1]["has_child"] = True
            stack.append(
                {
                    "tag": tag,
                    "tag_lower": tag_lower,
                    "attrs": match.group("attrs") or "",
                    "start": match.start(),
                    "inner_start": match.end(),
                    "has_child": False,
                }
            )
        else:
            for idx in range(len(stack) - 1, -1, -1):
                if stack[idx]["tag_lower"] == tag_lower:
                    frame = stack.pop(idx)
                    if not frame["has_child"]:
                        found.append(
                            {
                                "start": frame["start"],
                                "end": match.end(),
                                "tag": frame["tag"],
                                "tag_lower": tag_lower,
                                "attrs": frame["attrs"],
                                "inner": html_text[frame["inner_start"] : match.start()],
                            }
                        )
                    break
    return found


def _extract_blocks_fast(raw_html: str) -> tuple[list[_BlockInfo], str, int]:
    """Linear-time extraction of leaf blocks, full stripped text, and ``<br>`` count."""
    stripped_html = _SKIP_CONTAINER_RE.sub(" ", raw_html)
    br_count = len(_BR_TAG_RE.findall(stripped_html))

    blocks: list[_BlockInfo] = []
    for item in _iter_leaf_blocks(stripped_html, _ANALYZE_TAG_RE):
        raw_text = unescape(_TAG_STRIP_RE.sub("", item["inner"]))
        clean = " ".join(raw_text.split()).strip()
        if clean:
            blocks.append(
                _BlockInfo(
                    tag=item["tag_lower"],
                    text=clean,
                    raw_text=raw_text,
                    index_in_file=len(blocks),
                    is_prose=_compute_is_prose(item["tag_lower"], clean),
                )
            )

    doc_text = unescape(_TAG_STRIP_RE.sub(" ", stripped_html))
    return blocks, doc_text, br_count


_ASCII_UPPER_RE = re.compile(r"[A-ZÀ-ÖØ-Þ]")
_ASCII_LOWER_RE = re.compile(r"[a-zà-öø-ÿ]")


def _is_mostly_uppercase(text: str) -> bool:
    """Fast C-regex check for ALL-CAPS headings/imprints (>65% uppercase letters)."""
    sample = text[:160]
    uppers = len(_ASCII_UPPER_RE.findall(sample))
    if uppers < 6:
        return False
    lowers = len(_ASCII_LOWER_RE.findall(sample))
    return uppers > lowers * 2


def _compute_is_prose(tag: str, text: str) -> bool:
    if tag not in ("p", "div"):
        return False
    if len(text) < 20:
        return False
    if _LIST_PREFIX_RE.match(text):
        return False
    if _is_mostly_uppercase(text):
        return False
    if _NON_PROSE_RE.search(text):
        return False
    return True


def _looks_like_prose_block(block: _BlockInfo) -> bool:
    return block.is_prose


def _classify_pair_break(a: _BlockInfo, b: _BlockInfo) -> str:
    """Return ``'broken_hyphen'``, ``'mid_sentence_break'``, or ``''`` for a pair of blocks."""
    if not _looks_like_prose_block(a) or not _looks_like_prose_block(b):
        return ""
    ta = a.text
    tb = b.text
    if len(ta) < 42 or len(tb) < 12:
        return ""
    if not _LOWERCASE_START_RE.match(tb):
        return ""

    # Avoid false positives on stylized all-lowercase text-message threads.
    if _LOWERCASE_START_RE.match(ta) and len(ta) < 90 and len(tb) < 90:
        return ""

    # Avoid false positives on short poetry/song lyrics/epigraphs.
    if (
        len(ta) < 58
        and len(tb) < 58
        and not _INTERNAL_SENTENCE_RE.search(ta)
        and not _INTERNAL_SENTENCE_RE.search(tb)
    ):
        return ""

    if _BROKEN_HYPHEN_END_RE.search(ta):
        return "broken_hyphen"

    if _TERMINAL_PUNCT_RE.search(ta):
        return ""
    if _MID_SENTENCE_END_RE.search(ta):
        return "mid_sentence_break"
    return ""


def _is_stray_page_number_block(
    block: _BlockInfo,
    total_blocks_in_file: int,
    prev_block: _BlockInfo | None,
    next_block: _BlockInfo | None,
) -> bool:
    """True when a block looks like a PDF page number injected mid-chapter."""
    if block.tag not in ("p", "div"):
        return False
    if block.index_in_file <= 1 or block.index_in_file >= total_blocks_in_file - 1:
        return False
    text = block.text
    if len(text) > 20 or not _STRAY_PAGE_NUM_RE.match(text):
        return False
    prev_prose = prev_block is not None and len(prev_block.text) >= 40
    next_prose = next_block is not None and len(next_block.text) >= 40
    return prev_prose and next_prose


def _norm_header_key(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]+", " ", text.lower())).strip()


def analyze_epub_formatting(data: bytes) -> EpubQualityReport:
    """Inspect an EPUB's prose formatting quality. Never raises."""
    if not data or not zipfile.is_zipfile(io.BytesIO(data)):
        return EpubQualityReport(
            status="poor",
            score=0,
            issues=["Not a valid EPUB archive."],
        )

    total_words = 0
    paragraph_count = 0
    paragraph_pairs = 0
    mid_sentence_breaks = 0
    broken_hyphens = 0
    stray_page_numbers = 0
    mojibake_count = 0
    wall_of_text_count = 0
    br_wall_chapters = 0
    double_space_paras = 0
    prose_para_count = 0
    samples: list[EpubQualitySample] = []

    # Track confirmed running-header candidates (numbered headers, metadata-matching
    # headers, or repeated short lines wedged inside a broken sentence).
    running_header_hits: Counter[str] = Counter()
    image_count = 0
    image_bytes = 0

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            for info in zf.infolist():
                if not info.is_dir() and _IMAGE_EXT_RE.search(info.filename):
                    image_count += 1
                    image_bytes += info.file_size

            entries, dc_title, dc_creator = _collect_story_entries_and_meta(zf)
            meta_keys = {
                k
                for k in (_norm_header_key(dc_title), _norm_header_key(dc_creator))
                if len(k) >= 4
            }

            for entry in entries:
                try:
                    raw = zf.read(entry).decode("utf-8", errors="replace")
                except Exception:
                    continue

                blocks, doc_text, doc_br_count = _extract_blocks_fast(raw)
                doc_words = len(_WORD_RE.findall(doc_text))
                total_words += doc_words
                mojibake_count += len(_MOJIBAKE_RE.findall(doc_text))

                n_blocks = len(blocks)
                paragraph_count += sum(1 for b in blocks if b.tag in ("p", "div"))

                # Detect chapters built almost entirely out of <br> tags.
                if (
                    doc_words >= 400
                    and doc_br_count >= 25
                    and n_blocks <= 3
                    and (doc_br_count / max(1, n_blocks)) >= 12
                ):
                    br_wall_chapters += 1

                for idx, blk in enumerate(blocks):
                    prev_blk = blocks[idx - 1] if idx > 0 else None
                    next_blk = blocks[idx + 1] if idx + 1 < n_blocks else None

                    if _is_stray_page_number_block(blk, n_blocks, prev_blk, next_blk):
                        stray_page_numbers += 1
                        if len(samples) < 3 and prev_blk and next_blk:
                            if _classify_pair_break(prev_blk, next_blk):
                                samples.append(
                                    EpubQualitySample(
                                        before=f"{prev_blk.text[-55:]} [{blk.text}]",
                                        after=next_blk.text[:60],
                                        kind="stray_page_number",
                                    )
                                )
                        continue

                    # Running header/footer check: only match genuine PDF headers
                    # (contains a page number, matches book title/author, or interrupts
                    # a sentence mid-flow) so POV names / chat sender labels never trip it.
                    if (
                        blk.tag in ("p", "div")
                        and 2 <= idx <= n_blocks - 3
                        and 4 <= len(blk.text) <= 65
                        and not _ORNAMENT_RE.match(blk.text)
                        and not _CHAPTER_HEADING_RE.match(blk.text)
                        and prev_blk is not None
                        and len(prev_blk.text) >= 40
                        and next_blk is not None
                        and len(next_blk.text) >= 40
                    ):
                        norm_text = _norm_header_key(blk.text)
                        is_numbered_hdr = bool(_NUMBERED_HEADER_RE.match(blk.text))
                        matches_meta = norm_text in meta_keys
                        splits_sentence = bool(_classify_pair_break(prev_blk, next_blk))
                        if is_numbered_hdr or matches_meta or splits_sentence:
                            norm_hdr = re.sub(r"\d+", "#", blk.text.strip().lower())
                            running_header_hits[norm_hdr] += 1

                    if _looks_like_prose_block(blk):
                        prose_para_count += 1
                        if len(_MID_SENTENCE_DOUBLE_SPACE_RE.findall(blk.raw_text)) >= 2:
                            double_space_paras += 1
                        if len(blk.text) >= 12_000:
                            blk_words = len(_WORD_RE.findall(blk.text))
                            if blk_words >= 2500:
                                wall_of_text_count += 1

                # Inspect adjacent prose pairs (also looking across a single stray page number).
                idx = 0
                while idx < n_blocks - 1:
                    a = blocks[idx]
                    b = blocks[idx + 1]
                    step_b = idx + 1
                    if (
                        idx + 2 < n_blocks
                        and _is_stray_page_number_block(
                            b, n_blocks, a, blocks[idx + 2]
                        )
                    ):
                        b = blocks[idx + 2]
                        step_b = idx + 2

                    if _looks_like_prose_block(a) and _looks_like_prose_block(b):
                        if len(a.text) >= 42 and len(b.text) >= 12:
                            paragraph_pairs += 1
                            kind = _classify_pair_break(a, b)
                            if kind:
                                mid_sentence_breaks += 1
                                if kind == "broken_hyphen":
                                    broken_hyphens += 1
                                if len(samples) < 3:
                                    samples.append(
                                        EpubQualitySample(
                                            before=a.text[-65:].strip(),
                                            after=b.text[:65].strip(),
                                            kind=kind,
                                        )
                                    )
                    idx = step_b
    except Exception:
        return EpubQualityReport(status="ok", score=100)

    # Image-only / scanned-PDF EPUB check (ignores tiny synthetic test EPUBs).
    image_only = (
        len(data) >= 500_000
        and image_count >= 5
        and image_bytes >= 400_000
        and total_words < 250
    )
    if image_only:
        return EpubQualityReport(
            status="poor",
            score=10,
            total_words=total_words,
            paragraph_count=paragraph_count,
            image_only=True,
            repairable=False,
            issues=[
                f"Appears to be an image-only scan ({image_count} images, only {total_words} readable words)."
            ],
        )

    mid_rate = (mid_sentence_breaks / paragraph_pairs) if paragraph_pairs > 0 else 0.0
    double_space_rate = (
        (double_space_paras / prose_para_count) if prose_para_count > 0 else 0.0
    )

    running_headers = sum(
        count for _text, count in running_header_hits.items() if count >= 8
    )

    issues: list[str] = []
    penalty = 0
    has_poor = False
    has_warning = False

    # 1. Mid-sentence paragraph breaks.
    if paragraph_pairs >= 20:
        if mid_sentence_breaks >= 20 and mid_rate >= 0.035:
            has_poor = True
            penalty += min(65, int(25 + mid_rate * 150))
            issues.append(
                f"{mid_rate * 100:.1f}% of paragraphs break mid-sentence "
                f"({mid_sentence_breaks:,} splits — likely a PDF conversion)."
            )
        elif mid_sentence_breaks >= 10 and mid_rate >= 0.015:
            has_warning = True
            penalty += min(30, int(12 + mid_rate * 250))
            issues.append(
                f"{mid_rate * 100:.1f}% of paragraphs break mid-sentence "
                f"({mid_sentence_breaks:,} splits)."
            )

    # 2. Broken PDF hyphenation.
    if broken_hyphens >= 15:
        has_poor = True
        penalty += 20
        issues.append(f"{broken_hyphens:,} words split with trailing hyphens across paragraphs.")
    elif broken_hyphens >= 5:
        has_warning = True
        penalty += 10
        issues.append(f"{broken_hyphens:,} broken hyphenated line wraps across paragraphs.")

    # 3. Stray PDF page numbers injected mid-chapter.
    if stray_page_numbers >= 25:
        has_poor = True
        penalty += 22
        issues.append(f"{stray_page_numbers:,} stray page numbers embedded mid-chapter.")
    elif stray_page_numbers >= 10:
        has_warning = True
        penalty += 10
        issues.append(f"{stray_page_numbers:,} stray page numbers embedded in the text.")

    # 4. Repeated PDF running headers / footers.
    if running_headers >= 25:
        has_poor = True
        penalty += 18
        issues.append(f"{running_headers:,} repeated running header/footer lines mid-chapter.")
    elif running_headers >= 10:
        has_warning = True
        penalty += 8
        issues.append(f"{running_headers:,} repeated header/footer lines inside chapters.")

    # 5. Encoding mojibake / replacement characters.
    mojibake_rate = (mojibake_count / max(1, total_words)) if total_words > 0 else 0.0
    if mojibake_count >= 60 and mojibake_rate >= 0.0015:
        has_poor = True
        penalty += 35
        issues.append(
            f"Garbled text encoding detected ({mojibake_count:,} corrupted characters)."
        )
    elif mojibake_count >= 15 and mojibake_rate >= 0.0004:
        has_warning = True
        penalty += 14
        issues.append(
            f"Some garbled characters detected ({mojibake_count:,} encoding artifacts)."
        )

    # 6. Wall-of-text / <br>-only chapters.
    if wall_of_text_count >= 3 or br_wall_chapters >= 3:
        has_poor = True
        penalty += 30
        if wall_of_text_count >= 3:
            issues.append(
                f"{wall_of_text_count} massive wall-of-text blocks missing paragraph breaks."
            )
        if br_wall_chapters >= 3:
            issues.append(
                f"{br_wall_chapters} chapters formatted with raw line breaks instead of paragraphs."
            )
    elif wall_of_text_count >= 1 or br_wall_chapters >= 1:
        has_warning = True
        penalty += 12
        if wall_of_text_count >= 1:
            issues.append("Detected a huge wall-of-text block missing paragraph breaks.")
        if br_wall_chapters >= 1:
            issues.append("Some chapters use raw line breaks instead of proper paragraphs.")

    # 7. Excess justified-PDF mid-sentence double-spacing.
    if prose_para_count >= 30 and double_space_rate >= 0.20:
        has_warning = True
        penalty += 8
        issues.append(
            f"Irregular PDF word spacing in {double_space_rate * 100:.0f}% of paragraphs."
        )

    score = max(0, min(100, 100 - penalty))
    if has_poor or score < 60:
        status = "poor"
    elif has_warning or score < 85:
        status = "warning"
    else:
        status = "ok"

    repairable = status != "ok" and (
        (mid_sentence_breaks >= 5)
        or (broken_hyphens >= 3)
        or (stray_page_numbers >= 5)
        or (double_space_rate >= 0.15)
    )

    return EpubQualityReport(
        status=status,
        score=score,
        total_words=total_words,
        paragraph_count=paragraph_count,
        paragraph_pairs=paragraph_pairs,
        mid_sentence_breaks=mid_sentence_breaks,
        mid_sentence_break_rate=mid_rate,
        broken_hyphens=broken_hyphens,
        stray_page_numbers=stray_page_numbers,
        running_headers=running_headers,
        mojibake_count=mojibake_count,
        wall_of_text_count=wall_of_text_count,
        br_wall_chapters=br_wall_chapters,
        double_space_rate=double_space_rate,
        image_only=False,
        repairable=repairable,
        issues=issues,
        samples=samples,
    )


# ---------------------------------------------------------------------------
# Safe deterministic reflow repair
# ---------------------------------------------------------------------------


def _extract_attr(attrs: str, pattern: re.Pattern[str]) -> str:
    m = pattern.search(attrs or "")
    if not m:
        return ""
    return (m.group(1) if m.group(1) is not None else (m.group(2) or "")).strip()


def _inner_plain_text(inner_html: str) -> str:
    return " ".join(unescape(_TAG_STRIP_RE.sub("", inner_html)).split()).strip()


def _collapse_text_node_spaces(inner_html: str) -> tuple[str, int]:
    """Collapse runs of 2+ ASCII spaces in text nodes without touching HTML tags."""
    changes = 0
    parts: list[str] = []
    for tok in _HTML_TOKEN_RE.findall(inner_html):
        if tok.startswith("<"):
            parts.append(tok)
        else:
            collapsed, count = re.subn(r" {2,}", " ", tok)
            changes += count
            parts.append(collapsed)
    return "".join(parts), changes


def _strip_trailing_hyphen_html(inner_html: str) -> str:
    """Remove the final hyphen character from the last text node of an HTML fragment."""
    tokens = _HTML_TOKEN_RE.findall(inner_html)
    for idx in range(len(tokens) - 1, -1, -1):
        if tokens[idx].startswith("<"):
            continue
        stripped = tokens[idx].rstrip()
        if stripped.endswith("-"):
            tokens[idx] = stripped[:-1]
            return "".join(tokens)
        if stripped:
            break
    return inner_html.rstrip()


def _can_safely_merge_blocks(
    tag_a: str,
    attrs_a: str,
    text_a: str,
    tag_b: str,
    attrs_b: str,
    text_b: str,
) -> str:
    """Return ``'broken_hyphen'``, ``'mid_sentence_break'``, or ``''`` if safe to merge."""
    if tag_a.lower() != tag_b.lower():
        return ""
    class_a = _extract_attr(attrs_a, _CLASS_ATTR_RE)
    class_b = _extract_attr(attrs_b, _CLASS_ATTR_RE)
    if class_a != class_b:
        return ""
    id_b = _extract_attr(attrs_b, _ID_ATTR_RE)
    if id_b and not re.match(r"^(?:calibre_pb_|page_?|p\d+)", id_b, re.IGNORECASE):
        return ""

    blk_a = _BlockInfo(
        tag=tag_a.lower(),
        text=text_a,
        raw_text=text_a,
        index_in_file=2,
        is_prose=_compute_is_prose(tag_a.lower(), text_a),
    )
    blk_b = _BlockInfo(
        tag=tag_b.lower(),
        text=text_b,
        raw_text=text_b,
        index_in_file=3,
        is_prose=_compute_is_prose(tag_b.lower(), text_b),
    )
    return _classify_pair_break(blk_a, blk_b)


def _repair_xhtml_document(
    raw_text: str,
    *,
    collapse_double_spaces: bool,
) -> tuple[str, int, int, int, int]:
    """Repair one XHTML chapter document.

    Returns ``(new_text, merged_paragraphs, rejoined_hyphens, removed_page_nums, collapsed_spaces)``.
    """
    leaf_blocks = _iter_leaf_blocks(raw_text, _REPAIR_TAG_RE)
    if len(leaf_blocks) < 2:
        return raw_text, 0, 0, 0, 0

    orig_is_valid_xml = False
    try:
        ET.fromstring(raw_text.encode("utf-8"))
        orig_is_valid_xml = True
    except Exception:
        orig_is_valid_xml = False

    blocks: list[dict[str, Any]] = []
    for idx, item in enumerate(leaf_blocks):
        inner = item["inner"]
        blocks.append(
            {
                "start": item["start"],
                "end": item["end"],
                "tag": item["tag"],
                "attrs": item["attrs"],
                "inner": inner,
                "text": _inner_plain_text(inner),
                "index": idx,
                "deleted": False,
                "modified": False,
            }
        )

    merged_paragraphs = 0
    rejoined_hyphens = 0
    removed_page_numbers = 0
    collapsed_spaces = 0
    n = len(blocks)

    # Pass 1: identify standalone PDF page-number blocks sitting strictly between
    # consecutive prose blocks (only whitespace between them).
    for idx in range(1, n - 1):
        cur = blocks[idx]
        prev_b = blocks[idx - 1]
        next_b = blocks[idx + 1]
        if (
            len(cur["text"]) <= 20
            and _STRAY_PAGE_NUM_RE.match(cur["text"])
            and len(prev_b["text"]) >= 40
            and len(next_b["text"]) >= 40
            and not raw_text[prev_b["end"] : cur["start"]].strip()
            and not raw_text[cur["end"] : next_b["start"]].strip()
        ):
            cur["deleted"] = True
            removed_page_numbers += 1

    # Pass 2: greedily merge adjacent prose blocks across whitespace (and deleted page numbers)
    # whenever the first clearly ends mid-sentence and the next starts lowercase.
    active_idx = 0
    while active_idx < n:
        if blocks[active_idx]["deleted"]:
            active_idx += 1
            continue

        cur = blocks[active_idx]
        probe = active_idx + 1
        while probe < n:
            if blocks[probe]["deleted"]:
                prev_end = blocks[probe - 1]["end"]
                if raw_text[prev_end : blocks[probe]["start"]].strip():
                    break
                probe += 1
                continue

            between_start = blocks[probe - 1]["end"]
            if raw_text[between_start : blocks[probe]["start"]].strip():
                break

            nxt = blocks[probe]
            kind = _can_safely_merge_blocks(
                cur["tag"],
                cur["attrs"],
                cur["text"],
                nxt["tag"],
                nxt["attrs"],
                nxt["text"],
            )
            if not kind:
                break

            if kind == "broken_hyphen":
                joined_inner = _strip_trailing_hyphen_html(cur["inner"]) + nxt["inner"].lstrip()
                rejoined_hyphens += 1
            else:
                joined_inner = cur["inner"].rstrip() + " " + nxt["inner"].lstrip()

            cur["inner"] = joined_inner
            cur["text"] = _inner_plain_text(joined_inner)
            cur["modified"] = True
            nxt["deleted"] = True
            merged_paragraphs += 1
            probe += 1

        active_idx = probe

    # Pass 3: optionally collapse justified-PDF double spaces inside prose blocks.
    if collapse_double_spaces:
        for blk in blocks:
            if blk["deleted"] or len(blk["text"]) < 30:
                continue
            new_inner, count = _collapse_text_node_spaces(blk["inner"])
            if count > 0:
                blk["inner"] = new_inner
                blk["modified"] = True
                collapsed_spaces += count

    if not (merged_paragraphs or removed_page_numbers or collapsed_spaces):
        return raw_text, 0, 0, 0, 0

    out_chunks: list[str] = []
    cursor = 0
    for blk in blocks:
        out_chunks.append(raw_text[cursor : blk["start"]])
        if blk["deleted"]:
            cursor = blk["end"]
            if cursor < len(raw_text) and raw_text[cursor : cursor + 2] == "\r\n":
                cursor += 2
            elif cursor < len(raw_text) and raw_text[cursor] == "\n":
                cursor += 1
            continue
        if blk["modified"]:
            out_chunks.append(f"<{blk['tag']}{blk['attrs']}>{blk['inner']}</{blk['tag']}>")
        else:
            out_chunks.append(raw_text[blk["start"] : blk["end"]])
        cursor = blk["end"]
    out_chunks.append(raw_text[cursor:])
    repaired = "".join(out_chunks)

    if orig_is_valid_xml:
        try:
            ET.fromstring(repaired.encode("utf-8"))
        except Exception:
            return raw_text, 0, 0, 0, 0

    return (
        repaired,
        merged_paragraphs,
        rejoined_hyphens,
        removed_page_numbers,
        collapsed_spaces,
    )


def repair_epub_formatting(data: bytes) -> tuple[bytes, EpubRepairResult]:
    """Apply conservative reflow repairs to an EPUB's story XHTML files.

    Returns ``(new_bytes, result)``. If nothing could be safely improved (or
    re-validation fails), returns the original ``data`` unchanged with
    ``result.repaired = False``.
    """
    before = analyze_epub_formatting(data)
    if not data or not zipfile.is_zipfile(io.BytesIO(data)):
        return data, EpubRepairResult(
            repaired=False,
            before=before,
            after=before,
            reason="Not a valid EPUB archive.",
        )

    collapse_spaces = before.double_space_rate >= 0.08
    total_merged = 0
    total_hyphens = 0
    total_pages = 0
    total_spaces = 0
    files_modified = 0

    try:
        with zipfile.ZipFile(io.BytesIO(data), "r") as zin:
            entries, _title, _creator = _collect_story_entries_and_meta(zin)
            story_set = set(entries)
            rewritten: dict[str, bytes] = {}

            for entry in story_set:
                try:
                    raw_bytes = zin.read(entry)
                    raw_text = raw_bytes.decode("utf-8")
                except Exception:
                    continue

                new_text, merged, hyphens, pages, spaces = _repair_xhtml_document(
                    raw_text,
                    collapse_double_spaces=collapse_spaces,
                )
                if merged or hyphens or pages or spaces:
                    rewritten[entry] = new_text.encode("utf-8")
                    total_merged += merged
                    total_hyphens += hyphens
                    total_pages += pages
                    total_spaces += spaces
                    files_modified += 1

            if not rewritten:
                return data, EpubRepairResult(
                    repaired=False,
                    before=before,
                    after=before,
                    reason="No safely repairable paragraph breaks or PDF artifacts found.",
                )

            out_buf = io.BytesIO()
            with zipfile.ZipFile(out_buf, "w") as zout:
                zout.writestr(
                    "mimetype",
                    EPUB_MIMETYPE,
                    compress_type=zipfile.ZIP_STORED,
                )
                for info in zin.infolist():
                    if info.filename == "mimetype":
                        continue
                    payload = rewritten.get(info.filename)
                    if payload is not None:
                        zout.writestr(
                            info.filename,
                            payload,
                            compress_type=zipfile.ZIP_DEFLATED,
                        )
                    else:
                        zout.writestr(
                            info.filename,
                            zin.read(info.filename),
                            compress_type=info.compress_type,
                        )
            new_bytes = out_buf.getvalue()
    except Exception as exc:
        return data, EpubRepairResult(
            repaired=False,
            before=before,
            after=before,
            reason=f"Repair failed: {exc}",
        )

    validation = validate_epub(new_bytes, strict=False)
    if not validation.valid:
        return data, EpubRepairResult(
            repaired=False,
            before=before,
            after=before,
            reason="Repaired archive failed structural EPUB validation; kept original.",
        )

    after = analyze_epub_formatting(new_bytes)
    improved = (
        after.score > before.score
        or after.mid_sentence_breaks < before.mid_sentence_breaks
        or after.stray_page_numbers < before.stray_page_numbers
        or after.double_space_rate < before.double_space_rate
    )
    if not improved:
        return data, EpubRepairResult(
            repaired=False,
            before=before,
            after=before,
            reason="Repairs did not improve formatting quality; kept original.",
        )

    return new_bytes, EpubRepairResult(
        repaired=True,
        merged_paragraphs=total_merged,
        rejoined_hyphens=total_hyphens,
        removed_page_numbers=total_pages,
        collapsed_double_spaces=total_spaces,
        files_modified=files_modified,
        before=before,
        after=after,
    )
