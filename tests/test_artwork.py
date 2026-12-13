"""Tests for series banners, custom book covers, and EPUB cover patching."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.main import app
from app.services.artwork import patch_epub_cover, series_slug
from app.services.epub_validation import EPUB_MIMETYPE, validate_epub

FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"FOIR-CUSTOM-COVER-JPEG" * 8 + b"\xff\xd9"
OLD_PNG = b"\x89PNG\r\n\x1a\n" + b"OLD-COVER-BYTES" * 4


def _make_sample_epub(with_existing_cover: bool = True) -> bytes:
    buf = io.BytesIO()
    cover_meta = '<meta name="cover" content="cover-img"/>' if with_existing_cover else ""
    cover_manifest = (
        '<item id="cover-img" href="images/cover.png" media-type="image/png" properties="cover-image"/>'
        if with_existing_cover
        else ""
    )
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="uid">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Test Romance</dc:title>
    <dc:creator>Jane Doe</dc:creator>
    {cover_meta}
  </metadata>
  <manifest>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
    {cover_manifest}
  </manifest>
  <spine>
    <itemref idref="ch1"/>
  </spine>
</package>"""
    container = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", EPUB_MIMETYPE, compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/ch1.xhtml", "<html><body><p>Hello world</p></body></html>")
        if with_existing_cover:
            zf.writestr("OEBPS/images/cover.png", OLD_PNG)
    return buf.getvalue()


def test_series_slug() -> None:
    assert series_slug("Zodiac Academy") == "zodiac-academy"
    assert series_slug("Don't Let Me") == "dont-let-me"
    assert series_slug("  D.C. Stars  ") == "d-c-stars"


def test_patch_epub_cover_replaces_existing_and_validates() -> None:
    raw = _make_sample_epub(with_existing_cover=True)
    patched = patch_epub_cover(raw, FAKE_JPEG, cover_media_type="image/jpeg")

    validation = validate_epub(patched)
    assert validation.valid, validation.reason
    assert validation.title == "Test Romance"

    with zipfile.ZipFile(io.BytesIO(patched), "r") as zf:
        assert zf.namelist()[0] == "mimetype"
        assert zf.read("OEBPS/images/cover.png") == FAKE_JPEG
        opf_text = zf.read("OEBPS/content.opf").decode("utf-8")
        assert 'media-type="image/jpeg"' in opf_text
        assert 'name="cover"' in opf_text


def test_patch_epub_cover_injects_into_coverless_epub() -> None:
    raw = _make_sample_epub(with_existing_cover=False)
    patched = patch_epub_cover(raw, FAKE_JPEG, cover_media_type="image/jpeg")

    validation = validate_epub(patched)
    assert validation.valid, validation.reason

    with zipfile.ZipFile(io.BytesIO(patched), "r") as zf:
        assert zf.read("OEBPS/foir-cover.jpg") == FAKE_JPEG
        opf_text = zf.read("OEBPS/content.opf").decode("utf-8")
        assert 'id="foir-cover-image"' in opf_text
        assert 'properties="cover-image"' in opf_text
        assert 'content="foir-cover-image"' in opf_text


