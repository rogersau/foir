"""Tests for bulk EPUB import (upload and books-folder scan)."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database


COVER_JPEG = b"\xff\xd8\xff\xe0" + b"FOIR-EMBEDDED-COVER" * 80 + b"\xff\xd9"


def make_epub(
    title: str,
    creator: str,
    isbn: str = "",
    *,
    cover: bytes | None = None,
) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    identifier = f"<dc:identifier>urn:isbn:{isbn}</dc:identifier>" if isbn else ""
    cover_item = ""
    if cover:
        cover_item = (
            '<item id="cover-image" href="images/cover.jpg" '
            'media-type="image/jpeg" properties="cover-image"/>'
        )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{creator}</dc:creator>"
        f"{identifier}"
        "<dc:language>en</dc:language>"
        "</metadata>"
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/>'
        f"{cover_item}</manifest>"
        "</package>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/c1.xhtml", "<html><body><p>hi</p></body></html>")
        if cover:
            zf.writestr("OEBPS/images/cover.jpg", cover)
    return buf.getvalue()


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = Database(db_path=tmp_path / "import.db")
    books_dir = tmp_path / "books"
    monkeypatch.setattr(main_module, "db", db)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    return db, books_dir


def _upload(client: TestClient, files: list[tuple[str, bytes]], shelf: str = "to-read"):
    return client.post(
        "/api/import/epubs",
        files=[
            ("files", (name, data, "application/epub+zip"))
            for name, data in files
        ],
        data={"shelf": shelf},
    )


def test_upload_imports_new_epub_and_keeps_file(library) -> None:
    db, books_dir = library
    client = TestClient(main_module.app)
    # Keep the exact uploaded bytes: ZIP entries embed the creation timestamp,
    # so two make_epub() calls seconds apart are not byte-identical.
    epub_bytes = make_epub("Pride and Prejudice", "Jane Austen", "9780141439518")
    response = _upload(
        client,
        [("Pride and Prejudice.epub", epub_bytes)],
        shelf="read",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 1
    assert body["linked"] == 0
    assert body["skipped"] == 0
    assert body["source"] == "epub-upload"

    books = db.list_books()
    assert len(books) == 1
    book = books[0]
    assert book["title"] == "Pride and Prejudice"
    assert book["author"] == "Jane Austen"
    assert book["isbn"] == "9780141439518"
    assert book["shelf"] == "read"
    assert book["source_origin"] == "epub-import"
    assert book["has_epub"] is True

    files = list(books_dir.glob("*.epub"))
    assert len(files) == 1
    assert files[0].read_bytes() == epub_bytes


def test_upload_extracts_real_cover_from_epub(library, tmp_path, monkeypatch) -> None:
    db, _ = library
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    client = TestClient(main_module.app)

    response = _upload(
        client,
        [
            (
                "Pride and Prejudice.epub",
                make_epub(
                    "Pride and Prejudice",
                    "Jane Austen",
                    "9780141439518",
                    cover=COVER_JPEG,
                ),
            )
        ],
    )
    assert response.status_code == 200, response.text

    book = db.list_books()[0]
    assert book["cover_url"].startswith(f"/api/epub-covers/{book['id']}?v=")

    image = client.get(f"/api/epub-covers/{book['id']}")
    assert image.status_code == 200
    assert image.content == COVER_JPEG
    assert image.headers["content-type"] == "image/jpeg"


def test_upload_keeps_an_existing_cover(library, tmp_path, monkeypatch) -> None:
    db, _ = library
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    client = TestClient(main_module.app)
    created = client.post(
        "/api/books",
        json={
            "title": "Pride and Prejudice",
            "author": "Jane Austen",
            "isbn": "9780141439518",
            "shelf": "to-read",
            "cover_url": "https://covers.example/pride.jpg",
        },
    ).json()

    response = _upload(
        client,
        [
            (
                "Pride and Prejudice.epub",
                make_epub(
                    "Pride and Prejudice",
                    "Jane Austen",
                    "9780141439518",
                    cover=COVER_JPEG,
                ),
            )
        ],
    )
    assert response.status_code == 200, response.text
    book = db.get_book(created["id"])
    assert book["cover_url"] == "https://covers.example/pride.jpg"


def test_upload_links_existing_book_instead_of_duplicating(library) -> None:
    db, books_dir = library
    client = TestClient(main_module.app)
    created = client.post(
        "/api/books",
        json={
            "title": "Pride and Prejudice",
            "author": "Jane Austen",
            "isbn": "9780141439518",
            "shelf": "to-read",
        },
    ).json()

    response = _upload(
        client,
        [("Pride and Prejudice.epub", make_epub("Pride and Prejudice", "Jane Austen", "9780141439518"))],
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 0
    assert body["linked"] == 1
    assert body["skipped"] == 0

    books = db.list_books()
    assert len(books) == 1
    book = books[0]
    assert book["id"] == created["id"]
    assert book["has_epub"] is True
    assert len(list(books_dir.glob("*.epub"))) == 1


def test_upload_links_by_isbn_when_title_differs(library) -> None:
    db, _ = library
    client = TestClient(main_module.app)
    created = client.post(
        "/api/books",
        json={
            "title": "Pride & Prejudice",
            "author": "Jane Austen",
            "isbn": "9780141439518",
            "shelf": "read",
        },
    ).json()

    response = _upload(
        client,
        [("Pride and Prejudice.epub", make_epub("Pride and Prejudice", "Jane Austen", "9780141439518"))],
    )
    assert response.status_code == 200, response.text
    assert response.json()["linked"] == 1

    books = db.list_books()
    assert len(books) == 1
    assert books[0]["id"] == created["id"]
    assert books[0]["title"] == "Pride & Prejudice"
    assert books[0]["has_epub"] is True


def test_upload_links_fuzzy_title_variant(library) -> None:
    db, _ = library
    client = TestClient(main_module.app)
    created = client.post(
        "/api/books",
        json={"title": "Book Lovers", "author": "Emily Henry", "shelf": "read"},
    ).json()

    response = _upload(
        client,
        [("Book Lovers.epub", make_epub("Book Lovers (Deluxe Edition)", "Emily Henry"))],
    )
    assert response.status_code == 200, response.text
    assert response.json()["linked"] == 1

    books = db.list_books()
    assert len(books) == 1
    assert books[0]["id"] == created["id"]
    assert books[0]["has_epub"] is True


def test_upload_skips_duplicate_and_invalid_files(library) -> None:
    db, books_dir = library
    client = TestClient(main_module.app)
    payload = make_epub("Emma", "Jane Austen", "9780141439587")

    first = _upload(client, [("Emma.epub", payload)])
    assert first.status_code == 200
    assert first.json()["imported"] == 1

    second = _upload(
        client,
        [("Emma.epub", payload), ("Broken.epub", b"not an epub")],
    )
    assert second.status_code == 200
    body = second.json()
    assert body["imported"] == 0
    assert body["linked"] == 0
    assert body["skipped"] == 2
    assert len(db.list_books()) == 1
    assert len(list(books_dir.glob("*.epub"))) == 1


def test_scan_links_folder_files_without_copying(library) -> None:
    db, books_dir = library
    books_dir.mkdir(parents=True)
    existing_file = books_dir / "Pride and Prejudice - Jane Austen.epub"
    existing_file.write_bytes(make_epub("Pride and Prejudice", "Jane Austen", "9780141439518"))
    new_file = books_dir / "Emma - Jane Austen.epub"
    new_file.write_bytes(make_epub("Emma", "Jane Austen", "9780141439587"))

    client = TestClient(main_module.app)
    created = client.post(
        "/api/books",
        json={"title": "Pride and Prejudice", "author": "Jane Austen", "shelf": "read"},
    ).json()

    response = client.post("/api/import/epubs/scan", params={"shelf": "to-read"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 1
    assert body["linked"] == 1
    assert body["skipped"] == 0
    assert body["total_seen"] == 2

    books = {b["title"]: b for b in db.list_books()}
    assert books["Pride and Prejudice"]["id"] == created["id"]
    assert books["Pride and Prejudice"]["epub_filename"] == existing_file.name
    assert books["Emma"]["has_epub"] is True
    assert books["Emma"]["epub_filename"] == new_file.name
    assert books["Emma"]["source_origin"] == "epub-import"

    # Both files stay exactly where the reader put them (no second copy).
    assert existing_file.exists()
    assert new_file.exists()
    assert len(list(books_dir.glob("*.epub"))) == 2

    # A second scan is a no-op and reports both as already linked.
    again = client.post("/api/import/epubs/scan", params={"shelf": "to-read"})
    assert again.status_code == 200
    assert again.json()["imported"] == 0
    assert again.json()["linked"] == 0
    assert again.json()["skipped"] == 2
    assert len(db.list_books()) == 2


def test_scan_ignores_invalid_epubs(library) -> None:
    db, books_dir = library
    books_dir.mkdir(parents=True)
    (books_dir / "Broken.epub").write_bytes(b"not a zip")
    client = TestClient(main_module.app)
    response = client.post("/api/import/epubs/scan")
    assert response.status_code == 200
    body = response.json()
    assert body["imported"] == 0
    assert body["linked"] == 0
    assert body["skipped"] == 1
    assert "not a valid EPUB" in " ".join(body["notes"])
    assert "not a ZIP archive" in " ".join(body["notes"])
    assert not db.list_books()


def test_upload_accepts_repacked_real_world_epubs(library) -> None:
    """Real-world EPUBs with moved/compressed/missing mimetype or URL-encoded OPF paths import cleanly."""
    db, books_dir = library
    client = TestClient(main_module.app)

    # 1. Repacked EPUB: META-INF/container.xml before compressed mimetype.
    buf1 = io.BytesIO()
    container1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    opf1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Sense and Sensibility</dc:title>"
        "<dc:creator>Jane Austen</dc:creator>"
        "</metadata></package>"
    )
    with zipfile.ZipFile(buf1, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("META-INF/container.xml", container1)
        zf.writestr("OEBPS/content.opf", opf1)
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_DEFLATED)

    # 2. Missing mimetype, lowercase container.xml, URL-encoded OPF path with space.
    buf2 = io.BytesIO()
    container2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="/OEBPS/My%20Book.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    opf2 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        "<dc:title>Persuasion</dc:title>"
        "<dc:creator>Jane Austen</dc:creator>"
        "</metadata></package>"
    )
    with zipfile.ZipFile(buf2, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("meta-inf/container.xml", container2)
        zf.writestr("OEBPS/My Book.opf", opf2)

    response = _upload(
        client,
        [
            ("Sense and Sensibility.epub", buf1.getvalue()),
            ("Persuasion.epub", buf2.getvalue()),
        ],
        shelf="to-read",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 2, body
    assert body["skipped"] == 0
    titles = {b["title"] for b in db.list_books()}
    assert titles == {"Sense and Sensibility", "Persuasion"}
    assert len(list(books_dir.glob("*.epub"))) == 2


def test_upload_one_file_at_a_time_imports_each_book(library) -> None:
    """The browser uploads a large selection sequentially, one file per request."""
    db, books_dir = library
    client = TestClient(main_module.app)
    payloads = [
        ("Emma.epub", make_epub("Emma", "Jane Austen", "9780141439587")),
        ("Persuasion.epub", make_epub("Persuasion", "Jane Austen", "9780141439662")),
        ("Broken.epub", b"not an epub"),
    ]

    imported = linked = skipped = 0
    for name, data in payloads:
        response = _upload(client, [(name, data)])
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["total_seen"] == 1
        imported += body["imported"]
        linked += body["linked"]
        skipped += body["skipped"]

    assert imported == 2
    assert linked == 0
    assert skipped == 1
    assert {b["title"] for b in db.list_books()} == {"Emma", "Persuasion"}
    assert len(list(books_dir.glob("*.epub"))) == 2
