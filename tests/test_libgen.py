"""Tests for the LibGen book source modeled on obsfx/libgen-downloader."""

from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.sources.base import BookQuery
from app.sources.libgen import (
    CONFIGURATION_URL,
    LibgenError,
    LibgenSource,
    extract_download_link_candidates,
    libgen_status,
    load_mirror_config,
    parse_search_results,
    reset_libgen_state,
)
from app.sources.registry import FETCH_ORDER_IDS, get_source


def run(coro: Any) -> Any:
    return asyncio.run(coro)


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
        '<package xmlns="http://www.idpf.org/opf" version="3.0">'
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
        zf.writestr(
            zipfile.ZipInfo("mimetype"),
            b"application/epub+zip",
            compress_type=zipfile.ZIP_STORED,
        )
        zf.writestr("META-INF/container.xml", container)
        zf.writestr("OEBPS/content.opf", opf)
        zf.writestr("OEBPS/c1.xhtml", "<html><body><p>Chapter 1</p></body></html>")
    return buf.getvalue()


SAMPLE_CONFIG_JSON = {
    "latest_version": "3.4.0",
    "mirrors": [
        {"src": "https://mirror1.libgen.test/", "type": "libgen-plus"},
        {"src": "https://mirror2.libgen.test/", "type": "libgen-plus"},
    ],
    "download_mirrors": [
        {"src": "https://spa1.libgen.test/", "type": "libgen-spa"},
    ],
}

SAMPLE_MD5_EPUB = "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"
SAMPLE_MD5_PDF = "11111111111111111111111111111111"
SAMPLE_MD5_FRENCH = "22222222222222222222222222222222"

SAMPLE_SEARCH_HTML = f"""
<html><body>
<table class="table table-striped" id="tablelibgen">
  <thead>
    <tr>
      <th>Title</th>
      <th>Author(s)</th>
      <th>Publisher</th>
      <th>Year</th>
      <th>Language</th>
      <th>Pages</th>
      <th>Size</th>
      <th>Ext.</th>
      <th>Mirrors</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td><b>Jane Austen Classics</b><br><a href="edition.php?id=100">Pride and Prejudice</a>
      <nobr><span class="badge">b</span></nobr></td>
      <td>Austen, Jane</td>
      <td>Penguin</td>
      <td><nobr>2003</nobr></td>
      <td>English</td>
      <td>432</td>
      <td><nobr>1.2 MB</nobr></td>
      <td>pdf</td>
      <td><nobr><a href="/ads.php?md5={SAMPLE_MD5_PDF}">1</a></nobr></td>
    </tr>
    <tr>
      <td><b>Penguin Classics 1</b><br><a href="edition.php?id=101">Pride and Prejudice</a>
      <nobr><span class="badge">b</span> <span class="badge">l 99</span></nobr></td>
      <td>Jane Austen; Tony Tanner</td>
      <td>Penguin</td>
      <td><nobr>2014</nobr></td>
      <td>English</td>
      <td>480</td>
      <td><nobr>820 KB</nobr></td>
      <td>epub</td>
      <td><nobr>
        <a href="/ads.php?md5={SAMPLE_MD5_EPUB}">1</a>
        <a href="https://randombook.org/book/{SAMPLE_MD5_EPUB}">2</a>
      </nobr></td>
    </tr>
    <tr>
      <td><a href="edition.php?id=102">Pride and Prejudice</a></td>
      <td>Jane Austen</td>
      <td>Gallimard</td>
      <td>2010</td>
      <td>French</td>
      <td>410</td>
      <td>650 KB</td>
      <td>epub</td>
      <td><a href="/ads.php?md5={SAMPLE_MD5_FRENCH}">1</a></td>
    </tr>
  </tbody>
</table>
</body></html>
"""

SAMPLE_ADS_HTML = f"""
<html><body>
  <a href="#">DOWNLOAD</a>
  <a href="setlang.php?md5={SAMPLE_MD5_EPUB}&lang=ru">RU</a>
  <a href="get.php?md5={SAMPLE_MD5_EPUB}&key=ABCDEF123456">GET</a>
</body></html>
"""


@pytest.fixture(autouse=True)
def _reset_state() -> None:
    reset_libgen_state()


