"""Tests for extracting the real cover image embedded in an EPUB."""

from __future__ import annotations

import io
import zipfile

from app.services.epub_covers import extract_cover_image

JPEG = b"\xff\xd8\xff\xe0" + b"REAL-COVER-ARTWORK" * 100 + b"\xff\xd9"
PNG = b"\x89PNG\r\n\x1a\n" + b"REAL-COVER-ARTWORK" * 100

CONTAINER = (
    '<?xml version="1.0"?>'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    "<rootfiles>"
    '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)


def _epub(manifest: str, extra_files: dict[str, bytes]) -> bytes:
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Test Book</dc:title><dc:creator>Test Author</dc:creator>"
        "</metadata>"
        f"<manifest>{manifest}</manifest>"
        "</package>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", opf)
        for name, data in extra_files.items():
            zf.writestr(name, data)
    return buf.getvalue()


def test_extracts_epub3_cover_image_property() -> None:
    raw = _epub(
        '<item id="cover" href="images/front.jpg" media-type="image/jpeg" properties="cover-image"/>',
        {"OEBPS/images/front.jpg": JPEG},
    )
    assert extract_cover_image(raw) == (JPEG, "image/jpeg")


def test_extracts_epub2_meta_cover_pointer() -> None:
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Test Book</dc:title>"
        '<meta name="cover" content="cover-id"/>'
        "</metadata>"
        '<manifest><item id="cover-id" href="art/cover.png" media-type="image/png"/></manifest>'
        "</package>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/art/cover.png", PNG)
    assert extract_cover_image(buf.getvalue()) == (PNG, "image/png")


def test_extracts_cover_from_guide_page() -> None:
    # An EPUB 2 guide entry that points at an XHTML cover page.
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="2.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Test Book</dc:title></metadata>"
        '<manifest><item id="cover-page" href="text/cover.xhtml" media-type="application/xhtml+xml"/>'
        '<item id="cover-img" href="images/cover.jpg" media-type="image/jpeg"/></manifest>'
        '<guide><reference type="cover" href="text/cover.xhtml"/></guide>'
        "</package>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", CONTAINER)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr(
            "OEBPS/text/cover.xhtml",
            '<html><body><img src="../images/cover.jpg"/></body></html>',
        )
        zf.writestr("OEBPS/images/cover.jpg", JPEG)
    assert extract_cover_image(buf.getvalue()) == (JPEG, "image/jpeg")


def test_returns_none_when_epub_has_no_cover() -> None:
    raw = _epub(
        '<item id="chapter" href="c1.xhtml" media-type="application/xhtml+xml"/>',
        {"OEBPS/c1.xhtml": "<html><body>No cover</body></html>"},
    )
    assert extract_cover_image(raw) is None
