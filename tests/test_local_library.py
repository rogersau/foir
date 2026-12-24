"""Tests for BorrowBox and indyreads local library integration."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

import app.main as main_module
from app.db import Database, get_effective_setting
from app.services import borrowbox as bb_service
from app.services.users import get_user_db
from app.sources.base import BookQuery
from app.sources.borrowbox import BorrowBoxSource
from app.sources.indyreads import IndyreadsSource, normalize_indyreads_url
from app.sources.registry import find_all_options


def _next_html(payload: dict) -> str:
    return (
        '<!doctype html><html><head></head><body>'
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(payload)}</script>'
        '</body></html>'
    )


def _sample_site_context(site_name: str = "Blue Mountains City Library") -> dict:
    return {
        "siteId": "4890",
        "siteName": site_name,
        "locale": "en-AU",
        "friendlyLinkName": "bluemountains",
        "loanPeriods": {"eBooks": 21, "eAudiobooks": 21},
    }


@pytest.fixture(autouse=True)
def _reset_caches():
    bb_service.clear_borrowbox_caches()
    yield
    bb_service.clear_borrowbox_caches()


@pytest.fixture()
def tmp_db(tmp_path: Path) -> Database:
    return Database(db_path=tmp_path / "local_lib.db")


def test_normalize_and_validate_borrowbox_url() -> None:
    assert bb_service.normalize_borrowbox_url("bluemountains") == "https://bluemountains.borrowbox.com"
    assert (
        bb_service.normalize_borrowbox_url("bluemountains.borrowbox.com")
        == "https://bluemountains.borrowbox.com"
    )
    assert (
        bb_service.normalize_borrowbox_url("https://BlueMountains.BorrowBox.com/home?x=1")
        == "https://bluemountains.borrowbox.com"
    )
    assert bb_service.normalize_borrowbox_url("") == ""

    # Reject non-BorrowBox, SSRF, marketing www, ports, credentials, and HTTP
    for bad in [
        "http://bluemountains.borrowbox.com",
        "https://www.borrowbox.com",
        "https://127.0.0.1",
        "https://evil.example.com/bluemountains.borrowbox.com",
        "https://bluemountains.borrowbox.com:8443",
        "https://user:pass@bluemountains.borrowbox.com",
        "https://a.b.borrowbox.com",
    ]:
        assert bb_service.normalize_borrowbox_url(bad) == ""
        with pytest.raises(bb_service.BorrowBoxConfigError):
            bb_service.validate_borrowbox_url(bad)


def test_normalize_indyreads_url() -> None:
    assert normalize_indyreads_url("") == "https://indyreads.libraries.nsw.gov.au"
    assert (
        normalize_indyreads_url("indyreads.libraries.nsw.gov.au/")
        == "https://indyreads.libraries.nsw.gov.au"
    )
    assert (
        normalize_indyreads_url("http://insecure.example")
        == "https://indyreads.libraries.nsw.gov.au"
    )


@pytest.mark.asyncio
async def test_borrowbox_source_live_matching_and_cache(tmp_db: Database) -> None:
    tmp_db.set_settings_overrides({"borrowbox_url": "https://bluemountains.borrowbox.com"})

    due_ms = int(datetime(2027, 1, 14, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    products = [
        {
            "productId": "MAC_094729",
            "title": "The Nightingale",
            "authors": [{"name": "Kristin Hannah"}],
            "isbn": "9781743536278",
            "format": "ePub",
            "formatSpecifics": {"loanFormat": "eBooks"},
            "availability": {"status": "AVAILABLE"},
        },
        {
            "productId": "MAC_094730",
            "title": "The Nightingale",
            "authors": [{"name": "Kristin Hannah"}],
            "isbn": "9781743536279",
            "format": "MP3",
            "formatSpecifics": {"loanFormat": "eAudiobooks"},
            "availability": {"status": "ON_LOAN", "nextAvailableDate": due_ms},
        },
        {
            # Different book & author — must be rejected
            "productId": "BOL_6748594",
            "title": "Nightingale",
            "authors": [{"name": "Laura Elvery"}],
            "format": "MP3",
            "formatSpecifics": {"loanFormat": "eAudiobooks"},
            "availability": {"status": "AVAILABLE"},
        },
        {
            # Magazine — must be skipped
            "productId": "MAG_1",
            "title": "The Nightingale",
            "authors": [{"name": "Kristin Hannah"}],
            "format": "PDF",
            "formatSpecifics": {"loanFormat": "eMagazines"},
            "availability": {"status": "AVAILABLE"},
        },
    ]

    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        if request.url.path == "/search":
            return httpx.Response(
                200,
                text=_next_html(
                    {
                        "buildId": "build-123",
                        "props": {
                            "siteContext": _sample_site_context(),
                            "pageProps": {
                                "dehydratedState": {
                                    "queries": [
                                        {
                                            "queryKey": ["productsSearch", {}],
                                            "state": {"data": {"products": products}},
                                        }
                                    ]
                                }
                            },
                        },
                    }
                ),
            )
        if request.url.path == "/_next/data/build-123/search.json":
            return httpx.Response(
                200,
                json={
                    "pageProps": {
                        "dehydratedState": {
                            "queries": [
                                {
                                    "queryKey": ["productsSearch", {}],
                                    "state": {"data": {"products": []}},
                                }
                            ]
                        }
                    }
                },
            )
        return httpx.Response(404)

    src = BorrowBoxSource()
    assert src.is_configured(tmp_db) is True

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        opts = await src.find_options(
            BookQuery(title="The Nightingale", author="Kristin Hannah"), client, tmp_db
        )
        assert len(opts) == 2
        # Available eBook first, then on-loan audiobook
        assert opts[0].source_id == "borrowbox"
        assert opts[0].label == "BorrowBox · eBook Available"
        assert opts[0].url == "https://bluemountains.borrowbox.com/product/MAC_094729"
        assert "Blue Mountains City Library" in opts[0].details

        assert opts[1].label.startswith("BorrowBox · Audio (Avail 14 Jan")
        assert opts[1].url == "https://bluemountains.borrowbox.com/product/MAC_094730"

        # Second distinct query should use the fast _next/data/build-123/search.json route
        missing_opts = await src.find_options(
            BookQuery(title="Completely Unlisted Book", author="Nobody"), client, tmp_db
        )
        assert missing_opts == []
        assert "/_next/data/build-123/search.json" in calls


@pytest.mark.asyncio
async def test_borrowbox_source_fallback_on_network_error(tmp_db: Database) -> None:
    tmp_db.set_settings_overrides({"borrowbox_url": "bluemountains"})

    def failing_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out")

    src = BorrowBoxSource()
    async with httpx.AsyncClient(transport=httpx.MockTransport(failing_handler)) as client:
        opts = await src.find_options(
            BookQuery(title="Fourth Wing", author="Rebecca Yarros"), client, tmp_db
        )
    assert len(opts) == 1
    assert opts[0].label == "Check BorrowBox"
    assert opts[0].url.startswith("https://bluemountains.borrowbox.com/search?q=")


@pytest.mark.asyncio
async def test_indyreads_source_strips_colons_and_respects_toggle(tmp_db: Database) -> None:
    src = IndyreadsSource()
    assert src.is_configured(tmp_db) is False
    async with httpx.AsyncClient() as client:
        assert await src.find_options(BookQuery(title="Dune: Messiah"), client, tmp_db) == []

    tmp_db.set_settings_overrides({"indyreads_enabled": True})
    assert src.is_configured(tmp_db) is True
    async with httpx.AsyncClient() as client:
        opts = await src.find_options(
            BookQuery(title="Dune: Messiah", author="Frank Herbert"), client, tmp_db
        )
    assert len(opts) == 1
    assert opts[0].source_id == "indyreads"
    assert opts[0].label == "Check indyreads"
    assert opts[0].url == "https://indyreads.libraries.nsw.gov.au/results?query=Dune+Messiah+Frank+Herbert"


def test_parse_my_loans_supports_bucket_and_legacy_shapes() -> None:
    # Current Dec 2026 bucket shape (epoch seconds)
    bucket_data = {
        "props": {
            "pageProps": {
                "dehydratedState": {
                    "queries": [
                        {
                            "queryKey": ["loanHistory", {"loanFormat": "eBooks"}],
                            "state": {"data": {"totalCount": {"eBooks": 12, "eAudiobooks": 4}}},
                        },
                        {
                            "queryKey": ["/api/v1/loans/buckets", {"siteId": "4890"}],
                            "state": {
                                "data": {
                                    "slots": [
                                        {
                                            "items": [
                                                {
                                                    "loan": {
                                                        "loanId": "L-99",
                                                        "loanType": "eBooks",
                                                        "startDate": 1797000000,
                                                        "endDate": 1798814400,
                                                        "renewalsLeft": 2,
                                                    },
                                                    "product": {
                                                        "productId": "MAC_094729",
                                                        "title": "The Nightingale",
                                                        "authors": [{"name": "Kristin Hannah"}],
                                                        "isbn": "9781743536278",
                                                        "format": "ePub",
                                                    },
                                                }
                                            ]
                                        }
                                    ]
                                }
                            },
                        },
                    ]
                }
            }
        }
    }
    loans, totals = bb_service.parse_my_loans_page(
        bucket_data, "https://bluemountains.borrowbox.com"
    )
    assert totals == {"eBooks": 12}
    assert len(loans) == 1
    assert loans[0]["loan_id"] == "L-99"
    assert loans[0]["title"] == "The Nightingale"
    assert loans[0]["author"] == "Kristin Hannah"
    assert loans[0]["end_ms"] == 1798814400 * 1000
    assert loans[0]["renewals_left"] == 2
    assert loans[0]["product_url"] == "https://bluemountains.borrowbox.com/product/MAC_094729"


@pytest.mark.asyncio
async def test_borrowbox_sync_and_loan_actions(
    tmp_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    tmp_db.set_settings_overrides(
        {
            "borrowbox_url": "https://bluemountains.borrowbox.com",
            "borrowbox_username": "21234000111222",
            "borrowbox_pin": "1234",
        }
    )
    # Pre-seed an already-Read book with a 5-star rating to ensure sync preserves it
    tmp_db.upsert_book(
        {
            "title": "The Nightingale",
            "author": "Kristin Hannah",
            "shelf": "read",
            "rating": 5.0,
            "notes": "Loved it!",
        }
    )

    my_loans_html = _next_html(
        {
            "buildId": "b1",
            "props": {
                "siteContext": _sample_site_context(),
                "pageProps": {
                    "dehydratedState": {
                        "queries": [
                            {
                                "queryKey": ["loanHistory", {"loanFormat": "eBooks"}],
                                "state": {"data": {"totalCount": {"eBooks": 1}}},
                            },
                            {
                                "queryKey": ["activeLoansAndReserves"],
                                "state": {
                                    "data": {
                                        "loans": [
                                            {
                                                "id": "loan-active-1",
                                                "startDate": 1797000000000,
                                                "endDate": 1798814400000,
                                                "renewalsLeft": 1,
                                                "product": {
                                                    "productId": "MAC_094729",
                                                    "title": "The Nightingale",
                                                    "authors": [{"name": "Kristin Hannah"}],
                                                    "isbn": "9781743536278",
                                                    "format": "ePub",
                                                    "formatSpecifics": {"loanFormat": "eBooks"},
                                                },
                                            },
                                            {
                                                "id": "loan-active-2",
                                                "startDate": 1797500000000,
                                                "endDate": 1799314400000,
                                                "renewalsLeft": 0,
                                                "product": {
                                                    "productId": "PRH_4611283",
                                                    "title": "Tomorrow, and Tomorrow, and Tomorrow",
                                                    "authors": [{"name": "Gabrielle Zevin"}],
                                                    "isbn": "9781529193626",
                                                    "format": "MP3",
                                                    "formatSpecifics": {"loanFormat": "eAudiobooks"},
                                                },
                                            },
                                        ]
                                    }
                                },
                            },
                        ]
                    }
                },
            },
        }
    )

    login_html = _next_html({"buildId": "b1", "props": {"siteContext": _sample_site_context()}})

    def mock_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/login":
            return httpx.Response(
                200,
                text=login_html,
                headers={"Set-Cookie": "XSRF-TOKEN=tok-1; Path=/"},
            )
        if path == "/api/v1/auth/login":
            assert request.headers.get("app-siteid") == "4890"
            assert request.headers.get("x-xsrf-token") == "tok-1"
            return httpx.Response(200, json={"ok": True})
        if path == "/api/v1/credits":
            return httpx.Response(200, json={"eBooks": 8, "eAudiobooks": 6})
        if path == "/home/my-loans":
            return httpx.Response(200, text=my_loans_html)
        if path == "/api/v1/loans/historical/products":
            return httpx.Response(
                200,
                json={
                    "loans": [
                        {
                            "id": "hist-1",
                            "startDate": 1760000000000,
                            "endDate": 1761814400000,
                            "product": {
                                "productId": "BOL_001615",
                                "title": "Tomorrow, When the War Began",
                                "authors": [{"name": "John Marsden"}],
                                "isbn": "9781742605807",
                                "format": "ePub",
                                "formatSpecifics": {"loanFormat": "eBooks"},
                            },
                        }
                    ]
                },
            )
        if path == "/api/v3/loans/loan-active-1/_renew":
            return httpx.Response(
                200,
                json={"loan": {"endDate": 1800628800, "renewalsLeft": 0}},
            )
        if path == "/api/v3/loans/loan-active-2":
            return httpx.Response(
                400,
                json={"errorKeys": ["err.loan.return.failed.fulfilled_by_ade"]},
            )
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        bb_service.httpx,
        "AsyncClient",
        lambda *a, **kw: real_async_client(transport=httpx.MockTransport(mock_handler)),
    )

    result = await bb_service.sync_borrowbox_history(tmp_db)
    assert result.source == "borrowbox"
    assert result.imported == 2
    assert result.updated == 1

    books = {b["title"]: b for b in tmp_db.list_books()}
    # Existing Read book stays Read with its rating & notes intact
    assert books["The Nightingale"]["shelf"] == "read"
    assert books["The Nightingale"]["rating"] == 5.0
    assert books["The Nightingale"]["notes"] == "Loved it!"
    # Active audiobook imported to currently-reading with audiobook format
    assert books["Tomorrow, and Tomorrow, and Tomorrow"]["shelf"] == "currently-reading"
    assert books["Tomorrow, and Tomorrow, and Tomorrow"]["book_format"] == "audiobook"
    # Historical eBook imported to read with library format
    assert books["Tomorrow, When the War Began"]["shelf"] == "read"
    assert books["Tomorrow, When the War Began"]["book_format"] == "library"

    # Renew loan succeeds
    renewed = await bb_service.renew_borrowbox_loan(tmp_db, "loan-active-1", 1798814400000)
    assert renewed["ok"] is True
    assert renewed["end_ms"] == 1800628800 * 1000
    assert renewed["renewals_left"] == 0

    # Refused return maps friendly BorrowBox error message
    with pytest.raises(bb_service.BorrowBoxError, match="Adobe Digital Editions"):
        await bb_service.return_borrowbox_loan(tmp_db, "loan-active-2")


def test_local_library_fastapi_settings_and_multiuser_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "api_lib.db")
    monkeypatch.setattr(main_module, "db", test_db)
    client = TestClient(main_module.app)

    # Save valid BorrowBox + indyreads settings; PIN must be masked in response
    r = client.put(
        "/api/settings",
        json={
            "borrowbox_url": "bluemountains",
            "borrowbox_username": "21234000999",
            "borrowbox_pin": "9876",
            "indyreads_enabled": True,
        },
    )
    assert r.status_code == 200
    body = r.json()
    assert body["borrowbox_url"] == "https://bluemountains.borrowbox.com"
    assert body["borrowbox_configured"] is True
    assert body["borrowbox_account_configured"] is True
    assert body["borrowbox_pin"] == ""
    assert body["borrowbox_pin_set"] is True
    assert body["indyreads_enabled"] is True

    # Invalid BorrowBox URL is rejected cleanly
    bad = client.put("/api/settings", json={"borrowbox_url": "http://127.0.0.1:8080"})
    assert bad.status_code == 400

    # Filtered /api/sources/lookup?sources=indyreads returns only indyreads
    lookup = client.get(
        "/api/sources/lookup",
        params={"title": "The Nightingale", "author": "Kristin Hannah", "sources": "indyreads"},
    )
    assert lookup.status_code == 200
    opts = lookup.json()
    assert len(opts) == 1
    assert opts[0]["source_id"] == "indyreads"

    # Secondary reader never inherits primary reader's BorrowBox credentials
    friend = test_db.create_user(display_name="Friend", slug="friend")
    friend_db = get_user_db(test_db, friend["id"])
    assert get_effective_setting(friend_db, "borrowbox_url") == ""
    assert get_effective_setting(friend_db, "borrowbox_username") == ""
    assert get_effective_setting(friend_db, "borrowbox_pin") == ""
    assert get_effective_setting(friend_db, "indyreads_enabled") is False

    # Clear credentials endpoint removes barcode & PIN while keeping library URL
    cleared = client.delete("/api/borrowbox/credentials")
    assert cleared.status_code == 200
    assert cleared.json() == {"cleared": True}
    after = client.get("/api/settings").json()
    assert after["borrowbox_url"] == "https://bluemountains.borrowbox.com"
    assert after["borrowbox_configured"] is True
    assert after["borrowbox_account_configured"] is False
    assert after["borrowbox_pin_set"] is False


@pytest.mark.asyncio
async def test_find_all_options_source_filter(tmp_db: Database) -> None:
    tmp_db.set_settings_overrides({"indyreads_enabled": True})
    async with httpx.AsyncClient() as client:
        only_indy = await find_all_options(
            BookQuery(title="Pride and Prejudice", author="Jane Austen"),
            client,
            tmp_db,
            source_ids={"indyreads"},
        )
    assert len(only_indy) == 1
    assert only_indy[0].source_id == "indyreads"


@pytest.mark.asyncio
async def test_borrowbox_borrow_reserve_and_acsm_download(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "borrow_acsm.db")
    test_db.set_settings_overrides(
        {
            "borrowbox_url": "https://bluemountains.borrowbox.com",
            "borrowbox_username": "21234000111222",
            "borrowbox_pin": "1234",
        }
    )
    monkeypatch.setattr(main_module, "db", test_db)

    login_html = _next_html({"buildId": "b1", "props": {"siteContext": _sample_site_context()}})
    access_html = _next_html(
        {
            "buildId": "b1",
            "props": {
                "siteContext": _sample_site_context(),
                "pageProps": {
                    "accessInfo": {
                        "loan": {"product": {"title": "The Nightingale"}},
                        "downloadInfo": {
                            "type": "EBookDownloadLink",
                            "productId": "MAC_094729",
                            "acsUrl": "https://acs.bolindadigital.com/fulfillment/URLLink.acsm?t=abc",
                        },
                    }
                },
            },
        }
    )
    acsm_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<fulfillmentToken fulfillmentType="loan" xmlns="http://ns.adobe.com/adept">'
        b'<resourceItemInfo><resource>urn:uuid:1234</resource></resourceItemInfo>'
        b"</fulfillmentToken>"
    )

    acs_cookie_seen: list[str | None] = []

    def mock_handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        path = request.url.path
        if host == "acs.bolindadigital.com":
            acs_cookie_seen.append(request.headers.get("cookie"))
            return httpx.Response(
                200,
                content=acsm_xml,
                headers={"Content-Type": "application/vnd.adobe.adept+xml"},
            )
        if path == "/login":
            return httpx.Response(
                200,
                text=login_html,
                headers={"Set-Cookie": "XSRF-TOKEN=tok-2; Path=/; SESSION=secret-sess; Path=/"},
            )
        if path == "/api/v1/auth/login":
            return httpx.Response(200, json={"ok": True})
        if path == "/api/v1/credits":
            return httpx.Response(200, json={"eBooks": 8, "eAudiobooks": 6})
        if path == "/api/v3/loans" and request.method == "POST":
            ltype = request.url.params.get("loanType")
            pid = request.url.params.get("productId")
            if ltype == "loan" and pid == "MAC_094729":
                return httpx.Response(
                    200,
                    json={"loan": {"loanId": "L-555", "endDate": 1800628800, "renewalsLeft": 2}},
                )
            if ltype == "reserve" and pid == "RBM_5659728":
                return httpx.Response(200, json={"loan": {"loanId": "R-777"}})
            if pid == "ALREADY_ON_LOAN":
                return httpx.Response(
                    400,
                    json={"errorKeys": ["err.loan.request.invalid.alreadyOnLoan"]},
                )
        if path == "/home/my-loans/access/L-555":
            return httpx.Response(200, text=access_html)
        return httpx.Response(404)

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        bb_service.httpx,
        "AsyncClient",
        lambda *a, **kw: real_async_client(transport=httpx.MockTransport(mock_handler)),
    )

    client = TestClient(main_module.app)

    # 1. Borrow an available eBook
    r_borrow = client.post("/api/borrowbox/products/MAC_094729/borrow")
    assert r_borrow.status_code == 200
    bdata = r_borrow.json()
    assert bdata["ok"] is True
    assert bdata["action"] == "loan"
    assert bdata["loan_id"] == "L-555"
    assert bdata["product_id"] == "MAC_094729"
    assert bdata["end_ms"] == 1800628800 * 1000
    assert "Blue Mountains City Library" in bdata["message"]

    # 2. Reserve an on-loan title
    r_reserve = client.post("/api/borrowbox/products/RBM_5659728/reserve")
    assert r_reserve.status_code == 200
    rdata = r_reserve.json()
    assert rdata["ok"] is True
    assert rdata["action"] == "reserve"
    assert rdata["loan_id"] == "R-777"

    # 3. Refusal error mapping
    r_err = client.post("/api/borrowbox/products/ALREADY_ON_LOAN/borrow")
    assert r_err.status_code == 400
    assert "already have this book on loan" in r_err.json()["detail"].lower()

    # 4. Download unmodified .acsm ticket without leaking BorrowBox session cookies to ACS host
    r_acsm = client.get("/api/borrowbox/loans/L-555/acsm")
    assert r_acsm.status_code == 200
    assert r_acsm.headers["content-type"].startswith("application/vnd.adobe.adept+xml")
    assert 'filename="The Nightingale.acsm"' in r_acsm.headers["content-disposition"]
    assert r_acsm.content == acsm_xml
    assert acs_cookie_seen == [None]

