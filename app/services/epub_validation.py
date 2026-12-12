"""Structural EPUB validation (no third-party dependencies).

Checks, in order:
1. payload is a non-empty ZIP archive,
2. first entry is ``mimetype``, stored uncompressed, with the exact
   ``application/epub+zip`` payload (EPUB spec requirement),
3. ``META-INF/container.xml`` exists, parses, and points at an OPF rootfile
   that exists in the archive,
4. the OPF parses; ``dc:title`` / ``dc:creator`` / ``dc:identifier`` are
   extracted for downstream title/author/code matching.
"""

from __future__ import annotations

import io
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

EPUB_MIMETYPE = b"application/epub+zip"
MAX_EPUB_BYTES = 200 * 1024 * 1024  # 200 MiB sanity ceiling

_CONTAINER_NS = "{urn:oasis:names:tc:opendocument:xmlns:container}"
_OPF_NS = "{http://www.idpf.org/2007/opf}"
_DC_NS = "{http://purl.org/dc/elements/1.1/}"


@dataclass(frozen=True)
class EpubValidation:
    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    title: str = ""
    creator: str = ""
    identifiers: list[str] = field(default_factory=list)
    opf_path: str = ""
    entry_count: int = 0
    size_bytes: int = 0


def _texts(root: ET.Element, local: str) -> list[str]:
    out: list[str] = []
    for el in root.iter():
        tag = el.tag
        if tag == f"{_DC_NS}{local}" or tag.rsplit("}", 1)[-1] == local:
            text = (el.text or "").strip()
            if text:
                out.append(text)
    return out


def validate_epub(data: bytes) -> EpubValidation:
    """Validate raw EPUB bytes structurally. Never raises."""
    errors: list[str] = []
    warnings: list[str] = []
    title = ""
    creator = ""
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

        # 1. mimetype must be the first entry, stored, exact content.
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

        # 2. container.xml -> OPF rootfile.
        if "META-INF/container.xml" not in names:
            errors.append("META-INF/container.xml is missing.")
            return EpubValidation(
                valid=False, errors=errors, warnings=warnings,
                title=title, creator=creator, identifiers=identifiers,
                entry_count=entry_count, size_bytes=size,
            )
        try:
            container = ET.fromstring(zf.read("META-INF/container.xml"))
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
        if not opf_path:
            errors.append("container.xml declares no OPF rootfile (full-path).")
        elif opf_path not in names:
            errors.append(f"OPF rootfile '{opf_path}' declared in container.xml is missing from the archive.")
            opf_path = opf_path  # keep for diagnostics
        else:
            try:
                opf = ET.fromstring(zf.read(opf_path))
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
                identifiers = _texts(opf, "identifier")
                if not title:
                    warnings.append("OPF metadata has no dc:title.")
                if not creator:
                    warnings.append("OPF metadata has no dc:creator.")

    return EpubValidation(
        valid=not errors,
        errors=errors,
        warnings=warnings,
        title=title,
        creator=creator,
        identifiers=identifiers,
        opf_path=opf_path,
        entry_count=entry_count,
        size_bytes=size,
    )
