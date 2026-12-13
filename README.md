<p align="center">
  <img src="app/static/logo-mark.png" width="96" height="96" alt="FOIR logo" />
</p>

<h1 align="center">FOIR — Fuck Off, I'm Reading</h1>

<p align="center">
  <strong>A self-hosted, single-container book discovery, library, and EPUB-fetching web app.</strong><br/>
  Built with a warm Paperback &amp; E-Ink PWA aesthetic for phones, tablets, and desktops.
</p>

---

## Highlights

- **Trope & Mood Discovery** — Pick from curated trope chips (Romance, Fantasy, Thriller, Vibe), save custom mood presets, reference favorite books/authors, set spice/length/series constraints, and get personalized pitches.
- **Real Book Verification** — Cross-checks every recommendation against **Hardcover**, **Open Library**, and **Google Books** for real covers, page counts, series info, publication years, and descriptions.
- **Series Tracker** — Automatically detects series across your library, tracks progress, and surfaces the next unread book in every series you're reading.
- **Kept EPUB Library & Bulk Import** — Grab books or upload a whole folder of DRM-free EPUBs (or scan `./books`): existing books are matched by ISBN/title/author, new ones join your shelves, and every valid file stays in the local library.
- **Reading DNA & History Imports** — Learns favorite authors, loved books, genres, and hard no's while excluding already-read and DNF titles. Import from:
  - **Hardcover** (API sync)
  - **Goodreads** CSV (`goodreads_library_export.csv`)
  - **Amazon Kindle** Data Export (`.zip`, CSV, or JSON)
  - **StoryGraph** CSV
  - **Kindle `My Clippings.txt`** (also powers optional random highlight quotes on the home screen)
  - **Z-Library** download history (`zlib history`)
  - **Quick Paste** lists
