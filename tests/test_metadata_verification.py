"""Strict metadata verification: never borrow another book's cover or blurb."""

from __future__ import annotations

import asyncio

import httpx

from app.db import Database
from app.services import metadata


def _client(handler: httpx.MockTransport) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=handler)


def test_open_library_rejects_a_different_book_with_a_shared_first_word() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/search.json"
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL1W",
                        "title": "Dune Messiah",
                        "author_name": ["Frank Herbert"],
                        "cover_i": 42,
                    }
                ]
            },
        )

    async def run() -> dict | None:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.lookup_open_library(
                client, title="Dune", author="Frank Herbert"
            )

    assert asyncio.run(run()) is None


def test_open_library_picks_the_real_match_and_keeps_its_blurb() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search.json":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL1W",
                            "title": "Dune Messiah",
                            "author_name": ["Frank Herbert"],
                            "cover_i": 1,
                        },
                        {
                            "key": "/works/OL2W",
                            "title": "Dune",
                            "author_name": ["Frank Herbert"],
                            "cover_i": 2,
                            "isbn": ["9780441013593"],
                            "first_publish_year": 1965,
                        },
                    ]
                },
            )
        if request.url.path == "/works/OL2W.json":
            return httpx.Response(200, json={"description": "A desert planet epic."})
        raise AssertionError(f"unexpected request: {request.url}")

    async def run() -> dict | None:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.lookup_open_library(
                client, title="Dune", author="Frank Herbert"
            )

    book = asyncio.run(run())
    assert book is not None
    assert book["title"] == "Dune"
    assert book["verified"] is True
    assert book["cover_url"].endswith("/2-M.jpg")
    assert book["description"] == "A desert planet epic."


def test_google_books_rejects_a_different_book() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "volumeInfo": {
                            "title": "Dune Messiah",
                            "authors": ["Frank Herbert"],
                            "description": "Sequel",
                            "imageLinks": {"thumbnail": "https://example.com/wrong.jpg"},
                        }
                    }
                ]
            },
        )

    async def run() -> dict | None:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.lookup_google_books(
                client, title="Dune", author="Frank Herbert"
            )

    assert asyncio.run(run()) is None


def test_verify_does_not_attach_metadata_from_a_different_book() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL9W",
                            "title": "A Completely Different Book",
                            "author_name": ["Someone Else"],
                            "cover_i": 9,
                        }
                    ]
                },
            )
        if request.url.host == "www.googleapis.com":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "volumeInfo": {
                                "title": "Also Not The Book",
                                "authors": ["Another Person"],
                                "description": "wrong blurb",
                                "imageLinks": {
                                    "thumbnail": "https://example.com/wrong.jpg"
                                },
                            }
                        }
                    ]
                },
            )
        raise AssertionError(f"unexpected request: {request.url}")

    async def run() -> dict:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.verify_and_enrich_book(
                client, title="Invented Book", author="No One"
            )

    meta = asyncio.run(run())
    assert meta["verified"] is False
    assert meta["cover_url"] == ""
    assert meta["description"] == ""
    assert meta["isbn"] == ""


def test_verify_rejects_same_title_by_a_different_author() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL4W",
                            "title": "Dune",
                            "author_name": ["Brian Herbert"],
                            "cover_i": 4,
                        }
                    ]
                },
            )
        return httpx.Response(429, json={})

    async def run() -> dict:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.verify_and_enrich_book(
                client, title="Dune", author="Frank Herbert"
            )

    meta = asyncio.run(run())
    assert meta["verified"] is False
    assert meta["cover_url"] == ""


def test_verify_accepts_leading_articles_and_subtitles() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/works/OL3W.json":
            return httpx.Response(200, json={"description": "An anarchist utopia."})
        if request.url.host == "openlibrary.org":
            assert request.url.path == "/search.json"
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL3W",
                            "title": "The Dispossessed: An Ambiguous Utopia",
                            "author_name": ["Ursula K. Le Guin"],
                            "cover_i": 7,
                        }
                    ]
                },
            )
        return httpx.Response(429, json={})

    async def run() -> dict:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.verify_and_enrich_book(
                client,
                title="The Dispossessed",
                author="Ursula K. Le Guin",
            )

    meta = asyncio.run(run())
    assert meta["verified"] is True
    assert meta["cover_url"].endswith("/7-M.jpg")
    assert meta["description"] == "An anarchist utopia."


