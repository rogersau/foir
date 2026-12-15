"""Tests for Watch List (upcoming books auto-download) and Monitored Series."""

from __future__ import annotations

import io
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.config import settings
from app.db import Database
from app.models import SourceOption
from app.services.watchlist import check_watchlist
from app.sources.base import BookSource
from app.sources.registry import register_source


def _make_epub(title: str, creator: str, identifier: str = "urn:isbn:9780141439518") -> bytes:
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
        zf.writestr("OEBPS/c1.xhtml", "<html><body><p>chapter one</p></body></html>")
    return buf.getvalue()


class FakeWatchSource(BookSource):
    source_id = "watchfake"
    display_name = "Watch Fake Source"
    supports_epub_download = True

    def __init__(self, books_by_lower_title: dict[str, bytes]) -> None:
        self._books = books_by_lower_title
        self.queries: list[str] = []

    async def find_options(self, query, client, db):  # type: ignore[override]
        self.queries.append(query.title)
        key = query.title.strip().lower()
        if key not in self._books:
            return []
        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label="Watch Fake EPUB",
                url=f"https://fake.example/{key}.epub",
                file_id=key,
                format="epub",
                can_send_to_kindle=True,
                details=query.title,
            )
        ]

    async def fetch_epub(self, file_id, url, client, db):  # type: ignore[override]
        return self._books[file_id], f"{file_id}.epub"


def _unregister(source_id: str) -> None:
    from app.sources import registry as reg

    reg._SOURCES[:] = [s for s in reg._SOURCES if s.source_id != source_id]


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    test_db = Database(db_path=tmp_path / "watchlist_test.db")
    books_dir = tmp_path / "books"
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(settings, "books_dir", books_dir)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    client = TestClient(main_module.app)
    yield client, test_db, books_dir
    _unregister("watchfake")


@pytest.mark.asyncio
async def test_watchlist_auto_downloads_only_once_released(isolated_env, monkeypatch: pytest.MonkeyPatch):
    client, test_db, books_dir = isolated_env
    monkeypatch.setattr("app.services.watchlist.is_hardcover_configured", lambda _db: False)

    future_date = (date.today() + timedelta(days=45)).isoformat()
    past_date = (date.today() - timedelta(days=1)).isoformat()

    # Add an upcoming book and an already-released book
    resp_future = client.post(
        "/api/watchlist/items",
        json={
            "title": "Shadow Tempest",
            "author": "Jane Writer",
            "release_date": future_date,
            "auto_download": True,
        },
    )
    assert resp_future.status_code == 200
    future_item = resp_future.json()
    assert future_item["status"] == "watching"
    assert future_item["is_released"] is False
    assert "Coming" in future_item["timing_label"]

    resp_released = client.post(
        "/api/watchlist/items",
        json={
            "title": "Crimson Dawn",
            "author": "Jane Writer",
            "release_date": past_date,
            "auto_download": True,
        },
    )
    assert resp_released.status_code == 200
    released_item = resp_released.json()
    assert released_item["is_released"] is True

    # Register fake source that has BOTH EPUBs
    src = FakeWatchSource(
        {
            "shadow tempest": _make_epub("Shadow Tempest", "Jane Writer"),
            "crimson dawn": _make_epub("Crimson Dawn", "Jane Writer"),
        }
    )
    register_source(src)

    # Run check_watchlist today: only Crimson Dawn should auto-download; Shadow Tempest waits!
    res = await check_watchlist(test_db, force_download_check=True)
    assert res["downloaded"] == 1
    assert res["downloaded_titles"] == ["Crimson Dawn"]
    assert "Shadow Tempest" not in src.queries

    # Verify Crimson Dawn was saved to books/ and added to library on to-read shelf
    books = client.get("/api/books").json()
    assert len(books) == 1
    assert books[0]["title"] == "Crimson Dawn"
    assert books[0]["shelf"] == "to-read"
    assert books[0]["has_epub"] is True
    assert len(list(books_dir.glob("*.epub"))) == 1

    # Verify Watch List state
    overview = client.get("/api/watchlist").json()
    by_title = {i["title"]: i for i in overview["items"]}
    assert by_title["Crimson Dawn"]["status"] == "downloaded"
    assert by_title["Crimson Dawn"]["book_id"] == books[0]["id"]
    assert by_title["Shadow Tempest"]["status"] == "watching"

    # Now fast-forward date past Shadow Tempest's release date -> it auto-downloads!
    res_later = await check_watchlist(
        test_db,
        force_download_check=True,
        today=date.today() + timedelta(days=50),
    )
    assert res_later["downloaded"] == 1
    assert res_later["downloaded_titles"] == ["Shadow Tempest"]
    assert len(list(books_dir.glob("*.epub"))) == 2


