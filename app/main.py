"""FastAPI entrypoint for FOIR (Fuck Off I'm Reading)."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import Database, get_effective_setting
from app.models import (
    AdminPasswordChangeRequest,
    AdminPasswordRequest,
    AdminSetupRequest,
    AppSettingsUpdate,
    BookCoverGenerateRequest,
    BookCreate,
    BookOut,
    BookUpdate,
    ChangeRequestCreate,
    ChangeRequestFollowUp,
    ChangeRequestOut,
    ImportResult,
    PairCodeCreateRequest,
    PairRedeemRequest,
    RecommendationFeedbackCreate,
    RecommendationJobOut,
    RecommendationRequest,
    RecommendationResponse,
    ReleaseAlertOut,
    ReleaseRadarStatusOut,
    SavedMoodCreate,
    SavedMoodOut,
    SendToKindleRequest,
    SeriesArtGenerateRequest,
    ShelfType,
    SwipeDeckRequest,
    SwipeDeckResponse,
    SwipeMoodProfileOut,
    SwipeSynthesizeRequest,
    TasteProfileOut,
    TasteProfilePreferences,
    TbrPickRequest,
)
from app.services.admin_auth import (
    admin_password_source,
    check_admin_login_rate_limit,
    clear_admin_session_cookie,
    create_admin_session_cookie,
    is_admin_password_configured,
    set_db_admin_password,
    verify_admin_password,
    verify_admin_session,
)
from app.services.auth import (
    check_pair_rate_limit,
    clear_device_cookie,
    generate_pair_code,
    get_client_ip,
    is_local_bypass_request,
    redeem_pair_code,
    set_device_cookie,
    verify_request_device,
)
from app.services.importers import (
    import_amazon_export,
    import_goodreads_csv,
    import_kindle_clippings,
    import_quick_list,
    import_storygraph_csv,
)
from app.services.artwork import (
    ArtworkError,
    generate_book_cover,
    generate_series_banner,
    generate_series_banners_batch,
    get_book_custom_cover_path,
    get_book_source_cover_path,
    get_series_banner_file_by_slug,
    maybe_patch_epub_for_book,
    revert_book_cover,
)
from app.services.book_code import code_matches_identifiers, detect_book_code
from app.services.cover_cache import CoverCacheError, get_or_fetch_cached_cover
from app.services.release_radar import check_release_radar, release_radar_scheduler_loop
from app.services.ebook_library import (
    delete_library_file_for_book,
    delete_saved_epub,
    resolve_book_for_library,
    save_epub_to_library,
    saved_epub_path,
)
from app.services.epub_import import import_epub_payloads, scan_epub_folder
from app.services.epub_validation import validate_epub
from app.services.epub_words import (
    analyze_and_save_book_words,
    backfill_member_counts,
    extract_epub_word_stats,
    generate_initial_word_stats_sync,
    is_word_analysis_pending,
    schedule_book_word_analysis,
    schedule_unrefined_epub_word_analyses,
    stats_need_member_counts,
)
from app.services.hardcover import (
    is_hardcover_configured,
    sync_hardcover_library,
    test_hardcover_connection,
)
from app.services.kindle_delivery import _sanitize_filename, send_epub_to_kindle
from app.services.matching import match_score
from app.services.metadata import search_catalog
from app.services.profile import build_taste_profile, compute_trope_counts
from app.services.recommender import (
    enrich_library_books,
    generate_taste_summary,
    get_recommendations,
    pick_from_tbr,
    resolve_llm_provider,
)
from app.services.recommendation_jobs import (
    cancel_recommendation_job,
    mark_interrupted_recommendation_jobs,
    start_recommendation_job,
    wait_for_recommendation_jobs,
)
from app.services.taste_swiper import (
    generate_swipe_deck,
    swipe_pool_scheduler_loop,
    synthesize_swipe_mood,
)
from app.services.series import (
    build_series_overview,
    compute_missing_and_next,
    detect_library_series,
    filter_series_catalog_books,
    get_or_fetch_series_catalog,
    normalize_author,
    parse_series_from_title,
)
from app.services.t3_requests import (
    ACTIVE_THREAD_STATUSES,
    T3BridgeError,
    check_t3_bridge_status,
    is_t3_configured,
    refresh_change_request,
    send_change_request_followup,
    submit_change_request,
)
from app.services.zlib_history import DEFAULT_MAX_PAGES, MAX_PAGES_LIMIT, sync_zlib_history
from app.sources.base import BookQuery
from app.sources.registry import (
    fetch_order_sources,
    find_all_options,
    get_source,
    list_sources_info,
)
from app.sources.zlib_cli import ZlibCliError, zlib_cli_status

STATIC_DIR = Path(__file__).parent / "static"
DIST_DIR = STATIC_DIR / "dist"
SECRET_KEYS = {
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
    "hardcover_api_key",
    "opds_password",
    "smtp_password",
    "mirror_cookie",
    "mirror_password",
    "mirror_api_key",
    "t3_bridge_token",
}

READER_PREFERENCE_KEYS = frozenset(
    {
        "reader_name",
        "gift_note",
        "gift_note_from",
        "christmas_greeting_enabled",
        "show_random_clipping",
        "kindle_email",
        "amazon_domain",
    }
)

ALL_SETTING_KEYS = [
    "reader_name",
    "gift_note",
    "gift_note_from",
    "christmas_greeting_enabled",
    "show_random_clipping",
    "llm_provider",
    "openai_api_key",
    "openai_base_url",
    "openai_model",
    "openai_reasoning_effort",
    "anthropic_api_key",
    "anthropic_model",
    "gemini_api_key",
    "gemini_model",
    "ollama_base_url",
    "ollama_model",
    "opencode_cli_path",
    "opencode_model",
    "hardcover_api_key",
    "amazon_domain",
    "opds_url",
    "opds_urls",
    "opds_username",
    "opds_password",
    "mirror_url",
    "mirror_urls",
    "mirror_cookie",
    "mirror_username",
    "mirror_password",
    "mirror_api_key",
    "mirror_search_path",
    "zlib_cli_enabled",
    "zlib_cli_path",
    "zlib_cli_language",
    "web_search_enabled",
    "kindle_email",
    "smtp_host",
    "smtp_port",
    "smtp_username",
    "smtp_password",
    "smtp_from_email",
    "smtp_use_tls",
    "t3_bridge_url",
    "t3_bridge_token",
    "t3_provider",
    "t3_model",
]

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    mark_interrupted_recommendation_jobs(db)
    pool_task: asyncio.Task[Any] | None = None
    radar_task: asyncio.Task[Any] | None = None
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        pool_task = asyncio.create_task(swipe_pool_scheduler_loop(db))
        radar_task = asyncio.create_task(release_radar_scheduler_loop(db))
    try:
        yield
    finally:
        for task in (pool_task, radar_task):
            if task is not None and not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        await wait_for_recommendation_jobs(timeout=50.0)


app = FastAPI(title="FOIR — Fuck Off I'm Reading", version="1.0.0", lifespan=_lifespan)
db = Database()
logger = logging.getLogger(__name__)

_PUBLIC_AUTH_PATHS = frozenset(
    {
        "/pair",
        "/admin",
        "/manifest.json",
        "/sw.js",
        "/api/auth/status",
        "/api/auth/pair",
        "/api/admin/status",
        "/api/admin/setup",
        "/api/admin/login",
        "/api/admin/logout",
        "/api/health",
    }
)


def _is_admin_authenticated(request: Request) -> bool:
    return getattr(request.state, "admin_session", None) is not None


def _require_admin(request: Request) -> None:
    if not _is_admin_authenticated(request):
        raise HTTPException(status_code=401, detail="Admin authentication required.")


def _require_admin_if_configured(request: Request) -> None:
    if is_admin_password_configured(db) and not _is_admin_authenticated(request):
        raise HTTPException(status_code=401, detail="Admin authentication required.")


@app.middleware("http")
async def device_auth_middleware(request: Request, call_next):
    request.state.paired_device = None
    request.state.admin_session = verify_admin_session(db, request)
    request.state.auth_via = "open"

    device, raw_token, should_refresh = verify_request_device(db, request)
    if device:
        request.state.paired_device = device
        request.state.auth_via = "device"
    elif request.state.admin_session:
        request.state.auth_via = "admin"

    if settings.device_auth_enabled and not device and not request.state.admin_session:
        if is_local_bypass_request(request):
            request.state.auth_via = "localhost"
        else:
            request.state.auth_via = "unauthenticated"
            path = request.url.path
            if path not in _PUBLIC_AUTH_PATHS and not path.startswith("/static/"):
                if path.startswith("/api/"):
                    return JSONResponse(
                        {"detail": "Device not paired. Visit /pair with a pairing code."},
                        status_code=401,
                    )
                return RedirectResponse(url="/pair", status_code=302)

    response = await call_next(request)
    if device and raw_token and should_refresh:
        set_device_cookie(response, request, raw_token)
    return response


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    if getattr(request.state, "auth_via", "open") == "unauthenticated":
        return {"status": "ok"}
    return {
        "status": "ok",
        "app": settings.app_name,
        "llm_provider": resolve_llm_provider(db),
        "hardcover_configured": is_hardcover_configured(db),
        "sources": list_sources_info(db),
        "device_auth_enabled": settings.device_auth_enabled,
    }


# ---------- Device Pairing & Auth ----------

@app.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, Any]:
    via = getattr(request.state, "auth_via", "open")
    device = getattr(request.state, "paired_device", None)
    authenticated = (not settings.device_auth_enabled) or via in ("device", "localhost")
    return {
        "auth_enabled": settings.device_auth_enabled,
        "authenticated": authenticated,
        "via": via,
        "device": device,
        "session_days": settings.device_session_days,
    }


@app.post("/api/auth/pair")
async def pair_device(
    payload: PairRedeemRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    client_ip = get_client_ip(request)
    if not check_pair_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many pairing attempts. Wait a few minutes and try again.",
        )
    result = redeem_pair_code(
        db,
        code=payload.code,
        device_name=payload.device_name,
        user_agent=request.headers.get("user-agent", ""),
    )
    if not result:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired pairing code.",
        )
    device, raw_token = result
    set_device_cookie(response, request, raw_token)
    return {"ok": True, "device": device, "session_days": settings.device_session_days}


@app.post("/api/auth/logout")
async def logout_device(request: Request, response: Response) -> dict[str, bool]:
    device = getattr(request.state, "paired_device", None)
    if device:
        db.revoke_paired_device(device["id"])
    clear_device_cookie(response, request)
    return {"ok": True}


@app.get("/api/auth/devices")
async def list_devices(request: Request) -> dict[str, Any]:
    _require_admin_if_configured(request)
    current = getattr(request.state, "paired_device", None)
    return {
        "auth_enabled": settings.device_auth_enabled,
        "session_days": settings.device_session_days,
        "public_url": settings.public_url.rstrip("/"),
        "current_device_id": current["id"] if current else None,
        "devices": db.list_paired_devices(),
        "active_codes": db.list_active_pair_codes(),
    }


@app.post("/api/auth/pair-codes")
async def create_pair_code_endpoint(
    payload: PairCodeCreateRequest,
    request: Request,
) -> dict[str, Any]:
    _require_admin_if_configured(request)
    created = generate_pair_code(
        db,
        label=payload.label,
        ttl_minutes=payload.ttl_minutes,
    )
    base = settings.public_url.rstrip("/") or str(request.base_url).rstrip("/")
    created["pair_url"] = f"{base}/pair?code={created['code']}"
    return created


@app.delete("/api/auth/pair-codes/{code_id}")
async def delete_pair_code(code_id: int, request: Request) -> dict[str, bool]:
    _require_admin_if_configured(request)
    if not db.revoke_pair_code(code_id):
        raise HTTPException(status_code=404, detail="Pairing code not found")
    return {"deleted": True}


@app.delete("/api/auth/devices/{device_id}")
async def delete_paired_device(device_id: int, request: Request) -> dict[str, bool]:
    _require_admin_if_configured(request)
    if not db.revoke_paired_device(device_id):
        raise HTTPException(status_code=404, detail="Paired device not found")
    return {"deleted": True}


# ---------- Books / Library ----------

@app.get("/api/books", response_model=list[BookOut])
async def list_books(
    shelf: str = Query(default="all"),
    search: str = Query(default=""),
    sort: str = Query(default="recent"),
    tag: str = Query(default=""),
    book_format: str = Query(default=""),
) -> list[dict[str, Any]]:
    return db.list_books(
        shelf=shelf,
        search=search,
        sort=sort,
        tag=tag or None,
        book_format=book_format or None,
    )


@app.get("/api/books/tags")
async def list_book_tags() -> list[dict[str, Any]]:
    """Return all custom shelf tags with book counts."""
    return db.list_custom_tags()


@app.get("/api/books/search")
async def search_books(
    q: str = Query(..., min_length=1),
    limit: int = Query(default=8, ge=1, le=20),
) -> list[dict[str, Any]]:
    """Search external book catalogs (title, author, ISBN, or Goodreads book URL)."""
    return await catalog_search(q=q, limit=limit)


@app.get("/api/books/{book_id}/clippings")
async def get_book_clippings(book_id: int) -> list[dict[str, Any]]:
    """Return Kindle highlights imported for this specific book."""
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return db.list_clippings_for_book(book["title"], book.get("author") or "")


@app.get("/api/tropes/counts")
async def get_trope_counts() -> dict[str, Any]:
    """Per-tag counts of library books, for the "(n)" on each trope chip."""
    return compute_trope_counts(db)


@app.post("/api/books", response_model=BookOut)
async def add_book(payload: BookCreate) -> dict[str, Any]:
    data = payload.model_dump()
    if data.get("author"):
        data["author"] = normalize_author(data["author"])
    if not (data.get("series_name") or "").strip():
        parsed_name, parsed_pos = parse_series_from_title(data.get("title") or "")
        if parsed_name:
            data["series_name"] = parsed_name
            if data.get("series_position") is None:
                data["series_position"] = parsed_pos
    book, _ = db.upsert_book(data)
    db.reconcile_release_alerts_with_library()
    return book


# ---------- Release Radar Notifications ----------

@app.get("/api/releases", response_model=ReleaseRadarStatusOut)
async def list_release_alerts(
    include_dismissed: bool = Query(default=False),
) -> dict[str, Any]:
    db.reconcile_release_alerts_with_library()
    overrides = db.get_settings_overrides()
    return {
        "unread_count": db.count_unread_release_alerts(),
        "last_checked_at": overrides.get("release_radar_last_checked_at") or "",
        "alerts": db.list_release_alerts(include_dismissed=include_dismissed),
    }


@app.post("/api/releases/check")
async def trigger_release_radar_check() -> dict[str, Any]:
    summary = await check_release_radar(db)
    summary["alerts"] = db.list_release_alerts(include_dismissed=False)
    return summary


@app.post("/api/releases/mark-seen")
async def mark_release_alerts_seen() -> dict[str, Any]:
    marked = db.mark_release_alerts_seen()
    return {"marked": marked, "unread_count": db.count_unread_release_alerts()}


@app.post("/api/releases/{alert_id}/dismiss", response_model=ReleaseAlertOut)
async def dismiss_release_alert(alert_id: int) -> dict[str, Any]:
    updated = db.update_release_alert_status(alert_id, "dismissed")
    if not updated:
        raise HTTPException(status_code=404, detail="Release alert not found")
    return updated


@app.post("/api/releases/{alert_id}/add-tbr")
async def add_release_alert_to_tbr(alert_id: int) -> dict[str, Any]:
    alert = db.get_release_alert(alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Release alert not found")
    book, _ = db.upsert_book(
        {
            "title": alert["title"],
            "author": normalize_author(alert["author"]) if alert.get("author") else "",
            "isbn": alert.get("isbn") or "",
            "cover_url": alert.get("cover_url") or "",
            "published_year": alert.get("published_year"),
            "series_name": alert.get("series_name") or "",
            "series_position": alert.get("series_position"),
            "shelf": "to-read",
            "source_origin": "release_radar",
        }
    )
    updated = db.update_release_alert_status(alert_id, "added")
    return {"book": book, "alert": updated}


@app.patch("/api/books/{book_id}", response_model=BookOut)
async def update_book(book_id: int, payload: BookUpdate) -> dict[str, Any]:
    updated = db.update_book(book_id, payload.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Book not found")
    return updated


@app.delete("/api/books/{book_id}")
async def delete_book(book_id: int) -> dict[str, bool]:
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    delete_library_file_for_book(book)
    db.delete_book(book_id)
    return {"deleted": True}


@app.get("/api/books/{book_id}/epub")
async def download_book_epub(book_id: int) -> FileResponse:
    """Download a book's stored EPUB from the local library."""
    book = db.get_book(book_id)
    if not book or not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        db.clear_book_epub(book_id)
        raise HTTPException(
            status_code=404,
            detail="The saved EPUB file is missing from the books directory.",
        )
    return FileResponse(
        path,
        media_type="application/epub+zip",
        filename=book.get("epub_filename") or path.name,
        headers={"Cache-Control": "no-store"},
    )


