# Integrating Book Sources into FOIR

FOIR uses a pluggable **`BookSource`** architecture (`app/sources/`) so every recommended or shelved book can be matched against store links, library catalogs, self-hosted OPDS servers (like Calibre-Web or Kavita), local DRM-free EPUB folders, or public-domain catalogs.

## How It Works

1. Every source subclasses `BookSource` in [`app/sources/base.py`](../app/sources/base.py).
2. Active sources are registered in [`app/sources/registry.py`](../app/sources/registry.py).
3. Whenever FOIR displays recommendations, `registry.find_all_options()` queries every configured source in parallel and attaches its `SourceOption`s to the book card. Shelved books skip that lookup: their single **↓ Grab Book** button goes straight to `GET /api/fetch-epub`, which searches the EPUB sources in priority order.
4. Sources come in two flavors:
   - **`kind="link"`**: Opens an external page (e.g., Amazon Kindle Store, Libby).
   - **`kind="epub"` with `can_send_to_kindle=True`**: Returns an EPUB reference (`file_id` and/or `url`). The card's **↓ Grab Book** button fetches one validated candidate, marks which one it grabbed (response headers), and lets the user send that file to Kindle (SMTP delivery to the configured `@kindle.com` address via `app/services/kindle_delivery.py`), download it in the browser, or exclude it and grab the next candidate.

## Built-in Sources

| `source_id` | Class | Type | Configuration |
| --- | --- | --- | --- |
| `mirror` | `MirrorSource` | EPUB (Send-to-Kindle) | Set `MIRROR_URL` (and optional credentials) in `.env` or Settings |
| `zlib_cli` | `ZlibCliSource` | EPUB (Send-to-Kindle) | `zlib` binary on `PATH` (or `ZLIB_CLI_PATH`) and a session saved by `zlib login` |
| `libgen` | `LibgenSource` | EPUB (Send-to-Kindle) | Enabled by default (`LIBGEN_ENABLED`); uses `obsfx/libgen-downloader` remote mirror config with optional `LIBGEN_MIRRORS` / `LIBGEN_LANGUAGE` |
| `local_folder` | `LocalFolderSource` | EPUB (Send-to-Kindle) | Mount DRM-free `.epub` files into `./books:/books` |
| `opds` | `OPDSSource` | EPUB (Send-to-Kindle) | Set `OPDS_URL` (and optional credentials) in `.env` or Settings |
| `gutendex` | `GutendexSource` | EPUB (Send-to-Kindle) | Enabled automatically (Project Gutenberg public-domain API) |
| `amazon_kindle` | `AmazonKindleSource` | Store link | Set `AMAZON_DOMAIN` (e.g., `amazon.com`, `amazon.com.au`, `amazon.co.uk`) |
| `libby` | `LibbySource` | Library borrow link | Enabled automatically |

## The zlib CLI source

[`app/sources/zlib_cli.py`](../app/sources/zlib_cli.py) wraps the
[zlib CLI](https://github.com/heartleo/zlib) instead of talking to a host
directly. The CLI keeps the Z-Library account in `~/.config/zlib`; FOIR runs
`zlib search … --json` and `zlib download <id:hash> --dir <tmp> --json` and
reads the JSON on stdout.

- **Install:** the Docker image installs a pinned, checksum-verified release.
  For local development, install the CLI yourself and run `zlib login`.
- **Login:** `docker compose exec foir zlib login --domain https://…`
  (the session lives in the `./data/zlib` volume). No password is stored in FOIR.
- **Settings:** `ZLIB_CLI_ENABLED`, `ZLIB_CLI_PATH`, `ZLIB_CLI_LANGUAGE`;
  `ZLIB_DOMAIN` / `ZLIB_PROXY` are passed to the CLI. The Settings tab shows
  version, login state and remaining daily downloads from
  `GET /api/sources/zlib-cli/status`.
- **Not logged in:** the CLI exits with code 3; the source reports it and the
  next configured source is tried. `/api/fetch-epub` shows the reason in `tried[]`.
- **Download history import:** `POST /api/import/zlib-history?shelf=to-read`
  runs `zlib history --json --page N` and adds every downloaded book to the
  library ([`app/services/zlib_history.py`](../app/services/zlib_history.py)).
  Nothing is re-downloaded; the CLI's own hint (code 3 → `zlib login`,
  code 4 → `zlib doctor`) is returned as the error detail.

## The LibGen (`libgen-downloader`) source

