"""Tests for /api/fetch-epub: code detection, EPUB validation, mirror source."""

from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path
from urllib.parse import unquote

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.models import SourceOption
from app.services.book_code import code_matches_identifiers, detect_book_code
from app.services.epub_validation import validate_epub
from app.services.matching import match_score, passes_strict_match
from app.sources.base import BookQuery, BookSource
from app.sources.mirror import MirrorSource
from app.sources.registry import register_source


def make_epub(title: str, creator: str, identifier: str = "urn:isbn:9780141439518") -> bytes:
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
        f"<dc:identifier>{identifier}</dc:identifier>"
        "<dc:language>en</dc:language>"
        "</metadata>"
        '<manifest><item id="c1" href="c1.xhtml" media-type="application/xhtml+xml"/></manifest>'
        "</package>"
    )
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/c1.xhtml", "<html><body><p>hi</p></body></html>")
    return buf.getvalue()


class FakeSource(BookSource):
    source_id = "fake"
    display_name = "Fake Source"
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


class MultiFakeSource(BookSource):
    """Several candidates keyed by file_id, returned in insertion order."""

    source_id = "multifake"
    display_name = "Multi Fake Source"
    supports_epub_download = True

    def __init__(self, payloads: dict[str, bytes]) -> None:
        self._payloads = payloads

    async def find_options(self, query, client, db):  # type: ignore[override]
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label=f"Fake {fid}",
                url=f"https://fake.example/{fid}.epub",
                file_id=fid,
                format="epub",
                can_send_to_kindle=True,
                details=query.title,
            )
            for fid in self._payloads
        ]

    async def fetch_epub(self, file_id, url, client, db):  # type: ignore[override]
        return self._payloads[file_id], f"{file_id}.epub"


def _unregister(source_id: str) -> None:
    from app.sources import registry as reg

    reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != source_id]


@pytest.mark.parametrize(
    "raw,kind,value",
    [
        ("978-0-14-143951-8", "isbn13", "9780141439518"),
        ("0141439519", "isbn10", "0141439519"),
        ("d41d8cd98f00b204e9800998ecf8427e", "md5", "d41d8cd98f00b204e9800998ecf8427e"),
        ("1234567", "numeric_id", "1234567"),
        ("B08N5WRWNW", "asin", "B08N5WRWNW"),
        ("", "unknown", ""),
    ],
)
def test_detect_book_code(raw: str, kind: str, value: str) -> None:
    code = detect_book_code(raw)
    assert code.kind == kind
    assert code.value == value


def test_code_matches_identifiers() -> None:
    code = detect_book_code("9780141439518")
    assert code_matches_identifiers(code, ["urn:isbn:9780141439518"])
    assert not code_matches_identifiers(code, ["urn:isbn:9780000000000"])


def test_validate_epub_accepts_minimal_epub() -> None:
    result = validate_epub(make_epub("Pride and Prejudice", "Jane Austen"))
    assert result.valid, result.errors
    assert result.title == "Pride and Prejudice"
    assert result.creator == "Jane Austen"
    assert result.identifiers == ["urn:isbn:9780141439518"]


def test_validate_epub_rejects_garbage_and_bad_mimetype() -> None:
    assert not validate_epub(b"not a zip at all").valid
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("META-INF/container.xml", "<container/>")
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
    result = validate_epub(buf.getvalue())
    assert not result.valid
    assert any("First ZIP entry" in e for e in result.errors)


def test_strict_matching() -> None:
    assert passes_strict_match("Pride and Prejudice", "Jane Austen", "Pride and Prejudice", "Jane Austen")
    assert not passes_strict_match("Pride and Prejudice", "Jane Austen", "Emma", "Jane Austen")
    assert match_score("Pride and Prejudice", "", "Pride and Prejudice (Annotated)", "") >= 0.65


