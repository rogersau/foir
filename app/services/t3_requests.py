"""Service for sending in-app FOIR change requests to T3 Code."""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any
from urllib.parse import urlencode

import httpx

from app.db import Database, get_effective_setting
from app.services.recommender import _call_llm, resolve_llm_provider

logger = logging.getLogger(__name__)

ACTIVE_THREAD_STATUSES = frozenset(
    {"idle", "preparing", "queued", "starting", "running", "waiting"}
)

_READER_TAG_RE = re.compile(
    r"<reader-summary>\s*([\s\S]*?)\s*</reader-summary>",
    re.IGNORECASE,
)
_TECH_TAG_RE = re.compile(
    r"<technical-details>\s*([\s\S]*?)\s*</technical-details>",
    re.IGNORECASE,
)
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_CODE_FENCE_RE = re.compile(r"```[\s\S]*?```")
_INLINE_CODE_RE = re.compile(r"`([^`]*)`")
_FILE_URL_RE = re.compile(r"file:///\S+", re.IGNORECASE)
_LOCAL_URL_RE = re.compile(r"https?://(?:localhost|127\.0\.0\.1|host\.docker\.internal)\S*", re.IGNORECASE)
_SOURCE_FILE_RE = re.compile(
    r"\b[\w./-]+\.(?:tsx?|jsx?|py|css|scss|html|json|ya?ml|sql|sh|md)\b",
    re.IGNORECASE,
)
_DEV_CMD_RE = re.compile(
    r"\b(?:pytest|npm\s+--prefix|npm\s+run|docker\s+compose|git\s+(?:commit|checkout|merge|revert|cherry-pick)|tsc\b|uvicorn|vite\b|curl\s+-|openapi\.json|schema\.d\.ts)\b",
    re.IGNORECASE,
)
_TECHNICAL_LINE_RE = re.compile(
    r"^\s*(?:verified|backend fix|tests?|build|deploy(?:ed|ment)?|files? changed|commit|branch)\s*[:—-]",
    re.IGNORECASE,
)

DEFAULT_READER_FALLBACK = "Your requested change is ready! Reload FOIR to try it out."


class T3BridgeError(RuntimeError):
    """Raised when the T3 Code bridge is not configured or returns an error."""

    def __init__(self, message: str, *, status_code: int = 502) -> None:
        super().__init__(message)
        self.status_code = status_code


def _bridge_config(db: Database) -> tuple[str, str, str, str]:
    url = str(get_effective_setting(db, "t3_bridge_url") or "").strip().rstrip("/")
    token = str(get_effective_setting(db, "t3_bridge_token") or "").strip()
    provider = str(get_effective_setting(db, "t3_provider") or "").strip()
    model = str(get_effective_setting(db, "t3_model") or "").strip()
    return url, token, provider, model


def is_t3_configured(db: Database) -> bool:
    url, _, _, _ = _bridge_config(db)
    return bool(url)


def _headers(token: str) -> dict[str, str]:
    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        detail = str(resp.json().get("detail") or "").strip()
        if detail:
            return detail
    except Exception:
        pass
    return resp.text[:240].strip() or f"T3 Code bridge returned HTTP {resp.status_code}."


