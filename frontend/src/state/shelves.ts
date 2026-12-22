/**
 * Shelves state: the library list, shelf/sort/format/tag filters, the
 * currently-reading strip, and series grouping + catalog lookups.
 *
 * `loadShelves()` issues exactly the four requests the legacy app did
 * (`/api/books`, `/api/series`, currently-reading books, custom tags) and keeps
 * the signals in sync; components render from the signals.
 */

import { computed, signal } from "@preact/signals";

import apiClient from "../api/client";
import type {
  Book,
  BookCreate,
  BookTagCount,
  SeriesCatalogResponse,
  SeriesMissingBook,
  SeriesNextBook,
  SeriesOverviewItem,
  ValidShelf,
} from "../api/types";
import {
  ACTIVE_SHELF_STORAGE_KEY,
  GROUP_SERIES_STORAGE_KEY,
  VALID_SHELVES,
} from "../lib/constants";
import { formatRouteHash, getInitialRoute } from "../lib/format";
import {
  activeTab,
  latestProfile,
  refreshHeaderStats,
  showToast,
  syncLastAppliedHash,
} from "./app";
import { loadTropeCounts } from "./discover";
import {
  loadSharedEpubs,
  sharedEpubPillCount,
  sharedEpubsLoaded,
} from "./shared";
import { loadWatchlist, watchlistPillCount } from "./watchlist";
import {
  activeBuddyReadsCount,
  buddyLoaded,
  loadBuddyAndOverlaps,
} from "./buddy";

export type ShelfName = ValidShelf;

/* ------------------------------------------------------------------ */
/* Initial values                                                       */
/* ------------------------------------------------------------------ */

function readStoredShelf(): ShelfName {
  try {
    const saved = localStorage.getItem(ACTIVE_SHELF_STORAGE_KEY);
    if (saved && VALID_SHELVES.has(saved as ValidShelf)) return saved as ShelfName;
  } catch {
    // ignore storage errors
  }
  return "all";
}

function initialShelf(): ShelfName {
  const route = getInitialRoute();
  if (route.tab !== "shelves") return readStoredShelf();
  return VALID_SHELVES.has(route.shelf as ValidShelf)
    ? (route.shelf as ShelfName)
    : "all";
}

function readGroupBySeries(): boolean {
  try {
    return localStorage.getItem(GROUP_SERIES_STORAGE_KEY) !== "false";
  } catch {
    return true;
  }
}

