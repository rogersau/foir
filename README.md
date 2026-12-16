<p align="center">
  <img src="app/static/logo-mark.png" width="96" height="96" alt="FOIR logo" />
</p>

<h1 align="center">FOIR — Fuck Off, I'm Reading</h1>

<p align="center">
  <strong>A self-hosted, single-container book discovery, library, and EPUB-fetching web app.</strong><br/>
  Built with a warm Paperback &amp; E-Ink PWA aesthetic for phones, tablets, and desktops.
</p>

<p align="center">
  <a href="#self-hosting-quick-start-docker">Quick Start</a> ·
  <a href="#configuration">Configuration</a> ·
  <a href="#exposing-foir--remote-access">Remote Access</a> ·
  <a href="#book-sources--epub-library">Book Sources</a> ·
  <a href="#data-updating--backups">Backups &amp; Updates</a> ·
  <a href="#troubleshooting">Troubleshooting</a>
</p>

---

## Highlights

- **Mood Swipe & Trope Discovery** — Swipe through curated book cards to dial in tonight's vibe, pick trope chips (Romance, Fantasy, Thriller, Vibe), save custom mood presets, reference favorite books/authors, set spice/length/series constraints, and get personalized AI pitches.
- **Real Book Verification & Metadata** — Cross-checks recommendations and library entries against **Hardcover**, **Open Library**, **Google Books**, and **Goodreads** for real covers (cached locally), page counts, series info, publication years, and descriptions.
- **Series Tracker & Release Radar** — Automatically detects series across your shelves, tracks reading progress, surfaces the next unread book, and watches for upcoming releases.
- **Kept EPUB Library, Word Stats & Bulk Import** — Grab books or upload a folder of DRM-free EPUBs (or scan `./books`). FOIR validates every EPUB, matches existing entries by ISBN/title/author, extracts embedded covers, and computes word counts and reading-time estimates.
- **AI Custom Covers & Series Banners** — Optionally generate custom collector's, discreet, rom-com, dark fantasy, or bookplate book covers and series banners (via Gemini) and patch custom covers directly into saved EPUBs.
- **Reading DNA & History Imports** — Learns favorite authors, loved books, genres, and hard no's while excluding already-read and DNF titles. Import from **Hardcover** (API sync), **Goodreads** CSV, **Amazon Kindle** Data Export (`.zip`/CSV/JSON), **StoryGraph** CSV, **Kindle `My Clippings.txt`**, **Z-Library** download history, or **Quick Paste** lists.
- **Pluggable Book Sources & Send-to-Kindle** — Search and fetch structurally validated EPUBs from a configured mirror, [zlib CLI](https://github.com/heartleo/zlib), local `./books` folder, OPDS catalogs (Calibre-Web / Kavita / Komga / Gutenberg), Project Gutenberg (Gutendex), or opt-in web search, plus Amazon Kindle & Libby links and one-tap SMTP **Send-to-Kindle**.
- **Flexible LLM Engine** — Works with **OpenAI** (and OpenAI-compatible APIs like OpenRouter/Groq), **Anthropic**, **Google Gemini**, **local Ollama**, **OpenCode CLI**, or free catalog-only mode out of the box.
- **Installable E-Ink PWA** — Warm **Paper** (light) and **Night** (dark) themes, optional *Ex Libris* bookplate & dedication note, and iOS/Android Home Screen app support.
- **Remote Access & Admin Console** — Optional **Cloudflare Tunnel** or local **Caddy TLS** sidecar with 1-year auto-renewing **device pairing** (no repeated logins), plus a password-protected `/admin` console that keeps technical settings out of the reader's way.
- **Optional In-App Change Requests** — Let the reader request UI or feature tweaks in plain English from their phone via an optional host-side [T3 Code](scripts/t3_bridge.py) bridge.

---

## Self-Hosting Quick Start (Docker)

### Prerequisites

- **Docker Engine** and **Docker Compose v2** (`docker compose`)
- No Node.js or Python installation is required on the host — the multi-stage [`Dockerfile`](Dockerfile) builds the Preact frontend and packages the Python 3.12 runtime inside the container.
- A few hundred MB of disk space for the image, plus storage for your `./books` EPUB library and cached covers.

### 1. Clone, configure, and start

```bash
git clone https://github.com/rogersau/foir.git
cd foir
cp .env.example .env
docker compose up -d --build foir
```

Verify the container is healthy:

```bash
curl -fsS http://localhost:8000/api/health
```

### 2. First-run setup

1. Open **[http://localhost:8000/admin](http://localhost:8000/admin)** to create your admin password (or pre-set `ADMIN_PASSWORD` in `.env`).
2. Inside `/admin`, configure any optional integrations you want — LLM API keys, Hardcover API key, Send-to-Kindle SMTP, OPDS/mirror sources, and personalization. Changes saved in `/admin` take effect immediately with no container restart.
3. Open **[http://localhost:8000](http://localhost:8000)** to start using FOIR.

### Accessing from your local network (LAN)

For safety, `docker-compose.yml` binds port `8000` to **`127.0.0.1` by default** (`FOIR_BIND_IP=127.0.0.1`), assuming you will put FOIR behind a reverse proxy or Cloudflare Tunnel.

If you want to open FOIR directly from a phone or tablet on your home Wi-Fi (`http://<server-ip>:8000`), set `FOIR_BIND_IP` in `.env` and recreate the container:

```bash
# In .env:
FOIR_BIND_IP=0.0.0.0    # or your server's specific LAN IP, e.g. 192.168.1.50
```

```bash
docker compose up -d foir
```

> **Tip:** Before exposing FOIR to the internet (or an untrusted network), enable [device pairing & HTTPS](#exposing-foir--remote-access).

---

## Configuration

FOIR has two configuration layers:

1. **Runtime settings** (LLM keys, Hardcover, SMTP, book sources, personalization) can be set in `.env` **or** changed live in `/admin` (saved in SQLite and applied immediately).
2. **Infrastructure settings** (port binding, device auth, Cloudflare Tunnel, Caddy TLS, `PUBLIC_URL`, `ADMIN_PASSWORD`, volume paths) live in `.env` and require `docker compose up -d` after edits.

See [`.env.example`](.env.example) for the complete annotated template.

| Category | Key Variables | Notes |
| --- | --- | --- |
| **Network & Paths** | `FOIR_BIND_IP`, `DATA_DIR`, `BOOKS_DIR` | `FOIR_BIND_IP` defaults to `127.0.0.1`. Container paths default to `/data` and `/books`. |
| **Personalization** | `READER_NAME`, `GIFT_NOTE`, `GIFT_NOTE_FROM`, `ADMIN_NAME`, `CHRISTMAS_GREETING_ENABLED`, `SHOW_RANDOM_CLIPPING` | Optional *Ex Libris* colophon, welcome dedication, and random Kindle quote on the home screen. |
| **LLM Providers** | `LLM_PROVIDER` (`auto`, `openai`, `anthropic`, `gemini`, `ollama`, `opencode`, `none`), `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`, `OPENAI_REASONING_EFFORT`, `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `OLLAMA_BASE_URL`, `OLLAMA_MODEL`, `OPENCODE_CLI_PATH`, `OPENCODE_MODEL` | `auto` picks the first configured provider in order: OpenAI → Anthropic → Gemini → OpenCode CLI → free catalog-only mode. |
| **Metadata & AI Art** | `HARDCOVER_API_KEY`, `GOOGLE_BOOKS_API_KEY`, `GEMINI_API_KEY` | Hardcover unlocks library sync and richer tropes/series data. `GEMINI_API_KEY` also enables AI-generated custom book covers & series banners (even if you use another LLM for recommendations). |
| **Book Sources** | `ANNAS_ARCHIVE_ENABLED`, `ANNAS_ARCHIVE_SECRET_KEY`, `ANNAS_ARCHIVE_URL`, `ZLIB_CLI_ENABLED`, `ZLIB_CLI_LANGUAGE`, `ZLIB_DOMAIN`, `ZLIB_PROXY`, `MIRROR_URL`, `MIRROR_URLS`, `MIRROR_COOKIE`, `MIRROR_USERNAME`, `MIRROR_PASSWORD`, `MIRROR_API_KEY`, `MIRROR_SEARCH_PATH`, `OPDS_URL`, `OPDS_URLS`, `OPDS_USERNAME`, `OPDS_PASSWORD`, `AMAZON_DOMAIN`, `WEB_SEARCH_ENABLED` | Local `./books`, Gutendex, Amazon Kindle links, and Libby links work with zero config. |
| **Send-to-Kindle** | `KINDLE_EMAIL`, `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_USE_TLS` | Port `465` uses implicit SSL; port `587` uses STARTTLS when `SMTP_USE_TLS=true`. |
| **Remote Access** | `DEVICE_AUTH_ENABLED`, `PUBLIC_URL`, `DEVICE_SESSION_DAYS`, `PAIR_CODE_TTL_MINUTES`, `ALLOW_LOCALHOST_BYPASS`, `CLOUDFLARE_TUNNEL_TOKEN` | Enable `DEVICE_AUTH_ENABLED=true` before exposing FOIR publicly. |
| **Local Caddy TLS** | `TLS_DOMAIN`, `TLS_BIND_IP`, `TLS_BIND_IPV6`, `CLOUDFLARE_API_TOKEN` | Used only with the optional `tls` Docker Compose profile. |
| **Admin Console** | `ADMIN_PASSWORD`, `ADMIN_SESSION_DAYS` | If `ADMIN_PASSWORD` is omitted, set a password on first visit to `/admin`. Setting it in `.env` overrides the DB password. |
| **Change Requests** | `T3_BRIDGE_URL`, `T3_BRIDGE_TOKEN`, `T3_PROVIDER`, `T3_MODEL` | Optional host-side T3 Code bridge. |

### Setting Up an LLM Provider

FOIR works out of the box in **free catalog-only mode** (no API key required), or you can plug in any supported LLM in `/admin` or `.env`:

- **OpenAI / OpenAI-compatible APIs (OpenRouter, Groq, OpenCode Go, vLLM):** Set `OPENAI_API_KEY` (and optionally `OPENAI_BASE_URL` and `OPENAI_MODEL`).
- **Anthropic Claude:** Set `ANTHROPIC_API_KEY` (default model: `claude-3-5-sonnet-latest`).
- **Google Gemini:** Set `GEMINI_API_KEY` (default model: `gemini-flash-lite-latest`). Adding a Gemini key also unlocks **AI custom covers & series banners** regardless of which provider you pick for recommendations.
- **Local Ollama (free & private):** `docker-compose.yml` already maps `host.docker.internal` to your host machine, so set:
  ```bash
  LLM_PROVIDER=ollama
  OLLAMA_BASE_URL=http://host.docker.internal:11434
  OLLAMA_MODEL=llama3.1
  ```
  *(Ensure Ollama on the host is listening on `0.0.0.0:11434` or the Docker bridge IP, e.g. `OLLAMA_HOST=0.0.0.0`.)*
- **OpenCode CLI (host mount):** Keep machine-specific bind mounts out of `docker-compose.yml` by putting them in a gitignored `docker-compose.override.yml` (Docker Compose merges it automatically):
  ```yaml
  services:
    foir:
      volumes:
        - ${HOME}/.opencode/bin/opencode:/usr/local/bin/opencode:ro
        - ${HOME}/.local/share/opencode:/root/.local/share/opencode
        - ${HOME}/.config/opencode:/root/.config/opencode:ro
  ```

### Setting Up Send-to-Kindle (SMTP)

To deliver DRM-free EPUBs to a Kindle with one tap:

1. Find your Kindle email address (`...@kindle.com`) in **Amazon → Account → Content & Devices → Preferences → Personal Document Settings**.
2. On the same Amazon page, add your sender address (for example, your Gmail address) to the **Approved Personal Document E-mail List**.
3. Configure your `@kindle.com` address and SMTP credentials in `/admin` (or `.env`). Example for Gmail using an [App Password](https://myaccount.google.com/apppasswords):
   ```bash
   KINDLE_EMAIL=you_abc123@kindle.com
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_USERNAME=you@gmail.com
   SMTP_PASSWORD=xxxx xxxx xxxx xxxx
   SMTP_FROM_EMAIL=you@gmail.com
   SMTP_USE_TLS=true
   ```

---

## Exposing FOIR & Remote Access

Before exposing FOIR outside `localhost`, turn on **device pairing** in `.env` so only devices you explicitly approve can access the app:

```bash
DEVICE_AUTH_ENABLED=true
PUBLIC_URL=https://books.yourdomain.com
```

Paired devices receive a 1-year `HttpOnly` session cookie that automatically renews on use — no repeated logins. Direct loopback requests from `127.0.0.1` bypass pairing by default (`ALLOW_LOCALHOST_BYPASS=true`) unless proxy headers (`X-Forwarded-For` / `CF-Connecting-IP`) are present.

Choose whichever access method fits your setup:

### Option 1: Cloudflare Tunnel (Recommended — Remote HTTPS, No Port Forwarding)

Access FOIR from your phone anywhere without opening router ports or running a VPN:

1. In **Cloudflare Zero Trust → Networks → Tunnels**, create a tunnel, copy the tunnel token, and add a **Public Hostname** (e.g. `books.yourdomain.com`) pointing to `http://foir:8000`.
2. Add to `.env`:
   ```bash
   DEVICE_AUTH_ENABLED=true
   PUBLIC_URL=https://books.yourdomain.com
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   ```
3. Start FOIR with the `cloudflare` profile:
   ```bash
   docker compose --profile cloudflare up -d --build
   ```

### Option 2: Split-Horizon Local HTTPS (Included Caddy + Cloudflare DNS-01 Sidecar)

Want real Let's Encrypt HTTPS on your LAN (for PWA install and secure cookies) without exposing your server to the public internet? FOIR ships an optional Caddy sidecar (`caddy/`) built with the Cloudflare DNS-01 plugin:

1. Point your domain's local DNS record (e.g. Pi-hole, AdGuard Home, or router DNS) to your host's LAN IP.
2. Create a Cloudflare API token with **Zone → DNS → Edit** permission for your domain.
3. Add to `.env`:
   ```bash
   DEVICE_AUTH_ENABLED=true
   PUBLIC_URL=https://books.yourdomain.com
   TLS_DOMAIN=books.yourdomain.com
   TLS_BIND_IP=192.168.1.50
   # Optional IPv6 bind address (defaults to ::1):
   # TLS_BIND_IPV6=fd00::50
   CLOUDFLARE_API_TOKEN=your-cloudflare-api-token
   ```
4. Start FOIR with the `tls` profile:
   ```bash
   docker compose --profile tls up -d --build
   ```

*(You can also combine both profiles — `--profile cloudflare --profile tls` — for fast local LAN access at home and Cloudflare Tunnel away from home.)*

### Option 3: Your Own Reverse Proxy (Nginx, Traefik, Caddy, Tailscale Serve)

Keep `FOIR_BIND_IP=127.0.0.1` and proxy HTTPS traffic to `http://127.0.0.1:8000`. Make sure your proxy forwards standard headers so FOIR sets `Secure` cookies and enforces device auth accurately:

- `X-Forwarded-Proto: https`
- `X-Forwarded-For: <client-ip>`
- `Host: <your-domain>`

Allow a generous upstream read timeout (e.g. `120s`) for AI recommendation generation and EPUB fetching.

### Pairing a Phone & Installing as a Home Screen App (PWA)

1. Generate a single-use pairing code (valid for 15 minutes by default) via `/admin` or the CLI:
   ```bash
   docker compose exec foir python -m app.pair --label "Phone"
   ```
   You can also manage paired devices from the CLI:
   ```bash
   docker compose exec foir python -m app.pair --list
   docker compose exec foir python -m app.pair --revoke <device-id>
   ```
2. Open your `PUBLIC_URL` on your phone, tap **Add to Home Screen** (iOS Safari: Share → Add to Home Screen; Android Chrome: Menu → Install app), open the installed app, and enter the 8-character pairing code once (or tap the one-tap `/pair?code=...` link).

---

## Book Sources & EPUB Library

FOIR searches configured EPUB sources in priority order:

**configured mirror → Anna's Archive → `zlib` CLI → local `./books` → OPDS → Project Gutenberg (Gutendex) → opt-in web search**

Every candidate must pass strict title/author or identifier matching **and** structural EPUB validation (ZIP `mimetype` first/stored, valid `META-INF/container.xml` → OPF). Corrupt or mismatched files are rejected automatically.

### Out-of-the-Box & OPDS Sources

- **Project Gutenberg (Gutendex)** and the **local `./books` folder** work with zero configuration.
- **OPDS catalogs** (Calibre-Web, Kavita, Komga, Calibre Content Server, or Project Gutenberg OPDS):
  ```bash
  OPDS_URL=https://gutenberg.org/ebooks/search.opds/?query={searchTerms}
  # Comma-separate additional catalogs in OPDS_URLS:
  # OPDS_URLS=http://host.docker.internal:8083/opds
  # Optional Basic Auth:
  # OPDS_USERNAME=
  # OPDS_PASSWORD=
  ```
- See [`docs/INTEGRATING_BOOK_SOURCES.md`](docs/INTEGRATING_BOOK_SOURCES.md) for the `BookSource` plugin interface.

### Anna's Archive

Anna's Archive has no public search API, so FOIR signs in with your account secret key, scrapes the search results page, and resolves downloads through the account fast-download API. The key is exchanged for an in-memory session cookie (never written to disk) and only sent to the configured HTTPS mirror. Enable it in **Admin → Anna's Archive** or in `.env`:

```bash
ANNAS_ARCHIVE_ENABLED=true
ANNAS_ARCHIVE_SECRET_KEY=your-account-secret-key
# Optional mirror override (must be https://):
# ANNAS_ARCHIVE_URL=https://annas-archive.gd
```

Because mirror domains rotate, verify the current domain before changing `ANNAS_ARCHIVE_URL` — your key is sent there.

### Z-Library via `zlib` CLI

The Docker image bundles a pinned, checksum-verified [zlib CLI](https://github.com/heartleo/zlib) binary. FOIR never sees or stores your password — the CLI keeps its own session in `./data/zlib`:

```bash
docker compose exec foir zlib doctor                        # find a reachable domain
docker compose exec foir zlib login --domain https://z-lib.gd
```

You can also import your Z-Library download history without re-downloading files from **Import → Z-Library Download History** (or `POST /api/import/zlib-history?shelf=to-read`).

To build the Docker image **without** the bundled `zlib` CLI:

```bash
docker compose build --build-arg ZLIB_CLI_VERSION= foir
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

### Bulk EPUB Import

Drop DRM-free EPUBs into `./books` and click **Scan that folder instead**, or upload files in **Preferences → Import Reading History → Import Your EPUBs**:

```bash
# Scan the mounted /books folder
curl -X POST "http://localhost:8000/api/import/epubs/scan?shelf=to-read"

# Upload one or more EPUBs
curl -X POST "http://localhost:8000/api/import/epubs" \
  -F "files=@book.epub" -F "shelf=to-read"
```

### Validated EPUB Fetch API

FOIR also exposes a single HTTP endpoint for fetching a verified EPUB by title/author or book code (ISBN-10/13, MD5, ASIN, etc.):

```bash
# By title (+ optional author)
curl -fS -OJ "http://localhost:8000/api/fetch-epub?title=Pride%20and%20Prejudice&author=Jane%20Austen"

# By code — ISBN-10/13, MD5/record id, numeric id, or ASIN (auto-detected)
curl -fS -OJ "http://localhost:8000/api/fetch-epub?code=9780141439518"
```

Pin a source with `?source=<id>` (discover via `GET /api/sources`), save to `./books` with `?save=true`, or cycle to the next candidate with repeatable `?exclude=<X-FOIR-Candidate>`. See [`docs/API_FETCH_EPUB.md`](docs/API_FETCH_EPUB.md) for the full contract and Python client example.

---

## Data, Updating & Backups

### Persistent Files on Disk

Everything FOIR needs to persist lives in two bind-mounted folders plus `.env`:

| Path | Contents | Back up? |
| --- | --- | --- |
| `./data/foir.db` | SQLite database (shelves, taste profile, settings overrides, paired devices, series, release radar, clippings) | **Yes** (use online SQLite backup while running) |
| `./data/covers/` | Cached & AI-generated book covers | Recommended |
| `./data/series-art/` | AI-generated series banners | Recommended |
| `./data/zlib/` | `zlib` CLI session & config | No (contains session credentials; easy to re-login) |
| `./books/` | Kept DRM-free EPUB library | **Yes** |
| `.env` | Deployment & secret config | Separately / encrypted (never commit to git) |

### Updating FOIR

Pull the latest changes and rebuild **only** the `foir` service (so sidecars like `cloudflared` or `caddy` stay up):

```bash
git pull
docker compose up -d --build foir
curl -fsS http://localhost:8000/api/health
```

`docker-compose.yml` sets `stop_grace_period: 60s` so in-flight AI recommendation jobs can finish cleanly during redeploys. Database migrations run automatically on startup.

### Backups (Google Drive via `rclone`)

[`scripts/backup_gdrive.py`](scripts/backup_gdrive.py) takes a safe WAL-mode online SQLite snapshot, verifies it with `PRAGMA integrity_check`, and uploads `foir.db`, `./books/`, `./data/covers/`, and `./data/series-art/` to Google Drive (skipping `.env` and `./data/zlib/`):

```bash
# 1. Configure an rclone remote once (if you haven't already)
rclone config

# 2. Test with a dry run
python3 scripts/backup_gdrive.py --remote gdrive:FOIR-Backups --dry-run

# 3. Run a backup (keeps 30 days of dated DB snapshots + foir-latest.db)
python3 scripts/backup_gdrive.py --remote gdrive:FOIR-Backups
```

Useful flags: `--no-media` (DB + `books/` only), `--retention-days 60`, `--sync` (mirror deletions on Drive). To run daily at 03:30 via `cron`:

```cron
30 3 * * * /usr/bin/python3 /path/to/foir/scripts/backup_gdrive.py --remote gdrive:FOIR-Backups --quiet
```

### Restoring from a Backup

```bash
docker compose stop foir
rm -f ./data/foir.db-wal ./data/foir.db-shm
cp /path/to/backup/foir-latest.db ./data/foir.db
# Optional: restore ./books/, ./data/covers/, and ./data/series-art/
docker compose start foir
```

---

## Optional: In-App Change Requests (T3 Code Bridge)

FOIR includes an optional **Request a Change** modal so readers can describe UI or feature tweaks in plain English from their phone and route them to a local [T3 Code](scripts/t3_bridge.py) instance:

```bash
# On the host machine:
T3_BRIDGE_TOKEN=$(openssl rand -hex 24) python3 scripts/t3_bridge.py
```

Then set `T3_BRIDGE_URL=http://host.docker.internal:3774` and `T3_BRIDGE_TOKEN=<same-secret>` in `.env` (or `/admin`).

---

## Running Without Docker & Local Development

Requires **Python 3.12+** and **Node.js 22+**. The frontend lives in `frontend/` (Preact + `@preact/signals` + TypeScript, bundled by Vite) and builds into `app/static/dist/`, which FastAPI serves directly:

```bash
# 1. Build the frontend
npm --prefix frontend install
npm --prefix frontend run build

# 2. Install Python dependencies and start FastAPI
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

For live frontend development, run `uvicorn app.main:app --reload` in one terminal and `npm --prefix frontend run dev` in a second terminal (Vite proxies `/api` to `http://127.0.0.1:8000`).

Typecheck and run the test suite (after a frontend build):

```bash
npm --prefix frontend run check
python3 -m pytest
```

### Project Layout

```text
app/
  main.py            # FastAPI app, auth middleware & API routes
  config.py          # Pydantic settings (.env + defaults)
  db.py              # SQLite persistence layer
  models.py          # Request/response schemas
  pair.py            # CLI helper for device pairing codes
  services/          # Recommender, Hardcover, series tracker, release radar, artwork, importers, auth, EPUB validation, Kindle SMTP
  sources/           # Pluggable book sources (mirror, zlib_cli, local_folder, opds, gutendex, libby, etc.)
  static/            # Runtime PWA assets (icons, manifest, service worker) + built dist/
caddy/               # Optional Caddy + Cloudflare DNS-01 TLS reverse proxy image
frontend/            # Preact + Signals + TypeScript source, Vite config, page templates
docs/                # EPUB fetch API spec & book source integration guide
scripts/             # zlib CLI installer, rclone Google Drive backup, optional T3 Code bridge
tests/               # Pytest suite
```

---

## Troubleshooting

- **Can't open FOIR from my phone on Wi-Fi (`http://<server-ip>:8000`):** `FOIR_BIND_IP` defaults to `127.0.0.1`. Set `FOIR_BIND_IP=0.0.0.0` in `.env` and run `docker compose up -d foir`.
- **Pairing redirects loop or cookies don't stick behind a reverse proxy:** Ensure your proxy sets `X-Forwarded-Proto: https` and `X-Forwarded-For`, and that `PUBLIC_URL` in `.env` matches your external `https://...` URL.
- **Locked out of `/admin`:** Set `ADMIN_PASSWORD=your-new-password` in `.env` and run `docker compose up -d foir` (the env var takes precedence over the database password).
- **`zlib` CLI searches fail or say domain unreachable:** Run `docker compose exec foir zlib doctor` to find a working domain, then `docker compose exec foir zlib login --domain https://<domain>`.
- **Checking logs and health:**
  ```bash
  curl -fsS http://localhost:8000/api/health
  docker compose logs -f --tail=100 foir
  ```