def build_change_request_prompt(
    description: str,
    *,
    page_context: str = "",
    requested_by: str = "",
    request_id: int | None = None,
) -> str:
    """Wrap the reader's plain-English request with context and strict output rules for T3 Code."""
    lines = ["In-app change request submitted from FOIR:"]
    if request_id is not None:
        lines.append(f"- Wish ID: #{request_id}")
    if requested_by.strip():
        lines.append(f"- Requested by: {requested_by.strip()}")
    if page_context.strip():
        lines.append(f"- Submitted from screen: {page_context.strip()}")
    commit_trailer = f"FOIR-Wish-Id: {request_id}" if request_id is not None else "FOIR-Wish-Id: <id>"
    lines.extend(
        [
            "",
            "Requested change:",
            description.strip(),
            "",
            "Please implement this change in FOIR, following AGENTS.md:",
            "- Preserve FOIR's Paperback & E-Ink visual style.",
            "- Stay on the current `wishes` branch in this worktree (do NOT switch to `main`).",
            "- Add or update tests as appropriate, run `npm --prefix frontend run check`, `npm --prefix frontend run build`, and `python3 -m pytest`.",
            f"- Commit your changes cleanly on the `wishes` branch in a single commit whose message ends with `{commit_trailer}`.",
            "- Rebuild and restart the Docker container (`docker compose up -d --build foir`) and verify `/api/health` once complete.",
            "",
            "IMPORTANT — Final reply format (required):",
            "End your final reply with BOTH of these exact XML blocks:",
            "<reader-summary>",
            "Write 1 to 3 short, friendly, plain-English sentences directly for the reader explaining what changed and how to use it.",
            "STRICT RULES for <reader-summary>: NO markdown formatting (no **bold**, no `backticks`, no links, no bullet lists), NO file names or file paths, NO code identifiers, and NO mentions of tests, builds, git, or Docker.",
            "</reader-summary>",
            "",
            "<technical-details>",
            "Concise developer summary for the admin console: files changed, tests run, commit SHA, and any caveats.",
            "</technical-details>",
        ]
    )
    return "\n".join(lines)


def _short_title(description: str) -> str:
    first_line = next((ln.strip() for ln in description.splitlines() if ln.strip()), "")
    if len(first_line) <= 72:
        return first_line or "FOIR change request"
    return first_line[:69].rstrip() + "..."


def extract_reply_parts(raw_reply: str) -> tuple[str, str]:
    """Split a raw agent reply into `(tagged_reader_summary, technical_details)`."""
    text = (raw_reply or "").strip()
    if not text:
        return "", ""

    reader_match = _READER_TAG_RE.search(text)
    tech_match = _TECH_TAG_RE.search(text)

    tagged_summary = reader_match.group(1).strip() if reader_match else ""
    if tech_match:
        technical = tech_match.group(1).strip()
    elif reader_match:
        remainder = _READER_TAG_RE.sub("", text).strip()
        technical = remainder or text
    else:
        technical = text

    return tagged_summary, technical


def looks_technical(text: str) -> bool:
    """Return True if a reply looks like developer output (markdown, paths, code, commands)."""
    sample = (text or "").strip()
    if not sample:
        return False
    if _FILE_URL_RE.search(sample):
        return True
    if _MD_LINK_RE.search(sample):
        return True
    if "```" in sample or "`" in sample or "**" in sample:
        return True
    if _SOURCE_FILE_RE.search(sample):
        return True
    if _DEV_CMD_RE.search(sample):
        return True
    if re.search(r"(?m)^\s*#{1,6}\s+", sample):
        return True
    bullet_lines = sum(1 for ln in sample.splitlines() if re.match(r"^\s*[-*•]\s+", ln))
    if bullet_lines >= 2 and len(sample) > 220:
        return True
    return False