@app.delete("/api/books/{book_id}/epub")
async def delete_book_epub(book_id: int) -> dict[str, bool]:
    """Remove the stored EPUB file but keep the book on its shelf."""
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    delete_saved_epub(db, book)
    return {"deleted": True}


@app.get("/api/books/{book_id}/word-stats")
async def get_book_word_stats(book_id: int) -> dict[str, Any]:
    """Return most-mentioned words for a book's saved EPUB, generating on demand if missing."""
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        return {"has_epub": False, "status": "no_epub", "stats": None}

    stats = db.get_book_word_stats(book_id)
    if stats:
        if stats_need_member_counts(stats):
            path = saved_epub_path(book.get("epub_path") or "")
            if path and path.is_file():
                try:
                    epub_bytes = await asyncio.to_thread(path.read_bytes)
                    extracted = await asyncio.to_thread(extract_epub_word_stats, epub_bytes)
                    stats = backfill_member_counts(
                        stats, extracted.get("raw_counts") or {}
                    )
                    db.set_book_word_stats(book_id, stats)
                except Exception as exc:
                    logger.warning(
                        "Could not backfill per-word counts for book %s: %s", book_id, exc
                    )
        status = "refining" if is_word_analysis_pending(book_id) else "ready"
        return {"has_epub": True, "status": status, "stats": stats}

    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        db.clear_book_epub(book_id)
        return {"has_epub": False, "status": "no_epub", "stats": None}

    epub_bytes = await asyncio.to_thread(path.read_bytes)
    stats = await asyncio.to_thread(generate_initial_word_stats_sync, db, book_id, epub_bytes)
    scheduled = schedule_book_word_analysis(db, book_id)
    return {
        "has_epub": True,
        "status": "refining" if scheduled else "ready",
        "stats": stats,
    }


