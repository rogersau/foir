#!/usr/bin/env python3
"""Tiny host-side HTTP bridge allowing Dockerized FOIR to talk to T3 Code.

Runs on the host (where the T3 Code service and `t3` CLI live) and exposes a
small Bearer-token-authenticated HTTP API scoped strictly to the FOIR project.

Change requests execute in a dedicated persistent git worktree on the `wishes`
branch (default: `<project>-wishes`) so `main` stays untouched while changes
deploy live immediately and can be reviewed, reverted, or merged to `main` from
FOIR's `/admin` console.

Environment variables:
  T3_BRIDGE_HOST      Bind address (default: 0.0.0.0)
  T3_BRIDGE_PORT      Bind port (default: 3774)
  T3_BRIDGE_TOKEN     Required shared Bearer token (generate with `openssl rand -hex 24`)
  T3_PROJECT_PATH     Path to the FOIR repo (default: parent of scripts/)
  T3_MAIN_BRANCH      Main branch name (default: main)
  T3_WISHES_BRANCH    Dedicated branch for in-app wishes (default: wishes)
  T3_WISHES_WORKTREE  Persistent worktree path for wishes (default: <project>-wishes)
  T3_CLI_PATH         Optional explicit path to the `t3` binary
  T3CODE_HOME         T3 Code data dir (default: ~/.t3)
"""

from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

DEFAULT_PROJECT_PATH = Path(__file__).resolve().parent.parent
THREAD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}$")
COMMIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
MAX_BODY_BYTES = 256 * 1024
MAX_DIFF_CHARS = 60_000
COMPOSE_PROJECT_NAME = "foir"

# Gitignored runtime files/dirs symlinked from the main checkout into the
# persistent wishes worktree so tests, builds, and Docker Compose share state.
WORKTREE_RUNTIME_SYMLINKS = (
    ".env",
    "docker-compose.override.yml",
    "data",
    "books",
)

# Directories/files never copied when snapshotting a dirty main working tree
# into a brand-new wishes branch baseline.
_BASELINE_EXCLUDE_PREFIXES = (
    ".git/",
    ".venv/",
    "data/",
    "books/",
    "frontend/node_modules/",
    "app/static/dist/",
    "__pycache__/",
    ".pytest_cache/",
)
_BASELINE_EXCLUDE_EXACT = frozenset(
    {
        ".env",
        "docker-compose.override.yml",
        ".DS_Store",
    }
)


def resolve_t3_cli(explicit_path: str = "", t3_home: Path | None = None) -> str:
    """Find the active `t3` CLI binary, preferring the newest installed runtime."""
    if explicit_path and Path(explicit_path).is_file():
        return explicit_path

    env_path = os.environ.get("T3_CLI_PATH", "").strip()
    if env_path and Path(env_path).is_file():
        return env_path

    home = t3_home or Path(os.environ.get("T3CODE_HOME") or (Path.home() / ".t3"))
    versions_dir = home / "runtime" / "versions"
    if versions_dir.is_dir():
        candidates = [p / "t3" for p in versions_dir.iterdir() if (p / "t3").is_file()]
        if candidates:
            # Prefer highest semantic/nightly version directory name; fall back to mtime.
            def _version_key(binary: Path) -> tuple[tuple[int, ...], float]:
                nums = tuple(int(n) for n in re.findall(r"\d+", binary.parent.name))
                return (nums, binary.stat().st_mtime)

            candidates.sort(key=_version_key, reverse=True)
            return str(candidates[0])

    found = shutil.which("t3")
    if found:
        return found

    raise FileNotFoundError(
        "Could not find the `t3` CLI binary. Set T3_CLI_PATH or ensure T3 Code is installed."
    )


def _extract_json(stdout: str) -> Any:
    text = stdout.strip()
    if not text:
        return {}
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Some CLI builds may print progress lines before JSON; scan from the first '{' or '['.
        for marker in ("{", "["):
            idx = text.find(marker)
            if idx != -1:
                try:
                    return json.loads(text[idx:])
                except json.JSONDecodeError:
                    pass
        return {"raw": text}


def _extract_last_assistant_reply(messages: list[dict[str, Any]]) -> str:
    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role", "")).lower()
        if role in {"assistant", "agent", "model"}:
            text = str(msg.get("text") or msg.get("content") or "").strip()
            if text:
                return text
    return ""


