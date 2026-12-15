/**
 * Anonymous Shared EPUB Library panel inside My Shelves (`#shelves/shared`).
 *
 * Lists DRM-free EPUBs already saved anywhere in FOIR so readers can add any
 * of them to their own shelves or send them straight to Kindle. Uploader
 * details are intentionally never shown.
 */

import { useEffect, useMemo, useState } from "preact/hooks";

import apiClient from "../api/client";
import type { SharedEpub } from "../api/types";
import BookCover, { cleanAuthorDisplay } from "./BookCover";
import {
  formatLibraryShelfBadge,
  formatSeriesPos,
} from "../lib/format";
import { openBookDetail, readerSettings, showToast } from "../state/app";
import { books } from "../state/shelves";
import {
  addSharedEpubToLibrary,
  loadSharedEpubs,
  sendSharedEpubToKindle,
  sharedEpubs,
  sharedEpubsError,
  sharedEpubsLoaded,
  sharedEpubsLoading,
} from "../state/shared";

type SharedFilter = "all" | "available" | "owned";

const SHARED_FILTERS: ReadonlyArray<{ value: SharedFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "available", label: "Available to add" },
  { value: "owned", label: "On my shelves" },
];

function formatFileSize(bytes: number | null | undefined): string {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 1024) return `${Math.round(n)} B`;
  const units = ["KB", "MB", "GB"];
  let value = n / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const rounded = value >= 10 ? value.toFixed(0) : value.toFixed(1);
  return `${rounded} ${units[index]}`;
}

function genreTropeChips(item: SharedEpub): string[] {
  const seen = new Set<string>();
  const chips: string[] = [];
  for (const raw of [...(item.genres || []), ...(item.tropes || [])]) {
    const value = String(raw || "").trim();
    if (!value) continue;
    const key = value.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    chips.push(value);
    if (chips.length >= 3) break;
  }
  return chips;
}

/* ------------------------------------------------------------------ */
/* Card                                                                 */
/* ------------------------------------------------------------------ */