def _mirror_transport() -> httpx.MockTransport:
    epub = make_epub("Pride and Prejudice", "Jane Austen")

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.startswith("/search"):
            html = (
                "<html><title>Search</title><body>"
                '<a href="/book/123">Pride and Prejudice Jane Austen</a>'
                '<a href="/book/999">Emma Jane Austen</a>'
                "</body></html>"
            )
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        if path == "/book/123":
            html = (
                "<html><body><h1>Pride and Prejudice</h1>"
                '<a href="/download/123.epub">Download EPUB</a>'
                '<a href="/login">Login</a></body></html>'
            )
            return httpx.Response(200, text=html, headers={"content-type": "text/html"})
        if path == "/download/123.epub":
            return httpx.Response(
                200, content=epub, headers={"content-type": "application/epub+zip"}
            )
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_mirror_source_search_then_download(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "mirror.db")
    db.set_settings_overrides({"mirror_url": "https://mirror.example"})
    src = MirrorSource()
    assert src.is_configured(db)

    async def run() -> None:
        async with httpx.AsyncClient(transport=_mirror_transport()) as client:
            opts = await src.find_options(
                BookQuery(title="Pride and Prejudice", author="Jane Austen"), client, db
            )
            assert opts, "expected mirror search options"
            assert opts[0].url.endswith("/book/123")
            raw, filename = await src.fetch_epub(opts[0].file_id, opts[0].url, client, db)
        assert validate_epub(raw).valid
        assert filename.endswith(".epub")

    asyncio.run(run())


def test_mirror_source_unconfigured(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "mirror2.db")
    assert not MirrorSource().is_configured(db)


def test_fetch_epub_endpoint_returns_validated_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "api.db")
    monkeypatch.setattr(main_module, "db", test_db)
    register_source(FakeSource(make_epub("Pride and Prejudice", "Jane Austen")))
    try:
        client = TestClient(main_module.app)
        r = client.get(
            "/api/fetch-epub",
            params={"title": "Pride and Prejudice", "author": "Jane Austen", "source": "fake"},
        )
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("application/epub+zip")
        assert r.headers["x-foir-source"] == "fake"
        assert validate_epub(r.content).valid
    finally:
        # Remove the fake source so other tests are unaffected.
        main_module.get_source("fake")  # noqa: SLF001 - registry sanity check
        from app.sources import registry as reg

        reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != "fake"]


def test_fetch_epub_endpoint_rejects_wrong_book(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "api2.db")
    monkeypatch.setattr(main_module, "db", test_db)
    register_source(FakeSource(make_epub("Emma", "Jane Austen")))
    try:
        client = TestClient(main_module.app)
        r = client.get(
            "/api/fetch-epub",
            params={"title": "Pride and Prejudice", "author": "Jane Austen", "source": "fake"},
        )
        assert r.status_code == 422, r.text
        body = r.json()
        assert body["tried"][0]["status"] == "metadata_mismatch"
    finally:
        from app.sources import registry as reg

        reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != "fake"]


def test_fetch_epub_requires_title_or_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    test_db = Database(db_path=tmp_path / "api3.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)
    r = client.get("/api/fetch-epub")
    assert r.status_code == 400


def _opds_transport() -> httpx.MockTransport:
    epub = make_epub("Pride and Prejudice", "Jane Austen")
    search_feed = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<title>Search</title>"
        "<entry><title>Pride and Prejudice</title>"
        '<link rel="subsection" type="application/atom+xml;profile=opds-catalog" href="/ebooks/1342.opds"/>'
        "</entry>"
        "<entry><title>Emma</title>"
        '<link rel="subsection" type="application/atom+xml;profile=opds-catalog" href="/ebooks/158.opds"/>'
        "</entry></feed>"
    )
    entry_feed = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><title>Pride and Prejudice</title>"
        '<link rel="http://opds-spec.org/acquisition" type="application/epub+zip" '
        'href="https://cdn.example/pg1342.epub"/>'
        "</entry></feed>"
    )

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path.rstrip("/")
        if path == "/ebooks/search.opds":
            return httpx.Response(200, text=search_feed, headers={"content-type": "application/atom+xml"})
        if path == "/ebooks/1342.opds":
            return httpx.Response(200, text=entry_feed, headers={"content-type": "application/atom+xml"})
        if path == "/pg1342.epub":
            return httpx.Response(200, content=epub, headers={"content-type": "application/epub+zip"})
        return httpx.Response(404)

    return httpx.MockTransport(handler)


def test_opds_follows_subsection_entry_document(tmp_path: Path) -> None:
    from app.sources.opds import OPDSSource

    db = Database(db_path=tmp_path / "opds.db")
    db.set_settings_overrides(
        {"opds_url": "https://gutenberg.example/ebooks/search.opds/?query={searchTerms}"}
    )
    src = OPDSSource()
    assert src.is_configured(db)

    async def run() -> None:
        async with httpx.AsyncClient(transport=_opds_transport()) as client:
            opts = await src.find_options(
                BookQuery(title="Pride and Prejudice", author="Jane Austen"), client, db
            )
            assert len(opts) == 1
            assert opts[0].url == "https://cdn.example/pg1342.epub"
            raw, filename = await src.fetch_epub(opts[0].file_id, opts[0].url, client, db)
        assert validate_epub(raw).valid
        assert filename.endswith(".epub")

    asyncio.run(run())


