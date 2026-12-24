"""FastAPI entrypoint for FOIR (Fuck Off I'm Reading)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
import json
import logging
import os
from pathlib import Path
import re
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import Database, USER_SCOPED_SETTING_KEYS, get_effective_setting
from app.models import (
    AcsmAuthorizeRequest,
    AcsmFulfillOut,
    AcsmLinkAccountRequest,
    AcsmLoanActionOut,
    AcsmLoanActionRequest,
    AcsmLoansResponse,
    AcsmStatusOut,
    AdminChangeRequestOut,
    AdminCoverRepairOut,
    AdminCoverRepairRequest,
    AdminDuplicateMergeOut,
    AdminDuplicateMergeRequest,
    AdminFormattingRepairOut,
    AdminFormattingRepairRequest,
    AdminHealthScanRequest,
    AdminLibraryHealthOut,
    AdminNonEnglishRecordRequest,
    AdminNonEnglishRegrabOut,
    AdminPasswordChangeRequest,
    AdminPasswordRequest,
    AdminSeriesGapRepairOut,
    AdminSeriesGapRepairRequest,
    AdminSetupRequest,
    AdminUserCreate,
    AdminUserOut,
    AdminUserUpdate,
    AppSettingsUpdate,
    BookCoverGenerateRequest,
    BookCreate,
    BookEpubQualityResponse,
    BookOut,
    BookUpdate,
    BorrowBoxLoanActionOut,
    BorrowBoxLoansResponse,
    BorrowBoxRenewRequest,
    BorrowBoxStatusOut,
    BuddyReadCreate,
    BuddyReadNoteCreate,
    BuddyReadNoteOut,
    BuddyReadOut,
    BuddyReadUpdate,
    ChangeRequestCreate,
    ChangeRequestDecline,
    ChangeRequestDiffOut,
    ChangeRequestFollowUp,
    ChangeRequestGitActionOut,
    ChangeRequestOut,
    EpubQualityScanResponse,
    EpubRepairResponse,
    FriendFavoriteOut,
    HouseholdOverlapsOut,
    ImportResult,
    MonitoredSeriesCreate,
    MonitoredSeriesOut,
    MonitoredSeriesUpdate,
    PairCodeCreateRequest,
    SelfPairCodeCreateRequest,
    PairRedeemRequest,
    ReaderHighlightCreate,
    ReaderHighlightOut,
    ReaderHighlightUpdate,
    ReaderPackageOut,
    ReadingProgressOut,
    ReadingProgressUpdate,
    RecommendationFeedbackCreate,
    RecommendationJobOut,
    RecommendationRequest,
    RecommendationResponse,
    ReleaseAlertOut,
    ReleaseRadarStatusOut,
    RemovedNonEnglishTitleOut,
    SavedMoodCreate,
    SavedMoodOut,
    SendToKindleRequest,
    SeriesArtGenerateRequest,
    SharedEpubAddRequest,
    SharedEpubOut,
    ShelfType,
    SwipeDeckRequest,
    SwipeDeckResponse,
    SwipeMoodProfileOut,
    SwipeSuperFetchOut,
    SwipeSuperFetchRequest,
    SwipeSynthesizeRequest,
    SwipeVoteRecordRequest,
    TasteProfileOut,
    TasteProfilePreferences,
    TbrPickRequest,
    WatchlistCheckOut,
    WatchlistItemCreate,
    WatchlistItemOut,
    WatchlistItemUpdate,
    WatchlistOverviewOut,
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
    get_series_banner_url,
    maybe_patch_epub_for_book,
    revert_book_cover,
)
from app.services.book_code import code_matches_identifiers, detect_book_code
from app.services.cover_cache import CoverCacheError, get_or_fetch_cached_cover
from app.services.release_radar import check_release_radar, release_radar_scheduler_loop
from app.services.watchlist import (
    _series_key_for,
    build_watchlist_overview,
    check_watchlist,
    decorate_watchlist_item,
    search_watchlist_candidates,
    sync_monitored_series,
    try_download_watchlist_item,
    watchlist_scheduler_loop,
)
from app.services.ebook_library import (
    delete_library_file_for_book,
    delete_saved_epub,
    resolve_book_for_library,
    save_epub_to_library,
    saved_epub_path,
    sync_shared_epubs,
)
from app.services.friend_signals import list_loved_by_friends
from app.services.users import (
    build_admin_user_summary,
    create_reader_user,
    delete_reader_user,
    get_user_db,
    list_all_user_dbs,
    update_reader_user,
)
from app.services.epub_import import import_epub_payloads, scan_epub_folder
from app.services.epub_language import effective_epub_language, epub_matches_language
from app.services.epub_reader import parse_epub_for_reader, sync_highlight_to_clippings
from app.services.buddy_reads import (
    add_buddy_read_note,
    build_household_overlaps,
    join_buddy_read,
    list_household_buddy_reads,
    start_buddy_read,
    update_buddy_read_state,
)
from app.services.library_health import (
    build_library_health_report,
    merge_duplicate_isbn_books,
    quarantine_non_english_epub,
    regrab_english_for_removed_title,
    repair_broken_covers,
    repair_formatting_issues,
    repair_series_gap,
    run_library_health_audit,
)
from app.services.epub_quality import (
    EpubQualityReport,
    analyze_epub_formatting,
    effective_epub_formatting_mode,
    repair_epub_formatting,
)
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
from app.services.kindle_delivery import (
    _sanitize_filename,
    get_kindle_sender_email,
    is_kindle_delivery_configured,
    send_epub_to_kindle,
)
from app.services.matching import match_score, passes_strict_match
from app.services.metadata import _is_same_work, clean_blurb, search_catalog
from app.services.profile import build_taste_profile, compute_trope_counts
from app.services.recommender import (
    enrich_library_books,
    enrich_missing_blurbs_for_db,
    enrich_single_book,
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
    approve_and_dispatch_change_request,
    check_t3_bridge_status,
    create_pending_change_request,
    decline_change_request,
    ensure_plain_summary_for_record,
    get_change_request_diff,
    is_t3_configured,
    merge_change_request_to_main,
    refresh_change_request,
    revert_change_request,
    send_change_request_followup,
    submit_change_request,
)
from app.services.acsm import (
    AcsmAuthError,
    AcsmConfigError,
    AcsmConflictError,
    AcsmError,
    AcsmNotFoundError,
    authorize_acsm_account,
    deauthorize_acsm,
    dismiss_acsm_loan,
    export_acsm_activation_zip,
    export_acsm_encryption_key_der,
    fulfill_acsm_bytes,
    fulfill_borrowbox_loan,
    get_acsm_status,
    get_fulfilled_download,
    import_acsm_activation_zip,
    is_acsm_authorized,
    link_anonymous_acsm_account,
    list_acsm_loans,
    return_acsm_loan,
)
from app.services.borrowbox import (
    BorrowBoxAuthError,
    BorrowBoxConfigError,
    BorrowBoxError,
    borrow_borrowbox_product,
    download_borrowbox_acsm,
    fetch_borrowbox_loans,
    get_borrowbox_status,
    is_borrowbox_account_configured,
    is_borrowbox_configured,
    renew_borrowbox_loan,
    reserve_borrowbox_product,
    return_borrowbox_loan,
    sync_borrowbox_history,
    validate_borrowbox_url,
)
from app.services.zlib_history import DEFAULT_MAX_PAGES, MAX_PAGES_LIMIT, sync_zlib_history
from app.sources.indyreads import normalize_indyreads_url
from app.sources.base import BookQuery
from app.sources.registry import (
    fetch_order_sources,
    find_all_options,
    get_source,
    list_sources_info,
)
from app.sources.libgen import libgen_status
from app.sources.zlib_cli import ZlibCliError, zlib_cli_status

STATIC_DIR = Path(__file__).parent / "static"
DIST_DIR = STATIC_DIR / "dist"
SECRET_KEYS = {
    "openai_api_key",
    "anthropic_api_key",
    "gemini_api_key",
    "hardcover_api_key",
    "opds_password",
    "nightmail_api_key",
    "smtp_password",
    "mirror_cookie",
    "mirror_password",
    "mirror_api_key",
    "t3_bridge_token",
    "borrowbox_pin",
}

READER_PREFERENCE_KEYS = frozenset(
    {
        "reader_name",
        "gift_note",
        "gift_note_from",
        "christmas_greeting_enabled",
        "show_random_clipping",
        "share_favorites_with_friends",
        "share_name_on_favorites",
        "kindle_email",
        "amazon_domain",
        "borrowbox_url",
        "borrowbox_username",
        "borrowbox_pin",
        "indyreads_enabled",
        "indyreads_url",
    }
)

ALL_SETTING_KEYS = [
    "reader_name",
    "gift_note",
    "gift_note_from",
    "christmas_greeting_enabled",
    "show_random_clipping",
    "share_favorites_with_friends",
    "share_name_on_favorites",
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
    "borrowbox_url",
    "borrowbox_username",
    "borrowbox_pin",
    "indyreads_enabled",
    "indyreads_url",
    "epub_language",
    "epub_formatting_check",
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
    "libgen_enabled",
    "libgen_mirrors",
    "libgen_language",
    "web_search_enabled",
    "kindle_email",
    "nightmail_api_key",
    "nightmail_base_url",
    "nightmail_from_email",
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

_ENRICH_IN_FLIGHT: set[tuple[str, int]] = set()


def _hydrate_book_data_from_local_caches(udb: Database, data: dict[str, Any]) -> None:
    """Fill empty blurb/cover/pages/genres from central catalog_books & shared_epubs."""
    title = str(data.get("title") or "").strip()
    author = str(data.get("author") or "").strip()
    isbn = str(data.get("isbn") or "").strip()
    if not title and not isbn:
        return
    need_desc = not str(data.get("description") or "").strip()
    need_cover = not str(data.get("cover_url") or "").strip()
    need_pages = not data.get("page_count")
    need_year = not data.get("published_year")
    need_genres = not (data.get("genres") or [])
    if not (need_desc or need_cover or need_pages or need_year or need_genres):
        return

    sources: list[dict[str, Any]] = []
    try:
        cat = udb.central_db.get_catalog_book(title=title, author=author, isbn=isbn)
        if cat:
            sources.append(cat)
    except Exception:
        pass
    try:
        shared = udb.central_db.find_shared_epub(title=title, author=author, isbn=isbn)
        if shared:
            sources.append(shared)
    except Exception:
        pass

    for src in sources:
        src_title = str(src.get("title") or "").strip()
        src_author = str(src.get("author") or "").strip()
        src_isbn = str(src.get("isbn") or "").strip()
        if not _is_same_work(
            title,
            author,
            src_title,
            src_author,
            requested_isbn=isbn,
            found_isbns=[src_isbn] if src_isbn else (),
        ):
            continue
        if not str(data.get("description") or "").strip() and str(src.get("description") or "").strip():
            data["description"] = clean_blurb(src["description"])
        if not str(data.get("cover_url") or "").strip() and str(src.get("cover_url") or "").strip():
            data["cover_url"] = str(src["cover_url"]).strip()
        if not data.get("page_count") and src.get("page_count"):
            data["page_count"] = src["page_count"]
        if not data.get("published_year") and src.get("published_year"):
            data["published_year"] = src["published_year"]
        if not (data.get("genres") or []) and src.get("genres"):
            data["genres"] = list(src["genres"])[:6]


def _schedule_book_enrichment(udb: Database, book_id: int) -> bool:
    """Kick off non-blocking metadata/blurb enrichment for a single book."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    key = (str(udb.db_path), int(book_id))
    if key in _ENRICH_IN_FLIGHT:
        return False
    _ENRICH_IN_FLIGHT.add(key)

    async def _run() -> None:
        try:
            await enrich_single_book(udb, int(book_id))
        except Exception as exc:
            logger.debug("Background enrichment failed for book %s: %s", book_id, exc)
        finally:
            _ENRICH_IN_FLIGHT.discard(key)

    loop.create_task(_run())
    return True