@pytest.fixture()
def db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Database:
    monkeypatch.setattr(settings, "libgen_enabled", True)
    return Database(db_path=tmp_path / "libgen.db")


def test_registered_in_registry_and_fetch_order() -> None:
    src = get_source("libgen")
    assert src is not None
    assert isinstance(src, LibgenSource)
    assert src.supports_epub_download is True
    assert "libgen" in FETCH_ORDER_IDS
    assert FETCH_ORDER_IDS.index("zlib_cli") < FETCH_ORDER_IDS.index("libgen")


def test_parse_search_results_standard_and_self_healing_table() -> None:
    entries, err = parse_search_results(SAMPLE_SEARCH_HTML, "https://mirror1.libgen.test/")
    assert err == ""
    assert len(entries) == 3
    epub_entry = next(e for e in entries if e.md5 == SAMPLE_MD5_EPUB)
    assert epub_entry.edition_title == "Pride and Prejudice"
    assert epub_entry.authors == "Jane Austen, Tony Tanner"
    assert epub_entry.extension == "epub"
    assert epub_entry.language == "English"
    assert epub_entry.mirror_url == f"https://mirror1.libgen.test/ads.php?md5={SAMPLE_MD5_EPUB}"

    # Self-healing: remove id="tablelibgen" so heuristic ranker/validator finds it.
    renamed_html = SAMPLE_SEARCH_HTML.replace('id="tablelibgen"', 'id="renamed-results"')
    healed_entries, healed_err = parse_search_results(
        renamed_html, "https://mirror1.libgen.test/"
    )
    assert healed_err == ""
    assert len(healed_entries) == 3
    assert any(e.md5 == SAMPLE_MD5_EPUB for e in healed_entries)


def test_parse_search_results_detects_alert_danger_and_db_overload() -> None:
    html = '<html><body><div class="alert alert-danger">Could not connect to the database</div></body></html>'
    entries, err = parse_search_results(html, "https://mirror1.libgen.test/")
    assert entries == []
    assert "database" in err.lower()


def test_extract_download_link_candidates_ranks_get_php_first() -> None:
    links = extract_download_link_candidates(
        SAMPLE_ADS_HTML, f"https://mirror1.libgen.test/ads.php?md5={SAMPLE_MD5_EPUB}"
    )
    assert links
    assert links[0] == (
        f"https://mirror1.libgen.test/get.php?md5={SAMPLE_MD5_EPUB}&key=ABCDEF123456"
    )
    # Non-navigable '#' and low-score language links must not beat get.php
    assert not any(link.endswith("#") for link in links)


