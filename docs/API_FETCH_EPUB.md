# Integration Spec: Fetch a Validated EPUB

For: agent/developer integrating a client against FOIR.
Scope: **only the HTTP contract below.** Where the server obtains the file
is an internal detail — do not depend on it, do not hardcode any upstream,
and do not add your own file fetching. Call this one endpoint.

## Endpoint

```
GET /api/fetch-epub
```

Base URL is whatever hosts FOIR (e.g. `http://localhost:8000`). No auth
beyond what the host itself requires. Always timeout generously
(recommended: 60s) — the server may try several candidates before answering.

## Request

Query parameters (all optional individually; at least one identifier required):

| Param    | Type   | Required               | Notes |
|----------|--------|------------------------|-------|
| `title`  | string | with `author`, recommended | Book title. Fuzzy-matched server-side. |
| `author` | string | no                     | Author name; improves matching. Omit if unknown. |
| `code`   | string | alternative to `title` | Book code, auto-detected server-side (see below). |
| `isbn`   | string | alternative to `code`  | Alias of `code` for ISBNs. Hyphens allowed. |
| `id`     | string | alternative to `code`  | Alias of `code`. |
| `source` | string | no                     | Pin to one server source id. Discover ids via `GET /api/sources`; omit to let the server choose. Do not hardcode ids you have not discovered. |
| `save`   | bool   | no, default `false`    | If `true`, server stores the file in its library dir and links it to a catalog record (creating a `to-read` record when needed). Responses include `X-FOIR-Saved`, `X-FOIR-Book-Id`, and `X-FOIR-Library-Filename`. Clients normally leave this `false` and save the response body themselves. |
| `exclude` | string, repeatable | no          | Candidate keys to skip — values of the `X-FOIR-Candidate` response header, percent-decoded. Repeat the param to skip several. Use this to fetch the *next* candidate ("try another") without re-downloading one the user already rejected. Excluded candidates do not count toward the per-source download cap. |

At least one of `title`, `code`, `isbn`, `id` must be non-empty.

`code` formats (detection is server-side; just pass the raw value):
ISBN-13, ISBN-10, 32/40-char hex hash id, numeric record id, or ASIN.

### Examples

```text
GET /api/fetch-epub?title=Pride%20and%20Prejudice&author=Jane%20Austen
GET /api/fetch-epub?title=Pride%20and%20Prejudice
GET /api/fetch-epub?code=9780141439518
GET /api/fetch-epub?isbn=978-0-14-143951-8
GET /api/fetch-epub?code=<32-char-hex-id>
```

## Success response — `200`

The response body **is the EPUB file itself** (not JSON).

| Header | Value |
|--------|-------|
| `Content-Type` | `application/epub+zip` |
| `Content-Disposition` | `attachment; filename="<Title> - <Author>.epub"` (sanitised) |
| `X-FOIR-Source` | Id of the source that supplied the file (opaque to the client) |
| `X-FOIR-Validated` | `epub-structure-ok` |
| `X-FOIR-Match-Score` | Match confidence, `0.000`–`1.000` |
| `X-FOIR-Epub-Title` | Title read from inside the EPUB (may be absent) |
| `X-FOIR-Candidate` | Percent-encoded opaque key identifying exactly this candidate. Pass it back percent-decoded as `exclude` to get the next candidate instead. |
| `X-FOIR-Source-Name` | Percent-encoded display name of the supplying source |
| `X-FOIR-Epub-Creator` | Percent-encoded author read from inside the EPUB (may be absent) |
| `X-FOIR-Option-Label` | Percent-encoded source label for this candidate (may be absent) |
| `X-FOIR-Option-Details` | Percent-encoded source-supplied description (e.g. year/size; may be absent) |
| `X-FOIR-Saved` | `1` when `save=true` and the file was kept, `0` if saving failed (may be absent) |
| `X-FOIR-Book-Id` | Catalog record the saved EPUB is linked to (when `X-FOIR-Saved: 1`) |
| `X-FOIR-Library-Filename` | Percent-encoded filename under the server's books directory |
| `X-FOIR-Save-Error` | Percent-encoded reason the local copy could not be saved |