@app.post("/api/books/{book_id}/word-stats/refresh")
async def refresh_book_word_stats(book_id: int) -> dict[str, Any]:
    """Re-extract and LLM-group most-mentioned words for a book's saved EPUB."""
    book = db.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    try:
        stats = await analyze_and_save_book_words(db, book_id, use_llm=True)
    except FileNotFoundError:
        db.clear_book_epub(book_id)
        raise HTTPException(
            status_code=404,
            detail="The saved EPUB file is missing from the books directory.",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422, detail=f"Could not analyze EPUB words: {exc}"
        ) from exc
    return {"has_epub": True, "status": "ready", "stats": stats}


@app.get("/api/catalog/search")
async def catalog_search(
    q: str = Query(..., min_length=1),
    limit: int = Query(default=8, ge=1, le=20),
) -> list[dict[str, Any]]:
    hits = await search_catalog(q, limit=limit)
    for hit in hits:
        existing = db.find_book_by_title_author(hit.get("title", ""), hit.get("author", ""))
        if not existing and hit.get("isbn"):
            existing = db.find_book_by_isbn(hit["isbn"])
        if existing:
            hit["library_book_id"] = existing["id"]
            hit["library_shelf"] = existing["shelf"]
            hit["has_epub"] = bool(existing.get("has_epub"))
    return hits


