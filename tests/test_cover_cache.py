"""Tests for local disk cover cache proxy, host allowlisting, SSRF blocking, and caching."""

from __future__ import annotations

import asyncio
import socket
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app import main as main_module
from app.db import Database
from app.services import cover_cache


def _fake_jpeg(size: int = 1024) -> bytes:
    header = b"\xff\xd8\xff\xe0\x00\x10JFIF"
    return header + (b"\x42" * max(0, size - len(header)))


def _fake_png(size: int = 1024) -> bytes:
    header = b"\x89PNG\r\n\x1a\n"
    return header + (b"\x24" * max(0, size - len(header)))


def test_cover_host_allowlist_and_ssrf_url_validation() -> None:
    allowed_urls = [
        "https://covers.openlibrary.org/b/id/12345-M.jpg",
        "https://archive.org/download/cover/img.jpg",
        "https://ia800100.us.archive.org/12/items/book/cover.jpg",
        "https://books.google.com/books/content?id=abc&printsec=frontcover",
        "https://lh3.googleusercontent.com/books/cover.jpg",
        "https://assets.hardcover.app/edition/123/cover.jpg",
        "https://images-na.ssl-images-amazon.com/images/I/51abc.jpg",
        "https://m.media-amazon.com/images/S/compressed.photo.goodreads.com/books/123.jpg",
        "https://images.gr-assets.com/books/123.jpg",
        "https://i.gr-assets.com/images/S/book.jpg",
        "https://images-eu.ssl-images-amazon.com/images/I/51abc.jpg",
        "https://pictures.abebooks.com/isbn/978123.jpg",
        "https://cdn.thestorygraph.com/cover.jpg",
    ]
    for url in allowed_urls:
        norm, host = cover_cache.validate_cover_url(url)
        assert norm == url
        assert host

    blocked_urls = [
        "http://127.0.0.1/secret.jpg",
        "http://localhost/secret.jpg",
        "http://[::1]/secret.jpg",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/internal.png",
        "http://192.168.1.50/cover.jpg",
        "https://evil.example.com/cover.jpg",
        "https://covers.openlibrary.org.evil.com/b/id/1.jpg",
        "https://notarchive.org/cover.jpg",
        "file:///etc/passwd",
        "ftp://covers.openlibrary.org/b/id/1.jpg",
        "javascript:alert(1)",
        "https://user:pass@covers.openlibrary.org/b/id/1.jpg",
        "https://covers.openlibrary.org:8443/b/id/1.jpg",
    ]
    for bad in blocked_urls:
        with pytest.raises(cover_cache.CoverCacheError) as exc_info:
            cover_cache.validate_cover_url(bad)
        assert exc_info.value.status_code == 400, f"Expected 400 for {bad}"


def test_verify_public_host_blocks_private_dns_rebinding(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_getaddrinfo_private(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_private)
    with pytest.raises(cover_cache.CoverCacheError) as exc_info:
        cover_cache.verify_public_host("covers.openlibrary.org")
    assert exc_info.value.status_code == 400

    def fake_getaddrinfo_rfc1918(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.10.0.5", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_rfc1918)
    with pytest.raises(cover_cache.CoverCacheError) as exc_info2:
        cover_cache.verify_public_host("assets.hardcover.app")
    assert exc_info2.value.status_code == 400

    def fake_getaddrinfo_public(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("207.241.224.2", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo_public)
    cover_cache.verify_public_host("covers.openlibrary.org")


def test_cover_cache_downloads_caches_and_validates_redirects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cover_cache.settings, "data_dir", tmp_path)
    calls: list[str] = []
    jpeg_bytes = _fake_jpeg(1400)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if request.url.host == "covers.openlibrary.org":
            return httpx.Response(
                302,
                headers={"Location": "https://ia800100.us.archive.org/covers/123-M.jpg"},
            )
        if request.url.host == "ia800100.us.archive.org":
            return httpx.Response(
                200,
                content=jpeg_bytes,
                headers={"Content-Type": "image/jpeg"},
            )
        raise AssertionError(f"unexpected request: {request.url}")

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            path1, media1 = await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/123-M.jpg",
                client=client,
                check_dns=False,
            )
            # Second call must hit disk cache with zero upstream calls
            path2, media2 = await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/123-M.jpg",
                client=client,
                check_dns=False,
            )
            return path1, media1, path2, media2

    p1, m1, p2, m2 = asyncio.run(run())
    assert p1 == p2
    assert p1.parent == tmp_path / "covers" / "cache"
    assert p1.suffix == ".jpg"
    assert m1 == m2 == "image/jpeg"
    assert p1.read_bytes() == jpeg_bytes
    assert len(calls) == 2  # initial + 1 redirect on first fetch only


