"""BorrowBox (Bolinda Digital) local library catalog & optional account service.

Supports two tiers:
1. Unauthenticated live catalog availability checking against any library's
   BorrowBox web portal (e.g. ``https://bluemountains.borrowbox.com``).
   Uses BorrowBox's public Next.js catalog search routes to determine whether
   your library holds an eBook or eAudiobook, whether it is available now or
   on loan (with next available date), and links directly to the title page.
2. Optional authenticated account features using the reader's own library
   card barcode and PIN: testing sign-in, viewing active loans & credits,
   renewing/returning loans, and importing active + historical borrowing
   history into FOIR shelves.

BorrowBox eBooks use Adobe DRM (ACSM), so FOIR never circumvents DRM or
downloads encrypted eBooks; links open the title directly on your library's
BorrowBox portal to borrow and read in the BorrowBox app or Adobe Digital
Editions.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote_plus, urlparse

import httpx

from app.db import Database, get_effective_setting, normalize_key
from app.models import ImportResult
from app.services.matching import author_score, title_score
from app.sources.base import BookQuery

logger = logging.getLogger(__name__)

BORROWBOX_USER_AGENT = "FOIR/1.0 (Local Library Companion)"
BORROWBOX_APP_NAME = "ppui"

_SUBDOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_NEXT_DATA_RE = re.compile(
    r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.DOTALL | re.IGNORECASE,
)
_PRODUCT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_LOAN_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

_SITE_CACHE_TTL = 1800.0  # 30 minutes
_SEARCH_CACHE_TTL = 600.0  # 10 minutes
_SEARCH_CACHE_MAX = 256

# base_url -> (fetched_at, site_info_dict)
_SITE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
# (base_url, normalized_query) -> (fetched_at, products, site_name)
_SEARCH_CACHE: dict[tuple[str, str], tuple[float, list[dict[str, Any]], str]] = {}

SHELF_LABELS = {
    "read": "Read",
    "to-read": "To Be Read",
    "currently-reading": "Currently Reading",
    "dnf": "Did Not Finish",
    "dismissed": "Dismissed",
}

_BORROWBOX_REFUSALS: dict[str, str] = {
    "err.loan.request.invalid.alreadyOnLoan": (
        "You already have this book on loan in BorrowBox."
    ),
    "err.loan.request.invalid.alreadyOnReserve": (
        "You already have this book reserved in BorrowBox."
    ),
    "err.loan.request.invalid.alreadyReturnedOrCancelled": (
        "This loan has already ended or been returned. Refresh your loans to update the list."
    ),
    "err.loan.request.invalid.availableOnlyForLoan": (
        "This title is available right now — tap Borrow instead of Reserve."
    ),
    "err.loan.request.invalid.availableOnlyForReserve": (
        "This title is currently on loan — tap Reserve to join the waitlist."
    ),
    "err.loan.request.invalid.ageRestriction": (
        "Your library does not allow this book on your card (age restriction)."
    ),
    "err.loan.request.invalid.notEnoughCredits": (
        "You have no loan or reserve credits left for this format right now."
    ),
    "err.loan.return.failed.fulfilled_by_ade": (
        "BorrowBox does not allow returning this book early after it has been downloaded "
        "with Adobe Digital Editions. It will return automatically on its due date."
    ),
    "err.loan.return.daily_limit_exceeded": (
        "You have reached your library's daily return limit. Please try again tomorrow."
    ),
    "err.loan.return.weekly_limit_exceeded": (
        "You have reached your library's weekly return limit. Please try again later."
    ),
    "err.loan.return.monthly_limit_exceeded": (
        "You have reached your library's monthly return limit. Please try again later."
    ),
}


class BorrowBoxError(RuntimeError):
    """Base error for BorrowBox communication failures."""


class BorrowBoxConfigError(BorrowBoxError):
    """Raised when BorrowBox URL or credentials are missing or invalid."""


class BorrowBoxAuthError(BorrowBoxError):
    """Raised when BorrowBox rejects card credentials or session setup."""


def clear_borrowbox_caches() -> None:
    """Clear in-memory BorrowBox site/search caches (primarily for tests)."""
    _SITE_CACHE.clear()
    _SEARCH_CACHE.clear()


def normalize_borrowbox_url(raw: str | None) -> str:
    """Normalize a library BorrowBox address to ``https://<sub >.borrowbox.com``.

    Accepts bare library slugs (``bluemountains``), bare hostnames
    (``bluemountains.borrowbox.com``), or full HTTPS URLs. Returns ``""`` if
    empty or invalid (including non-BorrowBox hosts to prevent SSRF).
    """
    text = str(raw or "").strip()
    if not text:
        return ""

    if "://" not in text:
        # Bare library slug like "bluemountains"
        slug = text.strip("/").lower()
        if _SUBDOMAIN_RE.fullmatch(slug) and slug != "www":
            return f"https://{slug}.borrowbox.com"
        text = f"https://{text.lstrip('/')}"

    try:
        parsed = urlparse(text)
    except Exception:
        return ""

    if parsed.scheme.lower() != "https":
        return ""
    if parsed.username or parsed.password or parsed.port is not None:
        return ""
    host = (parsed.hostname or "").strip().lower()
    if not host.endswith(".borrowbox.com"):
        return ""
    sub = host[: -len(".borrowbox.com")]
    if not _SUBDOMAIN_RE.fullmatch(sub) or sub == "www":
        return ""
    return f"https://{host}"


def validate_borrowbox_url(raw: str | None) -> str:
    """Return normalized BorrowBox URL or raise BorrowBoxConfigError."""
    normalized = normalize_borrowbox_url(raw)
    if not normalized:
        raise BorrowBoxConfigError(
            "Enter your library's BorrowBox address, such as bluemountains.borrowbox.com."
        )
    return normalized


def is_borrowbox_configured(db: Database) -> bool:
    return bool(normalize_borrowbox_url(get_effective_setting(db, "borrowbox_url")))


def is_borrowbox_account_configured(db: Database) -> bool:
    if not is_borrowbox_configured(db):
        return False
    username = str(get_effective_setting(db, "borrowbox_username") or "").strip()
    pin = str(get_effective_setting(db, "borrowbox_pin") or "").strip()
    return bool(username and pin)


def _clean_isbn(value: Any) -> str:
    cleaned = re.sub(r"[^0-9Xx]", "", str(value or "")).upper()
    return cleaned if len(cleaned) in (10, 13) else ""


def _to_millis(value: Any) -> int | None:
    if value is None:
        return None
    try:
        num = int(value)
    except (TypeError, ValueError):
        return None
    if num <= 0:
        return None
    if num < 100_000_000_000:
        return num * 1000
    return num


def _epoch_ms_to_iso_date(ms: int | None) -> str:
    if not ms:
        return ""
    try:
        return datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc).date().isoformat()
    except (OverflowError, OSError, ValueError):
        return ""


def format_available_date(ms: int | None, *, now: datetime | None = None) -> str:
    """Format a BorrowBox ``nextAvailableDate`` epoch-ms into a compact label like ``14 Jan``."""
    if not ms:
        return ""
    try:
        dt = datetime.fromtimestamp(ms / 1000.0, tz=timezone.utc)
    except (OverflowError, OSError, ValueError):
        return ""
    ref = now or datetime.now(timezone.utc)
    day = dt.day
    month = dt.strftime("%b")
    if dt.year != ref.year:
        return f"{day} {month} {dt.year}"
    return f"{day} {month}"


def _extract_next_data(html: str) -> dict[str, Any]:
    match = _NEXT_DATA_RE.search(html or "")
    if not match:
        raise BorrowBoxError("BorrowBox page did not contain Next.js data.")
    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise BorrowBoxError("Could not decode BorrowBox page data.") from exc
    if not isinstance(data, dict):
        raise BorrowBoxError("Unexpected BorrowBox page data format.")
    return data


def _extract_site_info(next_data: dict[str, Any], base_url: str) -> dict[str, Any]:
    props = next_data.get("props")
    site_ctx = props.get("siteContext") if isinstance(props, dict) else None
    if not isinstance(site_ctx, dict) or not site_ctx.get("siteId"):
        raise BorrowBoxConfigError(
            f"{base_url} does not look like a valid BorrowBox library portal."
        )
    loan_periods = site_ctx.get("loanPeriods")
    return {
        "base_url": base_url,
        "build_id": str(next_data.get("buildId") or "").strip(),
        "site_id": str(site_ctx.get("siteId") or "").strip(),
        "site_name": str(
            site_ctx.get("siteName")
            or site_ctx.get("frontendSiteName")
            or urlparse(base_url).hostname
            or ""
        ).strip(),
        "locale": str(site_ctx.get("locale") or "en-AU").strip(),
        "friendly_name": str(site_ctx.get("friendlyLinkName") or "").strip(),
        "loan_periods": loan_periods if isinstance(loan_periods, dict) else {},
    }


def _extract_products_from_dehydrated(dehydrated: Any) -> list[dict[str, Any]]:
    if not isinstance(dehydrated, dict):
        return []
    queries = dehydrated.get("queries")
    if not isinstance(queries, list):
        return []
    for query in queries:
        if not isinstance(query, dict):
            continue
        qkey = query.get("queryKey")
        state = query.get("state")
        data = state.get("data") if isinstance(state, dict) else None
        if isinstance(data, dict) and isinstance(data.get("products"), list):
            if not qkey or (isinstance(qkey, list) and qkey[0] == "productsSearch"):
                return [p for p in data["products"] if isinstance(p, dict)]
    return []


def _prune_search_cache() -> None:
    if len(_SEARCH_CACHE) <= _SEARCH_CACHE_MAX:
        return
    now = time.monotonic()
    expired = [k for k, (ts, _, _) in _SEARCH_CACHE.items() if now - ts > _SEARCH_CACHE_TTL]
    for k in expired:
        _SEARCH_CACHE.pop(k, None)
    if len(_SEARCH_CACHE) > _SEARCH_CACHE_MAX:
        oldest = sorted(_SEARCH_CACHE.items(), key=lambda kv: kv[1][0])
        for k, _ in oldest[: len(_SEARCH_CACHE) - _SEARCH_CACHE_MAX]:
            _SEARCH_CACHE.pop(k, None)


async def fetch_site_context(
    base_url: str,
    client: httpx.AsyncClient,
    *,
    path: str = "/",
    use_cache: bool = True,
) -> dict[str, Any]:
    """Fetch public siteContext metadata (library name, siteId, buildId, loan periods)."""
    now = time.monotonic()
    if use_cache and path == "/":
        cached = _SITE_CACHE.get(base_url)
        if cached and now - cached[0] < _SITE_CACHE_TTL:
            return dict(cached[1])

    resp = await client.get(
        f"{base_url}{path}",
        headers={
            "User-Agent": BORROWBOX_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
        },
        follow_redirects=True,
        timeout=12.0,
    )
    if resp.status_code != 200:
        raise BorrowBoxError(f"BorrowBox returned HTTP {resp.status_code} for {base_url}{path}.")

    info = _extract_site_info(_extract_next_data(resp.text), base_url)
    _SITE_CACHE[base_url] = (now, dict(info))
    return info


async def search_borrowbox_catalog(
    base_url: str,
    query_text: str,
    client: httpx.AsyncClient,
) -> tuple[list[dict[str, Any]], str]:
    """Search a library's public BorrowBox catalog and return ``(products, site_name)``."""
    term = " ".join((query_text or "").split()).strip()
    if not term:
        return [], ""

    now = time.monotonic()
    cache_key = (base_url, term.lower())
    cached_search = _SEARCH_CACHE.get(cache_key)
    if cached_search and now - cached_search[0] < _SEARCH_CACHE_TTL:
        return list(cached_search[1]), cached_search[2]

    encoded = quote_plus(term)
    site_cached = _SITE_CACHE.get(base_url)
    products: list[dict[str, Any]] | None = None
    site_name = ""

    # Fast path: Next.js JSON data route (~20KB instead of ~400KB SSR HTML)
    if site_cached and now - site_cached[0] < _SITE_CACHE_TTL:
        build_id = str(site_cached[1].get("build_id") or "").strip()
        site_name = str(site_cached[1].get("site_name") or "").strip()
        if build_id:
            try:
                data_resp = await client.get(
                    f"{base_url}/_next/data/{build_id}/search.json?q={encoded}",
                    headers={
                        "User-Agent": BORROWBOX_USER_AGENT,
                        "Accept": "application/json",
                    },
                    follow_redirects=True,
                    timeout=8.0,
                )
                if data_resp.status_code == 200:
                    payload = data_resp.json()
                    page_props = payload.get("pageProps") if isinstance(payload, dict) else None
                    if isinstance(page_props, dict):
                        products = _extract_products_from_dehydrated(
                            page_props.get("dehydratedState")
                        )
            except Exception:
                products = None

    # Standard path / cache refresh: SSR search page with __NEXT_DATA__
    if products is None:
        resp = await client.get(
            f"{base_url}/search?q={encoded}",
            headers={
                "User-Agent": BORROWBOX_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
            },
            follow_redirects=True,
            timeout=10.0,
        )
        if resp.status_code != 200:
            raise BorrowBoxError(f"BorrowBox search returned HTTP {resp.status_code}.")
        next_data = _extract_next_data(resp.text)
        info = _extract_site_info(next_data, base_url)
        _SITE_CACHE[base_url] = (now, dict(info))
        site_name = info["site_name"]
        page_props = (next_data.get("props") or {}).get("pageProps") or {}
        products = _extract_products_from_dehydrated(page_props.get("dehydratedState"))

    _SEARCH_CACHE[cache_key] = (now, list(products), site_name)
    _prune_search_cache()
    return products, site_name