def sanitize_reader_summary(text: str, *, fallback: str = DEFAULT_READER_FALLBACK) -> str:
    """Deterministically scrub markdown, file paths, and dev jargon into clean plain English."""
    raw = (text or "").strip()
    if not raw:
        return ""

    # Drop XML tags and fenced code blocks completely
    cleaned = _CODE_FENCE_RE.sub("", raw)
    cleaned = re.sub(r"</?(?:reader-summary|technical-details)>", "", cleaned, flags=re.IGNORECASE)

    # Replace markdown links: drop file links / filename labels, keep ordinary prose labels
    def _replace_link(match: re.Match[str]) -> str:
        label = match.group(1).strip()
        target = match.group(2).strip()
        if target.lower().startswith("file:") or _SOURCE_FILE_RE.search(label):
            return ""
        return label

    cleaned = _MD_LINK_RE.sub(_replace_link, cleaned)
    cleaned = _FILE_URL_RE.sub("", cleaned)
    cleaned = _LOCAL_URL_RE.sub("", cleaned)

    # Remove inline backticks: drop code-looking spans (paths, commands, identifiers with _),
    # keep quoted UI strings like `Undo` or `Removed "Book" from Watch List.`
    def _replace_code(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        if not inner:
            return ""
        if _DEV_CMD_RE.search(inner) or _SOURCE_FILE_RE.search(inner) or "/" in inner or "_" in inner:
            return ""
        return inner

    cleaned = _INLINE_CODE_RE.sub(_replace_code, cleaned)

    # Strip bold/italic/heading markers
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"__([^_]+)__", r"\1", cleaned)
    cleaned = re.sub(r"(?m)^\s*#{1,6}\s+", "", cleaned)

    # Filter out developer/verification lines and strip bullet prefixes
    kept_lines: list[str] = []
    for line in cleaned.splitlines():
        ln = re.sub(r"^\s*[-*•]\s+", "", line).strip()
        if not ln:
            continue
        if _TECHNICAL_LINE_RE.match(ln):
            continue
        if _DEV_CMD_RE.search(ln):
            continue
        # Remove remaining source filenames
        ln = _SOURCE_FILE_RE.sub("", ln)
        # Clean up artifacts left after removing file lists like "Extended , , and so..."
        ln = re.sub(r"\(\s*\)", "", ln)
        ln = re.sub(r"\s+([,.;:!?])", r"\1", ln)
        ln = re.sub(r"(?:,\s*){2,}", ", ", ln)
        ln = re.sub(r"\b(?:in|from|updated|extended|edited|modified)\s+(?:and\s+)?(?=[,.;:]|$)", "", ln, flags=re.IGNORECASE)
        ln = re.sub(r"\s{2,}", " ", ln).strip(" ,;:-")
        if len(ln) >= 8:
            kept_lines.append(ln)

    joined = " ".join(kept_lines)
    joined = re.sub(r"\s{2,}", " ", joined).strip()

    # Keep at most 3 sentences / ~380 chars so mobile cards stay tidy
    if len(joined) > 380:
        sentences = re.split(r"(?<=[.!?])\s+", joined)
        picked: list[str] = []
        total = 0
        for sent in sentences:
            if not sent:
                continue
            if picked and total + len(sent) + 1 > 380:
                break
            picked.append(sent)
            total += len(sent) + 1
            if len(picked) >= 3:
                break
        joined = " ".join(picked).strip()
        if len(joined) > 380:
            joined = joined[:377].rstrip(" ,;:-") + "…"

    if not joined or len(joined) < 12:
        return fallback
    return joined


async def _rewrite_for_reader_via_llm(
    db: Database,
    *,
    description: str,
    raw_reply: str,
) -> str:
    """Use FOIR's internal fast LLM to rewrite a technical coding-agent reply into
    1-3 warm, plain-English sentences for the reader."""
    provider = resolve_llm_provider(db)
    if provider == "none":
        return ""

    system_prompt = (
        "You turn developer release notes into a short, friendly, plain-English update "
        "for a non-technical person using a cozy book-tracking app called FOIR. "
        "Write 1 to 3 short sentences explaining what changed for them and how to use it. "
        "STRICT RULES: Plain text only. NO markdown, NO asterisks or bold, NO backticks, "
        "NO bullet points, NO links, NO file names or paths, NO code terms, and NO mentions "
        "of tests, builds, git, branches, or Docker."
    )
    user_prompt = (
        f"What the reader asked for:\n{description.strip() or '(not specified)'}\n\n"
        f"Developer notes to translate into plain English:\n{raw_reply.strip()[:3500]}\n\n"
        "Return ONLY the 1 to 3 plain-English sentences for the reader."
    )
    try:
        rewritten = await asyncio.wait_for(
            _call_llm(db, provider, system_prompt, user_prompt),
            timeout=15.0,
        )
        cleaned = sanitize_reader_summary(rewritten, fallback="")
        if cleaned and not looks_technical(cleaned):
            return cleaned
    except Exception as exc:
        logger.debug("LLM reader-summary rewrite skipped/failed: %s", exc)
    return ""