@pytest.mark.asyncio
async def test_watchlist_rejects_mismatched_epub_and_retries(isolated_env, monkeypatch: pytest.MonkeyPatch):
    client, test_db, books_dir = isolated_env
    monkeypatch.setattr("app.services.watchlist.is_hardcover_configured", lambda _db: False)

    past_date = (date.today() - timedelta(days=2)).isoformat()
    created = client.post(
        "/api/watchlist/items",
        json={
            "title": "Exact Expected Novel",
            "author": "Real Author",
            "release_date": past_date,
            "auto_download": True,
        },
    ).json()

    # Fake source serves a completely different book
    src = FakeWatchSource(
        {
            "exact expected novel": _make_epub("Completely Different Book", "Wrong Person"),
        }
    )
    register_source(src)

    dl = client.post(f"/api/watchlist/items/{created['id']}/download").json()
    assert dl["downloaded"] is False
    assert dl["item"]["status"] == "watching"
    assert list(books_dir.glob("*.epub")) == []


@pytest.mark.asyncio
async def test_monitored_series_tracks_upcoming_and_auto_downloads_on_release(
    isolated_env, monkeypatch: pytest.MonkeyPatch
):
    client, test_db, books_dir = isolated_env
    monkeypatch.setattr("app.services.watchlist.is_hardcover_configured", lambda _db: False)

    # Reader owns Book 1 of "The Empyrean"
    test_db.upsert_book(
        {
            "title": "Fourth Wing",
            "author": "Rebecca Yarros",
            "shelf": "read",
            "series_name": "The Empyrean",
            "series_position": 1.0,
            "series_id": 4242,
        }
    )

    upcoming_date = (date.today() + timedelta(days=30)).isoformat()
    # Seed series cache with Book 1 (owned), Book 2 (already out before monitoring),
    # Book 2.5 (upcoming novella), and Book 4 (upcoming main installment)
    test_db.upsert_series_cache(
        "hc:4242",
        "The Empyrean",
        [
            {
                "position": 1.0,
                "title": "Fourth Wing",
                "author": "Rebecca Yarros",
                "release_date": "2023-05-02",
                "published_year": 2023,
            },
            {
                "position": 2.0,
                "title": "Iron Flame",
                "author": "Rebecca Yarros",
                "release_date": "2023-11-07",
                "published_year": 2023,
            },
            {
                "position": 2.5,
                "title": "Empyrean Novella",
                "author": "Rebecca Yarros",
                "release_date": upcoming_date,
                "published_year": date.today().year + 1,
            },
            {
                "position": 4.0,
                "title": "Empyrean Book Four",
                "author": "Rebecca Yarros",
                "release_date": upcoming_date,
                "published_year": date.today().year + 1,
            },
        ],
        series_id=4242,
    )

    # Monitor the series (include_novellas defaults to False)
    mon_resp = client.post(
        "/api/watchlist/series",
        json={"series_name": "The Empyrean", "author": "Rebecca Yarros", "series_id": 4242},
    )
    assert mon_resp.status_code == 200
    mon_data = mon_resp.json()
    assert mon_data["added_books"] == 1
    assert mon_data["series"]["series_name"] == "The Empyrean"

    # Series overview now reports is_monitored = True
    series_list = client.get("/api/series").json()
    emp = next(s for s in series_list if s["series_name"] == "The Empyrean")
    assert emp["is_monitored"] is True
    assert emp["monitored_series_id"] == mon_data["series"]["id"]

    # Watch List should contain Book 4 (main upcoming) and NOT the novella or old Iron Flame
    overview = client.get("/api/watchlist").json()
    titles = [i["title"] for i in overview["items"]]
    assert titles == ["Empyrean Book Four"]
    assert overview["items"][0]["monitored_series_id"] == mon_data["series"]["id"]

    # When Book 4 comes out, check_watchlist auto-downloads it!
    src = FakeWatchSource(
        {
            "empyrean book four": _make_epub("Empyrean Book Four", "Rebecca Yarros"),
        }
    )
    register_source(src)

    res = await check_watchlist(
        test_db,
        today=date.today() + timedelta(days=35),
    )
    assert res["downloaded"] == 1
    assert res["downloaded_titles"] == ["Empyrean Book Four"]
    assert len(list(books_dir.glob("*.epub"))) == 1

    # Book 4 is now on the shelves in The Empyrean series with EPUB saved
    lib_books = {b["title"]: b for b in client.get("/api/books").json()}
    assert "Empyrean Book Four" in lib_books
    assert lib_books["Empyrean Book Four"]["has_epub"] is True
    assert lib_books["Empyrean Book Four"]["series_name"] == "The Empyrean"
    assert lib_books["Empyrean Book Four"]["series_position"] == 4.0

    # Enable include_novellas and re-check -> novella is now tracked too!
    ms_id = mon_data["series"]["id"]
    patch_resp = client.patch(
        f"/api/watchlist/series/{ms_id}",
        json={"include_novellas": True},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["include_novellas"] is True

    res2 = await check_watchlist(test_db)
    assert res2["new_series_books"] == 1
    ov2 = client.get("/api/watchlist").json()
    novella_item = next(i for i in ov2["items"] if i["title"] == "Empyrean Novella")
    assert novella_item["status"] == "watching"

    # Dismissing the auto-tracked novella prevents future scans from re-adding it
    del_resp = client.delete(f"/api/watchlist/items/{novella_item['id']}")
    assert del_resp.status_code == 200
    res3 = await check_watchlist(test_db)
    assert res3["new_series_books"] == 0
    ov3 = client.get("/api/watchlist").json()
    assert all(i["title"] != "Empyrean Novella" for i in ov3["items"])

    # Unmonitoring the series keeps the already-downloaded book item cleanly unlinked
    unmon = client.delete(f"/api/watchlist/series/{ms_id}")
    assert unmon.status_code == 200
    ov4 = client.get("/api/watchlist").json()
    assert ov4["monitored_series"] == []
    assert any(
        i["title"] == "Empyrean Book Four" and i["status"] == "downloaded"
        for i in ov4["items"]
    )


def test_watchlist_unwatch_undo_restores_standalone_and_series_items(isolated_env):
    client, test_db, _books_dir = isolated_env
    future_date = (date.today() + timedelta(days=60)).isoformat()

    # 1. Standalone watched book with notes, auto_download=False, and paused status
    created = client.post(
        "/api/watchlist/items",
        json={
            "title": "The Glass Heir",
            "author": "A. Author",
            "release_date": future_date,
            "series_name": "Glass Chronicles",
            "series_position": 2,
            "notes": "Preorder hardcover too",
            "auto_download": False,
        },
    ).json()
    paused = client.patch(
        f"/api/watchlist/items/{created['id']}",
        json={"status": "paused"},
    ).json()
    assert paused["status"] == "paused"

    # Unwatch (DELETE)
    del_resp = client.delete(f"/api/watchlist/items/{created['id']}")
    assert del_resp.status_code == 200
    assert client.get("/api/watchlist").json()["items"] == []

    # Undo (re-add + restore paused status)
    restored = client.post(
        "/api/watchlist/items",
        json={
            "title": paused["title"],
            "author": paused["author"],
            "isbn": paused["isbn"],
            "cover_url": paused["cover_url"],
            "release_date": paused["release_date"],
            "published_year": paused["published_year"],
            "series_name": paused["series_name"],
            "series_position": paused["series_position"],
            "series_id": paused["series_id"],
            "notes": paused["notes"],
            "auto_download": paused["auto_download"],
        },
    ).json()
    restored = client.patch(
        f"/api/watchlist/items/{restored['id']}",
        json={"status": "paused"},
    ).json()
    assert restored["title"] == "The Glass Heir"
    assert restored["release_date"] == future_date
    assert restored["notes"] == "Preorder hardcover too"
    assert restored["auto_download"] is False
    assert restored["series_name"] == "Glass Chronicles"
    assert restored["series_position"] == 2.0
    assert restored["status"] == "paused"

    # 2. Monitored-series book: DELETE soft-dismisses, Undo revives with monitored_series_id intact
    series_row, _ = test_db.upsert_monitored_series(
        {
            "series_key": "glass",
            "series_name": "Glass Chronicles",
            "author": "A. Author",
            "auto_download": True,
            "include_novellas": False,
        }
    )
    tracked, _ = test_db.upsert_watchlist_item(
        {
            "title": "The Glass Crown",
            "author": "A. Author",
            "release_date": future_date,
            "series_name": "Glass Chronicles",
            "series_position": 3,
            "monitored_series_id": series_row["id"],
            "auto_download": True,
        }
    )
    del_tracked = client.delete(f"/api/watchlist/items/{tracked['id']}")
    assert del_tracked.status_code == 200
    assert all(i["title"] != "The Glass Crown" for i in client.get("/api/watchlist").json()["items"])

    revived = client.post(
        "/api/watchlist/items",
        json={
            "title": tracked["title"],
            "author": tracked["author"],
            "release_date": tracked["release_date"],
            "series_name": tracked["series_name"],
            "series_position": tracked["series_position"],
            "auto_download": tracked["auto_download"],
        },
    ).json()
    assert revived["status"] == "watching"
    assert revived["monitored_series_id"] == series_row["id"]

