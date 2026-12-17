"""Tests for English-by-default EPUB language filtering and verification."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services.epub_language import (
    detect_epub_text_language,
    effective_epub_language,
    epub_matches_language,
    has_foreign_edition_marker,
    language_matches,
    normalize_language_code,
)
from app.services.epub_validation import validate_epub
from app.services.watchlist import try_download_watchlist_item
from app.sources.base import BookQuery, BookSource
from app.sources.gutendex import GutendexSource
from app.sources.libgen import CONFIGURATION_URL, LibgenSource, reset_libgen_state
from app.sources.opds import OPDSSource
from app.sources.registry import register_source
from app.sources.zlib_cli import ZlibCliSource, reset_zlib_cli_state

GERMAN_PROSE = (
    "Der Wind wehte durch die dunklen Straßen der Stadt, und sie wusste nicht, "
    "ob sie noch einmal zurückkehren würde. Ich habe ihm gesagt, dass er nicht "
    "auf mich warten soll, aber er stand trotzdem vor dem Haus mit einer Lampe "
    "in der Hand. Es war kalt und dunkel, doch in seinen Augen lag noch immer "
    "das Licht aus dem letzten Sommer. Wenn wir durch den Wald gehen, hören wir "
    "die Stimmen der Vergangenheit und denken an alles, was wir verloren haben. "
) * 5

ENGLISH_PROSE = (
    "The wind blew through the dark streets of the city, and she did not know "
    "whether she would ever return again. I told him that he should not wait "
    "for me, but he still stood outside the house with a lantern in his hand. "
    "It was cold and dark, yet in his eyes there was still the light from last "
    "summer. When we walk through the woods, we hear the voices of the past "
    "and think about everything that we have lost along the way. "
) * 5


def make_epub(
    title: str,
    creator: str,
    *,
    language: str | None = "en",
    body: str = "<p>Chapter one begins here.</p>",
    identifier: str = "urn:isbn:9780141439518",
) -> bytes:
    buf = io.BytesIO()
    container = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        "<rootfiles>"
        '<rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
        "</rootfiles></container>"
    )
    lang_xml = f"<dc:language>{language}</dc:language>" if language is not None else ""
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<package xmlns="http://www.idpf.org/opf" version="3.0">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f"<dc:title>{title}</dc:title>"
        f"<dc:creator>{creator}</dc:creator>"
        f"<dc:identifier>{identifier}</dc:identifier>"
        f"{lang_xml}"
        "</metadata>"
        '<manifest><item id="c1" href="chapter1.xhtml" media-type="application/xhtml+xml"/></manifest>'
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
        zf.writestr("OEBPS/chapter1.xhtml", f"<html><body>{body}</body></html>")
    return buf.getvalue()


class _MultiPayloadSource(BookSource):
    source_id = "langtest"
    display_name = "Language Test Source"
    supports_epub_download = True

    def __init__(self, payloads: dict[str, bytes]) -> None:
        self._payloads = payloads

    async def find_options(self, query: BookQuery, client: Any, db: Database) -> list[SourceOption]:
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label=f"Candidate {fid}",
                url=f"https://lang.example/{fid}.epub",
                file_id=fid,
                format="epub",
                can_send_to_kindle=True,
                details=query.title,
            )
            for fid in self._payloads
        ]

    async def fetch_epub(
        self, file_id: str, url: str, client: Any, db: Database
    ) -> tuple[bytes, str]:
        return self._payloads[file_id], f"{file_id}.epub"


def _unregister(source_id: str) -> None:
    from app.sources import registry as reg

    reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != source_id]


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("en", "en"),
        ("en-US", "en"),
        ("EN_GB", "en"),
        ("eng", "en"),
        ("English", "en"),
        ("de", "de"),
        ("de-AT", "de"),
        ("deu", "de"),
        ("ger", "de"),
        ("German", "de"),
        ("Deutsch", "de"),
        ("fr", "fr"),
        ("Français", "fr"),
        ("hu", "hu"),
        ("und", ""),
        ("", ""),
        ("any", ""),
    ],
)
def test_normalize_language_code(raw: str, expected: str) -> None:
    assert normalize_language_code(raw) == expected


def test_language_matches_and_foreign_edition_markers() -> None:
    assert language_matches("en-US", "english")
    assert language_matches("English", "en")
    assert not language_matches("de", "english")
    assert not language_matches("German", "english")
    assert language_matches("", "english", allow_unknown=True)
    assert not language_matches("", "english", allow_unknown=False)
    assert language_matches("de", "any")

    assert has_foreign_edition_marker("Haunting Adeline (German Edition)")
    assert has_foreign_edition_marker("Haunting Adeline (Deutsche Ausgabe)")
    assert has_foreign_edition_marker("Penelope (Séquence D'Amour t. 3) (French Edition)")
    assert has_foreign_edition_marker("Book Title [Deutsch]")
    assert not has_foreign_edition_marker("The French Lieutenant's Woman")
    assert not has_foreign_edition_marker("Haunting Adeline")
    assert not has_foreign_edition_marker("German for Beginners")


def test_validate_epub_extracts_language_and_matches_language() -> None:
    de_epub = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="de",
        body=f"<p>{GERMAN_PROSE}</p>",
    )
    de_val = validate_epub(de_epub)
    assert de_val.valid
    assert de_val.language == "de"
    ok, detected, reason = epub_matches_language(de_val, de_epub, "english")
    assert not ok
    assert detected == "de"
    assert "dc:language" in reason

    # Even if dc:language was wrongly tagged as "en", German body prose is caught!
    mistagged = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="en",
        body=f"<p>{GERMAN_PROSE}</p>",
    )
    mistagged_val = validate_epub(mistagged)
    assert detect_epub_text_language(mistagged) == "de"
    ok2, detected2, reason2 = epub_matches_language(mistagged_val, mistagged, "english")
    assert not ok2
    assert detected2 == "de"
    assert "body text" in reason2

    # Untagged German EPUB is also caught via prose.
    untagged_de = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language=None,
        body=f"<p>{GERMAN_PROSE}</p>",
    )
    ok3, detected3, _ = epub_matches_language(validate_epub(untagged_de), untagged_de, "english")
    assert not ok3
    assert detected3 == "de"

    # Real English prose passes cleanly.
    en_epub = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="en-US",
        body=f"<p>{ENGLISH_PROSE}</p>",
    )
    ok4, _, _ = epub_matches_language(validate_epub(en_epub), en_epub, "english")
    assert ok4

    # Setting "any" allows non-English EPUBs.
    ok5, _, _ = epub_matches_language(de_val, de_epub, "any")
    assert ok5


def test_effective_epub_language_defaults_to_english(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "lang.db")
    assert effective_epub_language(db) == "english"
    assert effective_epub_language(db, "zlib_cli") == "english"
    assert effective_epub_language(db, "libgen") == "english"

    db.set_settings_overrides({"zlib_cli_language": "any"})
    assert effective_epub_language(db, "zlib_cli") == ""
    assert effective_epub_language(db, "libgen") == "english"

    db.set_settings_overrides({"epub_language": "any", "zlib_cli_language": "", "libgen_language": ""})
    # Source-specific config defaults still apply when override is empty; explicit "any" disables.
    assert effective_epub_language(db) == ""


def test_fetch_epub_skips_german_and_returns_english_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "fetch_lang.db")
    monkeypatch.setattr(main_module, "db", test_db)
    german = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="de",
        body=f"<p>{GERMAN_PROSE}</p>",
    )
    english = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="en",
        body=f"<p>{ENGLISH_PROSE}</p>",
    )
    register_source(_MultiPayloadSource({"de_copy": german, "en_copy": english}))
    try:
        client = TestClient(main_module.app)
        resp = client.get(
            "/api/fetch-epub",
            params={"title": "Haunting Adeline", "author": "H.D. Carlton", "source": "langtest"},
        )
        assert resp.status_code == 200, resp.text
        val = validate_epub(resp.content)
        assert val.valid
        assert val.language == "en"
        assert resp.headers["x-foir-epub-language"] == "en"
        assert "en_copy" in resp.headers["x-foir-candidate"]
    finally:
        _unregister("langtest")


def test_fetch_epub_rejects_when_only_german_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "fetch_only_de.db")
    monkeypatch.setattr(main_module, "db", test_db)
    german = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="de",
        body=f"<p>{GERMAN_PROSE}</p>",
    )
    register_source(_MultiPayloadSource({"de_copy": german}))
    try:
        client = TestClient(main_module.app)
        resp = client.get(
            "/api/fetch-epub",
            params={"title": "Haunting Adeline", "author": "H.D. Carlton", "source": "langtest"},
        )
        assert resp.status_code == 422, resp.text
        body = resp.json()
        assert body["tried"][0]["status"] == "language_mismatch"
        assert body["tried"][0]["epub_language"] == "de"
        assert "language" in body["detail"].lower()

        # Disabling the filter via epub_language="any" allows the German copy.
        test_db.set_settings_overrides({"epub_language": "any"})
        resp_any = client.get(
            "/api/fetch-epub",
            params={"title": "Haunting Adeline", "author": "H.D. Carlton", "source": "langtest"},
        )
        assert resp_any.status_code == 200, resp_any.text
    finally:
        _unregister("langtest")


def test_zlib_cli_defaults_to_english_and_filters_german_results(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_zlib_cli_state()
    fake_cli = tmp_path / "zlib"
    log_path = tmp_path / "zlib.log"
    fake_cli.write_text(
        """#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open(os.environ["ZLIB_TEST_LOG"], "a") as fh:
    fh.write(json.dumps(args) + "\\n")
