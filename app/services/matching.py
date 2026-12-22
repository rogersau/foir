"""Strict-but-tolerant title/author matching used to reject wrong-book downloads."""

from __future__ import annotations

import difflib
import re
import unicodedata

_STOPWORDS = {"the", "a", "an", "and", "of", "to", "in", "for", "with", "on", "by"}
_LEADING_ARTICLES = ("the ", "a ", "an ")
_AUTHOR_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "phd", "md"}
_NOBILIARY_PARTICLES = {
    "al",
    "da",
    "de",
    "del",
    "della",
    "di",
    "du",
    "el",
    "la",
    "le",
    "mac",
    "mc",
    "saint",
    "san",
    "st",
    "van",
    "von",
}

# Minimum individual scores for strict matching.
MIN_TITLE_SCORE = 0.65
MIN_AUTHOR_SCORE = 0.65

# Combined score bar for /api/fetch-epub to accept a download as the requested book.
STRICT_MATCH_THRESHOLD = 0.65

_SUBTITLE_SPLIT_RE = re.compile(r"\s*(?::|\(|\[|\s[-–—]\s)")
_AUTHOR_PRIMARY_SPLIT_RE = re.compile(
    r"\s*(?:;|&|\band\b|/|\||\n)\s*", re.IGNORECASE
)


def _ascii_fold(text: str) -> str:
    return (
        unicodedata.normalize("NFKD", text or "")
        .encode("ascii", "ignore")
        .decode("ascii")
    )


def normalize_text(text: str) -> str:
    folded = _ascii_fold(text).lower()
    return re.sub(r"[^a-z0-9]+", " ", folded).strip()


def token_set(text: str) -> set[str]:
    return {t for t in normalize_text(text).split() if t and t not in _STOPWORDS}


