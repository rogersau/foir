"""Tests for the zlib CLI book source (app/sources/zlib_cli.py).

A fake `zlib` executable stands in for the real CLI: it answers the same
non-interactive JSON commands and exit codes.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.services.epub_validation import validate_epub
from app.sources.base import BookQuery
from app.sources.zlib_cli import (
    ZlibCliError,
    ZlibCliSource,
    reset_zlib_cli_state,
    zlib_cli_status,
)

FAKE_ZLIB = '''#!/usr/bin/env python3
import json, os, pathlib, sys

args = sys.argv[1:]
log = os.environ.get("FAKE_ZLIB_LOG")
if log:
    with open(log, "a") as fh:
        fh.write(json.dumps(args) + "\\n")

mode = os.environ.get("FAKE_ZLIB_MODE", "ok")


def emit(obj):
    sys.stdout.write(json.dumps(obj) + "\\n")


def books(query):
    return [
        {"id": "111:aaa", "name": "Pride and Prejudice", "authors": ["Jane Austen"],
         "year": "1813", "language": "english", "extension": "epub", "size": "1.2 MB",
         "isbn_13": "9780141439518", "url": "https://zlib.example/book/111"},
        {"id": "222:bbb", "name": "Emma", "authors": ["Jane Austen"],
         "year": "1815", "extension": "epub", "url": "https://zlib.example/book/222"},
        {"id": "333:ccc", "name": "Pride and Prejudice Study Guide", "authors": ["Someone Else"],
         "extension": "pdf", "url": "https://zlib.example/book/333"},
        {"id": "444", "name": "Pride and Prejudice", "authors": ["Jane Austen"],
         "extension": "epub", "url": "https://zlib.example/book/444"},
    ]


if args[:1] == ["version"]:
    print("zlib version v9.9.9")
    sys.exit(0)

if args[:1] == ["profile"]:
    if mode == "logged_out":
        sys.stderr.write("Not logged in. Run zlib login.\\n")
        sys.exit(3)
    emit({"daily_amount": 1, "daily_allowed": 10, "daily_remaining": 9, "quota_known": True})
    sys.exit(0)

if args[:1] == ["search"]:
    if mode == "logged_out":
        sys.stderr.write("Not logged in. Run zlib login.\\n")
        sys.exit(3)
    if mode == "network":
        sys.stderr.write("no usable domain; run zlib doctor\\n")
        sys.exit(4)
    emit({"books": books(args[1]), "page": 1, "total_pages": 1})
    sys.exit(0)

if args[:1] == ["download"]:
    ref = args[1]
    if mode == "logged_out":
        sys.stderr.write("Not logged in. Run zlib login.\\n")
        sys.exit(3)
    if mode == "outside":
        emit({"id": ref, "name": "Pride and Prejudice", "path": "/etc/hostname", "size": 1})
        sys.exit(0)
    target = pathlib.Path(args[args.index("--dir") + 1]) / "Pride and Prejudice.epub"
    target.write_bytes(pathlib.Path(os.environ["FAKE_ZLIB_EPUB"]).read_bytes())
    emit({"id": ref, "name": "Pride and Prejudice", "path": str(target), "size": target.stat().st_size})
    sys.exit(0)

sys.stderr.write("unknown command\\n")
sys.exit(2)
'''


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


@pytest.fixture(autouse=True)
def clean_state() -> None:
    reset_zlib_cli_state()


@pytest.fixture
def fake_zlib(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    binary = tmp_path / "zlib"
    binary.write_text(FAKE_ZLIB)
    binary.chmod(0o755)
    epub = tmp_path / "fixture.epub"
    epub.write_bytes(make_epub("Pride and Prejudice", "Jane Austen"))
    monkeypatch.setenv("FAKE_ZLIB_EPUB", str(epub))
    monkeypatch.setenv("FAKE_ZLIB_LOG", str(tmp_path / "calls.log"))
    monkeypatch.setenv("FAKE_ZLIB_MODE", "ok")
    return binary


@pytest.fixture
def db(fake_zlib: Path, tmp_path: Path) -> Database:
    database = Database(db_path=tmp_path / "zlib_cli.db")
    database.set_settings_overrides({"zlib_cli_path": str(fake_zlib)})
    return database


def calls(tmp_path: Path) -> list[list[str]]:
    log = tmp_path / "calls.log"
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


def run(coro):  # type: ignore[no-untyped-def]
    return asyncio.run(coro)


def test_search_keeps_only_matching_epubs_with_full_reference(db: Database, tmp_path: Path) -> None:
    src = ZlibCliSource()
    assert src.is_configured(db)

    async def go() -> list:
        async with httpx.AsyncClient() as client:
            return await src.find_options(
                BookQuery(title="Pride and Prejudice", author="Jane Austen"), client, db
            )

    options = run(go())
    assert [o.file_id for o in options] == ["111:aaa"]  # pdf and hash-less record dropped
    assert options[0].source_id == "zlib_cli"
    assert options[0].kind == "epub"
    assert options[0].can_send_to_kindle
    assert options[0].format == "epub"
    assert "Jane Austen" in options[0].details
    argv = calls(tmp_path)[0]
    assert argv[:2] == ["search", "Pride and Prejudice Jane Austen"]
    assert "--json" in argv and "--ext" in argv and "epub" in argv


def test_search_passes_language_filter(db: Database, tmp_path: Path) -> None:
    db.set_settings_overrides({"zlib_cli_language": "english"})

    async def go() -> list:
        async with httpx.AsyncClient() as client:
            return await ZlibCliSource().find_options(BookQuery(title="Emma"), client, db)

    run(go())
    argv = calls(tmp_path)[0]
    assert argv[argv.index("--language") + 1] == "english"


def test_isbn_query_prefers_the_record_listing_that_isbn(db: Database) -> None:
    async def go() -> list:
        async with httpx.AsyncClient() as client:
            return await ZlibCliSource().find_options(
                BookQuery(code="978-0-14-143951-8"), client, db
            )

    options = run(go())
    assert options[0].file_id == "111:aaa"


def test_id_hash_code_skips_search(db: Database, tmp_path: Path) -> None:
    async def go() -> list:
        async with httpx.AsyncClient() as client:
            return await ZlibCliSource().find_options(BookQuery(code="111:aaa"), client, db)

    options = run(go())
    assert [o.file_id for o in options] == ["111:aaa"]
    assert calls(tmp_path) == []


def test_download_returns_valid_epub_and_cleans_up(db: Database, tmp_path: Path) -> None:
    src = ZlibCliSource()

    async def go() -> tuple[bytes, str]:
        async with httpx.AsyncClient() as client:
            return await src.fetch_epub("111:aaa", "", client, db)

    raw, filename = run(go())
    assert validate_epub(raw).valid
    assert filename == "Pride and Prejudice.epub"
    argv = calls(tmp_path)[0]
    assert argv[:2] == ["download", "111:aaa"]
    workdir = Path(argv[argv.index("--dir") + 1])
    assert not workdir.exists()  # temporary download folder removed


def test_download_rejects_reference_without_hash(db: Database) -> None:
    async def go() -> None:
        async with httpx.AsyncClient() as client:
            await ZlibCliSource().fetch_epub("111", "", client, db)

    with pytest.raises(ValueError, match="id:hash"):
        run(go())


def test_download_rejects_path_outside_its_folder(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ZLIB_MODE", "outside")

    async def go() -> None:
        async with httpx.AsyncClient() as client:
            await ZlibCliSource().fetch_epub("111:aaa", "", client, db)

    with pytest.raises(ZlibCliError, match="outside"):
        run(go())


def test_logged_out_is_reported_once_then_cached(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ZLIB_MODE", "logged_out")
    src = ZlibCliSource()

    async def go() -> None:
        async with httpx.AsyncClient() as client:
            await src.find_options(BookQuery(title="Emma"), client, db)

    for _ in range(2):
        with pytest.raises(ZlibCliError, match="zlib login"):
            run(go())
    assert len(calls(tmp_path)) == 1  # second call answered from the cache

    reset_zlib_cli_state()
    with pytest.raises(ZlibCliError, match="zlib login"):
        run(go())
    assert len(calls(tmp_path)) == 2


def test_network_failure_mentions_doctor(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ZLIB_MODE", "network")

    async def go() -> None:
        async with httpx.AsyncClient() as client:
            await ZlibCliSource().find_options(BookQuery(title="Emma"), client, db)

    with pytest.raises(ZlibCliError, match="zlib doctor"):
        run(go())


def test_not_configured_without_binary_or_when_disabled(fake_zlib: Path, tmp_path: Path) -> None:
    missing = Database(db_path=tmp_path / "none.db")
    assert not ZlibCliSource().is_configured(missing)

    disabled = Database(db_path=tmp_path / "off.db")
    disabled.set_settings_overrides(
        {"zlib_cli_path": str(fake_zlib), "zlib_cli_enabled": False}
    )
    assert not ZlibCliSource().is_configured(disabled)


def test_binary_found_on_path(
    fake_zlib: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PATH", f"{fake_zlib.parent}{os.pathsep}{os.environ['PATH']}")
    plain = Database(db_path=tmp_path / "path.db")
    assert ZlibCliSource().is_configured(plain)


def test_status_reports_version_login_and_quota(db: Database) -> None:
    status = run(zlib_cli_status(db))
    assert status["version"] == "zlib version v9.9.9"
    assert status["logged_in"] is True
    assert status["quota_known"] is True
    assert status["daily_remaining"] == 9


def test_status_reports_logged_out(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAKE_ZLIB_MODE", "logged_out")
    status = run(zlib_cli_status(db))
    assert status["logged_in"] is False
    assert "zlib login" in status["detail"]


def test_fetch_epub_endpoint_uses_zlib_cli_source(
    db: Database, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main_module, "db", db)
    client = TestClient(main_module.app)
    r = client.get(
        "/api/fetch-epub",
        params={
            "title": "Pride and Prejudice",
            "author": "Jane Austen",
            "source": "zlib_cli",
        },
    )
    assert r.status_code == 200, r.text
    assert r.headers["x-foir-source"] == "zlib_cli"
    assert validate_epub(r.content).valid
