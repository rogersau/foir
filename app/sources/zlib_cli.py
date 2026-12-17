"""Z-Library book source backed by the `zlib` CLI (https://github.com/heartleo/zlib).

The CLI owns the Z-Library account: domains, login, session cookies, retries and
downloads all live in ``~/.config/zlib`` on the machine running FOIR. This
source only shells out to the binary in its non-interactive JSON mode:

- ``zlib search "<title author>" --json --count N --ext epub`` for candidates,
- ``zlib download "<id:hash>" --dir <tmp> --json`` for the file itself,
- ``zlib history --json --page N`` for the account's download history
  (``fetch_history_page``, used by ``app/services/zlib_history.py``).

Credentials never pass through FOIR: log in once with ``zlib login`` (see the
README). A missing binary, a logged-out session or an unreachable domain makes
this source offer nothing; the next configured source is tried instead.

Exit codes are the CLI's documented contract: 3 means "not logged in", 4 a
network/mirror problem, 2 a usage error.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

from app.config import settings
from app.db import Database, get_effective_setting
from app.models import SourceOption
from app.services.book_code import BookCode, detect_book_code
from app.services.epub_language import (
    effective_epub_language,
    has_foreign_edition_marker,
    language_matches,
)
from app.services.epub_validation import MAX_EPUB_BYTES
from app.services.matching import match_score
from app.sources.base import BookQuery, BookSource

# Results requested per search; enough to survive a few wrong editions.
SEARCH_RESULT_COUNT = 10
SEARCH_TIMEOUT_SECONDS = 45.0
DOWNLOAD_TIMEOUT_SECONDS = 600.0
# A history page may also fetch book details for entries that lack a format or
# size, so it gets a little longer than a search.
HISTORY_TIMEOUT_SECONDS = 60.0
# Candidate must clear this bar to be offered (the caller re-checks strictly
# against the EPUB's own metadata before serving the file).
MIN_CANDIDATE_SCORE = 0.5
MAX_OPTIONS = 3
# After a "not logged in" answer, do not spawn the CLI again for this long.
AUTH_RETRY_SECONDS = 120.0

# `zlib download` only accepts the complete id:hash reference.
ZLIB_REF_RE = re.compile(r"^[A-Za-z0-9]+:[A-Za-z0-9]+$")

EXIT_USAGE = 2
EXIT_AUTH = 3
EXIT_NETWORK = 4
EXIT_CANCELLED = 130

_auth_blocked_until = 0.0


class ZlibCliError(RuntimeError):
    """The zlib CLI could not complete a command."""

    def __init__(self, message: str, *, exit_code: int | None = None) -> None:
        super().__init__(message)
        self.exit_code = exit_code


def reset_zlib_cli_state() -> None:
    """Forget the cached "not logged in" state (used by tests)."""
    global _auth_blocked_until
    _auth_blocked_until = 0.0


def zlib_binary(db: Database) -> str | None:
    """Path of the zlib executable: the configured one, else `zlib` on PATH."""
    explicit = (get_effective_setting(db, "zlib_cli_path") or "").strip()
    if explicit:
        path = Path(explicit).expanduser()
        return str(path) if path.is_file() and os.access(path, os.X_OK) else None
    return shutil.which("zlib")


def _auth_blocked() -> bool:
    return time.monotonic() < _auth_blocked_until


def _note_auth_failure() -> None:
    global _auth_blocked_until
    _auth_blocked_until = time.monotonic() + AUTH_RETRY_SECONDS


def _tail(text: str, limit: int = 300) -> str:
    """Last non-empty line of CLI output, trimmed for use in an error message."""
    lines = [ln.strip() for ln in (text or "").splitlines() if ln.strip()]
    return lines[-1][:limit] if lines else ""


def _subprocess_env() -> dict[str, str]:
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    # The CLI runs in an empty working directory, so it never reads FOIR's
    # .env itself; forward its ZLIB_* settings from there instead.
    for key, value in _dotenv_zlib_settings().items():
        env.setdefault(key, value)
    return env


@lru_cache(maxsize=1)
def _dotenv_zlib_settings() -> dict[str, str]:
    env_file = settings.model_config.get("env_file")
    if not env_file:
        return {}
    try:
        from dotenv import dotenv_values

        values = dotenv_values(env_file)
    except Exception:
        return {}
    return {
        str(k): str(v)
        for k, v in values.items()
        if k and str(k).startswith("ZLIB_") and v is not None
    }


async def _run(
    binary: str,
    args: list[str],
    *,
    timeout: float,
    cwd: str,
) -> tuple[int, str, str]:
    """Run the CLI without a terminal and return (exit code, stdout, stderr)."""
    try:
        proc = await asyncio.create_subprocess_exec(
            binary,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=_subprocess_env(),
        )
    except OSError as exc:
        raise ZlibCliError(f"Could not run the zlib CLI ({binary}): {exc}") from exc
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        proc.kill()
        await proc.communicate()
        raise ZlibCliError(
            f"zlib {args[0]} timed out after {timeout:.0f}s."
        ) from None
    return (
        proc.returncode or 0,
        stdout.decode("utf-8", "replace"),
        stderr.decode("utf-8", "replace"),
    )


def _raise_for_exit(code: int, stderr: str, action: str) -> None:
    """Turn a non-zero CLI exit code into a ZlibCliError with a usable hint."""
    detail = _tail(stderr)
    suffix = f": {detail}" if detail else "."
    if code == EXIT_AUTH:
        _note_auth_failure()
        raise ZlibCliError(
            f"zlib is not logged in (or the session expired); run `zlib login` "
            f"for the FOIR user, then retry{suffix}",
            exit_code=code,
        )
    if code == EXIT_NETWORK:
        raise ZlibCliError(
            f"zlib could not reach a Z-Library domain; run `zlib doctor`{suffix}",
            exit_code=code,
        )
    if code == EXIT_USAGE:
        raise ZlibCliError(f"zlib rejected the {action} arguments{suffix}", exit_code=code)
    if code == EXIT_CANCELLED:
        raise ZlibCliError(f"zlib {action} was cancelled{suffix}", exit_code=code)
    raise ZlibCliError(f"zlib {action} failed (exit {code}){suffix}", exit_code=code)


def _parse_json(stdout: str) -> dict[str, Any]:
    """Parse the CLI's single JSON document; fall back to its last line."""
    text = (stdout or "").strip()
    if not text:
        raise ZlibCliError("zlib printed no JSON output.")
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        try:
            data = json.loads(text.splitlines()[-1])
        except (json.JSONDecodeError, IndexError) as exc:
            raise ZlibCliError("zlib printed output that is not JSON.") from exc
    if not isinstance(data, dict):
        raise ZlibCliError("zlib printed an unexpected JSON document.")
    return data


