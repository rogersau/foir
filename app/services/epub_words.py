"""Extract most-mentioned words from local EPUBs and refine/group them with an LLM."""

from __future__ import annotations

import asyncio
from collections import Counter
from datetime import datetime, timezone
from functools import lru_cache
from html.parser import HTMLParser
import io
import logging
from pathlib import Path
import posixpath
import re
from typing import Any
from urllib.parse import unquote
import xml.etree.ElementTree as ET
import zipfile

from app.db import Database
from app.services.ebook_library import saved_epub_path
from app.services.recommender import (
    _call_llm,
    _extract_json_payload,
    resolve_llm_provider,
)

logger = logging.getLogger(__name__)

_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"

# HTML/XHTML files that are typically front/back matter rather than story text.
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
)

# Core English function words, pronouns, auxiliaries, contractions, and EPUB boilerplate.
_STOPWORDS: frozenset[str] = frozenset(
    {
        "a", "about", "above", "across", "after", "again", "against", "ain't",
        "all", "almost", "alone", "along", "already", "also", "although",
        "always", "am", "among", "an", "and", "another", "any", "anybody",
        "anymore", "anyone", "anything", "anyway", "anywhere", "are", "aren't",
        "around", "as", "at", "away",
        "be", "became", "because", "become", "becomes", "been", "before",
        "began", "begin", "behind", "being", "below", "beneath", "beside",
        "between", "beyond", "both", "but", "by",
        "can", "can't", "cannot", "chapter", "com", "come", "comes", "coming",
        "copyright", "could", "couldn't",
        "did", "didn't", "do", "does", "doesn't", "doing", "don't", "done",
        "down", "during",
        "each", "edition", "either", "else", "enough", "epub", "even", "ever",
        "every", "everybody", "everyone", "everything", "everywhere", "except",
        "few", "first", "for", "from", "front", "further",
        "get", "gets", "getting", "give", "given", "gives", "go", "goes",
        "going", "gone", "got", "gotten",
        "had", "hadn't", "has", "hasn't", "have", "haven't", "having", "he",
        "he'd", "he'll", "he's", "her", "here", "here's", "hers", "herself",
        "him", "himself", "his", "how", "how's", "however", "http", "https",
        "i", "i'd", "i'll", "i'm", "i've", "if", "in", "inside", "instead",
        "into", "is", "isbn", "isn't", "it", "it'd", "it'll", "it's", "its",
        "itself",
        "just",
        "keep", "kept", "know", "knowing", "known", "knows",
        "last", "later", "least", "less", "let", "let's", "like", "likely",
        "little", "ll", "lot",
        "made", "make", "makes", "making", "many", "may", "maybe", "me",
        "might", "mightn't", "mine", "more", "most", "mostly", "much", "must",
        "mustn't", "my", "myself",
        "near", "need", "needed", "neither", "never", "next", "no", "nobody",
        "none", "nor", "not", "nothing", "now", "nowhere",
        "of", "off", "often", "oh", "ok", "okay", "on", "once", "one", "ones",
        "only", "onto", "or", "org", "other", "others", "ought", "our", "ours",
        "ourselves", "out", "outside", "over", "own",
        "page", "part", "per", "perhaps", "please", "published", "publisher",
        "put",
        "quite",
        "rather", "re", "really", "reserved", "right", "rights",
        "said", "same", "saw", "say", "saying", "says", "see", "seeing",
        "seem", "seemed", "seems", "seen", "self", "several", "shall",
        "shan't", "she", "she'd", "she'll", "she's", "should", "shouldn't",
        "since", "so", "some", "somebody", "someone", "something", "sometimes",
        "somewhere", "soon", "still", "such", "sure",
        "take", "taken", "takes", "taking", "tell", "telling", "tells", "than",
        "that", "that'd", "that'll", "that's", "the", "their", "theirs",
        "them", "themselves", "then", "there", "there'd", "there'll",
        "there's", "these", "they", "they'd", "they'll", "they're", "they've",
        "thing", "things", "think", "thinking", "thinks", "this", "those",
        "though", "thought", "three", "through", "throughout", "thru", "thus",
        "till", "to", "today", "together", "told", "too", "took", "toward",
        "towards", "tried", "tries", "try", "trying", "two",
        "under", "unless", "until", "unto", "up", "upon", "us", "use", "used",
        "using",
        "ve", "very", "via",
        "want", "wanted", "wanting", "wants", "was", "wasn't", "way", "ways",
        "we", "we'd", "we'll", "we're", "we've", "well", "went", "were",
        "weren't", "what", "what'll", "what's", "whatever", "when", "when's",
        "whenever", "where", "where's", "wherever", "whether", "which",
        "while", "who", "who'd", "who'll", "who's", "whoever", "whom",
        "whose", "why", "why's", "will", "with", "within", "without", "won't",
        "would", "wouldn't", "www",
        "yeah", "yes", "yet", "you", "you'd", "you'll", "you're", "you've",
        "your", "yours", "yourself", "yourselves",
    }
)