sys.stdout.write(json.dumps({
    "books": [
        {"id": "10:aaa", "name": "Haunting Adeline", "authors": ["H.D. Carlton"],
         "language": "german", "extension": "epub", "url": "https://z.test/10"},
        {"id": "20:bbb", "name": "Haunting Adeline (German Edition)", "authors": ["H.D. Carlton"],
         "language": "", "extension": "epub", "url": "https://z.test/20"},
        {"id": "30:ccc", "name": "Haunting Adeline", "authors": ["H.D. Carlton"],
         "language": "english", "extension": "epub", "url": "https://z.test/30"},
    ]
}) + "\\n")
"""
    )
    fake_cli.chmod(0o755)
    monkeypatch.setenv("ZLIB_TEST_LOG", str(log_path))

    db = Database(db_path=tmp_path / "zlib_lang.db")
    db.set_settings_overrides({"zlib_cli_path": str(fake_cli)})

    async def go() -> list[SourceOption]:
        async with httpx.AsyncClient() as client:
            return await ZlibCliSource().find_options(
                BookQuery(title="Haunting Adeline", author="H.D. Carlton"),
                client,
                db,
            )

    opts = asyncio.run(go())
    assert [o.file_id for o in opts] == ["30:ccc"]
    calls = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
    assert "--language" in calls[0]
    assert calls[0][calls[0].index("--language") + 1] == "english"

    # Setting "any" disables both the CLI flag and post-filtering.
    db.set_settings_overrides({"zlib_cli_language": "any"})
    opts_any = asyncio.run(go())
    assert len(opts_any) == 3
    calls = [json.loads(line) for line in log_path.read_text().splitlines() if line.strip()]
    assert "--language" not in calls[1]


def test_libgen_defaults_to_english_filtering(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    reset_libgen_state()
    monkeypatch.setattr(settings, "libgen_enabled", True)
    db = Database(db_path=tmp_path / "libgen_lang.db")
    md5_de = "11111111111111111111111111111111"
    md5_en = "22222222222222222222222222222222"
    html = f"""
    <html><body><table id="tablelibgen">
      <thead><tr><th>Title</th><th>Author(s)</th><th>Publisher</th><th>Year</th>
        <th>Language</th><th>Pages</th><th>Size</th><th>Ext.</th><th>Mirrors</th></tr></thead>
      <tbody>
        <tr>
          <td><a href="edition.php?id=1">Haunting Adeline</a></td>
          <td>H.D. Carlton</td><td>Verlag</td><td>2023</td><td>German</td>
          <td>500</td><td>1 MB</td><td>epub</td>
          <td><a href="/ads.php?md5={md5_de}">1</a></td>
        </tr>
        <tr>
          <td><a href="edition.php?id=2">Haunting Adeline</a></td>
          <td>H.D. Carlton</td><td>Indie</td><td>2022</td><td>English</td>
          <td>500</td><td>1 MB</td><td>epub</td>
          <td><a href="/ads.php?md5={md5_en}">1</a></td>
        </tr>
      </tbody>
    </table></body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == CONFIGURATION_URL:
            return httpx.Response(
                200,
                json={
                    "latest_version": "3.4.0",
                    "mirrors": [{"src": "https://lg.test/", "type": "libgen-plus"}],
                    "download_mirrors": [],
                },
            )
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    async def go() -> list[SourceOption]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            return await LibgenSource().find_options(
                BookQuery(title="Haunting Adeline", author="H.D. Carlton"), client, db
            )

    opts = asyncio.run(go())
    assert [o.file_id for o in opts] == [md5_en]


