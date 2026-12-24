"""Structural EPUB validation (no third-party dependencies).

Checks, in order:
1. payload is a non-empty ZIP archive,
2. first entry is ``mimetype``, stored uncompressed, with the exact
   ``application/epub+zip`` payload (EPUB spec requirement),
3. ``META-INF/container.xml`` exists, parses, and points at an OPF rootfile
   that exists in the archive,
4. the OPF parses; ``dc:title`` / ``dc:creator`` / ``dc:identifier`` /
   ``dc:language`` are extracted for downstream title/author/code/language
   matching.
"""

from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from urllib.parse import unquote

EPUB_MIMETYPE = b"application/epub+zip"
MAX_EPUB_BYTES = 200 * 1024 * 1024  # 200 MiB sanity ceiling

_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
_OPF_NS = "{http://www.idpf.org/2007/opf}"
_DC_NS = "{http://purl.org/dc/elements/1.1/}"

# EPUB font-obfuscation algorithms are NOT content DRM.
_FONT_OBFUSCATION_ALGORITHMS = frozenset(
    {
        "http://www.idpf.org/2008/embedding",
        "http://ns.adobe.com/pdf/enc#RC",
    }
)


def _zip_has_drm(zf: zipfile.ZipFile, names: list[str]) -> bool:
    """Return True if an open EPUB archive encrypts content beyond font obfuscation."""
    enc_entry = _resolve_zip_entry(names, "META-INF/encryption.xml", strict=False)
    if enc_entry is None:
        return False
    try:
        raw = zf.read(enc_entry)
    except Exception:
        return False
    if not raw.strip():
        return False
    try:
        root = ET.fromstring(raw)
    except Exception:
        return b"aes128-cbc" in raw.lower() or b"http://ns.adobe.com/adept" in raw.lower()

    for elem in root.iter():
        if elem.tag.rsplit("}", 1)[-1] != "EncryptedData":
            continue
        alg = ""
        for child in elem:
            if child.tag.rsplit("}", 1)[-1] == "EncryptionMethod":
                alg = (child.attrib.get("Algorithm") or "").strip()
                break
        if alg not in _FONT_OBFUSCATION_ALGORITHMS:
            return True
    return False


def has_adobe_drm(data: bytes) -> bool:
    """Return True if raw EPUB bytes contain Adobe ADEPT (or other non-font) content DRM."""
    if not data or not zipfile.is_zipfile(io.BytesIO(data)):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return _zip_has_drm(zf, zf.namelist())
    except Exception:
        return False


@dataclass(frozen=True)
class EpubValidation:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    title: str = ""
    creator: str = ""
    description: str = ""
    language: str = ""
    languages: list[str] = field(default_factory=list)
    identifiers: list[str] = field(default_factory=list)
    opf_path: str = ""
    entry_count: int = 0
    size_bytes: int = 0
    has_drm: bool = False


def _texts(root: ET.Element, local: str) -> list[str]:
    out: list[str] = []
    for el in root.iter():
        tag = el.tag
        if tag == f"{_DC_NS}{local}" or tag.rsplit("}", 1)[-1] == local:
            text = "".join(el.itertext()).strip()
            if text:
                out.append(text)
    return out