@app.post("/api/books/enrich")
async def enrich_books(
    limit: int = Query(default=20, ge=1, le=50),
    retry: bool = Query(default=False),
) -> dict[str, int]:
    return await enrich_library_books(db, limit=limit, retry=retry)


@app.post("/api/books/detect-series")
async def detect_series(
    limit: int = Query(default=25, ge=1, le=50),
    retry: bool = Query(default=False),
) -> dict[str, Any]:
    return await detect_library_series(db, limit=limit, retry=retry)


@app.get("/api/series")
async def list_series(
    shelf: str = Query(default="all"),
) -> list[dict[str, Any]]:
    return build_series_overview(db, shelf=shelf)


@app.get("/api/series-art/{slug}")
async def get_series_art(slug: str) -> FileResponse:
    path = get_series_banner_file_by_slug(slug)
    if not path:
        raise HTTPException(status_code=404, detail="Series artwork not found.")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.post("/api/series/generate-art")
async def create_series_art(req: SeriesArtGenerateRequest) -> dict[str, Any]:
    try:
        return await generate_series_banner(
            db,
            req.series_name,
            custom_hint=req.prompt_hint,
        )
    except ArtworkError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/series/generate-art/batch")
async def create_series_art_batch(
    limit: int = Query(default=8, ge=1, le=25),
) -> dict[str, Any]:
    try:
        return await generate_series_banners_batch(db, limit=limit)
    except ArtworkError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/book-covers/{book_id}")
async def get_book_cover_image(book_id: int) -> FileResponse:
    path = get_book_custom_cover_path(book_id)
    if not path:
        raise HTTPException(status_code=404, detail="Custom book cover not found.")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/api/epub-covers/{book_id}")
async def get_epub_cover_image(book_id: int) -> FileResponse:
    path = get_book_source_cover_path(book_id)
    if not path:
        raise HTTPException(status_code=404, detail="EPUB cover not found.")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/api/cover-cache")
async def get_cached_cover(
    url: str = Query(..., min_length=1),
) -> FileResponse:
    """Proxy and cache allowlisted external book cover images locally on disk."""
    try:
        path, media_type = await get_or_fetch_cached_cover(url)
    except CoverCacheError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    return FileResponse(
        path,
        media_type=media_type,
        headers={"Cache-Control": "public, max-age=604800, immutable"},
    )


@app.post("/api/books/{book_id}/generate-cover")
async def create_book_cover(
    book_id: int,
    req: BookCoverGenerateRequest,
) -> dict[str, Any]:
    try:
        return await generate_book_cover(
            db,
            book_id,
            custom_hint=req.prompt_hint,
            style_preset=req.style_preset,
            style_from_book_id=req.style_from_book_id,
        )
    except ArtworkError as exc:
        status_code = 404 if "not found" in str(exc).lower() else 400
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


@app.post("/api/books/{book_id}/revert-cover")
async def restore_book_cover(book_id: int) -> dict[str, Any]:
    try:
        return revert_book_cover(db, book_id)
    except ArtworkError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/series/catalog")
async def series_catalog(
    name: str = Query(..., min_length=1),
    series_id: int | None = Query(default=None),
) -> dict[str, Any]:
    catalog = await get_or_fetch_series_catalog(db, name, series_id=series_id)
    all_books = db.list_books(limit=5000)
    owned = [
        b for b in all_books
        if (b.get("series_name") or "").strip().lower() == name.strip().lower()
        or (series_id and b.get("series_id") == series_id)
    ]
    owned.sort(
        key=lambda x: (
            x["series_position"] is None,
            x["series_position"] if x["series_position"] is not None else 9999.0,
        )
    )
    series_total = max((b.get("series_total") or 0 for b in owned), default=0) or None
    catalog_books = filter_series_catalog_books(
        catalog.get("books") or [],
        owned_books=owned,
        series_total=series_total,
    )
    missing, next_book = compute_missing_and_next(
        owned,
        catalog_books,
        series_total=series_total,
    )
    return {
        "series_name": catalog.get("series_name") or name,
        "series_id": catalog.get("series_id") or series_id,
        "total_books": len(catalog_books),
        "books": catalog_books,
        "missing_books": missing,
        "next_book": next_book,
    }


# ---------- Imports ----------

@app.post("/api/import/goodreads", response_model=ImportResult)
async def upload_goodreads(file: UploadFile = File(...)) -> ImportResult:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return import_goodreads_csv(db, content)


@app.post("/api/import/amazon", response_model=ImportResult)
async def upload_amazon(file: UploadFile = File(...)) -> ImportResult:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return import_amazon_export(db, content, filename=file.filename or "amazon_export")


@app.post("/api/import/storygraph", response_model=ImportResult)
async def upload_storygraph(file: UploadFile = File(...)) -> ImportResult:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return import_storygraph_csv(db, content)


@app.get("/api/hardcover/status")
async def hardcover_status() -> dict[str, Any]:
    return await test_hardcover_connection(db)


@app.post("/api/import/hardcover", response_model=ImportResult)
async def import_hardcover() -> ImportResult:
    try:
        return await sync_hardcover_library(db)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Hardcover sync failed: {exc}") from exc


@app.post("/api/import/clippings", response_model=ImportResult)
async def upload_clippings(file: UploadFile = File(...)) -> ImportResult:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return import_kindle_clippings(db, content)


@app.get("/api/clippings/random")
async def get_random_clipping_endpoint(
    exclude_id: int | None = Query(default=None),
) -> dict[str, Any]:
    return {
        "clipping": db.get_random_clipping(exclude_id=exclude_id),
        "total": db.count_clippings(),
    }


@app.post("/api/import/quick-list", response_model=ImportResult)
async def upload_quick_list(
    text: str = Form(...),
    shelf: str = Form(default="read"),
) -> ImportResult:
    if not text.strip():
        raise HTTPException(status_code=400, detail="Please enter at least one book.")
    return import_quick_list(db, text, shelf=shelf)


@app.post("/api/import/zlib-history", response_model=ImportResult)
async def import_zlib_history(
    shelf: ShelfType = Query(default="to-read"),
    max_pages: int = Query(default=DEFAULT_MAX_PAGES, ge=1, le=MAX_PAGES_LIMIT),
) -> ImportResult:
    """Import the Z-Library account's download history via `zlib history --json`.

    Nothing is downloaded again and no credential passes through FOIR: the CLI
    answers from the session saved by `zlib login`.
    """
    try:
        return await sync_zlib_history(db, shelf=shelf, max_pages=max_pages)
    except (ValueError, ZlibCliError) as exc:
        # Both carry a hint the user can act on (enable the CLI, `zlib login`,
        # `zlib doctor`), so the reason is shown verbatim in the import banner.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Z-Library history import failed: {exc}"
        ) from exc