def test_gutendex_and_opds_filter_non_english(tmp_path: Path) -> None:
    db = Database(db_path=tmp_path / "public_lang.db")
    seen_params: dict[str, str] = {}

    def gutendex_handler(request: httpx.Request) -> httpx.Response:
        seen_params.update(dict(request.url.params))
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Frankenstein",
                        "languages": ["de"],
                        "formats": {"application/epub+zip": "https://g.test/de.epub"},
                    },
                    {
                        "title": "Frankenstein",
                        "languages": ["en"],
                        "formats": {"application/epub+zip": "https://g.test/en.epub"},
                    },
                ]
            },
        )

    async def run_gutendex() -> list[SourceOption]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(gutendex_handler)) as client:
            return await GutendexSource().find_options(
                BookQuery(title="Frankenstein", author="Mary Shelley"), client, db
            )

    g_opts = asyncio.run(run_gutendex())
    assert seen_params.get("languages") == "en"
    assert len(g_opts) == 1
    assert g_opts[0].url == "https://g.test/en.epub"

    db.set_settings_overrides({"opds_url": "https://opds.test/search?query={searchTerms}"})
    opds_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:dc="http://purl.org/dc/terms/">'
        "<entry><title>Haunting Adeline</title><dc:language>de</dc:language>"
        '<link rel="http://opds-spec.org/acquisition" type="application/epub+zip" href="/de.epub"/>'
        "</entry>"
        "<entry><title>Haunting Adeline</title><dc:language>en</dc:language>"
        '<link rel="http://opds-spec.org/acquisition" type="application/epub+zip" href="/en.epub"/>'
        "</entry></feed>"
    )

    def opds_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=opds_xml, headers={"content-type": "application/atom+xml"})

    async def run_opds() -> list[SourceOption]:
        async with httpx.AsyncClient(transport=httpx.MockTransport(opds_handler)) as client:
            return await OPDSSource().find_options(
                BookQuery(title="Haunting Adeline", author="H.D. Carlton"), client, db
            )

    o_opts = asyncio.run(run_opds())
    assert len(o_opts) == 1
    assert o_opts[0].url == "https://opds.test/en.epub"


def test_watchlist_auto_download_skips_german_candidate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    books_dir = tmp_path / "books"
    books_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    test_db = Database(db_path=tmp_path / "watch_lang.db")
    item, _ = test_db.upsert_watchlist_item(
        {"title": "Haunting Adeline", "author": "H.D. Carlton"}
    )

    german = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="de",
        body=f"<p>{GERMAN_PROSE}</p>",
    )
    english = make_epub(
        "Haunting Adeline",
        "H.D. Carlton",
        language="en",
        body=f"<p>{ENGLISH_PROSE}</p>",
    )
    fake_src = _MultiPayloadSource({"de_copy": german, "en_copy": english})
    monkeypatch.setattr("app.services.watchlist.fetch_order_sources", lambda _db: [fake_src])

    result = asyncio.run(try_download_watchlist_item(test_db, item))
    assert result["downloaded"] is True
    saved_files = list(books_dir.glob("*.epub"))
    assert len(saved_files) == 1
    assert validate_epub(saved_files[0].read_bytes()).language == "en"
