/**
 * Watch List & Monitored Series panel inside My Shelves (`#shelves/watchlist`).
 *
 * Tracks unreleased books she wants (auto-downloading EPUBs once they come out)
 * and monitored series (automatically watching and grabbing upcoming installments).
 */

import { Fragment } from "preact";
import { useMemo, useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  MonitoredSeries,
  WatchlistItem,
  WatchlistSearchHit,
} from "../api/types";
import BookCover, { cleanAuthorDisplay } from "./BookCover";
import { formatSeriesPos } from "../lib/format";
import { openBookDetail, refreshHeaderStats, showToast } from "../state/app";
import { books, loadShelves, seriesOverview } from "../state/shelves";
import {
  addToWatchlist,
  checkWatchlistNow,
  downloadedWatchItems,
  downloadWatchlistItemNow,
  monitoredSeries,
  monitorSeries,
  removeFromWatchlist,
  unmonitorSeries,
  updateMonitoredSeries,
  updateWatchlistItem,
  watchingItems,
  watchlistAutoDownloadConfigured,
  watchlistChecking,
  watchlistLastCheckedAt,
  watchlistLoading,
} from "../state/watchlist";

function formatTimestamp(raw: string | null | undefined): string {
  const s = (raw || "").trim();
  if (!s) return "";
  const dt = new Date(s);
  if (Number.isNaN(dt.getTime())) return "";
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/* ------------------------------------------------------------------ */
/* Inline Add Watched Book drawer                                       */
/* ------------------------------------------------------------------ */

function AddWatchBookDrawer({ onClose }: { onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [searching, setSearching] = useState(false);
  const [hasSearched, setHasSearched] = useState(false);
  const [results, setResults] = useState<WatchlistSearchHit[]>([]);
  const [searchError, setSearchError] = useState("");
  const [addingKey, setAddingKey] = useState("");
  const [addedKeys, setAddedKeys] = useState<ReadonlySet<string>>(new Set());

  const [manualTitle, setManualTitle] = useState("");
  const [manualAuthor, setManualAuthor] = useState("");
  const [manualReleaseDate, setManualReleaseDate] = useState("");
  const [manualSeriesName, setManualSeriesName] = useState("");
  const [manualSeriesPos, setManualSeriesPos] = useState("");
  const [manualNotes, setManualNotes] = useState("");
  const [manualAutoDl, setManualAutoDl] = useState(true);
  const [savingManual, setSavingManual] = useState(false);

  const runSearch = async (): Promise<void> => {
    const q = query.trim();
    if (!q || searching) return;
    setSearching(true);
    setHasSearched(true);
    setSearchError("");
    setResults([]);
    try {
      const hits = await apiClient.watchlist.search(q, 8);
      setResults(Array.isArray(hits) ? hits : []);
    } catch (err) {
      setSearchError(errorMessage(err, "Search failed. Try again in a moment."));
    } finally {
      setSearching(false);
    }
  };

  const watchHit = async (hit: WatchlistSearchHit): Promise<void> => {
    const key = `${hit.title}|${hit.author}|${hit.isbn}`;
    if (addingKey || addedKeys.has(key)) return;
    setAddingKey(key);
    try {
      const created = await addToWatchlist({
        title: hit.title,
        author: hit.author,
        isbn: hit.isbn,
        cover_url: hit.cover_url,
        release_date: hit.release_date,
        published_year: hit.published_year,
        series_name: hit.series_name,
        series_position: hit.series_position,
        series_id: hit.series_id,
        auto_download: true,
      });
      if (created) {
        setAddedKeys((prev) => new Set(prev).add(key));
      }
    } finally {
      setAddingKey("");
    }
  };

  const handleManualSubmit = async (event: Event): Promise<void> => {
    event.preventDefault();
    if (savingManual) return;
    const title = manualTitle.trim();
    if (!title) {
      showToast("Please enter a book title.", true);
      return;
    }
    setSavingManual(true);
    try {
      const posNum = manualSeriesPos.trim() ? Number(manualSeriesPos.trim()) : null;
      const yearMatch = manualReleaseDate.trim().match(/^(\d{4})/);
      const created = await addToWatchlist({
        title,
        author: manualAuthor.trim(),
        release_date: manualReleaseDate.trim(),
        published_year: yearMatch ? Number(yearMatch[1]) : null,
        series_name: manualSeriesName.trim(),
        series_position: posNum !== null && Number.isFinite(posNum) ? posNum : null,
        notes: manualNotes.trim(),
        auto_download: manualAutoDl,
      });
      if (created) {
        setManualTitle("");
        setManualAuthor("");
        setManualReleaseDate("");
        setManualSeriesName("");
        setManualSeriesPos("");
        setManualNotes("");
        onClose();
      }
    } finally {
      setSavingManual(false);
    }
  };

  return (
    <div class="card watchlist-drawer" id="watchlist-add-book-drawer">
      <div class="row-between nowrap" style={{ marginBottom: "0.65rem" }}>
        <div>
          <div class="eyebrow" style={{ marginBottom: "0.15rem" }}>
            Watch an Upcoming Book
          </div>
          <p class="small muted" style={{ margin: 0 }}>
            Search upcoming releases (Hardcover, Goodreads, Google Books) or enter one manually.
          </p>
        </div>
        <button
          type="button"
          class="icon-btn"
          aria-label="Close"
          onClick={onClose}
        >
          ×
        </button>
      </div>

      <div class="search-row">
        <input
          type="text"
          id="watchlist-search-input"
          placeholder="Search upcoming title, author, ISBN, or Goodreads link..."
          value={query}
          onInput={(event) => setQuery(event.currentTarget.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              void runSearch();
            }
          }}
        />
        <button
          type="button"
          class="btn btn-primary"
          id="watchlist-search-btn"
          disabled={searching}
          onClick={() => void runSearch()}
        >
          {searching ? "Searching…" : "Search"}
        </button>
      </div>

      {searching ? (
        <p class="small muted" style={{ marginTop: "0.65rem" }}>
          Searching catalogs for upcoming &amp; published titles…
        </p>
      ) : null}
      {!searching && searchError ? (
        <p class="small muted" style={{ marginTop: "0.65rem" }}>
          {searchError}
        </p>
      ) : null}
      {!searching && !searchError && hasSearched && results.length === 0 ? (
        <p class="small muted" style={{ marginTop: "0.65rem" }}>
          No catalog matches found — you can add it manually below!
        </p>
      ) : null}

      {!searching && results.length > 0 ? (
        <div class="catalog-results" style={{ marginTop: "0.75rem" }}>
          {results.map((hit, idx) => {
            const key = `${hit.title}|${hit.author}|${hit.isbn}`;
            const watched = hit.in_watchlist || addedKeys.has(key);
            const busy = addingKey === key;
            const posText = formatSeriesPos(hit.series_position);
            return (
              <div class="catalog-item" key={`${key}-${idx}`}>
                <div class="catalog-item-main">
                  <BookCover
                    title={hit.title}
                    author={hit.author}
                    coverUrl={hit.cover_url}
                    variant="shelf"
                    fallback="text"
                    alt={hit.title}
                    loading="lazy"
                  />
                  <div style={{ minWidth: 0, flex: 1 }}>
                    {hit.series_name ? (
                      <div class="watchlist-series-tag">
                        {hit.series_name}
                        {posText ? ` · ${posText}` : ""}
                      </div>
                    ) : null}
                    <strong>{hit.title}</strong>
                    <div class="small muted">
                      {cleanAuthorDisplay(hit.author) || "Unknown author"}
                      {hit.timing_label ? ` · ${hit.timing_label}` : ""}
                    </div>
                    {hit.description ? (
                      <p class="catalog-blurb">{hit.description}</p>
                    ) : null}
                  </div>
                </div>
                <div class="source-actions" style={{ flexShrink: 0 }}>
                  {hit.has_epub ? (
                    <span class="mini-pill">↓ EPUB Saved</span>
                  ) : (
                    <button
                      type="button"
                      class={watched ? "btn btn-secondary btn-sm" : "btn btn-primary btn-sm"}
                      disabled={watched || Boolean(addingKey)}
                      onClick={() => void watchHit(hit)}
                    >
                      {watched ? "✓ Watching" : busy ? "Adding…" : "◎ Watch"}
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      <details class="shelf-blurb" style={{ marginTop: "0.85rem" }}>
        <summary>Add an unreleased book manually</summary>
        <form
          class="stack"
          style={{ marginTop: "0.7rem" }}
          onSubmit={(e) => void handleManualSubmit(e)}
        >
          <div class="two-col">
            <label class="field-group">
              <span class="field-label">Title *</span>
              <input
                type="text"
                required
                placeholder="Upcoming book title"
                value={manualTitle}
                onInput={(e) => setManualTitle(e.currentTarget.value)}
              />
            </label>
            <label class="field-group">
              <span class="field-label">Author</span>
              <input
                type="text"
                placeholder="Author name"
                value={manualAuthor}
                onInput={(e) => setManualAuthor(e.currentTarget.value)}
              />
            </label>
          </div>
          <div class="two-col">
            <label class="field-group">
              <span class="field-label">Expected Release Date</span>
              <input
                type="date"
                value={manualReleaseDate}
                onInput={(e) => setManualReleaseDate(e.currentTarget.value)}
              />
            </label>
            <div class="two-col">
              <label class="field-group">
                <span class="field-label">Series (optional)</span>
                <input
                  type="text"
                  placeholder="Series name"
                  value={manualSeriesName}
                  onInput={(e) => setManualSeriesName(e.currentTarget.value)}
                />
              </label>
              <label class="field-group">
                <span class="field-label">Book #</span>
                <input
                  type="number"
                  min="0"
                  step="0.5"
                  placeholder="#"
                  value={manualSeriesPos}
                  onInput={(e) => setManualSeriesPos(e.currentTarget.value)}
                />
              </label>
            </div>
          </div>
          <label class="field-group">
            <span class="field-label">Notes</span>
            <input
              type="text"
              placeholder="e.g. Sequel I'm dying for, preorder hype..."
              value={manualNotes}
              onInput={(e) => setManualNotes(e.currentTarget.value)}
            />
          </label>
          <div class="row-between">
            <label class="watchlist-checkbox-label">
              <input
                type="checkbox"
                checked={manualAutoDl}
                onChange={(e) => setManualAutoDl(e.currentTarget.checked)}
              />
              <span>Auto-download EPUB when released</span>
            </label>
            <button
              type="submit"
              class="btn btn-primary btn-sm"
              disabled={savingManual}
            >
              {savingManual ? "Adding…" : "◎ Add to Watch List"}
            </button>
          </div>
        </form>
      </details>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Inline Monitor Series drawer                                         */
/* ------------------------------------------------------------------ */

function AddMonitorSeriesDrawer({ onClose }: { onClose: () => void }) {
  const [seriesName, setSeriesName] = useState("");
  const [author, setAuthor] = useState("");
  const [includeNovellas, setIncludeNovellas] = useState(false);
  const [busyKey, setBusyKey] = useState("");

  const monitoredKeys = useMemo(() => {
    const set = new Set<string>();
    for (const s of monitoredSeries.value) {
      set.add(s.series_name.toLowerCase());
      set.add(s.series_key.toLowerCase());
    }
    return set;
  }, [monitoredSeries.value]);

  const unmonitoredShelfSeries = useMemo(
    () =>
      seriesOverview.value.filter(
        (s) =>
          !s.is_monitored &&
          !monitoredKeys.has(s.series_name.toLowerCase()),
      ),
    [seriesOverview.value, monitoredKeys],
  );

  const handleQuickMonitor = async (
    name: string,
    seriesAuthor: string,
    seriesId: number | null,
    coverUrl: string,
  ): Promise<void> => {
    if (busyKey) return;
    setBusyKey(name);
    try {
      await monitorSeries({
        series_name: name,
        author: seriesAuthor,
        series_id: seriesId,
        cover_url: coverUrl,
        auto_download: true,
        include_novellas: includeNovellas,
      });
    } finally {
      setBusyKey("");
    }
  };

  const handleCustomSubmit = async (event: Event): Promise<void> => {
    event.preventDefault();
    const name = seriesName.trim();
    if (!name || busyKey) return;
    setBusyKey("__custom__");
    try {
      const res = await monitorSeries({
        series_name: name,
        author: author.trim(),
        auto_download: true,
        include_novellas: includeNovellas,
      });
      if (res) {
        setSeriesName("");
        setAuthor("");
        onClose();
      }
    } finally {
      setBusyKey("");
    }
  };

  return (
    <div class="card watchlist-drawer" id="watchlist-add-series-drawer">
      <div class="row-between nowrap" style={{ marginBottom: "0.65rem" }}>
        <div>
          <div class="eyebrow" style={{ marginBottom: "0.15rem" }}>
            Monitor a Series
          </div>
          <p class="small muted" style={{ margin: 0 }}>
            Monitored series automatically watch for upcoming books and download them once released.
          </p>
        </div>
        <button type="button" class="icon-btn" aria-label="Close" onClick={onClose}>
          ×
        </button>
      </div>

      {unmonitoredShelfSeries.length > 0 ? (
        <div style={{ marginBottom: "0.9rem" }}>
          <div class="field-label" style={{ marginBottom: "0.4rem" }}>
            Series on Your Shelves
          </div>
          <div class="watchlist-series-picker">
            {unmonitoredShelfSeries.slice(0, 18).map((s) => {
              const firstCover = s.books.find((b) => b.cover_url)?.cover_url || "";
              const busy = busyKey === s.series_name;
              return (
                <button
                  key={s.series_name}
                  type="button"
                  class="watchlist-series-pick-btn"
                  disabled={Boolean(busyKey)}
                  onClick={() =>
                    void handleQuickMonitor(
                      s.series_name,
                      s.author || "",
                      s.series_id ?? null,
                      firstCover,
                    )
                  }
                >
                  <span class="watchlist-series-pick-name">
                    {busy ? "Monitoring…" : `+ ${s.series_name}`}
                  </span>
                  {s.author ? (
                    <span class="watchlist-series-pick-author">
                      {cleanAuthorDisplay(s.author)}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}

      <form class="stack" onSubmit={(e) => void handleCustomSubmit(e)}>
        <div class="two-col">
          <label class="field-group">
            <span class="field-label">Or monitor any series by name</span>
            <input
              type="text"
              placeholder="e.g. The Empyrean, ACOTAR..."
              value={seriesName}
              onInput={(e) => setSeriesName(e.currentTarget.value)}
              required
            />
          </label>
          <label class="field-group">
            <span class="field-label">Author (optional)</span>
            <input
              type="text"
              placeholder="Helps match the exact series"
              value={author}
              onInput={(e) => setAuthor(e.currentTarget.value)}
            />
          </label>
        </div>
        <div class="row-between">
          <label class="watchlist-checkbox-label">
            <input
              type="checkbox"
              checked={includeNovellas}
              onChange={(e) => setIncludeNovellas(e.currentTarget.checked)}
            />
            <span>Also watch novellas (#0.5, #1.5)</span>
          </label>
          <button
            type="submit"
            class="btn btn-primary btn-sm"
            disabled={Boolean(busyKey) || !seriesName.trim()}
          >
            {busyKey === "__custom__" ? "Monitoring…" : "◎ Monitor Series"}
          </button>
        </div>
      </form>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Monitored Series Card                                                */
/* ------------------------------------------------------------------ */

function MonitoredSeriesCard({ series }: { series: MonitoredSeries }) {
  const [busy, setBusy] = useState(false);

  const toggleAutoDl = async (): Promise<void> => {
    if (busy) return;
    setBusy(true);
    try {
      await updateMonitoredSeries(series.id, {
        auto_download: !series.auto_download,
      });
    } finally {
      setBusy(false);
    }
  };

  const toggleNovellas = async (): Promise<void> => {
    if (busy) return;
    setBusy(true);
    try {
      await updateMonitoredSeries(series.id, {
        include_novellas: !series.include_novellas,
      });
    } finally {
      setBusy(false);
    }
  };

  const togglePaused = async (): Promise<void> => {
    if (busy) return;
    setBusy(true);
    try {
      await updateMonitoredSeries(series.id, { paused: !series.paused });
    } finally {
      setBusy(false);
    }
  };

  const handleRemove = async (): Promise<void> => {
    if (busy) return;
    if (
      typeof window !== "undefined" &&
      !window.confirm(`Stop monitoring "${series.series_name}"?`)
    ) {
      return;
    }
    setBusy(true);
    try {
      await unmonitorSeries(series.id);
    } finally {
      setBusy(false);
    }
  };

  const displayAuthor = cleanAuthorDisplay(series.author);

  return (
    <div
      class={series.paused ? "watchlist-series-card is-paused" : "watchlist-series-card"}
      data-monitored-series-id={series.id}
    >
      <div class="watchlist-series-card-main">
        <div class="watchlist-series-card-head">
          <div class="watchlist-series-card-title-wrap">
            <span
              class={
                series.paused
                  ? "watchlist-status-pill is-paused"
                  : "watchlist-status-pill is-monitoring"
              }
            >
              {series.paused ? "Paused" : "● Monitoring"}
            </span>
            <h4>{series.series_name}</h4>
            {displayAuthor ? (
              <span class="rec-author">{displayAuthor}</span>
            ) : null}
          </div>
          <button
            type="button"
            class="icon-btn"
            title="Stop monitoring series"
            aria-label={`Stop monitoring ${series.series_name}`}
            disabled={busy}
            onClick={() => void handleRemove()}
          >
            ×
          </button>
        </div>

        <div class="watchlist-series-card-meta">
          {series.tracked_count > 0 ? (
            <span class="mini-pill">
              {series.tracked_count} upcoming
            </span>
          ) : null}
          {series.downloaded_count > 0 ? (
            <span class="mini-pill">
              ✓ {series.downloaded_count} downloaded
            </span>
          ) : null}
          {series.last_check_note ? (
            <span class="small muted">{series.last_check_note}</span>
          ) : null}
        </div>
      </div>

      <div class="watchlist-series-card-controls">
        <button
          type="button"
          class={
            series.auto_download
              ? "watchlist-toggle-chip is-on"
              : "watchlist-toggle-chip"
          }
          disabled={busy}
          onClick={() => void toggleAutoDl()}
        >
          {series.auto_download ? "↓ Auto-DL: On" : "↓ Auto-DL: Off"}
        </button>
        <button
          type="button"
          class={
            series.include_novellas
              ? "watchlist-toggle-chip is-on"
              : "watchlist-toggle-chip"
          }
          disabled={busy}
          onClick={() => void toggleNovellas()}
        >
          {series.include_novellas ? "Novellas: On" : "Novellas: Off"}
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          disabled={busy}
          onClick={() => void togglePaused()}
        >
          {series.paused ? "Resume" : "Pause"}
        </button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Watched Book Card                                                    */
/* ------------------------------------------------------------------ */

function WatchlistBookCard({ item }: { item: WatchlistItem }) {
  const [tryingDownload, setTryingDownload] = useState(false);
  const [editing, setEditing] = useState(false);
  const [dateDraft, setDateDraft] = useState(item.release_date || "");
  const [notesDraft, setNotesDraft] = useState(item.notes || "");
  const [savingEdit, setSavingEdit] = useState(false);
  const [busy, setBusy] = useState(false);

  const isDownloaded = item.status === "downloaded";
  const isPaused = item.status === "paused";
  const posText = formatSeriesPos(item.series_position);
  const displayAuthor = cleanAuthorDisplay(item.author);

  const handleTryNow = async (): Promise<void> => {
    if (tryingDownload) return;
    setTryingDownload(true);
    try {
      const res = await downloadWatchlistItemNow(item.id);
      if (res?.downloaded) {
        void loadShelves();
      }
    } finally {
      setTryingDownload(false);
    }
  };

  const handleToggleAutoDl = async (): Promise<void> => {
    if (busy) return;
    setBusy(true);
    try {
      await updateWatchlistItem(item.id, { auto_download: !item.auto_download });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEdit = async (event: Event): Promise<void> => {
    event.preventDefault();
    if (savingEdit) return;
    setSavingEdit(true);
    try {
      const yearMatch = dateDraft.trim().match(/^(\d{4})/);
      const updated = await updateWatchlistItem(item.id, {
        release_date: dateDraft.trim(),
        published_year: yearMatch ? Number(yearMatch[1]) : item.published_year,
        notes: notesDraft.trim(),
      });
      if (updated) {
        setEditing(false);
        showToast("Watch List item updated.");
      }
    } finally {
      setSavingEdit(false);
    }
  };

  const handleRemove = async (): Promise<void> => {
    if (busy) return;
    setBusy(true);
    try {
      await removeFromWatchlist(item.id);
    } finally {
      setBusy(false);
    }
  };

  const handleOpenBook = async (): Promise<void> => {
    if (!item.book_id) return;
    const local = books.value.find((b) => b.id === item.book_id);
    if (local) {
      openBookDetail(local);
      return;
    }
    try {
      const all = await apiClient.books.list({ shelf: "all" });
      const found = all.find((b) => b.id === item.book_id);
      if (found) {
        openBookDetail(found);
      } else {
        showToast("Book moved or deleted from your shelves.", true);
      }
    } catch {
      showToast("Couldn't open book details.", true);
    }
  };

  const downloadedWhen = formatTimestamp(item.downloaded_at);

  return (
    <div
      class={`watchlist-book-card${isDownloaded ? " is-downloaded" : ""}${isPaused ? " is-paused" : ""}`}
      data-watchlist-id={item.id}
    >
      <div class="watchlist-book-main">
        <BookCover
          title={item.title}
          author={item.author}
          coverUrl={item.cover_url}
          variant="shelf"
          fallback="cloth"
          alt={item.title}
          loading="lazy"
        />

        <div class="watchlist-book-info">
          <div class="watchlist-book-head">
            <div style={{ minWidth: 0, flex: 1 }}>
              {item.series_name ? (
                <div class="watchlist-series-tag">
                  {item.series_name}
                  {posText ? ` · ${posText}` : ""}
                  {item.monitored_series_id ? " · Monitored" : ""}
                </div>
              ) : null}
              <h4 class="watchlist-book-title">{item.title}</h4>
              <div class="rec-author">{displayAuthor || "Unknown author"}</div>
            </div>
            <button
              type="button"
              class="icon-btn"
              title={isDownloaded ? "Clear from Watch List" : "Remove from Watch List"}
              aria-label={`Remove ${item.title} from Watch List`}
              disabled={busy}
              onClick={() => void handleRemove()}
            >
              ×
            </button>
          </div>

          <div class="watchlist-book-badges">
            {isDownloaded ? (
              <span class="watchlist-timing-pill is-downloaded">
                ✓ Auto-Downloaded
                {item.downloaded_source ? ` · ${item.downloaded_source}` : ""}
              </span>
            ) : (
              <span
                class={
                  item.is_released
                    ? "watchlist-timing-pill is-released"
                    : "watchlist-timing-pill is-upcoming"
                }
              >
                {item.timing_label || "Watching"}
              </span>
            )}
            {!isDownloaded ? (
              <button
                type="button"
                class={
                  item.auto_download
                    ? "watchlist-toggle-chip is-on"
                    : "watchlist-toggle-chip"
                }
                disabled={busy}
                title="Toggle automatic EPUB download when released"
                onClick={() => void handleToggleAutoDl()}
              >
                {item.auto_download ? "↓ Auto-DL" : "Auto-DL Off"}
              </button>
            ) : null}
          </div>

          {item.notes ? <p class="watchlist-book-notes">{item.notes}</p> : null}

          {isDownloaded && downloadedWhen ? (
            <div class="watchlist-check-note">Saved to your shelves · {downloadedWhen}</div>
          ) : item.last_check_note ? (
            <div class="watchlist-check-note">{item.last_check_note}</div>
          ) : null}
        </div>
      </div>

      {editing ? (
        <form
          class="watchlist-inline-edit"
          onSubmit={(e) => void handleSaveEdit(e)}
        >
          <div class="two-col">
            <label class="field-group">
              <span class="field-label">Expected Release Date</span>
              <input
                type="date"
                value={dateDraft}
                onInput={(e) => setDateDraft(e.currentTarget.value)}
              />
            </label>
            <label class="field-group">
              <span class="field-label">Notes</span>
              <input
                type="text"
                placeholder="Optional note"
                value={notesDraft}
                onInput={(e) => setNotesDraft(e.currentTarget.value)}
              />
            </label>
          </div>
          <div class="row-between" style={{ marginTop: "0.45rem" }}>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              onClick={() => setEditing(false)}
            >
              Cancel
            </button>
            <button
              type="submit"
              class="btn btn-primary btn-sm"
              disabled={savingEdit}
            >
              {savingEdit ? "Saving…" : "Save"}
            </button>
          </div>
        </form>
      ) : null}

      <div class="watchlist-book-actions">
        {isDownloaded ? (
          <Fragment>
            {item.book_id ? (
              <button
                type="button"
                class="btn btn-primary btn-sm"
                onClick={() => void handleOpenBook()}
              >
                Open Book
              </button>
            ) : null}
            {item.book_id ? (
              <a
                class="btn btn-secondary btn-sm"
                href={`/api/books/${encodeURIComponent(String(item.book_id))}/epub`}
                download
              >
                ↓ EPUB
              </a>
            ) : null}
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              disabled={busy}
              onClick={() => void handleRemove()}
            >
              Clear
            </button>
          </Fragment>
        ) : (
          <Fragment>
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              disabled={tryingDownload}
              title="Check EPUB sources right now and save if available"
              onClick={() => void handleTryNow()}
            >
              {tryingDownload ? "Checking sources…" : "↓ Try Download Now"}
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              onClick={() => {
                setDateDraft(item.release_date || "");
                setNotesDraft(item.notes || "");
                setEditing((open) => !open);
              }}
            >
              {editing ? "Close" : "✎ Edit"}
            </button>
          </Fragment>
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Main Panel                                                           */
/* ------------------------------------------------------------------ */

export function WatchlistPanel({ search = "" }: { search?: string }) {
  const [addBookOpen, setAddBookOpen] = useState(false);
  const [addSeriesOpen, setAddSeriesOpen] = useState(false);

  const loading = watchlistLoading.value;
  const checking = watchlistChecking.value;
  const lastChecked = formatTimestamp(watchlistLastCheckedAt.value);
  const autoDlConfigured = watchlistAutoDownloadConfigured.value;

  const q = search.trim().toLowerCase();

  const filteredWatching = useMemo(() => {
    if (!q) return watchingItems.value;
    return watchingItems.value.filter(
      (i) =>
        i.title.toLowerCase().includes(q) ||
        i.author.toLowerCase().includes(q) ||
        i.series_name.toLowerCase().includes(q) ||
        i.notes.toLowerCase().includes(q),
    );
  }, [watchingItems.value, q]);

  const filteredDownloaded = useMemo(() => {
    if (!q) return downloadedWatchItems.value;
    return downloadedWatchItems.value.filter(
      (i) =>
        i.title.toLowerCase().includes(q) ||
        i.author.toLowerCase().includes(q) ||
        i.series_name.toLowerCase().includes(q),
    );
  }, [downloadedWatchItems.value, q]);

  const filteredSeries = useMemo(() => {
    if (!q) return monitoredSeries.value;
    return monitoredSeries.value.filter(
      (s) =>
        s.series_name.toLowerCase().includes(q) ||
        s.author.toLowerCase().includes(q),
    );
  }, [monitoredSeries.value, q]);

  const isEmpty =
    !loading &&
    filteredWatching.length === 0 &&
    filteredDownloaded.length === 0 &&
    filteredSeries.length === 0;

  return (
    <div class="watchlist-panel" id="watchlist-panel">
      <div class="watchlist-hero card">
        <div class="watchlist-hero-copy">
          <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
            Auto-Download Watch List
          </div>
          <h3>Waiting on Upcoming Releases</h3>
          <p class="muted small" style={{ margin: "0.25rem 0 0" }}>
            Add books that aren't out yet or monitor a series — once a release drops,
            FOIR checks your sources automatically and saves the EPUB straight to your shelves.
          </p>
          <div class="watchlist-last-checked">
            {lastChecked
              ? `Last checked ${lastChecked} · auto-checks every 6h`
              : "Auto-checks every 6 hours · tap Check Now anytime"}
          </div>
        </div>

        <div class="watchlist-hero-actions">
          <button
            type="button"
            class="btn btn-primary btn-sm"
            id="watchlist-open-add-book-btn"
            onClick={() => {
              setAddSeriesOpen(false);
              setAddBookOpen((open) => !open);
            }}
          >
            {addBookOpen ? "× Close" : "+ Watch a Book"}
          </button>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            id="watchlist-open-add-series-btn"
            onClick={() => {
              setAddBookOpen(false);
              setAddSeriesOpen((open) => !open);
            }}
          >
            {addSeriesOpen ? "× Close" : "+ Monitor Series"}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            id="watchlist-check-now-btn"
            disabled={checking}
            onClick={() => {
              void checkWatchlistNow().then((res) => {
                if (res && res.downloaded > 0) {
                  void refreshHeaderStats();
                }
              });
            }}
          >
            {checking ? "Checking…" : "↻ Check Now"}
          </button>
        </div>
      </div>

      {!autoDlConfigured ? (
        <div class="banner banner-info" style={{ marginBottom: "1rem" }}>
          No downloadable EPUB source is configured yet. Your books &amp; series are still
          watched — configure a mirror, Z-Library CLI, or OPDS source in Admin to enable
          automatic EPUB downloads.
        </div>
      ) : null}

      {addBookOpen ? (
        <AddWatchBookDrawer onClose={() => setAddBookOpen(false)} />
      ) : null}

      {addSeriesOpen ? (
        <AddMonitorSeriesDrawer onClose={() => setAddSeriesOpen(false)} />
      ) : null}

      {isEmpty ? (
        <div class="card watchlist-empty">
          <p class="muted" style={{ margin: 0 }}>
            {q
              ? `No watched books or monitored series match "${search}".`
              : "Nothing on your Watch List yet. Tap + Watch a Book for an upcoming release, or toggle Monitor on any series on your shelves."}
          </p>
        </div>
      ) : null}

      {filteredSeries.length > 0 ? (
        <section class="watchlist-section">
          <div class="series-section-heading">
            <h3>Monitored Series</h3>
            <span class="small muted">
              {filteredSeries.length} series
            </span>
          </div>
          <div class="watchlist-series-grid">
            {filteredSeries.map((s) => (
              <MonitoredSeriesCard key={s.id} series={s} />
            ))}
          </div>
        </section>
      ) : null}

      {filteredWatching.length > 0 ? (
        <section class="watchlist-section">
          <div class="series-section-heading">
            <h3>Watched Books</h3>
            <span class="small muted">
              {filteredWatching.length}{" "}
              {filteredWatching.length === 1 ? "book" : "books"}
            </span>
          </div>
          <div class="watchlist-books-grid">
            {filteredWatching.map((item) => (
              <WatchlistBookCard key={item.id} item={item} />
            ))}
          </div>
        </section>
      ) : null}

      {filteredDownloaded.length > 0 ? (
        <section class="watchlist-section">
          <div class="series-section-heading">
            <h3>Auto-Downloaded</h3>
            <span class="small muted">
              {filteredDownloaded.length}{" "}
              {filteredDownloaded.length === 1 ? "book" : "books"}
            </span>
          </div>
          <div class="watchlist-books-grid">
            {filteredDownloaded.map((item) => (
              <WatchlistBookCard key={item.id} item={item} />
            ))}
          </div>
        </section>
      ) : null}
    </div>
  );
}

export default WatchlistPanel;