def test_load_mirror_config_remote_fallback_and_custom(db: Database) -> None:
    # 1) Remote config loads and caches
    calls = {"cfg": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == CONFIGURATION_URL:
            calls["cfg"] += 1
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        return httpx.Response(404)

    async def _run_remote() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            cfg = await load_mirror_config(client, db)
            assert cfg.source == "remote"
            assert cfg.latest_version == "3.4.0"
            assert cfg.search_mirrors == (
                "https://mirror1.libgen.test/",
                "https://mirror2.libgen.test/",
            )
            assert cfg.download_mirrors == ("https://spa1.libgen.test/",)
            # Second call hits cache
            cfg2 = await load_mirror_config(client, db)
            assert cfg2 == cfg
            assert calls["cfg"] == 1

            # Custom mirrors prepend ahead of remote mirrors
            db.set_settings_overrides({"libgen_mirrors": "custom.libgen.test"})
            cfg3 = await load_mirror_config(client, db)
            assert cfg3.source == "custom"
            assert cfg3.search_mirrors[0] == "https://custom.libgen.test/"
            assert "https://mirror1.libgen.test/" in cfg3.search_mirrors

    run(_run_remote())

    # 2) Fallback when remote config is unreachable
    reset_libgen_state()
    db.set_settings_overrides({"libgen_mirrors": ""})

    def fail_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    async def _run_fallback() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
            cfg = await load_mirror_config(client, db)
            assert cfg.source == "fallback"
            assert "https://libgen.li/" in cfg.search_mirrors
            assert "https://randombook.org/" in cfg.download_mirrors

    run(_run_fallback())


def test_search_failover_language_filter_and_direct_md5(db: Database) -> None:
    src = LibgenSource()

    # Direct MD5 code lookup bypasses search completely.
    async def _run_direct() -> None:
        def unused(request: httpx.Request) -> httpx.Response:
            raise AssertionError("direct MD5 should not hit network")

        async with httpx.AsyncClient(transport=httpx.MockTransport(unused)) as client:
            opts = await src.find_options(
                BookQuery(title="Pride and Prejudice", code=SAMPLE_MD5_EPUB),
                client,
                db,
            )
            assert len(opts) == 1
            assert opts[0].file_id == SAMPLE_MD5_EPUB

    run(_run_direct())

    # Mirror 1 returns DB overload; mirror 2 succeeds; language filter keeps English only.
    db.set_settings_overrides({"libgen_language": "english"})
    requested_hosts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == CONFIGURATION_URL:
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        requested_hosts.append(request.url.host)
        if request.url.host == "mirror1.libgen.test":
            return httpx.Response(
                200,
                text='<div class="alert-danger">Too many connections</div>',
                headers={"content-type": "text/html"},
            )
        if request.url.host == "mirror2.libgen.test":
            return httpx.Response(
                200,
                text=SAMPLE_SEARCH_HTML,
                headers={"content-type": "text/html"},
            )
        return httpx.Response(404)

    async def _run_search() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            opts = await src.find_options(
                BookQuery(title="Pride and Prejudice", author="Jane Austen"),
                client,
                db,
            )
            assert requested_hosts == ["mirror1.libgen.test", "mirror2.libgen.test"]
            assert len(opts) == 1
            assert opts[0].source_id == "libgen"
            assert opts[0].file_id == SAMPLE_MD5_EPUB
            assert opts[0].format == "epub"
            assert "English" in opts[0].details

    run(_run_search())


def test_download_via_libgen_plus_ads_page(db: Database) -> None:
    epub_bytes = make_epub("Pride and Prejudice", "Jane Austen")
    src = LibgenSource()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == CONFIGURATION_URL:
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        if request.url.path == "/ads.php":
            return httpx.Response(
                200,
                text=SAMPLE_ADS_HTML,
                headers={"content-type": "text/html"},
            )
        if request.url.path == "/get.php" and request.url.params.get("key") == "ABCDEF123456":
            return httpx.Response(
                200,
                content=epub_bytes,
                headers={
                    "content-type": "application/epub+zip",
                    "content-disposition": 'attachment; filename="Pride and Prejudice.epub"',
                },
            )
        return httpx.Response(404)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            data, filename = await src.fetch_epub(SAMPLE_MD5_EPUB, "", client, db)
            assert data == epub_bytes
            assert filename == "Pride and Prejudice.epub"

    run(_run())


def test_download_failover_from_plus_mirrors_to_spa_mirror(db: Database) -> None:
    epub_bytes = make_epub("Pride and Prejudice", "Jane Austen")
    src = LibgenSource()

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == CONFIGURATION_URL:
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        # Both LibGen+ mirrors fail (404 / 503)
        if request.url.host in ("mirror1.libgen.test", "mirror2.libgen.test"):
            return httpx.Response(404, text="not found", headers={"content-type": "text/html"})
        # SPA mirror lists encrypted link
        if request.url.host == "spa1.libgen.test" and request.url.path == "/api/download/links-by-id":
            assert request.url.params.get("id") == SAMPLE_MD5_EPUB
            return httpx.Response(
                200,
                json={
                    "isError": False,
                    "result": {
                        "links": ["https://cdn.libgen.test/?l=ENCRYPTED_TOKEN_123"],
                    },
                },
            )
        # SPA decrypt endpoint returns relative downloadLink
        if (
            request.url.host == "cdn.libgen.test"
            and request.url.path == "/api/decrypt"
            and request.method == "POST"
        ):
            assert request.url.params.get("l") == "ENCRYPTED_TOKEN_123"
            return httpx.Response(200, json={"downloadLink": "/files/pride.epub"})
        if request.url.host == "cdn.libgen.test" and request.url.path == "/files/pride.epub":
            return httpx.Response(
                200,
                content=epub_bytes,
                headers={
                    "content-type": "application/octet-stream",
                    "content-disposition": 'attachment; filename="Pride_SPA.epub"',
                },
            )
        return httpx.Response(404)

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            data, filename = await src.fetch_epub(SAMPLE_MD5_EPUB, "", client, db)
            assert data == epub_bytes
            assert filename == "Pride_SPA.epub"

    run(_run())


def test_download_raises_libgen_error_when_all_mirrors_fail(db: Database) -> None:
    src = LibgenSource()

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == CONFIGURATION_URL:
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        return httpx.Response(404, text="missing", headers={"content-type": "text/html"})

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(LibgenError, match="across all mirrors"):
                await src.fetch_epub(SAMPLE_MD5_EPUB, "", client, db)

    run(_run())


def test_fetch_epub_endpoint_and_status_endpoint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    epub_bytes = make_epub("Pride and Prejudice", "Jane Austen")
    test_db = Database(db_path=tmp_path / "foir.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "libgen_enabled", True)
    monkeypatch.setattr(settings, "books_dir", tmp_path / "books")

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == CONFIGURATION_URL:
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        if request.url.path == "/index.php":
            return httpx.Response(200, text=SAMPLE_SEARCH_HTML, headers={"content-type": "text/html"})
        if request.url.path == "/ads.php":
            return httpx.Response(200, text=SAMPLE_ADS_HTML, headers={"content-type": "text/html"})
        if request.url.path == "/get.php":
            return httpx.Response(
                200,
                content=epub_bytes,
                headers={
                    "content-type": "application/epub+zip",
                    "content-disposition": 'attachment; filename="Pride and Prejudice.epub"',
                },
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient

    def mock_client(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", mock_client)

    client = TestClient(main_module.app)

    # 1) Status endpoint reports mirrors
    st = client.get("/api/sources/libgen/status")
    assert st.status_code == 200
    body = st.json()
    assert body["enabled"] is True
    assert body["config_source"] == "remote"
    assert len(body["search_mirrors"]) == 2
    assert len(body["download_mirrors"]) == 1

    # 2) /api/fetch-epub?source=libgen downloads and validates the EPUB
    resp = client.get(
        "/api/fetch-epub",
        params={"title": "Pride and Prejudice", "author": "Jane Austen", "source": "libgen"},
    )
    assert resp.status_code == 200, resp.text
    assert resp.headers["x-foir-source"] == "libgen"
    assert resp.content == epub_bytes

    # 3) Disabling via settings turns off status
    test_db.set_settings_overrides({"libgen_enabled": False})
    disabled_status = run(libgen_status(test_db))
    assert disabled_status["enabled"] is False
    assert disabled_status["config_source"] == "disabled"


def test_exact_edition_ranks_above_spinoff_variation(db: Database) -> None:
    spinoff_md5 = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
    exact_md5 = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
    html = f"""
    <html><body>
    <table id="tablelibgen">
      <thead><tr><th>Title</th><th>Author(s)</th><th>Publisher</th><th>Year</th><th>Language</th><th>Pages</th><th>Size</th><th>Ext.</th><th>Mirrors</th></tr></thead>
      <tbody>
        <tr>
          <td><a href="edition.php?id=1">Pride, Prejudice and Wicked Pleasure</a></td>
          <td>Austen, Jane &amp; Brown, Em</td>
          <td></td><td>2023</td><td>English</td><td>0</td><td>5 MB</td><td>epub</td>
          <td><a href="/ads.php?md5={spinoff_md5}">1</a></td>
        </tr>
        <tr>
          <td><a href="edition.php?id=2">Pride and Prejudice</a></td>
          <td>Jane Austen</td>
          <td>Penguin</td><td>2003</td><td>English</td><td>432</td><td>406 KB</td><td>epub</td>
          <td><a href="/ads.php?md5={exact_md5}">1</a></td>
        </tr>
      </tbody>
    </table>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == CONFIGURATION_URL:
            return httpx.Response(200, json=SAMPLE_CONFIG_JSON)
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    src = LibgenSource()

    async def _run() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            opts = await src.find_options(
                BookQuery(title="Pride and Prejudice", author="Jane Austen"),
                client,
                db,
            )
            assert len(opts) == 2
            assert opts[0].file_id == exact_md5

    run(_run())
