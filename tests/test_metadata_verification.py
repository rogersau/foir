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