async def resolve_reader_summary(
    db: Database,
    raw_reply: str,
    *,
    description: str = "",
    allow_llm: bool = True,
) -> tuple[str, str]:
    """Return `(reader_summary, technical_details)` guaranteed to be reader-friendly."""
    raw = (raw_reply or "").strip()
    if not raw:
        return "", ""

    tagged_summary, technical = extract_reply_parts(raw)
    if tagged_summary:
        cleaned_tagged = sanitize_reader_summary(tagged_summary, fallback="")
        if cleaned_tagged and not looks_technical(cleaned_tagged):
            return cleaned_tagged, technical

    source_for_summary = tagged_summary or raw
    if not looks_technical(source_for_summary):
        clean_plain = sanitize_reader_summary(source_for_summary, fallback=DEFAULT_READER_FALLBACK)
        return clean_plain, technical

    if allow_llm:
        rewritten = await _rewrite_for_reader_via_llm(
            db,
            description=description,
            raw_reply=source_for_summary,
        )
        if rewritten:
            return rewritten, technical

    return sanitize_reader_summary(source_for_summary, fallback=DEFAULT_READER_FALLBACK), technical


async def ensure_plain_summary_for_record(
    db: Database,
    record: dict[str, Any],
    *,
    allow_llm: bool = True,
) -> dict[str, Any]:
    """Backfill/clean `reader_summary` and `technical_details` on existing records so
    the reader modal never shows raw technical markdown."""
    status = str(record.get("status") or "").strip().lower()
    if status in ("pending_approval", "declined"):
        return record
    existing_summary = str(record.get("reader_summary") or "").strip()
    raw_source = str(record.get("technical_details") or record.get("last_reply") or "").strip()

    if not raw_source:
        return record

    needs_update = (
        not existing_summary
        or looks_technical(existing_summary)
        or not str(record.get("technical_details") or "").strip()
        or str(record.get("last_reply") or "").strip() != existing_summary
    )
    if not needs_update:
        return record

    summary, technical = await resolve_reader_summary(
        db,
        raw_source,
        description=str(record.get("description") or ""),
        allow_llm=allow_llm,
    )
    updated = db.update_change_request(
        int(record["id"]),
        reader_summary=summary,
        technical_details=technical or raw_source,
        last_reply=summary,
    )
    return updated or record


async def check_t3_bridge_status(db: Database) -> dict[str, Any]:
    url, token, provider, model = _bridge_config(db)
    if not url:
        return {
            "configured": False,
            "reachable": False,
            "detail": "T3 Code bridge URL is not configured yet (set T3_BRIDGE_URL in .env or Settings).",
            "provider": provider,
            "model": model,
            "wishes_branch": "",
        }
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(f"{url}/health", headers=_headers(token))
        if resp.status_code == 401:
            return {
                "configured": True,
                "reachable": False,
                "detail": "T3 Code bridge rejected the token (401 Unauthorized).",
                "provider": provider,
                "model": model,
                "wishes_branch": "",
            }
        resp.raise_for_status()
        payload = resp.json()
        return {
            "configured": True,
            "reachable": bool(payload.get("ok", True)),
            "detail": "Connected to T3 Code.",
            "project": payload.get("project", ""),
            "provider": provider,
            "model": model,
            "wishes_branch": str(payload.get("wishes_branch") or ""),
        }
    except Exception as exc:
        return {
            "configured": True,
            "reachable": False,
            "detail": f"Could not reach T3 Code bridge at {url}: {exc}",
            "provider": provider,
            "model": model,
            "wishes_branch": "",
        }