# Additional common fiction filler words filtered out in the deterministic fallback
# (the LLM handles filtering these contextually when an LLM is available).
_FALLBACK_FICTION_FILLER: frozenset[str] = frozenset(
    {
        "actually", "added", "after", "again", "already", "answered", "asked",
        "asking", "back", "bad", "began", "better", "big", "bit", "body",
        "boy", "call", "called", "calling", "came", "care", "close", "closed",
        "completely", "continue", "continued", "couple", "course", "day",
        "days", "different", "door", "edge", "end", "entire", "ever", "eye",
        "eyes", "face", "fact", "far", "feel", "feeling", "feet", "felt",
        "finally", "find", "found", "full", "gave", "girl", "glance",
        "glanced", "good", "grabbed", "great", "guy", "guys", "half", "hand",
        "hands", "hard", "head", "hear", "heard", "held", "help", "high",
        "hold", "holding", "hour", "hours", "house", "kind", "knew", "left",
        "let", "life", "line", "lips", "long", "look", "looked", "looking",
        "looks", "man", "mean", "meant", "men", "mind", "minute", "minutes",
        "moment", "moments", "morning", "move", "moved", "moving", "name",
        "need", "new", "night", "nod", "nodded", "nothing", "old", "open",
        "opened", "pass", "passed", "past", "people", "person", "place",
        "point", "probably", "pull", "pulled", "push", "pushed", "question",
        "quickly", "reached", "real", "realized", "reason", "remember",
        "replied", "rest", "room", "sat", "second", "seconds", "set", "shook",
        "short", "shoulder", "shoulders", "side", "sigh", "sighed", "sit",
        "sitting", "slowly", "small", "smile", "smiled", "sort", "sound",
        "speak", "stand", "standing", "stare", "stared", "staring", "start",
        "started", "stay", "step", "stepped", "stop", "stopped", "stood",
        "suddenly", "talk", "talking", "tell", "time", "times", "took", "top",
        "try", "turn", "turned", "turning", "understand", "voice", "wait",
        "waited", "waiting", "walk", "walked", "walking", "watch", "watched",
        "watching", "whole", "wide", "woman", "women", "word", "words", "work",
        "world", "wrong", "year", "years", "young",
    }
)

_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z'’-]{1,}")
_SENTENCE_END_RE = re.compile(r"[.!?\"”'\n]\s*$")
_VALID_CATEGORIES = frozenset({"character", "place", "motif", "word"})

