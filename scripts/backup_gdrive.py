#!/usr/bin/env python3
"""Back up FOIR's SQLite database, EPUB library, and artwork to Google Drive via rclone.

Creates a consistent WAL-safe snapshot of ``data/foir.db`` using SQLite's online
backup API, verifies it with ``PRAGMA integrity_check``, and uploads:

  <remote>/db/foir-YYYY-MM-DD_HHMMSS.db   (dated snapshots, pruned by --retention-days)
  <remote>/db/foir-latest.db              (always the latest verified snapshot)
  <remote>/books/                         (downloaded EPUB library)
  <remote>/covers/                        (cached book covers, unless --no-media)
  <remote>/series-art/                    (series artwork, unless --no-media)

Secrets (``.env`` and ``data/zlib/``) are never uploaded.

Example:
  python3 scripts/backup_gdrive.py --remote gdrive:FOIR-Backups --dry-run
  FOIR_BACKUP_REMOTE=gdrive:FOIR-Backups python3 scripts/backup_gdrive.py
"""

from __future__ import annotations

import argparse
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

REPO_ROOT = Path(__file__).resolve().parent.parent


def snapshot_sqlite(src_db: Path, dst_db: Path) -> None:
    """Take a consistent, WAL-safe snapshot of ``src_db`` and verify integrity."""
    if not src_db.is_file():
        raise FileNotFoundError(f"SQLite database not found: {src_db}")

    dst_db.parent.mkdir(parents=True, exist_ok=True)
    if dst_db.exists():
        dst_db.unlink()

    src_conn = sqlite3.connect(str(src_db), timeout=30.0)
    dst_conn = sqlite3.connect(str(dst_db))
    try:
        src_conn.backup(dst_conn)
        dst_conn.commit()
    finally:
        src_conn.close()
        dst_conn.close()

    # Verify the snapshot is intact before uploading it.
    verify_conn = sqlite3.connect(str(dst_db))
    try:
        row = verify_conn.execute("PRAGMA integrity_check;").fetchone()
        if not row or row[0] != "ok":
            raise RuntimeError(f"SQLite integrity check failed: {row}")
    finally:
        verify_conn.close()


def _run_rclone(
    rclone_bin: str,
    args: Sequence[str],
    *,
    rclone_config: str | None = None,
    dry_run: bool = False,
    quiet: bool = False,
    allow_exit_codes: Sequence[int] = (0,),
) -> None:
    cmd = [rclone_bin]
    if rclone_config:
        cmd.extend(["--config", rclone_config])
    if dry_run:
        cmd.append("--dry-run")
    cmd.extend(args)

    if not quiet:
        print(f"+ {' '.join(cmd)}", flush=True)

    result = subprocess.run(cmd, check=False)
    if result.returncode not in allow_exit_codes:
        raise RuntimeError(
            f"rclone failed with exit code {result.returncode}: {' '.join(cmd)}"
        )


