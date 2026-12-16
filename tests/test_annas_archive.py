"""Tests for the native Anna's Archive book source (app/sources/annas_archive.py)."""

from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.services.admin_auth import reset_admin_login_rate_limit
from app.services.epub_validation import validate_epub
from app.sources.annas_archive import (
    AnnasArchiveError,
    AnnasArchiveSource,
    parse_search_results,
    reset_annas_archive_state,
)
from app.sources.base import BookQuery
from app.sources.registry import fetch_order_sources, get_source

MD5_PRIDE = "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"
MD5_PDF = "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
MD5_OTHER = "cccccccccccccccccccccccccccccccc"
SECRET = "super-secret-account-key"
BASE = "https://annas-archive.gd"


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


def search_html() -> str:
    return f"""
    <html><body>
      <div class="flex pt-3">
        <div id="list_cover_aarecord_id__1"><img src="/covers/pride.jpg"></div>
        <div>
          <a class="js-vim-focus" href="/md5/{MD5_PRIDE}">
            Pride and Prejudice
          </a>
          <a href="/author/jane-austen">
            <span class="mdi icon-[mdi--user-edit]"></span>Jane Austen
          </a>
          <a href="/publisher/penguin">
            <span class="icon-[mdi--company]"></span>Penguin Classics
          </a>
          <div class="font-semibold text-sm leading-[1.2]">
            English [en] · EPUB · 1.2MB · 1813 · 📕 Book (fiction)
          </div>
        </div>
      </div>
      <div class="flex pt-3">
        <div>
          <a class="js-vim-focus" href="/md5/{MD5_PDF}">Pride and Prejudice</a>
          <div class="font-semibold text-sm leading-[1.2]">
            English [en] · PDF · 3.0MB · 1813
          </div>
        </div>
      </div>
      <div class="flex pt-3">
        <div>
          <a class="js-vim-focus" href="/md5/{MD5_OTHER}">Moby Dick</a>
          <a href="/author/herman">
            <span class="icon-[mdi--user-edit]"></span>Herman Melville
          </a>
          <div>English [en] · EPUB · 0.8MB · 1851</div>
        </div>
      </div>
      <a class="js-vim-focus" href="/md5/not-a-valid-hash">Broken</a>
    </body></html>
    """


def configured_db(tmp_path: Path) -> Database:
    database = Database(db_path=tmp_path / "annas.db")
    database.set_settings_overrides(
        {
            "annas_archive_enabled": "true",
            "annas_archive_secret_key": SECRET,
            "annas_archive_url": BASE,
        }
    )
    return database


@pytest.fixture(autouse=True)
def clean_state() -> None:
    reset_annas_archive_state()


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


def test_parse_search_results_extracts_cards() -> None:
    results = parse_search_results(search_html(), BASE)
    assert [r["md5"] for r in results] == [MD5_PRIDE, MD5_PDF, MD5_OTHER]

    first = results[0]
    assert first["title"] == "Pride and Prejudice"
    assert first["author"] == "Jane Austen"
    assert first["publisher"] == "Penguin Classics"
    assert first["format"] == "epub"
    assert first["year"] == "1813"
    assert first["language"] == "English [en]"
    assert first["size"] == "1.2MB"
    assert first["cover_url"] == f"{BASE}/covers/pride.jpg"
    assert first["url"] == f"{BASE}/md5/{MD5_PRIDE}"

    # PDF card is parsed too; the source filters it out later.
    assert results[1]["format"] == "pdf"
    assert results[1]["author"] == ""
    assert results[1]["cover_url"] is None


def test_source_configuration_requires_enable_key_and_https(tmp_path: Path) -> None:
    src = AnnasArchiveSource()
    assert not src.is_configured(Database(db_path=tmp_path / "empty.db"))

    db = Database(db_path=tmp_path / "enabled.db")
    db.set_settings_overrides({"annas_archive_enabled": "true"})
    assert not src.is_configured(db)

    db.set_settings_overrides(
        {
            "annas_archive_secret_key": SECRET,
            "annas_archive_url": "http://annas-archive.gd",
        }
    )
    assert not src.is_configured(db)

    db.set_settings_overrides({"annas_archive_url": BASE})
    assert src.is_configured(db)


def test_registry_includes_configured_annas_source(tmp_path: Path) -> None:
    assert get_source("annas_archive") is not None
    db = configured_db(tmp_path)
    assert "annas_archive" in [s.source_id for s in fetch_order_sources(db)]