def normalize_thread_start(data: Any, fallback_title: str = "") -> dict[str, Any]:
    if not isinstance(data, dict):
        return {
            "thread_id": str(data).strip(),
            "title": fallback_title,
            "link": "",
            "status": "starting",
        }
    thread = data.get("thread") if isinstance(data.get("thread"), dict) else data
    thread_id = str(
        thread.get("threadId")
        or thread.get("thread_id")
        or thread.get("id")
        or data.get("threadId")
        or data.get("id")
        or ""
    ).strip()
    return {
        "thread_id": thread_id,
        "title": str(thread.get("title") or data.get("title") or fallback_title).strip(),
        "link": str(thread.get("link") or data.get("link") or "").strip(),
        "status": str(thread.get("status") or data.get("status") or "starting").strip(),
    }


def normalize_thread_show(data: Any, thread_id: str) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {
            "thread_id": thread_id,
            "title": "",
            "link": "",
            "status": "unknown",
            "waiting_for_input": False,
            "last_reply": "",
            "error": "",
        }
    thread = data.get("thread") if isinstance(data.get("thread"), dict) else data
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []
    status = str(thread.get("status") or "unknown").strip()
    waiting = bool(thread.get("waitingForInput")) or status == "waiting"
    err = data.get("error")
    err_str = ""
    if isinstance(err, dict):
        err_str = str(err.get("message") or err.get("error") or err)
    elif err:
        err_str = str(err)
    return {
        "thread_id": str(thread.get("threadId") or thread_id).strip(),
        "title": str(thread.get("title") or "").strip(),
        "link": str(thread.get("link") or "").strip(),
        "status": status,
        "waiting_for_input": waiting,
        "last_reply": _extract_last_assistant_reply(messages),
        "error": err_str,
    }


def _is_excluded_baseline_path(rel_posix: str) -> bool:
    if rel_posix in _BASELINE_EXCLUDE_EXACT:
        return True
    for prefix in _BASELINE_EXCLUDE_PREFIXES:
        if rel_posix.startswith(prefix) or f"/{prefix}" in rel_posix:
            return True
    if rel_posix.endswith(".pyc"):
        return True
    return False


class GitOperationError(RuntimeError):
    """Raised when a git/deploy operation fails with a user-actionable status code."""

    def __init__(self, message: str, status: int = HTTPStatus.BAD_GATEWAY) -> None:
        super().__init__(message)
        self.status = status