def test_opencode_prompt_forbids_tools_and_web_search(
    tmp_path, monkeypatch
) -> None:
    from app.services import recommender as rec

    captured: dict[str, tuple] = {}

    class FakeProc:
        returncode = 0

        async def communicate(self) -> tuple[bytes, bytes]:
            return b'{"type":"text","part":{"text":"[]"}}', b""

    async def fake_exec(*args, **kwargs) -> FakeProc:
        captured["args"] = args
        return FakeProc()

    test_db = Database(db_path=tmp_path / "prompt_test.db")
    monkeypatch.setattr(rec, "_resolve_opencode_bin", lambda db: "/bin/true")
    monkeypatch.setattr(rec.asyncio, "create_subprocess_exec", fake_exec)

    asyncio.run(rec._call_opencode(test_db, "system prompt", "user prompt"))

    prompt = str(captured["args"][-1])
    assert "Do not call tools" in prompt
    assert "web search" not in prompt.lower()


def test_search_catalog_finds_isbn_on_goodreads_when_ol_empty_and_gb_429() -> None:
    seen_params: dict[str, dict[str, str]] = {}

    gr_page_html = """
    <html><body>
    <script id="__NEXT_DATA__" type="application/json">
    {
      "props": {
        "pageProps": {
          "apolloState": {
            "Book:kca://book/amzn1.gr.book.v1.abc": {
              "title": "Howlin' For You",
              "description": "A cozy shifter romance with fated mates and small-town charm.",
              "imageUrl": "https://i.gr-assets.com/images/S/compressed.photo.goodreads.com/books/1768203028i/243001530.jpg",
              "details": {"numPages": 318, "isbn13": "9798987132876"},
              "bookGenres": [{"genre": {"name": "Paranormal Romance"}}]
            }
          }
        }
      }
    }
    </script>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org":
            seen_params["ol"] = dict(request.url.params)
            return httpx.Response(200, json={"docs": []})
        if request.url.host == "www.googleapis.com":
            seen_params["gb"] = dict(request.url.params)
            return httpx.Response(429, json={})
        if request.url.host == "www.goodreads.com":
            if request.url.path == "/book/auto_complete":
                seen_params["gr"] = dict(request.url.params)
                return httpx.Response(
                    200,
                    json=[
                        {
                            "bookId": "243001530",
                            "bookTitleBare": "Howlin' For You",
                            "author": {"name": "Zoe Shae"},
                            "bookUrl": "/book/show/243001530-howlin-for-you",
                            "imageUrl": "https://i.gr-assets.com/images/S/compressed.photo.goodreads.com/books/1768203028i/243001530._SY75_.jpg",
                        }
                    ],
                )
            if request.url.path.startswith("/book/show/"):
                return httpx.Response(200, text=gr_page_html)
        raise AssertionError(f"unexpected request: {request.url}")

    async def run() -> list[dict]:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.search_catalog("979-8987132876", limit=5, client=client)

    hits = asyncio.run(run())
    assert len(hits) == 1
    assert hits[0]["title"] == "Howlin' For You"
    assert hits[0]["author"] == "Zoe Shae"
    assert hits[0]["isbn"] == "9798987132876"
    assert hits[0]["cover_url"].endswith("/243001530.jpg")
    assert "cozy shifter romance" in hits[0]["description"]
    assert hits[0]["page_count"] == 318
    assert "Paranormal Romance" in hits[0]["genres"]
    assert seen_params["ol"].get("isbn") == "9798987132876"
    assert seen_params["gb"].get("q") == "isbn:9798987132876"
    assert seen_params["gr"].get("q") == "9798987132876"


def test_search_catalog_runs_all_sources_even_when_ol_has_many_unrelated_hits() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org" and request.url.path == "/search.json":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {"title": f"Unrelated Album {i}", "author_name": ["Howlin' Wolf"]}
                        for i in range(6)
                    ]
                },
            )
        if request.url.host == "www.googleapis.com":
            return httpx.Response(429, json={})
        if request.url.host == "www.goodreads.com":
            if request.url.path == "/book/auto_complete":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "bookId": "243001530",
                            "bookTitleBare": "Howlin' For You",
                            "author": {"name": "Zoe Shae"},
                            "bookUrl": "/book/show/243001530-howlin-for-you",
                            "imageUrl": "https://i.gr-assets.com/images/S/compressed.photo.goodreads.com/books/1768203028i/243001530._SY75_.jpg",
                        }
                    ],
                )
            return httpx.Response(202, text="")
        raise AssertionError(f"unexpected request: {request.url}")

    async def run() -> list[dict]:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.search_catalog("Howlin' For You", limit=5, client=client)

    hits = asyncio.run(run())
    assert hits
    assert hits[0]["title"] == "Howlin' For You"
    assert hits[0]["author"] == "Zoe Shae"


def test_search_catalog_goodreads_url_parses_page_and_falls_back_on_202() -> None:
    html_page = """
    <html><body>
    <script type="application/ld+json">
    {
      "@type": "Book",
      "name": "Howlin&apos; For You (Lunamois, #1)",
      "image": "https://m.media-amazon.com/images/S/compressed.photo.goodreads.com/books/1768203028i/243001530.jpg",
      "numberOfPages": 318,
      "isbn": "9798987132876",
      "author": [{"@type": "Person", "name": "Zoe Shae"}]
    }
    </script>
    </body></html>
    """

    def handler_ok(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/book/show/243001530-howlin-for-you"
        return httpx.Response(200, text=html_page)

    async def run_ok() -> list[dict]:
        async with _client(httpx.MockTransport(handler_ok)) as client:
            return await metadata.search_catalog(
                "https://www.goodreads.com/en/book/show/243001530-howlin-for-you",
                client=client,
            )

    hits = asyncio.run(run_ok())
    assert len(hits) == 1
    assert hits[0]["title"] == "Howlin' For You"
    assert hits[0]["author"] == "Zoe Shae"
    assert hits[0]["isbn"] == "9798987132876"
    assert hits[0]["page_count"] == 318

    def handler_202(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/book/show/"):
            return httpx.Response(202, text="")
        if request.url.path == "/book/auto_complete":
            assert request.url.params.get("q") == "howlin for you"
            return httpx.Response(
                200,
                json=[
                    {
                        "bookId": "17152048",
                        "bookTitleBare": "Howlin' For You",
                        "author": {"name": "Someone Else"},
                    },
                    {
                        "bookId": "243001530",
                        "bookTitleBare": "Howlin' For You",
                        "author": {"name": "Zoe Shae"},
                        "imageUrl": "https://i.gr-assets.com/images/S/compressed.photo.goodreads.com/books/1768203028i/243001530._SY75_.jpg",
                    },
                ],
            )
        raise AssertionError(f"unexpected request: {request.url}")

    async def run_fallback() -> list[dict]:
        async with _client(httpx.MockTransport(handler_202)) as client:
            return await metadata.search_catalog(
                "https://www.goodreads.com/en/book/show/243001530-howlin-for-you",
                client=client,
            )

    hits_fb = asyncio.run(run_fallback())
    assert len(hits_fb) == 1
    assert hits_fb[0]["author"] == "Zoe Shae"
    assert hits_fb[0]["cover_url"].endswith("/243001530.jpg")


def test_search_catalog_filters_merchandise_split_audio_box_sets_and_cleans_genres() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org" and request.url.path == "/search.json":
            return httpx.Response(
                200,
                json={
                    "docs": [
                        {
                            "key": "/works/OL10W",
                            "title": "Fourth Wing",
                            "author_name": ["Rebecca Yarros"],
                            "subject": [
                                "Fantasy",
                                "fantasy",
                                "Fantasía",
                                "ficciones",
                                "Anarquismo",
                                "Ciencia-ficción",
                                "book_set",
                                "Romantasy",
                            ],
                            "cover_i": 100,
                        },
                        {
                            "key": "/works/OL11W",
                            "title": "Fourth Wing (Part 1 of 2) (Dramatized Adaptation)",
                            "author_name": ["Rebecca Yarros"],
                            "subject": ["Fantasy"],
                        },
                        {
                            "key": "/works/OL12W",
                            "title": "The Empyrean 3 Books Collection Set",
                            "author_name": ["Rebecca Yarros"],
                            "subject": ["book_set", "Fantasy"],
                        },
                        {
                            "key": "/works/OL13W",
                            "title": "Fourth Wing Tarot Deck and Guidebook",
                            "author_name": ["Merch Co"],
                        },
                        {
                            "key": "/works/OL14W",
                            "title": "Fourth Wing Coloring Book",
                            "author_name": ["Merch Co"],
                        },
                        {
                            "key": "/works/OL15W",
                            "title": "Summary of Fourth Wing: Study Guide",
                            "author_name": ["SuperSummary"],
                        },
                        {
                            "key": "/works/OL16W",
                            "title": "Fourth Wing Lined Journal",
                            "author_name": ["Notebook Press"],
                        },
                    ]
                },
            )
        if request.url.host == "openlibrary.org" and request.url.path.startswith("/works/"):
            return httpx.Response(200, json={"description": "Dragons and war college."})
        if request.url.host == "www.googleapis.com":
            return httpx.Response(200, json={"items": []})
        if request.url.host == "www.goodreads.com":
            return httpx.Response(200, json=[])
        raise AssertionError(f"unexpected request: {request.url}")

    # Default search hides merchandise, split GraphicAudio, guides, journals, and box sets
    async def run_clean() -> list[dict]:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.search_catalog("Fourth Wing", limit=8, client=client)

    hits = asyncio.run(run_clean())
    assert [h["title"] for h in hits] == ["Fourth Wing"]
    # Genres cleaned: stripped book_set, foreign tags, and case-insensitive duplicates
    assert hits[0]["genres"] == ["Fantasy", "Romantasy"]

    # Explicit opt-in query ("box set") allows box sets through
    async def run_boxset() -> list[dict]:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.search_catalog("Fourth Wing box set", limit=8, client=client)

    box_hits = asyncio.run(run_boxset())
    titles = [h["title"] for h in box_hits]
    assert "The Empyrean 3 Books Collection Set" in titles
    assert "Fourth Wing Tarot Deck and Guidebook" not in titles


def test_books_search_endpoint_supports_goodreads_url(tmp_path, monkeypatch) -> None:
    from fastapi.testclient import TestClient
    from app import main as main_module

    test_db = Database(db_path=tmp_path / "books_search.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)

    seen_queries: list[str] = []

    async def fake_search_catalog(query: str, limit: int = 8):
        seen_queries.append(query)
        return [
            {
                "title": "Howlin' For You",
                "author": "Zoe Shae",
                "isbn": "9798987132876",
                "published_year": 2025,
                "page_count": 318,
                "cover_url": "https://i.gr-assets.com/images/S/243001530.jpg",
                "description": "A cozy shifter romance.",
                "genres": ["Paranormal Romance"],
            }
        ]

    monkeypatch.setattr(main_module, "search_catalog", fake_search_catalog)
    client = TestClient(main_module.app)

    gr_url = "https://www.goodreads.com/book/show/243001530-howlin-for-you"
    resp = client.get("/api/books/search", params={"q": gr_url})
    assert resp.status_code == 200
    assert seen_queries == [gr_url]
    body = resp.json()
    assert len(body) == 1
    assert body[0]["title"] == "Howlin' For You"


def test_verify_falls_back_to_goodreads_blurb_and_rejects_mismatch() -> None:
    gr_html = """
    <html><body>
    <script id="__NEXT_DATA__" type="application/json">
    {
      "props": {
        "pageProps": {
          "apolloState": {
            "Author:kca://author/1": {"name": "MercyAnn Summers"},
            "Book:kca://book/1": {
              "title": "A Devil Doesn't Bargain",
              "description": "<p>If only reality was a simple truth, and devils only existed in dark fairy tales.</p>",
              "imageUrl": "https://i.gr-assets.com/images/S/123.jpg",
              "details": {"numPages": 388, "isbn13": "9798123456789"},
              "primaryContributorEdge": {"node": {"__ref": "Author:kca://author/1"}},
              "bookGenres": [{"genre": {"name": "Dark Romance"}}]
            }
          }
        }
      }
    }
    </script>
    </body></html>
    """

    def handler_ok(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org":
            return httpx.Response(200, json={"docs": []})
        if request.url.host == "www.googleapis.com":
            return httpx.Response(429, json={})
        if request.url.host == "www.goodreads.com":
            if request.url.path == "/book/auto_complete":
                return httpx.Response(
                    200,
                    json=[
                        {
                            "bookId": "1",
                            "bookTitleBare": "A Devil Doesn't Bargain",
                            "author": {"name": "MercyAnn Summers"},
                            "bookUrl": "/book/show/1-a-devil-doesnt-bargain",
                            "imageUrl": "https://i.gr-assets.com/images/S/123._SY75_.jpg",
                        }
                    ],
                )
            if request.url.path == "/book/show/1-a-devil-doesnt-bargain":
                return httpx.Response(200, text=gr_html)
        raise AssertionError(f"unexpected request: {request.url}")

    async def run_ok() -> dict:
        async with _client(httpx.MockTransport(handler_ok)) as client:
            return await metadata.verify_and_enrich_book(
                client, title="A Devil Doesn't Bargain", author="MercyAnn Summers"
            )

    meta = asyncio.run(run_ok())
    assert meta["verified"] is True
    assert "dark fairy tales" in meta["description"]
    assert meta["page_count"] == 388
    assert "Dark Romance" in meta["genres"]

    # Wrong book on Goodreads must be rejected
    def handler_mismatch(request: httpx.Request) -> httpx.Response:
        if request.url.host == "openlibrary.org":
            return httpx.Response(200, json={"docs": []})
        if request.url.host == "www.googleapis.com":
            return httpx.Response(429, json={})
        if request.url.host == "www.goodreads.com" and request.url.path == "/book/auto_complete":
            return httpx.Response(
                200,
                json=[
                    {
                        "bookId": "2",
                        "bookTitleBare": "A Completely Different Devil",
                        "author": {"name": "Wrong Author"},
                        "bookUrl": "/book/show/2-wrong",
                    }
                ],
            )
        raise AssertionError(f"unexpected request: {request.url}")

    async def run_mismatch() -> dict:
        async with _client(httpx.MockTransport(handler_mismatch)) as client:
            return await metadata.verify_and_enrich_book(
                client, title="A Devil Doesn't Bargain", author="MercyAnn Summers"
            )

    bad = asyncio.run(run_mismatch())
    assert bad["verified"] is False
    assert bad["description"] == ""


def test_epub_dc_description_extracted_on_import_and_single_book_enrich(
    tmp_path, monkeypatch
) -> None:
    import io
    import zipfile
    from fastapi.testclient import TestClient
    from app import main as main_module
    from app.services import epub_import, recommender as rec_mod

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("mimetype", b"application/epub+zip", compress_type=zipfile.ZIP_STORED)
        zf.writestr(
            "META-INF/container.xml",
            '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
            '<rootfiles><rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles>'
            "</container>",
        )
        zf.writestr(
            "content.opf",
            '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0">'
            '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
            "<dc:title>Love Wells Kept</dc:title>"
            "<dc:creator>Bailey Hannah</dc:creator>"
            "<dc:description>&lt;b&gt;After an accident erases years of his memory&lt;/b&gt;, a man returns to his family's ranch.</dc:description>"
            "</metadata><manifest/><spine/></package>",
        )
    epub_bytes = buf.getvalue()

    test_db = Database(db_path=tmp_path / "epub_desc.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    monkeypatch.setattr(main_module.settings, "books_dir", tmp_path / "books")
    monkeypatch.setattr(epub_import.settings, "books_dir", tmp_path / "books")

    res = epub_import.import_epub_payloads(
        test_db, [("Love Wells Kept.epub", epub_bytes)], shelf="to-read"
    )
    assert res.imported == 1
    books = test_db.list_books(shelf="to-read")
    assert len(books) == 1
    assert "After an accident erases years of his memory" in books[0]["description"]
    assert "<b>" not in books[0]["description"]

    # Also test POST /api/books/{id}/enrich hydrates a missing-blurb TBR book on demand
    missing_book, _ = test_db.upsert_book(
        {
            "title": "Christmas Staycation",
            "author": "Meghan Quinn",
            "shelf": "to-read",
            "cover_url": "https://example.com/cover.jpg",
            "page_count": 400,
            "genres": ["Romance"],
        }
    )
    # Book already has cover, pages, and genres — must still be picked up because description is empty
    needing, total = test_db.list_books_needing_enrichment(limit=10)
    assert any(b["id"] == missing_book["id"] for b in needing)
    assert total >= 1

    async def fake_verify(client_arg, title="", author="", isbn=""):
        return {
            "title": title,
            "author": author,
            "isbn": "",
            "published_year": 2025,
            "page_count": 400,
            "cover_url": "",
            "description": "Nothing says Merry Christmas like fake fiances and holiday chaos.",
            "genres": ["Holiday Romance"],
            "verified": True,
        }

    monkeypatch.setattr(rec_mod, "verify_and_enrich_book", fake_verify)
    client = TestClient(main_module.app)
    r = client.post(f"/api/books/{missing_book['id']}/enrich")
    assert r.status_code == 200, r.text
    enriched = r.json()
    assert "fake fiances" in enriched["description"]

    # Adding another book with the same title/author pulls the cached blurb immediately
    r_add = client.post(
        "/api/books",
        json={"title": "Christmas Staycation", "author": "Meghan Quinn", "shelf": "to-read"},
    )
    assert r_add.status_code == 200
    assert "fake fiances" in r_add.json()["description"]


def test_lookup_hardcover_book_strict_match_and_multi_author(tmp_path, monkeypatch) -> None:
    from app.services import hardcover

    test_db = Database(db_path=tmp_path / "hc_lookup.db")
    test_db.set_settings_overrides({"hardcover_api_key": "test-hc-token"})

    async def fake_search(db, query_text, *, limit=12, client=None):
        if "burn" in query_text.lower():
            return [
                {
                    "title": "The Burn",
                    "author": "K.L. Middleton, Cassie Alexandra",
                    "isbn": "9798000000001",
                    "published_year": 2024,
                    "page_count": 312,
                    "cover_url": "https://hardcover.example/burn.jpg",
                    "blurb": "An enemies-to-lovers romance in Diamond Lake.",
                    "genres": ["Romance"],
                    "verified": True,
                }
            ]
        return [
            {
                "title": "You Are Not a Gadget",
                "author": "Jaron Lanier",
                "isbn": "9780307269645",
                "published_year": 2010,
                "page_count": 224,
                "cover_url": "https://hardcover.example/gadget.jpg",
                "blurb": "A manifesto on digital culture.",
                "genres": ["Technology"],
                "verified": True,
            }
        ]

    monkeypatch.setattr(hardcover, "search_hardcover_books", fake_search)

    matched = asyncio.run(
        hardcover.lookup_hardcover_book(
            test_db,
            title="The Burn",
            author="K.L. Middleton & Cassie Alexandra",
        )
    )
    assert matched is not None
    assert "Diamond Lake" in matched["description"]

    rejected = asyncio.run(
        hardcover.lookup_hardcover_book(
            test_db,
            title="Gidget: An MM MC Romance",
            author="T.O. Smith",
        )
    )
    assert rejected is None


def test_lookup_apple_books_falls_back_to_audiobook_and_rejects_mismatch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "itunes.apple.com"
        media = request.url.params.get("media")
        if media == "ebook":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "trackName": "Une affaire de mariage",
                            "artistName": "Someone Else",
                            "description": "Wrong book.",
                        }
                    ]
                },
            )
        if media == "audiobook":
            return httpx.Response(
                200,
                json={
                    "results": [
                        {
                            "collectionName": "Penelope (Unabridged)",
                            "artistName": "Daphne Leigh",
                            "description": "<p>For three years, Penelope ruled her fishing boat and restaurant.</p>",
                            "primaryGenreName": "Romance",
                            "releaseDate": "2024-06-01T07:00:00Z",
                        }
                    ]
                },
            )
        raise AssertionError(f"unexpected request: {request.url}")

    async def run() -> dict | None:
        async with _client(httpx.MockTransport(handler)) as client:
            return await metadata.lookup_apple_books(
                client, title="Penelope", author="Daphne Leigh"
            )

    hit = asyncio.run(run())
    assert hit is not None
    assert hit["title"] == "Penelope"
    assert "fishing boat" in hit["description"]
    assert hit["published_year"] == 2024
    assert "Romance" in hit["genres"]
