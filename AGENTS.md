# AGENTS.md — FOIR (Fuck Off, I'm Reading)

Instructions for coding agents working on this repository.

## Project Overview

- **Backend:** Python 3.12 + FastAPI (`app/main.py`), SQLite (`app/db.py`), Pydantic v2 (`app/models.py`, `app/config.py`), services under `app/services/`, book sources under `app/sources/`.
- **Frontend:** Preact + `@preact/signals` + TypeScript single-page app in `frontend/`, bundled by Vite. Vite emits the reader, admin console, and pair page into `app/static/dist/` (gitignored), and FastAPI serves those built files for `/`, `/admin`, and `/pair`.
  - `frontend/src/App.tsx` is the reader shell (header, five tab views, colophon, modals, toast); `frontend/src/entries/{main,admin,pair}.tsx` are the Vite entry points.
  - UI lives in `frontend/src/views/`, `frontend/src/components/`, and `frontend/src/components/modals/`; application state is Signals-based in `frontend/src/state/`; API calls use the typed client in `frontend/src/api/`.
  - `frontend/src/api/schema.d.ts` is generated from the FastAPI OpenAPI schema (tracked so `tsc` works out of the box); `frontend/src/api/types.ts` contains the hand-written app types.
  - Styles are modular slices of the original E-Ink stylesheet in `frontend/src/styles/`. `index.css` import order is significant (later responsive/feature slices intentionally override earlier rules) — do not reorder.
  - Static runtime assets (`favicon.png`, app icons, `logo-mark.png`, `manifest.json`, `sw.js`) stay in `app/static/`; Vite's content-hashed bundles are served from `/static/dist/assets/` and cached immutably.
- Preserve the warm "Paperback & E-Ink" visual style (serif typography, hairline rules, light Paper and dark Night themes, mobile-friendly layout).
- **Deployment:** Docker Compose (`Dockerfile`, `docker-compose.yml`). The Dockerfile is a two-stage build: Node builds `frontend/` into `app/static/dist`, then a Python 3.12 image runs FastAPI (no Node.js in the runtime container). Persistent data lives in `./data` (`/data` in container) and `./books` (`/books` in container).

## Frontend Development

```bash
npm --prefix frontend install          # once
npm --prefix frontend run dev          # Vite dev server, proxies API to :8000
npm --prefix frontend run check        # tsc --noEmit
npm --prefix frontend run build        # writes app/static/dist/
```

Run the FastAPI backend on `http://127.0.0.1:8000` alongside `npm run dev` for live data. Tests that serve `/`, `/admin`, and `/pair` require a fresh `npm run build` first (or a Docker-built image).

## Before Finishing Any Change

1. **Regenerate API types** if FastAPI routes or Pydantic models changed, then typecheck:
   ```bash
   npm --prefix frontend run gen:api
   npm --prefix frontend run check
   ```
2. **Build the frontend** and verify Vite emits `app/static/dist/index.html`, `admin.html`, `pair.html`, and `assets/*`:
   ```bash
   npm --prefix frontend run build
   ```
3. **Run the test suite** and ensure all tests pass:
   ```bash
   python3 -m pytest
   ```
4. **Rebuild and restart the Docker container** so the live app immediately reflects your changes:
   ```bash
   docker compose up -d --build foir
   ```
   (Do not bring down other services or sidecars like `cloudflared`; target `foir` specifically.)
5. **Verify the running container is healthy**:
   ```bash
   curl -fsS http://localhost:8000/api/health
   ```
6. **Never commit secrets** (`.env`, API keys, tokens, or `./data/` files) or generated frontend build output (`frontend/node_modules/`, `app/static/dist/`).

## Handling In-App Change Requests

Requests submitted through FOIR's **Request a Change** feature come directly from the app's reader (in plain English, often from a phone or tablet). When implementing one:

- Make reasonable UX decisions that match FOIR's existing E-Ink aesthetic rather than blocking on minor details, unless a critical requirement is genuinely ambiguous.
- Add or update tests in `tests/` for new backend behavior.
- Always run `npm --prefix frontend run check`, `npm --prefix frontend run build`, and `pytest`, then rebuild/restart the `foir` Docker container (`docker compose up -d --build foir`) before finishing.
- End your final message with a short, plain-English summary of what changed (no jargon), so it reads nicely inside FOIR's Requests view.
