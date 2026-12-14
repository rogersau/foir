"""Local disk cover cache proxy with strict CDN host allowlisting and SSRF protection."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import os
import socket
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import httpx

from app.config import settings

USER_AGENT = "FOIR-Book-Finder/1.0 (https://github.com/local/foir)"

ALLOWED_EXACT_HOSTS = frozenset(
    {
        "covers.openlibrary.org",
        "archive.org",
        "books.google.com",
        "assets.hardcover.app",
        "images-na.ssl-images-amazon.com",
        "m.media-amazon.com",
        "images.gr-assets.com",
        "i.gr-assets.com",
        "images-eu.ssl-images-amazon.com",
        "pictures.abebooks.com",
        "cdn.thestorygraph.com",
    }
)

ALLOWED_WILDCARD_SUFFIXES = (
    ".archive.org",
    ".googleusercontent.com",
)

MIN_COVER_BYTES = 501  # Reject Open Library 1x1 transparent GIF (43-byte stub) & tiny placeholders
MAX_COVER_BYTES = 8 * 1024 * 1024  # 8 MB
MAX_REDIRECTS = 4
FETCH_TIMEOUT = 10.0

_CONTENT_TYPE_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/pjpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/avif": ".avif",
}

_EXT_TO_MEDIA_TYPE: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".avif": "image/avif",
}

_CACHE_LOCKS: dict[str, asyncio.Lock] = {}


class CoverCacheError(Exception):
    """Error raised when a cover URL is disallowed, unreachable, or invalid."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def get_cover_cache_dir() -> Path:
    cache_dir = settings.data_dir / "covers" / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def is_allowed_cover_host(hostname: str) -> bool:
    """Return True strictly when hostname matches the trusted book-cover CDN allowlist."""
    host = (hostname or "").strip().lower().rstrip(".")
    if not host or len(host) > 253:
        return False

    # Reject raw IP addresses (IPv4/IPv6), loopback, private, etc.
    try:
        ipaddress.ip_address(host)
        return False
    except ValueError:
        pass

    if host in ALLOWED_EXACT_HOSTS:
        return True
    for suffix in ALLOWED_WILDCARD_SUFFIXES:
        if host.endswith(suffix) and len(host) > len(suffix):
            # Ensure clean subdomain label (no empty label like "..archive.org")
            prefix = host[: -len(suffix)]
            if prefix and not prefix.startswith(".") and not prefix.endswith(".") and ".." not in prefix:
                return True
    return False


def validate_cover_url(raw_url: str) -> tuple[str, str]:
    """Validate cover URL scheme, port, credentials, and host allowlist.

    Returns ``(normalized_url, hostname)`` or raises ``CoverCacheError(400, ...)``.
    """
    url = (raw_url or "").strip()
    if not url or len(url) > 2048:
        raise CoverCacheError(400, "Invalid cover URL.")
    if any(ch in url for ch in ("\r", "\n", "\x00")):
        raise CoverCacheError(400, "Invalid characters in cover URL.")

    parsed = urlsplit(url)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise CoverCacheError(400, "Only http and https cover URLs are allowed.")
    if parsed.username is not None or parsed.password is not None:
        raise CoverCacheError(400, "Credentials in cover URLs are not allowed.")
    try:
        port = parsed.port
    except ValueError as exc:
        raise CoverCacheError(400, "Invalid port in cover URL.") from exc
    if port is not None and port not in (80, 443):
        raise CoverCacheError(400, "Non-standard ports are not allowed for cover URLs.")

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not is_allowed_cover_host(hostname):
        raise CoverCacheError(400, f"Cover host '{hostname or 'unknown'}' is not allowed.")

    return url, hostname


def _is_disallowed_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def verify_public_host(hostname: str) -> None:
    """Resolve hostname via DNS and reject any private, loopback, or link-local IP."""
    try:
        infos = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise CoverCacheError(502, f"Could not resolve cover host '{hostname}'.") from exc
    if not infos:
        raise CoverCacheError(502, f"No DNS records found for cover host '{hostname}'.")
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        ip_str = str(sockaddr[0])
        # Strip IPv6 scope id if present
        if "%" in ip_str:
            ip_str = ip_str.split("%", 1)[0]
        if _is_disallowed_ip(ip_str):
            raise CoverCacheError(400, "Cover host resolved to a disallowed private or loopback IP.")