function errorMessage(err: unknown, fallback = "Couldn't load your shelves."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/* ------------------------------------------------------------------ */
/* Signals                                                              */
/* ------------------------------------------------------------------ */

export const books = signal<Book[]>([]);
export const booksLoading = signal<boolean>(false);

export const currentShelf = signal<ShelfName>(initialShelf());
export const currentSort = signal<string>("recent");
export const currentFormat = signal<string>("");
export const currentTag = signal<string>("");
/** Shelf search box text. `loadShelves()` reads this. */
export const searchQuery = signal<string>("");

/** Plain tag names (`customTags` contract); counts live in `tagCounts`. */
export const customTags = signal<string[]>([]);
export const tagCounts = signal<BookTagCount[]>([]);

export const currentlyReadingBooks = signal<Book[]>([]);
export const currentlyReadingLoading = signal<boolean>(false);

export const groupBySeries = signal<boolean>(readGroupBySeries());
export const expandedSeries = signal<Set<string>>(new Set());

export const seriesOverview = signal<SeriesOverviewItem[]>([]);
export const seriesCatalogCache = signal<Record<string, SeriesCatalogResponse>>({});
export const seriesCatalogLoading = signal<Record<string, boolean>>({});

export type ShelfCounts = Record<ValidShelf, number | null>;

/** Exact counts collected from unfiltered shelf fetches and local mutations. */
export const shelfCounts = signal<Partial<Record<ValidShelf, number>>>({});

/**
 * Live shelf counts for the filter pill bar, falling back to the shared taste
 * profile stats before an unfiltered full-library fetch has completed.
 */
export const effectiveShelfCounts = computed<ShelfCounts>(() => {
  const local = shelfCounts.value;
  const stats = latestProfile.value?.stats;
  return {
    all: local.all ?? (stats ? Number(stats.total_books) : null),
    "to-read": local["to-read"] ?? (stats ? Number(stats.to_read) : null),
    read: local.read ?? (stats ? Number(stats.read) : null),
    "currently-reading":
      local["currently-reading"] ?? (stats ? Number(stats.currently_reading) : null),
    dnf: local.dnf ?? (stats ? Number(stats.dnf_or_dismissed) : null),
    downloaded: local.downloaded ?? null,
    shared: sharedEpubPillCount.value,
    watchlist: watchlistPillCount.value,
    buddy: activeBuddyReadsCount.value,
  };
});

function countBooksByShelf(allBooks: readonly Book[]): Record<ValidShelf, number> {
  const counts: Record<ValidShelf, number> = {
    all: allBooks.length,
    "to-read": 0,
    read: 0,
    "currently-reading": 0,
    dnf: 0,
    downloaded: 0,
    shared: sharedEpubPillCount.value ?? 0,
    watchlist: watchlistPillCount.value ?? 0,
    buddy: activeBuddyReadsCount.value ?? 0,
  };
  for (const book of allBooks) {
    if (book.shelf === "to-read") counts["to-read"] += 1;
    else if (book.shelf === "read") counts.read += 1;
    else if (book.shelf === "currently-reading") counts["currently-reading"] += 1;
    else if (book.shelf === "dnf") counts.dnf += 1;
    if (book.has_epub) counts.downloaded += 1;
  }
  return counts;
}

function isTrackedShelfBucket(
  shelf: string | null | undefined,
): shelf is "to-read" | "read" | "currently-reading" | "dnf" {
  return (
    shelf === "to-read" ||
    shelf === "read" ||
    shelf === "currently-reading" ||
    shelf === "dnf"
  );
}

let shelfCountsSyncInFlight: Promise<void> | null = null;

function syncAllShelfCounts(): Promise<void> {
  if (shelfCountsSyncInFlight) return shelfCountsSyncInFlight;
  shelfCountsSyncInFlight = apiClient.books
    .list({ shelf: "all", sort: "recent" })
    .then((allBooks) => {
      if (Array.isArray(allBooks)) {
        shelfCounts.value = countBooksByShelf(allBooks);
      }
    })
    .catch(() => {
      // Keep fallback profile counts if the background sync fails.
    })
    .finally(() => {
      shelfCountsSyncInFlight = null;
    });
  return shelfCountsSyncInFlight;
}

/* ------------------------------------------------------------------ */
/* Shelf navigation & filters                                           */
/* ------------------------------------------------------------------ */

export interface SetActiveShelfOptions {
  /** Replace `#shelves/<shelf>` when currently on the shelves tab. */
  updateUrl?: boolean;
  /** Reload the shelf data (default true). */
  reload?: boolean;
}

export function setActiveShelf(
  shelf: string,
  opts: SetActiveShelfOptions = {},
): void {
  const { updateUrl = true, reload = true } = opts;
  const normalized: ShelfName = VALID_SHELVES.has(shelf as ValidShelf)
    ? (shelf as ShelfName)
    : "all";

  currentShelf.value = normalized;

  try {
    localStorage.setItem(ACTIVE_SHELF_STORAGE_KEY, normalized);
  } catch {
    // ignore storage errors
  }

  if (updateUrl && activeTab.value === "shelves" && typeof window !== "undefined") {
    const nextHash = formatRouteHash("shelves", normalized);
    if (window.location.hash !== nextHash) {
      window.history.replaceState(null, "", nextHash);
    }
    syncLastAppliedHash(window.location.hash);
  }

  if (reload) void loadShelves();
}

/**
 * Sort change mirrors the legacy behaviour: choosing anything other than
 * "recent" turns series grouping off so the flat grid shows the exact order.
 */
export function setShelfSort(sort: string): void {
  currentSort.value = sort;
  if (sort !== "recent" && groupBySeries.value) {
    groupBySeries.value = false;
  }
  void loadShelves();
}

export function setShelfFormat(format: string): void {
  currentFormat.value = format;
  void loadShelves();
}

export function setShelfTag(tag: string): void {
  currentTag.value = tag;
  void loadShelves();
}

/** Toggle a tag pill, case-insensitively (same tag tapped again clears it). */
export function toggleShelfTag(tag: string): boolean {
  const isActive =
    Boolean(currentTag.value) &&
    currentTag.value.toLowerCase() === tag.toLowerCase();
  currentTag.value = isActive ? "" : tag;
  void loadShelves();
  return !isActive;
}

export function setSearchQuery(
  query: string,
  opts: { reload?: boolean } = {},
): void {
  searchQuery.value = query;
  if (opts.reload) void loadShelves();
}

/* ------------------------------------------------------------------ */
/* Loading                                                              */
/* ------------------------------------------------------------------ */

/**
 * Fetch the current shelf page plus series overview, currently-reading strip,
 * and tag list. Trope counts refresh alongside it (legacy side effect).
 */
export async function loadShelves(): Promise<Book[]> {
  const search = searchQuery.value.trim();
  booksLoading.value = true;

  // Lazily prime the Shared Library & Buddy Reads pill counts whenever shelves load.
  if (currentShelf.value !== "shared" && !sharedEpubsLoaded.value) {
    void loadSharedEpubs({ quiet: true });
  }
  if (currentShelf.value !== "buddy" && !buddyLoaded.value) {
    void loadBuddyAndOverlaps({ quiet: true });
  }

  if (currentShelf.value === "buddy") {
    try {
      await Promise.all([
        loadBuddyAndOverlaps(),
        apiClient.books
          .list({ shelf: "currently-reading", sort: "recent" })
          .then((reading) => {
            if (Array.isArray(reading)) currentlyReadingBooks.value = reading;
          })
          .catch(() => {}),
      ]);
      if (shelfCounts.value.downloaded === undefined) {
        void syncAllShelfCounts();
      }
      return books.value;
    } finally {
      booksLoading.value = false;
    }
  }

  if (currentShelf.value === "shared") {
    try {
      await Promise.all([
        loadSharedEpubs(),
        apiClient.series
          .list("all")
          .then((ov) => {
            if (Array.isArray(ov)) seriesOverview.value = ov;
          })
          .catch(() => {}),
        apiClient.books
          .list({ shelf: "currently-reading", sort: "recent" })
          .then((reading) => {
            if (Array.isArray(reading)) currentlyReadingBooks.value = reading;
          })
          .catch(() => {}),
      ]);
      if (shelfCounts.value.downloaded === undefined) {
        void syncAllShelfCounts();
      }
      return books.value;
    } finally {
      booksLoading.value = false;
    }
  }

  if (currentShelf.value === "watchlist") {
    try {
      await Promise.all([
        loadWatchlist(),
        apiClient.series
          .list("all")
          .then((ov) => {
            if (Array.isArray(ov)) seriesOverview.value = ov;
          })
          .catch(() => {}),
        apiClient.books
          .list({ shelf: "currently-reading", sort: "recent" })
          .then((reading) => {
            if (Array.isArray(reading)) currentlyReadingBooks.value = reading;
          })
          .catch(() => {}),
      ]);
      if (shelfCounts.value.downloaded === undefined) {
        void syncAllShelfCounts();
      }
      return books.value;
    } finally {
      booksLoading.value = false;
    }
  }

  try {
    const [shelfBooks, overview, reading, tags] = await Promise.all([
      apiClient.books.list({
        shelf: currentShelf.value,
        sort: currentSort.value || "recent",
        search,
        book_format: currentFormat.value,
        tag: currentTag.value,
      }),
      apiClient.series.list(currentShelf.value).catch(() => [] as SeriesOverviewItem[]),
      apiClient.books
        .list({ shelf: "currently-reading", sort: "recent" })
        .catch(() => [] as Book[]),
      apiClient.books.tags().catch(() => [] as BookTagCount[]),
    ]);
    void loadWatchlist();

    books.value = Array.isArray(shelfBooks) ? shelfBooks : [];
    seriesOverview.value = Array.isArray(overview) ? overview : [];
    currentlyReadingBooks.value = Array.isArray(reading) ? reading : [];
    tagCounts.value = Array.isArray(tags) ? tags : [];
    customTags.value = tagCounts.value.map((tag) => tag.tag);

    const unfiltered = !search && !currentFormat.value && !currentTag.value;
    if (unfiltered && currentShelf.value === "all") {
      shelfCounts.value = countBooksByShelf(books.value);
    } else {
      const nextCounts: Partial<Record<ValidShelf, number>> = {
        ...shelfCounts.value,
        "currently-reading": currentlyReadingBooks.value.length,
      };
      if (unfiltered) {
        nextCounts[currentShelf.value] = books.value.length;
      }
      shelfCounts.value = nextCounts;
      if (nextCounts.downloaded === undefined) {
        void syncAllShelfCounts();
      }
    }

    void loadTropeCounts();
    return books.value;
  } catch (err) {
    showToast(errorMessage(err), true);
    return books.value;
  } finally {
    booksLoading.value = false;
  }
}

/** Refresh just the pinned currently-reading strip. */
export async function loadCurrentlyReading(): Promise<Book[]> {
  currentlyReadingLoading.value = true;
  try {
    const reading = await apiClient.books.list({
      shelf: "currently-reading",
      sort: "recent",
    });
    currentlyReadingBooks.value = Array.isArray(reading) ? reading : [];
    return currentlyReadingBooks.value;
  } catch {
    return currentlyReadingBooks.value;
  } finally {
    currentlyReadingLoading.value = false;
  }
}

/** Refresh the custom tag pills (and their counts). */
export async function loadCustomTags(): Promise<string[]> {
  try {
    const tags = await apiClient.books.tags();
    tagCounts.value = Array.isArray(tags) ? tags : [];
    customTags.value = tagCounts.value.map((tag) => tag.tag);
    return customTags.value;
  } catch {
    return customTags.value;
  }
}

/* ------------------------------------------------------------------ */
/* Series grouping                                                      */
/* ------------------------------------------------------------------ */

/** Flip the Group Series view and persist the choice. */
export function toggleGroupBySeries(): boolean {
  groupBySeries.value = !groupBySeries.value;
  try {
    localStorage.setItem(GROUP_SERIES_STORAGE_KEY, String(groupBySeries.value));
  } catch {
    // ignore storage errors
  }
  return groupBySeries.value;
}

/** Expand/collapse one series group (keys are lower-cased series names). */
export function toggleSeriesExpanded(key: string): boolean {
  const next = new Set(expandedSeries.value);
  const isOpen = next.has(key);
  if (isOpen) {
    next.delete(key);
  } else {
    next.add(key);
  }
  expandedSeries.value = next;
  return !isOpen;
}

export interface LoadSeriesCatalogOptions {
  /** Series id already known from the shelf (improves Hardcover matching). */
  seriesId?: number | null;
  /** Cache key; defaults to the trimmed lower-cased series name. */
  key?: string;
}

/**
 * Fetch the on-demand Hardcover series catalog (missing books + next book) and
 * cache it under the series group key.
 */
export async function loadSeriesCatalog(
  seriesName: string,
  opts: LoadSeriesCatalogOptions = {},
): Promise<SeriesCatalogResponse | null> {
  const key = opts.key ?? seriesName.trim().toLowerCase();

  seriesCatalogLoading.value = { ...seriesCatalogLoading.value, [key]: true };
  try {
    const res = await apiClient.series.catalog(seriesName, opts.seriesId ?? null);
    seriesCatalogCache.value = { ...seriesCatalogCache.value, [key]: res };
    return res;
  } catch (err) {
    showToast(errorMessage(err, "Could not check that series."), true);
    return null;
  } finally {
    seriesCatalogLoading.value = { ...seriesCatalogLoading.value, [key]: false };
  }
}

/* ------------------------------------------------------------------ */
/* Local book mutations                                                 */
/* ------------------------------------------------------------------ */

function upsertCurrentlyReading(book: Book): void {
  const rest = currentlyReadingBooks.value.filter((item) => item.id !== book.id);
  if (book.shelf === "currently-reading") {
    currentlyReadingBooks.value = [book, ...rest];
  } else {
    currentlyReadingBooks.value = rest;
  }
}

function findExistingBook(bookId: number): Book | undefined {
  const fromList = books.value.find((book) => book.id === bookId);
  if (fromList) return fromList;
  const fromReading = currentlyReadingBooks.value.find((book) => book.id === bookId);
  if (fromReading) return fromReading;
  for (const group of seriesOverview.value) {
    const match = group.books.find((book) => book.id === bookId);
    if (match) return match;
  }
  return undefined;
}

function adjustCount(
  target: Partial<Record<ValidShelf, number>>,
  key: ValidShelf,
  delta: number,
): void {
  const current = target[key];
  if (typeof current === "number") {
    target[key] = Math.max(0, current + delta);
  }
}

/** Replace a book everywhere it is rendered from local state. */
export function updateBookInState(updated: Book): void {
  const existing = findExistingBook(updated.id);

  books.value = books.value.map((book) => (book.id === updated.id ? updated : book));

  if (
    updated.shelf === "currently-reading" ||
    currentlyReadingBooks.value.some((book) => book.id === updated.id)
  ) {
    upsertCurrentlyReading(updated);
  }

  seriesOverview.value = seriesOverview.value.map((group) => {
    if (!group.books.some((book) => book.id === updated.id)) return group;
    return {
      ...group,
      books: group.books.map((book) => (book.id === updated.id ? updated : book)),
    };
  });

  if (existing) {
    const shelfChanged = existing.shelf !== updated.shelf;
    const epubChanged = Boolean(existing.has_epub) !== Boolean(updated.has_epub);
    if (shelfChanged || epubChanged) {
      const next = { ...shelfCounts.value };
      if (shelfChanged) {
        if (isTrackedShelfBucket(existing.shelf)) adjustCount(next, existing.shelf, -1);
        if (isTrackedShelfBucket(updated.shelf)) adjustCount(next, updated.shelf, 1);
      }
      if (epubChanged) {
        adjustCount(next, "downloaded", updated.has_epub ? 1 : -1);
      }
      shelfCounts.value = next;
    }
  }
}

/** Remove a book from the shelf grid, reading strip, and series overview. */
export function removeBookFromState(bookId: number): void {
  const existing = findExistingBook(bookId);

  books.value = books.value.filter((book) => book.id !== bookId);
  currentlyReadingBooks.value = currentlyReadingBooks.value.filter(
    (book) => book.id !== bookId,
  );
  seriesOverview.value = seriesOverview.value.map((group) => ({
    ...group,
    books: group.books.filter((book) => book.id !== bookId),
    all_owned_ids: group.all_owned_ids.filter((id) => id !== bookId),
  }));

  if (existing) {
    const next = { ...shelfCounts.value };
    adjustCount(next, "all", -1);
    if (isTrackedShelfBucket(existing.shelf)) adjustCount(next, existing.shelf, -1);
    if (existing.has_epub) adjustCount(next, "downloaded", -1);
    shelfCounts.value = next;
  }
}

/** Add a freshly created book (newest first, matching the server's default). */
export function addBookToState(book: Book): void {
  const exists = books.value.some((item) => item.id === book.id);
  books.value = exists
    ? books.value.map((item) => (item.id === book.id ? book : item))
    : [book, ...books.value];

  if (book.shelf === "currently-reading") {
    upsertCurrentlyReading(book);
  }

  if (!exists) {
    const next = { ...shelfCounts.value };
    adjustCount(next, "all", 1);
    if (isTrackedShelfBucket(book.shelf)) adjustCount(next, book.shelf, 1);
    if (book.has_epub) adjustCount(next, "downloaded", 1);
    shelfCounts.value = next;
  }
}

/* ------------------------------------------------------------------ */
/* Series "next / missing" → TBR                                        */
/* ------------------------------------------------------------------ */

export type MissingSeriesBook = SeriesMissingBook | SeriesNextBook;

/**
 * Add a missing/next series book to the TBR shelf (legacy
 * `addMissingSeriesBookToTbr`) and refresh the header count + shelves.
 */
export async function addMissingSeriesBookToTbr(
  book: MissingSeriesBook,
  seriesName: string,
  seriesId: number | null | undefined,
): Promise<Book | null> {
  const publishedYear = "published_year" in book ? (book.published_year ?? null) : null;
  const pageCount = "page_count" in book ? (book.page_count ?? null) : null;
  const description = "description" in book ? (book.description || "") : "";

  const payload: BookCreate = {
    title: book.title,
    author: book.author || "",
    cover_url: book.cover_url || "",
    description,
    published_year: publishedYear,
    page_count: pageCount,
    shelf: "to-read",
    series_name: seriesName,
    series_position: book.position ?? null,
    series_id: seriesId || null,
    source_origin: "series-next",
  };

  try {
    const created = await apiClient.books.create(payload);
    showToast(`Added "${book.title}" to your To Be Read shelf!`);
    addBookToState(created);
    void refreshHeaderStats();
    void loadShelves();
    return created;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't add that book."), true);
    return null;
  }
}
