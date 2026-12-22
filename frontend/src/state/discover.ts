/**
 * Discover state: saved moods, trope/warning picks, recommendation jobs (with
 * doom-scroll pagination + localStorage resume), TBR Roulette, direct catalog
 * search, and recommendation feedback.
 *
 * The legacy polling loop is preserved here: 1s polls, gateway-blip tolerant,
 * up to `REC_JOB_MAX_POLL_FAILURES` retries at 1.8s, localStorage job recovery
 * for `REC_JOB_STORAGE_KEY`, and the `MAX_AUTO_DOOM_SCROLL_BATCHES` cap for
 * automatic "load more" batches triggered by the scroll sentinel.
 */

import { computed, signal } from "@preact/signals";

import apiClient, { ApiError } from "../api/client";
import type {
  Book,
  BookCreate,
  CatalogSearchHit,
  DirectSearchBook,
  DiscoveryDial,
  FriendFavorite,
  LovedBook,
  Recommendation,
  RecommendationFeedbackInput,
  RecommendationFeedbackResponse,
  RecommendationHistoryItem,
  RecommendationJob,
  RecommendationJobRequest,
  RecommendationRequest,
  RecommendationResponse,
  SavedMood,
  SavedMoodInput,
  SourceOption,
  TasteProfileResponse,
  TbrPickRequest,
  TopAuthor,
  TropeCounts,
} from "../api/types";
import {
  MAX_AUTO_DOOM_SCROLL_BATCHES,
  REC_JOB_MAX_AGE_MS,
  REC_JOB_MAX_POLL_FAILURES,
  REC_JOB_POLL_INTERVAL_MS,
  REC_JOB_STORAGE_KEY,
  TROPE_GROUPS,
} from "../lib/constants";
import { formatElapsed, formatRouteHash, normTitleKey, splitCsv } from "../lib/format";
import {
  activeTab,
  refreshHeaderStats,
  saveMoodModalOpen,
  showToast,
  switchTab,
  syncLastAppliedHash,
} from "./app";

/* ------------------------------------------------------------------ */
/* Helpers                                                              */
/* ------------------------------------------------------------------ */

export type DiscoverMode = "mood" | "search";
export type RecJobMode = "replace" | "append";
export type TbrPickMode = "mood" | "random";
export type SeriesPreference = "any" | "standalone" | "completed" | "both";
export type RecommendationShelfTarget =
  | "to-read"
  | "currently-reading"
  | "read"
  | "dismissed"
  | "dnf";

/** Retry delay after a transient gateway failure while polling a job. */
const REC_POLL_RETRY_MS = 1800;
const RECENT_BOOK_SEARCHES_KEY = "foir-recent-book-searches";
const MAX_RECENT_BOOK_SEARCHES = 6;

