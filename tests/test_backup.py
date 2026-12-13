"""Tests for the host-side Google Drive backup script (scripts/backup_gdrive.py)."""

from __future__ import annotations

import sqlite3
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from scripts import backup_gdrive


def _make_wal_db(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("CREATE TABLE books (id INTEGER PRIMARY KEY, title TEXT NOT NULL);")
    conn.execute("INSERT INTO books (title) VALUES ('Pride and Prejudice');")
    conn.commit()
    conn.close()


def test_snapshot_sqlite_wal_safe(tmp_path: Path) -> None:
    src = tmp_path / "foir.db"
    dst = tmp_path / "snapshot.db"
    _make_wal_db(src)

    # Hold an open WAL writer connection while snapshotting
    live = sqlite3.connect(str(src))
    live.execute("INSERT INTO books (title) VALUES ('Fourth Wing');")
    live.commit()
    try:
        backup_gdrive.snapshot_sqlite(src, dst)
    finally:
        live.close()

    assert dst.is_file()
    check = sqlite3.connect(str(dst))
    try:
        titles = [r[0] for r in check.execute("SELECT title FROM books ORDER BY id;")]
        assert titles == ["Pride and Prejudice", "Fourth Wing"]
        assert check.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"
    finally:
        check.close()


def test_run_backup_commands_and_excludes_secrets(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    books_dir = tmp_path / "books"
    (data_dir / "covers").mkdir(parents=True)
    (data_dir / "series-art").mkdir(parents=True)
    (data_dir / "zlib").mkdir(parents=True)
    (data_dir / "zlib" / "session.json").write_text('{"secret": true}')
    books_dir.mkdir(parents=True)
    _make_wal_db(data_dir / "foir.db")

    recorded: list[list[str]] = []

    def fake_run(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
        recorded.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    fixed_now = datetime(2026, 12, 13, 6, 30, 0, tzinfo=timezone.utc)

    with (
        patch("scripts.backup_gdrive.shutil.which", return_value="/usr/bin/rclone"),
        patch("scripts.backup_gdrive.subprocess.run", side_effect=fake_run),
    ):
        result = backup_gdrive.run_backup(
            remote="gdrive:FOIR-Backups/",
            data_dir=data_dir,
            books_dir=books_dir,
            include_media=True,
            retention_days=14,
            dry_run=True,
            quiet=True,
            now=fixed_now,
        )

    assert result == {
        "remote": "gdrive:FOIR-Backups",
        "snapshot": "foir-2026-12-13_063000.db",
    }
    assert len(recorded) == 6

    # 1. Dated DB snapshot
    assert recorded[0][0:3] == ["rclone", "--dry-run", "copyto"]
    assert recorded[0][4] == "gdrive:FOIR-Backups/db/foir-2026-12-13_063000.db"
    # 2. Latest DB pointer
    assert recorded[1][0:3] == ["rclone", "--dry-run", "copyto"]
    assert recorded[1][4] == "gdrive:FOIR-Backups/db/foir-latest.db"
    # 3. Retention pruning (only dated snapshots, never foir-latest.db)
    assert recorded[2] == [
        "rclone",
        "--dry-run",
        "delete",
        "gdrive:FOIR-Backups/db",
        "--include",
        "foir-2*.db",
        "--min-age",
        "14d",
    ]
    # 4-6. books/, covers/, series-art/
    assert recorded[3] == [
        "rclone",
        "--dry-run",
        "copy",
        str(books_dir),
        "gdrive:FOIR-Backups/books",
    ]
    assert recorded[4] == [
        "rclone",
        "--dry-run",
        "copy",
        str(data_dir / "covers"),
        "gdrive:FOIR-Backups/covers",
    ]
    assert recorded[5] == [
        "rclone",
        "--dry-run",
        "copy",
        str(data_dir / "series-art"),
        "gdrive:FOIR-Backups/series-art",
    ]
    # Never uploads zlib/
    assert all("zlib" not in " ".join(cmd) for cmd in recorded)


def test_run_backup_no_media_sync_and_no_retention(tmp_path: Path) -> None:
    data_dir = tmp_path / "data"
    books_dir = tmp_path / "books"
    (data_dir / "covers").mkdir(parents=True)
    books_dir.mkdir(parents=True)
    _make_wal_db(data_dir / "foir.db")

    recorded: list[list[str]] = []

    def fake_run(cmd: list[str], check: bool = False) -> subprocess.CompletedProcess:
        recorded.append(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    with (
        patch("scripts.backup_gdrive.shutil.which", return_value="/usr/bin/rclone"),
        patch("scripts.backup_gdrive.subprocess.run", side_effect=fake_run),
    ):
        backup_gdrive.run_backup(
            remote="gdrive:FOIR-Backups",
            data_dir=data_dir,
            books_dir=books_dir,
            include_media=False,
            sync_mode=True,
            retention_days=0,
            rclone_config="/tmp/rclone.conf",
            quiet=True,
        )

    assert len(recorded) == 3
    assert recorded[0][:3] == ["rclone", "--config", "/tmp/rclone.conf"]
    assert recorded[2] == [
        "rclone",
        "--config",
        "/tmp/rclone.conf",
        "sync",
        str(books_dir),
        "gdrive:FOIR-Backups/books",
    ]


def test_run_backup_rejects_invalid_remote(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="Invalid --remote"):
        backup_gdrive.run_backup(
            remote="not-a-remote",
            data_dir=tmp_path,
            books_dir=tmp_path,
        )