class BridgeConfig:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        token: str,
        project_path: Path,
        t3_cli_path: str = "",
        t3_home: Path | None = None,
        main_branch: str = "main",
        wishes_branch: str = "wishes",
        wishes_worktree: Path | None = None,
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.project_path = project_path
        self.t3_cli_path = t3_cli_path
        self.t3_home = t3_home
        self.main_branch = main_branch.strip() or "main"
        self.wishes_branch = wishes_branch.strip() or "wishes"
        self.wishes_worktree = (
            wishes_worktree.resolve()
            if wishes_worktree is not None
            else (project_path.parent / f"{project_path.name}-wishes").resolve()
        )
        self._git_lock = threading.Lock()
        self._wishes_project_registered = False

    def cli(self) -> str:
        return resolve_t3_cli(self.t3_cli_path, self.t3_home)

    def run_t3(
        self,
        args: list[str],
        *,
        stdin_text: str | None = None,
        timeout: int = 30,
        cwd: Path | None = None,
    ) -> Any:
        cli = self.cli()
        cmd = [cli, *args]
        env = os.environ.copy()
        if self.t3_home:
            env["T3CODE_HOME"] = str(self.t3_home)
        proc = subprocess.run(
            cmd,
            input=stdin_text,
            text=True,
            capture_output=True,
            timeout=timeout,
            cwd=str(cwd or self.project_path),
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"t3 exited with code {proc.returncode}").strip()
            raise RuntimeError(err)
        return _extract_json(proc.stdout)

    def run_git(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        timeout: int = 30,
        check: bool = True,
    ) -> subprocess.CompletedProcess[str]:
        proc = subprocess.run(
            ["git", *args],
            text=True,
            capture_output=True,
            timeout=timeout,
            cwd=str(cwd or self.project_path),
            check=False,
        )
        if check and proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"git {' '.join(args)} failed").strip()
            raise GitOperationError(err, status=HTTPStatus.BAD_GATEWAY)
        return proc

    def _branch_exists(self, branch: str) -> bool:
        proc = self.run_git(
            ["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"],
            cwd=self.project_path,
            check=False,
        )
        return proc.returncode == 0

    def _ensure_runtime_symlinks(self, worktree: Path) -> None:
        for name in WORKTREE_RUNTIME_SYMLINKS:
            src = self.project_path / name
            dst = worktree / name
            if src.exists() and not dst.exists() and not dst.is_symlink():
                dst.symlink_to(src)
        # Share frontend/node_modules if already installed in main checkout so
        # tsc/vite checks work out of the box inside the wishes worktree.
        nm_src = self.project_path / "frontend" / "node_modules"
        nm_dst = worktree / "frontend" / "node_modules"
        if nm_src.is_dir() and nm_dst.parent.is_dir() and not nm_dst.exists() and not nm_dst.is_symlink():
            nm_dst.symlink_to(nm_src)
        # Ensure git treats the runtime symlinks as ignored even if `.gitignore`
        # uses trailing-slash directory patterns (`data/`, `books/`, etc.).
        exclude_proc = self.run_git(
            ["rev-parse", "--git-path", "info/exclude"],
            cwd=worktree,
            check=False,
        )
        if exclude_proc.returncode == 0 and exclude_proc.stdout.strip():
            exclude_path = Path(exclude_proc.stdout.strip())
            if not exclude_path.is_absolute():
                exclude_path = (worktree / exclude_path).resolve()
            exclude_path.parent.mkdir(parents=True, exist_ok=True)
            existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
            existing_lines = {ln.strip() for ln in existing.splitlines()}
            needed = [
                f"/{name}"
                for name in (*WORKTREE_RUNTIME_SYMLINKS, "frontend/node_modules")
                if f"/{name}" not in existing_lines
            ]
            if needed:
                with exclude_path.open("a", encoding="utf-8") as fh:
                    if existing and not existing.endswith("\n"):
                        fh.write("\n")
                    fh.write("# FOIR wishes worktree runtime symlinks\n")
                    for entry in needed:
                        fh.write(f"{entry}\n")

    def _sync_dirty_main_baseline(self, worktree: Path) -> bool:
        """If main has uncommitted edits when bootstrapping wishes for the first time,
        copy them into the new wishes worktree and commit them as a baseline so live
        uncommitted features are preserved without touching main."""
        status = self.run_git(
            ["status", "--porcelain", "-uall"],
            cwd=self.project_path,
            check=False,
        )
        if status.returncode != 0 or not status.stdout.strip():
            return False

        copied = 0
        for raw_line in status.stdout.splitlines():
            if len(raw_line) < 4:
                continue
            code = raw_line[:2]
            rel_str = raw_line[3:].strip()
            if " -> " in rel_str:
                rel_str = rel_str.split(" -> ", 1)[1].strip()
            rel_str = rel_str.strip('"')
            rel_posix = Path(rel_str).as_posix()
            if not rel_posix or _is_excluded_baseline_path(rel_posix):
                continue
            src = self.project_path / rel_posix
            dst = worktree / rel_posix
            if "D" in code and not src.exists():
                if dst.exists() or dst.is_symlink():
                    dst.unlink()
                    copied += 1
            elif src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                copied += 1

        if not copied:
            return False

        self.run_git(["add", "-A"], cwd=worktree)
        diff_check = self.run_git(["diff", "--cached", "--quiet"], cwd=worktree, check=False)
        if diff_check.returncode == 0:
            return False
        self.run_git(
            [
                "-c",
                "user.name=FOIR Wishes",
                "-c",
                "user.email=wishes@foir.local",
                "commit",
                "-m",
                "Baseline sync from live FOIR working tree",
            ],
            cwd=worktree,
        )
        return True

    def _ensure_t3_project_registered(self, worktree: Path) -> None:
        if self._wishes_project_registered:
            return
        try:
            self.run_t3(
                ["project", "add", "--title", "FOIR (Wishes)", str(worktree)],
                cwd=worktree,
                timeout=15,
            )
            self._wishes_project_registered = True
        except Exception as exc:
            # Already-registered projects return a benign error; keep going.
            if "already" in str(exc).lower() or "exists" in str(exc).lower():
                self._wishes_project_registered = True
            else:
                sys.stderr.write(f"[t3-bridge] Note registering wishes project: {exc}\n")

    def ensure_wishes_worktree(self, *, register_t3: bool = True) -> Path:
        """Create or verify the persistent `wishes` git worktree."""
        with self._git_lock:
            worktree = self.wishes_worktree
            branch_existed = self._branch_exists(self.wishes_branch)

            if not worktree.exists():
                if branch_existed:
                    self.run_git(
                        ["worktree", "add", str(worktree), self.wishes_branch],
                        cwd=self.project_path,
                    )
                else:
                    self.run_git(
                        [
                            "worktree",
                            "add",
                            "-b",
                            self.wishes_branch,
                            str(worktree),
                            self.main_branch,
                        ],
                        cwd=self.project_path,
                    )
                    self._sync_dirty_main_baseline(worktree)
            else:
                # Ensure the existing worktree is checked out on wishes_branch
                cur = self.run_git(
                    ["rev-parse", "--abbrev-ref", "HEAD"],
                    cwd=worktree,
                    check=False,
                ).stdout.strip()
                if cur != self.wishes_branch:
                    dirty = self.run_git(["status", "--porcelain"], cwd=worktree, check=False).stdout.strip()
                    if not dirty:
                        self.run_git(["checkout", self.wishes_branch], cwd=worktree)

            self._ensure_runtime_symlinks(worktree)

            # Fast-forward or cleanly merge new main commits into wishes when worktree is clean
            dirty = self.run_git(["status", "--porcelain"], cwd=worktree, check=False).stdout.strip()
            if not dirty and self._branch_exists(self.main_branch):
                already_up_to_date = (
                    self.run_git(
                        ["merge-base", "--is-ancestor", self.main_branch, "HEAD"],
                        cwd=worktree,
                        check=False,
                    ).returncode
                    == 0
                )
                if not already_up_to_date:
                    merge_proc = self.run_git(
                        ["merge", "--no-edit", self.main_branch],
                        cwd=worktree,
                        check=False,
                    )
                    if merge_proc.returncode != 0:
                        self.run_git(["merge", "--abort"], cwd=worktree, check=False)

        if register_t3:
            self._ensure_t3_project_registered(worktree)
        return worktree

    def get_head_sha(self, cwd: Path) -> str:
        proc = self.run_git(["rev-parse", "HEAD"], cwd=cwd, check=False)
        return proc.stdout.strip() if proc.returncode == 0 else ""

    def ensure_commit_for_request(
        self,
        *,
        request_id: int | None,
        title: str = "",
        base_sha: str = "",
    ) -> dict[str, Any]:
        """Ensure any completed wish changes in the wishes worktree are committed
        and return commit SHA, changed file list, and diff stat."""
        worktree = self.ensure_wishes_worktree(register_t3=False)
        with self._git_lock:
            # If the agent edited files without committing, commit them cleanly now.
            status = self.run_git(["status", "--porcelain"], cwd=worktree, check=False)
            if status.returncode == 0 and status.stdout.strip():
                self.run_git(["add", "-A"], cwd=worktree)
                diff_check = self.run_git(["diff", "--cached", "--quiet"], cwd=worktree, check=False)
                if diff_check.returncode != 0:
                    subject = (
                        f"Wish #{request_id}: {title or 'In-app change'}"
                        if request_id
                        else (title or "FOIR in-app change")
                    )
                    msg = subject
                    if request_id:
                        msg = f"{subject}\n\nFOIR-Wish-Id: {request_id}"
                    self.run_git(
                        [
                            "-c",
                            "user.name=FOIR Wishes",
                            "-c",
                            "user.email=wishes@foir.local",
                            "commit",
                            "-m",
                            msg,
                        ],
                        cwd=worktree,
                    )

            commit_sha = ""
            if request_id:
                found = self.run_git(
                    [
                        "log",
                        "-n",
                        "1",
                        f"--grep=FOIR-Wish-Id: {request_id}",
                        "--format=%H",
                    ],
                    cwd=worktree,
                    check=False,
                )
                if found.returncode == 0 and found.stdout.strip():
                    commit_sha = found.stdout.strip()

            head_sha = self.get_head_sha(worktree)
            if not commit_sha and base_sha and head_sha and head_sha != base_sha:
                commit_sha = head_sha

            if not commit_sha:
                return {
                    "git_branch": self.wishes_branch,
                    "commit_sha": "",
                    "files_changed": [],
                    "diff_stat": "",
                }

            return self._commit_summary(worktree, commit_sha)

    def _commit_summary(self, cwd: Path, commit_sha: str) -> dict[str, Any]:
        names_proc = self.run_git(
            ["show", "--name-only", "--pretty=format:", commit_sha],
            cwd=cwd,
            check=False,
        )
        files = [ln.strip() for ln in names_proc.stdout.splitlines() if ln.strip()]
        stat_proc = self.run_git(
            ["show", "--stat", "--pretty=format:%h %s", commit_sha],
            cwd=cwd,
            check=False,
        )
        return {
            "git_branch": self.wishes_branch,
            "commit_sha": commit_sha,
            "files_changed": files,
            "diff_stat": stat_proc.stdout.strip(),
        }

    def get_commit_diff(self, commit_sha: str) -> dict[str, Any]:
        if not COMMIT_SHA_RE.match(commit_sha):
            raise GitOperationError("Invalid commit SHA.", status=HTTPStatus.BAD_REQUEST)
        worktree = self.wishes_worktree if self.wishes_worktree.exists() else self.project_path
        # Verify commit exists
        verify = self.run_git(["cat-file", "-e", f"{commit_sha}^{{commit}}"], cwd=worktree, check=False)
        if verify.returncode != 0:
            raise GitOperationError(f"Commit {commit_sha} not found.", status=HTTPStatus.NOT_FOUND)

        summary = self._commit_summary(worktree, commit_sha)
        subject = self.run_git(
            ["show", "-s", "--format=%s", commit_sha],
            cwd=worktree,
            check=False,
        ).stdout.strip()
        patch = self.run_git(
            ["show", "--format=", "--patch", commit_sha],
            cwd=worktree,
            check=False,
        ).stdout
        truncated = False
        if len(patch) > MAX_DIFF_CHARS:
            patch = patch[:MAX_DIFF_CHARS] + "\n... (diff truncated)\n"
            truncated = True
        in_main = (
            self.run_git(
                ["merge-base", "--is-ancestor", commit_sha, self.main_branch],
                cwd=self.project_path,
                check=False,
            ).returncode
            == 0
        )
        return {
            **summary,
            "subject": subject,
            "diff": patch,
            "truncated": truncated,
            "in_main": in_main,
        }

    def _schedule_container_swap(self, worktree: Path) -> None:
        """Restart the `foir` container shortly after returning HTTP 200 so the
        in-flight `/admin` API call completes cleanly before container swap."""

        def _swap() -> None:
            try:
                proc = subprocess.run(
                    [
                        "docker",
                        "compose",
                        "-p",
                        COMPOSE_PROJECT_NAME,
                        "up",
                        "-d",
                        "--no-build",
                        "foir",
                    ],
                    cwd=str(worktree),
                    text=True,
                    capture_output=True,
                    timeout=90,
                    check=False,
                )
                if proc.returncode != 0:
                    sys.stderr.write(
                        f"[t3-bridge] Container swap failed: {proc.stderr or proc.stdout}\n"
                    )
            except Exception as exc:
                sys.stderr.write(f"[t3-bridge] Container swap exception: {exc}\n")

        timer = threading.Timer(0.8, _swap)
        timer.daemon = True
        timer.start()

    def revert_commit(self, commit_sha: str, *, rebuild: bool = True) -> dict[str, Any]:
        if not COMMIT_SHA_RE.match(commit_sha):
            raise GitOperationError("Invalid commit SHA.", status=HTTPStatus.BAD_REQUEST)
        worktree = self.ensure_wishes_worktree(register_t3=False)

        with self._git_lock:
            dirty = self.run_git(["status", "--porcelain"], cwd=worktree, check=False).stdout.strip()
            if dirty:
                raise GitOperationError(
                    "The wishes worktree has uncommitted changes. Wait for any active request to finish first.",
                    status=HTTPStatus.CONFLICT,
                )
            verify = self.run_git(
                ["cat-file", "-e", f"{commit_sha}^{{commit}}"],
                cwd=worktree,
                check=False,
            )
            if verify.returncode != 0:
                raise GitOperationError(f"Commit {commit_sha} not found.", status=HTTPStatus.NOT_FOUND)

            rev = self.run_git(
                [
                    "-c",
                    "user.name=FOIR Wishes",
                    "-c",
                    "user.email=wishes@foir.local",
                    "revert",
                    "--no-edit",
                    commit_sha,
                ],
                cwd=worktree,
                check=False,
            )
            if rev.returncode != 0:
                self.run_git(["revert", "--abort"], cwd=worktree, check=False)
                err = (rev.stderr or rev.stdout or "git revert failed").strip()
                raise GitOperationError(
                    f"Could not cleanly revert {commit_sha[:8]} (later commits may depend on it): {err}",
                    status=HTTPStatus.CONFLICT,
                )
            reverted_sha = self.get_head_sha(worktree)

            if rebuild:
                build = subprocess.run(
                    ["docker", "compose", "-p", COMPOSE_PROJECT_NAME, "build", "foir"],
                    cwd=str(worktree),
                    text=True,
                    capture_output=True,
                    timeout=300,
                    check=False,
                )
                if build.returncode != 0:
                    # Roll back the revert commit if the reverted image failed to build? Keep commit, report error.
                    err = (build.stderr or build.stdout or "docker compose build failed").strip()
                    raise GitOperationError(
                        f"Reverted commit ({reverted_sha[:8]}), but rebuilding FOIR failed: {err[-400:]}",
                        status=HTTPStatus.BAD_GATEWAY,
                    )

        if rebuild:
            self._schedule_container_swap(worktree)

        return {
            "ok": True,
            "git_branch": self.wishes_branch,
            "reverted_commit_sha": reverted_sha,
            "redeploying": bool(rebuild),
        }

    def merge_commit_to_main(self, commit_sha: str) -> dict[str, Any]:
        if not COMMIT_SHA_RE.match(commit_sha):
            raise GitOperationError("Invalid commit SHA.", status=HTTPStatus.BAD_REQUEST)

        with self._git_lock:
            verify = self.run_git(
                ["cat-file", "-e", f"{commit_sha}^{{commit}}"],
                cwd=self.project_path,
                check=False,
            )
            if verify.returncode != 0:
                raise GitOperationError(f"Commit {commit_sha} not found.", status=HTTPStatus.NOT_FOUND)

            if (
                self.run_git(
                    ["merge-base", "--is-ancestor", commit_sha, self.main_branch],
                    cwd=self.project_path,
                    check=False,
                ).returncode
                == 0
            ):
                return {
                    "ok": True,
                    "already_merged": True,
                    "main_branch": self.main_branch,
                    "merged_sha": commit_sha,
                }

            cur_branch = self.run_git(
                ["rev-parse", "--abbrev-ref", "HEAD"],
                cwd=self.project_path,
                check=False,
            ).stdout.strip()
            if cur_branch != self.main_branch:
                raise GitOperationError(
                    f"Main checkout is currently on '{cur_branch}', not '{self.main_branch}'. Switch to '{self.main_branch}' first.",
                    status=HTTPStatus.CONFLICT,
                )

            dirty = self.run_git(
                ["status", "--porcelain"],
                cwd=self.project_path,
                check=False,
            ).stdout.strip()
            if dirty:
                raise GitOperationError(
                    f"'{self.main_branch}' has uncommitted local changes in {self.project_path}. Commit or stash them before merging from '{self.wishes_branch}'.",
                    status=HTTPStatus.CONFLICT,
                )

            cp = self.run_git(
                ["cherry-pick", "-x", commit_sha],
                cwd=self.project_path,
                check=False,
            )
            if cp.returncode != 0:
                self.run_git(["cherry-pick", "--abort"], cwd=self.project_path, check=False)
                err = (cp.stderr or cp.stdout or "git cherry-pick failed").strip()
                raise GitOperationError(
                    f"Could not cleanly cherry-pick {commit_sha[:8]} onto '{self.main_branch}': {err}",
                    status=HTTPStatus.CONFLICT,
                )

            merged_sha = self.get_head_sha(self.project_path)
            return {
                "ok": True,
                "already_merged": False,
                "main_branch": self.main_branch,
                "merged_sha": merged_sha,
            }