def _schedule_missing_blurbs_for_db(udb: Database, *, limit: int = 25) -> None:
    """Schedule background blurb enrichment for newly imported books missing descriptions."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return

    async def _run() -> None:
        try:
            await enrich_missing_blurbs_for_db(
                udb, max_books=limit, reset_missing_once=False
            )
        except Exception as exc:
            logger.debug("Background blurb backfill failed: %s", exc)

    loop.create_task(_run())


async def _startup_blurb_backfill_loop(
    db_provider: Callable[[], list[Database]],
) -> None:
    """Gentle startup backfill that heals TBR & library books missing blurbs."""
    try:
        await asyncio.sleep(5.0)
        dbs = db_provider()
        # Pass 1: heal Currently Reading & TBR across every reader first so active shelves are instant
        for user_db in dbs:
            try:
                res = await enrich_missing_blurbs_for_db(
                    user_db,
                    max_books=40,
                    reset_missing_once=True,
                    shelves=("currently-reading", "to-read"),
                )
                if res["checked"] > 0:
                    logger.info(
                        "Startup TBR blurb backfill (%s): checked=%s enriched=%s remaining=%s",
                        user_db.db_path.name,
                        res["checked"],
                        res["enriched"],
                        res["remaining"],
                    )
            except Exception as exc:
                logger.warning("Startup TBR blurb backfill failed: %s", exc)

        # Pass 2: gently backfill remaining shelves
        for user_db in dbs:
            try:
                res = await enrich_missing_blurbs_for_db(
                    user_db,
                    max_books=60,
                    reset_missing_once=True,
                )
                if res["checked"] > 0:
                    logger.info(
                        "Startup library blurb backfill (%s): checked=%s enriched=%s remaining=%s",
                        user_db.db_path.name,
                        res["checked"],
                        res["enriched"],
                        res["remaining"],
                    )
            except Exception as exc:
                logger.warning("Startup library blurb backfill failed: %s", exc)
    except asyncio.CancelledError:
        return


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    central = _central_db()
    for _user, udb in list_all_user_dbs(central):
        mark_interrupted_recommendation_jobs(udb)
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        try:
            sync_shared_epubs(central)
        except Exception as exc:
            logger.warning("Shared EPUB startup sync failed: %s", exc)
    pool_task: asyncio.Task[Any] | None = None
    radar_task: asyncio.Task[Any] | None = None
    watchlist_task: asyncio.Task[Any] | None = None
    blurb_task: asyncio.Task[Any] | None = None
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        db_provider = lambda: [udb for _, udb in list_all_user_dbs(_central_db())]
        pool_task = asyncio.create_task(swipe_pool_scheduler_loop(db_provider))
        radar_task = asyncio.create_task(release_radar_scheduler_loop(db_provider))
        watchlist_task = asyncio.create_task(watchlist_scheduler_loop(db_provider))
        blurb_task = asyncio.create_task(_startup_blurb_backfill_loop(db_provider))
    try:
        yield
    finally:
        for task in (pool_task, radar_task, watchlist_task, blurb_task):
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

_current_user_db: ContextVar[Database | None] = ContextVar("foir_current_user_db", default=None)


def _central_db() -> Database:
    return db


def _user_db() -> Database:
    return _current_user_db.get() or db


def _current_user(request: Request) -> dict[str, Any]:
    user = getattr(request.state, "current_user", None)
    if isinstance(user, dict):
        return user
    return _central_db().ensure_primary_user()


def _sync_book_to_catalog_safe(udb: Database, book: dict[str, Any] | None) -> None:
    """Best-effort copy of a richly described book into the shared catalog cache."""
    if not book:
        return
    if not (
        str(book.get("cover_url") or "").strip()
        or str(book.get("description") or "").strip()
    ):
        return
    try:
        udb.central_db.upsert_catalog_book(
            {
                "title": book.get("title") or "",
                "author": book.get("author") or "",
                "isbn": book.get("isbn") or "",
                "cover_url": book.get("cover_url") or "",
                "description": book.get("description") or "",
                "published_year": book.get("published_year"),
                "page_count": book.get("page_count"),
                "genres": book.get("genres") or [],
                "tropes": book.get("tropes") or [],
                "series_name": book.get("series_name") or "",
                "series_position": book.get("series_position"),
                "series_id": book.get("series_id"),
                "series_total": book.get("series_total"),
                "verified": bool(
                    book.get("cover_url") or book.get("description")
                ),
                "source": "library",
            }
        )
    except Exception:
        pass


def _sync_library_to_catalog_safe(udb: Database) -> None:
    try:
        for book in udb.list_books(limit=10000):
            if str(book.get("cover_url") or "").strip() or str(
                book.get("description") or ""
            ).strip():
                _sync_book_to_catalog_safe(udb, book)
    except Exception:
        pass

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
    if is_admin_password_configured(_central_db()) and not _is_admin_authenticated(request):
        raise HTTPException(status_code=401, detail="Admin authentication required.")


def _require_admin_or_primary(request: Request) -> None:
    _require_admin_if_configured(request)
    user = _current_user(request)
    if not user.get("is_primary") and not _is_admin_authenticated(request):
        raise HTTPException(
            status_code=403,
            detail="Only the primary reader or admin can manage devices and readers.",
        )


@app.middleware("http")
async def device_auth_middleware(request: Request, call_next):
    central = _central_db()
    request.state.paired_device = None
    request.state.admin_session = verify_admin_session(central, request)
    request.state.auth_via = "open"

    device, raw_token, should_refresh = verify_request_device(central, request)
    if device:
        request.state.paired_device = device
        request.state.auth_via = "device"
    elif request.state.admin_session:
        request.state.auth_via = "admin"

    if device:
        current_user = central.get_user(int(device.get("user_id") or 1)) or central.ensure_primary_user()
    else:
        current_user = central.ensure_primary_user()
    request.state.current_user = current_user
    udb = get_user_db(central, int(current_user["id"]))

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

    token = _current_user_db.set(udb)
    try:
        response = await call_next(request)
    finally:
        _current_user_db.reset(token)
    if device and raw_token and should_refresh:
        set_device_cookie(response, request, raw_token)
    return response


@app.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    if getattr(request.state, "auth_via", "open") == "unauthenticated":
        return {"status": "ok"}
    central = _central_db()
    return {
        "status": "ok",
        "app": settings.app_name,
        "llm_provider": resolve_llm_provider(central),
        "hardcover_configured": is_hardcover_configured(central),
        "sources": list_sources_info(central),
        "device_auth_enabled": settings.device_auth_enabled,
    }


# ---------- Device Pairing & Auth ----------

@app.get("/api/auth/status")
async def auth_status(request: Request) -> dict[str, Any]:
    via = getattr(request.state, "auth_via", "open")
    device = getattr(request.state, "paired_device", None)
    authenticated = (not settings.device_auth_enabled) or via in ("device", "localhost")
    user = _current_user(request) if authenticated else None
    return {
        "auth_enabled": settings.device_auth_enabled,
        "authenticated": authenticated,
        "via": via,
        "device": device,
        "user": (
            {
                "id": int(user["id"]),
                "slug": user.get("slug") or "",
                "display_name": user.get("display_name") or "",
                "is_primary": bool(user.get("is_primary")),
                "change_requests_require_approval": bool(
                    user.get("change_requests_require_approval")
                ),
                "daily_auto_fetch_limit": int(
                    user.get("daily_auto_fetch_limit", 0 if user.get("is_primary") else 3)
                ),
                "created_at": user.get("created_at") or "",
                "updated_at": user.get("updated_at") or "",
            }
            if user
            else None
        ),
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
        _central_db(),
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
    target_user = _central_db().get_user(int(device.get("user_id") or 1))
    return {
        "ok": True,
        "device": device,
        "user": {
            "id": int(target_user["id"]),
            "slug": target_user.get("slug") or "",
            "display_name": target_user.get("display_name") or "",
            "is_primary": bool(target_user.get("is_primary")),
            "change_requests_require_approval": bool(
                target_user.get("change_requests_require_approval")
            ),
        } if target_user else None,
        "session_days": settings.device_session_days,
    }


@app.post("/api/auth/logout")
async def logout_device(request: Request, response: Response) -> dict[str, bool]:
    device = getattr(request.state, "paired_device", None)
    if device:
        _central_db().revoke_paired_device(device["id"])
    clear_device_cookie(response, request)
    return {"ok": True}


@app.get("/api/auth/devices")
async def list_devices(request: Request) -> dict[str, Any]:
    _require_admin_or_primary(request)
    central = _central_db()
    current = getattr(request.state, "paired_device", None)
    return {
        "auth_enabled": settings.device_auth_enabled,
        "session_days": settings.device_session_days,
        "public_url": settings.public_url.rstrip("/"),
        "current_device_id": current["id"] if current else None,
        "devices": central.list_paired_devices(),
        "active_codes": central.list_active_pair_codes(),
    }


@app.post("/api/auth/self-pair-code")
async def create_self_pair_code_endpoint(
    request: Request,
    payload: SelfPairCodeCreateRequest | None = None,
) -> dict[str, Any]:
    """Mint a short-lived, single-use code strictly for the signed-in reader.

    Lets a reader who already paired in a mobile browser (especially iOS Safari,
    whose cookies are isolated from Home Screen PWAs) transfer their session to
    the installed Home Screen app without needing an admin.
    """
    via = getattr(request.state, "auth_via", "open")
    if settings.device_auth_enabled and via not in ("device", "localhost", "admin"):
        raise HTTPException(
            status_code=401,
            detail="Sign in or pair this device first.",
        )
    central = _central_db()
    user = _current_user(request)
    label = ((payload.label if payload else "") or "Home Screen app").strip() or "Home Screen app"
    created = generate_pair_code(
        central,
        label=label,
        ttl_minutes=15,
        user_id=int(user["id"]),
    )
    created["user_name"] = user.get("display_name") or ""
    base = settings.public_url.rstrip("/") or str(request.base_url).rstrip("/")
    created["pair_url"] = f"{base}/pair?code={created['code']}"
    return created


@app.post("/api/auth/pair-codes")
async def create_pair_code_endpoint(
    payload: PairCodeCreateRequest,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    central = _central_db()
    target_user = central.get_user(payload.user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="Reader not found")
    created = generate_pair_code(
        central,
        label=payload.label,
        ttl_minutes=payload.ttl_minutes,
        user_id=payload.user_id,
    )
    created["user_name"] = target_user.get("display_name") or ""
    base = settings.public_url.rstrip("/") or str(request.base_url).rstrip("/")
    created["pair_url"] = f"{base}/pair?code={created['code']}"
    return created


@app.delete("/api/auth/pair-codes/{code_id}")
async def delete_pair_code(code_id: int, request: Request) -> dict[str, bool]:
    _require_admin_or_primary(request)
    if not _central_db().revoke_pair_code(code_id):
        raise HTTPException(status_code=404, detail="Pairing code not found")
    return {"deleted": True}


@app.delete("/api/auth/devices/{device_id}")
async def delete_paired_device(device_id: int, request: Request) -> dict[str, bool]:
    _require_admin_or_primary(request)
    if not _central_db().revoke_paired_device(device_id):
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
    udb = _user_db()
    return udb.list_books(
        shelf=shelf,
        search=search,
        sort=sort,
        tag=tag or None,
        book_format=book_format or None,
    )


@app.get("/api/books/tags")
async def list_book_tags() -> list[dict[str, Any]]:
    """Return all custom shelf tags with book counts."""
    return _user_db().list_custom_tags()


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
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return udb.list_clippings_for_book(book["title"], book.get("author") or "")


@app.get("/api/tropes/counts")
async def get_trope_counts() -> dict[str, Any]:
    """Per-tag counts of library books, for the "(n)" on each trope chip."""
    return compute_trope_counts(_user_db())


@app.post("/api/books", response_model=BookOut)
async def add_book(payload: BookCreate) -> dict[str, Any]:
    udb = _user_db()
    data = payload.model_dump()
    if data.get("author"):
        data["author"] = normalize_author(data["author"])
    if not (data.get("series_name") or "").strip():
        parsed_name, parsed_pos = parse_series_from_title(data.get("title") or "")
        if parsed_name:
            data["series_name"] = parsed_name
            if data.get("series_position") is None:
                data["series_position"] = parsed_pos
    _hydrate_book_data_from_local_caches(udb, data)
    book, _ = udb.upsert_book(data)
    udb.reconcile_release_alerts_with_library()
    _sync_book_to_catalog_safe(udb, book)
    if not (book.get("description") or "").strip():
        _schedule_book_enrichment(udb, int(book["id"]))
    return book


# ---------- Release Radar Notifications ----------

@app.get("/api/releases", response_model=ReleaseRadarStatusOut)
async def list_release_alerts(
    include_dismissed: bool = Query(default=False),
) -> dict[str, Any]:
    udb = _user_db()
    udb.reconcile_release_alerts_with_library()
    overrides = udb.get_settings_overrides()
    return {
        "unread_count": udb.count_unread_release_alerts(),
        "last_checked_at": overrides.get("release_radar_last_checked_at") or "",
        "alerts": udb.list_release_alerts(include_dismissed=include_dismissed),
    }


@app.post("/api/releases/check")
async def trigger_release_radar_check() -> dict[str, Any]:
    udb = _user_db()
    summary = await check_release_radar(udb)
    summary["alerts"] = udb.list_release_alerts(include_dismissed=False)
    return summary


@app.post("/api/releases/mark-seen")
async def mark_release_alerts_seen() -> dict[str, Any]:
    udb = _user_db()
    marked = udb.mark_release_alerts_seen()
    return {"marked": marked, "unread_count": udb.count_unread_release_alerts()}


@app.post("/api/releases/{alert_id}/dismiss", response_model=ReleaseAlertOut)
async def dismiss_release_alert(alert_id: int) -> dict[str, Any]:
    updated = _user_db().update_release_alert_status(alert_id, "dismissed")
    if not updated:
        raise HTTPException(status_code=404, detail="Release alert not found")
    return updated


@app.post("/api/releases/{alert_id}/add-tbr")
async def add_release_alert_to_tbr(alert_id: int) -> dict[str, Any]:
    udb = _user_db()
    alert = udb.get_release_alert(alert_id)
    if not alert:
        raise HTTPException(status_code=404, detail="Release alert not found")
    alert_book_data: dict[str, Any] = {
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
    _hydrate_book_data_from_local_caches(udb, alert_book_data)
    book, _ = udb.upsert_book(alert_book_data)
    _sync_book_to_catalog_safe(udb, book)
    if not (book.get("description") or "").strip():
        _schedule_book_enrichment(udb, int(book["id"]))
    updated = udb.update_release_alert_status(alert_id, "added")
    return {"book": book, "alert": updated}


# ---------- Watch List & Monitored Series ----------

@app.get("/api/watchlist", response_model=WatchlistOverviewOut)
async def get_watchlist() -> dict[str, Any]:
    return build_watchlist_overview(_user_db())


@app.get("/api/watchlist/search")
async def search_watchlist_books(
    q: str = Query(..., min_length=1),
    limit: int = Query(default=8, ge=1, le=20),
) -> list[dict[str, Any]]:
    return await search_watchlist_candidates(_user_db(), q, limit=limit)


@app.post("/api/watchlist/items", response_model=WatchlistItemOut)
async def add_watchlist_item(payload: WatchlistItemCreate) -> dict[str, Any]:
    udb = _user_db()
    data = payload.model_dump()
    if data.get("author"):
        data["author"] = normalize_author(data["author"])
    if not (data.get("series_name") or "").strip():
        parsed_name, parsed_pos = parse_series_from_title(data.get("title") or "")
        if parsed_name:
            data["series_name"] = parsed_name
            if data.get("series_position") is None:
                data["series_position"] = parsed_pos

    # If the book is already in the library, link it (and mark downloaded if it already has an EPUB)
    existing_book = udb.find_book_by_title_author(data["title"], data.get("author") or "")
    if not existing_book and data.get("isbn"):
        existing_book = udb.find_book_by_isbn(data["isbn"])
    if existing_book:
        data["book_id"] = existing_book["id"]
        if existing_book.get("has_epub"):
            data["status"] = "downloaded"
            data["downloaded_at"] = existing_book.get("epub_saved_at") or ""
            data["last_check_note"] = "Already in library with EPUB"

    item, _ = udb.upsert_watchlist_item(data, revive_dismissed=True)
    return decorate_watchlist_item(item)


@app.patch("/api/watchlist/items/{item_id}", response_model=WatchlistItemOut)
async def update_watchlist_item_endpoint(
    item_id: int, payload: WatchlistItemUpdate
) -> dict[str, Any]:
    udb = _user_db()
    patch = payload.model_dump(exclude_unset=True)
    if patch.get("author"):
        patch["author"] = normalize_author(patch["author"])
    updated = udb.update_watchlist_item(item_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="Watched book not found")
    return decorate_watchlist_item(updated)


@app.delete("/api/watchlist/items/{item_id}")
async def delete_watchlist_item_endpoint(item_id: int) -> dict[str, bool]:
    if not _user_db().delete_watchlist_item(item_id, soft_if_monitored=True):
        raise HTTPException(status_code=404, detail="Watched book not found")
    return {"deleted": True}


@app.post("/api/watchlist/items/{item_id}/download")
async def download_watchlist_item_now(item_id: int) -> dict[str, Any]:
    udb = _user_db()
    item = udb.get_watchlist_item(item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Watched book not found")
    return await try_download_watchlist_item(udb, item)


@app.post("/api/watchlist/series")
async def add_monitored_series(payload: MonitoredSeriesCreate) -> dict[str, Any]:
    udb = _user_db()
    series_name = payload.series_name.strip()
    series_key = _series_key_for(series_name)
    author = normalize_author(payload.author) if payload.author else ""
    series_id = payload.series_id
    cover_url = payload.cover_url.strip()

    # Fill missing author / series_id / cover from owned books in this series
    all_books = udb.list_books(limit=5000)
    matching = [
        b
        for b in all_books
        if _series_key_for(b.get("series_name") or "") == series_key
        or (series_id is not None and b.get("series_id") == series_id)
    ]
    if matching:
        if not author:
            author = next((b["author"] for b in matching if b.get("author")), "")
        if series_id is None:
            series_id = next((b["series_id"] for b in matching if b.get("series_id")), None)
        if not cover_url:
            cover_url = next((b["cover_url"] for b in matching if b.get("cover_url")), "")

    series_row, _ = udb.upsert_monitored_series(
        {
            "series_key": series_key,
            "series_name": series_name,
            "author": author,
            "series_id": series_id,
            "cover_url": cover_url,
            "auto_download": payload.auto_download,
            "include_novellas": payload.include_novellas,
        }
    )

    added_books = 0
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            sync_res = await sync_monitored_series(
                udb, series_row, client=client, force_refresh=False
            )
            series_row = sync_res["series"]
            added_books = int(sync_res.get("added_books") or 0)
    except Exception as exc:
        logger.warning("Initial monitored series sync failed for %r: %s", series_name, exc)

    overview = build_watchlist_overview(udb)
    decorated = next(
        (s for s in overview["monitored_series"] if s["id"] == series_row["id"]),
        series_row,
    )
    return {
        "series": decorated,
        "added_books": added_books,
        "overview": overview,
    }


@app.patch("/api/watchlist/series/{series_row_id}", response_model=MonitoredSeriesOut)
async def update_monitored_series_endpoint(
    series_row_id: int, payload: MonitoredSeriesUpdate
) -> dict[str, Any]:
    udb = _user_db()
    patch = payload.model_dump(exclude_unset=True)
    updated = udb.update_monitored_series(series_row_id, patch)
    if not updated:
        raise HTTPException(status_code=404, detail="Monitored series not found")
    # Propagate auto_download change to pending series-tracked books
    if "auto_download" in patch and patch["auto_download"] is not None:
        for item in udb.list_watchlist_items(include_dismissed=False):
            if item.get("monitored_series_id") == series_row_id and item.get("status") == "watching":
                udb.update_watchlist_item(item["id"], {"auto_download": bool(patch["auto_download"])})
    overview = build_watchlist_overview(udb)
    decorated = next(
        (s for s in overview["monitored_series"] if s["id"] == series_row_id),
        updated,
    )
    return decorated


@app.delete("/api/watchlist/series/{series_row_id}")
async def delete_monitored_series_endpoint(series_row_id: int) -> dict[str, bool]:
    if not _user_db().delete_monitored_series(series_row_id):
        raise HTTPException(status_code=404, detail="Monitored series not found")
    return {"deleted": True}


@app.post("/api/watchlist/check", response_model=WatchlistCheckOut)
async def trigger_watchlist_check() -> dict[str, Any]:
    return await check_watchlist(
        _user_db(), force_series_refresh=True, force_download_check=True
    )


@app.patch("/api/books/{book_id}", response_model=BookOut)
async def update_book(book_id: int, payload: BookUpdate) -> dict[str, Any]:
    udb = _user_db()
    patch_data = payload.model_dump(exclude_unset=True)
    updated = udb.update_book(book_id, patch_data)
    if not updated:
        raise HTTPException(status_code=404, detail="Book not found")
    _sync_book_to_catalog_safe(udb, updated)
    if "progress_pct" in patch_data or patch_data.get("shelf") == "read":
        try:
            _central_db().sync_buddy_read_member_progress(
                user_id=udb.user_id,
                book_id=book_id,
                title=str(updated.get("title") or ""),
                author=str(updated.get("author") or ""),
                progress_pct=100 if updated.get("shelf") == "read" else int(updated.get("progress_pct") or 0),
                finished=(updated.get("shelf") == "read"),
            )
        except Exception:
            pass
    return updated


@app.delete("/api/books/{book_id}")
async def delete_book(book_id: int) -> dict[str, bool]:
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    delete_library_file_for_book(book, db=udb)
    udb.delete_book(book_id)
    return {"deleted": True}


@app.get("/api/books/{book_id}/epub")
async def download_book_epub(book_id: int) -> FileResponse:
    """Download a book's stored EPUB from the local library."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book or not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        udb.clear_book_epub(book_id)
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