function SharedLibraryCard({ item }: { item: SharedEpub }) {
  const [adding, setAdding] = useState(false);
  const [sending, setSending] = useState(false);
  const [opening, setOpening] = useState(false);

  const displayAuthor = cleanAuthorDisplay(item.author);
  const posText = formatSeriesPos(item.series_position);
  const seriesLabel = item.series_name
    ? `${item.series_name}${posText ? ` · ${posText}` : ""}`
    : posText
      ? `Series ${posText}`
      : "";
  const sizeText = formatFileSize(item.size_bytes);
  const metaBits = [
    item.published_year ? String(item.published_year) : "",
    item.page_count ? `${item.page_count.toLocaleString()} pp` : "",
    sizeText,
  ]
    .filter(Boolean)
    .join(" · ");
  const chips = useMemo(() => genreTropeChips(item), [item]);
  const shelfBadgeHtml = formatLibraryShelfBadge(item.my_shelf);

  const kindleConfigured =
    !readerSettings.value || readerSettings.value.kindle_configured;

  const handleAdd = async (): Promise<void> => {
    if (adding) return;
    setAdding(true);
    try {
      await addSharedEpubToLibrary(item.id, "to-read");
    } finally {
      setAdding(false);
    }
  };

  const handleSendKindle = async (): Promise<void> => {
    if (sending || !kindleConfigured) return;
    setSending(true);
    try {
      await sendSharedEpubToKindle(item.id, item.title);
    } finally {
      setSending(false);
    }
  };

  const handleOpenBook = async (): Promise<void> => {
    if (!item.my_book_id || opening) return;
    const local = books.value.find((book) => book.id === item.my_book_id);
    if (local) {
      openBookDetail(local);
      return;
    }
    setOpening(true);
    try {
      const all = await apiClient.books.list({ shelf: "all" });
      const found = all.find((book) => book.id === item.my_book_id);
      if (found) {
        openBookDetail(found);
      } else {
        showToast("Book moved or deleted from your shelves.", true);
      }
    } catch {
      showToast("Couldn't open book details.", true);
    } finally {
      setOpening(false);
    }
  };

  return (
    <div
      class={
        item.in_my_library
          ? "shared-library-card is-owned"
          : "shared-library-card"
      }
      data-shared-id={item.id}
    >
      <div class="shared-library-card-main">
        <BookCover
          title={item.title}
          author={item.author}
          coverUrl={item.cover_url}
          variant="shelf"
          fallback="cloth"
          alt={item.title}
          loading="lazy"
        />

        <div class="shared-library-card-info">
          {seriesLabel ? (
            <div class="shared-library-series-tag">{seriesLabel}</div>
          ) : null}
          <h4 class="shared-library-title">{item.title}</h4>
          <div class="shared-library-author">
            {displayAuthor || "Unknown author"}
          </div>
          {metaBits ? (
            <div class="shared-library-meta">{metaBits}</div>
          ) : null}
          {chips.length ? (
            <div class="shared-library-chips">
              {chips.map((chip) => (
                <span key={chip} class="shared-library-chip">
                  {chip}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </div>

      {item.in_my_library ? (
        <div class="shared-library-status-row">
          {shelfBadgeHtml ? (
            <span
              class="shared-library-owned-badge"
              dangerouslySetInnerHTML={{ __html: shelfBadgeHtml }}
            />
          ) : (
            <span class="shared-library-owned-badge">✓ In your library</span>
          )}
        </div>
      ) : null}

      <div class="shared-library-actions">
        {item.in_my_library ? (
          item.my_book_id ? (
            <button
              type="button"
              class="btn btn-primary btn-sm"
              disabled={opening}
              onClick={() => void handleOpenBook()}
            >
              {opening ? "Opening…" : "Open Book"}
            </button>
          ) : null
        ) : (
          <button
            type="button"
            class="btn btn-primary btn-sm shared-library-add-btn"
            disabled={adding}
            onClick={() => void handleAdd()}
          >
            {adding ? "Adding…" : "+ Add to TBR"}
          </button>
        )}

        <button
          type="button"
          class="btn btn-secondary btn-sm shared-library-kindle-btn"
          disabled={sending || !kindleConfigured}
          title={
            kindleConfigured
              ? "Send this EPUB straight to your Kindle"
              : "Set your Kindle email in Preferences to send EPUBs"
          }
          onClick={() => void handleSendKindle()}
        >
          {sending ? "Sending…" : "Send to Kindle"}
        </button>

        <a
          class="btn btn-secondary btn-sm shared-library-download-btn"
          href={apiClient.sharedEpubs.downloadUrl(item.id)}
          download={item.filename}
          title={
            item.filename
              ? `Download EPUB: ${item.filename}`
              : "Download this EPUB"
          }
        >
          Download
        </a>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Main Panel                                                           */
/* ------------------------------------------------------------------ */

export function SharedLibraryPanel({ search = "" }: { search?: string }) {
  const [filter, setFilter] = useState<SharedFilter>("all");

  const items = sharedEpubs.value;
  const loading = sharedEpubsLoading.value;
  const loaded = sharedEpubsLoaded.value;
  const error = sharedEpubsError.value;
  const q = search.trim().toLowerCase();

  useEffect(() => {
    if (!sharedEpubsLoaded.value && !sharedEpubsLoading.value) {
      void loadSharedEpubs();
    }
  }, []);

  const filtered = useMemo(() => {
    return items.filter((item) => {
      if (filter === "available" && item.in_my_library) return false;
      if (filter === "owned" && !item.in_my_library) return false;
      if (!q) return true;
      return [item.title, item.author, item.series_name, item.filename].some(
        (value) => String(value || "").toLowerCase().includes(q),
      );
    });
  }, [items, filter, q]);

  const emptyText = !items.length
    ? "No shared EPUBs yet — whenever someone saves a DRM-free EPUB in FOIR, it appears here anonymously for everyone."
    : q
      ? `No shared EPUBs match "${search.trim()}"${
          filter === "available"
            ? " in available to add"
            : filter === "owned"
              ? " on your shelves"
              : ""
        }.`
      : filter === "available"
        ? "Every shared EPUB is already on your shelves!"
        : "No shared EPUBs are on your shelves yet.";

  return (
    <div class="shared-library-panel" id="shared-library-panel">
      <div class="shared-library-hero card">
        <div class="shared-library-hero-copy">
          <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
            Anonymous EPUB Shelf
          </div>
          <h3>Shared Library</h3>
          <p class="muted small" style={{ margin: "0.25rem 0 0" }}>
            DRM-free EPUBs already saved in FOIR — add any to your own shelves
            or send straight to your Kindle without cluttering anyone else's
            library.
          </p>
        </div>
      </div>

      <div class="shared-library-toolbar">
        <div class="shared-library-filters" role="group" aria-label="Filter shared library">
          {SHARED_FILTERS.map((option) => (
            <button
              key={option.value}
              type="button"
              class={
                filter === option.value
                  ? "shared-library-filter-pill active"
                  : "shared-library-filter-pill"
              }
              aria-pressed={filter === option.value ? "true" : "false"}
              onClick={() => setFilter(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
        <button
          type="button"
          class="btn btn-ghost btn-sm shared-library-refresh-btn"
          disabled={loading}
          onClick={() => void loadSharedEpubs()}
        >
          {loading ? "Refreshing…" : "↻ Refresh"}
        </button>
      </div>

      {error && !loading ? (
        <div class="banner banner-error shared-library-error">{error}</div>
      ) : null}

      {!loaded && loading ? (
        <div class="card shared-library-empty">
          <p class="muted" style={{ margin: 0 }}>
            Loading the Shared Library…
          </p>
        </div>
      ) : null}

      {!loaded && !loading && error ? (
        <div class="card shared-library-empty">
          <p class="muted" style={{ margin: 0 }}>
            Couldn't load the Shared Library. Tap Refresh to try again.
          </p>
        </div>
      ) : null}

      {loaded && filtered.length === 0 ? (
        <div class="card shared-library-empty">
          <p class="muted" style={{ margin: 0 }}>
            {emptyText}
          </p>
        </div>
      ) : null}

      {filtered.length > 0 ? (
        <div class="shared-library-grid">
          {filtered.map((item) => (
            <SharedLibraryCard key={item.id} item={item} />
          ))}
        </div>
      ) : null}
    </div>
  );
}

export default SharedLibraryPanel;