def _clean_isbn(value: Any) -> str:
    return re.sub(r"[\s\-]", "", str(value or "")).upper()


def _book_matches_code(book: dict[str, Any], code: BookCode) -> bool:
    """True when the record lists the requested ISBN / id."""
    if not code.value:
        return False
    target = _clean_isbn(code.value)
    for key in ("isbn", "isbn_10", "isbn_13", "id"):
        if _clean_isbn(book.get(key)) == target:
            return True
    return False


def _describe(book: dict[str, Any]) -> str:
    authors = ", ".join(str(a) for a in (book.get("authors") or []) if a)
    parts = [str(book.get("name") or "").strip()]
    if authors:
        parts.append(authors)
    for key in ("year", "language", "size"):
        value = str(book.get(key) or "").strip()
        if value and value != "0":
            parts.append(value)
    return " · ".join(p for p in parts if p)


class ZlibCliSource(BookSource):
    source_id = "zlib_cli"
    display_name = "Z-Library (zlib CLI)"
    description = (
        "Searches and downloads EPUBs through the zlib CLI "
        "(github.com/heartleo/zlib) using the session saved by `zlib login`."
    )
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        return bool(get_effective_setting(db, "zlib_cli_enabled")) and zlib_binary(db) is not None

    def _option(self, ref: str, details: str, url: str = "") -> SourceOption:
        return SourceOption(
            source_id=self.source_id,
            source_name=self.display_name,
            kind="epub",
            label="EPUB from Z-Library",
            url=url,
            file_id=ref,
            format="epub",
            can_send_to_kindle=True,
            details=details,
        )

    # -- search -----------------------------------------------------------

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        binary = zlib_binary(db)
        if not binary:
            return []
        if _auth_blocked():
            raise ZlibCliError(
                "zlib is not logged in (or the session expired); run `zlib login` "
                "for the FOIR user, then retry."
            )

        raw_code = (query.code or query.isbn or "").strip()
        if ZLIB_REF_RE.match(raw_code):
            # A complete id:hash reference needs no search.
            return [self._option(raw_code, query.title or raw_code)]

        code = detect_book_code(raw_code)
        term = f"{query.title} {query.author}".strip() or raw_code
        if not term:
            return []

        args = ["search", term, "--json", "--count", str(SEARCH_RESULT_COUNT), "--ext", "epub"]
        language = effective_epub_language(db, self.source_id)
        if language:
            args += ["--language", language]

        # An empty working directory keeps a stray .env from changing the CLI's
        # own settings (it reads ./.env before ~/.config/zlib/.env).
        with tempfile.TemporaryDirectory(prefix="foir-zlib-") as workdir:
            exit_code, stdout, stderr = await _run(
                binary, args, timeout=SEARCH_TIMEOUT_SECONDS, cwd=workdir
            )
        if exit_code != 0:
            _raise_for_exit(exit_code, stderr, "search")

        books = _parse_json(stdout).get("books") or []
        scored: list[tuple[float, int, dict[str, Any]]] = []
        for book in books:
            if not isinstance(book, dict):
                continue
            ref = str(book.get("id") or "").strip()
            if not ZLIB_REF_RE.match(ref):
                continue  # no hash: `zlib download` cannot fetch it
            if str(book.get("extension") or "").strip().lower() not in ("", "epub"):
                continue
            book_name = str(book.get("name") or "")
            book_lang = str(book.get("language") or "").strip()
            if language:
                if not language_matches(book_lang, language, allow_unknown=True):
                    continue
                if has_foreign_edition_marker(book_name, language):
                    continue
            if _book_matches_code(book, code):
                score = 1.0
            elif query.title.strip():
                score = match_score(
                    query.title,
                    query.author,
                    book_name,
                    ", ".join(str(a) for a in (book.get("authors") or []) if a),
                )
            else:
                score = 0.9  # code-only search that matched no identifier
            if score >= MIN_CANDIDATE_SCORE:
                lang_rank = (
                    1
                    if language and language_matches(book_lang, language, allow_unknown=False)
                    else 0
                )
                scored.append((score, lang_rank, book))

        scored.sort(key=lambda triple: (triple[0], triple[1]), reverse=True)
        return [
            self._option(
                str(book["id"]).strip(),
                _describe(book),
                url=str(book.get("url") or ""),
            )
            for _, _, book in scored[:MAX_OPTIONS]
        ]

    # -- download ----------------------------------------------------------

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        binary = zlib_binary(db)
        if not binary:
            raise ZlibCliError("The zlib CLI is not installed or not executable.")
        ref = (file_id or "").strip()
        if not ZLIB_REF_RE.match(ref):
            raise ValueError(
                "A Z-Library id:hash reference is required (the one search results "
                "report as `id`)."
            )

        with tempfile.TemporaryDirectory(prefix="foir-zlib-dl-") as workdir:
            exit_code, stdout, stderr = await _run(
                binary,
                ["download", ref, "--dir", workdir, "--json"],
                timeout=DOWNLOAD_TIMEOUT_SECONDS,
                cwd=workdir,
            )
            if exit_code != 0:
                _raise_for_exit(exit_code, stderr, "download")

            result = _parse_json(stdout)
            saved = Path(str(result.get("path") or "")).expanduser()
            if not saved.is_absolute():
                saved = Path(workdir) / saved
            saved = saved.resolve()
            root = Path(workdir).resolve()
            # Only ever read a file the CLI wrote inside this download's folder.
            if root not in saved.parents or not saved.is_file():
                raise ZlibCliError("zlib reported a file outside its download folder.")
            if saved.stat().st_size > MAX_EPUB_BYTES:
                raise ZlibCliError(
                    f"Downloaded file exceeds the {MAX_EPUB_BYTES // (1024 * 1024)} MiB EPUB limit."
                )
            name = saved.name if saved.name.lower().endswith(".epub") else f"{saved.name}.epub"
            return saved.read_bytes(), name