async def submit_change_request(
    db: Database,
    *,
    description: str,
    page_context: str = "",
    requested_by: str = "",
    user_id: int = 1,
) -> dict[str, Any]:
    url, token, provider, model = _bridge_config(db)
    if not url:
        raise T3BridgeError(
            "T3 Code bridge is not configured yet. Set T3_BRIDGE_URL in .env or Settings."
        )

    title = _short_title(description)
    # Create the DB record first so the prompt and commit trailer include the exact Wish ID.
    draft = db.create_change_request(
        title=title,
        description=description,
        page_context=page_context,
        requested_by=requested_by,
        status="starting",
        user_id=user_id,
    )
    request_id = int(draft["id"])

    prompt = build_change_request_prompt(
        description,
        page_context=page_context,
        requested_by=requested_by,
        request_id=request_id,
    )
    payload: dict[str, Any] = {
        "prompt": prompt,
        "title": title,
        "request_id": request_id,
        "use_wishes_branch": True,
    }
    if provider:
        payload["provider"] = provider
    if model:
        payload["model"] = model

    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{url}/threads",
                headers=_headers(token),
                json=payload,
            )
    except Exception as exc:
        db.delete_change_request(request_id)
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        db.delete_change_request(request_id)
        raise T3BridgeError(_extract_error_detail(resp), status_code=502)

    data = resp.json()
    updated = db.update_change_request(
        request_id,
        title=str(data.get("title") or title),
        thread_id=str(data.get("thread_id") or ""),
        thread_link=str(data.get("link") or ""),
        status=str(data.get("status") or "starting"),
        git_branch=str(data.get("git_branch") or ""),
        base_sha=str(data.get("base_sha") or ""),
    )
    return updated or draft


def create_pending_change_request(
    db: Database,
    *,
    description: str,
    page_context: str = "",
    requested_by: str = "",
    user_id: int = 1,
) -> dict[str, Any]:
    """Create a gated wish that waits for admin approval before reaching T3 Code."""
    return db.create_change_request(
        title=_short_title(description),
        description=description,
        page_context=page_context,
        requested_by=requested_by,
        status="pending_approval",
        user_id=user_id,
    )


async def approve_and_dispatch_change_request(
    db: Database,
    request_id: int,
) -> dict[str, Any]:
    """Approve a pending-approval wish and dispatch it to the T3 Code bridge."""
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.", status_code=404)
    if str(record.get("status") or "").strip() != "pending_approval":
        raise T3BridgeError(
            "Only pending-approval wishes can be approved.",
            status_code=400,
        )

    url, token, provider, model = _bridge_config(db)
    if not url:
        raise T3BridgeError(
            "T3 Code bridge is not configured yet. Set T3_BRIDGE_URL in .env or Settings."
        )

    description = str(record.get("description") or "")
    page_context = str(record.get("page_context") or "")
    requested_by = str(record.get("requested_by") or "")
    title = str(record.get("title") or "").strip() or _short_title(description)

    prompt = build_change_request_prompt(
        description,
        page_context=page_context,
        requested_by=requested_by,
        request_id=request_id,
    )
    payload: dict[str, Any] = {
        "prompt": prompt,
        "title": title,
        "request_id": request_id,
        "use_wishes_branch": True,
    }
    if provider:
        payload["provider"] = provider
    if model:
        payload["model"] = model

    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{url}/threads",
                headers=_headers(token),
                json=payload,
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        raise T3BridgeError(_extract_error_detail(resp), status_code=502)

    data = resp.json()
    updated = db.update_change_request(
        request_id,
        title=str(data.get("title") or title),
        thread_id=str(data.get("thread_id") or ""),
        thread_link=str(data.get("link") or ""),
        status=str(data.get("status") or "starting"),
        git_branch=str(data.get("git_branch") or ""),
        base_sha=str(data.get("base_sha") or ""),
        error="",
    )
    return updated or record


def decline_change_request(
    db: Database,
    request_id: int,
    *,
    reason: str = "",
) -> dict[str, Any]:
    """Decline a pending-approval wish without dispatching it."""
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.", status_code=404)
    if str(record.get("status") or "").strip() != "pending_approval":
        raise T3BridgeError(
            "Only pending-approval wishes can be declined.",
            status_code=400,
        )
    summary = (reason or "").strip() or "Not this time — declined by admin."
    updated = db.update_change_request(
        request_id,
        status="declined",
        reader_summary=summary,
    )
    return updated or record