def _product_authors(product: dict[str, Any]) -> str:
    raw_authors = product.get("authors")
    if not isinstance(raw_authors, list):
        return ""
    names: list[str] = []
    for item in raw_authors:
        if isinstance(item, dict):
            name = str(item.get("name") or "").strip()
            if name and name not in names:
                names.append(name)
        elif isinstance(item, str) and item.strip() and item.strip() not in names:
            names.append(item.strip())
    return ", ".join(names)


def _product_media_kind(product: dict[str, Any]) -> str:
    """Return ``'ebook'``, ``'audiobook'``, or ``''`` for unsupported formats."""
    specifics = product.get("formatSpecifics")
    loan_fmt = ""
    if isinstance(specifics, dict):
        loan_fmt = str(specifics.get("loanFormat") or "").strip()
    if not loan_fmt:
        loan_fmt = str(product.get("loanFormat") or "").strip()
    file_fmt = str(product.get("format") or "").strip().lower()

    if loan_fmt == "eBooks" or file_fmt in ("epub", "pdf"):
        return "ebook"
    if loan_fmt == "eAudiobooks" or file_fmt in ("mp3", "m4b"):
        return "audiobook"
    return ""


def match_borrowbox_products(
    query: BookQuery,
    products: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return best matching BorrowBox eBook and/or eAudiobook entries for ``query``."""
    req_title = (query.title or "").strip()
    req_author = (query.author or "").strip()
    req_isbn = _clean_isbn(query.isbn or query.code)

    best_by_kind: dict[str, tuple[tuple[int, float], dict[str, Any]]] = {}

    for prod in products:
        if not isinstance(prod, dict):
            continue
        product_id = str(prod.get("productId") or prod.get("id") or "").strip()
        cand_title = str(prod.get("title") or "").strip()
        if not product_id or not cand_title:
            continue

        kind = _product_media_kind(prod)
        if not kind:
            continue

        cand_author = _product_authors(prod)
        cand_isbn = _clean_isbn(prod.get("isbn"))

        score = 0.0
        if req_isbn and cand_isbn and req_isbn == cand_isbn:
            score = 1.0
        elif req_title:
            t_score = title_score(req_title, cand_title)
            if t_score < 0.72:
                continue
            if req_author:
                a_score = author_score(req_author, cand_author)
                if a_score < 0.65:
                    continue
                score = 0.65 * t_score + 0.35 * a_score
            else:
                score = t_score
        else:
            continue

        avail = prod.get("availability") if isinstance(prod.get("availability"), dict) else {}
        status = str(avail.get("status") or "").strip().upper()
        next_ms = _to_millis(avail.get("nextAvailableDate"))
        avail_rank = 1 if status == "AVAILABLE" else 0

        entry = {
            "product_id": product_id,
            "title": cand_title,
            "author": cand_author,
            "isbn": cand_isbn,
            "kind": kind,
            "status": status,
            "available": status == "AVAILABLE",
            "next_available_ms": next_ms,
            "next_available_label": format_available_date(next_ms),
            "cover_url": str(prod.get("coverUrl") or "").strip(),
            "score": round(score, 4),
        }

        rank = (avail_rank, score)
        prev = best_by_kind.get(kind)
        if prev is None or rank > prev[0]:
            best_by_kind[kind] = (rank, entry)

    matched = [pair[1] for pair in best_by_kind.values()]
    # Available items first, then eBook before eAudiobook.
    matched.sort(key=lambda item: (0 if item["available"] else 1, 0 if item["kind"] == "ebook" else 1))
    return matched


# ---------------------------------------------------------------------------
# Authenticated BorrowBox account client (optional, per-reader credentials)
# ---------------------------------------------------------------------------


def _borrowbox_api_headers(
    base_url: str,
    site_info: dict[str, Any],
    xsrf_token: str,
) -> dict[str, str]:
    return {
        "User-Agent": BORROWBOX_USER_AGENT,
        "Accept": "application/json",
        "app-name": BORROWBOX_APP_NAME,
        "app-siteId": site_info["site_id"],
        "app-language": site_info.get("locale") or "en-AU",
        "x-xsrf-token": xsrf_token,
        "origin": base_url,
    }


def _extract_error_key(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    keys = data.get("errorKeys")
    if isinstance(keys, str):
        return keys
    if isinstance(keys, list):
        for item in keys:
            if isinstance(item, str) and item.strip():
                return item.strip()
    return ""


async def _authenticate_borrowbox(
    client: httpx.AsyncClient,
    base_url: str,
    username: str,
    pin: str,
) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """Sign in to BorrowBox on ``client`` (cookie jar) and return ``(site_info, xsrf, credits)``."""
    login_page = await client.get(
        f"{base_url}/login",
        headers={
            "User-Agent": BORROWBOX_USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
        },
        follow_redirects=True,
        timeout=15.0,
    )
    if login_page.status_code != 200:
        raise BorrowBoxError(f"BorrowBox login page returned HTTP {login_page.status_code}.")

    site_info = _extract_site_info(_extract_next_data(login_page.text), base_url)
    _SITE_CACHE[base_url] = (time.monotonic(), dict(site_info))

    xsrf = client.cookies.get("XSRF-TOKEN") or login_page.cookies.get("XSRF-TOKEN") or ""
    if not xsrf:
        raise BorrowBoxAuthError("BorrowBox did not provide a session token on the login page.")

    headers = _borrowbox_api_headers(base_url, site_info, xsrf)
    headers["Content-Type"] = "application/json"

    login_resp = await client.post(
        f"{base_url}/api/v1/auth/login",
        json={"username": username, "password": pin},
        headers=headers,
        timeout=15.0,
    )
    if login_resp.status_code in (401, 403):
        raise BorrowBoxAuthError(
            "BorrowBox rejected your library card number or PIN. Double-check both and try again."
        )
    if login_resp.status_code != 200:
        raise BorrowBoxAuthError(
            f"BorrowBox sign-in failed (HTTP {login_resp.status_code}). Check your card number and PIN."
        )

    xsrf = client.cookies.get("XSRF-TOKEN") or login_resp.cookies.get("XSRF-TOKEN") or xsrf
    credits_resp = await client.get(
        f"{base_url}/api/v1/credits",
        headers=_borrowbox_api_headers(base_url, site_info, xsrf),
        timeout=15.0,
    )
    if credits_resp.status_code in (401, 403):
        raise BorrowBoxAuthError(
            "BorrowBox sign-in did not establish a valid session. Check your library card and PIN."
        )

    credits_data: dict[str, Any] = {}
    if credits_resp.status_code == 200:
        try:
            parsed = credits_resp.json()
            if isinstance(parsed, dict):
                credits_data = parsed
        except Exception:
            credits_data = {}

    return site_info, xsrf, credits_data


def _normalize_loan_record(
    raw_loan: dict[str, Any],
    base_url: str,
    *,
    now: datetime | None = None,
) -> dict[str, Any] | None:
    """Normalize either a legacy loan record or a bucket item into one flat dict."""
    if not isinstance(raw_loan, dict):
        return None

    # Newer Dec 2026 bucket shape: {"loan": {...}, "product": {...}}
    if isinstance(raw_loan.get("loan"), dict) and isinstance(raw_loan.get("product"), dict):
        loan_meta = raw_loan["loan"]
        product = raw_loan["product"]
        loan_id = str(loan_meta.get("loanId") or loan_meta.get("id") or "").strip()
    else:
        loan_meta = raw_loan
        product = raw_loan.get("product")
        if not isinstance(product, dict):
            return None
        loan_id = str(loan_meta.get("id") or loan_meta.get("loanId") or "").strip()

    title = str(product.get("title") or "").strip()
    if not title:
        return None

    product_id = str(product.get("productId") or product.get("id") or "").strip()
    author = _product_authors(product)
    isbn = _clean_isbn(product.get("isbn"))
    cover_url = str(product.get("coverUrl") or "").strip()
    if not cover_url and product_id:
        cover_url = f"https://covers.borrowbox.com/v3/covers/{product_id}"

    media_kind = _product_media_kind(product)
    if not media_kind:
        loan_type = str(loan_meta.get("loanType") or product.get("loanFormat") or "").lower()
        if "audio" in loan_type:
            media_kind = "audiobook"
        elif "book" in loan_type:
            media_kind = "ebook"

    start_ms = _to_millis(loan_meta.get("startDate"))
    end_ms = _to_millis(loan_meta.get("endDate"))

    ref = now or datetime.now(timezone.utc)
    days_left: int | None = None
    if end_ms:
        delta_sec = (end_ms / 1000.0) - ref.timestamp()
        days_left = max(0, int((delta_sec + 86399) // 86400))

    series_name = str(product.get("seriesName") or "").strip()
    series_pos: float | None = None
    series_obj = product.get("series")
    if isinstance(series_obj, dict):
        if not series_name:
            series_name = str(series_obj.get("name") or "").strip()
        raw_num = series_obj.get("number")
        if raw_num is not None:
            try:
                series_pos = float(raw_num)
            except (TypeError, ValueError):
                series_pos = None

    renewals_left = loan_meta.get("renewalsLeft")
    try:
        renewals_left_int = int(renewals_left) if renewals_left is not None else None
    except (TypeError, ValueError):
        renewals_left_int = None

    return {
        "loan_id": loan_id,
        "product_id": product_id,
        "title": title,
        "author": author,
        "isbn": isbn,
        "cover_url": cover_url,
        "media_kind": media_kind or "ebook",
        "format": str(product.get("format") or "").strip(),
        "start_ms": start_ms,
        "end_ms": end_ms,
        "start_date": _epoch_ms_to_iso_date(start_ms),
        "due_date": _epoch_ms_to_iso_date(end_ms),
        "due_label": format_available_date(end_ms, now=ref),
        "days_left": days_left,
        "renewals_left": renewals_left_int,
        "series_name": series_name,
        "series_position": series_pos,
        "product_url": f"{base_url}/product/{product_id}" if product_id else f"{base_url}/home/my-loans",
    }


def parse_my_loans_page(
    next_data: dict[str, Any],
    base_url: str,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Extract ``(active_loans, history_totals)`` from ``/home/my-loans`` ``__NEXT_DATA__``."""
    props = next_data.get("props") if isinstance(next_data, dict) else None
    page_props = props.get("pageProps") if isinstance(props, dict) else None
    dehydrated = page_props.get("dehydratedState") if isinstance(page_props, dict) else None
    queries = dehydrated.get("queries") if isinstance(dehydrated, dict) else None
    if not isinstance(queries, list):
        return [], {}

    active_loans: list[dict[str, Any]] = []
    history_totals: dict[str, int] = {}

    for query in queries:
        if not isinstance(query, dict):
            continue
        qkey = query.get("queryKey")
        state = query.get("state")
        data = state.get("data") if isinstance(state, dict) else None
        if not isinstance(qkey, list) or not isinstance(data, dict):
            continue

        # 1. History counts
        if qkey and qkey[0] == "loanHistory":
            params = qkey[1] if len(qkey) > 1 and isinstance(qkey[1], dict) else {}
            loan_fmt = str(params.get("loanFormat") or "").strip()
            totals = data.get("totalCount")
            if isinstance(totals, dict):
                if loan_fmt and loan_fmt in totals:
                    try:
                        history_totals[loan_fmt] = int(totals[loan_fmt])
                    except (TypeError, ValueError):
                        pass
                else:
                    for k, v in totals.items():
                        try:
                            history_totals[str(k)] = int(v)
                        except (TypeError, ValueError):
                            pass

        # 2. Legacy active loans shape
        if qkey and qkey[0] == "activeLoansAndReserves" and isinstance(data.get("loans"), list):
            for raw in data["loans"]:
                norm = _normalize_loan_record(raw, base_url)
                if norm:
                    active_loans.append(norm)
            continue

        # 3. Current Dec 2026 bucket shape: queryKey contains "/loans/buckets" (not "history")
        is_bucket = any(
            isinstance(part, str)
            and "/loans/buckets" in part
            and "history" not in part
            for part in qkey
        )
        if is_bucket and isinstance(data.get("slots"), list):
            for slot in data["slots"]:
                if not isinstance(slot, dict):
                    continue
                for item in slot.get("items") or []:
                    norm = _normalize_loan_record(item, base_url)
                    if norm:
                        active_loans.append(norm)

    # Deduplicate by loan_id / product_id
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for loan in active_loans:
        key = loan["loan_id"] or f"{loan['product_id']}:{loan['media_kind']}"
        if key in seen:
            continue
        seen.add(key)
        unique.append(loan)
    return unique, history_totals


def _require_borrowbox_credentials(db: Database) -> tuple[str, str, str]:
    base_url = validate_borrowbox_url(get_effective_setting(db, "borrowbox_url"))
    username = str(get_effective_setting(db, "borrowbox_username") or "").strip()
    pin = str(get_effective_setting(db, "borrowbox_pin") or "").strip()
    if not username or not pin:
        raise BorrowBoxConfigError(
            "Add your BorrowBox library card number and PIN in Preferences first."
        )
    return base_url, username, pin


async def get_borrowbox_status(
    db: Database,
    *,
    test_connection: bool = False,
    url_override: str | None = None,
) -> dict[str, Any]:
    """Return BorrowBox configuration and (optionally) live portal + sign-in check."""
    raw_url = url_override if url_override is not None else get_effective_setting(db, "borrowbox_url")
    base_url = normalize_borrowbox_url(raw_url)
    username = str(get_effective_setting(db, "borrowbox_username") or "").strip()
    pin = str(get_effective_setting(db, "borrowbox_pin") or "").strip()
    account_configured = bool(base_url and username and pin)

    if not base_url:
        return {
            "configured": False,
            "account_configured": False,
            "base_url": "",
            "library_name": "",
            "loan_periods": {},
            "logged_in": False,
            "active_loan_count": None,
            "credits": {},
            "detail": "Not configured — enter your library's BorrowBox address (e.g. bluemountains.borrowbox.com).",
        }

    result: dict[str, Any] = {
        "configured": True,
        "account_configured": account_configured,
        "base_url": base_url,
        "library_name": "",
        "loan_periods": {},
        "logged_in": False,
        "active_loan_count": None,
        "credits": {},
        "detail": f"Configured for {urlparse(base_url).hostname}",
    }

    if not test_connection:
        cached = _SITE_CACHE.get(base_url)
        if cached:
            result["library_name"] = cached[1].get("site_name") or ""
            result["loan_periods"] = cached[1].get("loan_periods") or {}
            if result["library_name"]:
                result["detail"] = f"Live catalog ready · {result['library_name']}"
        return result

    async with httpx.AsyncClient() as client:
        if account_configured and url_override is None:
            site_info, _xsrf, credits = await _authenticate_borrowbox(client, base_url, username, pin)
            result["library_name"] = site_info["site_name"]
            result["loan_periods"] = site_info.get("loan_periods") or {}
            result["logged_in"] = True
            result["credits"] = credits
            try:
                loans_resp = await client.get(
                    f"{base_url}/home/my-loans",
                    headers={
                        "User-Agent": BORROWBOX_USER_AGENT,
                        "Accept": "text/html,application/xhtml+xml",
                    },
                    follow_redirects=True,
                    timeout=15.0,
                )
                if loans_resp.status_code == 200:
                    loans, _ = parse_my_loans_page(_extract_next_data(loans_resp.text), base_url)
                    result["active_loan_count"] = len(loans)
            except Exception:
                pass
            count_bit = (
                f" · {result['active_loan_count']} active loan"
                f"{'' if result['active_loan_count'] == 1 else 's'}"
                if result["active_loan_count"] is not None
                else ""
            )
            result["detail"] = f"Signed in to {site_info['site_name']}{count_bit}"
        else:
            site_info = await fetch_site_context(base_url, client, use_cache=False)
            result["library_name"] = site_info["site_name"]
            result["loan_periods"] = site_info.get("loan_periods") or {}
            days = result["loan_periods"].get("eBooks")
            days_bit = f" ({days}-day loans)" if days else ""
            result["detail"] = f"Connected to {site_info['site_name']}{days_bit}"

    return result


async def fetch_borrowbox_loans(db: Database) -> dict[str, Any]:
    """Sign in to BorrowBox and return the reader's active loans & loan credits."""
    base_url, username, pin = _require_borrowbox_credentials(db)
    async with httpx.AsyncClient() as client:
        site_info, xsrf, credits = await _authenticate_borrowbox(client, base_url, username, pin)
        resp = await client.get(
            f"{base_url}/home/my-loans",
            headers={
                "User-Agent": BORROWBOX_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
            },
            follow_redirects=True,
            timeout=15.0,
        )
        if resp.status_code != 200:
            raise BorrowBoxError(f"BorrowBox My Loans page returned HTTP {resp.status_code}.")

        loans, history_totals = parse_my_loans_page(_extract_next_data(resp.text), base_url)

        # Fill missing ISBN / full metadata from /api/v1/loans/{id} when available
        headers = _borrowbox_api_headers(base_url, site_info, xsrf)

        async def _enrich_loan(loan: dict[str, Any]) -> None:
            lid = loan.get("loan_id") or ""
            if not lid or not _LOAN_ID_RE.fullmatch(lid):
                return
            if loan.get("isbn") and loan.get("renewals_left") is not None:
                return
            try:
                r = await client.get(f"{base_url}/api/v1/loans/{lid}", headers=headers, timeout=8.0)
                if r.status_code != 200:
                    return
                rec = r.json()
                full = _normalize_loan_record(rec, base_url)
                if not full:
                    return
                if not loan.get("isbn") and full.get("isbn"):
                    loan["isbn"] = full["isbn"]
                if loan.get("renewals_left") is None and full.get("renewals_left") is not None:
                    loan["renewals_left"] = full["renewals_left"]
                if not loan.get("series_name") and full.get("series_name"):
                    loan["series_name"] = full["series_name"]
                    loan["series_position"] = full.get("series_position")
            except Exception:
                return

        if loans:
            await asyncio.gather(*(_enrich_loan(loan) for loan in loans[:25]))

    return {
        "library_name": site_info["site_name"],
        "base_url": base_url,
        "credits": credits,
        "loans": loans,
        "history_totals": history_totals,
    }


def _invalidate_search_cache_for(base_url: str) -> None:
    stale = [k for k in _SEARCH_CACHE if k[0] == base_url]
    for k in stale:
        _SEARCH_CACHE.pop(k, None)


async def _create_borrowbox_loan_or_reserve(
    db: Database,
    product_id: str,
    loan_type: str,
) -> dict[str, Any]:
    """Borrow (``loan``) or reserve (``reserve``) a BorrowBox title via ``POST /api/v3/loans``."""
    clean_pid = str(product_id or "").strip()
    if not _PRODUCT_ID_RE.fullmatch(clean_pid):
        raise BorrowBoxConfigError("Invalid BorrowBox product ID.")
    if loan_type not in ("loan", "reserve"):
        raise BorrowBoxConfigError("Invalid BorrowBox request type.")

    base_url, username, pin = _require_borrowbox_credentials(db)
    async with httpx.AsyncClient() as client:
        site_info, xsrf, _credits = await _authenticate_borrowbox(client, base_url, username, pin)
        headers = _borrowbox_api_headers(base_url, site_info, xsrf)
        resp = await client.post(
            f"{base_url}/api/v3/loans",
            params={"loanType": loan_type, "productId": clean_pid},
            content=b"",
            headers=headers,
            timeout=15.0,
        )
        data: Any = None
        try:
            data = resp.json()
        except Exception:
            data = None

        if 200 <= resp.status_code < 300:
            _invalidate_search_cache_for(base_url)
            loan_obj = (
                data.get("loan")
                if isinstance(data, dict) and isinstance(data.get("loan"), dict)
                else (data if isinstance(data, dict) else {})
            )
            loan_id = str(loan_obj.get("loanId") or loan_obj.get("id") or "").strip()
            end_ms = _to_millis(loan_obj.get("endDate"))
            due_label = format_available_date(end_ms)
            if loan_type == "loan":
                msg = (
                    f"Borrowed from {site_info['site_name']} (due {due_label})."
                    if due_label
                    else f"Borrowed from {site_info['site_name']}."
                )
            else:
                msg = f"Reserved at {site_info['site_name']}."
            return {
                "ok": True,
                "action": loan_type,
                "product_id": clean_pid,
                "loan_id": loan_id,
                "end_ms": end_ms,
                "due_date": _epoch_ms_to_iso_date(end_ms),
                "due_label": due_label,
                "renewals_left": loan_obj.get("renewalsLeft"),
                "product_url": f"{base_url}/product/{clean_pid}",
                "message": msg,
            }

        err_key = _extract_error_key(data)
        if err_key and err_key in _BORROWBOX_REFUSALS:
            raise BorrowBoxError(_BORROWBOX_REFUSALS[err_key])
        action_word = "borrow" if loan_type == "loan" else "reserve"
        suffix = f" ({err_key})" if err_key else ""
        raise BorrowBoxError(f"BorrowBox {action_word} returned HTTP {resp.status_code}{suffix}.")


async def borrow_borrowbox_product(db: Database, product_id: str) -> dict[str, Any]:
    """Borrow an available BorrowBox title on the reader's library card."""
    return await _create_borrowbox_loan_or_reserve(db, product_id, "loan")


async def reserve_borrowbox_product(db: Database, product_id: str) -> dict[str, Any]:
    """Place a hold / reservation on an on-loan BorrowBox title."""
    return await _create_borrowbox_loan_or_reserve(db, product_id, "reserve")


def _safe_acsm_filename(title: str, loan_id: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "", (title or "").strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")
    base = cleaned[:100] or f"borrowbox-{loan_id}"
    return f"{base}.acsm"


def _validate_acs_url(raw_url: str) -> str:
    try:
        parsed = urlparse(raw_url)
    except Exception:
        return ""
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return ""
    if parsed.username or parsed.password:
        return ""
    host = parsed.hostname.lower()
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local"):
        return ""
    return raw_url


async def download_borrowbox_acsm(
    db: Database,
    loan_id: str,
) -> tuple[bytes, str]:
    """Fetch the unmodified Adobe ``.acsm`` license ticket for an active eBook loan.

    FOIR passes through the official ``.acsm`` ticket without decrypting or
    modifying DRM so the reader can open it in Adobe Digital Editions.
    """
    clean_id = str(loan_id or "").strip()
    if not _LOAN_ID_RE.fullmatch(clean_id):
        raise BorrowBoxConfigError("Invalid BorrowBox loan ID.")

    base_url, username, pin = _require_borrowbox_credentials(db)
    async with httpx.AsyncClient() as client:
        await _authenticate_borrowbox(client, base_url, username, pin)
        access_resp = await client.get(
            f"{base_url}/home/my-loans/access/{clean_id}",
            headers={
                "User-Agent": BORROWBOX_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
            },
            follow_redirects=True,
            timeout=15.0,
        )
        if access_resp.status_code != 200:
            raise BorrowBoxError(
                f"BorrowBox loan access page returned HTTP {access_resp.status_code}."
            )

        next_data = _extract_next_data(access_resp.text)
        page_props = (next_data.get("props") or {}).get("pageProps") or {}
        access_info = page_props.get("accessInfo") if isinstance(page_props, dict) else None
        if not isinstance(access_info, dict):
            raise BorrowBoxError(
                "Loan download info is unavailable — this loan may have ended or been returned."
            )
        download_info = access_info.get("downloadInfo")
        if not isinstance(download_info, dict):
            raise BorrowBoxError("No Adobe eBook download ticket is available for this loan.")

        dl_type = str(download_info.get("type") or "").strip()
        if dl_type and dl_type != "EBookDownloadLink":
            raise BorrowBoxError(
                f"Only Adobe eBook loans provide an .acsm file (this loan is {dl_type})."
            )

        acs_url = _validate_acs_url(str(download_info.get("acsUrl") or "").strip())
        if not acs_url:
            raise BorrowBoxError("BorrowBox did not provide a valid HTTPS .acsm download link.")

        product_title = ""
        loan_info = access_info.get("loan") if isinstance(access_info.get("loan"), dict) else None
        if isinstance(loan_info, dict) and isinstance(loan_info.get("product"), dict):
            product_title = str(loan_info["product"].get("title") or "").strip()
        if not product_title and isinstance(access_info.get("product"), dict):
            product_title = str(access_info["product"].get("title") or "").strip()

    # Fetch the ACSM ticket using a fresh cookie-free client so BorrowBox session
    # cookies are never forwarded to the external ACS fulfillment host.
    async with httpx.AsyncClient() as acs_client:
        acsm_resp = await acs_client.get(
            acs_url,
            headers={
                "User-Agent": BORROWBOX_USER_AGENT,
                "Accept": "application/vnd.adobe.adept+xml, application/xml, */*",
            },
            follow_redirects=True,
            timeout=20.0,
        )
        if acsm_resp.status_code != 200:
            raise BorrowBoxError(
                f"BorrowBox .acsm ticket download returned HTTP {acsm_resp.status_code}."
            )
        body = acsm_resp.content
        if b"<fulfillmentToken" not in body[:4096]:
            raise BorrowBoxError("BorrowBox did not return a valid Adobe .acsm fulfillment ticket.")

    filename = _safe_acsm_filename(product_title, clean_id)
    return body, filename


async def renew_borrowbox_loan(
    db: Database,
    loan_id: str,
    current_end_ms: int,
) -> dict[str, Any]:
    """Renew an active BorrowBox loan via ``PUT /api/v3/loans/{id}/_renew``."""
    clean_id = str(loan_id or "").strip()
    if not _LOAN_ID_RE.fullmatch(clean_id):
        raise BorrowBoxConfigError("Invalid BorrowBox loan ID.")
    end_ms = _to_millis(current_end_ms)
    if not end_ms:
        raise BorrowBoxConfigError("Missing current loan end date for renewal.")
    due_seconds = end_ms // 1000

    base_url, username, pin = _require_borrowbox_credentials(db)
    async with httpx.AsyncClient() as client:
        site_info, xsrf, _credits = await _authenticate_borrowbox(client, base_url, username, pin)
        headers = _borrowbox_api_headers(base_url, site_info, xsrf)
        resp = await client.put(
            f"{base_url}/api/v3/loans/{clean_id}/_renew?currentLoanEnd={due_seconds}",
            content=b"",
            headers=headers,
            timeout=15.0,
        )
        data: Any = None
        try:
            data = resp.json()
        except Exception:
            data = None

        if 200 <= resp.status_code < 300:
            updated_raw = data.get("loan") if isinstance(data, dict) and isinstance(data.get("loan"), dict) else data
            new_end_ms = _to_millis(
                updated_raw.get("endDate") if isinstance(updated_raw, dict) else None
            )
            renewals_left = (
                updated_raw.get("renewalsLeft") if isinstance(updated_raw, dict) else None
            )
            return {
                "ok": True,
                "loan_id": clean_id,
                "end_ms": new_end_ms,
                "due_date": _epoch_ms_to_iso_date(new_end_ms),
                "due_label": format_available_date(new_end_ms),
                "renewals_left": renewals_left,
                "message": (
                    f"Loan renewed until {format_available_date(new_end_ms)}."
                    if new_end_ms
                    else "Loan renewed."
                ),
            }

        err_key = _extract_error_key(data)
        if err_key and err_key in _BORROWBOX_REFUSALS:
            raise BorrowBoxError(_BORROWBOX_REFUSALS[err_key])
        suffix = f" ({err_key})" if err_key else ""
        raise BorrowBoxError(f"BorrowBox renewal returned HTTP {resp.status_code}{suffix}.")


async def return_borrowbox_loan(db: Database, loan_id: str) -> dict[str, Any]:
    """Return an active BorrowBox loan early via ``DELETE /api/v3/loans/{id}``."""
    clean_id = str(loan_id or "").strip()
    if not _LOAN_ID_RE.fullmatch(clean_id):
        raise BorrowBoxConfigError("Invalid BorrowBox loan ID.")

    base_url, username, pin = _require_borrowbox_credentials(db)
    async with httpx.AsyncClient() as client:
        site_info, xsrf, _credits = await _authenticate_borrowbox(client, base_url, username, pin)
        headers = _borrowbox_api_headers(base_url, site_info, xsrf)
        resp = await client.delete(
            f"{base_url}/api/v3/loans/{clean_id}",
            headers=headers,
            timeout=15.0,
        )
        data: Any = None
        try:
            data = resp.json()
        except Exception:
            data = None

        if 200 <= resp.status_code < 300:
            return {
                "ok": True,
                "loan_id": clean_id,
                "message": "Loan returned to your library.",
            }

        err_key = _extract_error_key(data)
        if err_key and err_key in _BORROWBOX_REFUSALS:
            raise BorrowBoxError(_BORROWBOX_REFUSALS[err_key])
        suffix = f" ({err_key})" if err_key else ""
        raise BorrowBoxError(f"BorrowBox return returned HTTP {resp.status_code}{suffix}.")


async def sync_borrowbox_history(
    db: Database,
    *,
    active_shelf: str = "currently-reading",
    history_shelf: str = "read",
    include_active: bool = True,
    include_history: bool = True,
) -> ImportResult:
    """Import active loans and/or borrowing history from BorrowBox into FOIR shelves."""
    if active_shelf not in SHELF_LABELS:
        raise BorrowBoxConfigError(f"Unknown shelf '{active_shelf}'.")
    if history_shelf not in SHELF_LABELS:
        raise BorrowBoxConfigError(f"Unknown shelf '{history_shelf}'.")

    base_url, username, pin = _require_borrowbox_credentials(db)

    async with httpx.AsyncClient() as client:
        site_info, xsrf, _credits = await _authenticate_borrowbox(client, base_url, username, pin)
        resp = await client.get(
            f"{base_url}/home/my-loans",
            headers={
                "User-Agent": BORROWBOX_USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
            },
            follow_redirects=True,
            timeout=15.0,
        )
        if resp.status_code != 200:
            raise BorrowBoxError(f"BorrowBox My Loans page returned HTTP {resp.status_code}.")

        active_loans, history_totals = parse_my_loans_page(
            _extract_next_data(resp.text), base_url
        )

        historical_loans: list[dict[str, Any]] = []
        if include_history:
            headers = _borrowbox_api_headers(base_url, site_info, xsrf)
            formats_to_fetch = list(history_totals.keys()) or ["eBooks", "eAudiobooks"]
            for loan_fmt in formats_to_fetch:
                if loan_fmt not in ("eBooks", "eAudiobooks"):
                    continue
                limit = history_totals.get(loan_fmt, 200)
                if limit <= 0:
                    continue
                limit = min(limit, 1000)
                try:
                    hist_resp = await client.post(
                        f"{base_url}/api/v1/loans/historical/products"
                        f"?loanFormat={quote_plus(loan_fmt)}&limit={limit}",
                        headers=headers,
                        timeout=20.0,
                    )
                    if hist_resp.status_code != 200:
                        continue
                    payload = hist_resp.json()
                    raw_items = payload.get("loans") if isinstance(payload, dict) else None
                    if isinstance(raw_items, list):
                        for raw in raw_items:
                            norm = _normalize_loan_record(raw, base_url)
                            if norm:
                                historical_loans.append(norm)
                except Exception as exc:
                    logger.debug("BorrowBox historical fetch for %s failed: %s", loan_fmt, exc)

    # Deduplicate records: active loans take precedence over historical entries of the same book
    records: dict[str, tuple[dict[str, Any], str]] = {}
    total_seen = 0
    skipped = 0

    if include_history:
        for loan in historical_loans:
            total_seen += 1
            if not loan["title"]:
                skipped += 1
                continue
            key = normalize_key(loan["title"], loan["author"])
            prev = records.get(key)
            if prev is None or (loan["due_date"] and loan["due_date"] > prev[0]["due_date"]):
                records[key] = (loan, history_shelf)

    if include_active:
        for loan in active_loans:
            total_seen += 1
            if not loan["title"]:
                skipped += 1
                continue
            key = normalize_key(loan["title"], loan["author"])
            records[key] = (loan, active_shelf)

    # Check existing books so we never downgrade an already-Read book or clobber custom covers
    existing_by_key: dict[str, dict[str, Any]] = {}
    for b in db.list_books():
        existing_by_key[normalize_key(b.get("title", ""), b.get("author", ""))] = b

    imported = 0
    updated = 0
    samples: list[str] = []

    for key, (loan, target_shelf) in records.items():
        existing = existing_by_key.get(key)
        shelf = target_shelf
        if existing and existing.get("shelf") == "read" and shelf != "read":
            shelf = "read"

        book_format = "audiobook" if loan["media_kind"] == "audiobook" else "library"
        if existing and existing.get("book_format"):
            book_format = existing["book_format"]

        payload: dict[str, Any] = {
            "title": loan["title"],
            "author": loan["author"],
            "isbn": loan["isbn"],
            "shelf": shelf,
            "book_format": book_format,
            "date_started": loan["start_date"],
            "date_read": loan["due_date"] if shelf == "read" else "",
            "cover_url": "" if (existing and existing.get("cover_url")) else loan["cover_url"],
            "series_name": loan.get("series_name") or "",
            "series_position": loan.get("series_position"),
            "source_origin": "borrowbox",
        }
        book, status = db.upsert_book(payload)
        if status == "inserted":
            imported += 1
        else:
            updated += 1
        if len(samples) < 6:
            samples.append(
                f"{book['title']} — {book['author']}" if book["author"] else book["title"]
            )

    notes: list[str] = [f"Synced from {site_info['site_name']}."]
    if include_active:
        notes.append(
            f"Found {len(active_loans)} active loan{'' if len(active_loans) == 1 else 's'}."
        )
    if include_history:
        notes.append(
            f"Found {len(historical_loans)} past BorrowBox loan"
            f"{'' if len(historical_loans) == 1 else 's'}."
        )

    return ImportResult(
        source="borrowbox",
        imported=imported,
        updated=updated,
        skipped=skipped,
        total_seen=total_seen,
        sample_titles=samples,
        notes=notes,
    )
