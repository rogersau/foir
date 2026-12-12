"""FastAPI entrypoint for FOIR (Fuck Off I'm Reading)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import settings
from app.db import Database, get_effective_setting
from app.models import (
    AppSettingsUpdate,
    BookCreate,
    BookOut,
    BookUpdate,
    ImportResult,
    RecommendationRequest,
    RecommendationResponse,
    SavedMoodCreate,
    SavedMoodOut,
    SendToKindleRequest,
    ShelfType,
    TasteProfileOut,
    TasteProfilePreferences,
    TbrPickRequest,
)
from app.services.importers import (
    import_amazon_export,
    import_goodreads_csv,
    import_kindle_clippings,
    import_quick_list,
    import_storygraph_csv,
)
from app.services.book_code import code_matches_identifiers, detect_book_code
from app.services.epub_validation import validate_epub
from app.services.hardcover import (
    is_hardcover_configured,
    sync_hardcover_library,
    test_hardcover_connection,
)
from app.services.kindle_delivery import _sanitize_filename, send_epub_to_kindle
from app.services.matching import match_score
from app.services.metadata import search_catalog
from app.services.profile import build_taste_profile
from app.services.recommender import (
    enrich_library_books,
    generate_taste_summary,
    get_recommendations,
    pick_from_tbr,
    resolve_llm_provider,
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
}

app = FastAPI(title="FOIR — Fuck Off I'm Reading", version="1.0.0")
db = Database()


@app.get("/api/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "app": settings.app_name,
        "llm_provider": resolve_llm_provider(db),
        "hardcover_configured": is_hardcover_configured(db),
        "sources": list_sources_info(db),
    }


# ---------- Books / Library ----------

@app.get("/api/books", response_model=list[BookOut])
async def list_books(
    shelf: str = Query(default="all"),
    search: str = Query(default=""),
) -> list[dict[str, Any]]:
    return db.list_books(shelf=shelf, search=search)


@app.post("/api/books", response_model=BookOut)
async def add_book(payload: BookCreate) -> dict[str, Any]:
    book, _ = db.upsert_book(payload.model_dump())
    return book


@app.patch("/api/books/{book_id}", response_model=BookOut)
async def update_book(book_id: int, payload: BookUpdate) -> dict[str, Any]:
    updated = db.update_book(book_id, payload.model_dump(exclude_unset=True))
    if not updated:
        raise HTTPException(status_code=404, detail="Book not found")
    return updated


@app.delete("/api/books/{book_id}")
async def delete_book(book_id: int) -> dict[str, bool]:
    if not db.delete_book(book_id):
        raise HTTPException(status_code=404, detail="Book not found")
    return {"deleted": True}


@app.get("/api/catalog/search")
async def catalog_search(q: str = Query(..., min_length=1)) -> list[dict[str, Any]]:
    return await search_catalog(q)


@app.post("/api/books/enrich")
async def enrich_books(
    limit: int = Query(default=20, ge=1, le=50),
    retry: bool = Query(default=False),
) -> dict[str, int]:
    return await enrich_library_books(db, limit=limit, retry=retry)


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


@app.get("/api/recommendations/history")
async def recommendation_history() -> list[dict[str, Any]]:
    return db.get_recent_recommendations(limit=8)


@app.post("/api/tbr/pick", response_model=RecommendationResponse)
async def tbr_pick(req: TbrPickRequest) -> RecommendationResponse:
    return await pick_from_tbr(db, req)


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


@app.get("/api/fetch-epub")
async def fetch_epub(
    title: str = Query(default=""),
    author: str = Query(default=""),
    code: str = Query(default=""),
    isbn: str = Query(default=""),
    book_code_id: str = Query(default="", alias="id"),
    source: str = Query(default="", description="Limit to one source_id, e.g. mirror"),
    save: bool = Query(default=False, description="Also save the validated EPUB into the books directory"),
) -> Response:
    """Fetch, strictly match, and structurally validate an EPUB, then return it.

    Provide ``title`` (optionally ``author``) and/or a ``code`` (ISBN-10/13,
    MD5/record id, numeric id, or ASIN — auto-detected). Sources are tried
    in priority order (configured mirror, zlib CLI, local library, OPDS,
    Gutenberg, opt-in web search). The first download that is a structurally
    valid EPUB *and* passes the strict title/author (or code-vs-identifier)
    match is streamed back as ``application/epub+zip``. Wrong-book or
    corrupt downloads are rejected and the next source is tried.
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

    tried: list[dict[str, Any]] = []
    if skipped_note:
        tried.append({"source": source.strip(), "status": "not_configured", "detail": skipped_note})
    saw_candidate_bytes = False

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
            for opt in options[:3]:
                try:
                    epub_bytes, filename = await src.fetch_epub(opt.file_id, opt.url, client, db)
                except Exception as exc:
                    tried.append(
                        {"source": src.source_id, "status": "download_failed", "url": opt.url, "detail": str(exc)}
                    )
                    continue
                saw_candidate_bytes = True
                validation = validate_epub(epub_bytes)
                if not validation.valid:
                    tried.append(
                        {
                            "source": src.source_id,
                            "status": "invalid_epub",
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
                            "url": opt.url,
                            "score": round(score, 3),
                            "epub_title": validation.title,
                            "epub_creator": validation.creator,
                        }
                    )
                    continue

                safe_name = _sanitize_filename(
                    validation.title or title or opt.details or "book",
                    validation.creator or author,
                    fallback=filename or "book.epub",
                )
                if save:
                    try:
                        settings.books_dir.mkdir(parents=True, exist_ok=True)
                        (settings.books_dir / safe_name).write_bytes(epub_bytes)
                    except Exception as exc:
                        tried.append({"source": src.source_id, "status": "save_failed", "detail": str(exc)})

                headers = {
                    "Content-Disposition": f'attachment; filename="{safe_name}"',
                    "X-FOIR-Source": src.source_id,
                    "X-FOIR-Validated": "epub-structure-ok",
                    "X-FOIR-Match-Score": f"{score:.3f}",
                }
                if validation.title:
                    headers["X-FOIR-Epub-Title"] = validation.title[:200]
                return Response(content=epub_bytes, media_type="application/epub+zip", headers=headers)

    status = 422 if saw_candidate_bytes else 404
    detail = (
        "Candidate EPUB(s) were downloaded but rejected (invalid EPUB or "
        "title/author mismatch). See 'tried'."
        if saw_candidate_bytes
        else "No EPUB found for this title/code in any configured source. "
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
        return await send_epub_to_kindle(
            db,
            epub_bytes=epub_bytes,
            title=req.title,
            author=req.author,
            filename=filename,
            kindle_email_override=req.kindle_email,
        )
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
        return await send_epub_to_kindle(
            db,
            epub_bytes=content,
            title=title or (file.filename or "book"),
            author=author,
            filename=file.filename or "book.epub",
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# ---------- Settings ----------

@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    keys = [
        "reader_name",
        "gift_note",
        "gift_note_from",
        "llm_provider",
        "openai_api_key",
        "openai_base_url",
        "openai_model",
        "anthropic_api_key",
        "anthropic_model",
        "gemini_api_key",
        "gemini_model",
        "ollama_base_url",
        "ollama_model",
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
    ]
    out: dict[str, Any] = {
        "effective_llm_provider": resolve_llm_provider(db),
        "hardcover_configured": is_hardcover_configured(db),
    }
    for k in keys:
        val = get_effective_setting(db, k)
        if k in SECRET_KEYS:
            out[k] = ""
            out[f"{k}_set"] = bool(str(val).strip())
        else:
            out[k] = val
    return out


@app.put("/api/settings")
async def update_settings(payload: AppSettingsUpdate) -> dict[str, Any]:
    data = payload.model_dump(exclude_unset=True)
    # Never overwrite an existing secret with an empty string unless explicitly non-empty
    cleaned: dict[str, Any] = {}
    for k, v in data.items():
        if k in SECRET_KEYS and (v is None or str(v).strip() == ""):
            continue
        cleaned[k] = v
    db.set_settings_overrides(cleaned)
    return await get_settings()


# ---------- Frontend ----------

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/")
async def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.json")
async def pwa_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js")
async def service_worker() -> FileResponse:
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript")