@app.post("/api/import/epubs", response_model=ImportResult)
async def import_uploaded_epubs(
    files: list[UploadFile] = File(...),
    shelf: str = Form(default="to-read"),
) -> ImportResult:
    """Upload DRM-free EPUBs, keep them, and link or add each to the library."""
    payloads: list[tuple[str, bytes]] = []
    for uploaded in files:
        content = await uploaded.read()
        if content:
            payloads.append((uploaded.filename or "book.epub", content))
    if not payloads:
        raise HTTPException(status_code=400, detail="No EPUB files were uploaded.")
    result = await asyncio.to_thread(
        import_epub_payloads, db, payloads, shelf=shelf, source="epub-upload"
    )
    if result.imported or result.linked:
        schedule_unrefined_epub_word_analyses(db)
    return result


@app.post("/api/import/epubs/scan", response_model=ImportResult)
async def import_epubs_from_folder(
    shelf: str = Query(default="to-read"),
) -> ImportResult:
    """Scan the mounted books folder and link/new-add every EPUB already there."""
    result = await asyncio.to_thread(scan_epub_folder, db, shelf=shelf)
    if result.imported or result.linked:
        schedule_unrefined_epub_word_analyses(db)
    return result


# ---------- Taste Profile ----------

@app.get("/api/profile", response_model=TasteProfileOut)
async def get_profile(year: int | None = Query(default=None)) -> TasteProfileOut:
    return build_taste_profile(db, year=year)


@app.put("/api/profile/preferences", response_model=TasteProfileOut)
async def save_profile_preferences(prefs: TasteProfilePreferences) -> TasteProfileOut:
    db.save_profile_prefs(prefs=prefs.model_dump())
    return build_taste_profile(db)


@app.post("/api/profile/summary")
async def refresh_profile_summary() -> dict[str, str]:
    try:
        summary = await generate_taste_summary(db)
        return {"ai_summary": summary}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ---------- Recommendations ----------

@app.post("/api/recommendations", response_model=RecommendationResponse)
async def recommend_books(req: RecommendationRequest) -> RecommendationResponse:
    return await get_recommendations(db, req)


@app.post(
    "/api/recommendations/jobs",
    response_model=RecommendationJobOut,
    status_code=202,
)
async def create_recommendation_job(req: RecommendationRequest) -> dict[str, Any]:
    return start_recommendation_job(db, req)


@app.get("/api/recommendations/jobs/latest")
async def latest_recommendation_job() -> dict[str, Any]:
    job = db.get_latest_active_recommendation_job()
    return {"job": RecommendationJobOut.model_validate(job).model_dump() if job else None}


@app.get("/api/recommendations/jobs/{job_id}", response_model=RecommendationJobOut)
async def get_recommendation_job(job_id: str) -> dict[str, Any]:
    job = db.get_recommendation_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Recommendation job not found.")
    return job


@app.post(
    "/api/recommendations/jobs/{job_id}/cancel",
    response_model=RecommendationJobOut,
)
async def cancel_recommendation_job_endpoint(job_id: str) -> dict[str, Any]:
    job = cancel_recommendation_job(db, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Recommendation job not found.")
    return job


@app.post("/api/recommendations/feedback")
async def record_recommendation_feedback(
    payload: RecommendationFeedbackCreate,
) -> dict[str, Any]:
    return db.log_recommendation_feedback(
        recommendation_id=payload.recommendation_id,
        title=payload.title,
        author=payload.author,
        action=payload.action,
        rating=payload.rating,
        book=payload.book,
    )


@app.get("/api/admin/export-training-data")
async def export_training_data(request: Request) -> Response:
    _require_admin_if_configured(request)
    records = db.export_training_records()
    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else "")
    return Response(
        content=body,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="foir-training-data.jsonl"'},
    )


@app.get("/api/recommendations/history")
async def recommendation_history() -> list[dict[str, Any]]:
    return db.get_recent_recommendations(limit=8)


@app.post("/api/tbr/pick", response_model=RecommendationResponse)
async def tbr_pick(req: TbrPickRequest) -> RecommendationResponse:
    return await pick_from_tbr(db, req)


@app.post("/api/swipe/deck", response_model=SwipeDeckResponse)
async def swipe_deck(req: SwipeDeckRequest) -> SwipeDeckResponse:
    return await generate_swipe_deck(db, req)


@app.post("/api/swipe/synthesize", response_model=SwipeMoodProfileOut)
async def swipe_synthesize(req: SwipeSynthesizeRequest) -> SwipeMoodProfileOut:
    return await synthesize_swipe_mood(db, req)


@app.get("/api/moods", response_model=list[SavedMoodOut])
async def list_moods() -> list[dict[str, Any]]:
    return db.list_saved_moods()


@app.post("/api/moods", response_model=SavedMoodOut)
async def create_mood(payload: SavedMoodCreate) -> dict[str, Any]:
    data = payload.model_dump()
    name = data.pop("name")
    return db.create_saved_mood(name, data)


@app.delete("/api/moods/{mood_id}")
async def remove_mood(mood_id: int) -> dict[str, bool]:
    if not db.delete_saved_mood(mood_id):
        raise HTTPException(status_code=404, detail="Saved mood not found")
    return {"deleted": True}


# ---------- Book Sources & Send-to-Kindle ----------

@app.get("/api/sources")
async def get_sources() -> list[dict[str, Any]]:
    return list_sources_info(db)


@app.get("/api/sources/zlib-cli/status")
async def get_zlib_cli_status() -> dict[str, Any]:
    """Binary, version, login state and download quota of the zlib CLI."""
    return await zlib_cli_status(db)


@app.get("/api/sources/lookup")
async def lookup_sources(
    title: str = Query(default=""),
    author: str = Query(default=""),
    isbn: str = Query(default=""),
    code: str = Query(default=""),
) -> list[dict[str, Any]]:
    if not title.strip() and not code.strip() and not isbn.strip():
        raise HTTPException(status_code=400, detail="Provide title, code, or isbn.")
    async with httpx.AsyncClient() as client:
        options = await find_all_options(
            BookQuery(title=title, author=author, isbn=isbn, code=code or isbn), client, db
        )
    return [o.model_dump() for o in options]