def _containment(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def text_score(query: str, candidate: str) -> float:
    """0..1 similarity: max of token containment and character similarity."""
    if not query.strip():
        return 0.0
    if not candidate.strip():
        return 0.0
    contain = _containment(token_set(query), token_set(candidate))
    ratio = difflib.SequenceMatcher(
        None, normalize_text(query), normalize_text(candidate)
    ).ratio()
    return max(contain, ratio)


def _canonical_title(text: str) -> str:
    norm = normalize_text(text)
    for article in _LEADING_ARTICLES:
        if norm.startswith(article):
            return norm[len(article) :]
    return norm


def _main_title(text: str) -> str:
    raw = (text or "").strip()
    if not raw:
        return ""
    parts = _SUBTITLE_SPLIT_RE.split(raw, maxsplit=1)
    return (parts[0] if parts else raw).strip()


def title_score(query_title: str, candidate_title: str) -> float:
    """Book-title similarity in [0, 1].

    Tolerates leading articles, ``&`` vs ``and``, subtitles/series suffixes
    (``Gild`` vs ``Gild (The Plated Prisoner Series Book 1)``), and series
    prefixes (``The Mistake`` vs ``Off-Campus 02 The Mistake``), while
    rejecting distinct books that merely share a single word or short spelling
    (``Dune`` vs ``Dune Messiah``, ``Gild`` vs ``Gold``, ``Powerless`` vs
    ``Powerful``).
    """
    q_raw = (query_title or "").strip()
    c_raw = (candidate_title or "").strip()
    if not q_raw or not c_raw:
        return 0.0

    q_norm = normalize_text(q_raw)
    c_norm = normalize_text(c_raw)
    if not q_norm or not c_norm:
        return 0.0

    q_canon = _canonical_title(q_raw)
    c_canon = _canonical_title(c_raw)
    if q_norm == c_norm or q_canon == c_canon:
        return 1.0

    # Subtitle / series suffix on the candidate (e.g. "Gild" vs
    # "Gild (The Plated Prisoner Series Book 1)" or "Powerful: TikTok...").
    c_main_canon = _canonical_title(_main_title(c_raw))
    if c_main_canon and (c_main_canon == q_canon or c_main_canon == q_norm):
        return 0.98

    # Query already includes a subtitle and candidate adds a trailing series tag
    # (e.g. "Gidget: An MM MC Romance" vs "Gidget: An MM MC Romance (Series Book 6)").
    if c_raw.lower().startswith(q_raw.lower()):
        rem = c_raw[len(q_raw) :].lstrip()
        if rem[:1] in ":([-–—":
            return 0.98
    if c_norm.startswith(q_norm + " "):
        # Check if the raw candidate has a delimiter right after the query words.
        q_words = q_norm.split()
        raw_folded = _ascii_fold(c_raw).lower()
        pattern = r"^\s*" + r"[^a-z0-9]+".join(re.escape(w) for w in q_words) + r"\s*([:(\[\-–—])"
        if re.search(pattern, raw_folded):
            return 0.98

    # Series prefix separated by an explicit dash (e.g. "Chestnut Springs 02 - Heartless").
    for sep in (" - ", " – ", " — "):
        if sep in c_raw:
            tail_canon = _canonical_title(c_raw.rsplit(sep, 1)[-1])
            if tail_canon and (tail_canon == q_canon or tail_canon == q_norm):
                return 0.95

    # Series prefix before a multi-word title (e.g. "Off-Campus 02 The Mistake",
    # "Crescent: City House of Flame and Shadow").
    if len(q_norm.split()) >= 2 and c_norm.endswith(" " + q_norm):
        return 0.95
    if len(q_canon.split()) >= 2 and c_norm.endswith(" " + q_canon):
        return 0.95

    q_toks = token_set(q_raw)
    c_toks = token_set(c_raw)
    if q_toks and c_toks and q_toks == c_toks:
        return 0.96

    # Token containment is safe when the shorter title has at least 2 substantive
    # tokens (prevents single-word "Dune" matching "Dune Messiah").
    contain = 0.0
    if q_toks and c_toks and min(len(q_toks), len(c_toks)) >= 2:
        contain = _containment(q_toks, c_toks)
        # If query has a subtitle/colon (e.g. "Star Wars: A New Hope"), don't
        # let a shorter base title match a completely different subtitle.
        if ":" in q_raw and ":" in c_raw:
            q_sub = q_raw.split(":", 1)[1].strip()
            c_sub = c_raw.split(":", 1)[1].strip()
            if q_sub and c_sub and not (token_set(q_sub) & token_set(c_sub)):
                contain *= 0.5

    ratio = difflib.SequenceMatcher(None, q_canon, c_canon).ratio()
    # Single-word titles like "Gild" vs "Gold" or "Kade" vs "Kane" have a 0.75
    # char ratio despite being completely different words; require >= 0.85 for
    # single-word fuzzy matches.
    if len(q_canon.split()) == 1 and len(c_canon.split()) == 1 and q_canon != c_canon:
        if ratio < 0.85:
            ratio *= 0.6

    return max(contain, ratio)


def _norm_author_tokens(name: str) -> list[str]:
    folded = _ascii_fold(name).lower()
    # Collapse intra-word apostrophes so "O'Brien" == "OBrien".
    folded = re.sub(r"(?<=[a-z])['’](?=[a-z])", "", folded)
    tokens = [t for t in re.sub(r"[^a-z0-9]+", " ", folded).split() if t]
    while len(tokens) > 1 and tokens[-1] in _AUTHOR_SUFFIXES:
        tokens.pop()
    return tokens


def _looks_like_surname_part(part: str) -> bool:
    toks = _norm_author_tokens(part)
    if not toks:
        return False
    if len(toks) == 1:
        return len(toks[0]) >= 2
    return len(toks) == 2 and toks[0] in _NOBILIARY_PARTICLES and len(toks[1]) >= 2


def _looks_like_given_part(part: str) -> bool:
    toks = _norm_author_tokens(part)
    return 1 <= len(toks) <= 3


def _split_authors(raw: str) -> list[str]:
    """Split an author string into individual ``First Last`` author names."""
    text = (raw or "").strip()
    if not text:
        return []

    primary_parts = [p.strip() for p in _AUTHOR_PRIMARY_SPLIT_RE.split(text) if p.strip()]
    # Handle shared-surname pairs like "Krista & Becca Ritchie".
    for idx in range(len(primary_parts) - 1):
        cur_toks = _norm_author_tokens(primary_parts[idx])
        nxt_toks = _norm_author_tokens(primary_parts[idx + 1])
        if (
            "," not in primary_parts[idx]
            and "," not in primary_parts[idx + 1]
            and len(cur_toks) == 1
            and len(nxt_toks) >= 2
        ):
            primary_parts[idx] = f"{primary_parts[idx]} {nxt_toks[-1]}"

    authors: list[str] = []
    for seg in primary_parts:
        if "," not in seg:
            authors.append(seg)
            continue
        parts = [p.strip() for p in seg.split(",") if p.strip()]
        if len(parts) == 1:
            authors.append(parts[0])
        elif len(parts) == 2:
            p0, p1 = parts
            if _looks_like_surname_part(p0) and _looks_like_given_part(p1):
                # Reversed single author: "Maas, Sarah J." / "Webster, K." / "Le Guin, Ursula K."
                authors.append(f"{p1} {p0}")
            else:
                # Two authors: "Caroline Peckham, Susanne Valenti" / "K.L. Middleton, Cassie Alexandra"
                authors.extend([p0, p1])
        else:
            # 3+ comma-separated parts: detect alternating "Last, First, Last, First"
            # (e.g. "Alexandra, Cassie, Middleton, K.L." or "Saman, Julie, Saman, J.")
            if (
                len(parts) % 2 == 0
                and all(_looks_like_surname_part(parts[i]) for i in range(0, len(parts), 2))
                and all(_looks_like_given_part(parts[i + 1]) for i in range(0, len(parts), 2))
            ):
                for i in range(0, len(parts), 2):
                    authors.append(f"{parts[i + 1]} {parts[i]}")
            else:
                authors.extend(parts)

    return authors


def _given_tokens_match(g1: str, g2: str) -> float:
    """Compare two single given-name/initial tokens."""
    if not g1 or not g2:
        return 0.0
    if g1 == g2:
        return 1.0
    if len(g1) == 1 and g2.startswith(g1):
        return 0.90
    if len(g2) == 1 and g1.startswith(g2):
        return 0.90
    if len(g1) >= 3 and len(g2) >= 3:
        ratio = difflib.SequenceMatcher(None, g1, g2).ratio()
        if ratio >= 0.80:
            return ratio
    return 0.0


def _joined_initials_match(short_tok: str, other_given: list[str]) -> bool:
    """Match joined initials like 'jk' against ['j', 'k'] or ['joanne', 'k']."""
    if not (2 <= len(short_tok) <= 3 and short_tok.isalpha()):
        return False
    if len(other_given) < len(short_tok):
        return False
    return all(other_given[i].startswith(ch) for i, ch in enumerate(short_tok))


def _given_score(ga: list[str], gb: list[str]) -> float:
    if not ga or not gb:
        return 0.0
    if ga == gb or "".join(ga) == "".join(gb):
        return 1.0

    # Joined initials vs separate initials/names ("JK" vs "J. K." / "Joanne K.")
    if len(ga) == 1 and _joined_initials_match(ga[0], gb):
        return 0.95
    if len(gb) == 1 and _joined_initials_match(gb[0], ga):
        return 0.95

    primary = _given_tokens_match(ga[0], gb[0])
    if primary == 0.0:
        # Tolerate dropped leading initial when middle name is used as primary
        # (e.g. "F. Scott Fitzgerald" vs "Scott Fitzgerald").
        if len(ga) >= 2 and len(ga[0]) == 1 and _given_tokens_match(ga[1], gb[0]) >= 0.9:
            return 0.85
        if len(gb) >= 2 and len(gb[0]) == 1 and _given_tokens_match(ga[0], gb[1]) >= 0.9:
            return 0.85
        return 0.25

    # If both sides explicitly provide a second given token / middle initial,
    # a direct conflict ("K.A. Tucker" vs "K.B. Tucker") should fail.
    if len(ga) >= 2 and len(gb) >= 2:
        sec = _given_tokens_match(ga[1], gb[1])
        if sec == 0.0:
            return 0.35

    return primary


def _name_splits(tokens: list[str]) -> list[tuple[list[str], str, bool]]:
    """Return candidate (given_tokens, surname, is_flipped) decompositions."""
    splits: list[tuple[list[str], str, bool]] = [(tokens[:-1], tokens[-1], False)]
    if len(tokens) >= 3 and len(tokens[-2]) >= 2:
        splits.append((tokens[:-2], tokens[-2] + tokens[-1], False))
    # Comma-less reversed "Last First" (e.g. "Webster K" from a filename).
    if len(tokens[0]) >= 2 and len(tokens) <= 3:
        splits.append((tokens[1:], tokens[0], True))
    return splits


def _single_author_score(a_raw: str, b_raw: str) -> float:
    ta = _norm_author_tokens(a_raw)
    tb = _norm_author_tokens(b_raw)
    if not ta or not tb:
        return 0.0
    if ta == tb or "".join(ta) == "".join(tb):
        return 1.0
    if set(ta) == set(tb) and any(len(t) >= 2 for t in ta):
        return 0.98

    # Single-token author (mononym like "Plato" or surname-only query "Austen").
    if len(ta) == 1 and len(tb) == 1:
        if len(ta[0]) < 2 or len(tb[0]) < 2:
            return 0.0
        ratio = difflib.SequenceMatcher(None, ta[0], tb[0]).ratio()
        return ratio if ratio >= 0.85 else 0.0

    if len(ta) == 1 or len(tb) == 1:
        solo, multi = (ta[0], tb) if len(ta) == 1 else (tb[0], ta)
        if len(solo) < 2:
            return 0.0
        surnames = [multi[-1]]
        if len(multi) >= 3:
            surnames.append(multi[-2] + multi[-1])
        for sn in surnames:
            if solo == sn:
                return 0.80
            if len(sn) >= 3 and difflib.SequenceMatcher(None, solo, sn).ratio() >= 0.88:
                return 0.78
        return 0.0

    best = 0.0
    for ga, sa, flipped_a in _name_splits(ta):
        for gb, sb, flipped_b in _name_splits(tb):
            # Never flip both sides simultaneously (would treat shared first
            # names as shared surnames).
            if flipped_a and flipped_b:
                continue
            if len(sa) < 2 or len(sb) < 2:
                continue
            sn_sim = (
                1.0
                if sa == sb
                else difflib.SequenceMatcher(None, sa, sb).ratio()
            )
            if sn_sim < 0.85:
                continue
            g_sim = _given_score(ga, gb)
            score = min(sn_sim, g_sim)
            if score > best:
                best = score
    return best


def author_score(query_author: str, candidate_author: str) -> float:
    """Author similarity in [0, 1].

    Handles ``Last, First`` inversion, initials vs full names, co-authors,
    diacritics, and spacing variants while strictly rejecting different
    surnames (even if they share an initial like ``K.B. Ritchie`` vs
    ``Webster, K.``) and different first names sharing a surname (like
    ``Frank Herbert`` vs ``Brian Herbert``).
    """
    q_authors = _split_authors(query_author)
    c_authors = _split_authors(candidate_author)
    if not q_authors or not c_authors:
        return 0.0

    best = 0.0
    for qa in q_authors:
        for ca in c_authors:
            score = _single_author_score(qa, ca)
            if score > best:
                best = score
                if best >= 1.0:
                    return 1.0
    return best


def authors_match(
    query_author: str,
    candidate_author: str,
    threshold: float = MIN_AUTHOR_SCORE,
) -> bool:
    """Return True if candidate_author plausibly names the same author(s).

    If either side is blank, returns True so author-less lookups aren't blocked.
    """
    if not (query_author or "").strip() or not (candidate_author or "").strip():
        return True
    return author_score(query_author, candidate_author) >= threshold


def match_score(
    query_title: str,
    query_author: str,
    candidate_title: str,
    candidate_author: str = "",
) -> float:
    """Combined strict-match score in [0, 1].

    Both title and author (when supplied on both sides) must independently
    clear their minimum bars; a clear author mismatch always sinks an
    otherwise identical title below ``MIN_CANDIDATE_SCORE`` and
    ``STRICT_MATCH_THRESHOLD``, and a matching author never drags a different
    title over the threshold.
    """
    t_score = title_score(query_title, candidate_title)
    if (query_author or "").strip() and (candidate_author or "").strip():
        a_score = author_score(query_author, candidate_author)
        if a_score < MIN_AUTHOR_SCORE:
            return min(0.35, a_score)
        if t_score < MIN_TITLE_SCORE:
            return min(t_score, 0.7 * t_score + 0.3 * a_score)
        return 0.7 * t_score + 0.3 * a_score
    return t_score


def passes_strict_match(
    query_title: str,
    query_author: str,
    candidate_title: str,
    candidate_author: str = "",
    threshold: float = STRICT_MATCH_THRESHOLD,
) -> bool:
    if not (query_title or "").strip():
        return True  # code-only lookup: identifier check happens elsewhere
    t_score = title_score(query_title, candidate_title)
    if t_score < threshold:
        return False
    if (query_author or "").strip() and (candidate_author or "").strip():
        if author_score(query_author, candidate_author) < MIN_AUTHOR_SCORE:
            return False
    return match_score(query_title, query_author, candidate_title, candidate_author) >= threshold