@app.get("/api/books/{book_id}/reader/package", response_model=ReaderPackageOut)
async def get_book_reader_package(book_id: int) -> dict[str, Any]:
    """Return a sanitized, offline-cacheable EPUB chapter package with progress & highlights."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        udb.clear_book_epub(book_id)
        raise HTTPException(
            status_code=404,
            detail="The saved EPUB file is missing from the books directory.",
        )
    epub_bytes = await asyncio.to_thread(path.read_bytes)
    try:
        parsed = await asyncio.to_thread(
            parse_epub_for_reader,
            epub_bytes,
            fallback_title=str(book.get("title") or ""),
            fallback_author=str(book.get("author") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    progress = udb.get_reading_progress(book_id)
    highlights = udb.list_reader_highlights(book_id=book_id, limit=500)
    return {
        "book_id": book_id,
        "title": str(book.get("title") or parsed["title"]),
        "author": str(book.get("author") or parsed["author"]),
        "cover_url": str(book.get("cover_url") or ""),
        "language": str(parsed.get("language") or ""),
        "epub_filename": str(book.get("epub_filename") or path.name),
        "epub_saved_at": str(book.get("epub_saved_at") or ""),
        "total_words": int(parsed["total_words"]),
        "total_chapters": int(parsed["total_chapters"]),
        "est_total_minutes": int(parsed["est_total_minutes"]),
        "toc": parsed["toc"],
        "chapters": parsed["chapters"],
        "progress": progress,
        "highlights": highlights,
    }


@app.get("/api/books/{book_id}/reader/progress", response_model=ReadingProgressOut)
async def get_book_reader_progress(book_id: int) -> dict[str, Any]:
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    progress = udb.get_reading_progress(book_id)
    if progress is None:
        return {
            "book_id": book_id,
            "chapter_index": 0,
            "chapter_href": "",
            "chapter_title": "",
            "scroll_ratio": 0.0,
            "percent": float(book.get("progress_pct") or 0),
            "anchor": "",
            "font_size": 18,
            "theme": "inherit",
            "reading_seconds": 0,
            "updated_at": "",
        }
    return progress


@app.put("/api/books/{book_id}/reader/progress", response_model=ReadingProgressOut)
async def save_book_reader_progress(
    book_id: int, payload: ReadingProgressUpdate
) -> dict[str, Any]:
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    saved = udb.upsert_reading_progress(
        book_id,
        chapter_index=payload.chapter_index,
        chapter_href=payload.chapter_href,
        chapter_title=payload.chapter_title,
        scroll_ratio=payload.scroll_ratio,
        percent=payload.percent,
        anchor=payload.anchor,
        font_size=payload.font_size,
        theme=payload.theme,
        add_reading_seconds=payload.add_reading_seconds,
    )
    try:
        _central_db().sync_buddy_read_member_progress(
            user_id=udb.user_id,
            book_id=book_id,
            title=str(book.get("title") or ""),
            author=str(book.get("author") or ""),
            progress_pct=int(round(float(saved.get("percent") or 0))),
            current_chapter=str(saved.get("chapter_title") or ""),
            finished=float(saved.get("percent") or 0) >= 99.5,
        )
    except Exception:
        pass
    return saved


@app.get("/api/highlights", response_model=list[ReaderHighlightOut])
async def list_all_highlights(
    limit: int = Query(default=100, ge=1, le=500),
) -> list[dict[str, Any]]:
    return _user_db().list_reader_highlights(limit=limit)


@app.get("/api/books/{book_id}/highlights", response_model=list[ReaderHighlightOut])
async def list_book_highlights(book_id: int) -> list[dict[str, Any]]:
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return udb.list_reader_highlights(book_id=book_id, limit=500)


@app.post(
    "/api/books/{book_id}/highlights",
    response_model=ReaderHighlightOut,
    status_code=201,
)
async def create_book_highlight(
    book_id: int, payload: ReaderHighlightCreate
) -> dict[str, Any]:
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    created = udb.create_reader_highlight(
        book_id=book_id,
        book_title=str(book.get("title") or ""),
        book_author=str(book.get("author") or ""),
        chapter_index=payload.chapter_index,
        chapter_title=payload.chapter_title,
        quote=payload.quote,
        note=payload.note,
        color=payload.color,
        mood_tags=payload.mood_tags,
        anchor=payload.anchor,
    )
    try:
        sync_highlight_to_clippings(
            udb,
            book_title=str(book.get("title") or ""),
            book_author=str(book.get("author") or ""),
            quote=created["quote"],
            chapter_title=created.get("chapter_title") or "",
        )
    except Exception:
        pass
    return created


@app.patch(
    "/api/books/{book_id}/highlights/{highlight_id}",
    response_model=ReaderHighlightOut,
)
async def update_book_highlight(
    book_id: int, highlight_id: int, payload: ReaderHighlightUpdate
) -> dict[str, Any]:
    udb = _user_db()
    existing = udb.get_reader_highlight(highlight_id)
    if not existing or int(existing["book_id"]) != int(book_id):
        raise HTTPException(status_code=404, detail="Highlight not found")
    updated = udb.update_reader_highlight(
        highlight_id,
        note=payload.note,
        color=payload.color,
        mood_tags=payload.mood_tags,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Highlight not found")
    return updated


@app.delete("/api/books/{book_id}/highlights/{highlight_id}")
async def delete_book_highlight(book_id: int, highlight_id: int) -> dict[str, bool]:
    udb = _user_db()
    existing = udb.get_reader_highlight(highlight_id)
    if not existing or int(existing["book_id"]) != int(book_id):
        raise HTTPException(status_code=404, detail="Highlight not found")
    udb.delete_reader_highlight(highlight_id)
    return {"deleted": True}


@app.post("/api/books/{book_id}/send-to-kindle")
async def send_saved_book_to_kindle(book_id: int) -> dict[str, Any]:
    """Send a library book's already-saved EPUB straight to the reader's Kindle."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book or not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        udb.clear_book_epub(book_id)
        raise HTTPException(
            status_code=404,
            detail="The saved EPUB file is missing from the books directory.",
        )
    epub_bytes = await asyncio.to_thread(path.read_bytes)
    try:
        return await send_epub_to_kindle(
            udb,
            epub_bytes=epub_bytes,
            title=str(book.get("title") or "").strip() or path.stem,
            author=str(book.get("author") or "").strip(),
            filename=book.get("epub_filename") or path.name,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/books/{book_id}/epub")
async def delete_book_epub(book_id: int) -> dict[str, bool]:
    """Remove the stored EPUB file but keep the book on its shelf."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    delete_saved_epub(udb, book)
    return {"deleted": True}


@app.get("/api/books/{book_id}/word-stats")
async def get_book_word_stats(book_id: int) -> dict[str, Any]:
    """Return most-mentioned words for a book's saved EPUB, generating on demand if missing."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        return {"has_epub": False, "status": "no_epub", "stats": None}

    stats = udb.get_book_word_stats(book_id)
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
                    udb.set_book_word_stats(book_id, stats)
                except Exception as exc:
                    logger.warning(
                        "Could not backfill per-word counts for book %s: %s", book_id, exc
                    )
        status = "refining" if is_word_analysis_pending(book_id) else "ready"
        return {"has_epub": True, "status": status, "stats": stats}

    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        udb.clear_book_epub(book_id)
        return {"has_epub": False, "status": "no_epub", "stats": None}

    epub_bytes = await asyncio.to_thread(path.read_bytes)
    stats = await asyncio.to_thread(generate_initial_word_stats_sync, udb, book_id, epub_bytes)
    scheduled = schedule_book_word_analysis(udb, book_id)
    return {
        "has_epub": True,
        "status": "refining" if scheduled else "ready",
        "stats": stats,
    }


@app.post("/api/books/{book_id}/word-stats/refresh")
async def refresh_book_word_stats(book_id: int) -> dict[str, Any]:
    """Re-extract and LLM-group most-mentioned words for a book's saved EPUB."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")
    try:
        stats = await analyze_and_save_book_words(udb, book_id, use_llm=True)
    except FileNotFoundError:
        udb.clear_book_epub(book_id)
        raise HTTPException(
            status_code=404,
            detail="The saved EPUB file is missing from the books directory.",
        )
    except Exception as exc:
        raise HTTPException(
            status_code=422, detail=f"Could not analyze EPUB words: {exc}"
        ) from exc
    return {"has_epub": True, "status": "ready", "stats": stats}


@app.get("/api/books/{book_id}/epub/quality", response_model=BookEpubQualityResponse)
async def get_book_epub_quality(
    book_id: int,
    refresh: bool = Query(default=False, description="Force re-analyzing the EPUB file"),
) -> dict[str, Any]:
    """Return formatting quality diagnostics for a book's saved EPUB."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        return {"has_epub": False, "report": None}

    if not refresh:
        cached = udb.get_book_epub_quality(book_id)
        if cached:
            return {"has_epub": True, "report": cached}

    path = saved_epub_path(book.get("epub_path") or "")
    if not path or not path.is_file():
        udb.clear_book_epub(book_id)
        return {"has_epub": False, "report": None}

    epub_bytes = await asyncio.to_thread(path.read_bytes)
    report = (await asyncio.to_thread(analyze_epub_formatting, epub_bytes)).to_dict()
    udb.set_book_epub_quality(book_id, report)
    return {"has_epub": True, "report": report}


@app.post("/api/books/{book_id}/epub/repair", response_model=EpubRepairResponse)
async def repair_book_epub(book_id: int) -> dict[str, Any]:
    """Apply safe deterministic reflow repairs to a book's saved EPUB."""
    udb = _user_db()
    book = udb.get_book(book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if not book.get("has_epub"):
        raise HTTPException(status_code=404, detail="No saved EPUB for this book.")

    rel_path = (book.get("epub_path") or "").strip()
    path = saved_epub_path(rel_path)
    if not path or not path.is_file():
        udb.clear_book_epub(book_id)
        raise HTTPException(
            status_code=404,
            detail="The saved EPUB file is missing from the books directory.",
        )

    epub_bytes = await asyncio.to_thread(path.read_bytes)
    repaired_bytes, result = await asyncio.to_thread(repair_epub_formatting, epub_bytes)
    if result.repaired:
        temp_path = path.with_name(f".{path.name}.repair.part")
        try:
            await asyncio.to_thread(temp_path.write_bytes, repaired_bytes)
            os.replace(temp_path, path)
        finally:
            if temp_path.exists():
                temp_path.unlink(missing_ok=True)

        after_dict = result.after.to_dict() if result.after else analyze_epub_formatting(repaired_bytes).to_dict()
        if result.before:
            _central_db().record_epub_quality_history(
                user_id=udb.user_id,
                book_id=book_id,
                book_title=str(book.get("title") or ""),
                epub_path=rel_path,
                score=result.before.score,
                status=result.before.status,
                event_type="scan",
                issues=list(result.before.issues[:4]),
            )
        udb.set_book_epub_quality(book_id, after_dict, event_type="repair")
        # Keep cached quality in sync for any other reader linked to the same shared file.
        central = _central_db()
        for _u, other_db in list_all_user_dbs(central):
            if other_db.db_path != udb.db_path:
                other_db.set_epub_quality_by_path(rel_path, after_dict)
        central.upsert_shared_epub(
            {
                "rel_path": rel_path,
                "title": str(book.get("title") or ""),
                "author": str(book.get("author") or ""),
                "size_bytes": len(repaired_bytes),
            }
        )
        await asyncio.to_thread(generate_initial_word_stats_sync, udb, book_id, repaired_bytes)

    updated_book = udb.get_book(book_id)
    payload = result.to_dict()
    payload["book"] = updated_book
    return payload


@app.post("/api/books/epub-quality/scan", response_model=EpubQualityScanResponse)
async def scan_library_epub_quality(
    refresh: bool = Query(default=False, description="Re-scan EPUBs that already have a cached report"),
) -> dict[str, Any]:
    """Audit formatting quality across all saved EPUBs in this reader's library."""
    udb = _user_db()
    books_with_epub = udb.list_books(shelf="downloaded", limit=5000)

    scanned = 0
    cached_hits = 0
    ok_count = 0
    warning_count = 0
    poor_count = 0
    flagged: list[dict[str, Any]] = []

    for book in books_with_epub:
        book_id = int(book["id"])
        rel_path = (book.get("epub_path") or "").strip()
        path = saved_epub_path(rel_path)
        if not path or not path.is_file():
            continue

        report: dict[str, Any] | None = None
        if not refresh:
            report = udb.get_book_epub_quality(book_id)
        if report is not None:
            cached_hits += 1
        else:
            try:
                epub_bytes = await asyncio.to_thread(path.read_bytes)
                report = (await asyncio.to_thread(analyze_epub_formatting, epub_bytes)).to_dict()
                udb.set_book_epub_quality(book_id, report)
                scanned += 1
            except Exception as exc:
                logger.warning("EPUB quality scan failed for book %s: %s", book_id, exc)
                continue

        status = str(report.get("status") or "ok")
        score = int(report.get("score") if report.get("score") is not None else 100)
        if status == "poor":
            poor_count += 1
        elif status == "warning":
            warning_count += 1
        else:
            ok_count += 1

        if status != "ok":
            flagged.append(
                {
                    "book_id": book_id,
                    "title": str(book.get("title") or ""),
                    "author": str(book.get("author") or ""),
                    "epub_filename": str(book.get("epub_filename") or path.name),
                    "status": status,
                    "score": score,
                    "repairable": bool(report.get("repairable")),
                    "issues": [str(i) for i in (report.get("issues") or [])[:4]],
                }
            )

    flagged.sort(key=lambda item: (item["score"], item["title"].lower()))
    return {
        "total_epubs": scanned + cached_hits,
        "scanned": scanned,
        "cached": cached_hits,
        "ok_count": ok_count,
        "warning_count": warning_count,
        "poor_count": poor_count,
        "flagged": flagged,
    }


@app.get("/api/catalog/search")
async def catalog_search(
    q: str = Query(..., min_length=1),
    limit: int = Query(default=8, ge=1, le=20),
) -> list[dict[str, Any]]:
    udb = _user_db()
    hits = await search_catalog(q, limit=limit)
    for hit in hits:
        existing = udb.find_book_by_title_author(hit.get("title", ""), hit.get("author", ""))
        if not existing and hit.get("isbn"):
            existing = udb.find_book_by_isbn(hit["isbn"])
        if existing:
            hit["library_book_id"] = existing["id"]
            hit["library_shelf"] = existing["shelf"]
            hit["has_epub"] = bool(existing.get("has_epub"))
        watched = udb.find_watchlist_item_by_title_author(hit.get("title", ""), hit.get("author", ""))
        if watched:
            hit["in_watchlist"] = True
            hit["watchlist_id"] = watched["id"]
            hit["watchlist_status"] = watched["status"]
    return hits


@app.post("/api/books/enrich")
async def enrich_books(
    limit: int = Query(default=20, ge=1, le=50),
    retry: bool = Query(default=False),
) -> dict[str, int]:
    return await enrich_library_books(_user_db(), limit=limit, retry=retry)


@app.post("/api/books/{book_id}/enrich", response_model=BookOut)
async def enrich_single_library_book(book_id: int) -> dict[str, Any]:
    """On-demand metadata & blurb lookup for one library book."""
    udb = _user_db()
    updated, _ = await enrich_single_book(udb, book_id, force=True)
    if not updated:
        raise HTTPException(status_code=404, detail="Book not found")
    return updated


@app.post("/api/books/detect-series")
async def detect_series(
    limit: int = Query(default=25, ge=1, le=50),
    retry: bool = Query(default=False),
) -> dict[str, Any]:
    return await detect_library_series(_user_db(), limit=limit, retry=retry)


@app.get("/api/series")
async def list_series(
    shelf: str = Query(default="all"),
) -> list[dict[str, Any]]:
    return build_series_overview(_user_db(), shelf=shelf)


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
            _user_db(),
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
        return await generate_series_banners_batch(_user_db(), limit=limit)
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
            _user_db(),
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
        return revert_book_cover(_user_db(), book_id)
    except ArtworkError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/series/catalog")
async def series_catalog(
    name: str = Query(..., min_length=1),
    series_id: int | None = Query(default=None),
) -> dict[str, Any]:
    udb = _user_db()
    catalog = await get_or_fetch_series_catalog(udb, name, series_id=series_id)
    all_books = udb.list_books(limit=5000)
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
    udb = _user_db()
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    result = import_goodreads_csv(udb, content)
    _sync_library_to_catalog_safe(udb)
    return result


@app.post("/api/import/amazon", response_model=ImportResult)
async def upload_amazon(file: UploadFile = File(...)) -> ImportResult:
    udb = _user_db()
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    result = import_amazon_export(udb, content, filename=file.filename or "amazon_export")
    _sync_library_to_catalog_safe(udb)
    return result


@app.post("/api/import/storygraph", response_model=ImportResult)
async def upload_storygraph(file: UploadFile = File(...)) -> ImportResult:
    udb = _user_db()
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    result = import_storygraph_csv(udb, content)
    _sync_library_to_catalog_safe(udb)
    return result


@app.get("/api/hardcover/status")
async def hardcover_status() -> dict[str, Any]:
    return await test_hardcover_connection(_user_db())


@app.post("/api/import/hardcover", response_model=ImportResult)
async def import_hardcover() -> ImportResult:
    udb = _user_db()
    try:
        result = await sync_hardcover_library(udb)
        _sync_library_to_catalog_safe(udb)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Hardcover sync failed: {exc}") from exc


@app.post("/api/import/clippings", response_model=ImportResult)
async def upload_clippings(file: UploadFile = File(...)) -> ImportResult:
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    return import_kindle_clippings(_user_db(), content)


@app.get("/api/clippings/random")
async def get_random_clipping_endpoint(
    exclude_id: int | None = Query(default=None),
) -> dict[str, Any]:
    udb = _user_db()
    return {
        "clipping": udb.get_random_clipping(exclude_id=exclude_id),
        "total": udb.count_clippings(),
    }


@app.post("/api/import/quick-list", response_model=ImportResult)
async def upload_quick_list(
    text: str = Form(...),
    shelf: str = Form(default="read"),
) -> ImportResult:
    if not text.strip():
        raise HTTPException(status_code=400, detail="Please enter at least one book.")
    udb = _user_db()
    result = import_quick_list(udb, text, shelf=shelf)
    _sync_library_to_catalog_safe(udb)
    return result


@app.post("/api/import/zlib-history", response_model=ImportResult)
async def import_zlib_history(
    shelf: ShelfType = Query(default="to-read"),
    max_pages: int = Query(default=DEFAULT_MAX_PAGES, ge=1, le=MAX_PAGES_LIMIT),
) -> ImportResult:
    """Import the Z-Library account's download history via `zlib history --json`.

    Nothing is downloaded again and no credential passes through FOIR: the CLI
    answers from the session saved by `zlib login`.
    """
    udb = _user_db()
    try:
        result = await sync_zlib_history(udb, shelf=shelf, max_pages=max_pages)
        _sync_library_to_catalog_safe(udb)
        return result
    except (ValueError, ZlibCliError) as exc:
        # Both carry a hint the user can act on (enable the CLI, `zlib login`,
        # `zlib doctor`), so the reason is shown verbatim in the import banner.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"Z-Library history import failed: {exc}"
        ) from exc


@app.post("/api/import/borrowbox", response_model=ImportResult)
async def import_borrowbox_loans(
    active_shelf: ShelfType = Query(default="currently-reading"),
    history_shelf: ShelfType = Query(default="read"),
    include_active: bool = Query(default=True),
    include_history: bool = Query(default=True),
) -> ImportResult:
    """Import active loans and/or borrowing history from the reader's BorrowBox account."""
    udb = _user_db()
    try:
        result = await sync_borrowbox_history(
            udb,
            active_shelf=active_shelf,
            history_shelf=history_shelf,
            include_active=include_active,
            include_history=include_history,
        )
        _sync_library_to_catalog_safe(udb)
        if result.imported:
            _schedule_missing_blurbs_for_db(udb, limit=25)
        return result
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=502, detail=f"BorrowBox sync failed: {exc}"
        ) from exc