function readRecentBookSearches(): string[] {
  try {
    if (typeof localStorage === "undefined") return [];
    const raw = localStorage.getItem(RECENT_BOOK_SEARCHES_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .map((item) => (typeof item === "string" ? item.trim() : ""))
      .filter(Boolean)
      .slice(0, MAX_RECENT_BOOK_SEARCHES);
  } catch {
    return [];
  }
}

function writeRecentBookSearches(items: string[]): void {
  try {
    if (typeof localStorage === "undefined") return;
    localStorage.setItem(RECENT_BOOK_SEARCHES_KEY, JSON.stringify(items));
  } catch {
    // ignore storage errors
  }
}

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function storedActiveRecJob(): { id: string; startedAt?: number } | null {
  try {
    const raw = localStorage.getItem(REC_JOB_STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as { id?: unknown; startedAt?: unknown } | null;
    if (!parsed || typeof parsed.id !== "string" || !parsed.id) return null;
    const startedAt = typeof parsed.startedAt === "number" ? parsed.startedAt : undefined;
    if (startedAt && Date.now() - startedAt > REC_JOB_MAX_AGE_MS) {
      localStorage.removeItem(REC_JOB_STORAGE_KEY);
      return null;
    }
    return { id: parsed.id, startedAt };
  } catch {
    return null;
  }
}

function saveActiveRecJob(id: string, startedAt: number): void {
  try {
    localStorage.setItem(REC_JOB_STORAGE_KEY, JSON.stringify({ id, startedAt }));
  } catch {
    // ignore storage errors in private browsing
  }
}

function clearActiveRecJob(): void {
  try {
    localStorage.removeItem(REC_JOB_STORAGE_KEY);
  } catch {
    // ignore
  }
}

/* ------------------------------------------------------------------ */
/* Signals                                                              */
/* ------------------------------------------------------------------ */

export const discoverMode = signal<DiscoverMode>("mood");

/* Saved moods & trope picks */
export const savedMoods = signal<SavedMood[]>([]);
export const activeSavedMoodId = signal<number | null>(null);
export const tropeCounts = signal<TropeCounts>({});
export const activeTropeTab = signal<string>(TROPE_GROUPS[0]?.label ?? "Romance");

export const selectedTropes = signal<Set<string>>(new Set());
export const selectedAvoidTropes = signal<Set<string>>(new Set());
export const selectedWarnings = signal<Set<string>>(new Set());
export const customTropes = signal<string[]>([]);

/* Mood builder */
export const moodText = signal<string>("");
/** Similar books, comma separated (legacy `similar-books-input`). */
export const similarTo = signal<string>("");
/** Similar authors, comma separated (legacy `similar-authors-input`). */
export const similarAuthors = signal<string>("");
export const lengthPref = signal<string>("any");
export const spicePref = signal<string>("any");
/** Convenience select over the two series checkboxes below. */
export const seriesPref = signal<string>("any");
export const standaloneOnly = signal<boolean>(false);
export const completedSeriesOnly = signal<boolean>(false);
export const newReleasesOnly = signal<boolean>(false);
export const useTasteProfile = signal<boolean>(true);
export const discoveryDial = signal<DiscoveryDial>("balanced");
export const recsCount = signal<number>(6);

/* Recommendation job / results */
export const recommendationHistory = signal<RecommendationHistoryItem[]>([]);
export const restoredHistoryItem = signal<RecommendationHistoryItem | null>(null);
export const activeRecJob = signal<RecommendationJob | null>(null);
export const recommendations = signal<Recommendation[]>([]);
export const recLoading = signal<boolean>(false);
export const recLoadingMore = signal<boolean>(false);
export const recStatusMessage = signal<string>("");
export const recElapsedText = signal<string>("");
export const recError = signal<string>("");
export const autoDoomScrollCount = signal<number>(0);
export const doomScrollActive = signal<boolean>(false);
export const doomScrollExhausted = signal<boolean>(false);
export const lastRecommendationId = signal<number | null>(null);
export const lastRecPayload = signal<RecommendationJobRequest | null>(null);
/** Roman-numeral page number for append batches (starts at 1). */
export const recBatchCount = signal<number>(1);

/** True while the active job is enriching covers/sources (show the enrich bar). */
export const recEnriching = computed<boolean>(
  () => activeRecJob.value?.status === "enriching",
);

/** True while any recommendation job is queued/running/enriching. */
export const recJobActive = computed<boolean>(() => {
  const status = activeRecJob.value?.status;
  return status === "queued" || status === "running" || status === "enriching";
});

/* TBR Roulette */
export const tbrPickResult = signal<RecommendationResponse | null>(null);
export const tbrPickLoading = signal<boolean>(false);

/* Direct catalog search */
export const directSearchQuery = signal<string>("");
export const directSearchResults = signal<DirectSearchBook[]>([]);
export const directSearchLoading = signal<boolean>(false);
export const directSearchError = signal<string>("");
export const directSearchHasRun = signal<boolean>(false);
export const directSearchFocusNonce = signal<number>(0);
export const recentBookSearches = signal<string[]>(readRecentBookSearches());

/* Quick picks from the Taste Profile (top 5 of each, matching legacy) */
export interface DiscoverQuickPicks {
  lovedBooks: LovedBook[];
  topAuthors: TopAuthor[];
}

export const quickPicks = signal<DiscoverQuickPicks>({
  lovedBooks: [],
  topAuthors: [],
});

/* Friends' 4.5–5★ favorites (Friend Circle lane) */
export const friendFavorites = signal<FriendFavorite[]>([]);
export const friendFavoritesLoading = signal<boolean>(false);
export const friendFavoritesLoaded = signal<boolean>(false);

/* ------------------------------------------------------------------ */
/* Mode & mood-builder helpers                                          */
/* ------------------------------------------------------------------ */

export function setDiscoverMode(
  mode: DiscoverMode,
  opts: { updateUrl?: boolean } = {},
): void {
  const { updateUrl = true } = opts;
  discoverMode.value = mode;

  if (updateUrl && typeof window !== "undefined" && activeTab.value === "discover") {
    const nextHash = formatRouteHash("discover", "all", mode);
    if (window.location.hash !== nextHash) {
      window.history.pushState(null, "", nextHash);
      syncLastAppliedHash(nextHash);
    }
  }
}

/**
 * Jump directly to Search a Book from anywhere in the app and focus the input.
 * Optionally pre-fills and runs an initial search query.
 */
export function openDirectBookSearch(initialQuery?: string): void {
  const trimmed = typeof initialQuery === "string" ? initialQuery.trim() : "";
  discoverMode.value = "search";
  if (trimmed) {
    directSearchQuery.value = trimmed;
  }
  switchTab("discover", { discoverMode: "search" });
  directSearchFocusNonce.value += 1;
  if (trimmed) {
    void runDirectBookSearch(trimmed);
  }
}

export function recordRecentBookSearch(query: string): void {
  const trimmed = query.trim();
  if (!trimmed || /^https?:\/\//i.test(trimmed)) return;
  const lower = trimmed.toLowerCase();
  const next = [
    trimmed,
    ...recentBookSearches.value.filter((item) => item.toLowerCase() !== lower),
  ].slice(0, MAX_RECENT_BOOK_SEARCHES);
  recentBookSearches.value = next;
  writeRecentBookSearches(next);
}

export function clearRecentBookSearches(): void {
  recentBookSearches.value = [];
  writeRecentBookSearches([]);
}

export function setActiveTropeTab(label: string): void {
  activeTropeTab.value = label;
}

function syncSeriesPref(): void {
  if (standaloneOnly.value && completedSeriesOnly.value) {
    seriesPref.value = "both";
  } else if (standaloneOnly.value) {
    seriesPref.value = "standalone";
  } else if (completedSeriesOnly.value) {
    seriesPref.value = "completed";
  } else {
    seriesPref.value = "any";
  }
}

/** Clear the highlighted saved mood pill once the reader tweaks inputs. */
export function clearActiveSavedMood(): void {
  if (activeSavedMoodId.value !== null) {
    activeSavedMoodId.value = null;
  }
}

/** Set the series preference and mirror it into the two legacy checkboxes. */
export function setSeriesPreference(pref: SeriesPreference): void {
  standaloneOnly.value = pref === "standalone" || pref === "both";
  completedSeriesOnly.value = pref === "completed" || pref === "both";
  seriesPref.value = pref;
  clearActiveSavedMood();
}

export function toggleStandaloneOnly(): boolean {
  standaloneOnly.value = !standaloneOnly.value;
  syncSeriesPref();
  clearActiveSavedMood();
  return standaloneOnly.value;
}

export function toggleCompletedSeriesOnly(): boolean {
  completedSeriesOnly.value = !completedSeriesOnly.value;
  syncSeriesPref();
  clearActiveSavedMood();
  return completedSeriesOnly.value;
}

function appendCsv(current: string, value: string): string {
  const trimmed = String(value ?? "").trim();
  if (!trimmed) return current;
  const existing = splitCsv(current);
  if (!existing.includes(trimmed)) existing.push(trimmed);
  return existing.join(", ");
}

/** Quick-pick helper: add a loved book to the "similar books" field. */
export function addSimilarBook(title: string): void {
  similarTo.value = appendCsv(similarTo.value, title);
  clearActiveSavedMood();
}

/** Quick-pick helper: add a favourite author to the "similar authors" field. */
export function addSimilarAuthor(author: string): void {
  similarAuthors.value = appendCsv(similarAuthors.value, author);
  clearActiveSavedMood();
}

/** Keep `quickPicks` in sync when Wave 4 loads the Taste Profile. */
export function setQuickPicksFromProfile(profile: TasteProfileResponse | null): void {
  if (!profile) {
    quickPicks.value = { lovedBooks: [], topAuthors: [] };
    return;
  }
  quickPicks.value = {
    lovedBooks: (profile.loved_books ?? []).slice(0, 5),
    topAuthors: (profile.top_authors ?? []).slice(0, 5),
  };
}

/* ------------------------------------------------------------------ */
/* Friends' 5★ favorites                                               */
/* ------------------------------------------------------------------ */

export async function loadFriendFavorites(
  options: { quiet?: boolean } = {},
): Promise<FriendFavorite[]> {
  friendFavoritesLoading.value = true;
  try {
    const items = await apiClient.friends.favorites({ limit: 24 });
    friendFavorites.value = Array.isArray(items) ? items : [];
    friendFavoritesLoaded.value = true;
    return friendFavorites.value;
  } catch (err) {
    if (!options.quiet) {
      showToast(errorMessage(err, "Couldn't load friends' favorites."), true);
    }
    return friendFavorites.value;
  } finally {
    friendFavoritesLoading.value = false;
  }
}

export async function addFriendFavoriteToTbr(
  item: FriendFavorite,
): Promise<Book | null> {
  if (!item?.title) return null;

  const payload: BookCreate = {
    title: item.title,
    author: item.author,
    isbn: item.isbn,
    shelf: "to-read",
    cover_url: item.cover_url,
    description: item.description,
    published_year: item.published_year,
    page_count: item.page_count,
    genres: item.genres,
    tropes: item.tropes,
    series_name: item.series_name,
    series_position: item.series_position,
    series_total: item.series_total,
    source_origin: "friends",
  };

  try {
    const book = await apiClient.books.create(payload);

    const matches = (entry: FriendFavorite): boolean => {
      if (item.isbn && entry.isbn) return entry.isbn === item.isbn;
      return normTitleKey(entry.title) === normTitleKey(item.title);
    };

    friendFavorites.value = friendFavorites.value.map((entry) =>
      matches(entry)
        ? {
            ...entry,
            in_my_library: true,
            my_book_id: book.id,
            my_shelf: "to-read",
          }
        : entry,
    );

    showToast(`★ Saved "${item.title}" to your To Be Read shelf!`);
    void refreshHeaderStats();
    return book;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't add that book to your TBR."), true);
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* Saved moods                                                          */
/* ------------------------------------------------------------------ */

export async function loadSavedMoods(): Promise<SavedMood[]> {
  try {
    const moods = await apiClient.moods.list();
    savedMoods.value = Array.isArray(moods) ? moods : [];
    return savedMoods.value;
  } catch (err) {
    console.error(err);
    return savedMoods.value;
  }
}

/** Fill the mood builder from a saved mood (legacy `applyMoodToDiscover`). */
export function applyMoodToDiscover(mood: SavedMood): void {
  selectedTropes.value = new Set(mood.tropes ?? []);
  selectedAvoidTropes.value = new Set(mood.avoid_tropes ?? []);
  selectedWarnings.value = new Set(mood.avoid_warnings ?? []);
  similarTo.value = (mood.similar_books ?? []).join(", ");
  similarAuthors.value = (mood.similar_authors ?? []).join(", ");
  moodText.value = mood.mood_prompt ?? "";
  spicePref.value = mood.spice_level || "any";
  lengthPref.value = mood.length_pref || "any";
  standaloneOnly.value = Boolean(mood.standalone_only);
  completedSeriesOnly.value = Boolean(mood.completed_series_only);
  syncSeriesPref();
  activeSavedMoodId.value = mood.id;
}

export async function deleteSavedMood(
  moodId: number,
  moodName?: string,
): Promise<boolean> {
  const resolvedName =
    moodName?.trim() ||
    savedMoods.value.find((mood) => mood.id === moodId)?.name ||
    "this mood";

  if (
    typeof window !== "undefined" &&
    !window.confirm(`Delete saved mood "${resolvedName}"?`)
  ) {
    return false;
  }

  try {
    await apiClient.moods.remove(moodId);
    if (activeSavedMoodId.value === moodId) {
      activeSavedMoodId.value = null;
    }
    showToast("Mood preset removed.");
    await loadSavedMoods();
    return true;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't remove that mood."), true);
    return false;
  }
}

/**
 * Save the current mood builder as a preset. Closes the save-mood modal on
 * success (the legacy submit handler did the same).
 */
export async function saveCurrentMood(name: string): Promise<SavedMood | null> {
  const trimmed = name.trim();
  if (!trimmed) return null;

  const payload: SavedMoodInput = {
    name: trimmed,
    tropes: Array.from(selectedTropes.value),
    similar_books: splitCsv(similarTo.value),
    similar_authors: splitCsv(similarAuthors.value),
    mood_prompt: moodText.value.trim(),
    spice_level: spicePref.value,
    length_pref: lengthPref.value,
    avoid_warnings: Array.from(selectedWarnings.value),
    avoid_tropes: Array.from(selectedAvoidTropes.value),
    standalone_only: standaloneOnly.value,
    completed_series_only: completedSeriesOnly.value,
  };

  try {
    const saved = await apiClient.moods.create(payload);
    saveMoodModalOpen.value = false;
    activeSavedMoodId.value = saved.id;
    showToast(`Saved mood "${saved.name}"!`);
    await loadSavedMoods();
    return saved;
  } catch (err) {
    showToast(errorMessage(err), true);
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* Tropes & warnings                                                    */
/* ------------------------------------------------------------------ */

export async function loadTropeCounts(): Promise<TropeCounts | null> {
  try {
    const raw = (await apiClient.tropes.counts()) as unknown;
    let source: Record<string, unknown> = {};
    if (raw && typeof raw === "object" && !Array.isArray(raw)) {
      const envelope = raw as { counts?: unknown };
      if (
        envelope.counts &&
        typeof envelope.counts === "object" &&
        !Array.isArray(envelope.counts)
      ) {
        source = envelope.counts as Record<string, unknown>;
      } else {
        source = raw as Record<string, unknown>;
      }
    }

    const normalized: TropeCounts = {};
    for (const [key, value] of Object.entries(source)) {
      if (typeof value === "number" && Number.isFinite(value)) {
        normalized[key.toLowerCase()] = value;
      }
    }
    tropeCounts.value = normalized;
    return tropeCounts.value;
  } catch {
    // Counts are a nicety on the chips; leave them off if unavailable.
    return null;
  }
}

export function toggleTrope(trope: string): boolean {
  if (!trope) return false;
  const next = new Set(selectedTropes.value);
  const selected = !next.has(trope);
  if (selected) {
    next.add(trope);
  } else {
    next.delete(trope);
  }
  selectedTropes.value = next;
  clearActiveSavedMood();
  return selected;
}

export function toggleAvoidTrope(trope: string): boolean {
  if (!trope) return false;
  const next = new Set(selectedAvoidTropes.value);
  const selected = !next.has(trope);
  if (selected) {
    next.add(trope);
  } else {
    next.delete(trope);
  }
  selectedAvoidTropes.value = next;
  clearActiveSavedMood();
  return selected;
}

export function toggleWarning(warning: string): boolean {
  if (!warning) return false;
  const next = new Set(selectedWarnings.value);
  const selected = !next.has(warning);
  if (selected) {
    next.add(warning);
  } else {
    next.delete(warning);
  }
  selectedWarnings.value = next;
  clearActiveSavedMood();
  return selected;
}

/**
 * Add one or more comma-separated custom tropes. Added values are both
 * selected and remembered in `customTropes` for chip rendering.
 */
export function addCustomTrope(raw: string): string[] {
  const additions = splitCsv(raw);
  if (!additions.length) return [];

  selectedTropes.value = new Set([...selectedTropes.value, ...additions]);
  const known = new Set(customTropes.value);
  for (const trope of additions) known.add(trope);
  customTropes.value = Array.from(known);
  clearActiveSavedMood();
  return additions;
}

/** Legacy "Clear" button: clears liked and avoided tropes (warnings survive). */
export function clearSelectedTropes(): void {
  selectedTropes.value = new Set();
  selectedAvoidTropes.value = new Set();
  clearActiveSavedMood();
}

export function clearWarnings(): void {
  selectedWarnings.value = new Set();
  clearActiveSavedMood();
}

/* ------------------------------------------------------------------ */
/* Recommendation history                                               */
/* ------------------------------------------------------------------ */

export async function loadRecommendationHistory(): Promise<RecommendationHistoryItem[]> {
  try {
    const items = await apiClient.recommendations.history();
    recommendationHistory.value = Array.isArray(items) ? items : [];
    return recommendationHistory.value;
  } catch (err) {
    console.error(err);
    return recommendationHistory.value;
  }
}

/**
 * Restore a past recommendation batch into the results view (legacy history
 * drawer click): stops polling, resets doom-scroll state, and enables
 * "Load More" from that batch's original payload.
 */
export function restoreRecommendationHistoryItem(
  item: RecommendationHistoryItem,
): Recommendation[] {
  stopRecJobPolling({ clearStored: false, resetButton: true });

  const recs = (item.response?.recommendations ?? []).map((rec) => ({ ...rec }));
  restoredHistoryItem.value = item;
  lastRecommendationId.value = item.id ?? null;
  lastRecPayload.value = item.request
    ? { ...item.request, exclude_titles: [] }
    : null;
  const restoredDial = item.request?.discovery_dial;
  if (
    restoredDial === "comfort" ||
    restoredDial === "balanced" ||
    restoredDial === "hidden_gems"
  ) {
    discoveryDial.value = restoredDial;
  }
  doomScrollActive.value = recs.length > 0 && Boolean(lastRecPayload.value);
  doomScrollExhausted.value = false;
  autoDoomScrollCount.value = 0;
  recBatchCount.value = 1;
  recLoading.value = false;
  recLoadingMore.value = false;
  recStatusMessage.value = "";
  recError.value = "";
  tbrPickResult.value = null;
  recommendations.value = recs;
  return recs;
}

/** Dismiss a restored past recommendation batch and clear its cards. */
export function dismissRestoredHistory(): void {
  stopRecJobPolling({ clearStored: false, resetButton: true });
  restoredHistoryItem.value = null;
  lastRecommendationId.value = null;
  lastRecPayload.value = null;
  doomScrollActive.value = false;
  doomScrollExhausted.value = false;
  autoDoomScrollCount.value = 0;
  recBatchCount.value = 1;
  recLoadingMore.value = false;
  recStatusMessage.value = "";
  recError.value = "";
  recommendations.value = [];
}

/* ------------------------------------------------------------------ */
/* Recommendation job polling                                           */
/* ------------------------------------------------------------------ */

let recPollTimer: ReturnType<typeof setTimeout> | null = null;
let recElapsedTimer: ReturnType<typeof setInterval> | null = null;
let recPollFailures = 0;
let activeRecJobId: string | null = null;
let recJobStartedAt: number | null = null;
let recJobMode: RecJobMode = "replace";
let recAppendJobId: string | null = null;
let recAppendAdded = 0;

function updateRecElapsed(): void {
  recElapsedText.value = recJobStartedAt
    ? formatElapsed(Date.now() - recJobStartedAt)
    : "";
}

function replaceRecommendationBatch(recs: Recommendation[]): void {
  recommendations.value = (recs ?? []).map((rec) => ({ ...rec }));
}

/**
 * Merge an append batch into the visible list. Returns how many genuinely new
 * titles were added (drives "no more picks" exhaustion + the page divider).
 */
function mergeAppendBatch(recs: Recommendation[]): number {
  const next = [...recommendations.value];
  const indexByKey = new Map<string, number>();
  next.forEach((rec, idx) => {
    const key = normTitleKey(rec.title);
    if (key) indexByKey.set(key, idx);
  });

  let added = 0;
  for (const rec of recs ?? []) {
    const key = normTitleKey(rec.title);
    if (!key) continue;
    const idx = indexByKey.get(key);
    if (idx === undefined) {
      indexByKey.set(key, next.length);
      next.push({ ...rec });
      added += 1;
    } else {
      next[idx] = { ...rec };
    }
  }

  recommendations.value = next;
  return added;
}

function applyAppendBatch(jobId: string, recs: Recommendation[]): void {
  if (recAppendJobId !== jobId) {
    recAppendJobId = jobId;
    recAppendAdded = mergeAppendBatch(recs);
    if (recAppendAdded > 0) recBatchCount.value += 1;
  } else {
    mergeAppendBatch(recs);
  }
}

export interface StopRecJobPollingOptions {
  /** Remove the localStorage resume marker. */
  clearStored?: boolean;
  /** Re-enable the submit button (clears the blocking loader state). */
  resetButton?: boolean;
}

export function stopRecJobPolling(opts: StopRecJobPollingOptions = {}): void {
  const { clearStored = false, resetButton = false } = opts;

  if (recPollTimer !== null) {
    clearTimeout(recPollTimer);
    recPollTimer = null;
  }
  if (recElapsedTimer !== null) {
    clearInterval(recElapsedTimer);
    recElapsedTimer = null;
  }

  recPollFailures = 0;
  activeRecJobId = null;
  recJobStartedAt = null;
  activeRecJob.value = null;
  recElapsedText.value = "";

  if (clearStored) clearActiveRecJob();
  if (resetButton) recLoading.value = false;
}

/**
 * Translate a job snapshot into signals. Returns `true` while the job should
 * keep being polled.
 */
function applyRecJobState(job: RecommendationJob): boolean {
  const isAppend = recJobMode === "append";
  activeRecJob.value = job;

  if (!isAppend) {
    recError.value = job.warning || "";
  }

  if (job.status === "queued" || job.status === "running") {
    recStatusMessage.value =
      job.stage_message ||
      (isAppend ? "Digging deeper for more picks…" : "Picking books to match your mood & taste…");
    recLoading.value = !isAppend;
    recLoadingMore.value = isAppend;
    return true;
  }

  if (job.status === "enriching") {
    const recs = job.recommendations ?? [];
    if (isAppend) {
      applyAppendBatch(job.id, recs);
      recLoadingMore.value = true;
      recStatusMessage.value =
        job.stage_message || "Checking covers & download sources…";
    } else {
      recLoading.value = false;
      recStatusMessage.value =
        job.stage_message || "Checking covers & download sources…";
      replaceRecommendationBatch(recs);
    }
    return true;
  }

  if (job.status === "completed") {
    const recs = job.recommendations ?? [];

    if (isAppend) {
      applyAppendBatch(job.id, recs);
      if (recAppendAdded === 0) doomScrollExhausted.value = true;
      stopRecJobPolling();
      recLoadingMore.value = false;
      recStatusMessage.value = "";
      return false;
    }

    recLoading.value = false;
    lastRecommendationId.value = job.recommendation_id ?? null;
    if (job.request && Object.keys(job.request).length && !lastRecPayload.value) {
      lastRecPayload.value = { ...job.request, exclude_titles: [] };
    }
    replaceRecommendationBatch(recs);
    stopRecJobPolling({ clearStored: true, resetButton: true });
    doomScrollActive.value = recs.length > 0 && Boolean(lastRecPayload.value);
    doomScrollExhausted.value = false;
    recStatusMessage.value = "";
    void loadRecommendationHistory();
    return false;
  }

  if (job.status === "failed") {
    if (isAppend) {
      stopRecJobPolling({ resetButton: true });
      autoDoomScrollCount.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
      recLoadingMore.value = false;
      recStatusMessage.value = "";
      showToast(job.error || "Couldn't load more picks — tap Load More to try again.", true);
      return false;
    }

    recLoading.value = false;
    recError.value = job.error || "Recommendation search failed. Please try again.";
    stopRecJobPolling({ clearStored: true, resetButton: true });
    recStatusMessage.value = "";
    showToast(recError.value, true);
    return false;
  }

  // cancelled or unknown terminal state
  if (isAppend) {
    stopRecJobPolling({ resetButton: true });
    autoDoomScrollCount.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
    recLoadingMore.value = false;
    recStatusMessage.value = "";
    return false;
  }

  recLoading.value = false;
  recStatusMessage.value = "";
  stopRecJobPolling({ clearStored: true, resetButton: true });
  return false;
}

async function pollRecJob(jobId: string): Promise<void> {
  if (activeRecJobId !== jobId) return;

  try {
    const job = await apiClient.recommendations.getJob(jobId);
    if (activeRecJobId !== jobId) return;

    recPollFailures = 0;
    const shouldContinue = applyRecJobState(job);
    if (shouldContinue && activeRecJobId === jobId) {
      recPollTimer = setTimeout(() => {
        void pollRecJob(jobId);
      }, REC_JOB_POLL_INTERVAL_MS);
    }
  } catch (err) {
    if (activeRecJobId !== jobId) return;

    const notFound = err instanceof ApiError && err.status === 404;
    if (notFound) {
      if (recJobMode === "append") {
        stopRecJobPolling({ resetButton: true });
        recLoadingMore.value = false;
      } else {
        stopRecJobPolling({ clearStored: true, resetButton: true });
        recLoading.value = false;
        recStatusMessage.value = "";
      }
      return;
    }

    recPollFailures += 1;
    if (recPollFailures <= REC_JOB_MAX_POLL_FAILURES) {
      if (recPollFailures >= 2) {
        recStatusMessage.value = "Reconnecting to server…";
      }
      recPollTimer = setTimeout(() => {
        void pollRecJob(jobId);
      }, REC_POLL_RETRY_MS);
      return;
    }

    if (recJobMode === "append") {
      stopRecJobPolling({ resetButton: true });
      autoDoomScrollCount.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
      recLoadingMore.value = false;
      recStatusMessage.value = "";
      showToast("Lost connection while loading more picks — tap Load More to try again.", true);
    } else {
      stopRecJobPolling({ resetButton: true });
      recLoading.value = false;
      recStatusMessage.value = "";
      showToast("Lost connection while waiting for recommendations. Reload to check results.", true);
    }
  }
}

function watchRecommendationJob(
  jobId: string,
  startedAt: number,
  initialJob: RecommendationJob | null,
  mode: RecJobMode,
): void {
  stopRecJobPolling({ clearStored: false, resetButton: false });

  recJobMode = mode;
  activeRecJobId = jobId;
  recJobStartedAt = startedAt;
  activeRecJob.value = initialJob;

  if (mode === "replace") {
    saveActiveRecJob(jobId, startedAt);
  }

  updateRecElapsed();
  recElapsedTimer = setInterval(updateRecElapsed, 1000);

  if (initialJob) {
    const keepGoing = applyRecJobState(initialJob);
    if (!keepGoing) return;
  }

  recPollTimer = setTimeout(() => {
    void pollRecJob(jobId);
  }, initialJob ? 900 : 0);
}

/** Cancel the in-flight job (and the server-side work) with a friendly toast. */
export async function cancelActiveRecJob(): Promise<void> {
  const jobId = activeRecJobId ?? activeRecJob.value?.id ?? null;
  const wasAppend = recJobMode === "append";

  stopRecJobPolling({ clearStored: !wasAppend, resetButton: true });
  if (wasAppend) {
    autoDoomScrollCount.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
    recLoadingMore.value = false;
  } else {
    recLoading.value = false;
    recStatusMessage.value = "";
  }

  if (jobId) {
    apiClient.recommendations.cancelJob(jobId).catch(() => {
      // best effort — the UI already moved on
    });
  }

  showToast(wasAppend ? "Paused loading more picks." : "Search cancelled.");
}

/**
 * Boot recovery: resume a stored replacement job, otherwise adopt the latest
 * server job (skipping append-only background jobs).
 */
export async function resumeActiveRecommendationJob(): Promise<void> {
  const stored = storedActiveRecJob();
  if (stored) {
    watchRecommendationJob(stored.id, stored.startedAt ?? Date.now(), null, "replace");
    return;
  }

  try {
    const data = await apiClient.recommendations.latestJob();
    const job = data?.job ?? null;
    if (!job?.id) return;

    const request = job.request ?? {};
    if (Array.isArray(request.exclude_titles) && request.exclude_titles.length > 0) {
      return;
    }

    const parsedTs = Date.parse(job.created_at || "");
    watchRecommendationJob(
      job.id,
      Number.isNaN(parsedTs) ? Date.now() : parsedTs,
      job,
      "replace",
    );
  } catch {
    // quiet on boot
  }
}

/* ------------------------------------------------------------------ */
/* Recommendations                                                      */
/* ------------------------------------------------------------------ */

/** Current mood-builder payload, in the wire format the API expects. */
export function buildRecommendationPayload(): RecommendationRequest {
  return {
    tropes: Array.from(selectedTropes.value),
    similar_books: splitCsv(similarTo.value),
    similar_authors: splitCsv(similarAuthors.value),
    mood_prompt: moodText.value.trim(),
    spice_level: spicePref.value,
    length_pref: lengthPref.value,
    avoid_warnings: Array.from(selectedWarnings.value),
    avoid_tropes: Array.from(selectedAvoidTropes.value),
    standalone_only: standaloneOnly.value,
    completed_series_only: completedSeriesOnly.value,
    new_releases_only: newReleasesOnly.value,
    use_taste_profile: useTasteProfile.value,
    discovery_dial: discoveryDial.value,
    count: recsCount.value || 6,
  };
}

/** Start a fresh recommendation job (replacing the current results). */
export async function runRecommendations(): Promise<RecommendationJob | null> {
  const payload = buildRecommendationPayload();

  const previousJobId = activeRecJob.value?.id ?? activeRecJobId;
  if (previousJobId) {
    apiClient.recommendations.cancelJob(previousJobId).catch(() => {
      // best effort
    });
  }
  stopRecJobPolling({ clearStored: true, resetButton: false });

  recBatchCount.value = 1;
  recAppendJobId = null;
  recAppendAdded = 0;
  restoredHistoryItem.value = null;
  lastRecPayload.value = { ...payload, exclude_titles: [] };
  doomScrollActive.value = false;
  doomScrollExhausted.value = false;
  autoDoomScrollCount.value = 0;
  recLoadingMore.value = false;
  recError.value = "";
  recStatusMessage.value = "Starting search…";
  recElapsedText.value = "";
  recommendations.value = [];
  tbrPickResult.value = null;
  recLoading.value = true;

  try {
    const job = await apiClient.recommendations.createJob(payload);
    watchRecommendationJob(job.id, Date.now(), job, "replace");
    return job;
  } catch (err) {
    recLoading.value = false;
    recStatusMessage.value = "";
    recError.value = errorMessage(err);
    showToast(recError.value, true);
    return null;
  }
}

export interface LoadMoreRecommendationsOptions {
  /** Triggered by the scroll sentinel (respects the auto-batch cap). */
  auto?: boolean;
}

/** Load another batch, excluding everything already shown. */
export async function loadMoreRecommendations(
  opts: LoadMoreRecommendationsOptions = {},
): Promise<RecommendationJob | null> {
  const { auto = false } = opts;
  if (
    !doomScrollActive.value ||
    doomScrollExhausted.value ||
    recLoading.value ||
    recLoadingMore.value ||
    activeRecJob.value
  ) {
    return null;
  }
  if (!lastRecPayload.value) return null;

  if (!auto) {
    // Manual tap resets the auto-scroll window so she can keep doom-scrolling.
    autoDoomScrollCount.value = 0;
  }

  const excludeTitles = recommendations.value
    .map((rec) => (rec?.title ? String(rec.title).trim() : ""))
    .filter(Boolean);

  const payload: RecommendationJobRequest = {
    ...lastRecPayload.value,
    exclude_titles: excludeTitles,
  };

  recAppendJobId = null;
  recAppendAdded = 0;
  recLoadingMore.value = true;
  recStatusMessage.value = "Digging deeper for more picks…";

  try {
    const job = await apiClient.recommendations.createJob(payload);
    watchRecommendationJob(job.id, Date.now(), job, "append");
    return job;
  } catch (err) {
    autoDoomScrollCount.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
    recLoadingMore.value = false;
    recStatusMessage.value = "";
    showToast(errorMessage(err), true);
    return null;
  }
}

/**
 * Scroll-sentinel helper: enforces the tab, active-state, and auto-batch caps
 * before requesting another batch.
 */
export function autoLoadMoreRecommendations(): void {
  if (activeTab.value !== "discover") return;
  if (
    !doomScrollActive.value ||
    doomScrollExhausted.value ||
    recLoading.value ||
    recLoadingMore.value ||
    activeRecJob.value
  ) {
    return;
  }
  if (autoDoomScrollCount.value >= MAX_AUTO_DOOM_SCROLL_BATCHES) return;
  autoDoomScrollCount.value += 1;
  void loadMoreRecommendations({ auto: true });
}

/* ------------------------------------------------------------------ */
/* TBR Roulette                                                         */
/* ------------------------------------------------------------------ */

/** Spin the TBR shelf against the current mood (or pure random). */
export async function runTbrPick(
  mode: TbrPickMode = "mood",
): Promise<RecommendationResponse | null> {
  stopRecJobPolling({ clearStored: false, resetButton: true });
  recAppendJobId = null;
  recAppendAdded = 0;
  doomScrollActive.value = false;
  doomScrollExhausted.value = false;
  recLoadingMore.value = false;

  switchTab("discover");
  discoverMode.value = "mood";

  recStatusMessage.value =
    mode === "random"
      ? "Spinning your To Be Read shelf..."
      : "Matching your To Be Read shelf against tonight's vibe...";
  restoredHistoryItem.value = null;
  recLoading.value = true;
  tbrPickLoading.value = true;
  recError.value = "";
  tbrPickResult.value = null;
  recommendations.value = [];

  const payload: TbrPickRequest = {
    tropes: Array.from(selectedTropes.value),
    mood_prompt: moodText.value.trim(),
    spice_level: spicePref.value,
    length_pref: lengthPref.value,
    avoid_warnings: Array.from(selectedWarnings.value),
    mode,
    count: mode === "random" ? 1 : 3,
  };

  try {
    const data = await apiClient.recommendations.tbrPick(payload);
    tbrPickResult.value = data;
    recError.value = data.warning || "";
    return data;
  } catch (err) {
    recError.value = errorMessage(err);
    showToast(recError.value, true);
    return null;
  } finally {
    recLoading.value = false;
    tbrPickLoading.value = false;
    recStatusMessage.value = "";
  }
}

/* ------------------------------------------------------------------ */
/* Direct catalog search                                                */
/* ------------------------------------------------------------------ */

let directSearchToken = 0;

/** Reset direct book search state and focus the search box. */
export function clearDirectBookSearch(): void {
  directSearchToken += 1;
  directSearchQuery.value = "";
  directSearchResults.value = [];
  directSearchError.value = "";
  directSearchHasRun.value = false;
  directSearchLoading.value = false;
  directSearchFocusNonce.value += 1;
}

/**
 * Search the catalog and progressively enrich results with download/link
 * sources (3 concurrent workers, matching the legacy browser).
 */
export async function runDirectBookSearch(
  query?: string,
): Promise<DirectSearchBook[] | null> {
  if (typeof query === "string") directSearchQuery.value = query;
  const q = directSearchQuery.value.trim();
  if (!q) return null;

  recordRecentBookSearch(q);
  const token = ++directSearchToken;
  directSearchLoading.value = true;
  directSearchError.value = "";
  directSearchHasRun.value = true;
  directSearchResults.value = [];

  try {
    const hits = await apiClient.catalog.search(q, 10);
    if (token !== directSearchToken) return null;

    const mapped: DirectSearchBook[] = (hits ?? []).map((hit: CatalogSearchHit) => ({
      ...hit,
      sources: [] as SourceOption[],
      enriching: true,
    }));
    directSearchResults.value = mapped;

    const total = mapped.length;
    let cursor = 0;

    const lookupSources = async (idx: number): Promise<void> => {
      const book = directSearchResults.value[idx];
      if (!book) return;

      let sources: SourceOption[] = [];
      try {
        sources = await apiClient.sources.lookup({
          title: book.title,
          author: book.author,
          isbn: book.isbn,
        });
      } catch {
        sources = [];
      }
      if (token !== directSearchToken) return;

      directSearchResults.value = directSearchResults.value.map((item, index) =>
        index === idx ? { ...item, sources, enriching: false } : item,
      );
    };

    const workerCount = Math.min(3, total);
    await Promise.all(
      Array.from({ length: workerCount }, async () => {
        while (cursor < total) {
          const idx = cursor;
          cursor += 1;
          if (token !== directSearchToken) return;
          await lookupSources(idx);
        }
      }),
    );

    return directSearchResults.value;
  } catch (err) {
    if (token === directSearchToken) {
      directSearchError.value = errorMessage(err, "Search failed.");
      directSearchResults.value = [];
    }
    return null;
  } finally {
    if (token === directSearchToken) {
      directSearchLoading.value = false;
    }
  }
}

/* ------------------------------------------------------------------ */
/* Feedback                                                             */
/* ------------------------------------------------------------------ */

export interface SendRecFeedbackOptions {
  /** Skip the error toast (the legacy shelf actions were best-effort). */
  quiet?: boolean;
}

/** Send taste-profile feedback for a recommendation (best effort by default). */
export async function sendRecFeedback(
  input: RecommendationFeedbackInput,
  opts: SendRecFeedbackOptions = {},
): Promise<RecommendationFeedbackResponse | null> {
  try {
    return await apiClient.recommendations.feedback(input);
  } catch (err) {
    if (!opts.quiet) showToast(errorMessage(err), true);
    return null;
  }
}

export interface SaveRecommendationOptions {
  /** Recommendation batch id; defaults to the last completed mood batch. */
  recommendationId?: number | null;
  /** Where the book came from inside FOIR (`recommendation`, `mood-swipe`). */
  sourceOrigin?: string;
}

/**
 * Save a recommendation to a shelf (create book + send feedback), matching the
 * book payload used by the legacy recommendation and swipe-match cards.
 */
export async function saveRecommendationToShelf(
  rec: Recommendation,
  shelf: RecommendationShelfTarget,
  opts: SaveRecommendationOptions = {},
): Promise<Book | null> {
  const recommendationId =
    opts.recommendationId !== undefined ? opts.recommendationId : lastRecommendationId.value;
  const sourceOrigin = opts.sourceOrigin ?? "recommendation";

  const payload: BookCreate = {
    title: rec.title,
    author: rec.author,
    isbn: rec.isbn,
    shelf,
    cover_url: rec.cover_url,
    description: rec.description,
    published_year: rec.published_year,
    page_count: rec.page_count,
    genres: rec.genres,
    tropes: rec.matched_tropes,
    source_origin: sourceOrigin,
  };

  try {
    const book = await apiClient.books.create(payload);

    void sendRecFeedback(
      {
        recommendation_id: recommendationId,
        title: rec.title,
        author: rec.author,
        action: shelf,
        book: rec,
      },
      { quiet: true },
    );

    const label =
      shelf === "currently-reading"
        ? "Moved to Currently Reading — happy reading!"
        : shelf === "to-read"
          ? "Saved to To Be Read!"
          : shelf === "read"
            ? "Marked as Read (won't be suggested again)."
            : shelf === "dismissed"
              ? "Dismissed (won't be suggested again)."
              : "Set aside for now.";

    showToast(label);
    void refreshHeaderStats();
    return book;
  } catch (err) {
    showToast(errorMessage(err), true);
    return null;
  }
}
