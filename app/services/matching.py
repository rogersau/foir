"""Fuzzy title/author matching used to reject wrong-edition downloads."""

from __future__ import annotations

import difflib
import re

_STOPWORDS = {"the", "a", "an", "and", "of", "to", "in", "for", "with", "on", "by"}


def normalize_text(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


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


def match_score(
    query_title: str,
    query_author: str,
    candidate_title: str,
    candidate_author: str = "",
) -> float:
    """Combined strict-match score in [0, 1].

    Author is only weighted when both sides supply one; otherwise the
    score is title-only so author-less requests are not penalised.
    """
    title_score = text_score(query_title, candidate_title)
    if query_author.strip() and candidate_author.strip():
        author_score = text_score(query_author, candidate_author)
        # A clear author mismatch should sink an otherwise identical title
        # (e.g. same title, different writer), so weight it non-trivially.
        return 0.7 * title_score + 0.3 * author_score
    return title_score


# Title must clear this bar (with author weighting applied in match_score)
# for /api/fetch-epub to accept a download as the requested book.
STRICT_MATCH_THRESHOLD = 0.65


def passes_strict_match(
    query_title: str,
    query_author: str,
    candidate_title: str,
    candidate_author: str = "",
    threshold: float = STRICT_MATCH_THRESHOLD,
) -> bool:
    if not query_title.strip():
        return True  # code-only lookup: identifier check happens elsewhere
    return match_score(query_title, query_author, candidate_title, candidate_author) >= threshold