async def fetch_history_page(binary: str, page: int) -> dict[str, Any]:
    """One page of `zlib history --json` as the CLI's JSON document.

    Raises ZlibCliError with the CLI's own hint (run `zlib login` /
    `zlib doctor`) when the command fails. Unlike a search, this never answers
    from the "not logged in" cache: it only runs when the user asks for it.
    """
    with tempfile.TemporaryDirectory(prefix="foir-zlib-history-") as workdir:
        exit_code, stdout, stderr = await _run(
            binary,
            ["history", "--json", "--page", str(page)],
            timeout=HISTORY_TIMEOUT_SECONDS,
            cwd=workdir,
        )
    if exit_code != 0:
        _raise_for_exit(exit_code, stderr, "history")
    return _parse_json(stdout)


async def zlib_cli_status(db: Database) -> dict[str, Any]:
    """Report binary, version, login state and download quota for the Settings UI."""
    enabled = bool(get_effective_setting(db, "zlib_cli_enabled"))
    binary = zlib_binary(db)
    status: dict[str, Any] = {
        "enabled": enabled,
        "binary": binary or "",
        "version": "",
        "logged_in": False,
        "quota_known": False,
        "daily_remaining": None,
        "daily_allowed": None,
        "detail": "",
    }
    if not binary:
        status["detail"] = (
            "zlib was not found. Install it (see README) or set the binary path."
        )
        return status
    if not enabled:
        status["detail"] = "Disabled in Settings."
        return status

    with tempfile.TemporaryDirectory(prefix="foir-zlib-") as workdir:
        try:
            exit_code, stdout, _ = await _run(
                binary, ["version"], timeout=15.0, cwd=workdir
            )
            if exit_code == 0:
                status["version"] = _tail(stdout, 60)
            exit_code, stdout, stderr = await _run(
                binary, ["profile", "--json"], timeout=30.0, cwd=workdir
            )
        except ZlibCliError as exc:
            status["detail"] = str(exc)
            return status

    if exit_code == EXIT_AUTH:
        status["detail"] = "Not logged in. Run `zlib login` as the FOIR user."
        return status
    if exit_code != 0:
        status["detail"] = _tail(stderr) or f"zlib profile failed (exit {exit_code})."
        return status

    try:
        profile = _parse_json(stdout)
    except ZlibCliError as exc:
        status["detail"] = str(exc)
        return status
    status["logged_in"] = True
    status["quota_known"] = bool(profile.get("quota_known"))
    status["daily_remaining"] = profile.get("daily_remaining")
    status["daily_allowed"] = profile.get("daily_allowed")
    return status
