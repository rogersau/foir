#!/usr/bin/env python3
"""Install the zlib CLI release binary (https://github.com/heartleo/zlib).

Used by the Dockerfile. Downloads the release archive for this machine's
architecture, checks it against the release's ``checksums.txt``, and writes
only the ``zlib`` executable into the install directory.

    python3 scripts/install_zlib_cli.py v0.0.16 /usr/local/bin

An empty version skips the install and exits successfully.
"""

from __future__ import annotations

import hashlib
import platform
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import NoReturn

REPO = "heartleo/zlib"
RELEASE_URL = "https://github.com/{repo}/releases/download/{tag}/{name}"
ATTEMPTS = 3
TIMEOUT = 60


def fail(message: str) -> NoReturn:
    print(f"install_zlib_cli: {message}", file=sys.stderr)
    raise SystemExit(1)


def archive_arch() -> str:
    machine = platform.machine().lower()
    if machine in {"x86_64", "amd64"}:
        return "x86_64"
    if machine in {"aarch64", "arm64"}:
        return "arm64"
    fail(f"unsupported architecture {machine!r}; install zlib yourself and mount it in")


def download(url: str) -> bytes:
    last: Exception | None = None
    for attempt in range(1, ATTEMPTS + 1):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "foir-build"})
            with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
                return response.read()
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            last = exc
            if attempt < ATTEMPTS:
                time.sleep(2 * attempt)
    fail(f"could not download {url}: {last}")


def expected_checksum(checksums: str, name: str) -> str:
    for line in checksums.splitlines():
        parts = line.split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    fail(f"checksums.txt does not list {name}; nothing was installed")


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    tag, install_dir = argv[1].strip(), Path(argv[2])
    if not tag:
        print("install_zlib_cli: no version given, skipping the zlib CLI install")
        return 0

    name = f"zlib_{tag.lstrip('v')}_linux_{archive_arch()}.tar.gz"
    base = RELEASE_URL.format(repo=REPO, tag=tag, name="{name}")
    checksums = download(base.format(name="checksums.txt")).decode("utf-8", "replace")
    archive = download(base.format(name=name))

    digest = hashlib.sha256(archive).hexdigest()
    expected = expected_checksum(checksums, name)
    if digest != expected:
        fail(f"checksum mismatch for {name}: expected {expected}, got {digest}")

    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / name
        path.write_bytes(archive)
        with tarfile.open(path, "r:gz") as tar:
            member = next(
                (m for m in tar.getmembers() if Path(m.name).name == "zlib" and m.isfile()),
                None,
            )
            if member is None:
                fail(f"{name} contains no zlib executable")
            extracted = tar.extractfile(member)
            if extracted is None:
                fail(f"{name} contains no zlib executable")
            install_dir.mkdir(parents=True, exist_ok=True)
            target = install_dir / "zlib"
            target.write_bytes(extracted.read())
            target.chmod(0o755)

    # Fail the build now, not at runtime, if the binary cannot run here.
    result = subprocess.run([str(target), "version"], capture_output=True, text=True)
    if result.returncode != 0:
        fail(f"{target} does not run: {result.stderr.strip() or result.returncode}")
    print(f"install_zlib_cli: installed {result.stdout.strip() or 'zlib'} to {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