Percent-encoded headers: apply `urllib.parse.unquote` (or `decodeURIComponent`) before display—and before sending a candidate key back as `exclude`.

Guarantees on a `200`:

- Bytes are a structurally valid EPUB (ZIP container, `mimetype` entry
  first/stored/correct, `META-INF/container.xml` → OPF present and parseable).
- Bytes matched the request: title/author fuzzy match (score ≥ 0.65) against
  metadata inside the file, or — for code-only requests — the code matched an
  identifier inside the file (`code_type`/`score` semantics are server-side;
  treat the score as informational).

Client action: save body bytes to a `.epub` path (use `Content-Disposition`
filename if you want the server's sanitised name).

## Error responses — JSON

All errors are `application/json`:
`{ "detail": string, "query": {...}, "tried": [ ... ] }`
(except the bare `400` validation errors noted below, which use
`{ "detail": string }` only). Inspect `tried[]` only for debugging/logging;
do not branch on its internal statuses beyond the HTTP code.

| Status | Meaning | Client action |
|--------|---------|---------------|
| `400` | Missing title/code; unknown `source`; pinned source cannot supply files | Fix the request. Do not retry unchanged. |
| `404` | No file found for this title/code | Show "not found". Optionally retry with a better title/author or a code. |
| `422` | Candidates were retrieved but rejected (invalid file or wrong-book metadata mismatch) | Treat like not-found for the user; maybe retry with more precise title/author/code. Do not expect a file. |
| `5xx` / network error / timeout | Server or upstream failure | Retry with backoff (safe: `GET` is idempotent). |

Example `404`/`422` body:

```json
{
  "detail": "No EPUB found for this title/code ...",
  "query": { "title": "Example", "author": "", "code": "", "code_type": "unknown" },
  "tried": [ { "source": "...", "status": "no_match" } ]
}
```

## Reference client (Python / httpx)

```python
import httpx
from pathlib import Path

def fetch_epub(title: str = "", author: str = "", code: str = "",
               base_url: str = "http://localhost:8000",
               timeout: float = 60.0) -> Path | None:
    params = {k: v for k, v in
              {"title": title, "author": author, "code": code}.items() if v}
    if not params:
        raise ValueError("pass title and/or code")

    r = httpx.get(f"{base_url}/api/fetch-epub", params=params, timeout=timeout)
    if r.status_code == 404 or r.status_code == 422:
        return None                      # not found / rejected: no file
    r.raise_for_status()                 # 400 etc.: caller bug, surface it

    assert r.headers["content-type"].startswith("application/epub+zip")
    filename = r.headers.get("content-disposition", "").split('filename="')[-1].strip('"') \
        or "book.epub"
    out = Path(filename)
    out.write_bytes(r.content)
    return out
```

Equivalent curl:

```bash
curl -fS -OJ --max-time 60 \
  "http://localhost:8000/api/fetch-epub?title=Pride%20and%20Prejudice&author=Jane%20Austen"
# -O saves with the server-provided filename; -f makes HTTP errors exit non-zero
```

## Optional: list-first flow

If your UI needs choices instead of a single best file, first call
`GET /api/sources/lookup?title=...&author=...&code=...` (returns JSON
options with `url`/`file_id`/`source_id`), let the user pick, then still
retrieve the file through `/api/fetch-epub` (optionally `?source=<id>`)
rather than fetching option URLs yourself — only `/api/fetch-epub`
guarantees validation + strict matching.

## Acceptance criteria for the integrating agent

1. Given title (+ author) or a code, saves a `.epub` whose bytes open as a
   valid EPUB in a reader/validator.
2. `404`/`422` produce a clean "not found" UX with no partial/corrupt file saved.
3. `400` is treated as a programming error (assert/log), never shown as "not found".
4. No direct calls to any upstream, no file-fetching logic in the client.
5. Works when the server is pointed at just `GET http://<host>:<port>/api/fetch-epub`.