def run_backup(
    *,
    remote: str,
    data_dir: Path,
    books_dir: Path,
    include_media: bool = True,
    sync_mode: bool = False,
    retention_days: int = 30,
    rclone_bin: str = "rclone",
    rclone_config: str | None = None,
    dry_run: bool = False,
    quiet: bool = False,
    now: datetime | None = None,
) -> dict[str, str]:
    """Execute a full FOIR backup to an rclone remote."""
    remote = remote.rstrip("/")
    if not remote or ":" not in remote:
        raise ValueError(
            "Invalid --remote value. Expected an rclone remote path like 'gdrive:FOIR-Backups'."
        )

    if not shutil.which(rclone_bin):
        raise FileNotFoundError(
            f"rclone binary not found ({rclone_bin!r}). Install rclone first."
        )

    timestamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d_%H%M%S")
    snapshot_name = f"foir-{timestamp}.db"
    db_src = data_dir / "foir.db"
    transfer_verb = "sync" if sync_mode else "copy"

    with tempfile.TemporaryDirectory(prefix="foir-backup-") as tmp:
        snapshot_path = Path(tmp) / snapshot_name
        if not quiet:
            print(f"Snapshotting {db_src} -> {snapshot_name}...", flush=True)
        snapshot_sqlite(db_src, snapshot_path)

        # 1. Upload dated DB snapshot and update foir-latest.db
        _run_rclone(
            rclone_bin,
            ["copyto", str(snapshot_path), f"{remote}/db/{snapshot_name}"],
            rclone_config=rclone_config,
            dry_run=dry_run,
            quiet=quiet,
        )
        _run_rclone(
            rclone_bin,
            ["copyto", str(snapshot_path), f"{remote}/db/foir-latest.db"],
            rclone_config=rclone_config,
            dry_run=dry_run,
            quiet=quiet,
        )

        # 2. Prune old dated DB snapshots (never touches foir-latest.db).
        # Exit code 3 means the remote db/ directory doesn't exist yet (e.g. first --dry-run).
        if retention_days > 0:
            _run_rclone(
                rclone_bin,
                [
                    "delete",
                    f"{remote}/db",
                    "--include",
                    "foir-2*.db",
                    "--min-age",
                    f"{retention_days}d",
                ],
                rclone_config=rclone_config,
                dry_run=dry_run,
                quiet=quiet,
                allow_exit_codes=(0, 3),
            )

    # 3. Back up EPUB library
    if books_dir.is_dir():
        _run_rclone(
            rclone_bin,
            [transfer_verb, str(books_dir), f"{remote}/books"],
            rclone_config=rclone_config,
            dry_run=dry_run,
            quiet=quiet,
        )

    # 4. Optionally back up cached covers and series artwork (never data/zlib/)
    if include_media:
        for subdir in ("covers", "series-art"):
            path = data_dir / subdir
            if path.is_dir():
                _run_rclone(
                    rclone_bin,
                    [transfer_verb, str(path), f"{remote}/{subdir}"],
                    rclone_config=rclone_config,
                    dry_run=dry_run,
                    quiet=quiet,
                )

    if not quiet:
        mode = "Dry run complete" if dry_run else "Backup complete"
        print(f"{mode}: {remote} (snapshot {snapshot_name})", flush=True)

    return {"remote": remote, "snapshot": snapshot_name}


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Back up FOIR data to Google Drive (or any rclone remote)."
    )
    parser.add_argument(
        "--remote",
        default=os.environ.get("FOIR_BACKUP_REMOTE", ""),
        help="Destination rclone remote path, e.g. 'gdrive:FOIR-Backups' "
        "(or set FOIR_BACKUP_REMOTE).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path(os.environ.get("DATA_DIR", REPO_ROOT / "data")),
        help="Path to FOIR data directory (default: ./data).",
    )
    parser.add_argument(
        "--books-dir",
        type=Path,
        default=Path(os.environ.get("BOOKS_DIR", REPO_ROOT / "books")),
        help="Path to FOIR books directory (default: ./books).",
    )
    parser.add_argument(
        "--no-media",
        action="store_true",
        help="Skip data/covers/ and data/series-art/ (back up only foir.db and books/).",
    )
    parser.add_argument(
        "--sync",
        action="store_true",
        help="Use 'rclone sync' instead of 'rclone copy' for books/ and media "
        "(deletes files on Drive that were removed locally).",
    )
    parser.add_argument(
        "--retention-days",
        type=int,
        default=int(os.environ.get("FOIR_BACKUP_RETENTION_DAYS", "30")),
        help="Days to keep dated DB snapshots on Drive (0 = keep forever; default: 30).",
    )
    parser.add_argument(
        "--rclone-bin",
        default=os.environ.get("RCLONE_BIN", "rclone"),
        help="Path to rclone binary (default: rclone).",
    )
    parser.add_argument(
        "--rclone-config",
        default=os.environ.get("RCLONE_CONFIG") or None,
        help="Optional explicit path to rclone.conf.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be uploaded without modifying Google Drive.",
    )
    parser.add_argument(
        "--quiet",
        action="store_true",
        help="Suppress progress output.",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        run_backup(
            remote=args.remote,
            data_dir=args.data_dir,
            books_dir=args.books_dir,
            include_media=not args.no_media,
            sync_mode=args.sync,
            retention_days=args.retention_days,
            rclone_bin=args.rclone_bin,
            rclone_config=args.rclone_config,
            dry_run=args.dry_run,
            quiet=args.quiet,
        )
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