[`app/sources/libgen.py`](../app/sources/libgen.py) natively implements the search,
mirror-failover, self-healing HTML resolution, and download pipeline from
[obsfx/libgen-downloader](https://github.com/obsfx/libgen-downloader) in pure Python
(no Node.js runtime or TUI binary required):

- **Mirror config:** fetches `config.v3.json` from `obsfx/libgen-downloader`'s
  `configuration` branch (cached for 30 minutes, with built-in fallbacks).
- **Search & self-healing:** searches `libgen-plus` mirrors (`/index.php?req=…`),
  detects `.alert-danger` / database-overload notices, parses `#tablelibgen` (or
  ranks candidate tables heuristically if the layout changes), maps columns by
  header text, filters to EPUBs, and extracts MD5s.
- **Failover downloads:** tries all `libgen-plus` mirrors (`/ads.php?md5=…` →
  direct file or ranked download link) and then falls back to `libgen-spa` mirrors
  (`/api/download/links-by-id` → `POST /api/decrypt`). Per-host cooldown backoff
  keeps unhealthy mirrors out of the fast path.
- **Settings & status:** `LIBGEN_ENABLED`, `LIBGEN_MIRRORS` (optional custom
  mirrors prepended ahead of the remote list), `LIBGEN_LANGUAGE`; live mirror
  health is exposed at `GET /api/sources/libgen/status` and shown in `/admin`.

## Adding a Custom Book Source

### Step 1: Create a new provider module

Create a file under `app/sources/`, for example `app/sources/standard_ebooks.py` (or a connector to your own personal ebook catalog API):

```python
from __future__ import annotations

import httpx

from app.db import Database
from app.models import SourceOption
from app.sources.base import BookQuery, BookSource


class StandardEbooksSource(BookSource):
    source_id = "standard_ebooks"
    display_name = "Standard Ebooks"
    description = "High-quality public-domain EPUBs from Standard Ebooks."
    supports_epub_download = True

    def is_configured(self, db: Database) -> bool:
        # Return False if your source requires an API key/URL that isn't set yet
        return True

    async def find_options(
        self,
        query: BookQuery,
        client: httpx.AsyncClient,
        db: Database,
    ) -> list[SourceOption]:
        # Query your catalog/API using query.title, query.author, or query.isbn.
        # Return an empty list if there's no confident match.
        match_epub_url = await self._lookup_catalog(query, client)
        if not match_epub_url:
            return []

        return [
            SourceOption(
                source_id=self.source_id,
                source_name=self.display_name,
                kind="epub",
                label="Send Standard Ebook to Kindle",
                url=match_epub_url,
                format="epub",
                can_send_to_kindle=True,
                details="DRM-free EPUB",
            )
        ]

    async def fetch_epub(
        self,
        file_id: str,
        url: str,
        client: httpx.AsyncClient,
        db: Database,
    ) -> tuple[bytes, str]:
        resp = await client.get(url, follow_redirects=True, timeout=30.0)
        resp.raise_for_status()
        return resp.content, "book.epub"
```

### Step 2: Register it in `app/sources/registry.py`

Import your class in `app/sources/registry.py` and add an instance to `_SOURCES` (or call `register_source(MySource())` at startup):

```python
from app.sources.standard_ebooks import StandardEbooksSource

_SOURCES: list[BookSource] = [
    LocalFolderSource(),
    OPDSSource(),
    StandardEbooksSource(),
    GutendexSource(),
    AmazonKindleSource(),
    LibbySource(),
]
```

### Step 3: Verify it

1. Restart FOIR (or rebuild the container with `docker compose up --build`).
2. Open the **Settings** tab — your new source automatically appears in **Active Book Sources** with its status badge.
3. Test via the lookup API:
   ```bash
   curl "http://localhost:8000/api/sources/lookup?title=Pride+and+Prejudice&author=Jane+Austen"
   ```
4. If `supports_epub_download = True` and `can_send_to_kindle = True`, a single **↓ Grab Book** button automatically appears on matching books. Grabbing fetches one validated candidate via `GET /api/fetch-epub` (the response headers mark exactly which candidate it was); from there the user can send that file to Kindle (`POST /api/kindle/send-upload` → SMTP delivery to `@kindle.com`), download it in the browser, or exclude the candidate and grab the next one (`?exclude=<X-FOIR-Candidate>`). `POST /api/kindle/send` remains available for API clients that want to send a specific option (`source_id`/`file_id`/`url` from `/api/sources/lookup`) in one call.

## Setting Up Send-to-Kindle (SMTP)

To email DRM-free EPUBs directly to a Kindle:
1. Find your Kindle address in **Amazon → Account → Content & Devices → Preferences → Personal Document Settings**.
2. Add your sender email (e.g., your Gmail address) to the **Approved Personal Document E-mail List**.
3. Enter your `@kindle.com` address and SMTP credentials (for Gmail, use an [App Password](https://myaccount.google.com/apppasswords) with `smtp.gmail.com`, port `587`) in FOIR's **Settings** tab or `.env`.