def make_handler(config: BridgeConfig) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "FOIR-T3-Bridge/2.0"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[t3-bridge] {self.address_string()} - {fmt % args}\n")

        def _send_json(self, status: int, payload: dict[str, Any]) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _check_auth(self) -> bool:
            if not config.token:
                return True
            header = self.headers.get("Authorization", "")
            if not header.startswith("Bearer "):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Missing Bearer token."})
                return False
            supplied = header[7:].strip()
            if not hmac.compare_digest(supplied, config.token):
                self._send_json(HTTPStatus.UNAUTHORIZED, {"detail": "Invalid Bearer token."})
                return False
            return True

        def _read_json_body(self) -> dict[str, Any] | None:
            raw_len = self.headers.get("Content-Length", "0")
            try:
                length = int(raw_len)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid Content-Length."})
                return None
            if length < 0 or length > MAX_BODY_BYTES:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"detail": "Payload too large."})
                return None
            raw = self.rfile.read(length) if length > 0 else b"{}"
            try:
                parsed = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid JSON body."})
                return None
            if not isinstance(parsed, dict):
                self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "JSON body must be an object."})
                return None
            return parsed

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)

            if path == "/health":
                try:
                    cli = config.cli()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "project": str(config.project_path),
                            "t3_cli": cli,
                            "main_branch": config.main_branch,
                            "wishes_branch": config.wishes_branch,
                            "wishes_worktree": str(config.wishes_worktree),
                        },
                    )
                except Exception as exc:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"ok": False, "detail": str(exc)},
                    )
                return

            if path.startswith("/git/commits/"):
                commit_sha = path[len("/git/commits/") :].strip()
                try:
                    self._send_json(HTTPStatus.OK, config.get_commit_diff(commit_sha))
                except GitOperationError as exc:
                    self._send_json(exc.status, {"detail": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": str(exc)})
                return

            if path.startswith("/threads/"):
                thread_id = path[len("/threads/") :]
                if not THREAD_ID_RE.match(thread_id):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid thread_id."})
                    return
                try:
                    data = config.run_t3(
                        ["thread", "show", "--json", "--messages", "10", thread_id]
                    )
                    result = normalize_thread_show(data, thread_id)
                    # When a thread finishes, ensure its changes on the wishes branch
                    # are committed and attach commit metadata for /admin.
                    if result.get("status") == "completed" and config.wishes_worktree.exists():
                        req_id_raw = (query.get("request_id") or [""])[0].strip()
                        req_id = int(req_id_raw) if req_id_raw.isdigit() else None
                        base_sha = (query.get("base_sha") or [""])[0].strip()
                        req_title = (query.get("title") or [""])[0].strip() or result.get("title", "")
                        try:
                            git_info = config.ensure_commit_for_request(
                                request_id=req_id,
                                title=req_title,
                                base_sha=base_sha,
                            )
                            result.update(git_info)
                        except Exception as git_exc:
                            sys.stderr.write(
                                f"[t3-bridge] Could not inspect/commit wishes worktree: {git_exc}\n"
                            )
                    self._send_json(HTTPStatus.OK, result)
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found."})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_auth():
                return
            path = urlparse(self.path).path.rstrip("/") or "/"

            if path == "/threads":
                body = self._read_json_body()
                if body is None:
                    return
                prompt = str(body.get("prompt") or "").strip()
                if not prompt:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "prompt is required."})
                    return
                title = str(body.get("title") or "").strip()[:120]
                provider = str(body.get("provider") or "").strip()
                model = str(body.get("model") or "").strip()
                use_wishes = bool(body.get("use_wishes_branch", True))

                try:
                    target_dir = (
                        config.ensure_wishes_worktree(register_t3=True)
                        if use_wishes
                        else config.project_path
                    )
                    base_sha = config.get_head_sha(target_dir)
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": f"Could not prepare wishes branch: {exc}"})
                    return

                args = ["thread", "start", "--json", "--generate-title"]
                if title:
                    args.extend(["--title", title])
                if provider and model:
                    args.extend(["--provider", provider, "--model", model])
                elif model:
                    args.extend(["--model", model])
                args.extend([str(target_dir), "-"])

                try:
                    data = config.run_t3(args, stdin_text=prompt, cwd=target_dir)
                    result = normalize_thread_start(data, fallback_title=title)
                    if not result["thread_id"]:
                        raise RuntimeError(f"T3 Code did not return a thread id: {data}")
                    # Fetch link/title if start output only returned the id.
                    if not result["link"]:
                        try:
                            shown = config.run_t3(
                                ["thread", "show", "--json", "--messages", "1", result["thread_id"]],
                                cwd=target_dir,
                            )
                            norm = normalize_thread_show(shown, result["thread_id"])
                            result["link"] = norm["link"] or result["link"]
                            result["title"] = norm["title"] or result["title"]
                            result["status"] = norm["status"] or result["status"]
                        except Exception:
                            pass
                    result["git_branch"] = config.wishes_branch if use_wishes else config.main_branch
                    result["base_sha"] = base_sha
                    self._send_json(HTTPStatus.CREATED, result)
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": str(exc)})
                return

            if path == "/git/revert":
                body = self._read_json_body()
                if body is None:
                    return
                commit_sha = str(body.get("commit_sha") or "").strip()
                rebuild = bool(body.get("rebuild", True))
                try:
                    result = config.revert_commit(commit_sha, rebuild=rebuild)
                    self._send_json(HTTPStatus.OK, result)
                except GitOperationError as exc:
                    self._send_json(exc.status, {"detail": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": str(exc)})
                return

            if path == "/git/merge":
                body = self._read_json_body()
                if body is None:
                    return
                commit_sha = str(body.get("commit_sha") or "").strip()
                try:
                    result = config.merge_commit_to_main(commit_sha)
                    self._send_json(HTTPStatus.OK, result)
                except GitOperationError as exc:
                    self._send_json(exc.status, {"detail": str(exc)})
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": str(exc)})
                return

            if path.startswith("/threads/") and path.endswith("/messages"):
                thread_id = path[len("/threads/") : -len("/messages")].rstrip("/")
                if not THREAD_ID_RE.match(thread_id):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "Invalid thread_id."})
                    return
                body = self._read_json_body()
                if body is None:
                    return
                message = str(body.get("message") or "").strip()
                if not message:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"detail": "message is required."})
                    return
                try:
                    config.run_t3(["thread", "send", "--json", thread_id, "-"], stdin_text=message)
                    self._send_json(
                        HTTPStatus.OK,
                        {"ok": True, "thread_id": thread_id, "status": "running"},
                    )
                except Exception as exc:
                    self._send_json(HTTPStatus.BAD_GATEWAY, {"detail": str(exc)})
                return

            self._send_json(HTTPStatus.NOT_FOUND, {"detail": "Not found."})

    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description="FOIR -> T3 Code host bridge")
    parser.add_argument(
        "--host",
        default=os.environ.get("T3_BRIDGE_HOST", "0.0.0.0"),
        help="Bind host (default: 0.0.0.0)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("T3_BRIDGE_PORT", "3774")),
        help="Bind port (default: 3774)",
    )
    parser.add_argument(
        "--token",
        default=os.environ.get("T3_BRIDGE_TOKEN", ""),
        help="Required Bearer token (env: T3_BRIDGE_TOKEN)",
    )
    parser.add_argument(
        "--project",
        default=os.environ.get("T3_PROJECT_PATH", str(DEFAULT_PROJECT_PATH)),
        help="FOIR project path (env: T3_PROJECT_PATH)",
    )
    parser.add_argument(
        "--main-branch",
        default=os.environ.get("T3_MAIN_BRANCH", "main"),
        help="Main git branch name (env: T3_MAIN_BRANCH, default: main)",
    )
    parser.add_argument(
        "--wishes-branch",
        default=os.environ.get("T3_WISHES_BRANCH", "wishes"),
        help="Dedicated git branch for in-app wishes (env: T3_WISHES_BRANCH, default: wishes)",
    )
    parser.add_argument(
        "--wishes-worktree",
        default=os.environ.get("T3_WISHES_WORKTREE", ""),
        help="Persistent worktree path for wishes (env: T3_WISHES_WORKTREE)",
    )
    parser.add_argument(
        "--t3-cli",
        default=os.environ.get("T3_CLI_PATH", ""),
        help="Explicit path to t3 CLI binary (env: T3_CLI_PATH)",
    )
    parser.add_argument(
        "--allow-unauthenticated",
        action="store_true",
        help="Allow running without T3_BRIDGE_TOKEN (local debugging only)",
    )
    args = parser.parse_args()

    if not args.token and not args.allow_unauthenticated:
        sys.stderr.write(
            "Error: T3_BRIDGE_TOKEN is required. Set T3_BRIDGE_TOKEN or pass --token.\n"
        )
        return 2

    project_path = Path(args.project).resolve()
    wishes_worktree = Path(args.wishes_worktree).resolve() if args.wishes_worktree else None
    config = BridgeConfig(
        host=args.host,
        port=args.port,
        token=args.token,
        project_path=project_path,
        t3_cli_path=args.t3_cli,
        main_branch=args.main_branch,
        wishes_branch=args.wishes_branch,
        wishes_worktree=wishes_worktree,
    )
    cli = config.cli()
    server = ThreadingHTTPServer((config.host, config.port), make_handler(config))
    sys.stderr.write(
        f"[t3-bridge] Listening on http://{config.host}:{config.port} "
        f"(project={config.project_path}, wishes={config.wishes_branch}@{config.wishes_worktree}, cli={cli})\n"
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