def test_search_filters_epubs_and_caches_login(tmp_path: Path) -> None:
    db = configured_db(tmp_path)
    calls: dict[str, Any] = {"login": 0, "search": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/account/":
            calls["login"] += 1
            assert SECRET in request.content.decode()
            return httpx.Response(
                302,
                headers={
                    "location": "/account/",
                    "set-cookie": "aa_account_id2=session1; Path=/; HttpOnly",
                },
            )
        if request.method == "GET" and request.url.path == "/search":
            calls["search"] += 1
            assert request.headers.get("cookie") == "aa_account_id2=session1"
            assert parse_qs(request.url.query.decode())["q"] == [
                "Pride and Prejudice Jane Austen"
            ]
            return httpx.Response(
                200, text=search_html(), headers={"content-type": "text/html"}
            )
        return httpx.Response(404)

    async def go() -> list:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            src = AnnasArchiveSource()
            query = BookQuery(title="Pride and Prejudice", author="Jane Austen")
            first = await src.find_options(query, client, db)
            await src.find_options(query, client, db)
            return first

    options = run(go())
    assert [o.file_id for o in options] == [MD5_PRIDE]  # PDF + wrong book dropped
    assert options[0].source_id == "annas_archive"
    assert options[0].kind == "epub"
    assert options[0].format == "epub"
    assert options[0].can_send_to_kindle
    assert options[0].url == f"{BASE}/md5/{MD5_PRIDE}"
    assert "Jane Austen" in options[0].details
    assert calls == {"login": 1, "search": 2}


def test_md5_code_skips_search(tmp_path: Path) -> None:
    db = configured_db(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("MD5 code lookup should not make HTTP requests")

    async def go() -> list:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AnnasArchiveSource().find_options(
                BookQuery(code=MD5_PRIDE, title="Pride and Prejudice"), client, db
            )

    options = run(go())
    assert [o.file_id for o in options] == [MD5_PRIDE]
    assert options[0].url == f"{BASE}/md5/{MD5_PRIDE}"


def test_expired_session_is_refreshed_once(tmp_path: Path) -> None:
    db = configured_db(tmp_path)
    calls: dict[str, int] = {"login": 0, "search": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path == "/account/":
            calls["login"] += 1
            return httpx.Response(
                302,
                headers={
                    "location": "/account/",
                    "set-cookie": f"aa_account_id2=session{calls['login']}; Path=/",
                },
            )
        if request.method == "GET" and request.url.path == "/search":
            calls["search"] += 1
            if request.headers.get("cookie") == "aa_account_id2=session1":
                return httpx.Response(302, headers={"location": "/search?check=1"})
            return httpx.Response(200, text=search_html())
        return httpx.Response(404)

    async def go() -> list:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AnnasArchiveSource().find_options(
                BookQuery(title="Pride and Prejudice"), client, db
            )

    options = run(go())
    assert [o.file_id for o in options] == [MD5_PRIDE]
    assert calls == {"login": 2, "search": 2}


def test_bad_key_error_does_not_echo_secret(tmp_path: Path) -> None:
    db = configured_db(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<form>login</form>")

    async def go() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await AnnasArchiveSource().find_options(
                BookQuery(title="Pride and Prejudice"), client, db
            )

    with pytest.raises(AnnasArchiveError) as exc_info:
        run(go())
    assert exc_info.value.code == "BAD_KEY"
    assert "rejected" in str(exc_info.value)
    assert SECRET not in str(exc_info.value)


def test_fetch_epub_resolves_fast_download_and_downloads(tmp_path: Path) -> None:
    db = configured_db(tmp_path)
    epub = make_epub("Pride and Prejudice", "Jane Austen")
    calls: dict[str, int] = {"fast": 0, "cdn": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/dyn/api/fast_download.json":
            calls["fast"] += 1
            params = parse_qs(request.url.query.decode())
            assert params == {"md5": [MD5_PRIDE], "key": [SECRET]}
            return httpx.Response(
                200,
                json={
                    "download_url": (
                        "https://cdn.example/files/Pride%20and%20Prejudice.epub?token=abc"
                    )
                },
            )
        if request.method == "GET" and request.url.host == "cdn.example":
            calls["cdn"] += 1
            return httpx.Response(
                200, content=epub, headers={"content-type": "application/epub+zip"}
            )
        return httpx.Response(404)

    async def go() -> tuple[bytes, str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AnnasArchiveSource().fetch_epub(MD5_PRIDE, "", client, db)

    raw, filename = run(go())
    assert validate_epub(raw).valid
    assert filename == "Pride and Prejudice.epub"
    assert calls == {"fast": 1, "cdn": 1}


def test_fetch_epub_rejects_html_error_page(tmp_path: Path) -> None:
    db = configured_db(tmp_path)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/dyn/api/fast_download.json":
            return httpx.Response(200, json={"download_url": "https://cdn.example/book.epub"})
        return httpx.Response(
            200, text="<html>expired</html>", headers={"content-type": "text/html"}
        )

    async def go() -> tuple[bytes, str]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await AnnasArchiveSource().fetch_epub(MD5_PRIDE, "", client, db)

    with pytest.raises(ValueError, match="HTML page"):
        run(go())


def test_admin_settings_redacts_annas_secret_key(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "admin_annas.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "admin_password", "")
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    reset_admin_login_rate_limit()
    client = TestClient(main_module.app)
    assert client.post("/api/admin/setup", json={"password": "pw-for-tests"}).status_code == 200

    res = client.put(
        "/api/admin/settings",
        json={
            "annas_archive_enabled": True,
            "annas_archive_secret_key": SECRET,
            "annas_archive_url": BASE,
        },
    )
    assert res.status_code == 200
    body = res.json()
    assert body["annas_archive_enabled"] is True
    assert body["annas_archive_url"] == BASE
    assert body["annas_archive_secret_key"] == ""
    assert body["annas_archive_secret_key_set"] is True
    assert SECRET not in res.text

    # Blank secret on a later save keeps the stored key.
    res2 = client.put(
        "/api/admin/settings",
        json={"annas_archive_url": BASE, "annas_archive_secret_key": ""},
    )
    assert res2.status_code == 200
    assert res2.json()["annas_archive_secret_key_set"] is True
