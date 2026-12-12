"""Detection/normalisation of the ``code`` parameter accepted by /api/fetch-epub.

A book code may be an ISBN-10/13, an MD5-length hex record id, a numeric
record id, or an ASIN.  Detection is purely syntactic so a mirror source can
choose a direct lookup URL before falling back to title search.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

CodeType = Literal["isbn13", "isbn10", "md5", "numeric_id", "asin", "unknown"]


@dataclass(frozen=True)
class BookCode:
    raw: str
    value: str  # normalised value (hyphens stripped for ISBN/ASIN/ids)
    kind: CodeType


def _clean(raw: str) -> str:
    return re.sub(r"[\s\-]", "", (raw or "").strip())


def detect_book_code(raw: str) -> BookCode:
    """Classify a user-supplied book code. Never raises; unknown stays unknown."""
    original = (raw or "").strip()
    cleaned = _clean(original)
    if not cleaned:
        return BookCode(raw=original, value="", kind="unknown")

    upper = cleaned.upper()

    # MD5 / hash-length hex record ids (e.g. Anna's Archive md5s).
    if re.fullmatch(r"[0-9a-fA-F]{32}", cleaned):
        return BookCode(raw=original, value=cleaned.lower(), kind="md5")
    if re.fullmatch(r"[0-9a-fA-F]{40}", cleaned):  # SHA-1 length, treat like md5
        return BookCode(raw=original, value=cleaned.lower(), kind="md5")

    # ISBN-13 / ISBN-10 (check before ASIN: ISBN-10 is also 10 chars).
    if re.fullmatch(r"\d{13}", cleaned) and cleaned[:3] in {"978", "979"}:
        return BookCode(raw=original, value=cleaned, kind="isbn13")
    if re.fullmatch(r"\d{9}[\dXx]", cleaned):
        return BookCode(raw=original, value=upper, kind="isbn10")

    # ASINs are 10 alphanumeric chars, often starting with B0.
    if re.fullmatch(r"[A-Za-z0-9]{10}", cleaned) and any(c.isalpha() for c in cleaned):
        # An all-digit 10-char string was handled as ISBN-10 above only if it
        # fits; anything else alphanumeric of length 10 is treated as ASIN.
        return BookCode(raw=original, value=upper, kind="asin")

    # Bare numeric record ids (common Z-Lib style ids).
    if re.fullmatch(r"\d{1,12}", cleaned):
        return BookCode(raw=original, value=cleaned, kind="numeric_id")

    if re.fullmatch(r"\d{13}", cleaned):
        return BookCode(raw=original, value=cleaned, kind="isbn13")

    return BookCode(raw=original, value=cleaned, kind="unknown")


def code_matches_identifiers(code: BookCode, identifiers: list[str]) -> bool:
    """True if any EPUB identifier normalises to the supplied code value."""
    if not code.value:
        return False
    target = _clean(code.value).lower()
    for ident in identifiers or []:
        cand = _clean(re.sub(r"^(urn:(isbn|asin|md5):)", "", ident.strip(), flags=re.I)).lower()
        if cand and cand == target:
            return True
        # ISBNs sometimes appear with a prefix/suffix inside a URN.
        if target and target in cand:
            return True
    return False
