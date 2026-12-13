"""Tests for keeping fetched EPUBs in the local library."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services.ebook_library import sanitize_epub_filename
from app.sources.base import BookSource
from app.sources.registry import register_source


def make_epub(title: str, creator: str) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{creator}</dc:creator>"
        "<dc:identifier>urn:isbn:9780141439518</dc:identifier>"
        "<dc:language>en</dc:language>"
        "</metadata>"
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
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
    return buf.getvalue()


class FakeSource(BookSource):
    source_id = "savefake"
    display_name = "Save Fake Source"
    supports_epub_download = True

    def __init__(self, payload: bytes) -> None:
        self._payload = payload

    async def find_options(self, query, client, db):  # type: ignore[override]
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label="Fake EPUB",
                url="https://fake.example/book.epub",
                file_id="https://fake.example/book.epub",
                format="epub",
                can_send_to_kindle=True,
                details=query.title,
            )
        ]

    async def fetch_epub(self, file_id, url, client, db):  # type: ignore[override]
        return self._payload, "book.epub"


@pytest.fixture
def library(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db = Database(db_path=tmp_path / "library.db")
    books_dir = tmp_path / "books"
    monkeypatch.setattr(main_module, "db", db)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    return db, books_dir


def _books_by_id(client: TestClient) -> dict[int, dict]:
    return {book["id"]: book for book in client.get("/api/books").json()}


def test_fetch_save_links_epub_and_serves_it(library) -> None:
    _, books_dir = library
    register_source(FakeSource(make_epub("Pride and Prejudice", "Jane Austen")))
    try:
        client = TestClient(main_module.app)
        created = client.post(
            "/api/books",
            json={"title": "Pride and Prejudice", "author": "Jane Austen", "shelf": "to-read"},
        ).json()

        response = client.get(
            "/api/fetch-epub",
            params={
                "title": "Pride and Prejudice",
                "author": "Jane Austen",
                "source": "savefake",
                "save": "true",
                "book_id": created["id"],
            },
        )
        assert response.status_code == 200, response.text
        assert response.headers["x-foir-saved"] == "1"
        assert response.headers["x-foir-book-id"] == str(created["id"])

        files = list(books_dir.glob("*.epub"))
        assert len(files) == 1
        assert files[0].read_bytes() == response.content

        book = _books_by_id(client)[created["id"]]
        assert book["has_epub"] is True
        assert book["epub_filename"] == files[0].name
        assert book["epub_saved_at"]

        download = client.get(f"/api/books/{created['id']}/epub")
        assert download.status_code == 200
        assert download.headers["content-type"].startswith("application/epub+zip")
        assert download.content == response.content
        assert "attachment" in download.headers["content-disposition"]

        downloaded = client.get("/api/books", params={"shelf": "downloaded"}).json()
        assert [b["id"] for b in downloaded] == [created["id"]]
    finally:
        from app.sources import registry as reg

        reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != "savefake"]


def test_fetch_save_creates_missing_series_book_once(library) -> None:
    db, books_dir = library
    register_source(
        FakeSource(make_epub("Zodiac Academy 9: Restless Stars", "Caroline Peckham, Susanne Valenti"))
    )
    try:
        client = TestClient(main_module.app)
        params = {
            "title": "Zodiac Academy 9: Restless Stars",
            "author": "Caroline Peckham, Susanne Valenti",
            "source": "savefake",
            "save": "true",
            "series_name": "Zodiac Academy",
            "series_position": "9",
            "series_id": "42",
            "cover_url": "https://covers.example/zodiac-9.jpg",
        }
        first = client.get("/api/fetch-epub", params=params)
        assert first.status_code == 200, first.text
        book_id = int(first.headers["x-foir-book-id"])

        book = _books_by_id(client)[book_id]
        assert book["title"] == "Zodiac Academy 9: Restless Stars"
        assert book["shelf"] == "to-read"
        assert book["source_origin"] == "grab"
        assert book["series_name"] == "Zodiac Academy"
        assert book["series_position"] == 9
        assert book["series_id"] == 42
        assert book["cover_url"] == "https://covers.example/zodiac-9.jpg"
        assert book["has_epub"] is True

        second = client.get("/api/fetch-epub", params=params)
        assert second.status_code == 200, second.text
        assert second.headers["x-foir-book-id"] == str(book_id)
        assert len(db.list_books()) == 1
        assert len(list(books_dir.glob("*.epub"))) == 1
    finally:
        from app.sources import registry as reg

        reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != "savefake"]


def test_remove_saved_epub_keeps_catalog_record(library) -> None:
    _, books_dir = library
    register_source(FakeSource(make_epub("Emma", "Jane Austen")))
    try:
        client = TestClient(main_module.app)
        created = client.post(
            "/api/books",
            json={"title": "Emma", "author": "Jane Austen", "shelf": "read"},
        ).json()
        response = client.get(
            "/api/fetch-epub",
            params={
                "title": "Emma",
                "author": "Jane Austen",
                "source": "savefake",
                "save": "true",
                "book_id": created["id"],
            },
        )
        assert response.status_code == 200
        file_path = next(books_dir.glob("*.epub"))

        removed = client.delete(f"/api/books/{created['id']}/epub")
        assert removed.status_code == 200
        assert not file_path.exists()
        book = _books_by_id(client)[created["id"]]
        assert book["has_epub"] is False
        assert client.get(f"/api/books/{created['id']}/epub").status_code == 404
    finally:
        from app.sources import registry as reg

        reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != "savefake"]


def test_deleting_book_also_deletes_saved_epub(library) -> None:
    _, books_dir = library
    register_source(FakeSource(make_epub("Persuasion", "Jane Austen")))
    try:
        client = TestClient(main_module.app)
        created = client.post(
            "/api/books",
            json={"title": "Persuasion", "author": "Jane Austen"},
        ).json()
        response = client.get(
            "/api/fetch-epub",
            params={
                "title": "Persuasion",
                "author": "Jane Austen",
                "source": "savefake",
                "save": "true",
                "book_id": created["id"],
            },
        )
        assert response.status_code == 200
        file_path = next(books_dir.glob("*.epub"))

        assert client.delete(f"/api/books/{created['id']}").status_code == 200
        assert not file_path.exists()
        assert not _books_by_id(client)
    finally:
        from app.sources import registry as reg

        reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != "savefake"]


def test_kindle_upload_keeps_a_local_copy(
    library, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, books_dir = library
    calls: list[dict] = []

    async def fake_send(db, **kwargs):  # noqa: ANN001, ANN003
        calls.append(kwargs)
        return {"status": "sent", "message": "sent"}

    monkeypatch.setattr(main_module, "send_epub_to_kindle", fake_send)
    client = TestClient(main_module.app)
    response = client.post(
        "/api/kindle/send-upload",
        files={
            "file": (
                "Pride and Prejudice.epub",
                make_epub("Pride and Prejudice", "Jane Austen"),
                "application/epub+zip",
            )
        },
        data={"title": "Pride and Prejudice", "author": "Jane Austen"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["saved"] == "1"
    assert calls

    books = _books_by_id(client)
    assert len(books) == 1
    book = next(iter(books.values()))
    assert book["has_epub"] is True
    assert book["title"] == "Pride and Prejudice"
    assert len(list(books_dir.glob("*.epub"))) == 1


def test_sanitize_epub_filename_blocks_path_traversal() -> None:
    name = sanitize_epub_filename("../../Evil", "../../Author")
    assert "/" not in name
    assert "\\" not in name
    assert name.endswith(".epub")