def _candidate_key(source_id: str, opt: Any) -> str:
    """Stable, opaque key identifying one downloadable candidate.

    Returned (percent-encoded) in the ``X-FOIR-Candidate`` header and
    accepted back via the ``exclude`` query param so a client can ask for
    the *next* candidate ("try another") without re-downloading ones it
    already rejected.
    """
    ident = (getattr(opt, "file_id", "") or getattr(opt, "url", "") or getattr(opt, "label", "") or "").strip()
    return f"{source_id}|{ident}"


@app.get("/api/fetch-epub")
async def fetch_epub(
    title: str = Query(default=""),
    author: str = Query(default=""),
    code: str = Query(default=""),
    isbn: str = Query(default=""),
    book_code_id: str = Query(default="", alias="id"),
    source: str = Query(default="", description="Limit to one source_id, e.g. mirror"),
    save: bool = Query(default=False, description="Also save the validated EPUB into the books directory"),
    book_id: int | None = Query(default=None, description="Catalog book to attach a saved EPUB to"),
    series_name: str = Query(default="", description="Series name to use if a new catalog record is created"),
    series_position: float | None = Query(default=None),
    series_id: int | None = Query(default=None),
    cover_url: str = Query(default="", description="Cover to use if a new catalog record is created"),
    published_year: int | None = Query(default=None),
    page_count: int | None = Query(default=None),
    exclude: list[str] = Query(
        default=[],
        description="Candidate keys to skip (values of X-FOIR-Candidate); repeat to skip several. Used to fetch the next candidate on 'try another'.",
    ),
) -> Response:
    """Fetch, strictly match, and structurally validate an EPUB, then return it.

    Provide ``title`` (optionally ``author``) and/or a ``code`` (ISBN-10/13,
    MD5/record id, numeric id, or ASIN — auto-detected). Sources are tried
    in priority order (configured mirror, zlib CLI, local library, OPDS,
    Gutenberg, opt-in web search). The first download that is a structurally
    valid EPUB *and* passes the strict title/author (or code-vs-identifier)
    match is streamed back as ``application/epub+zip``. Wrong-book or
    corrupt downloads are rejected and the next source is tried.

    Pass an ``X-FOIR-Candidate`` value back as ``exclude`` (repeatable) to
    skip an already-grabbed candidate and receive the next one instead —
    the single-button "try another" flow.
    """
    effective_code = (code or isbn or book_code_id or "").strip()
    code_info = detect_book_code(effective_code)
    if not title.strip() and not effective_code:
        raise HTTPException(status_code=400, detail="Provide a title and/or a code/isbn.")

    query = BookQuery(
        title=title.strip(),
        author=author.strip(),
        isbn=isbn.strip() or (effective_code if code_info.kind in {"isbn10", "isbn13"} else ""),
        code=effective_code,
    )

    if source.strip():
        only = get_source(source.strip())
        if not only:
            raise HTTPException(status_code=400, detail=f"Unknown source '{source}'.")
        if not only.supports_epub_download:
            raise HTTPException(
                status_code=400,
                detail=f"Source '{source}' does not provide downloadable EPUB files.",
            )
        ordered = [only] if only.is_configured(db) else []
        skipped_note = "" if ordered else f"Source '{source}' is not configured."
    else:
        ordered = fetch_order_sources(db)
        skipped_note = ""

    excluded = {e.strip() for e in exclude if e.strip()}
    tried: list[dict[str, Any]] = []
    if skipped_note:
        tried.append({"source": source.strip(), "status": "not_configured", "detail": skipped_note})
    saw_candidate_bytes = False
    saw_excluded = False

    async with httpx.AsyncClient() as client:
        for src in ordered:
            try:
                options = await src.find_options(query, client, db)
            except Exception as exc:
                tried.append({"source": src.source_id, "status": "error", "detail": str(exc)})
                continue
            if not options:
                tried.append({"source": src.source_id, "status": "no_match"})
                continue
            attempted = 0
            for opt in options:
                candidate = _candidate_key(src.source_id, opt)
                if candidate in excluded:
                    saw_excluded = True
                    tried.append({"source": src.source_id, "status": "excluded", "candidate": candidate})
                    continue
                # At most 3 fresh downloads per source per request; excluded
                # candidates don't count, so "try another" can walk past them.
                if attempted >= 3:
                    break
                attempted += 1
                try:
                    epub_bytes, filename = await src.fetch_epub(opt.file_id, opt.url, client, db)
                except Exception as exc:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "download_failed",
                            "candidate": candidate,
                            "url": opt.url,
                            "detail": str(exc),
                        }
                    )
                    continue
                saw_candidate_bytes = True
                validation = validate_epub(epub_bytes)
                if not validation.valid:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "invalid_epub",
                            "candidate": candidate,
                            "url": opt.url,
                            "errors": validation.errors,
                        }
                    )
                    continue

                # Strict match: code-vs-identifier for code-only requests,
                # otherwise title/author against EPUB metadata (preferred)
                # or the source's candidate label.
                if effective_code and not title.strip():
                    if code_info.kind in {"isbn10", "isbn13", "asin", "md5"} and validation.identifiers:
                        matched = code_matches_identifiers(code_info, validation.identifiers)
                    else:
                        # No identifier to check against: a structurally valid
                        # file served for the exact code URL is accepted.
                        matched = True
                    score = 1.0 if matched else 0.0
                else:
                    cand_title = validation.title or opt.details or title
                    cand_author = validation.creator or ""
                    score = match_score(title, author, cand_title, cand_author)
                    matched = score >= 0.65
                    # If metadata was present and clearly a different book,
                    # do not let a plausible search label override it.
                    if validation.title and match_score(title, author, validation.title, validation.creator) < 0.65:
                        matched = False
                if not matched:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "metadata_mismatch",
                            "candidate": candidate,
                            "url": opt.url,
                            "score": round(score, 3),
                            "epub_title": validation.title,
                            "epub_creator": validation.creator,
                        }
                    )
                    continue

                # Embed custom book cover if the reader generated one in FOIR
                epub_bytes, cover_patched = maybe_patch_epub_for_book(
                    db,
                    epub_bytes,
                    title=validation.title or title,
                    author=validation.creator or author,
                )

                safe_name = _sanitize_filename(
                    validation.title or title or opt.details or "book",
                    validation.creator or author,
                    fallback=filename or "book.epub",
                )
                saved_info: dict[str, Any] | None = None
                save_error = ""
                if save:
                    try:
                        library_book = resolve_book_for_library(
                            db,
                            book_id=book_id,
                            title=title,
                            author=author,
                            epub_title=validation.title or "",
                            epub_creator=validation.creator or "",
                            series_name=series_name,
                            series_position=series_position,
                            series_id=series_id,
                            cover_url=cover_url,
                            published_year=published_year,
                            page_count=page_count,
                        )
                        saved_info = save_epub_to_library(
                            db,
                            library_book,
                            epub_bytes,
                            title=validation.title or title or library_book["title"],
                            author=validation.creator or author or library_book["author"],
                            fallback_filename=filename or safe_name,
                        )
                    except Exception as exc:
                        save_error = str(exc)
                        tried.append(
                            {"source": src.source_id, "status": "save_failed", "detail": save_error}
                        )

                headers = {
                    "Content-Disposition": f'attachment; filename="{safe_name}"',
                    "X-FOIR-Source": src.source_id,
                    "X-FOIR-Validated": "epub-structure-ok",
                    "X-FOIR-Match-Score": f"{score:.3f}",
                    # Percent-encoded so clients can mark exactly which
                    # candidate was grabbed and exclude it on the next try.
                    "X-FOIR-Candidate": quote(candidate, safe=""),
                    "X-FOIR-Source-Name": quote(src.display_name or src.source_id, safe=""),
                }
                if save:
                    headers["X-FOIR-Saved"] = "1" if saved_info else "0"
                    if saved_info:
                        headers["X-FOIR-Book-Id"] = str(saved_info["book_id"])
                        headers["X-FOIR-Library-Filename"] = quote(
                            saved_info["filename"], safe=""
                        )
                    elif save_error:
                        headers["X-FOIR-Save-Error"] = quote(save_error[:300], safe="")
                if cover_patched:
                    headers["X-FOIR-Custom-Cover"] = "applied"
                if validation.title:
                    headers["X-FOIR-Epub-Title"] = validation.title[:200]
                if validation.creator:
                    headers["X-FOIR-Epub-Creator"] = quote(validation.creator[:200], safe="")
                if opt.label:
                    headers["X-FOIR-Option-Label"] = quote(opt.label[:200], safe="")
                if opt.details:
                    headers["X-FOIR-Option-Details"] = quote(opt.details[:300], safe="")
                return Response(content=epub_bytes, media_type="application/epub+zip", headers=headers)

    status = 422 if saw_candidate_bytes else 404
    if saw_candidate_bytes:
        detail = (
            "Candidate EPUB(s) were downloaded but rejected (invalid EPUB or "
            "title/author mismatch). See 'tried'."
        )
    elif excluded and saw_excluded:
        detail = (
            "No untried EPUB found for this title/code — every matching "
            "candidate has been tried. See 'tried'."
        )
    else:
        detail = (
            "No EPUB found for this title/code in any configured source. "
            "Configure a mirror (Settings or MIRROR_URL), OPDS, or local books, then retry."
        )
    return JSONResponse(
        status_code=status,
        content={
            "detail": detail,
            "query": {"title": title, "author": author, "code": effective_code, "code_type": code_info.kind},
            "tried": tried,
        },
    )