def test_fetch_epub_marks_candidate_and_exclude_fetches_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One grab returns one marked candidate; excluding it yields the next."""
    test_db = Database(db_path=tmp_path / "grab.db")
    monkeypatch.setattr(main_module, "db", test_db)
    register_source(
        MultiFakeSource(
            {
                "aaa": make_epub("Pride and Prejudice", "Jane Austen"),
                "bbb": make_epub("Pride and Prejudice (Annotated)", "Jane Austen"),
                "ccc": make_epub("Pride and Prejudice (Deluxe Edition)", "Jane Austen"),
            }
        )
    )
    try:
        client = TestClient(main_module.app)
        base = {"title": "Pride and Prejudice", "author": "Jane Austen", "source": "multifake"}

        r1 = client.get("/api/fetch-epub", params=base)
        assert r1.status_code == 200, r1.text
        assert validate_epub(r1.content).title == "Pride and Prejudice"
        # The response marks exactly which candidate was grabbed.
        assert unquote(r1.headers["x-foir-candidate"]) == "multifake|aaa"
        assert unquote(r1.headers["x-foir-source-name"]) == "Multi Fake Source"
        assert unquote(r1.headers["x-foir-epub-creator"]) == "Jane Austen"
        assert r1.headers["x-foir-epub-title"] == "Pride and Prejudice"

        # "Try another": exclude the grabbed candidate, get the next one.
        r2 = client.get("/api/fetch-epub", params={**base, "exclude": "multifake|aaa"})
        assert r2.status_code == 200, r2.text
        assert validate_epub(r2.content).title == "Pride and Prejudice (Annotated)"
        assert unquote(r2.headers["x-foir-candidate"]) == "multifake|bbb"

        r3 = client.get(
            "/api/fetch-epub",
            params=[("title", base["title"]), ("author", base["author"]), ("source", "multifake"),
                    ("exclude", "multifake|aaa"), ("exclude", "multifake|bbb")],
        )
        assert r3.status_code == 200, r3.text
        assert validate_epub(r3.content).title == "Pride and Prejudice (Deluxe Edition)"

        # Everything tried: clean 404, and tried[] shows the exclusions.
        r4 = client.get(
            "/api/fetch-epub",
            params=[("title", base["title"]), ("author", base["author"]), ("source", "multifake"),
                    ("exclude", "multifake|aaa"), ("exclude", "multifake|bbb"),
                    ("exclude", "multifake|ccc")],
        )
        assert r4.status_code == 404, r4.text
        assert "untried" in r4.json()["detail"]
        assert {t["status"] for t in r4.json()["tried"]} == {"excluded"}
    finally:
        _unregister("multifake")


def test_fetch_epub_excluded_candidates_do_not_count_toward_per_source_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The 3-downloads-per-source cap counts only fresh candidates.

    First three candidates are the wrong book, so a plain grab fails; once
    they are excluded, the fourth candidate is reachable.
    """
    test_db = Database(db_path=tmp_path / "grab-cap.db")
    monkeypatch.setattr(main_module, "db", test_db)
    register_source(
        MultiFakeSource(
            {
                "w1": make_epub("Emma", "Jane Austen"),
                "w2": make_epub("Emma", "Jane Austen"),
                "w3": make_epub("Emma", "Jane Austen"),
                "good": make_epub("Pride and Prejudice", "Jane Austen"),
            }
        )
    )
    try:
        client = TestClient(main_module.app)
        base = {"title": "Pride and Prejudice", "author": "Jane Austen", "source": "multifake"}

        r = client.get("/api/fetch-epub", params=base)
        assert r.status_code == 422, r.text

        r2 = client.get(
            "/api/fetch-epub",
            params=[("title", base["title"]), ("author", base["author"]), ("source", "multifake"),
                    ("exclude", "multifake|w1"), ("exclude", "multifake|w2"),
                    ("exclude", "multifake|w3")],
        )
        assert r2.status_code == 200, r2.text
        assert validate_epub(r2.content).title == "Pride and Prejudice"
        assert unquote(r2.headers["x-foir-candidate"]) == "multifake|good"
    finally:
        _unregister("multifake")
