#!/usr/bin/env python3
"""Export FOIR's OpenAPI schema for the TypeScript frontend.

Writes ``frontend/openapi.json`` (pretty, stable key order) so that
``openapi-typescript`` can generate ``frontend/src/api/schema.d.ts``.

Usage:
    python3 scripts/export_openapi.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Importing `app.main` constructs the SQLite Database at import time. Point it
# at a throwaway directory so schema export never touches the real ./data or
# leaves a stray database next to the frontend when npm sets the CWD there.
_TEMP_DIR = tempfile.TemporaryDirectory(prefix="foir-openapi-")
os.environ["DATA_DIR"] = str(Path(_TEMP_DIR.name) / "data")
os.environ["BOOKS_DIR"] = str(Path(_TEMP_DIR.name) / "books")

from app.main import app  # noqa: E402  (import after sys.path/env setup)


def main() -> None:
    output_path = REPO_ROOT / "frontend" / "openapi.json"
    output_path.parent.mkdir(parents=True, exist_ok=True)

    schema = app.openapi()
    output_path.write_text(
        json.dumps(schema, indent=2, sort_keys=True, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {output_path} ({len(schema.get('paths', {}))} paths)")


if __name__ == "__main__":
    main()