@app.post("/api/import/epubs", response_model=ImportResult)
async def import_uploaded_epubs(
    files: list[UploadFile] = File(...),
    shelf: str = Form(default="to-read"),
) -> ImportResult:
    """Upload DRM-free EPUBs, keep them, and link or add each to the library."""
    udb = _user_db()
    payloads: list[tuple[str, bytes]] = []
    for uploaded in files:
        content = await uploaded.read()
        if content:
            payloads.append((uploaded.filename or "book.epub", content))
    if not payloads:
        raise HTTPException(status_code=400, detail="No EPUB files were uploaded.")
    result = await asyncio.to_thread(
        import_epub_payloads, udb, payloads, shelf=shelf, source="epub-upload"
    )
    if result.imported or result.linked:
        schedule_unrefined_epub_word_analyses(udb)
        _sync_library_to_catalog_safe(udb)
        _schedule_missing_blurbs_for_db(udb, limit=25)
    return result


@app.post("/api/import/epubs/scan", response_model=ImportResult)
async def import_epubs_from_folder(
    shelf: str = Query(default="to-read"),
) -> ImportResult:
    """Scan the mounted books folder and link/new-add every EPUB already there."""
    udb = _user_db()
    result = await asyncio.to_thread(scan_epub_folder, udb, shelf=shelf)
    if result.imported or result.linked:
        schedule_unrefined_epub_word_analyses(udb)
        _sync_library_to_catalog_safe(udb)
        _schedule_missing_blurbs_for_db(udb, limit=25)
    return result


# ---------- Taste Profile ----------

@app.get("/api/profile", response_model=TasteProfileOut)
async def get_profile(year: int | None = Query(default=None)) -> TasteProfileOut:
    return build_taste_profile(_user_db(), year=year)


@app.put("/api/profile/preferences", response_model=TasteProfileOut)
async def save_profile_preferences(prefs: TasteProfilePreferences) -> TasteProfileOut:
    udb = _user_db()
    udb.save_profile_prefs(prefs=prefs.model_dump())
    return build_taste_profile(udb)


@app.post("/api/profile/summary")
async def refresh_profile_summary() -> dict[str, str]:
    try:
        summary = await generate_taste_summary(_user_db())
        return {"ai_summary": summary}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


# ---------- Recommendations ----------

@app.post("/api/recommendations", response_model=RecommendationResponse)
async def recommend_books(req: RecommendationRequest) -> RecommendationResponse:
    return await get_recommendations(_user_db(), req)


@app.post(
    "/api/recommendations/jobs",
    response_model=RecommendationJobOut,
    status_code=202,
)
async def create_recommendation_job(req: RecommendationRequest) -> dict[str, Any]:
    return start_recommendation_job(_user_db(), req)


@app.get("/api/recommendations/jobs/latest")
async def latest_recommendation_job() -> dict[str, Any]:
    job = _user_db().get_latest_active_recommendation_job()
    return {"job": RecommendationJobOut.model_validate(job).model_dump() if job else None}


@app.get("/api/recommendations/jobs/{job_id}", response_model=RecommendationJobOut)
async def get_recommendation_job(job_id: str) -> dict[str, Any]:
    job = _user_db().get_recommendation_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Recommendation job not found.")
    return job


