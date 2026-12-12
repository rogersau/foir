#!/usr/bin/env python3
"""Tiny host-side HTTP bridge allowing Dockerized FOIR to talk to T3 Code.

Runs on the host (where the T3 Code service and `t3` CLI live) and exposes a
small Bearer-token-authenticated HTTP API scoped strictly to the FOIR project.

Environment variables:
  T3_BRIDGE_HOST    Bind address (default: 0.0.0.0)
  T3_BRIDGE_PORT    Bind port (default: 3774)
  T3_BRIDGE_TOKEN   Required shared Bearer token (generate with `openssl rand -hex 24`)
  T3_PROJECT_PATH   Path to the FOIR repo (default: parent of scripts/)
  T3_CLI_PATH       Optional explicit path to the `t3` binary
  T3CODE_HOME       T3 Code data dir (default: ~/.t3)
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
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_PROJECT_PATH = Path(__file__).resolve().parent.parent
THREAD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{2,127}$")
MAX_BODY_BYTES = 256 * 1024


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
        # Some CLI builds may print progress lines before JSON; scan from the last '{' or '['.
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
    ) -> None:
        self.host = host
        self.port = port
        self.token = token
        self.project_path = project_path
        self.t3_cli_path = t3_cli_path
        self.t3_home = t3_home

    def cli(self) -> str:
        return resolve_t3_cli(self.t3_cli_path, self.t3_home)

    def run_t3(
        self,
        args: list[str],
        *,
        stdin_text: str | None = None,
        timeout: int = 30,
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
            cwd=str(self.project_path),
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"t3 exited with code {proc.returncode}").strip()
            raise RuntimeError(err)
        return _extract_json(proc.stdout)


def make_handler(config: BridgeConfig) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        server_version = "FOIR-T3-Bridge/1.0"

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
            path = urlparse(self.path).path.rstrip("/") or "/"

            if path == "/health":
                try:
                    cli = config.cli()
                    self._send_json(
                        HTTPStatus.OK,
                        {
                            "ok": True,
                            "project": str(config.project_path),
                            "t3_cli": cli,
                        },
                    )
                except Exception as exc:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"ok": False, "detail": str(exc)},
                    )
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
                    self._send_json(HTTPStatus.OK, normalize_thread_show(data, thread_id))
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

                args = ["thread", "start", "--json", "--generate-title"]
                if title:
                    args.extend(["--title", title])
                if provider and model:
                    args.extend(["--provider", provider, "--model", model])
                elif model:
                    args.extend(["--model", model])
                args.extend([str(config.project_path), "-"])

                try:
                    data = config.run_t3(args, stdin_text=prompt)
                    result = normalize_thread_start(data, fallback_title=title)
                    if not result["thread_id"]:
                        raise RuntimeError(f"T3 Code did not return a thread id: {data}")
                    # Fetch link/title if start output only returned the id.
                    if not result["link"]:
                        try:
                            shown = config.run_t3(
                                ["thread", "show", "--json", "--messages", "1", result["thread_id"]]
                            )
                            norm = normalize_thread_show(shown, result["thread_id"])
                            result["link"] = norm["link"] or result["link"]
                            result["title"] = norm["title"] or result["title"]
                            result["status"] = norm["status"] or result["status"]
                        except Exception:
                            pass
                    self._send_json(HTTPStatus.CREATED, result)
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

    config = BridgeConfig(
        host=args.host,
        port=args.port,
        token=args.token,
        project_path=Path(args.project).resolve(),
        t3_cli_path=args.t3_cli,
    )
    cli = config.cli()
    server = ThreadingHTTPServer((config.host, config.port), make_handler(config))
    sys.stderr.write(
        f"[t3-bridge] Listening on http://{config.host}:{config.port} "
        f"(project={config.project_path}, cli={cli})\n"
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