def _persist_epub_for_kindle(
    *,
    title: str,
    author: str,
    filename: str,
    epub_bytes: bytes,
    series_name: str = "",
    series_position: float | None = None,
    series_id: int | None = None,
) -> dict[str, Any] | None:
    """Best-effort local-library copy for EPUBs sent to Kindle."""
    validation = validate_epub(epub_bytes)
    if not validation.valid:
        return None
    try:
        book = resolve_book_for_library(
            db,
            title=title,
            author=author,
            epub_title=validation.title or "",
            epub_creator=validation.creator or "",
            series_name=series_name,
            series_position=series_position,
            series_id=series_id,
        )
        return save_epub_to_library(
            db,
            book,
            epub_bytes,
            title=validation.title or title or book["title"],
            author=validation.creator or author or book["author"],
            fallback_filename=filename,
        )
    except Exception:
        return None


@app.post("/api/kindle/send")
async def send_from_source_to_kindle(req: SendToKindleRequest) -> dict[str, str]:
    source = get_source(req.source_id)
    if not source or not source.supports_epub_download:
        raise HTTPException(
            status_code=400,
            detail=f"Source '{req.source_id}' does not provide downloadable EPUB files.",
        )
    try:
        async with httpx.AsyncClient() as client:
            epub_bytes, filename = await source.fetch_epub(
                req.file_id, req.url, client, db
            )
        epub_bytes, _ = maybe_patch_epub_for_book(
            db,
            epub_bytes,
            title=req.title,
            author=req.author,
        )
        saved = _persist_epub_for_kindle(
            title=req.title,
            author=req.author,
            filename=filename,
            epub_bytes=epub_bytes,
        )
        result = await send_epub_to_kindle(
            db,
            epub_bytes=epub_bytes,
            title=req.title,
            author=req.author,
            filename=filename,
            kindle_email_override=req.kindle_email,
        )
        if saved:
            result["saved"] = "1"
            result["library_filename"] = saved["filename"]
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/kindle/send-upload")
async def send_uploaded_epub_to_kindle(
    file: UploadFile = File(...),
    title: str = Form(default=""),
    author: str = Form(default=""),
) -> dict[str, str]:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded EPUB is empty.")
    try:
        fallback_title = title.strip() or Path(file.filename or "").stem
        content, _ = maybe_patch_epub_for_book(
            db,
            content,
            title=fallback_title or (file.filename or ""),
            author=author,
        )
        saved = _persist_epub_for_kindle(
            title=fallback_title or (file.filename or "book"),
            author=author,
            filename=file.filename or "book.epub",
            epub_bytes=content,
        )
        result = await send_epub_to_kindle(
            db,
            epub_bytes=content,
            title=fallback_title or (file.filename or "book"),
            author=author,
            filename=file.filename or "book.epub",
        )
        if saved:
            result["saved"] = "1"
            result["library_filename"] = saved["filename"]
        return result
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- Change Requests (T3 Code) ----------

@app.get("/api/change-requests/status")
async def change_requests_status() -> dict[str, Any]:
    return await check_t3_bridge_status(db)