async def refresh_change_request(db: Database, request_id: int) -> dict[str, Any] | None:
    record = db.get_change_request(request_id)
    if not record:
        return None
    thread_id = record.get("thread_id") or ""
    url, token, _, _ = _bridge_config(db)
    if not thread_id or not url:
        return await ensure_plain_summary_for_record(db, record)

    params: dict[str, str] = {"request_id": str(request_id)}
    if record.get("base_sha"):
        params["base_sha"] = str(record["base_sha"])
    if record.get("title"):
        params["title"] = str(record["title"])[:120]

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{url}/threads/{thread_id}?{urlencode(params)}",
                headers=_headers(token),
            )
        if resp.status_code >= 400:
            return await ensure_plain_summary_for_record(db, record)
        data = resp.json()
    except Exception:
        return await ensure_plain_summary_for_record(db, record)

    status = str(data.get("status") or record["status"])
    if data.get("waiting_for_input"):
        status = "waiting"

    raw_reply = str(data.get("last_reply") or "").strip()
    reader_summary: str | None = None
    technical_details: str | None = None
    if raw_reply:
        # Avoid re-running LLM summarization on every poll if raw reply hasn't changed.
        if (
            raw_reply == str(record.get("technical_details") or "").strip()
            and str(record.get("reader_summary") or "").strip()
            and not looks_technical(str(record.get("reader_summary") or ""))
        ):
            reader_summary = str(record["reader_summary"]).strip()
            technical_details = str(record["technical_details"]).strip()
        else:
            reader_summary, technical_details = await resolve_reader_summary(
                db,
                raw_reply,
                description=str(record.get("description") or ""),
                allow_llm=True,
            )

    commit_sha = str(data.get("commit_sha") or "").strip() or None
    git_branch = str(data.get("git_branch") or "").strip() or None
    files_changed_raw = data.get("files_changed")
    files_changed = (
        [str(f) for f in files_changed_raw if str(f).strip()]
        if isinstance(files_changed_raw, list) and files_changed_raw
        else None
    )
    diff_stat = str(data.get("diff_stat") or "").strip() or None

    git_state: str | None = None
    if commit_sha and not record.get("git_state"):
        git_state = "committed"

    updated = db.update_change_request(
        request_id,
        title=str(data.get("title") or "") or None,
        thread_link=str(data.get("link") or "") or None,
        status=status,
        last_reply=reader_summary if reader_summary is not None else None,
        reader_summary=reader_summary,
        technical_details=technical_details,
        git_branch=git_branch,
        commit_sha=commit_sha,
        files_changed=files_changed,
        diff_stat=diff_stat,
        git_state=git_state,
        error=str(data.get("error") or ""),
    )
    return updated or record


