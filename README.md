<img src="assets/icon.svg" width="64" height="64" alt="">

# FOIR — Fuck Off, I'm Reading

A self-hosted, single-container web app for finding your next book by tropes, mood, and reading history.

## Features

- **Trope & Vibe Recommendations:** Pick from curated trope chips (Romance, Fantasy, Thriller, Vibe), add custom tropes, reference favorite books/authors, set spice & series constraints, and get personalized pitches.
- **Published Book Verification:** Verifies recommendations against **Open Library** and **Google Books** for real covers, page counts, publication years, and descriptions.
- **Amazon & Goodreads History Import:**
  - **Goodreads CSV** (`goodreads_library_export.csv`) — imports shelves, star ratings, dates read, and custom tags.
  - **Amazon Kindle Data Export** — accepts the full `.zip` from *Amazon → Account → Request Your Data → Kindle* or individual CSV/JSON files.
  - Also supports **StoryGraph CSV**, Kindle **`My Clippings.txt`**, and **Quick Paste** lists.
- **Automatic Taste Profile ("Reading DNA"):** Learns favorite authors, loved books, genres, and DNF/disliked books, excludes already-read books from future recommendations, and lets you edit favorite tropes & hard no's.
- **Pluggable Book Sources & Send-to-Kindle:** Built-in Amazon Kindle Store links, Libby links, Project Gutenberg (Gutendex), Local `/books` EPUB library, OPDS (Calibre-Web / Kavita) support, Z-Library through the [zlib CLI](https://github.com/heartleo/zlib), and a configurable mirror, with SMTP Send-to-Kindle delivery for DRM-free EPUBs.
- **Flexible Recommendation Engine:** Works with **OpenAI** (or OpenAI-compatible endpoints), **Anthropic**, **Google Gemini**, **local Ollama**, or free catalog-only mode out of the box.

## Quick Start (Docker)

```bash
cp .env.example .env
# Optionally add an OpenAI / Anthropic / Gemini API key or Ollama URL in .env
# (or configure everything in the web UI under Settings)
docker compose up --build -d
```

Open [http://localhost:8000](http://localhost:8000).

## Local Development

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

## Fetch an EPUB by title/code (`GET /api/fetch-epub`)

Give a book name (optionally author) or a book code, get a validated EPUB back:

```bash
# By title (+ optional author)
curl -OJ "http://localhost:8000/api/fetch-epub?title=Pride%20and%20Prejudice&author=Jane%20Austen"

# By code — ISBN, MD5/record id, numeric id, or ASIN (auto-detected)
curl -OJ "http://localhost:8000/api/fetch-epub?code=9780141439518"
curl -OJ "http://localhost:8000/api/fetch-epub?code=d41d8cd98f00b204e9800998ecf8427e"
```

- Sources are tried in order: configured mirror → zlib CLI → local `/books`
  library → OPDS → Project Gutenberg → opt-in web search. Limit with
  `?source=mirror` (see `GET /api/sources`); `?save=true` also stores the file
  in `books/`.
- Every download must pass strict title/author matching (or code↔EPUB
  identifier matching for code-only requests) **and** structural EPUB
  validation (ZIP `mimetype` first/stored, `META-INF/container.xml` → OPF).
  Wrong-book or corrupt files are rejected and the next source is tried.
- Responses: `200 application/epub+zip` with `X-FOIR-Source` /
  `X-FOIR-Match-Score` / `X-FOIR-Candidate` headers (the last marks exactly
  which candidate was returned — pass it back as repeatable `?exclude=…` to
  fetch the next one); `400` missing title/code; `404` nothing found;
  `422` candidates downloaded but rejected (details in `tried[]`).

### Starter sources that work out of the box

No configuration needed:

- **Project Gutenberg via Gutendex** (built-in) and the **local `books/` folder**.

Public-domain OPDS catalog (verified live against the endpoint — returns a
validated EPUB for e.g. *Pride and Prejudice*):

```bash
OPDS_URL=https://gutenberg.org/ebooks/search.opds/?query={searchTerms}
# Your own Calibre-Web/Kavita/Komga can be added the same way, and extras
# comma-separated in OPDS_URLS=http://localhost:8083/opds,...
```

Recently-dead public feeds to **avoid** (still listed in many roundups):
Internet Archive `bookserver.archive.org`, Feedbooks `catalog.feedbooks.com` (empty), ManyBooks OPDS (bot-walled), and Standard Ebooks OPDS (supporters-only login required).

### Z-Library via the zlib CLI

FOIR can search and download through the [zlib CLI](https://github.com/heartleo/zlib).
The CLI owns the account (domains, login, session); FOIR only runs
`zlib search … --json` and `zlib download <id:hash> --json` and never sees your
password.

The Docker image ships the CLI (pinned release, checksum-verified). Log in once;
the session is kept in `./data/zlib`:

```bash
docker compose exec foir zlib doctor                      # find a reachable domain
docker compose exec foir zlib login --domain https://z-lib.gd
```

Settings → **Z-Library (zlib CLI)** shows the version, login state and remaining
daily downloads. From `.env` (or Settings) you can also set:

```bash
ZLIB_CLI_ENABLED=true        # turn the source off with false
ZLIB_CLI_PATH=/usr/local/bin/zlib   # default: `zlib` on PATH
ZLIB_CLI_LANGUAGE=english    # optional search language filter
ZLIB_DOMAIN=https://z-lib.gd # passed to the CLI; it otherwise uses the login's domain
ZLIB_PROXY=http://host.docker.internal:7890
```

**Import your download history:** the Import tab's **Z-Library Download
History** card (or `POST /api/import/zlib-history?shelf=to-read`) runs
`zlib history --json` page by page and adds every book you downloaded to your
library. Nothing is downloaded again. Downloads land on To Be Read by default
(`shelf=read` marks them Read, dated by the Z-Library download date), and a book
already marked Read is never downgraded. `max_pages` (default 20, the most
recent 1,000 downloads) bounds how far back it reaches; importing twice only
updates what is already there.

Local development: install the CLI on your machine (`brew install heartleo/tap/zlib-cli`,
or the [install script](https://github.com/heartleo/zlib#install)), run
`zlib login`, and start FOIR — the binary is found on `PATH`.

Build without the bundled CLI (and mount your own binary) with
`docker compose build --build-arg ZLIB_CLI_VERSION=`.

### Configuring the mirror source

The mirror source only contacts hosts **you** configure — your own
Z-Lib/Anna's Archive-style instance or account. Set in `.env` (see
[`.env.example`](.env.example)) or Settings:

```bash
MIRROR_URL=https://your-mirror.example
MIRROR_URLS=https://mirror2.example          # optional, comma-separated
MIRROR_COOKIE=...                            # or MIRROR_USERNAME/PASSWORD, or MIRROR_API_KEY
MIRROR_SEARCH_PATH=/search?q={query}         # optional; common paths probed otherwise
WEB_SEARCH_ENABLED=false                     # opt-in fallback for direct .epub links
```

## Remote Access (Cloudflare Tunnel + Device Pairing)

To make FOIR available on your phone anywhere without port forwarding, VPN apps, or repeated logins:

1. **Create a free Cloudflare Tunnel:** in Cloudflare Zero Trust → *Networks → Tunnels → Create a tunnel* (Cloudflared), copy the tunnel token, and add a **Public Hostname** (e.g. `books.yourdomain.com`) pointing to service `http://foir:8000`.
2. **Enable device pairing in `.env`:**
   ```bash
   DEVICE_AUTH_ENABLED=true
   PUBLIC_URL=https://books.yourdomain.com
   CLOUDFLARE_TUNNEL_TOKEN=eyJhIjoi...
   ```
3. **Start FOIR with the tunnel sidecar:**
   ```bash
   docker compose --profile cloudflare up --build -d
   ```
4. **Generate a one-time pairing code:**
   ```bash
   docker compose exec foir python -m app.pair --label "Wife's iPhone"
   ```
   (Once paired — or from Settings → **Remote Access & Paired Devices** — you can generate new codes or revoke lost devices from the web UI too.)
5. **Install as a Home Screen app on her phone:**
   - Open `https://books.yourdomain.com` on her phone and tap **Add to Home Screen** (iOS Safari: Share → Add to Home Screen; Android Chrome: Install app).
   - Open the new FOIR icon, enter the 8-character pairing code once (or tap the one-tap link), and she's paired for a full year (auto-renews whenever she uses it).

## Integrating Book Sources

See [`docs/INTEGRATING_BOOK_SOURCES.md`](docs/INTEGRATING_BOOK_SOURCES.md) for the `BookSource` plugin interface, OPDS / Local EPUB setup, and Send-to-Kindle SMTP configuration.