@app.get("/api/change-requests", response_model=list[ChangeRequestOut])
async def list_change_requests(
    refresh: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[dict[str, Any]]:
    items = db.list_change_requests(limit=limit)
    if refresh and is_t3_configured(db):
        updated_items: list[dict[str, Any]] = []
        for item in items:
            if item.get("thread_id") and item.get("status") in ACTIVE_THREAD_STATUSES:
                refreshed = await refresh_change_request(db, item["id"])
                updated_items.append(refreshed or item)
            else:
                updated_items.append(item)
        return updated_items
    return items


@app.post("/api/change-requests", response_model=ChangeRequestOut, status_code=201)
async def create_change_request(
    payload: ChangeRequestCreate,
    request: Request,
) -> dict[str, Any]:
    requested_by = payload.requested_by.strip()
    if not requested_by:
        reader = str(get_effective_setting(db, "reader_name") or "").strip()
        device = getattr(request.state, "paired_device", None)
        if reader:
            requested_by = reader
        elif device and device.get("name"):
            requested_by = str(device["name"])
    try:
        return await submit_change_request(
            db,
            description=payload.description,
            page_context=payload.page_context,
            requested_by=requested_by,
        )
    except T3BridgeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/change-requests/{request_id}/refresh", response_model=ChangeRequestOut)
async def refresh_change_request_endpoint(request_id: int) -> dict[str, Any]:
    updated = await refresh_change_request(db, request_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Change request not found")
    return updated


@app.post("/api/change-requests/{request_id}/follow-up", response_model=ChangeRequestOut)
async def followup_change_request_endpoint(
    request_id: int,
    payload: ChangeRequestFollowUp,
) -> dict[str, Any]:
    try:
        return await send_change_request_followup(db, request_id, payload.message)
    except T3BridgeError as exc:
        status_code = 404 if "not found" in str(exc).lower() else 502
        raise HTTPException(status_code=status_code, detail=str(exc)) from exc


# ---------- Settings & Admin Console ----------

def _serialize_settings(*, include_admin: bool) -> dict[str, Any]:
    keys = ALL_SETTING_KEYS if include_admin else sorted(READER_PREFERENCE_KEYS)
    smtp_host = str(get_effective_setting(db, "smtp_host") or "").strip()
    out: dict[str, Any] = {
        "effective_llm_provider": resolve_llm_provider(db),
        "hardcover_configured": is_hardcover_configured(db),
        "t3_configured": is_t3_configured(db),
        "kindle_configured": bool(smtp_host),
        "clippings_count": db.count_clippings(),
        "admin_name": str(get_effective_setting(db, "admin_name") or "").strip(),
    }
    for k in keys:
        val = get_effective_setting(db, k)
        if k in SECRET_KEYS:
            out[k] = ""
            out[f"{k}_set"] = bool(str(val).strip())
        else:
            out[k] = val
    return out


def _apply_settings_update(data: dict[str, Any]) -> None:
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if k in SECRET_KEYS and (v is None or str(v).strip() == ""):
            continue
        cleaned[k] = v
    if cleaned:
        db.set_settings_overrides(cleaned)


@app.get("/api/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    include_admin = (not is_admin_password_configured(db)) or _is_admin_authenticated(request)
    return _serialize_settings(include_admin=include_admin)


@app.put("/api/settings")
async def update_settings(payload: AppSettingsUpdate, request: Request) -> dict[str, Any]:
    data = payload.model_dump(exclude_unset=True)
    is_admin = (not is_admin_password_configured(db)) or _is_admin_authenticated(request)
    if not is_admin:
        disallowed = [k for k in data if k not in READER_PREFERENCE_KEYS]
        if disallowed:
            raise HTTPException(
                status_code=403,
                detail="Technical settings can only be changed in /admin.",
            )
    _apply_settings_update(data)
    return _serialize_settings(include_admin=is_admin)


@app.get("/api/admin/status")
async def admin_status(request: Request) -> dict[str, Any]:
    source = admin_password_source(db)
    return {
        "password_configured": source != "none",
        "password_source": source,
        "authenticated": _is_admin_authenticated(request),
    }


@app.post("/api/admin/setup")
async def admin_setup(
    payload: AdminSetupRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    if is_admin_password_configured(db):
        raise HTTPException(
            status_code=409,
            detail="Admin password is already configured. Sign in instead.",
        )
    set_db_admin_password(db, payload.password)
    create_admin_session_cookie(db, request, response)
    return {"ok": True, "authenticated": True, "password_source": "db"}


@app.post("/api/admin/login")
async def admin_login(
    payload: AdminPasswordRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    if not is_admin_password_configured(db):
        raise HTTPException(
            status_code=400,
            detail="Admin password is not configured yet. Set one on /admin first.",
        )
    client_ip = get_client_ip(request)
    if not check_admin_login_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Too many login attempts. Wait a few minutes and try again.",
        )
    if not verify_admin_password(db, payload.password):
        raise HTTPException(status_code=401, detail="Incorrect admin password.")
    create_admin_session_cookie(db, request, response)
    return {"ok": True, "authenticated": True, "password_source": admin_password_source(db)}


@app.post("/api/admin/logout")
async def admin_logout(request: Request, response: Response) -> dict[str, bool]:
    session = getattr(request.state, "admin_session", None)
    if session:
        db.revoke_admin_session(session["id"])
    clear_admin_session_cookie(request, response)
    return {"ok": True}


@app.post("/api/admin/password")
async def admin_change_password(
    payload: AdminPasswordChangeRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    _require_admin(request)
    if admin_password_source(db) == "env":
        raise HTTPException(
            status_code=400,
            detail="Admin password is controlled by ADMIN_PASSWORD in .env.",
        )
    if not verify_admin_password(db, payload.current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    set_db_admin_password(db, payload.new_password)
    db.revoke_all_admin_sessions()
    create_admin_session_cookie(db, request, response)
    return {"ok": True}


@app.get("/api/admin/settings")
async def get_admin_settings(request: Request) -> dict[str, Any]:
    _require_admin(request)
    return _serialize_settings(include_admin=True)


@app.put("/api/admin/settings")
async def update_admin_settings(
    payload: AppSettingsUpdate,
    request: Request,
) -> dict[str, Any]:
    _require_admin(request)
    data = payload.model_dump(exclude_unset=True)
    _apply_settings_update(data)
    return _serialize_settings(include_admin=True)


# ---------- Frontend ----------


class RevalidatingStaticFiles(StaticFiles):
    """Cache content-hashed Vite bundles forever, revalidate everything else.

    Files emitted by Vite under ``dist/assets/`` carry a content hash in their
    name, so they are safe to cache immutably. Every other static file (icons,
    manifest, service worker) keeps ETag revalidation so updates never go stale.
    """

    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        if response.status_code in (200, 304):
            if path.startswith("dist/assets/"):
                response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
            else:
                response.headers["Cache-Control"] = "no-cache"
        return response


if STATIC_DIR.exists():
    app.mount("/static", RevalidatingStaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(DIST_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/admin")
async def admin_page() -> FileResponse:
    return FileResponse(DIST_DIR / "admin.html", headers={"Cache-Control": "no-cache"})


@app.get("/pair")
async def pair_page(request: Request) -> Response:
    if (
        getattr(request.state, "auth_via", "open") == "device"
        and not request.query_params.get("code")
    ):
        return RedirectResponse(url="/", status_code=302)
    return FileResponse(DIST_DIR / "pair.html", headers={"Cache-Control": "no-cache"})


@app.get("/manifest.json")
async def pwa_manifest() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "manifest.json",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(
        STATIC_DIR / "sw.js",
        media_type="application/javascript",
        headers={"Cache-Control": "no-cache"},
    )