@app.post(
    "/api/recommendations/jobs/{job_id}/cancel",
    response_model=RecommendationJobOut,
)
async def cancel_recommendation_job_endpoint(job_id: str) -> dict[str, Any]:
    job = cancel_recommendation_job(_user_db(), job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Recommendation job not found.")
    return job


@app.post("/api/recommendations/feedback")
async def record_recommendation_feedback(
    payload: RecommendationFeedbackCreate,
) -> dict[str, Any]:
    return _user_db().log_recommendation_feedback(
        recommendation_id=payload.recommendation_id,
        title=payload.title,
        author=payload.author,
        action=payload.action,
        rating=payload.rating,
        book=payload.book,
    )


@app.get("/api/admin/export-training-data")
async def export_training_data(request: Request) -> Response:
    _require_admin_or_primary(request)
    records = _central_db().export_training_records()
    body = "\n".join(json.dumps(r, ensure_ascii=False) for r in records) + ("\n" if records else "")
    return Response(
        content=body,
        media_type="application/x-ndjson",
        headers={"Content-Disposition": 'attachment; filename="foir-training-data.jsonl"'},
    )


@app.get("/api/recommendations/history")
async def recommendation_history() -> list[dict[str, Any]]:
    return _user_db().get_recent_recommendations(limit=8)


@app.post("/api/tbr/pick", response_model=RecommendationResponse)
async def tbr_pick(req: TbrPickRequest) -> RecommendationResponse:
    return await pick_from_tbr(_user_db(), req)


@app.post("/api/swipe/deck", response_model=SwipeDeckResponse)
async def swipe_deck(req: SwipeDeckRequest) -> SwipeDeckResponse:
    return await generate_swipe_deck(_user_db(), req)


@app.get("/api/friends/favorites", response_model=list[FriendFavoriteOut])
async def friends_favorites(
    include_read: bool = Query(default=False),
    limit: int = Query(default=40, ge=1, le=100),
) -> list[dict[str, Any]]:
    return list_loved_by_friends(
        _user_db(), limit=limit, include_read=include_read
    )


@app.get("/api/household/overlaps", response_model=HouseholdOverlapsOut)
async def household_overlaps(
    limit: int = Query(default=24, ge=1, le=100),
) -> dict[str, Any]:
    return build_household_overlaps(_user_db(), limit=limit)


@app.get("/api/buddy-reads", response_model=list[BuddyReadOut])
async def get_buddy_reads(
    include_archived: bool = Query(default=False),
) -> list[dict[str, Any]]:
    return list_household_buddy_reads(_user_db(), include_archived=include_archived)


@app.post("/api/buddy-reads", response_model=BuddyReadOut, status_code=201)
async def create_buddy_read_endpoint(payload: BuddyReadCreate) -> dict[str, Any]:
    try:
        return start_buddy_read(
            _user_db(),
            book_id=payload.book_id,
            title=payload.title,
            author=payload.author,
            isbn=payload.isbn,
            cover_url=payload.cover_url,
            series_name=payload.series_name,
            series_position=payload.series_position,
            target_date=payload.target_date,
            invite_user_ids=payload.invite_user_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/buddy-reads/{buddy_read_id}/join", response_model=BuddyReadOut)
async def join_buddy_read_endpoint(buddy_read_id: int) -> dict[str, Any]:
    try:
        return join_buddy_read(_user_db(), buddy_read_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.patch("/api/buddy-reads/{buddy_read_id}", response_model=BuddyReadOut)
async def patch_buddy_read_endpoint(
    buddy_read_id: int, payload: BuddyReadUpdate
) -> dict[str, Any]:
    try:
        return update_buddy_read_state(
            _user_db(),
            buddy_read_id,
            status=payload.status,
            target_date=payload.target_date,
            progress_pct=payload.progress_pct,
            current_chapter=payload.current_chapter,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post(
    "/api/buddy-reads/{buddy_read_id}/notes",
    response_model=BuddyReadNoteOut,
    status_code=201,
)
async def post_buddy_read_note(
    buddy_read_id: int, payload: BuddyReadNoteCreate
) -> dict[str, Any]:
    try:
        return add_buddy_read_note(
            _user_db(),
            buddy_read_id,
            note=payload.note,
            progress_pct=payload.progress_pct,
            chapter_label=payload.chapter_label,
            quote=payload.quote,
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.delete("/api/buddy-reads/{buddy_read_id}/notes/{note_id}")
async def remove_buddy_read_note(buddy_read_id: int, note_id: int) -> dict[str, bool]:
    udb = _user_db()
    central = _central_db()
    if not central.get_buddy_read(buddy_read_id):
        raise HTTPException(status_code=404, detail="Buddy read not found")
    deleted = central.delete_buddy_read_note(note_id, user_id=udb.user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Note not found or not owned by you")
    return {"deleted": True}


@app.post("/api/swipe/synthesize", response_model=SwipeMoodProfileOut)
async def swipe_synthesize(req: SwipeSynthesizeRequest) -> SwipeMoodProfileOut:
    return await synthesize_swipe_mood(_user_db(), req)


@app.post("/api/swipe/vote")
async def record_swipe_vote(payload: SwipeVoteRecordRequest) -> dict[str, Any]:
    udb = _user_db()
    event = udb.record_swipe_event(
        title=payload.title,
        author=payload.author,
        decision=payload.decision,
        tropes=payload.tropes,
        vibe=payload.vibe,
        spice_level=payload.spice_level,
    )
    if payload.decision == "hide":
        udb.log_recommendation_feedback(
            recommendation_id=None,
            title=payload.title,
            author=payload.author,
            action="dismissed",
            book={
                "title": payload.title,
                "author": payload.author,
                "tropes": payload.tropes,
                "vibe": payload.vibe,
            },
        )
    return {"ok": True, "id": event["id"], "decision": event["decision"]}


@app.post("/api/swipe/super-fetch", response_model=SwipeSuperFetchOut)
async def swipe_super_fetch(
    payload: SwipeSuperFetchRequest,
    request: Request,
) -> dict[str, Any]:
    """Super-Like action: ensure book is on TBR, link from Shared Library or auto-fetch EPUB."""
    central = _central_db()
    udb = _user_db()
    user = _current_user(request)
    user_id = int(user["id"])
    daily_limit = int(
        user.get("daily_auto_fetch_limit", 0 if user.get("is_primary") else 3)
    )
    used_today = central.count_auto_fetches_today(user_id)

    def _remaining(used: int) -> int | None:
        return None if daily_limit <= 0 else max(0, daily_limit - used)

    # 1. Resolve or create the book on the reader's TBR shelf.
    book = udb.get_book(payload.book_id) if payload.book_id else None
    if not book:
        book = udb.find_book_by_title_author(payload.title, payload.author)
    if not book and payload.isbn:
        book = udb.find_book_by_isbn(payload.isbn)
    if not book:
        book, _ = udb.upsert_book(
            {
                "title": payload.title.strip(),
                "author": payload.author.strip(),
                "isbn": payload.isbn.strip(),
                "shelf": "to-read",
                "cover_url": payload.cover_url.strip(),
                "description": payload.description.strip(),
                "published_year": payload.published_year,
                "page_count": payload.page_count,
                "tropes": list(payload.tropes or []),
                "series_name": payload.series_name.strip(),
                "series_position": payload.series_position,
                "series_total": payload.series_total,
                "source_origin": "mood-swipe",
            }
        )
    book_id = int(book["id"])

    # 2. Already linked to an on-disk EPUB?
    existing_rel = str(book.get("epub_path") or "").strip()
    existing_path = saved_epub_path(existing_rel) if existing_rel else None
    if book.get("has_epub") and existing_path and existing_path.is_file():
        return {
            "status": "already_owned",
            "book": book,
            "has_epub": True,
            "source_name": "Your Library",
            "filename": existing_path.name,
            "used_quota": False,
            "daily_limit": daily_limit,
            "remaining_today": _remaining(used_today),
            "message": f'"{book["title"]}" already has a saved EPUB — ready for Kindle!',
        }

    # 3. Check Shared Library (/books) FIRST — instant & zero quota!
    shared = central.find_shared_epub(
        title=book["title"],
        author=book.get("author") or payload.author,
        isbn=book.get("isbn") or payload.isbn,
    )
    shared_rel = str((shared or {}).get("rel_path") or "").strip()
    shared_path = saved_epub_path(shared_rel) if shared_rel else None
    if shared and shared_path and shared_path.is_file():
        shared_lang_ok = True
        shared_quality_dict: dict[str, Any] | None = None
        try:
            shared_bytes = shared_path.read_bytes()
            shared_val = validate_epub(shared_bytes, strict=False)
            if shared_val.valid:
                req_title = str(book.get("title") or payload.title).strip()
                req_author = str(book.get("author") or payload.author).strip()
                if req_title and not passes_strict_match(
                    req_title,
                    req_author,
                    shared_val.title or req_title,
                    shared_val.creator or "",
                ):
                    shared_lang_ok = False
                else:
                    shared_lang_ok, _, _ = epub_matches_language(
                        shared_val, shared_bytes, effective_epub_language(udb)
                    )
                    if shared_lang_ok:
                        shared_quality_dict = (
                            await asyncio.to_thread(analyze_epub_formatting, shared_bytes)
                        ).to_dict()
        except OSError:
            shared_lang_ok = False
        if shared_lang_ok:
            udb.set_book_epub(book_id, shared_rel)
            if shared_quality_dict is not None:
                udb.set_book_epub_quality(book_id, shared_quality_dict)
            udb.reconcile_watchlist_with_library()
            updated = udb.get_book(book_id) or book
            return {
                "status": "linked_shared",
                "book": updated,
                "has_epub": True,
                "source_name": "Shared Library",
                "filename": shared_path.name,
                "used_quota": False,
                "daily_limit": daily_limit,
                "remaining_today": _remaining(used_today),
                "message": f'"{book["title"]}" is already in the Shared Library — ready for Kindle!',
            }

    # 4. Enforce per-reader daily external auto-fetch limit before hitting Z-Lib/mirrors.
    if daily_limit > 0 and used_today >= daily_limit:
        return {
            "status": "quota_reached",
            "book": book,
            "has_epub": False,
            "source_name": "",
            "filename": "",
            "used_quota": False,
            "daily_limit": daily_limit,
            "remaining_today": 0,
            "message": (
                f'Saved "{book["title"]}" to TBR! '
                f"You've used today's {daily_limit} auto-fetch"
                f"{'' if daily_limit == 1 else 'es'} — try again tomorrow or grab from Shelves."
            ),
        }

    # 5. Auto-fetch from configured downloadable EPUB sources with strict validation.
    title = str(book.get("title") or payload.title).strip()
    author = str(book.get("author") or payload.author).strip()
    isbn = str(book.get("isbn") or payload.isbn).strip()
    query = BookQuery(title=title, author=author, isbn=isbn)
    ordered = fetch_order_sources(udb)
    formatting_mode = effective_epub_formatting_mode(udb)
    best_fallback: tuple[Any, bytes, str, Any, EpubQualityReport] | None = None

    def _finalize_super_fetch(
        src: Any,
        epub_bytes: bytes,
        filename: str,
        validation: Any,
        quality: EpubQualityReport,
    ) -> dict[str, Any]:
        nonlocal used_today
        patched_bytes, _ = maybe_patch_epub_for_book(
            udb,
            epub_bytes,
            title=validation.title or title,
            author=validation.creator or author,
        )
        saved_info = save_epub_to_library(
            udb,
            book,
            patched_bytes,
            title=validation.title or title,
            author=validation.creator or author,
            fallback_filename=filename or "book.epub",
            quality_report=quality.to_dict(),
        )
        is_external = src.source_id != "local_folder"
        if is_external:
            central.record_auto_fetch_usage(
                user_id=user_id,
                book_title=title,
                source_id=src.source_id,
            )
            used_today += 1
        updated = udb.get_book(book_id) or book
        warn_note = (
            " (formatting issues detected — check Shelves to repair or replace)"
            if not quality.is_clean
            else ""
        )
        return {
            "status": "fetched" if is_external else "linked_shared",
            "book": updated,
            "has_epub": True,
            "source_name": src.display_name,
            "filename": saved_info["filename"],
            "used_quota": is_external,
            "daily_limit": daily_limit,
            "remaining_today": _remaining(used_today),
            "message": f'EPUB ready for "{title}"!{warn_note}',
        }

    async with httpx.AsyncClient() as client:
        for src in ordered:
            try:
                options = await src.find_options(query, client, udb)
            except Exception:
                continue
            epub_opts = [opt for opt in (options or []) if opt.kind == "epub"]
            for opt in epub_opts[:3]:
                try:
                    epub_bytes, filename = await src.fetch_epub(
                        opt.file_id, opt.url, client, udb
                    )
                except Exception:
                    continue
                validation = validate_epub(epub_bytes)
                if not validation.valid:
                    continue
                lang_ok, _, _ = epub_matches_language(
                    validation, epub_bytes, effective_epub_language(udb, src.source_id)
                )
                if not lang_ok:
                    continue
                cand_title = validation.title or opt.details or title
                cand_author = validation.creator or _details_author(opt.details)
                if not passes_strict_match(title, author, cand_title, cand_author):
                    continue
                if validation.title and not passes_strict_match(
                    title, author, validation.title, cand_author
                ):
                    continue

                quality = await asyncio.to_thread(analyze_epub_formatting, epub_bytes)
                if formatting_mode != "off" and not quality.is_clean:
                    fallback_allowed = (
                        not quality.is_unreadable
                        and (formatting_mode == "prefer_clean" or quality.status == "warning")
                    )
                    if fallback_allowed and (
                        best_fallback is None or quality.score > best_fallback[4].score
                    ):
                        best_fallback = (src, epub_bytes, filename, validation, quality)
                    continue

                return _finalize_super_fetch(src, epub_bytes, filename, validation, quality)

    if best_fallback is not None:
        return _finalize_super_fetch(*best_fallback)

    return {
        "status": "not_found",
        "book": book,
        "has_epub": False,
        "source_name": "",
        "filename": "",
        "used_quota": False,
        "daily_limit": daily_limit,
        "remaining_today": _remaining(used_today),
        "message": f'Saved "{title}" to TBR — no downloadable EPUB found right now.',
    }


@app.get("/api/moods", response_model=list[SavedMoodOut])
async def list_moods() -> list[dict[str, Any]]:
    return _user_db().list_saved_moods()


@app.post("/api/moods", response_model=SavedMoodOut)
async def create_mood(payload: SavedMoodCreate) -> dict[str, Any]:
    data = payload.model_dump()
    name = data.pop("name")
    return _user_db().create_saved_mood(name, data)


@app.delete("/api/moods/{mood_id}")
async def remove_mood(mood_id: int) -> dict[str, bool]:
    if not _user_db().delete_saved_mood(mood_id):
        raise HTTPException(status_code=404, detail="Saved mood not found")
    return {"deleted": True}


# ---------- Book Sources & Send-to-Kindle ----------

@app.get("/api/sources")
async def get_sources() -> list[dict[str, Any]]:
    return list_sources_info(_user_db())


@app.get("/api/sources/zlib-cli/status")
async def get_zlib_cli_status() -> dict[str, Any]:
    """Binary, version, login state and download quota of the zlib CLI."""
    return await zlib_cli_status(_user_db())


@app.get("/api/sources/libgen/status")
async def get_libgen_status() -> dict[str, Any]:
    """Enabled state, active mirrors, and mirror health for the LibGen source."""
    return await libgen_status(_user_db())


@app.get("/api/borrowbox/status", response_model=BorrowBoxStatusOut)
async def borrowbox_status(
    test: bool = Query(default=False),
    url: str | None = Query(default=None),
) -> dict[str, Any]:
    """Check BorrowBox configuration and optionally verify library portal / card sign-in."""
    udb = _user_db()
    if url is not None and url.strip():
        try:
            url = validate_borrowbox_url(url)
        except BorrowBoxConfigError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    try:
        return await get_borrowbox_status(udb, test_connection=test, url_override=url)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.get("/api/borrowbox/loans", response_model=BorrowBoxLoansResponse)
async def list_borrowbox_loans() -> dict[str, Any]:
    """Return active BorrowBox loans and loan credits for the current reader."""
    udb = _user_db()
    try:
        return await fetch_borrowbox_loans(udb)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/borrowbox/products/{product_id}/borrow", response_model=BorrowBoxLoanActionOut)
async def borrow_borrowbox_product_endpoint(product_id: str) -> dict[str, Any]:
    """Borrow an available BorrowBox title directly on the reader's library card."""
    udb = _user_db()
    try:
        return await borrow_borrowbox_product(udb, product_id)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/borrowbox/products/{product_id}/reserve", response_model=BorrowBoxLoanActionOut)
async def reserve_borrowbox_product_endpoint(product_id: str) -> dict[str, Any]:
    """Reserve an on-loan BorrowBox title directly on the reader's library card."""
    udb = _user_db()
    try:
        return await reserve_borrowbox_product(udb, product_id)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _content_disposition_attachment(filename: str, fallback: str = "book.epub") -> str:
    """Build an ASCII-safe RFC 5987 Content-Disposition attachment header value."""
    clean = re.sub(r"[\r\n]+", " ", filename or "").strip() or fallback
    orig_suffix = Path(clean).suffix
    ascii_raw = re.sub(r'["\\]+', "", clean.encode("ascii", "ignore").decode("ascii"))
    ascii_raw = re.sub(r"\s+", " ", ascii_raw).strip()
    ascii_stem = (
        ascii_raw[: -len(orig_suffix)]
        if orig_suffix and ascii_raw.lower().endswith(orig_suffix.lower())
        else ascii_raw
    )
    ascii_name = ascii_raw if ascii_stem.strip(" -._") else fallback
    encoded_name = quote(clean, safe="")
    return f'attachment; filename="{ascii_name}"; filename*=UTF-8\'\'{encoded_name}'


@app.get("/api/borrowbox/loans/{loan_id}/acsm")
async def download_borrowbox_acsm_endpoint(loan_id: str) -> Response:
    """Download the unmodified Adobe .acsm license ticket for an active BorrowBox eBook loan."""
    udb = _user_db()
    try:
        raw, filename = await download_borrowbox_acsm(udb, loan_id)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return Response(
        content=raw,
        media_type="application/vnd.adobe.adept+xml",
        headers={
            "Content-Disposition": _content_disposition_attachment(
                filename, fallback=f"borrowbox-{loan_id}.acsm"
            ),
            "Cache-Control": "no-store",
        },
    )


@app.post("/api/borrowbox/loans/{loan_id}/renew", response_model=BorrowBoxLoanActionOut)
async def renew_borrowbox_loan_endpoint(
    loan_id: str,
    payload: BorrowBoxRenewRequest,
) -> dict[str, Any]:
    """Renew an active BorrowBox loan."""
    udb = _user_db()
    try:
        return await renew_borrowbox_loan(udb, loan_id, payload.end_ms)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/borrowbox/loans/{loan_id}/return", response_model=BorrowBoxLoanActionOut)
async def return_borrowbox_loan_endpoint(loan_id: str) -> dict[str, Any]:
    """Return an active BorrowBox loan early."""
    udb = _user_db()
    try:
        return await return_borrowbox_loan(udb, loan_id)
    except BorrowBoxConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except BorrowBoxAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except BorrowBoxError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/borrowbox/loans/{loan_id}/fulfill", response_model=AcsmFulfillOut)
async def fulfill_borrowbox_loan_endpoint(
    loan_id: str,
    save_to_library: bool = Query(default=True),
    shelf: str = Query(default="currently-reading"),
) -> dict[str, Any]:
    """Fetch a BorrowBox loan's .acsm ticket and fulfill it via acsm-calibre-plugin."""
    udb = _user_db()
    try:
        result = await fulfill_borrowbox_loan(
            udb,
            loan_id,
            save_to_library=save_to_library,
            shelf=shelf,
        )
    except (BorrowBoxConfigError, AcsmConfigError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (BorrowBoxAuthError, AcsmAuthError) as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except (BorrowBoxError, AcsmError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if result.get("saved_to_library") and not result.get("has_drm"):
        schedule_unrefined_epub_word_analyses(udb)
        _sync_library_to_catalog_safe(udb)
    return result


@app.delete("/api/borrowbox/credentials")
async def clear_borrowbox_credentials() -> dict[str, bool]:
    """Remove saved BorrowBox card number & PIN for the current reader."""
    udb = _user_db()
    udb.set_settings_overrides({"borrowbox_username": "", "borrowbox_pin": ""})
    return {"cleared": True}


# ---------- Adobe / ByteBooks ACSM Fulfillment (acsm-calibre-plugin) ----------


@app.get("/api/acsm/status", response_model=AcsmStatusOut)
async def acsm_status_endpoint() -> dict[str, Any]:
    """Return ACSM / ADEPT authorization status for the current reader."""
    return await asyncio.to_thread(get_acsm_status, _user_db())


@app.post("/api/acsm/authorize", response_model=AcsmStatusOut)
async def acsm_authorize_endpoint(payload: AcsmAuthorizeRequest) -> dict[str, Any]:
    """Authorize FOIR with a ByteBooks / Adobe ID or create an anonymous activation."""
    udb = _user_db()
    try:
        return await asyncio.to_thread(
            authorize_acsm_account,
            udb,
            mode=payload.mode,
            email=payload.email,
            password=payload.password,
            auth_method=payload.auth_method,
            replace=payload.replace,
        )
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AcsmConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/acsm/link-account", response_model=AcsmStatusOut)
async def acsm_link_account_endpoint(payload: AcsmLinkAccountRequest) -> dict[str, Any]:
    """Convert the reader's current anonymous authorization to a ByteBooks / Adobe ID."""
    udb = _user_db()
    try:
        return await asyncio.to_thread(
            link_anonymous_acsm_account,
            udb,
            email=payload.email,
            password=payload.password,
        )
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AcsmConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@app.post("/api/acsm/import-backup", response_model=AcsmStatusOut)
async def acsm_import_backup_endpoint(
    file: UploadFile = File(...),
    replace: bool = Form(default=False),
) -> dict[str, Any]:
    """Import an activation backup ZIP exported from Calibre's ACSM plugin or FOIR."""
    udb = _user_db()
    raw = await file.read()
    try:
        return await asyncio.to_thread(
            import_acsm_activation_zip, udb, raw, replace=replace
        )
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/acsm/export-backup")
async def acsm_export_backup_endpoint() -> Response:
    """Download a Calibre-compatible ZIP backup of the reader's ACSM activation."""
    udb = _user_db()
    try:
        raw, filename = await asyncio.to_thread(export_acsm_activation_zip, udb)
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return Response(
        content=raw,
        media_type="application/zip",
        headers={
            "Content-Disposition": _content_disposition_attachment(
                filename, fallback="acsm_activation.zip"
            ),
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/acsm/export-key")
async def acsm_export_key_endpoint() -> Response:
    """Download the reader's Adobe / ByteBooks account encryption key (.der)."""
    udb = _user_db()
    try:
        raw, filename = await asyncio.to_thread(export_acsm_encryption_key_der, udb)
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return Response(
        content=raw,
        media_type="application/pkix-key",
        headers={
            "Content-Disposition": _content_disposition_attachment(
                filename, fallback="bytebooks_key.der"
            ),
            "Cache-Control": "no-store",
        },
    )


@app.delete("/api/acsm/authorization", response_model=AcsmStatusOut)
async def acsm_deauthorize_endpoint() -> dict[str, Any]:
    """Remove the reader's local ACSM activation files."""
    return await asyncio.to_thread(deauthorize_acsm, _user_db())


@app.post("/api/acsm/fulfill", response_model=AcsmFulfillOut)
async def acsm_fulfill_endpoint(
    file: UploadFile = File(...),
    shelf: str = Form(default="to-read"),
    save_to_library: bool = Form(default=True),
    notify_server: bool = Form(default=True),
) -> dict[str, Any]:
    """Fulfill an uploaded .acsm ticket into an EPUB or PDF."""
    udb = _user_db()
    raw = await file.read()
    try:
        result = await asyncio.to_thread(
            fulfill_acsm_bytes,
            udb,
            raw,
            filename=file.filename or "URLLink.acsm",
            save_to_library=save_to_library,
            shelf=shelf,
            notify_server=notify_server,
        )
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmAuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if result.get("saved_to_library") and not result.get("has_drm"):
        schedule_unrefined_epub_word_analyses(udb)
        _sync_library_to_catalog_safe(udb)
    return result


@app.get("/api/acsm/downloads/{file_id}")
async def acsm_download_fulfilled_endpoint(file_id: str) -> Response:
    """Download a fulfilled EPUB or PDF file produced from an .acsm ticket."""
    udb = _user_db()
    try:
        raw, filename, media_type = await asyncio.to_thread(
            get_fulfilled_download, udb, file_id
        )
    except AcsmNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    return Response(
        content=raw,
        media_type=media_type,
        headers={
            "Content-Disposition": _content_disposition_attachment(
                filename, fallback="book.epub"
            ),
            "Cache-Control": "no-store",
        },
    )


@app.get("/api/acsm/loans", response_model=AcsmLoansResponse)
async def acsm_list_loans_endpoint(
    include_expired: bool = Query(default=False),
) -> dict[str, Any]:
    """List tracked returnable ADEPT loans fulfilled in FOIR."""
    loans = await asyncio.to_thread(
        list_acsm_loans, _user_db(), include_expired=include_expired
    )
    return {"loans": loans}


@app.post("/api/acsm/loans/return", response_model=AcsmLoanActionOut)
async def acsm_return_loan_endpoint(payload: AcsmLoanActionRequest) -> dict[str, Any]:
    """Return a tracked returnable ADEPT loan early to the library."""
    udb = _user_db()
    try:
        return await asyncio.to_thread(return_acsm_loan, udb, payload.loan_id)
    except AcsmNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except AcsmError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/acsm/loans", response_model=AcsmLoanActionOut)
async def acsm_dismiss_loan_endpoint(
    loan_id: str = Query(..., min_length=1),
) -> dict[str, Any]:
    """Remove a tracked ADEPT loan record from FOIR without returning it."""
    udb = _user_db()
    try:
        return await asyncio.to_thread(dismiss_acsm_loan, udb, loan_id)
    except AcsmNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except AcsmConfigError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/sources/lookup")
async def lookup_sources(
    title: str = Query(default=""),
    author: str = Query(default=""),
    isbn: str = Query(default=""),
    code: str = Query(default=""),
    sources: str = Query(default=""),
) -> list[dict[str, Any]]:
    if not title.strip() and not code.strip() and not isbn.strip():
        raise HTTPException(status_code=400, detail="Provide title, code, or isbn.")
    source_filter = {
        s.strip() for s in sources.split(",") if s.strip()
    } or None
    async with httpx.AsyncClient() as client:
        options = await find_all_options(
            BookQuery(title=title, author=author, isbn=isbn, code=code or isbn),
            client,
            _user_db(),
            source_ids=source_filter,
        )
    return [o.model_dump() for o in options]


def _details_author(details: str) -> str:
    """Extract author from formatted source descriptions like 'Title — Author [2022, epub]'."""
    raw = (details or "").strip()
    if " — " not in raw:
        return ""
    after = raw.split(" — ", 1)[1].strip()
    if "[" in after:
        after = after.split("[", 1)[0].strip()
    return after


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
    description: str = Query(default="", description="Blurb to use if a new catalog record is created"),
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
    in priority order (configured mirror, zlib CLI, LibGen, local library,
    OPDS, Gutenberg, opt-in web search). The first download that is a structurally
    valid EPUB *and* passes the strict title/author (or code-vs-identifier)
    match is streamed back as ``application/epub+zip``. Wrong-book or
    corrupt downloads are rejected and the next source is tried.

    Pass an ``X-FOIR-Candidate`` value back as ``exclude`` (repeatable) to
    skip an already-grabbed candidate and receive the next one instead —
    the single-button "try another" flow.
    """
    udb = _user_db()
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
        ordered = [only] if only.is_configured(udb) else []
        skipped_note = "" if ordered else f"Source '{source}' is not configured."
    else:
        ordered = fetch_order_sources(udb)
        skipped_note = ""

    excluded = {e.strip() for e in exclude if e.strip()}
    tried: list[dict[str, Any]] = []
    if skipped_note:
        tried.append({"source": source.strip(), "status": "not_configured", "detail": skipped_note})
    saw_candidate_bytes = False
    saw_excluded = False
    formatting_mode = effective_epub_formatting_mode(udb)
    best_fallback: tuple[Any, Any, str, bytes, str, Any, float, EpubQualityReport] | None = None

    def _build_epub_response(
        src: Any,
        opt: Any,
        candidate: str,
        epub_bytes: bytes,
        filename: str,
        validation: Any,
        score: float,
        quality: EpubQualityReport,
    ) -> Response:
        # Embed custom book cover if the reader generated one in FOIR
        patched_bytes, cover_patched = maybe_patch_epub_for_book(
            udb,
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
                    udb,
                    book_id=book_id,
                    title=title,
                    author=author,
                    epub_title=validation.title or "",
                    epub_creator=validation.creator or "",
                    series_name=series_name,
                    series_position=series_position,
                    series_id=series_id,
                    cover_url=cover_url,
                    description=description,
                    epub_description=clean_blurb(validation.description),
                    published_year=published_year,
                    page_count=page_count,
                )
                saved_info = save_epub_to_library(
                    udb,
                    library_book,
                    patched_bytes,
                    title=validation.title or title or library_book["title"],
                    author=validation.creator or author or library_book["author"],
                    fallback_filename=filename or safe_name,
                    quality_report=quality.to_dict(),
                )
                refreshed_saved = udb.get_book(int(saved_info["book_id"]))
                if refreshed_saved and not (refreshed_saved.get("description") or "").strip():
                    _schedule_book_enrichment(udb, int(saved_info["book_id"]))
            except Exception as exc:
                save_error = str(exc)
                tried.append(
                    {"source": src.source_id, "status": "save_failed", "detail": save_error}
                )

        headers = {
            "Content-Disposition": _content_disposition_attachment(
                safe_name, fallback="book.epub"
            ),
            "X-FOIR-Source": src.source_id,
            "X-FOIR-Validated": "epub-structure-ok",
            "X-FOIR-Match-Score": f"{score:.3f}",
            # Percent-encoded so clients can mark exactly which
            # candidate was grabbed and exclude it on the next try.
            "X-FOIR-Candidate": quote(candidate, safe=""),
            "X-FOIR-Source-Name": quote(src.display_name or src.source_id, safe=""),
            "X-FOIR-Formatting-Status": quality.status,
            "X-FOIR-Formatting-Score": str(quality.score),
            "X-FOIR-Formatting-Repairable": "1" if quality.repairable else "0",
        }
        if quality.issues:
            headers["X-FOIR-Formatting-Issues"] = quote(
                "; ".join(quality.issues[:3])[:400], safe=""
            )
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
            headers["X-FOIR-Epub-Title"] = quote(validation.title[:200], safe="")
        if validation.creator:
            headers["X-FOIR-Epub-Creator"] = quote(validation.creator[:200], safe="")
        if validation.language:
            headers["X-FOIR-Epub-Language"] = quote(validation.language[:40], safe="")
        if opt.label:
            headers["X-FOIR-Option-Label"] = quote(opt.label[:200], safe="")
        if opt.details:
            headers["X-FOIR-Option-Details"] = quote(opt.details[:300], safe="")
        return Response(content=patched_bytes, media_type="application/epub+zip", headers=headers)

    async with httpx.AsyncClient() as client:
        for src in ordered:
            try:
                options = await src.find_options(query, client, udb)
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
                    epub_bytes, filename = await src.fetch_epub(opt.file_id, opt.url, client, udb)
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

                expected_lang = effective_epub_language(udb, src.source_id)
                lang_ok, detected_lang, lang_reason = epub_matches_language(
                    validation, epub_bytes, expected_lang
                )
                if not lang_ok:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "language_mismatch",
                            "candidate": candidate,
                            "url": opt.url,
                            "epub_language": detected_lang,
                            "expected_language": expected_lang,
                            "detail": lang_reason,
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
                    cand_author = validation.creator or _details_author(opt.details)
                    score = match_score(title, author, cand_title, cand_author)
                    matched = passes_strict_match(title, author, cand_title, cand_author)
                    # If metadata was present and clearly a different book,
                    # do not let a plausible search label override it.
                    if validation.title and not passes_strict_match(
                        title, author, validation.title, cand_author
                    ):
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

                quality = await asyncio.to_thread(analyze_epub_formatting, epub_bytes)
                if formatting_mode != "off" and not quality.is_clean:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "formatting_issues",
                            "candidate": candidate,
                            "url": opt.url,
                            "formatting_status": quality.status,
                            "formatting_score": quality.score,
                            "issues": quality.issues,
                        }
                    )
                    fallback_allowed = (
                        not quality.is_unreadable
                        and (formatting_mode == "prefer_clean" or quality.status == "warning")
                    )
                    if fallback_allowed and (
                        best_fallback is None or quality.score > best_fallback[7].score
                    ):
                        best_fallback = (
                            src,
                            opt,
                            candidate,
                            epub_bytes,
                            filename,
                            validation,
                            score,
                            quality,
                        )
                    continue

                return _build_epub_response(
                    src, opt, candidate, epub_bytes, filename, validation, score, quality
                )

    if best_fallback is not None:
        return _build_epub_response(*best_fallback)

    status = 422 if saw_candidate_bytes else 404
    if saw_candidate_bytes:
        lang_rejects = [t for t in tried if t.get("status") == "language_mismatch"]
        if lang_rejects and title.strip():
            try:
                first_rej = lang_rejects[0]
                _central_db().upsert_removed_non_english(
                    user_id=udb.user_id,
                    book_id=book_id,
                    title=title.strip(),
                    author=author.strip(),
                    isbn=isbn.strip() or (effective_code if code_info.kind in {"isbn10", "isbn13"} else ""),
                    detected_language=str(first_rej.get("epub_language") or "foreign"),
                    reason=str(first_rej.get("detail") or "Rejected non-English candidate during fetch."),
                )
            except Exception:
                pass
        detail = (
            "Candidate EPUB(s) were downloaded but rejected (invalid EPUB, "
            "wrong language, poor formatting, or title/author mismatch). See 'tried'."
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
        udb = _user_db()
        book = resolve_book_for_library(
            udb,
            title=title,
            author=author,
            epub_title=validation.title or "",
            epub_creator=validation.creator or "",
            series_name=series_name,
            series_position=series_position,
            series_id=series_id,
        )
        return save_epub_to_library(
            udb,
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
    udb = _user_db()
    source = get_source(req.source_id)
    if not source or not source.supports_epub_download:
        raise HTTPException(
            status_code=400,
            detail=f"Source '{req.source_id}' does not provide downloadable EPUB files.",
        )
    try:
        async with httpx.AsyncClient() as client:
            epub_bytes, filename = await source.fetch_epub(
                req.file_id, req.url, client, udb
            )
        if source.source_id != "local_folder":
            validation = validate_epub(epub_bytes, strict=False)
            if validation.valid:
                if req.title.strip():
                    cand_title = validation.title or req.title
                    cand_author = validation.creator or ""
                    if not passes_strict_match(req.title, req.author, cand_title, cand_author):
                        got = f'"{validation.title or "unknown"}"'
                        if validation.creator:
                            got += f" by {validation.creator}"
                        raise ValueError(
                            f"Downloaded EPUB does not match the requested book (got {got})."
                        )
                expected_lang = effective_epub_language(udb, source.source_id)
                lang_ok, _, lang_reason = epub_matches_language(
                    validation, epub_bytes, expected_lang
                )
                if not lang_ok:
                    raise ValueError(
                        lang_reason
                        or f"Downloaded EPUB does not match required language ({expected_lang})."
                    )
                if effective_epub_formatting_mode(udb) == "strict":
                    quality = await asyncio.to_thread(analyze_epub_formatting, epub_bytes)
                    if quality.status == "poor":
                        summary = "; ".join(quality.issues[:2]) or "poor text formatting"
                        raise ValueError(
                            f"Downloaded EPUB failed formatting validation ({summary})."
                        )
        epub_bytes, _ = maybe_patch_epub_for_book(
            udb,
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
            udb,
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
    udb = _user_db()
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded EPUB is empty.")
    try:
        fallback_title = title.strip() or Path(file.filename or "").stem
        content, _ = maybe_patch_epub_for_book(
            udb,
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
            udb,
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


# ---------- Shared EPUB Library ----------

@app.get("/api/shared-epubs", response_model=list[SharedEpubOut])
async def list_shared_epubs_endpoint(
    search: str = Query(default=""),
) -> list[dict[str, Any]]:
    central = _central_db()
    udb = _user_db()
    sync_shared_epubs(central)
    my_books = udb.list_books(limit=100000)
    by_path = {
        str(b.get("epub_path") or "").strip(): b
        for b in my_books
        if str(b.get("epub_path") or "").strip()
    }
    by_isbn: dict[str, dict[str, Any]] = {}
    by_norm: dict[str, dict[str, Any]] = {}
    try:
        from app.db import normalize_key as _normalize_key

        for b in my_books:
            isbn = "".join(ch for ch in str(b.get("isbn") or "") if ch.isdigit())
            if isbn:
                by_isbn.setdefault(isbn, b)
            key = _normalize_key(str(b.get("title") or ""), str(b.get("author") or ""))
            if key:
                by_norm.setdefault(key, b)
    except Exception:
        pass
    out: list[dict[str, Any]] = []
    banner_cache: dict[str, str] = {}
    for item in central.list_shared_epubs(search=search):
        rel_path = str(item.get("rel_path") or "").strip()
        match = by_path.get(rel_path)
        if not match:
            isbn = "".join(ch for ch in str(item.get("isbn") or "") if ch.isdigit())
            if isbn:
                match = by_isbn.get(isbn)
        if not match:
            try:
                from app.db import normalize_key as _normalize_key

                key = str(item.get("norm_key") or "") or _normalize_key(
                    str(item.get("title") or ""), str(item.get("author") or "")
                )
                match = by_norm.get(key)
            except Exception:
                match = None
        row = {k: v for k, v in item.items() if k != "added_by_user_id"}
        series_name = str(item.get("series_name") or "").strip()
        if series_name:
            skey = series_name.lower()
            if skey not in banner_cache:
                banner_cache[skey] = get_series_banner_url(series_name) or ""
            row["series_banner_url"] = banner_cache[skey]
        else:
            row["series_banner_url"] = ""
        row["filename"] = Path(rel_path).name if rel_path else str(item.get("filename") or "")
        row["in_my_library"] = bool(match)
        row["my_book_id"] = int(match["id"]) if match else None
        row["my_shelf"] = str(match.get("shelf") or "") if match else ""
        out.append(row)
    return out


@app.post("/api/shared-epubs/{shared_id}/add", response_model=BookOut)
async def add_shared_epub_to_library(
    shared_id: int,
    payload: SharedEpubAddRequest,
) -> dict[str, Any]:
    central = _central_db()
    udb = _user_db()
    shared = central.get_shared_epub(shared_id)
    if not shared:
        raise HTTPException(status_code=404, detail="Shared EPUB not found")
    rel_path = str(shared.get("rel_path") or "").strip()
    path = saved_epub_path(rel_path)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="Shared EPUB file is missing from disk.")

    match = udb.find_book_by_title_author(
        str(shared.get("title") or ""), str(shared.get("author") or "")
    )
    if not match and shared.get("isbn"):
        match = udb.find_book_by_isbn(str(shared["isbn"]))
    if match:
        patch: dict[str, Any] = {}
        if not str(match.get("cover_url") or "").strip() and shared.get("cover_url"):
            patch["cover_url"] = shared["cover_url"]
        if not str(match.get("description") or "").strip() and shared.get("description"):
            patch["description"] = shared["description"]
        if not match.get("genres") and shared.get("genres"):
            patch["genres"] = shared["genres"]
        if not match.get("tropes") and shared.get("tropes"):
            patch["tropes"] = shared["tropes"]
        if patch:
            updated = udb.update_book(match["id"], patch)
            match = updated or match
        book = match
    else:
        book, _ = udb.upsert_book(
            {
                "title": str(shared.get("title") or "").strip() or path.stem,
                "author": str(shared.get("author") or "").strip(),
                "isbn": str(shared.get("isbn") or "").strip(),
                "shelf": payload.shelf,
                "cover_url": str(shared.get("cover_url") or "").strip(),
                "description": str(shared.get("description") or "").strip(),
                "published_year": shared.get("published_year"),
                "page_count": shared.get("page_count"),
                "genres": list(shared.get("genres") or []),
                "tropes": list(shared.get("tropes") or []),
                "series_name": str(shared.get("series_name") or "").strip(),
                "series_position": shared.get("series_position"),
                "series_id": shared.get("series_id"),
                "series_total": shared.get("series_total"),
                "source_origin": "shared",
            }
        )
    udb.set_book_epub(int(book["id"]), rel_path)
    _sync_book_to_catalog_safe(udb, book)
    final_book = udb.get_book(int(book["id"])) or book
    if not (final_book.get("description") or "").strip():
        _schedule_book_enrichment(udb, int(final_book["id"]))
    return final_book


@app.post("/api/shared-epubs/{shared_id}/send-to-kindle")
async def send_shared_epub_to_kindle(shared_id: int) -> dict[str, Any]:
    central = _central_db()
    udb = _user_db()
    shared = central.get_shared_epub(shared_id)
    if not shared:
        raise HTTPException(status_code=404, detail="Shared EPUB not found")
    rel_path = str(shared.get("rel_path") or "").strip()
    path = saved_epub_path(rel_path)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="Shared EPUB file is missing from disk.")
    epub_bytes = await asyncio.to_thread(path.read_bytes)
    try:
        return await send_epub_to_kindle(
            udb,
            epub_bytes=epub_bytes,
            title=str(shared.get("title") or "").strip() or path.stem,
            author=str(shared.get("author") or "").strip(),
            filename=path.name,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/shared-epubs/{shared_id}/download")
async def download_shared_epub(shared_id: int) -> FileResponse:
    central = _central_db()
    shared = central.get_shared_epub(shared_id)
    if not shared:
        raise HTTPException(status_code=404, detail="Shared EPUB not found")
    rel_path = str(shared.get("rel_path") or "").strip()
    path = saved_epub_path(rel_path)
    if not path or not path.is_file():
        raise HTTPException(status_code=404, detail="Shared EPUB file is missing from disk.")
    return FileResponse(
        path,
        media_type="application/epub+zip",
        filename=path.name,
        headers={"Cache-Control": "no-store"},
    )


# ---------- Change Requests (T3 Code) ----------

@app.get("/api/change-requests/status")
async def change_requests_status(request: Request) -> dict[str, Any]:
    central = _central_db()
    user = _current_user(request)
    body = await check_t3_bridge_status(central)
    body["requires_approval"] = bool(user.get("change_requests_require_approval"))
    return body


@app.get("/api/change-requests", response_model=list[ChangeRequestOut])
async def list_change_requests(
    request: Request,
    refresh: bool = Query(default=False),
    limit: int = Query(default=20, ge=1, le=50),
) -> list[dict[str, Any]]:
    central = _central_db()
    user = _current_user(request)
    items = central.list_change_requests(limit=limit, user_id=int(user["id"]))
    out: list[dict[str, Any]] = []
    t3_ready = is_t3_configured(central)
    for item in items:
        if refresh and t3_ready and item.get("thread_id") and item.get("status") in ACTIVE_THREAD_STATUSES:
            refreshed = await refresh_change_request(central, item["id"])
            item = refreshed or item
        item = await ensure_plain_summary_for_record(central, item)
        out.append(item)
    return out


@app.post("/api/change-requests", response_model=ChangeRequestOut, status_code=201)
async def create_change_request(
    payload: ChangeRequestCreate,
    request: Request,
) -> dict[str, Any]:
    central = _central_db()
    udb = _user_db()
    user = _current_user(request)
    requested_by = payload.requested_by.strip()
    if not requested_by:
        reader = str(get_effective_setting(udb, "reader_name") or "").strip()
        device = getattr(request.state, "paired_device", None)
        if reader:
            requested_by = reader
        elif str(user.get("display_name") or "").strip():
            requested_by = str(user["display_name"]).strip()
        elif device and device.get("name"):
            requested_by = str(device["name"])
    try:
        if user.get("change_requests_require_approval"):
            return create_pending_change_request(
                central,
                description=payload.description,
                page_context=payload.page_context,
                requested_by=requested_by,
                user_id=int(user["id"]),
            )
        return await submit_change_request(
            central,
            description=payload.description,
            page_context=payload.page_context,
            requested_by=requested_by,
            user_id=int(user["id"]),
        )
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.post("/api/change-requests/{request_id}/refresh", response_model=ChangeRequestOut)
async def refresh_change_request_endpoint(
    request_id: int,
    request: Request,
) -> dict[str, Any]:
    central = _central_db()
    user = _current_user(request)
    record = central.get_change_request(request_id)
    if not record or int(record.get("user_id") or 1) != int(user["id"]):
        raise HTTPException(status_code=404, detail="Change request not found")
    updated = await refresh_change_request(central, request_id)
    if not updated:
        raise HTTPException(status_code=404, detail="Change request not found")
    return await ensure_plain_summary_for_record(central, updated)


@app.post("/api/change-requests/{request_id}/follow-up", response_model=ChangeRequestOut)
async def followup_change_request_endpoint(
    request_id: int,
    payload: ChangeRequestFollowUp,
    request: Request,
) -> dict[str, Any]:
    central = _central_db()
    user = _current_user(request)
    record = central.get_change_request(request_id)
    if not record or int(record.get("user_id") or 1) != int(user["id"]):
        raise HTTPException(status_code=404, detail="Change request not found")
    try:
        return await send_change_request_followup(central, request_id, payload.message)
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.get("/api/admin/change-requests", response_model=list[AdminChangeRequestOut])
async def admin_list_change_requests(
    request: Request,
    refresh: bool = Query(default=False),
    limit: int = Query(default=30, ge=1, le=100),
) -> list[dict[str, Any]]:
    _require_admin_or_primary(request)
    central = _central_db()
    items = central.list_change_requests(limit=limit)
    out: list[dict[str, Any]] = []
    t3_ready = is_t3_configured(central)
    for item in items:
        if refresh and t3_ready and item.get("thread_id") and (
            item.get("status") in ACTIVE_THREAD_STATUSES
            or (item.get("status") == "completed" and not item.get("commit_sha"))
        ):
            refreshed = await refresh_change_request(central, item["id"])
            item = refreshed or item
        item = await ensure_plain_summary_for_record(central, item)
        out.append(item)
    return out


@app.post(
    "/api/admin/change-requests/{request_id}/approve",
    response_model=AdminChangeRequestOut,
)
async def admin_approve_change_request(
    request_id: int,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    try:
        return await approve_and_dispatch_change_request(_central_db(), request_id)
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.post(
    "/api/admin/change-requests/{request_id}/decline",
    response_model=AdminChangeRequestOut,
)
async def admin_decline_change_request(
    request_id: int,
    payload: ChangeRequestDecline,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    try:
        return decline_change_request(
            _central_db(), request_id, reason=payload.reason
        )
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.get("/api/admin/change-requests/{request_id}/diff", response_model=ChangeRequestDiffOut)
async def admin_change_request_diff(
    request_id: int,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    try:
        return await get_change_request_diff(_central_db(), request_id)
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.post("/api/admin/change-requests/{request_id}/revert", response_model=ChangeRequestGitActionOut)
async def admin_revert_change_request(
    request_id: int,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    try:
        return await revert_change_request(_central_db(), request_id, rebuild=True)
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


@app.post("/api/admin/change-requests/{request_id}/merge", response_model=ChangeRequestGitActionOut)
async def admin_merge_change_request(
    request_id: int,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    try:
        return await merge_change_request_to_main(_central_db(), request_id)
    except T3BridgeError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc)) from exc


# ---------- Settings & Admin Console ----------

def _serialize_settings(
    udb: Database,
    central: Database,
    *,
    include_admin: bool,
    current_user: dict[str, Any] | None = None,
) -> dict[str, Any]:
    keys = ALL_SETTING_KEYS if include_admin else sorted(READER_PREFERENCE_KEYS)
    smtp_from_email = get_kindle_sender_email(central)
    if current_user is None:
        current_user = (
            central.get_user(int(getattr(udb, "user_id", 1) or 1))
            or central.ensure_primary_user()
        )
    out: dict[str, Any] = {
        "effective_llm_provider": resolve_llm_provider(udb),
        "hardcover_configured": is_hardcover_configured(central),
        "t3_configured": is_t3_configured(central),
        "kindle_configured": is_kindle_delivery_configured(central),
        "borrowbox_configured": is_borrowbox_configured(udb),
        "borrowbox_account_configured": is_borrowbox_account_configured(udb),
        "acsm_authorized": is_acsm_authorized(udb),
        "clippings_count": udb.count_clippings(),
        "friend_count": max(0, central.count_users() - 1),
        "admin_name": str(get_effective_setting(central, "admin_name") or "").strip(),
        "smtp_from_email": smtp_from_email,
        "current_user": {
            "id": int(current_user["id"]),
            "slug": current_user.get("slug") or "",
            "display_name": current_user.get("display_name") or "",
            "is_primary": bool(current_user.get("is_primary")),
            "change_requests_require_approval": bool(
                current_user.get("change_requests_require_approval")
            ),
        },
    }
    for k in keys:
        lookup_db = udb if k in USER_SCOPED_SETTING_KEYS else central
        val = get_effective_setting(lookup_db, k)
        if k in SECRET_KEYS:
            out[k] = ""
            out[f"{k}_set"] = bool(str(val).strip())
        else:
            out[k] = val
    if not include_admin:
        out["smtp_from_email"] = smtp_from_email
    return out


def _apply_settings_update(
    data: dict[str, Any],
    *,
    udb: Database,
    central: Database,
) -> None:
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if k in SECRET_KEYS and (v is None or str(v).strip() == ""):
            continue
        if k == "borrowbox_url":
            raw_bb = str(v or "").strip()
            if raw_bb:
                try:
                    v = validate_borrowbox_url(raw_bb)
                except BorrowBoxConfigError as exc:
                    raise HTTPException(status_code=400, detail=str(exc)) from exc
            else:
                v = ""
        elif k == "indyreads_url":
            raw_ir = str(v or "").strip()
            v = normalize_indyreads_url(raw_ir) if raw_ir else "https://indyreads.libraries.nsw.gov.au"
        cleaned[k] = v
    if not cleaned:
        return
    user_updates = {k: v for k, v in cleaned.items() if k in USER_SCOPED_SETTING_KEYS}
    central_updates = {k: v for k, v in cleaned.items() if k not in USER_SCOPED_SETTING_KEYS}
    if user_updates:
        udb.set_settings_overrides(user_updates)
    if central_updates:
        central.set_settings_overrides(central_updates)


def _sync_reader_name_to_user(
    udb: Database,
    central: Database,
    data: dict[str, Any],
) -> None:
    if "reader_name" not in data:
        return
    raw = data.get("reader_name")
    if raw is None:
        return
    name = str(raw).strip()
    if not name:
        return
    uid = int(getattr(udb, "user_id", 1) or 1)
    if getattr(udb, "is_primary", True):
        uid = int(central.ensure_primary_user()["id"])
    central.update_user(uid, display_name=name)


@app.get("/api/settings")
async def get_settings(request: Request) -> dict[str, Any]:
    central = _central_db()
    udb = _user_db()
    user = _current_user(request)
    include_admin = _is_admin_authenticated(request) or (
        udb.is_primary and not is_admin_password_configured(central)
    )
    return _serialize_settings(
        udb,
        central,
        include_admin=include_admin,
        current_user=user,
    )


@app.put("/api/settings")
async def update_settings(payload: AppSettingsUpdate, request: Request) -> dict[str, Any]:
    central = _central_db()
    udb = _user_db()
    user = _current_user(request)
    data = payload.model_dump(exclude_unset=True)
    is_admin = _is_admin_authenticated(request) or (
        udb.is_primary and not is_admin_password_configured(central)
    )
    if not is_admin:
        disallowed = [k for k in data if k not in READER_PREFERENCE_KEYS]
        if disallowed:
            raise HTTPException(
                status_code=403,
                detail="Technical settings can only be changed in /admin.",
            )
    _apply_settings_update(data, udb=udb, central=central)
    if "reader_name" in data:
        _sync_reader_name_to_user(udb, central, data)
        user = central.get_user(int(user["id"])) or user
    return _serialize_settings(
        udb,
        central,
        include_admin=is_admin,
        current_user=user,
    )


@app.get("/api/admin/status")
async def admin_status(request: Request) -> dict[str, Any]:
    central = _central_db()
    source = admin_password_source(central)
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
    central = _central_db()
    if is_admin_password_configured(central):
        raise HTTPException(
            status_code=409,
            detail="Admin password is already configured. Sign in instead.",
        )
    set_db_admin_password(central, payload.password)
    create_admin_session_cookie(central, request, response)
    return {"ok": True, "authenticated": True, "password_source": "db"}


@app.post("/api/admin/login")
async def admin_login(
    payload: AdminPasswordRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    central = _central_db()
    if not is_admin_password_configured(central):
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
    if not verify_admin_password(central, payload.password):
        raise HTTPException(status_code=401, detail="Incorrect admin password.")
    create_admin_session_cookie(central, request, response)
    return {
        "ok": True,
        "authenticated": True,
        "password_source": admin_password_source(central),
    }


@app.post("/api/admin/logout")
async def admin_logout(request: Request, response: Response) -> dict[str, bool]:
    session = getattr(request.state, "admin_session", None)
    if session:
        _central_db().revoke_admin_session(session["id"])
    clear_admin_session_cookie(request, response)
    return {"ok": True}


@app.post("/api/admin/password")
async def admin_change_password(
    payload: AdminPasswordChangeRequest,
    request: Request,
    response: Response,
) -> dict[str, Any]:
    central = _central_db()
    _require_admin(request)
    if admin_password_source(central) == "env":
        raise HTTPException(
            status_code=400,
            detail="Admin password is controlled by ADMIN_PASSWORD in .env.",
        )
    if not verify_admin_password(central, payload.current_password):
        raise HTTPException(status_code=401, detail="Current password is incorrect.")
    set_db_admin_password(central, payload.new_password)
    central.revoke_all_admin_sessions()
    create_admin_session_cookie(central, request, response)
    return {"ok": True}


# ---------- Admin Readers (Multi-User) ----------

@app.get("/api/admin/users", response_model=list[AdminUserOut])
async def admin_list_users(request: Request) -> list[dict[str, Any]]:
    _require_admin_or_primary(request)
    central = _central_db()
    return [
        build_admin_user_summary(central, user)
        for user in central.list_users()
    ]


@app.post("/api/admin/users", response_model=AdminUserOut, status_code=201)
async def admin_create_user(
    payload: AdminUserCreate,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    central = _central_db()
    user = create_reader_user(
        central,
        display_name=payload.display_name,
        slug=payload.slug,
        gift_note=payload.gift_note,
        gift_note_from=payload.gift_note_from,
        change_requests_require_approval=payload.change_requests_require_approval,
        daily_auto_fetch_limit=payload.daily_auto_fetch_limit,
    )
    return build_admin_user_summary(central, user)


@app.patch("/api/admin/users/{user_id}", response_model=AdminUserOut)
async def admin_update_user(
    user_id: int,
    payload: AdminUserUpdate,
    request: Request,
) -> dict[str, Any]:
    _require_admin_or_primary(request)
    central = _central_db()
    existing = central.get_user(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Reader not found")
    updated = update_reader_user(
        central,
        user_id,
        display_name=payload.display_name,
        change_requests_require_approval=payload.change_requests_require_approval,
        daily_auto_fetch_limit=payload.daily_auto_fetch_limit,
        gift_note=payload.gift_note,
        gift_note_from=payload.gift_note_from,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Reader not found")
    return build_admin_user_summary(central, updated)


@app.delete("/api/admin/users/{user_id}")
async def admin_delete_user(
    user_id: int,
    request: Request,
) -> dict[str, bool]:
    _require_admin_or_primary(request)
    central = _central_db()
    existing = central.get_user(user_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Reader not found")
    if existing.get("is_primary"):
        raise HTTPException(status_code=400, detail="Cannot delete the primary reader.")
    if not delete_reader_user(central, user_id):
        raise HTTPException(status_code=404, detail="Reader not found")
    return {"deleted": True}


@app.get("/api/admin/settings")
async def get_admin_settings(request: Request) -> dict[str, Any]:
    _require_admin(request)
    central = _central_db()
    primary = central.ensure_primary_user()
    primary_udb = get_user_db(central, int(primary["id"]))
    return _serialize_settings(
        primary_udb,
        central,
        include_admin=True,
        current_user=primary,
    )


@app.put("/api/admin/settings")
async def update_admin_settings(
    payload: AppSettingsUpdate,
    request: Request,
) -> dict[str, Any]:
    _require_admin(request)
    central = _central_db()
    primary = central.ensure_primary_user()
    primary_udb = get_user_db(central, int(primary["id"]))
    data = payload.model_dump(exclude_unset=True)
    _apply_settings_update(data, udb=primary_udb, central=central)
    if "reader_name" in data:
        _sync_reader_name_to_user(primary_udb, central, data)
        primary = central.get_user(int(primary["id"])) or primary
    return _serialize_settings(
        primary_udb,
        central,
        include_admin=True,
        current_user=primary,
    )


# ---------- Admin Library Health & Auto-Repair ----------


@app.get("/api/admin/library-health", response_model=AdminLibraryHealthOut)
async def get_admin_library_health(
    request: Request,
    user_id: int | None = Query(default=None, ge=1),
    include_dismissed: bool = Query(default=False),
) -> dict[str, Any]:
    _require_admin(request)
    return await asyncio.to_thread(
        build_library_health_report,
        _central_db(),
        user_id=user_id,
        include_dismissed=include_dismissed,
        scan_active_non_english=False,
    )


@app.post("/api/admin/library-health/scan", response_model=AdminLibraryHealthOut)
async def scan_admin_library_health(
    request: Request,
    payload: AdminHealthScanRequest | None = None,
) -> dict[str, Any]:
    _require_admin(request)
    req = payload or AdminHealthScanRequest()
    return await run_library_health_audit(
        _central_db(),
        user_id=req.user_id,
        refresh_formatting=req.refresh_formatting,
        scan_language=req.scan_language,
    )


@app.post("/api/admin/library-health/repair/covers", response_model=AdminCoverRepairOut)
async def repair_admin_broken_covers(
    request: Request,
    payload: AdminCoverRepairRequest | None = None,
) -> dict[str, Any]:
    _require_admin(request)
    req = payload or AdminCoverRepairRequest()
    return await repair_broken_covers(
        _central_db(),
        user_id=req.user_id,
        book_id=req.book_id,
        limit=req.limit,
    )


@app.post(
    "/api/admin/library-health/repair/duplicates",
    response_model=AdminDuplicateMergeOut,
)
async def merge_admin_duplicate_isbns(
    request: Request,
    payload: AdminDuplicateMergeRequest,
) -> dict[str, Any]:
    _require_admin(request)
    try:
        return merge_duplicate_isbn_books(
            _central_db(),
            user_id=payload.user_id,
            keep_book_id=payload.keep_book_id,
            merge_book_ids=payload.merge_book_ids,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post(
    "/api/admin/library-health/repair/series-gap",
    response_model=AdminSeriesGapRepairOut,
)
async def repair_admin_series_gap(
    request: Request,
    payload: AdminSeriesGapRepairRequest,
) -> dict[str, Any]:
    _require_admin(request)
    try:
        return repair_series_gap(
            _central_db(),
            user_id=payload.user_id,
            series_name=payload.series_name,
            title=payload.title,
            author=payload.author,
            position=payload.position,
            series_id=payload.series_id,
            isbn=payload.isbn,
            cover_url=payload.cover_url,
            action=payload.action,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post(
    "/api/admin/library-health/repair/formatting",
    response_model=AdminFormattingRepairOut,
)
async def repair_admin_formatting(
    request: Request,
    payload: AdminFormattingRepairRequest | None = None,
) -> dict[str, Any]:
    _require_admin(request)
    req = payload or AdminFormattingRepairRequest()
    return await repair_formatting_issues(
        _central_db(),
        user_id=req.user_id,
        book_id=req.book_id,
        limit=req.limit,
    )


@app.post(
    "/api/admin/library-health/non-english",
    response_model=RemovedNonEnglishTitleOut,
    status_code=201,
)
async def record_admin_non_english_title(
    request: Request,
    payload: AdminNonEnglishRecordRequest,
) -> dict[str, Any]:
    _require_admin(request)
    central = _central_db()
    if payload.quarantine_epub and payload.book_id is not None:
        try:
            row = quarantine_non_english_epub(
                central,
                user_id=payload.user_id,
                book_id=payload.book_id,
                detected_language=payload.detected_language,
                reason=payload.reason,
            )
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    else:
        if not payload.title.strip():
            raise HTTPException(
                status_code=400,
                detail="Provide a book_id with quarantine_epub=true or a non-empty title.",
            )
        row = central.upsert_removed_non_english(
            user_id=payload.user_id,
            book_id=payload.book_id,
            title=payload.title.strip(),
            author=payload.author.strip(),
            isbn=payload.isbn.strip(),
            detected_language=payload.detected_language.strip() or "foreign",
            reason=payload.reason.strip() or "Queued for English re-grab.",
            revive_if_dismissed=True,
        )
    user = central.get_user(int(row["user_id"]))
    row["user_name"] = str((user or {}).get("display_name") or f"Reader #{row['user_id']}")
    return row


@app.post(
    "/api/admin/library-health/non-english/{item_id}/regrab",
    response_model=AdminNonEnglishRegrabOut,
)
async def regrab_admin_non_english_title(
    item_id: int,
    request: Request,
) -> dict[str, Any]:
    _require_admin(request)
    try:
        res = await regrab_english_for_removed_title(_central_db(), item_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    user = _central_db().get_user(int(res["item"]["user_id"]))
    res["item"]["user_name"] = str(
        (user or {}).get("display_name") or f"Reader #{res['item']['user_id']}"
    )
    return res


@app.post(
    "/api/admin/library-health/non-english/{item_id}/dismiss",
    response_model=RemovedNonEnglishTitleOut,
)
async def dismiss_admin_non_english_title(
    item_id: int,
    request: Request,
) -> dict[str, Any]:
    _require_admin(request)
    updated = _central_db().update_removed_non_english(item_id, status="dismissed")
    if not updated:
        raise HTTPException(status_code=404, detail="Non-English title record not found")
    user = _central_db().get_user(int(updated["user_id"]))
    updated["user_name"] = str(
        (user or {}).get("display_name") or f"Reader #{updated['user_id']}"
    )
    return updated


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
