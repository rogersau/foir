# AGENTS.md — FOIR (Fuck Off, I'm Reading)

Instructions for coding agents working on this repository.

## Project Overview

- **Backend:** Python 3.12 + FastAPI (`app/main.py`), SQLite (`app/db.py`), Pydantic v2 (`app/models.py`, `app/config.py`), services under `app/services/`, book sources under `app/sources/`.
- **Frontend:** Vanilla HTML/CSS/JS E-Ink SPA in `app/static/` (`index.html`, `app.js`, `styles.css`, `pair.html`). Preserve the warm "Paperback & E-Ink" visual style (serif typography, hairline rules, light Paper and dark Night themes, mobile-friendly layout).
- **Deployment:** Docker Compose (`Dockerfile`, `docker-compose.yml`). Persistent data lives in `./data` (`/data` in container) and `./books` (`/books` in container).

## Before Finishing Any Change

1. **Run the test suite** and ensure all tests pass:
   ```bash
   python3 -m pytest
   ```
2. **Rebuild and restart the Docker container** so the live app immediately reflects your changes:
   ```bash
   docker compose up -d --build foir
   ```
   (Do not bring down other services or sidecars like `cloudflared`; target `foir` specifically.)
3. **Verify the running container is healthy**:
   ```bash
   curl -fsS http://localhost:8000/api/health
   ```
4. **Never commit secrets** (`.env`, API keys, tokens, or `./data/` files).

## Handling In-App Change Requests

Requests submitted through FOIR's **Request a Change** feature come directly from the app's reader (in plain English, often from a phone or tablet). When implementing one:

- Make reasonable UX decisions that match FOIR's existing E-Ink aesthetic rather than blocking on minor details, unless a critical requirement is genuinely ambiguous.
- Add or update tests in `tests/` for new backend behavior.
- Always run `pytest` and rebuild/restart the `foir` Docker container (`docker compose up -d --build foir`) before finishing.
- End your final message with a short, plain-English summary of what changed (no jargon), so it reads nicely inside FOIR's Requests view.