- **Pluggable Book Sources & Send-to-Kindle** — Search and fetch structurally validated EPUBs from a configured mirror, [zlib CLI](https://github.com/heartleo/zlib), local `/books` folder, OPDS catalogs (Calibre-Web / Kavita / Komga / Gutenberg), Project Gutenberg (Gutendex), or opt-in web search, plus Amazon Kindle & Libby links and one-tap SMTP **Send-to-Kindle**.
- **Flexible LLM Engine** — Works with **OpenAI** (and OpenAI-compatible APIs), **Anthropic**, **Google Gemini**, **local Ollama**, **OpenCode CLI**, or free catalog-only mode out of the box.
- **Installable E-Ink PWA** — Warm **Paper** (light) and **Night** (dark) themes, optional *Ex Libris* bookplate & dedication note, and Home Screen app support.
- **Remote Access & Admin Console** — Optional **Cloudflare Tunnel** sidecar with 1-year auto-renewing **device pairing** (no repeated logins), plus a password-protected `/admin` console that keeps technical settings out of the reader's way.
- **Optional In-App Change Requests** — Let the reader request tweaks in plain English from their phone via an optional host-side [T3 Code](scripts/t3_bridge.py) bridge.

---

## Quick Start (Docker)

```bash
git clone https://github.com/rogersau/foir.git
cd foir
cp .env.example .env
docker compose up --build -d
```

Open **[http://localhost:8000](http://localhost:8000)** (and **[http://localhost:8000/admin](http://localhost:8000/admin)** to set an admin password and configure API keys, SMTP, or book sources).

Persistent data is stored in `./data` (SQLite DB + `zlib` session) and `./books` (local EPUB library).

---

## Configuration & Personalization

Everything can be configured via `.env` (see [`.env.example`](.env.example)) or the `/admin` console:

| Category | Key Variables |
| --- | --- |
| **Personalization** | `READER_NAME`, `GIFT_NOTE`, `GIFT_NOTE_FROM`, `ADMIN_NAME`, `CHRISTMAS_GREETING_ENABLED`, `SHOW_RANDOM_CLIPPING` |
| **LLM Providers** | `LLM_PROVIDER` (`auto`, `openai`, `anthropic`, `gemini`, `ollama`, `opencode`, `none`), plus provider API keys/models |
| **Metadata & Sync** | `HARDCOVER_API_KEY`, `GOOGLE_BOOKS_API_KEY` |
| **Book Sources** | `ZLIB_CLI_ENABLED`, `MIRROR_URL`, `OPDS_URL`, `OPDS_URLS`, `WEB_SEARCH_ENABLED` |
| **Remote Access** | `DEVICE_AUTH_ENABLED`, `PUBLIC_URL`, `CLOUDFLARE_TUNNEL_TOKEN`, `DEVICE_SESSION_DAYS` |
| **Admin Console** | `ADMIN_PASSWORD`, `ADMIN_SESSION_DAYS` |
| **Change Requests** | `T3_BRIDGE_URL`, `T3_BRIDGE_TOKEN`, `T3_PROVIDER`, `T3_MODEL` |

### Machine-specific Docker mounts (e.g. OpenCode CLI)

Keep host-specific bind mounts out of `docker-compose.yml` by putting them in a gitignored `docker-compose.override.yml` (Docker Compose merges it automatically):

```yaml
services:
  foir:
    volumes:
      - ${HOME}/.opencode/bin/opencode:/usr/local/bin/opencode:ro
      - ${HOME}/.local/share/opencode:/root/.local/share/opencode
      - ${HOME}/.config/opencode:/root/.config/opencode:ro
```

---

## Book Sources & Validated EPUB API

FOIR exposes a single endpoint for fetching a verified, structurally valid EPUB by title/author or book code:

```bash
# By title (+ optional author)
curl -fS -OJ "http://localhost:8000/api/fetch-epub?title=Pride%20and%20Prejudice&author=Jane%20Austen"

# By code — ISBN-10/13, MD5/record id, numeric id, or ASIN (auto-detected)
curl -fS -OJ "http://localhost:8000/api/fetch-epub?code=9780141439518"
```

- **Source order:** configured mirror → zlib CLI → local `/books` → OPDS → Project Gutenberg (Gutendex) → opt-in web search. Pin a source with `?source=<id>` (discover via `GET /api/sources`), save to `books/` with `?save=true`, or cycle to the next candidate with repeatable `?exclude=<X-FOIR-Candidate>`.
- **Validation:** Every candidate must pass strict title/author or identifier matching **and** structural EPUB checks (ZIP `mimetype` first/stored, valid `META-INF/container.xml` → OPF). Corrupt or mismatched files are rejected automatically.
- Full HTTP contract & Python client example: [`docs/API_FETCH_EPUB.md`](docs/API_FETCH_EPUB.md).

### Out-of-the-Box & OPDS Sources

- **Project Gutenberg (Gutendex)** and the **local `books/` folder** work with zero configuration.
- **OPDS catalogs** (Calibre-Web, Kavita, Komga, or Project Gutenberg OPDS):
  ```bash
  OPDS_URL=https://gutenberg.org/ebooks/search.opds/?query={searchTerms}
  # Comma-separate extra catalogs in OPDS_URLS:
  # OPDS_URLS=http://localhost:8083/opds
  ```
- See [`docs/INTEGRATING_BOOK_SOURCES.md`](docs/INTEGRATING_BOOK_SOURCES.md) for the `BookSource` plugin interface and Send-to-Kindle SMTP setup.

### Z-Library via `zlib` CLI

The Docker image bundles a pinned, checksum-verified [zlib CLI](https://github.com/heartleo/zlib) binary. FOIR never sees or stores your password — the CLI manages its own session in `./data/zlib`:

```bash
docker compose exec foir zlib doctor                        # find a reachable domain
docker compose exec foir zlib login --domain https://z-lib.gd
```

You can also import your Z-Library download history without re-downloading files from **Import → Z-Library Download History** (or `POST /api/import/zlib-history?shelf=to-read`).

### Bulk EPUB Import

Drop DRM-free EPUBs into `./books` and click **Scan that folder instead**, or upload them in **Preferences → Import Reading History → Import Your EPUBs**. FOIR reads each EPUB's title, author, and ISBN, links it to an existing shelf entry when it matches, and otherwise creates a new book on the shelf you choose.

```bash
# Scan the mounted /books folder
curl -X POST "http://localhost:8000/api/import/epubs/scan?shelf=to-read"

# Upload one or more EPUBs
curl -X POST "http://localhost:8000/api/import/epubs" \
  -F "files=@book.epub" -F "shelf=to-read"
```

To build the image without the bundled CLI:

```bash
docker compose build --build-arg ZLIB_CLI_VERSION=
```

### Mirror Source

The mirror source only contacts hosts you explicitly configure:

```bash
MIRROR_URL=https://your-mirror.example
# MIRROR_URLS=https://mirror2.example
# Auth (use whichever style your host expects):
# MIRROR_COOKIE=
# MIRROR_USERNAME=
# MIRROR_PASSWORD=
# MIRROR_API_KEY=
# MIRROR_SEARCH_PATH=/search?q={query}
```

---

## Remote Access (Cloudflare Tunnel + Device Pairing)

Access FOIR from your phone anywhere without port forwarding, VPNs, or repeated logins:

1. **Create a Cloudflare Tunnel** in Cloudflare Zero Trust → *Networks → Tunnels → Create a tunnel*, copy the token, and add a **Public Hostname** (e.g. `books.yourdomain.com`) pointing to `http://foir:8000`.
2. **Configure `.env`:**
   ```bash
   DEVICE_AUTH_ENABLED=true
   PUBLIC_URL=https://books.yourdomain.com
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   ```
3. **Start with the `cloudflare` profile:**
   ```bash
   docker compose --profile cloudflare up --build -d
   ```
4. **Generate a one-time pairing code** (via CLI or `/admin`):
   ```bash
   docker compose exec foir python -m app.pair --label "Phone"
   ```
5. **Install as a Home Screen app:** Open `https://books.yourdomain.com` on your phone, tap **Add to Home Screen**, open the app, and enter the 8-character pairing code once (or tap the pairing link). The device stays paired for a year and auto-renews on use.

---

## Optional: Google Drive Backups (`rclone`)

Back up FOIR's SQLite database (via a safe WAL-mode online snapshot with `PRAGMA integrity_check`), downloaded EPUBs (`books/`), and artwork (`data/covers/`, `data/series-art/`) to Google Drive without uploading `.env` or `data/zlib/`:

```bash
# 1. Configure a Google Drive remote once (if you haven't already)
rclone config

# 2. Test with a dry run
python3 scripts/backup_gdrive.py --remote gdrive:FOIR-Backups --dry-run

# 3. Run a backup (keeps 30 days of dated DB snapshots + foir-latest.db)
python3 scripts/backup_gdrive.py --remote gdrive:FOIR-Backups
```

Pass `--no-media` to back up only `foir.db` and `books/`, or `--retention-days 60` to adjust snapshot retention. To run daily at 03:30 via `cron`:

```cron
30 3 * * * /usr/bin/python3 /path/to/foir/scripts/backup_gdrive.py --remote gdrive:FOIR-Backups --quiet
```

---

## Optional: In-App Change Requests (T3 Code Bridge)

FOIR includes an optional **Request a Change** tab so readers can describe UI or feature tweaks in plain English from their phone and have them routed to a local [T3 Code](scripts/t3_bridge.py) instance:

```bash
# On the host machine:
T3_BRIDGE_TOKEN=<generate-a-random-secret> python3 scripts/t3_bridge.py
```

Then set `T3_BRIDGE_URL=http://host.docker.internal:3774` and `T3_BRIDGE_TOKEN=<same-secret>` in `.env` (or `/admin`).

---

## Local Development & Testing

The frontend lives in `frontend/` (Preact + `@preact/signals` + TypeScript, bundled by Vite). FastAPI serves the production build from `app/static/dist/`, so build it once before starting the backend:

```bash
npm --prefix frontend install
npm --prefix frontend run build

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

For live frontend development, run `npm --prefix frontend run dev` in a second terminal (Vite proxies the API to `http://127.0.0.1:8000`). Typecheck with `npm --prefix frontend run check`.

Run the test suite (after a frontend build):

```bash
python3 -m pytest
```

### Project Layout

```text
app/
  main.py            # FastAPI app & API routes
  config.py          # Pydantic settings (.env + defaults)
  db.py              # SQLite persistence layer
  models.py          # Request/response schemas
  pair.py            # CLI helper for generating device pairing codes
  services/          # Recommender, Hardcover, series tracker, importers, auth, EPUB validation, Kindle SMTP
  sources/           # Pluggable book sources (mirror, zlib_cli, local_folder, opds, gutendex, libby, etc.)
  static/            # Runtime PWA assets (icons, manifest, service worker) + built dist/
frontend/            # Preact + Signals + TypeScript source, Vite config, page templates
docs/                # EPUB fetch API spec & book source integration guide
scripts/             # zlib CLI installer & optional T3 Code bridge
tests/               # Pytest suite
```