# Track in-flight background LLM refinement tasks by book_id.
_PENDING_TASKS: dict[int, asyncio.Task[Any]] = {}
# The single in-flight unrefined-batch runner, if any. EPUB import uploads
# one file at a time from the browser, and each request used to re-scan the
# whole catalog looking for unrefined books; while a batch is already
# queued, later calls return immediately instead.
_UNREFINED_BATCH_TASK: asyncio.Task[Any] | None = None


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class _TextExtractor(HTMLParser):
    """Minimal stdlib HTML/XHTML text extractor that ignores head/script/style."""

    _SKIP_TAGS = frozenset({"script", "style", "head", "title", "noscript", "svg"})
    _BLOCK_TAGS = frozenset(
        {
            "p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6",
            "li", "tr", "td", "th", "blockquote", "section", "article",
            "header", "footer", "hr", "pre",
        }
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS:
            self._skip_depth += 1
        elif self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
        elif self._skip_depth == 0 and t in self._BLOCK_TAGS:
            self._chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def text(self) -> str:
        return "".join(self._chunks)


def _html_to_text(raw_bytes: bytes) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(raw_bytes.decode("utf-8", errors="replace"))
        parser.close()
    except Exception:
        # Fallback regex tag strip if HTML is severely malformed.
        text = raw_bytes.decode("utf-8", errors="replace")
        return re.sub(r"<[^>]+>", " ", text)
    return parser.text()


def _is_front_or_back_matter(href: str, item_id: str = "") -> bool:
    hay = f"{href} {item_id}".lower()
    return any(tok in hay for tok in _SKIP_DOC_TOKENS)


def _collect_epub_html_entries(zf: zipfile.ZipFile) -> list[str]:
    """Return ordered ZIP member paths for the book's reading spine."""
    names = zf.namelist()
    name_set = set(names)
    spine_paths: list[tuple[str, str]] = []

    if "META-INF/container.xml" in name_set:
        try:
            container = ET.fromstring(zf.read("META-INF/container.xml"))
            rootfile = container.find(f".//{_CONTAINER_NS}rootfile")
            if rootfile is None:
                for el in container.iter():
                    if el.tag.rsplit("}", 1)[-1] == "rootfile":
                        rootfile = el
                        break
            opf_path = (
                (rootfile.attrib.get("full-path") or "").strip()
                if rootfile is not None
                else ""
            )
            if opf_path and opf_path in name_set:
                opf = ET.fromstring(zf.read(opf_path))
                opf_dir = posixpath.dirname(opf_path)
                manifest: dict[str, tuple[str, str]] = {}
                for el in opf.iter():
                    if el.tag.rsplit("}", 1)[-1] == "item":
                        item_id = (el.attrib.get("id") or "").strip()
                        href = (el.attrib.get("href") or "").strip()
                        media_type = (el.attrib.get("media-type") or "").strip().lower()
                        if item_id and href:
                            clean_href = unquote(href.split("#", 1)[0])
                            resolved = (
                                posixpath.normpath(posixpath.join(opf_dir, clean_href))
                                if opf_dir
                                else posixpath.normpath(clean_href)
                            )
                            manifest[item_id] = (resolved, media_type)

                for el in opf.iter():
                    if el.tag.rsplit("}", 1)[-1] == "itemref":
                        idref = (el.attrib.get("idref") or "").strip()
                        if idref in manifest:
                            resolved, media_type = manifest[idref]
                            is_html = (
                                "html" in media_type
                                or resolved.lower().endswith((".xhtml", ".html", ".htm"))
                            )
                            if is_html and resolved in name_set:
                                spine_paths.append((resolved, idref))
        except Exception:
            spine_paths = []

    if not spine_paths:
        for name in sorted(names):
            if name.lower().endswith((".xhtml", ".html", ".htm")):
                spine_paths.append((name, ""))

    filtered = [
        path for path, item_id in spine_paths if not _is_front_or_back_matter(path, item_id)
    ]
    # If filtering removed almost everything (e.g. single-file EPUB named cover.xhtml), keep all.
    if filtered:
        return filtered
    return [path for path, _ in spine_paths]


def _normalize_token(raw: str) -> str:
    """Normalize a raw word token, stripping possessives and edge punctuation."""
    tok = raw.replace("’", "'").strip("'-")
    if tok.lower().endswith("'s"):
        tok = tok[:-2]
    elif tok.endswith("'"):
        tok = tok[:-1]
    return tok.strip("'-")


_CHAPTER_HEADING_RE = re.compile(
    r"^(?:chapter|prologue|epilogue|part|book|act|section|interlude)\b[\s\dIVXLCDM:.\-–—]*$",
    re.IGNORECASE,
)
_BOILERPLATE_PARAGRAPH_RE = re.compile(
    r"(?:copyright|all rights reserved|isbn[\s:-]*\d|first published|published by|"
    r"library of congress|printed in|typeset|cover design|www\.|https?://|"
    r"thank you for (?:reading|buying|downloading)|sign up for my newsletter|"
    r"this is a work of fiction|names, characters, places)",
    re.IGNORECASE,
)


def _trim_opening_excerpt(text: str, max_chars: int = 230) -> str:
    clean = " ".join((text or "").split()).strip()
    if len(clean) <= max_chars:
        return clean
    window = clean[:max_chars]
    # Prefer ending cleanly at a sentence boundary if one falls in the back half.
    sentence_ends = [m.end() for m in re.finditer(r"[.!?][\"”’']?(?:\s|$)", window)]
    for pos in reversed(sentence_ends):
        if pos >= max(75, int(max_chars * 0.52)):
            return window[:pos].strip()
    cut = window.rsplit(" ", 1)[0].rstrip(",;:-–—")
    return f"{cut}…" if cut else ""


def _is_narrative_opening_paragraph(para: str) -> bool:
    clean = " ".join(para.split()).strip()
    if len(clean) < 48:
        return False
    words = clean.split()
    if len(words) < 8:
        return False
    if _CHAPTER_HEADING_RE.match(clean):
        return False
    if _BOILERPLATE_PARAGRAPH_RE.search(clean):
        return False
    # Skip ALL-CAPS front-matter blocks (title pages, publisher imprints, etc.)
    alpha_chars = [ch for ch in clean if ch.isalpha()]
    if alpha_chars and sum(1 for ch in alpha_chars if ch.isupper()) / len(alpha_chars) > 0.72:
        return False
    # Require normal sentence punctuation so lists/TOCs don't slip through.
    if not any(ch in clean for ch in ".!?"):
        return False
    return True


def extract_epub_opening_excerpt_from_bytes(
    epub_bytes: bytes,
    *,
    max_chars: int = 230,
) -> str:
    """Pull a crisp first-page narrative excerpt (the author's actual voice) from an EPUB."""
    if not epub_bytes or not zipfile.is_zipfile(io.BytesIO(epub_bytes)):
        return ""
    try:
        with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
            entries = _collect_epub_html_entries(zf)
            for entry in entries[:8]:
                try:
                    raw_doc = zf.read(entry)
                except Exception:
                    continue
                text = _html_to_text(raw_doc)
                if not text:
                    continue
                raw_paragraphs = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
                picked: list[str] = []
                for para in raw_paragraphs[:40]:
                    if not _is_narrative_opening_paragraph(para):
                        if picked:
                            break
                        continue
                    picked.append(" ".join(para.split()))
                    joined = " ".join(picked)
                    if len(joined) >= 115 or len(picked) >= 2:
                        return _trim_opening_excerpt(joined, max_chars=max_chars)
                if picked:
                    return _trim_opening_excerpt(" ".join(picked), max_chars=max_chars)
    except Exception:
        return ""
    return ""


@lru_cache(maxsize=256)
def _cached_opening_excerpt(path_str: str, mtime_ns: int, max_chars: int) -> str:
    try:
        raw = Path(path_str).read_bytes()
    except OSError:
        return ""
    return extract_epub_opening_excerpt_from_bytes(raw, max_chars=max_chars)


def extract_epub_opening_excerpt(
    epub_path: Path | None,
    *,
    max_chars: int = 230,
) -> str:
    """Return a cached first-page prose excerpt from a local EPUB file."""
    if not epub_path:
        return ""
    try:
        st = epub_path.stat()
    except OSError:
        return ""
    if not epub_path.is_file() or st.st_size <= 0:
        return ""
    return _cached_opening_excerpt(str(epub_path), int(st.st_mtime_ns), max_chars)


def extract_epub_word_stats(
    epub_bytes: bytes,
    *,
    max_candidates: int = 120,
) -> dict[str, Any]:
    """Extract total word count and top raw content-word candidates from an EPUB."""
    if not epub_bytes or not zipfile.is_zipfile(io.BytesIO(epub_bytes)):
        raise ValueError("Invalid EPUB archive.")

    total_words = 0
    word_counts: Counter[str] = Counter()
    mid_sentence_caps: Counter[str] = Counter()
    mid_sentence_seen: Counter[str] = Counter()
    any_caps: Counter[str] = Counter()

    with zipfile.ZipFile(io.BytesIO(epub_bytes)) as zf:
        entries = _collect_epub_html_entries(zf)
        for entry in entries:
            try:
                raw_doc = zf.read(entry)
            except Exception:
                continue
            text = _html_to_text(raw_doc)
            if not text:
                continue

            for match in _TOKEN_RE.finditer(text):
                raw_tok = match.group(0)
                cleaned = _normalize_token(raw_tok)
                if len(cleaned) < 2:
                    continue
                lower = cleaned.lower()
                total_words += 1

                if len(lower) < 3 or lower in _STOPWORDS:
                    continue
                # Skip contractions that slipped through
                if "'" in lower and lower.split("'")[0] in _STOPWORDS:
                    continue

                word_counts[lower] += 1
                is_title_case = cleaned[0].isupper() and not cleaned.isupper()
                if is_title_case:
                    any_caps[lower] += 1

                prefix = text[max(0, match.start() - 6) : match.start()]
                at_sentence_start = match.start() == 0 or bool(_SENTENCE_END_RE.search(prefix))
                if not at_sentence_start:
                    mid_sentence_seen[lower] += 1
                    if is_title_case:
                        mid_sentence_caps[lower] += 1

    candidates: list[dict[str, Any]] = []
    for word, count in word_counts.most_common(max_candidates):
        mid_total = mid_sentence_seen[word]
        if mid_total >= 2:
            is_proper = (mid_sentence_caps[word] / mid_total) >= 0.7
        elif mid_total == 1:
            is_proper = mid_sentence_caps[word] == 1 and (any_caps[word] / count) >= 0.85
        else:
            is_proper = count >= 3 and (any_caps[word] / count) >= 0.85
        candidates.append(
            {
                "word": word,
                "count": count,
                "proper": is_proper,
            }
        )

    return {
        "total_words": total_words,
        "unique_words": len(word_counts),
        "raw_counts": dict(word_counts.most_common(max_candidates * 2)),
        "candidates": candidates,
    }


def _simple_stem(word: str) -> str:
    """Lightweight heuristic stemmer used only for the non-LLM fallback."""
    if len(word) <= 4:
        return word
    if word.endswith("ies") and len(word) > 5:
        return word[:-3] + "y"
    if word.endswith("ing") and len(word) > 6:
        base = word[:-3]
        if len(base) >= 3 and base[-1] == base[-2]:
            base = base[:-1]
        return base
    if word.endswith("ed") and len(word) > 5:
        base = word[:-2]
        if len(base) >= 3 and base[-1] == base[-2]:
            base = base[:-1]
        return base
    if word.endswith("es") and len(word) > 5 and word[-3] in "sxzho":
        return word[:-2]
    if word.endswith("s") and not word.endswith("ss") and len(word) > 4:
        return word[:-1]
    return word


def stats_need_member_counts(stats: dict[str, Any]) -> bool:
    """True when a stored breakdown predates per-word counts."""
    words = stats.get("words")
    if not isinstance(words, list):
        return False
    return any(
        isinstance(word, dict)
        and bool(word.get("members"))
        and not word.get("member_counts")
        for word in words
    )


def backfill_member_counts(
    stats: dict[str, Any],
    raw_counts: dict[str, int],
) -> dict[str, Any]:
    """Add per-word counts to older groupings using a fresh raw count pass."""
    words = stats.get("words")
    if not isinstance(words, list):
        return stats
    for word in words:
        if not isinstance(word, dict) or word.get("member_counts"):
            continue
        members = [str(m) for m in (word.get("members") or [])]
        counts = {
            member: int(raw_counts[member])
            for member in members
            if member in raw_counts
        }
        if counts:
            word["member_counts"] = counts
    return stats


def build_fallback_word_stats(
    extracted: dict[str, Any],
    *,
    limit: int = 20,
) -> dict[str, Any]:
    """Group and filter extracted candidates deterministically (no LLM needed)."""
    candidates: list[dict[str, Any]] = extracted.get("candidates") or []
    groups: dict[str, dict[str, Any]] = {}

    for item in candidates:
        word = str(item["word"])
        count = int(item["count"])
        is_proper = bool(item.get("proper"))
        if not is_proper and word in _FALLBACK_FICTION_FILLER:
            continue

        key = word if is_proper else _simple_stem(word)
        bucket = groups.get(key)
        if bucket is None:
            groups[key] = {
                "members": [(word, count)],
                "count": count,
                "proper": is_proper,
            }
        else:
            bucket["members"].append((word, count))
            bucket["count"] += count
            bucket["proper"] = bucket["proper"] or is_proper

    ranked: list[dict[str, Any]] = []
    for bucket in sorted(groups.values(), key=lambda g: g["count"], reverse=True)[:limit]:
        # Pick the shortest/most frequent member as the display label
        members_sorted = sorted(bucket["members"], key=lambda m: (-m[1], len(m[0])))
        lead_word = members_sorted[0][0]
        label = lead_word.capitalize() if bucket["proper"] else lead_word
        ranked.append(
            {
                "label": label,
                "count": bucket["count"],
                "category": "character" if bucket["proper"] else "word",
                "members": [m[0] for m in members_sorted],
                "member_counts": {m[0]: m[1] for m in members_sorted},
            }
        )

    return {
        "total_words": int(extracted.get("total_words") or 0),
        "unique_words": int(extracted.get("unique_words") or 0),
        "words": ranked,
        "summary": "",
        "llm_refined": False,
        "provider": "local",
        "updated_at": _now_iso(),
    }


def _merge_llm_groups(
    payload: Any,
    raw_counts: dict[str, int],
    *,
    total_words: int,
    unique_words: int,
    provider: str,
    limit: int = 24,
) -> dict[str, Any] | None:
    """Validate LLM grouping output and recompute exact counts from raw_counts."""
    if not isinstance(payload, dict):
        return None
    raw_words = payload.get("words")
    if not isinstance(raw_words, list) or not raw_words:
        return None

    claimed: set[str] = set()
    grouped: list[dict[str, Any]] = []

    for entry in raw_words:
        if not isinstance(entry, dict):
            continue
        label = str(entry.get("label") or "").strip()
        if not label:
            continue
        category = str(entry.get("category") or "word").strip().lower()
        if category not in _VALID_CATEGORIES:
            category = "word"

        members_raw = entry.get("members")
        if not isinstance(members_raw, list):
            members_raw = [label]

        valid_members: list[str] = []
        group_count = 0
        for m in members_raw:
            key = _normalize_token(str(m or "")).lower()
            if not key or key in claimed or key not in raw_counts:
                continue
            claimed.add(key)
            valid_members.append(key)
            group_count += int(raw_counts[key])

        # Also check if label itself is a raw word that wasn't listed in members
        if not valid_members:
            label_key = _normalize_token(label).lower()
            if label_key and label_key not in claimed and label_key in raw_counts:
                claimed.add(label_key)
                valid_members.append(label_key)
                group_count = int(raw_counts[label_key])

        if not valid_members or group_count <= 0:
            continue

        valid_members.sort(key=lambda w: raw_counts.get(w, 0), reverse=True)
        grouped.append(
            {
                "label": label[:40],
                "count": group_count,
                "category": category,
                "members": valid_members,
                "member_counts": {w: int(raw_counts.get(w, 0)) for w in valid_members},
            }
        )

    if not grouped:
        return None

    grouped.sort(key=lambda item: item["count"], reverse=True)
    summary = str(payload.get("summary") or "").strip()[:240]

    return {
        "total_words": total_words,
        "unique_words": unique_words,
        "words": grouped[:limit],
        "summary": summary,
        "llm_refined": True,
        "provider": provider,
        "updated_at": _now_iso(),
    }


async def refine_word_stats_with_llm(
    db: Database,
    *,
    book_title: str,
    book_author: str,
    extracted: dict[str, Any],
    limit: int = 24,
) -> dict[str, Any]:
    """Use the configured LLM to group related words and filter generic filler."""
    provider = resolve_llm_provider(db)
    if provider == "none":
        return build_fallback_word_stats(extracted, limit=limit)

    candidates = extracted.get("candidates") or []
    raw_counts: dict[str, int] = extracted.get("raw_counts") or {
        c["word"]: c["count"] for c in candidates
    }
    if not candidates:
        return build_fallback_word_stats(extracted, limit=limit)

    candidate_lines = [
        f"{c['word']}: {c['count']}" + (" [proper]" if c.get("proper") else "")
        for c in candidates[:120]
    ]

    system_prompt = (
        "You analyze raw word-frequency counts from a novel's full text to produce a "
        "delightful, accurate 'Most Mentioned Words' breakdown for a reader.\n"
        "Rules:\n"
        "1. Group closely related word forms and inflections together (e.g. "
        "whisper/whispered/whispering -> label 'whisper'; blood/bloody -> 'blood'; "
        "first name + nickname if clearly the same character only when both are listed).\n"
        "2. Drop boring generic narrative filler (e.g. looked, eyes, hand, head, voice, "
        "turned, walked, nodded, room, door, moment, back, time, face, smiled, sighed, "
        "asked, thought, knew) UNLESS a word is genuinely a signature motif of this book.\n"
        "3. Keep the 18 to 24 most interesting/defining groups: key characters, places, "
        "distinctive motifs, and recurring evocative words.\n"
        "4. Every entry in 'members' MUST be copied verbatim (lowercase) from the input list. "
        "Never invent words not in the input list, and never put the same input word in two groups.\n"
        "5. Classify each group's 'category' as one of: 'character', 'place', 'motif', 'word'.\n"
        "6. Include a punchy 1-sentence 'summary' capturing the book's vocabulary vibe.\n"
        "Return ONLY valid JSON with shape:\n"
        '{"summary": "...", "words": [{"label": "...", "category": "character|place|motif|word", "members": ["..."]}]}'
    )

    user_prompt = (
        f"Book: {book_title or 'Untitled'}"
        + (f" by {book_author}" if book_author else "")
        + f"\nTotal words: {extracted.get('total_words', 0):,}\n\n"
        "Top raw words (word: count):\n"
        + "\n".join(candidate_lines)
    )

    try:
        raw_reply = await _call_llm(db, provider, system_prompt, user_prompt)
        parsed = _extract_json_payload(raw_reply)
        merged = _merge_llm_groups(
            parsed,
            raw_counts,
            total_words=int(extracted.get("total_words") or 0),
            unique_words=int(extracted.get("unique_words") or 0),
            provider=provider,
            limit=limit,
        )
        if merged is not None:
            return merged
    except Exception as exc:
        logger.warning("LLM word-stats refinement failed (%s): %s", provider, exc)

    return build_fallback_word_stats(extracted, limit=limit)


def generate_initial_word_stats_sync(
    db: Database,
    book_id: int,
    epub_bytes: bytes,
) -> dict[str, Any] | None:
    """Fast synchronous pass run when an EPUB is saved so stats exist immediately."""
    try:
        extracted = extract_epub_word_stats(epub_bytes)
        stats = build_fallback_word_stats(extracted)
        db.set_book_word_stats(book_id, stats)
        return stats
    except Exception as exc:
        logger.warning("Initial EPUB word extraction failed for book %s: %s", book_id, exc)
        return None


async def analyze_and_save_book_words(
    db: Database,
    book_id: int,
    *,
    epub_bytes: bytes | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Extract word stats from a book's EPUB, optionally refine with LLM, and persist."""
    book = db.get_book(book_id)
    if not book:
        raise ValueError("Book not found.")

    if epub_bytes is None:
        rel_path = (book.get("epub_path") or "").strip()
        path = saved_epub_path(rel_path)
        if not path or not path.is_file():
            raise FileNotFoundError("No saved EPUB file for this book.")
        epub_bytes = await asyncio.to_thread(path.read_bytes)

    extracted = await asyncio.to_thread(extract_epub_word_stats, epub_bytes)
    if use_llm:
        stats = await refine_word_stats_with_llm(
            db,
            book_title=book.get("title") or "",
            book_author=book.get("author") or "",
            extracted=extracted,
        )
    else:
        stats = build_fallback_word_stats(extracted)

    db.set_book_word_stats(book_id, stats)
    return stats


def is_word_analysis_pending(book_id: int) -> bool:
    task = _PENDING_TASKS.get(book_id)
    return task is not None and not task.done()


def schedule_book_word_analysis(db: Database, book_id: int) -> bool:
    """Kick off background LLM word refinement if an event loop is running."""
    if resolve_llm_provider(db) == "none":
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False

    existing = _PENDING_TASKS.get(book_id)
    if existing is not None and not existing.done():
        return True

    async def _runner() -> None:
        try:
            await analyze_and_save_book_words(db, book_id, use_llm=True)
        except Exception as exc:
            logger.warning("Background word analysis failed for book %s: %s", book_id, exc)
        finally:
            if _PENDING_TASKS.get(book_id) is asyncio.current_task():
                _PENDING_TASKS.pop(book_id, None)

    _PENDING_TASKS[book_id] = loop.create_task(_runner())
    return True


def schedule_unrefined_epub_word_analyses(db: Database, *, limit: int = 20) -> int:
    """Queue background LLM refinement for EPUBs that only have local fallback stats."""
    global _UNREFINED_BATCH_TASK
    if resolve_llm_provider(db) == "none":
        return 0
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return 0

    if _UNREFINED_BATCH_TASK is not None and not _UNREFINED_BATCH_TASK.done():
        return 0

    targets: list[int] = []
    for book in db.list_books(limit=5000):
        if not book.get("has_epub"):
            continue
        bid = int(book["id"])
        if is_word_analysis_pending(bid):
            continue
        existing = db.get_book_word_stats(bid)
        if existing and existing.get("llm_refined"):
            continue
        targets.append(bid)
        if len(targets) >= limit:
            break

    if not targets:
        return 0

    async def _batch_runner() -> None:
        for bid in targets:
            try:
                await analyze_and_save_book_words(db, bid, use_llm=True)
            except Exception as exc:
                logger.warning("Batch word analysis failed for book %s: %s", bid, exc)
            finally:
                if _PENDING_TASKS.get(bid) is asyncio.current_task():
                    _PENDING_TASKS.pop(bid, None)

    task = loop.create_task(_batch_runner())
    _UNREFINED_BATCH_TASK = task
    for bid in targets:
        _PENDING_TASKS[bid] = task
    return len(targets)
