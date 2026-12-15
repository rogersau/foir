/**
 * Watch List & Monitored Series state.
 *
 * Tracks unreleased books awaiting auto-download and monitored series whose
 * future installments are automatically added and downloaded upon release.
 */

import { computed, signal } from "@preact/signals";

import apiClient from "../api/client";
import type {
  MonitoredSeries,
  MonitoredSeriesCreate,
  MonitoredSeriesUpdate,
  WatchlistAddSeriesResponse,
  WatchlistCheckResponse,
  WatchlistDownloadNowResponse,
  WatchlistItem,
  WatchlistItemCreate,
  WatchlistItemUpdate,
  WatchlistOverview,
} from "../api/types";
import { normTitleKey } from "../lib/format";
import { refreshHeaderStats, showToast, TOAST_UNDO_DURATION_MS } from "./app";

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function canonicalSeriesKey(name: string | null | undefined): string {
  return String(name || "")
    .trim()
    .toLowerCase()
    .replace(/^the\s+/, "")
    .replace(
      /\b(?:series|trilogy|duology|quartet|saga|chronicles|novels|books|cycle)\s*$/i,
      "",
    )
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/* ------------------------------------------------------------------ */
/* Signals                                                              */
/* ------------------------------------------------------------------ */

export const watchlistItems = signal<WatchlistItem[]>([]);
export const monitoredSeries = signal<MonitoredSeries[]>([]);
export const watchlistLastCheckedAt = signal<string>("");
export const watchlistAutoDownloadConfigured = signal<boolean>(true);
export const watchlistLoading = signal<boolean>(false);
export const watchlistChecking = signal<boolean>(false);
export const watchlistLoaded = signal<boolean>(false);

export const watchingItems = computed<WatchlistItem[]>(() =>
  watchlistItems.value.filter(
    (item) => item.status === "watching" || item.status === "paused",
  ),
);

export const downloadedWatchItems = computed<WatchlistItem[]>(() =>
  watchlistItems.value.filter((item) => item.status === "downloaded"),
);

/**
 * Badge count shown on the "Watch List" shelf pill:
 * all actively watched/paused books plus any monitored series that have no
 * announced upcoming books yet (so monitoring a series always reflects > 0).
 */
export const watchlistPillCount = computed<number | null>(() => {
  if (!watchlistLoaded.value) return null;
  const activeBooks = watchingItems.value.length;
  const emptyMonitored = monitoredSeries.value.filter(
    (s) => !s.paused && s.tracked_count === 0,
  ).length;
  return activeBooks + emptyMonitored;
});

function applyOverview(overview: WatchlistOverview): void {
  watchlistItems.value = Array.isArray(overview.items) ? overview.items : [];
  monitoredSeries.value = Array.isArray(overview.monitored_series)
    ? overview.monitored_series
    : [];
  watchlistLastCheckedAt.value = overview.last_checked_at || "";
  watchlistAutoDownloadConfigured.value = Boolean(overview.auto_download_configured);
  watchlistLoaded.value = true;
}

/* ------------------------------------------------------------------ */
/* Lookup helpers                                                       */
/* ------------------------------------------------------------------ */

export function findWatchedItem(
  title: string,
  author = "",
): WatchlistItem | undefined {
  const targetTitle = normTitleKey(title);
  if (!targetTitle) return undefined;
  const targetAuthor = normTitleKey(author);
  return watchlistItems.value.find((item) => {
    if (item.status === "dismissed") return false;
    if (normTitleKey(item.title) !== targetTitle) return false;
    if (!targetAuthor || !item.author) return true;
    const itemAuthor = normTitleKey(item.author);
    return itemAuthor === targetAuthor || itemAuthor.includes(targetAuthor) || targetAuthor.includes(itemAuthor);
  });
}

export function findMonitoredSeries(
  seriesName: string,
  seriesId?: number | null,
): MonitoredSeries | undefined {
  if (seriesId !== null && seriesId !== undefined) {
    const byId = monitoredSeries.value.find((s) => s.series_id === seriesId);
    if (byId) return byId;
  }
  const key = canonicalSeriesKey(seriesName);
  if (!key) return undefined;
  return monitoredSeries.value.find(
    (s) => s.series_key === key || canonicalSeriesKey(s.series_name) === key,
  );
}

/* ------------------------------------------------------------------ */
/* Actions                                                              */
/* ------------------------------------------------------------------ */

export async function loadWatchlist(): Promise<WatchlistOverview | null> {
  watchlistLoading.value = true;
  try {
    const overview = await apiClient.watchlist.get();
    applyOverview(overview);
    return overview;
  } catch {
    return null;
  } finally {
    watchlistLoading.value = false;
  }
}

export async function addToWatchlist(
  payload: WatchlistItemCreate,
): Promise<WatchlistItem | null> {
  try {
    const item = await apiClient.watchlist.addItem(payload);
    await loadWatchlist();
    if (item.status === "downloaded") {
      showToast(`"${item.title}" already has a saved EPUB in your library.`);
    } else {
      showToast(`Added "${item.title}" to your Watch List — will auto-download when out!`);
    }
    return item;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't add that book to your Watch List."), true);
    return null;
  }
}

export async function updateWatchlistItem(
  itemId: number,
  patch: WatchlistItemUpdate,
): Promise<WatchlistItem | null> {
  try {
    const updated = await apiClient.watchlist.updateItem(itemId, patch);
    watchlistItems.value = watchlistItems.value.map((item) =>
      item.id === itemId ? updated : item,
    );
    return updated;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't update that watched book."), true);
    return null;
  }
}

async function restoreWatchlistItem(
  snapshot: WatchlistItem,
): Promise<WatchlistItem | null> {
  try {
    let restored = await apiClient.watchlist.addItem({
      title: snapshot.title,
      author: snapshot.author || "",
      isbn: snapshot.isbn || "",
      cover_url: snapshot.cover_url || "",
      release_date: snapshot.release_date || "",
      published_year: snapshot.published_year ?? null,
      series_name: snapshot.series_name || "",
      series_position: snapshot.series_position ?? null,
      series_id: snapshot.series_id ?? null,
      notes: snapshot.notes || "",
      auto_download: snapshot.auto_download,
    });
    if (snapshot.status === "paused" && restored.status !== "paused") {
      restored = await apiClient.watchlist.updateItem(restored.id, {
        status: "paused",
      });
    }
    await loadWatchlist();
    showToast(`Restored "${restored.title}" to your Watch List.`);
    return restored;
  } catch (err) {
    showToast(
      errorMessage(err, `Couldn't restore "${snapshot.title}" to your Watch List.`),
      true,
    );
    return null;
  }
}

export async function removeFromWatchlist(itemId: number): Promise<boolean> {
  const snapshot = watchlistItems.value.find((item) => item.id === itemId);
  try {
    await apiClient.watchlist.removeItem(itemId);
    watchlistItems.value = watchlistItems.value.filter((item) => item.id !== itemId);
    void loadWatchlist();
    if (snapshot) {
      showToast(`Removed "${snapshot.title}" from Watch List.`, false, {
        durationMs: TOAST_UNDO_DURATION_MS,
        action: {
          label: "Undo",
          onClick: async () => {
            await restoreWatchlistItem(snapshot);
          },
        },
      });
    } else {
      showToast("Removed from Watch List.");
    }
    return true;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't remove that book from Watch List."), true);
    return false;
  }
}

export async function downloadWatchlistItemNow(
  itemId: number,
): Promise<WatchlistDownloadNowResponse | null> {
  try {
    const res = await apiClient.watchlist.downloadNow(itemId);
    if (res.item) {
      watchlistItems.value = watchlistItems.value.map((item) =>
        item.id === itemId ? res.item : item,
      );
    }
    if (res.downloaded) {
      showToast(
        res.already_owned
          ? `"${res.item.title}" is already in your library with an EPUB!`
          : `Downloaded "${res.item.title}" to your library!`,
      );
      void refreshHeaderStats();
      void loadWatchlist();
    } else {
      showToast(res.detail || "Not available on EPUB sources yet — will keep checking.");
    }
    return res;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't check sources for that book."), true);
    return null;
  }
}

export async function monitorSeries(
  payload: MonitoredSeriesCreate,
): Promise<WatchlistAddSeriesResponse | null> {
  try {
    const res = await apiClient.watchlist.addSeries(payload);
    if (res.overview) {
      applyOverview(res.overview);
    } else {
      await loadWatchlist();
    }
    const extra =
      res.added_books > 0
        ? ` Found ${res.added_books} upcoming book${res.added_books === 1 ? "" : "s"} to watch.`
        : " Watching for future releases.";
    showToast(`Monitoring "${res.series.series_name}".${extra}`);
    return res;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't monitor that series."), true);
    return null;
  }
}

export async function updateMonitoredSeries(
  seriesRowId: number,
  patch: MonitoredSeriesUpdate,
): Promise<MonitoredSeries | null> {
  try {
    const updated = await apiClient.watchlist.updateSeries(seriesRowId, patch);
    monitoredSeries.value = monitoredSeries.value.map((s) =>
      s.id === seriesRowId ? updated : s,
    );
    if (patch.auto_download !== undefined) {
      void loadWatchlist();
    }
    return updated;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't update monitored series."), true);
    return null;
  }
}

export async function unmonitorSeries(seriesRowId: number): Promise<boolean> {
  try {
    await apiClient.watchlist.removeSeries(seriesRowId);
    await loadWatchlist();
    showToast("Stopped monitoring series.");
    return true;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't stop monitoring that series."), true);
    return false;
  }
}

export async function checkWatchlistNow(): Promise<WatchlistCheckResponse | null> {
  if (watchlistChecking.value) return null;
  watchlistChecking.value = true;
  try {
    const res = await apiClient.watchlist.checkNow();
    if (res.overview) {
      applyOverview(res.overview);
    }
    if (res.downloaded > 0) {
      showToast(
        `Auto-downloaded ${res.downloaded} book${res.downloaded === 1 ? "" : "s"}: ${res.downloaded_titles.slice(0, 2).join(", ")}!`,
      );
      void refreshHeaderStats();
    } else if (res.new_series_books > 0) {
      showToast(
        `Found ${res.new_series_books} new upcoming book${res.new_series_books === 1 ? "" : "s"} in your monitored series!`,
      );
    } else {
      showToast("Watch List checked — all caught up!");
    }
    return res;
  } catch (err) {
    showToast(errorMessage(err, "Watch List check failed."), true);
    return null;
  } finally {
    watchlistChecking.value = false;
  }
}