async def send_change_request_followup(
    db: Database,
    request_id: int,
    message: str,
) -> dict[str, Any]:
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.", status_code=404)
    status = str(record.get("status") or "").strip()
    thread_id = record.get("thread_id") or ""
    if status in ("pending_approval", "declined") or not thread_id:
        raise T3BridgeError(
            "This wish is not linked to an active thread yet.",
            status_code=400,
        )
    url, token, _, _ = _bridge_config(db)
    if not url:
        raise T3BridgeError("T3 Code bridge is not configured.")

    followup_prompt = (
        f"{message.strip()}\n\n"
        "(Reminder: commit any changes on the `wishes` branch with "
        f"`FOIR-Wish-Id: {request_id}`, rebuild/restart FOIR, and end your reply with "
        "<reader-summary> in plain English and <technical-details> for the admin.)"
    )

    try:
        async with httpx.AsyncClient(timeout=25.0) as client:
            resp = await client.post(
                f"{url}/threads/{thread_id}/messages",
                headers=_headers(token),
                json={"message": followup_prompt},
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        raise T3BridgeError(_extract_error_detail(resp), status_code=502)

    updated = db.update_change_request(request_id, status="running", error="")
    return updated or record


async def get_change_request_diff(db: Database, request_id: int) -> dict[str, Any]:
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.", status_code=404)
    commit_sha = str(record.get("commit_sha") or "").strip()
    if not commit_sha:
        raise T3BridgeError(
            "No git commit is recorded for this change request.",
            status_code=404,
        )
    url, token, _, _ = _bridge_config(db)
    if not url:
        raise T3BridgeError("T3 Code bridge is not configured.")

    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.get(
                f"{url}/git/commits/{commit_sha}",
                headers=_headers(token),
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        raise T3BridgeError(
            _extract_error_detail(resp),
            status_code=resp.status_code if resp.status_code in (400, 404, 409) else 502,
        )

    data = resp.json()
    return {
        "request_id": request_id,
        "git_branch": str(data.get("git_branch") or record.get("git_branch") or ""),
        "commit_sha": str(data.get("commit_sha") or commit_sha),
        "subject": str(data.get("subject") or ""),
        "files_changed": list(data.get("files_changed") or []),
        "diff_stat": str(data.get("diff_stat") or ""),
        "diff": str(data.get("diff") or ""),
        "truncated": bool(data.get("truncated", False)),
        "in_main": bool(data.get("in_main", False)),
    }


async def revert_change_request(
    db: Database,
    request_id: int,
    *,
    rebuild: bool = True,
) -> dict[str, Any]:
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.", status_code=404)
    commit_sha = str(record.get("commit_sha") or "").strip()
    if not commit_sha:
        raise T3BridgeError(
            "This change request has no recorded commit to revert.",
            status_code=400,
        )
    if record.get("git_state") == "reverted":
        raise T3BridgeError("This change request has already been reverted.", status_code=409)

    url, token, _, _ = _bridge_config(db)
    if not url:
        raise T3BridgeError("T3 Code bridge is not configured.")

    try:
        async with httpx.AsyncClient(timeout=320.0) as client:
            resp = await client.post(
                f"{url}/git/revert",
                headers=_headers(token),
                json={"commit_sha": commit_sha, "rebuild": rebuild},
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        raise T3BridgeError(
            _extract_error_detail(resp),
            status_code=resp.status_code if resp.status_code in (400, 404, 409) else 502,
        )

    data = resp.json()
    reverted_sha = str(data.get("reverted_commit_sha") or "").strip()
    updated = db.update_change_request(
        request_id,
        git_state="reverted",
        reverted_commit_sha=reverted_sha,
    )
    return {
        "ok": True,
        "action": "revert",
        "message": (
            f"Reverted commit {commit_sha[:8]} on {data.get('git_branch') or 'wishes'}"
            + (" and restarting FOIR…" if data.get("redeploying") else ".")
        ),
        "redeploying": bool(data.get("redeploying", False)),
        "request": updated or record,
    }


async def merge_change_request_to_main(db: Database, request_id: int) -> dict[str, Any]:
    record = db.get_change_request(request_id)
    if not record:
        raise T3BridgeError("Change request not found.", status_code=404)
    commit_sha = str(record.get("commit_sha") or "").strip()
    if not commit_sha:
        raise T3BridgeError(
            "This change request has no recorded commit to merge.",
            status_code=400,
        )
    if record.get("git_state") == "reverted":
        raise T3BridgeError(
            "Cannot merge a reverted change request into main.",
            status_code=409,
        )

    url, token, _, _ = _bridge_config(db)
    if not url:
        raise T3BridgeError("T3 Code bridge is not configured.")

    try:
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{url}/git/merge",
                headers=_headers(token),
                json={"commit_sha": commit_sha},
            )
    except Exception as exc:
        raise T3BridgeError(f"Could not reach T3 Code bridge: {exc}") from exc

    if resp.status_code >= 400:
        raise T3BridgeError(
            _extract_error_detail(resp),
            status_code=resp.status_code if resp.status_code in (400, 404, 409) else 502,
        )

    data = resp.json()
    main_branch = str(data.get("main_branch") or "main")
    already = bool(data.get("already_merged", False))
    updated = db.update_change_request(request_id, git_state="merged")
    return {
        "ok": True,
        "action": "merge",
        "message": (
            f"Commit {commit_sha[:8]} was already in {main_branch}."
            if already
            else f"Merged commit {commit_sha[:8]} into {main_branch}."
        ),
        "redeploying": False,
        "request": updated or record,
    }