def test_series_banner_and_book_cover_api_endpoints(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")
    test_db = Database(db_path=settings.data_dir / "foir.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")

    client = TestClient(app)

    # Add a book in a series
    res = client.post(
        "/api/books",
        json={
            "title": "Test Romance",
            "author": "Jane Doe",
            "shelf": "to-read",
            "cover_url": "https://example.com/orig.jpg",
            "series_name": "Starlight Saga",
            "series_position": 1,
        },
    )
    assert res.status_code == 200
    book_id = res.json()["id"]

    # Save a local EPUB to verify auto-patching when custom cover is generated
    settings.books_dir.mkdir(parents=True, exist_ok=True)
    local_epub = settings.books_dir / "Test Romance - Jane Doe.epub"
    local_epub.write_bytes(_make_sample_epub(with_existing_cover=True))

    with patch(
        "app.services.artwork.generate_image_gemini",
        new=AsyncMock(return_value=(FAKE_JPEG, "image/jpeg")),
    ):
        # 1. Generate series banner
        sres = client.post(
            "/api/series/generate-art",
            json={"series_name": "Starlight Saga"},
        )
        assert sres.status_code == 200
        body = sres.json()
        assert body["slug"] == "starlight-saga"
        assert body["banner_url"].startswith("/api/series-art/starlight-saga?v=")

        # Served by GET /api/series-art/{slug}
        img_res = client.get("/api/series-art/starlight-saga")
        assert img_res.status_code == 200
        assert img_res.content == FAKE_JPEG

        # Surfaced on /api/series overview
        overview = client.get("/api/series").json()
        assert len(overview) == 1
        assert overview[0]["banner_url"].startswith("/api/series-art/starlight-saga?v=")

        # 2. Generate custom book cover & patch saved EPUB
        cres = client.post(
            f"/api/books/{book_id}/generate-cover",
            json={"prompt_hint": "silver crown in snowy pines"},
        )
        assert cres.status_code == 200
        cbody = cres.json()
        assert cbody["patched_epubs"] == 1
        assert cbody["cover_url"].startswith(f"/api/book-covers/{book_id}?v=")
        assert cbody["book"]["original_cover_url"] == "https://example.com/orig.jpg"

        # Verify local EPUB now has the custom cover
        with zipfile.ZipFile(io.BytesIO(local_epub.read_bytes()), "r") as zf:
            assert zf.read("OEBPS/images/cover.png") == FAKE_JPEG

        # Verify custom cover image endpoint
        cimg = client.get(f"/api/book-covers/{book_id}")
        assert cimg.status_code == 200
        assert cimg.content == FAKE_JPEG

        # 3. Revert cover restores original URL
        rres = client.post(f"/api/books/{book_id}/revert-cover")
        assert rres.status_code == 200
        assert rres.json()["book"]["cover_url"] == "https://example.com/orig.jpg"
        assert client.get(f"/api/book-covers/{book_id}").status_code == 404


def test_book_cover_copy_style_from_another_book(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")
    test_db = Database(db_path=settings.data_dir / "foir.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "gemini_api_key", "test-key")

    client = TestClient(app)

    ref_id = client.post(
        "/api/books",
        json={
            "title": "Book One",
            "author": "Jane Doe",
            "shelf": "read",
            "series_name": "Starlight Saga",
            "series_position": 1,
        },
    ).json()["id"]
    target_id = client.post(
        "/api/books",
        json={
            "title": "Book Two",
            "author": "Jane Doe",
            "shelf": "to-read",
            "series_name": "Starlight Saga",
            "series_position": 2,
        },
    ).json()["id"]

    # Seed a local custom cover on Book One so Book Two can copy its style
    covers_dir = settings.data_dir / "covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    (covers_dir / f"{ref_id}.png").write_bytes(OLD_PNG)

    captured: dict = {}

    async def fake_generate(prompt: str, *, aspect_ratio: str = "16:9", api_key: str = "", model: str = "", reference_images=None):
        captured["prompt"] = prompt
        captured["aspect_ratio"] = aspect_ratio
        captured["reference_images"] = reference_images
        return FAKE_JPEG, "image/jpeg"

    with patch("app.services.artwork.generate_image_gemini", side_effect=fake_generate):
        res = client.post(
            f"/api/books/{target_id}/generate-cover",
            json={
                "style_preset": "discreet",
                "style_from_book_id": ref_id,
                "prompt_hint": "midnight roses",
            },
        )
        assert res.status_code == 200

    assert captured["aspect_ratio"] == "2:3"
    assert captured["reference_images"] == [(OLD_PNG, "image/png")]
    assert "Book One" in captured["prompt"]
    assert "Discreet" in captured["prompt"]
    assert "midnight roses" in captured["prompt"]