def _resolve_zip_entry(names: list[str], target: str, *, strict: bool) -> str | None:
    """Resolve a path inside a ZIP archive, with tolerant fallbacks when strict=False."""
    if target in names:
        return target
    if strict:
        return None
    normalized = target.replace("\\", "/").lstrip("/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    candidates = [normalized]
    unquoted = unquote(normalized)
    if unquoted != normalized:
        candidates.append(unquoted)
    for cand in candidates:
        if cand in names:
            return cand
    lower_map = {name.replace("\\", "/").lstrip("/").lower(): name for name in names}
    for cand in candidates:
        found = lower_map.get(cand.lower())
        if found is not None:
            return found
    return None


def validate_epub(data: bytes, *, strict: bool = True) -> EpubValidation:
    """Validate raw EPUB bytes structurally. Never raises.

    When ``strict=True`` (default, used for untrusted external mirrors), the
    EPUB spec's ``mimetype`` ordering/compression rules are enforced as errors.
    When ``strict=False`` (used for user-uploaded or local-folder imports),
    real-world EPUBs repacked by Calibre, Apple Books, or OS zip tools are
    accepted as long as they are valid ZIP containers with a parseable
    ``META-INF/container.xml`` and OPF rootfile.
    """
    errors: list[str] = []
    warnings: list[str] = []
    title = ""
    creator = ""
    description = ""
    language = ""
    languages: list[str] = []
    identifiers: list[str] = []
    opf_path = ""
    entry_count = 0
    size = len(data or b"")

    if not data:
        return EpubValidation(valid=False, errors=["EPUB payload is empty."], size_bytes=0)
    if size > MAX_EPUB_BYTES:
        errors.append(f"EPUB payload exceeds the {MAX_EPUB_BYTES // (1024 * 1024)} MiB limit.")
    if not zipfile.is_zipfile(io.BytesIO(data)):
        errors.append("Payload is not a ZIP archive (EPUBs are ZIP containers).")
        return EpubValidation(valid=False, errors=errors, warnings=warnings, size_bytes=size)

    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except Exception as exc:  # pragma: no cover - is_zipfile already gated this
        errors.append(f"Cannot open ZIP archive: {exc}")
        return EpubValidation(valid=False, errors=errors, warnings=warnings, size_bytes=size)

    with zf:
        names = zf.namelist()
        entry_count = len(names)
        if not names:
            errors.append("EPUB archive contains no entries.")
            return EpubValidation(valid=False, errors=errors, size_bytes=size, entry_count=0)

        # 1. mimetype check (strict requires first entry, uncompressed, exact content;
        #    non-strict tolerates re-zipped EPUBs where mimetype moved, was compressed,
        #    or was omitted, while still rejecting a bogus mimetype payload).
        mime_entry = _resolve_zip_entry(names, "mimetype", strict=strict)
        if strict:
            if names[0] != "mimetype":
                errors.append("First ZIP entry is not 'mimetype'; this is not a spec-compliant EPUB.")
            else:
                info = zf.getinfo("mimetype")
                if info.compress_type != zipfile.ZIP_STORED:
                    errors.append("'mimetype' entry is compressed; EPUB requires it stored uncompressed.")
                try:
                    mime = zf.read("mimetype")
                except Exception as exc:
                    errors.append(f"Cannot read 'mimetype' entry: {exc}")
                    mime = b""
                if mime.strip() != EPUB_MIMETYPE:
                    errors.append(f"'mimetype' entry has unexpected content: {mime[:40]!r}.")
                if b"\n" in mime:
                    warnings.append("'mimetype' entry contains a newline.")
        elif mime_entry is not None:
            if names[0] != mime_entry:
                warnings.append("First ZIP entry is not 'mimetype'.")
            info = zf.getinfo(mime_entry)
            if info.compress_type != zipfile.ZIP_STORED:
                warnings.append("'mimetype' entry is compressed.")
            try:
                mime = zf.read(mime_entry)
            except Exception as exc:
                warnings.append(f"Cannot read 'mimetype' entry: {exc}")
                mime = b""
            if mime and mime.strip() != EPUB_MIMETYPE:
                errors.append(f"'mimetype' entry has unexpected content: {mime[:40]!r}.")
            if b"\n" in mime:
                warnings.append("'mimetype' entry contains a newline.")
        else:
            warnings.append("'mimetype' entry is missing.")

        # 2. container.xml -> OPF rootfile.
        container_entry = _resolve_zip_entry(names, "META-INF/container.xml", strict=strict)
        if container_entry is None:
            errors.append("META-INF/container.xml is missing.")
            return EpubValidation(
                valid=False, errors=errors, warnings=warnings,
                title=title, creator=creator, identifiers=identifiers,
                entry_count=entry_count, size_bytes=size,
            )
        try:
            container = ET.fromstring(zf.read(container_entry))
        except Exception as exc:
            errors.append(f"META-INF/container.xml does not parse: {exc}")
            return EpubValidation(
                valid=False, errors=errors, warnings=warnings,
                entry_count=entry_count, size_bytes=size,
            )

        rootfile = container.find(f".//{_CONTAINER_NS}rootfile")
        if rootfile is None:  # namespace-agnostic fallback
            for el in container.iter():
                if el.tag.rsplit("}", 1)[-1] == "rootfile":
                    rootfile = el
                    break
        opf_path = (rootfile.attrib.get("full-path") or "").strip() if rootfile is not None else ""
        opf_entry = _resolve_zip_entry(names, opf_path, strict=strict) if opf_path else None
        if not opf_path:
            errors.append("container.xml declares no OPF rootfile (full-path).")
        elif opf_entry is None:
            errors.append(f"OPF rootfile '{opf_path}' declared in container.xml is missing from the archive.")
            opf_path = opf_path  # keep for diagnostics
        else:
            opf_path = opf_entry
            try:
                opf = ET.fromstring(zf.read(opf_entry))
            except Exception as exc:
                errors.append(f"OPF '{opf_path}' does not parse: {exc}")
                opf = None
            if opf is not None:
                titles = _texts(opf, "title")
                creators = _texts(opf, "creator")
                title = titles[0] if titles else ""
                # Creators may repeat; join distinct values.
                seen: list[str] = []
                for c in creators:
                    if c not in seen:
                        seen.append(c)
                creator = ", ".join(seen)
                descriptions = _texts(opf, "description")
                description = max(descriptions, key=len) if descriptions else ""
                raw_languages = _texts(opf, "language")
                seen_langs: list[str] = []
                for lang in raw_languages:
                    if lang not in seen_langs:
                        seen_langs.append(lang)
                languages = seen_langs
                language = languages[0] if languages else ""
                identifiers = _texts(opf, "identifier")
                if not title:
                    warnings.append("OPF metadata has no dc:title.")
                if not creator:
                    warnings.append("OPF metadata has no dc:creator.")

        has_drm = _zip_has_drm(zf, names)

    return EpubValidation(
        valid=not errors,
        errors=errors,
        warnings=warnings,
        title=title,
        creator=creator,
        description=description,
        language=language,
        languages=languages,
        identifiers=identifiers,
        opf_path=opf_path,
        entry_count=entry_count,
        size_bytes=size,
        has_drm=has_drm,
    )