def _cache_digest(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def _find_cached_cover(cache_dir: Path, digest: str) -> tuple[Path, str] | None:
    for ext, media_type in _EXT_TO_MEDIA_TYPE.items():
        candidate = cache_dir / f"{digest}{ext}"
        try:
            if candidate.is_file() and candidate.stat().st_size >= MIN_COVER_BYTES:
                return candidate, media_type
        except OSError:
            continue
    return None


def _get_lock(digest: str) -> asyncio.Lock:
    lock = _CACHE_LOCKS.get(digest)
    if lock is None:
        # Keep lock table bounded
        if len(_CACHE_LOCKS) > 2048:
            _CACHE_LOCKS.clear()
        lock = asyncio.Lock()
        _CACHE_LOCKS[digest] = lock
    return lock


def _write_atomic(target: Path, payload: bytes) -> None:
    tmp_path = target.parent / f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with open(tmp_path, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, target)
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _parse_image_content_type(raw_header: str) -> tuple[str, str]:
    """Validate raster image/* Content-Type and return (media_type, extension)."""
    ctype = (raw_header or "").split(";", 1)[0].strip().lower()
    if not ctype.startswith("image/") or ctype == "image/svg+xml":
        raise CoverCacheError(404, "Upstream cover did not return a valid image.")
    ext = _CONTENT_TYPE_TO_EXT.get(ctype)
    if not ext:
        # Unknown raster subtype -> reject rather than serving unsafe or unreadable content
        raise CoverCacheError(404, f"Unsupported cover image type '{ctype}'.")
    return _EXT_TO_MEDIA_TYPE[ext], ext


async def _fetch_cover_bytes(
    client: httpx.AsyncClient,
    start_url: str,
    *,
    check_dns: bool,
) -> tuple[bytes, str, str]:
    """Fetch cover image bytes following up to MAX_REDIRECTS allowlisted hops."""
    current_url = start_url
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/png,image/jpeg,image/gif,*/*;q=0.5",
    }

    for hop in range(MAX_REDIRECTS + 1):
        current_url, hostname = validate_cover_url(current_url)
        if check_dns:
            await asyncio.to_thread(verify_public_host, hostname)

        try:
            async with client.stream(
                "GET",
                current_url,
                headers=headers,
                follow_redirects=False,
                timeout=FETCH_TIMEOUT,
            ) as resp:
                if resp.status_code in (301, 302, 303, 307, 308):
                    location = (resp.headers.get("location") or "").strip()
                    if not location:
                        raise CoverCacheError(502, "Cover redirect missing Location header.")
                    if hop >= MAX_REDIRECTS:
                        raise CoverCacheError(502, "Too many redirects while fetching cover.")
                    current_url = urljoin(current_url, location)
                    continue

                if resp.status_code in (404, 410):
                    raise CoverCacheError(404, "Cover image not found.")
                if resp.status_code != 200:
                    raise CoverCacheError(502, f"Upstream cover returned HTTP {resp.status_code}.")

                media_type, ext = _parse_image_content_type(resp.headers.get("content-type", ""))

                content_length = resp.headers.get("content-length")
                if content_length:
                    try:
                        cl = int(content_length)
                        if cl > MAX_COVER_BYTES:
                            raise CoverCacheError(413, "Cover image exceeds maximum allowed size.")
                    except ValueError:
                        pass

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > MAX_COVER_BYTES:
                        raise CoverCacheError(413, "Cover image exceeds maximum allowed size.")
                    chunks.append(chunk)

                data = b"".join(chunks)
                if len(data) < MIN_COVER_BYTES:
                    raise CoverCacheError(404, "Upstream cover image is an empty placeholder.")
                return data, media_type, ext
        except CoverCacheError:
            raise
        except httpx.TimeoutException as exc:
            raise CoverCacheError(504, "Timed out fetching cover image.") from exc
        except httpx.HTTPError as exc:
            raise CoverCacheError(502, f"Failed fetching cover image: {exc}") from exc

    raise CoverCacheError(502, "Too many redirects while fetching cover.")


async def get_or_fetch_cached_cover(
    raw_url: str,
    *,
    client: httpx.AsyncClient | None = None,
    check_dns: bool | None = None,
) -> tuple[Path, str]:
    """Return ``(disk_path, media_type)`` for an allowlisted cover URL, caching it locally on disk."""
    normalized_url, _ = validate_cover_url(raw_url)
    cache_dir = get_cover_cache_dir()
    digest = _cache_digest(normalized_url)

    cached = _find_cached_cover(cache_dir, digest)
    if cached is not None:
        return cached

    lock = _get_lock(digest)
    async with lock:
        cached = _find_cached_cover(cache_dir, digest)
        if cached is not None:
            return cached

        should_check_dns = (client is None) if check_dns is None else check_dns
        owns_client = client is None
        active_client = client or httpx.AsyncClient()
        try:
            data, media_type, ext = await _fetch_cover_bytes(
                active_client,
                normalized_url,
                check_dns=should_check_dns,
            )
        finally:
            if owns_client:
                await active_client.aclose()

        target = cache_dir / f"{digest}{ext}"
        await asyncio.to_thread(_write_atomic, target, data)
        return target, media_type