def test_cover_cache_rejects_disallowed_redirect_and_tiny_or_non_image_responses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(cover_cache.settings, "data_dir", tmp_path)

    # 1. Redirect to disallowed / loopback host -> 400
    def bad_redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret.jpg"})

    async def run_bad_redirect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(bad_redirect_handler)) as client:
            await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/999-M.jpg",
                client=client,
                check_dns=False,
            )

    with pytest.raises(cover_cache.CoverCacheError) as exc_redir:
        asyncio.run(run_bad_redirect())
    assert exc_redir.value.status_code == 400

    # 2. Open Library 43-byte 1x1 transparent GIF stub -> 404 and not cached
    tiny_gif = b"GIF89a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!\xf9\x04\x01\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;"
    assert len(tiny_gif) == 43

    def tiny_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=tiny_gif, headers={"Content-Type": "image/gif"})

    async def run_tiny():
        async with httpx.AsyncClient(transport=httpx.MockTransport(tiny_handler)) as client:
            await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/43-M.jpg",
                client=client,
                check_dns=False,
            )

    with pytest.raises(cover_cache.CoverCacheError) as exc_tiny:
        asyncio.run(run_tiny())
    assert exc_tiny.value.status_code == 404
    assert list((tmp_path / "covers" / "cache").glob("*")) == []

    # 3. SVG / HTML rejected -> 404
    def svg_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"<svg>" + b"a" * 800 + b"</svg>",
            headers={"Content-Type": "image/svg+xml"},
        )

    async def run_svg():
        async with httpx.AsyncClient(transport=httpx.MockTransport(svg_handler)) as client:
            await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/svg-M.jpg",
                client=client,
                check_dns=False,
            )

    with pytest.raises(cover_cache.CoverCacheError) as exc_svg:
        asyncio.run(run_svg())
    assert exc_svg.value.status_code == 404

    # 4. Too many redirects (> 4 hops) -> 502
    def loop_redirect_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            302,
            headers={"Location": "https://covers.openlibrary.org/b/id/loop-M.jpg"},
        )

    async def run_loop():
        async with httpx.AsyncClient(transport=httpx.MockTransport(loop_redirect_handler)) as client:
            await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/loop-M.jpg",
                client=client,
                check_dns=False,
            )

    with pytest.raises(cover_cache.CoverCacheError) as exc_loop:
        asyncio.run(run_loop())
    assert exc_loop.value.status_code == 502


def test_cover_cache_endpoint_serves_cached_image_and_enforces_security(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    test_db = Database(db_path=tmp_path / "cover_ep.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", False)
    monkeypatch.setattr(cover_cache.settings, "data_dir", tmp_path)

    png_bytes = _fake_png(1200)
    cover_url = "https://assets.hardcover.app/edition/777/cover.png"

    async def fake_fetch(raw_url: str):
        # Run real URL validation first so SSRF rejection is tested end-to-end
        cover_cache.validate_cover_url(raw_url)
        cache_dir = cover_cache.get_cover_cache_dir()
        target = cache_dir / "test_cached.png"
        target.write_bytes(png_bytes)
        return target, "image/png"

    monkeypatch.setattr(main_module, "get_or_fetch_cached_cover", fake_fetch)

    client = TestClient(main_module.app)

    # Disallowed host -> 400
    bad = client.get("/api/cover-cache", params={"url": "http://127.0.0.1:8000/api/settings"})
    assert bad.status_code == 400

    # Allowed host -> 200 with immutable cache headers
    ok = client.get("/api/cover-cache", params={"url": cover_url})
    assert ok.status_code == 200
    assert ok.content == png_bytes
    assert ok.headers["content-type"] == "image/png"
    assert "max-age=604800" in ok.headers["cache-control"]
    assert "immutable" in ok.headers["cache-control"]


def test_cover_cache_oversized_image_rejected_and_paired_auth_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.auth import generate_pair_code, reset_pair_rate_limits

    monkeypatch.setattr(cover_cache.settings, "data_dir", tmp_path)

    # 1. Payload exceeding 8 MB is rejected with 413
    def huge_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=b"x" * (cover_cache.MAX_COVER_BYTES + 16),
            headers={"Content-Type": "image/jpeg"},
        )

    async def run_huge():
        async with httpx.AsyncClient(transport=httpx.MockTransport(huge_handler)) as client:
            await cover_cache.get_or_fetch_cached_cover(
                "https://covers.openlibrary.org/b/id/huge-M.jpg",
                client=client,
                check_dns=False,
            )

    with pytest.raises(cover_cache.CoverCacheError) as exc_huge:
        asyncio.run(run_huge())
    assert exc_huge.value.status_code == 413

    # 2. Auth enforcement: unpaired remote blocked with 401, paired reader succeeds with 200
    test_db = Database(db_path=tmp_path / "cover_auth.db")
    monkeypatch.setattr(main_module, "db", test_db)
    monkeypatch.setattr(main_module.settings, "device_auth_enabled", True)
    monkeypatch.setattr(main_module.settings, "public_url", "https://books.example.com")
    reset_pair_rate_limits()

    png_bytes = _fake_png(900)
    cover_url = "https://covers.openlibrary.org/b/id/555-M.jpg"

    async def fake_fetch(raw_url: str):
        cover_cache.validate_cover_url(raw_url)
        target = cover_cache.get_cover_cache_dir() / "paired_test.png"
        target.write_bytes(png_bytes)
        return target, "image/png"

    monkeypatch.setattr(main_module, "get_or_fetch_cached_cover", fake_fetch)
    cf_headers = {"CF-Connecting-IP": "203.0.113.42", "X-Forwarded-Proto": "https"}

    with TestClient(main_module.app, base_url="https://books.example.com") as client:
        unauth = client.get("/api/cover-cache", params={"url": cover_url}, headers=cf_headers)
        assert unauth.status_code == 401

        code = generate_pair_code(test_db, label="My iPhone")["code"]
        pair_res = client.post("/api/auth/pair", json={"code": code}, headers=cf_headers)
        assert pair_res.status_code == 200

        authed = client.get("/api/cover-cache", params={"url": cover_url}, headers=cf_headers)
        assert authed.status_code == 200
        assert authed.content == png_bytes
    reset_pair_rate_limits()
