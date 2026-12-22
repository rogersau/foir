/**
 * Application shell state: routing, theme, toast, header stats, modals,
 * Random Clipping, Release Radar, Change Requests, and paired devices.
 *
 * Every action in this module is UI-agnostic: it mutates signals, calls the
 * typed API client, and (only where the legacy app did so itself) touches
 * `document.documentElement` / `localStorage`. Components bind to the signals
 * and call the actions; no DOM ids are required.
 */

import { computed, signal } from "@preact/signals";

import apiClient from "../api/client";
import type {
  AddReleaseToTbrResponse,
  AuthDevicesResponse,
  Book,
  ChangeRequest,
  ChangeRequestStatus,
  ClippingResponse,
  DiscoverMode,
  MarkSeenResponse,
  PairedDevice,
  ReaderSettings,
  ReleaseAlert,
  ReleaseCheckResponse,
  ReleaseRadarResponse,
  ResolvedTheme,
  TasteProfileResponse,
  ValidShelf,
  ValidTab,
} from "../api/types";
import {
  ACTIVE_CHANGE_STATUSES,
  ACTIVE_SHELF_STORAGE_KEY,
  ACTIVE_TAB_STORAGE_KEY,
  DEFAULT_TAB,
  GIFT_DISMISSED_STORAGE_PREFIX,
  THEME_META_COLORS,
  THEME_STORAGE_KEY,
  VALID_SHELVES,
  VALID_TABS,
} from "../lib/constants";
import {
  formatRouteHash,
  getInitialRoute,
  parseRouteFromHash,
  tabFriendlyName,
} from "../lib/format";

/* ------------------------------------------------------------------ */
/* Small utilities                                                      */
/* ------------------------------------------------------------------ */

export type TabName = ValidTab;

/** Toast copy mirrors the legacy 3s auto-dismiss. */
export const TOAST_DURATION_MS = 3000;

/** Longer toast window when an interactive Undo action is offered. */
export const TOAST_UNDO_DURATION_MS = 7000;

/** Change-request modal polling cadence (legacy: `setInterval(..., 6000)`). */
export const CHANGE_REQUEST_POLL_INTERVAL_MS = 6000;

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function readStorage(key: string): string | null {
  try {
    return typeof localStorage === "undefined" ? null : localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(key, value);
  } catch {
    // Private browsing / storage disabled — state still updates.
  }
}

function removeStorage(key: string): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.removeItem(key);
  } catch {
    // ignore
  }
}

function storedShelfForHash(): string {
  const saved = readStorage(ACTIVE_SHELF_STORAGE_KEY);
  return saved && VALID_SHELVES.has(saved as ValidShelf) ? saved : "all";
}

/* ------------------------------------------------------------------ */
/* Routing                                                              */
/* ------------------------------------------------------------------ */

/** Currently visible top-level tab. */
export const activeTab = signal<TabName>(getInitialRoute().tab);

export interface TabLoadContext {
  tab: TabName;
  /** Only set when navigating to (or within) the shelves tab. */
  shelf: string | null;
  /** Only set when navigating to the discover tab with an explicit mode. */
  discoverMode?: DiscoverMode | null;
}

export type TabLoadHook = (context: TabLoadContext) => void | Promise<void>;

const tabLoadHooks = new Map<TabName, Set<TabLoadHook>>();

/**
 * Register a loader for a tab (Wave 4 typically wires these once at boot, or
 * calls `initStateLayer()` from `state/index.ts` for the defaults).
 * Returns a disposer.
 */
export function registerTabLoadHook(tab: TabName, hook: TabLoadHook): () => void {
  let hooks = tabLoadHooks.get(tab);
  if (!hooks) {
    hooks = new Set();
    tabLoadHooks.set(tab, hooks);
  }
  hooks.add(hook);
  return () => {
    hooks?.delete(hook);
  };
}

function runTabLoadHooks(
  tab: TabName,
  shelf: string | null,
  discoverMode: DiscoverMode | null = null,
): void {
  const hooks = tabLoadHooks.get(tab);
  if (!hooks) return;
  for (const hook of Array.from(hooks)) {
    try {
      const result = hook({ tab, shelf, discoverMode });
      if (result && typeof (result as Promise<void>).catch === "function") {
        (result as Promise<void>).catch((err) => console.error(err));
      }
    } catch (err) {
      console.error(err);
    }
  }
}

export interface SwitchTabOptions {
  /** Rewrite `window.location.hash` (default true, matching legacy). */
  updateHistory?: boolean;
  /** Use `history.replaceState` instead of `pushState`. */
  replace?: boolean;
  /** Scroll to the top after switching (default true). */
  scrollTop?: boolean;
  /** Skip registered tab-load hooks (used during boot then loaded explicitly). */
  skipLoad?: boolean;
  /** Shelf to select when entering the shelves tab. */
  shelf?: string | null;
  /** Discover mode to select when entering the discover tab. */
  discoverMode?: DiscoverMode | null;
}

let lastAppliedHash = "";

/** Keep the routing hash guard in sync after programmatic history updates. */
export function syncLastAppliedHash(hash?: string): void {
  if (typeof window === "undefined") return;
  lastAppliedHash = hash ?? window.location.hash;
}

/**
 * Switch the visible tab, persist it, sync the route hash, and run the tab's
 * load hooks.
 */
export function switchTab(target: TabName | string, opts: SwitchTabOptions = {}): void {
  const {
    updateHistory = true,
    replace = false,
    scrollTop = true,
    skipLoad = false,
    shelf = null,
    discoverMode = null,
  } = opts;

  const nextTab: TabName = VALID_TABS.has(target as ValidTab)
    ? (target as TabName)
    : DEFAULT_TAB;

  activeTab.value = nextTab;
  writeStorage(ACTIVE_TAB_STORAGE_KEY, nextTab);

  if (typeof document !== "undefined") {
    document.body.classList.toggle("swipe-home-active", nextTab === "swipe");
    document.documentElement.removeAttribute("data-initial-tab");
  }

  if (updateHistory && typeof window !== "undefined") {
    const hashShelf = nextTab === "shelves" ? (shelf ?? storedShelfForHash()) : "all";
    const nextHash = formatRouteHash(
      nextTab,
      hashShelf,
      nextTab === "discover" ? discoverMode : null,
    );
    if (window.location.hash !== nextHash) {
      if (replace) {
        window.history.replaceState(null, "", nextHash);
      } else {
        window.history.pushState(null, "", nextHash);
      }
    }
    lastAppliedHash = window.location.hash;
  }

  if (scrollTop && typeof window !== "undefined" && window.scrollY > 0) {
    window.scrollTo({ top: 0 });
  }

  if (!skipLoad) {
    runTabLoadHooks(
      nextTab,
      nextTab === "shelves" ? shelf : null,
      nextTab === "discover" ? discoverMode : null,
    );
  }
}

export interface InitRoutingOptions {
  /** Load the initial tab's data immediately (default true). */
  load?: boolean;
}

/**
 * Adopt the hash / stored tab as the initial route and keep the app in sync
 * with back/forward navigation. Returns a cleanup function.
 */
export function initRouting(opts: InitRoutingOptions = {}): () => void {
  if (typeof window === "undefined") return () => {};

  const initial = getInitialRoute();
  const initialShelf = initial.tab === "shelves" ? initial.shelf : null;
  const initialDiscoverMode =
    initial.tab === "discover" ? initial.discoverMode : null;

  switchTab(initial.tab, {
    replace: true,
    scrollTop: false,
    skipLoad: true,
    shelf: initialShelf,
    discoverMode: initialDiscoverMode,
  });

  lastAppliedHash = window.location.hash;

  const syncFromLocation = (): void => {
    if (window.location.hash === lastAppliedHash) return;
    lastAppliedHash = window.location.hash;

    const route = parseRouteFromHash();
    const target: TabName = route?.tab ?? "swipe";
    const shelf = target === "shelves" ? (route?.shelf ?? "all") : null;
    const discoverMode =
      target === "discover" ? (route?.discoverMode ?? "mood") : null;
    switchTab(target, { updateHistory: false, shelf, discoverMode });
  };

  window.addEventListener("popstate", syncFromLocation);
  window.addEventListener("hashchange", syncFromLocation);

  if (opts.load !== false) {
    runTabLoadHooks(initial.tab, initialShelf, initialDiscoverMode);
  }

  return () => {
    window.removeEventListener("popstate", syncFromLocation);
    window.removeEventListener("hashchange", syncFromLocation);
  };
}

/* ------------------------------------------------------------------ */
/* Theme                                                                */
/* ------------------------------------------------------------------ */

/**
 * Reader-facing theme choice. `auto` follows the device (the legacy app called
 * this `"device"` in localStorage — still accepted on read and written on save
 * so the pre-paint script in `index.html` keeps working).
 */
export type ThemePreference = "auto" | "light" | "dark";

function readThemePreference(): ThemePreference {
  const saved = readStorage(THEME_STORAGE_KEY);
  if (saved === "light" || saved === "dark") return saved;
  return "auto";
}

function systemTheme(): ResolvedTheme {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return "light";
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

/** Live device colour-scheme, kept current by `initThemeListener()`. */
const systemColorScheme = signal<ResolvedTheme>(systemTheme());

export const themePreference = signal<ThemePreference>(readThemePreference());

/** The theme actually painted right now (`auto` resolved against the device). */
export const resolvedTheme = computed<ResolvedTheme>(() => {
  if (themePreference.value === "light" || themePreference.value === "dark") {
    return themePreference.value;
  }
  return systemColorScheme.value;
});

function syncThemeDocument(theme: ResolvedTheme): void {
  if (typeof document === "undefined") return;
  document.documentElement.dataset.theme = theme;
  const meta = document.getElementById("theme-color-meta");
  if (meta) meta.setAttribute("content", THEME_META_COLORS[theme]);
}

export interface ApplyThemeOptions {
  /** Persist to `localStorage` (default true, matching legacy). */
  persist?: boolean;
}

/** Apply a theme immediately; `auto` keeps following the device. */
export function applyTheme(pref: ThemePreference, opts: ApplyThemeOptions = {}): void {
  const normalized: ThemePreference =
    pref === "light" || pref === "dark" ? pref : "auto";
  const { persist = true } = opts;

  if (persist) {
    writeStorage(THEME_STORAGE_KEY, normalized === "auto" ? "device" : normalized);
  }

  themePreference.value = normalized;
  syncThemeDocument(resolvedTheme.value);
}

/**
 * Legacy header toggle: flips between explicit light and dark based on what is
 * currently painted (so tapping while on `auto` picks the opposite explicit
 * theme rather than cycling back to auto).
 */
export function cycleTheme(): ResolvedTheme {
  const next: ThemePreference = resolvedTheme.value === "dark" ? "light" : "dark";
  applyTheme(next);
  return next;
}

/**
 * Watch the OS colour scheme and cross-tab theme changes, painting the current
 * theme. Returns a cleanup function.
 */
export function initThemeListener(): () => void {
  if (typeof window === "undefined") return () => {};

  syncThemeDocument(resolvedTheme.value);

  const mq =
    typeof window.matchMedia === "function"
      ? window.matchMedia("(prefers-color-scheme: dark)")
      : null;

  const onSystemChange = (event: MediaQueryListEvent): void => {
    systemColorScheme.value = event.matches ? "dark" : "light";
    if (themePreference.value === "auto") {
      syncThemeDocument(resolvedTheme.value);
    }
  };

  if (mq) {
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", onSystemChange);
    } else if (typeof mq.addListener === "function") {
      mq.addListener(onSystemChange);
    }
  }

  const onStorage = (event: StorageEvent): void => {
    if (event.key !== THEME_STORAGE_KEY && event.key !== null) return;
    themePreference.value = readThemePreference();
    syncThemeDocument(resolvedTheme.value);
  };
  window.addEventListener("storage", onStorage);

  return () => {
    if (mq) {
      if (typeof mq.removeEventListener === "function") {
        mq.removeEventListener("change", onSystemChange);
      } else if (typeof mq.removeListener === "function") {
        mq.removeListener(onSystemChange);
      }
    }
    window.removeEventListener("storage", onStorage);
  };
}

/* ------------------------------------------------------------------ */
/* Toast                                                                */
/* ------------------------------------------------------------------ */

export interface ToastAction {
  label: string;
  pendingLabel?: string;
  onClick: () => void | Promise<void>;
}

export interface ToastOptions {
  durationMs?: number;
  action?: ToastAction | null;
}

export interface ToastState {
  /** Raw message; renderers prefix errors with `! ` like the legacy UI. */
  message: string;
  isError: boolean;
  visible: boolean;
  action: ToastAction | null;
  actionPending: boolean;
}

export const toastState = signal<ToastState>({
  message: "",
  isError: false,
  visible: false,
  action: null,
  actionPending: false,
});

let toastTimer: ReturnType<typeof setTimeout> | null = null;
let toastGeneration = 0;

function clearToastTimer(): void {
  if (toastTimer !== null) {
    clearTimeout(toastTimer);
    toastTimer = null;
  }
}

/** Show a transient toast, auto-hiding after `TOAST_DURATION_MS` (or `durationMs`). */
export function showToast(
  msg: string,
  isError = false,
  options?: ToastOptions,
): void {
  clearToastTimer();
  const gen = ++toastGeneration;
  const action = options?.action ?? null;
  const duration =
    options?.durationMs ?? (action ? TOAST_UNDO_DURATION_MS : TOAST_DURATION_MS);

  toastState.value = {
    message: String(msg ?? ""),
    isError,
    visible: true,
    action,
    actionPending: false,
  };
  toastTimer = setTimeout(() => {
    toastTimer = null;
    if (toastGeneration !== gen) return;
    toastState.value = {
      ...toastState.value,
      visible: false,
      action: null,
      actionPending: false,
    };
  }, duration);
}

/** Run the active toast's action (e.g. Undo) while preventing double-clicks. */
export async function triggerToastAction(): Promise<void> {
  const current = toastState.value;
  if (!current.visible || !current.action || current.actionPending) return;

  const gen = toastGeneration;
  const action = current.action;
  clearToastTimer();
  toastState.value = { ...current, actionPending: true };

  try {
    await action.onClick();
  } finally {
    if (toastGeneration === gen) {
      hideToast();
    }
  }
}

/** Hide the toast early (e.g. a manual close button). */
export function hideToast(): void {
  clearToastTimer();
  toastGeneration += 1;
  toastState.value = {
    ...toastState.value,
    visible: false,
    action: null,
    actionPending: false,
  };
}

/* ------------------------------------------------------------------ */
/* Reader settings, header stats & gift note                            */
/* ------------------------------------------------------------------ */

export const readerSettings = signal<ReaderSettings | null>(null);

/** Total books in the library, shown next to the nav. */
export const navCount = signal<number>(0);

/** Latest taste-profile snapshot from `refreshHeaderStats` / ProfileView. */
export const latestProfile = signal<TasteProfileResponse | null>(null);

export const giftDismissed = signal<boolean>(false);

let loadSettingsInFlight: Promise<ReaderSettings | null> | null = null;
let clippingBootLoaded = false;

/** localStorage key for the reader's current dedication note. */
export function giftDismissedStorageKey(giftNote: string): string {
  return `${GIFT_DISMISSED_STORAGE_PREFIX}${String(giftNote ?? "").slice(0, 40)}`;
}

/**
 * Load reader settings (also personalizes Release Radar copy via
 * `readerSettings.admin_name`). Deduplicates concurrent calls and loads the
 * Random Clipping once on initial boot.
 */
export async function loadSettings(): Promise<ReaderSettings | null> {
  if (loadSettingsInFlight) return loadSettingsInFlight;

  loadSettingsInFlight = (async () => {
    try {
      const settings = await apiClient.settings.get();
      readerSettings.value = settings;
      giftDismissed.value = settings.gift_note
        ? Boolean(readStorage(giftDismissedStorageKey(settings.gift_note)))
        : false;
      if (!clippingBootLoaded) {
        clippingBootLoaded = true;
        void loadRandomClipping();
      }
      return settings;
    } catch (err) {
      console.error(err);
      return null;
    } finally {
      loadSettingsInFlight = null;
    }
  })();

  return loadSettingsInFlight;
}

/** Refresh the header book count and shared profile snapshot. */
export async function refreshHeaderStats(): Promise<number | null> {
  try {
    const profile = await apiClient.profile.get();
    latestProfile.value = profile;
    const total = Number(profile.stats?.total_books || 0);
    navCount.value = total;
    return total;
  } catch {
    return null;
  }
}

/** Fold the dedication note away (persisted per note text). */
export function dismissGiftCard(): void {
  const note = readerSettings.value?.gift_note ?? "";
  if (note) writeStorage(giftDismissedStorageKey(note), "1");
  giftDismissed.value = true;
  showToast("Note folded away — you can reopen it anytime from Taste Profile.");
}

/** Re-open the dedication note (Taste Profile "show again" affordance). */
export function restoreGiftCard(): void {
  const note = readerSettings.value?.gift_note ?? "";
  if (note) removeStorage(giftDismissedStorageKey(note));
  giftDismissed.value = false;
}

/* ------------------------------------------------------------------ */
/* Random clipping                                                      */
/* ------------------------------------------------------------------ */

export const clipping = signal<ClippingResponse | null>(null);
export const clippingDismissed = signal<boolean>(false);
export const clippingLoading = signal<boolean>(false);

export interface LoadRandomClippingOptions {
  /** Skip the currently displayed clipping (the "next quote" action). */
  excludeId?: number | null;
  /** Fetch even if the reader dismissed it this visit. */
  force?: boolean;
}

/**
 * Fetch a random Kindle highlight. Respects the reader's
 * `show_random_clipping` setting and the per-visit dismiss, so it is safe to
 * call from boot after `loadSettings()`.
 */
export async function loadRandomClipping(
  opts: LoadRandomClippingOptions = {},
): Promise<ClippingResponse | null> {
  const { excludeId = null, force = false } = opts;

  if (!force) {
    if (readerSettings.value?.show_random_clipping === false) {
      clipping.value = null;
      return null;
    }
    if (clippingDismissed.value) {
      clipping.value = null;
      return null;
    }
  }

  clippingLoading.value = true;
  try {
    const data = await apiClient.clippings.random(excludeId);
    clipping.value = data.clipping ? data : null;
    return clipping.value;
  } catch {
    clipping.value = null;
    return null;
  } finally {
    clippingLoading.value = false;
  }
}

/** Hide the clipping card for this visit. */
export function dismissClippingCard(): void {
  clippingDismissed.value = true;
  clipping.value = null;
}

/* ------------------------------------------------------------------ */
/* Modals                                                               */
/* ------------------------------------------------------------------ */

export const addBookModalOpen = signal<boolean>(false);
export const saveMoodModalOpen = signal<boolean>(false);
export const changeRequestModalOpen = signal<boolean>(false);
export const releaseRadarModalOpen = signal<boolean>(false);

export function openAddBookModal(): void {
  addBookModalOpen.value = true;
}

export function closeAddBookModal(): void {
  addBookModalOpen.value = false;
}

export function openSaveMoodModal(): void {
  saveMoodModalOpen.value = true;
}

export function closeSaveMoodModal(): void {
  saveMoodModalOpen.value = false;
}

export interface BookDetailState {
  open: boolean;
  book: Book | null;
  /** Optional section anchor, e.g. `"words"` (legacy `focusWords`). */
  scrollTo?: string;
}

export const bookDetailState = signal<BookDetailState>({
  open: false,
  book: null,
});

/** True when the modal was opened by finishing a book (rate & reflect copy). */
export const bookDetailJustFinished = signal<boolean>(false);

export interface OpenBookDetailOptions {
  /** Section to reveal, e.g. `"words"`. */
  scrollTo?: string;
  /** Opened right after marking the book read. */
  justFinished?: boolean;
}

export function openBookDetail(book: Book, opts: OpenBookDetailOptions = {}): void {
  bookDetailState.value = { open: true, book, scrollTo: opts.scrollTo };
  bookDetailJustFinished.value = Boolean(opts.justFinished);
}

export function closeBookDetail(): void {
  bookDetailState.value = { open: false, book: null };
  bookDetailJustFinished.value = false;
}

/* ------------------------------------------------------------------ */
/* Release Radar                                                        */
/* ------------------------------------------------------------------ */

export const releaseAlerts = signal<ReleaseAlert[]>([]);
export const releaseUnreadCount = signal<number>(0);
export const releaseLastCheckedAt = signal<string>("");
export const releaseLoading = signal<boolean>(false);
export const releaseChecking = signal<boolean>(false);

/** Load the radar list and unread badge without scanning providers. */
export async function loadReleaseAlerts(): Promise<ReleaseRadarResponse | null> {
  releaseLoading.value = true;
  try {
    const data = await apiClient.releases.list();
    releaseAlerts.value = Array.isArray(data.alerts) ? data.alerts : [];
    releaseLastCheckedAt.value = data.last_checked_at || "";
    releaseUnreadCount.value = Number(data.unread_count || 0);
    return data;
  } catch {
    return null;
  } finally {
    releaseLoading.value = false;
  }
}

/** Poll Hardcover for new series installments / author releases. */
export async function checkReleases(): Promise<ReleaseCheckResponse | null> {
  releaseChecking.value = true;
  try {
    const res = await apiClient.releases.check();
    releaseAlerts.value = Array.isArray(res.alerts) ? res.alerts : [];
    releaseLastCheckedAt.value = res.last_checked_at || "";
    releaseUnreadCount.value = Number(res.unread_count || 0);

    if (res.new_alerts > 0) {
      showToast(`Found ${res.new_alerts} new release${res.new_alerts === 1 ? "" : "s"}!`);
    } else {
      showToast(
        `Checked ${res.checked_series} series & ${res.checked_authors} authors — all caught up!`,
      );
    }
    return res;
  } catch (err) {
    showToast(errorMessage(err), true);
    return null;
  } finally {
    releaseChecking.value = false;
  }
}

/** Clear the unread badge when the reader opens the radar. */
export async function markReleasesSeen(): Promise<MarkSeenResponse | null> {
  try {
    const res = await apiClient.releases.markSeen();
    releaseUnreadCount.value = Number(res.unread_count || 0);
    return res;
  } catch {
    return null;
  }
}

/** Dismiss a single alert and drop it from the list. */
export async function dismissReleaseAlert(alertId: number): Promise<boolean> {
  try {
    await apiClient.releases.dismiss(alertId);
    releaseAlerts.value = releaseAlerts.value.filter((alert) => alert.id !== alertId);
    return true;
  } catch (err) {
    showToast(errorMessage(err), true);
    return false;
  }
}

/** Add an alert's book to the TBR shelf and drop the alert. */
export async function addReleaseToTbr(
  alertId: number,
): Promise<AddReleaseToTbrResponse | null> {
  try {
    const res = await apiClient.releases.addToTbr(alertId);
    showToast(`Added "${res.book.title}" to To Be Read!`);
    releaseAlerts.value = releaseAlerts.value.filter((alert) => alert.id !== alertId);
    void refreshHeaderStats();
    return res;
  } catch (err) {
    showToast(errorMessage(err), true);
    return null;
  }
}

/** Open the radar, load it, then clear the unread badge like the legacy UI. */
export function openReleaseRadarModal(): void {
  releaseRadarModalOpen.value = true;
  void loadReleaseAlerts().then(() => {
    if (releaseUnreadCount.value > 0) void markReleasesSeen();
  });
}

export function closeReleaseRadarModal(): void {
  releaseRadarModalOpen.value = false;
}

/* ------------------------------------------------------------------ */
/* Change Requests (T3 Code)                                            */
/* ------------------------------------------------------------------ */

export const changeRequestStatus = signal<ChangeRequestStatus | null>(null);
export const changeRequests = signal<ChangeRequest[]>([]);
export const changeRequestsLoading = signal<boolean>(false);

let changeReqPollTimer: ReturnType<typeof setInterval> | null = null;

/** Refresh the T3 bridge health pill. */
export async function loadChangeRequestStatus(): Promise<ChangeRequestStatus | null> {
  try {
    const status = await apiClient.changeRequests.status();
    changeRequestStatus.value = status;
    return status;
  } catch (err) {
    changeRequestStatus.value = {
      configured: false,
      reachable: false,
      detail: errorMessage(err),
    };
    return null;
  }
}

export interface LoadChangeRequestsOptions {
  /** Ask the bridge to refresh thread state first. */
  refresh?: boolean;
  /** Suppress the error toast (background polling). */
  quiet?: boolean;
  limit?: number;
}

/**
 * Load the reader's change requests and keep polling while any request is
 * still being worked on (auto-starts/stops exactly like the legacy renderer).
 */
export async function loadChangeRequests(
  opts: LoadChangeRequestsOptions = {},
): Promise<ChangeRequest[]> {
  const { refresh = false, quiet = false, limit } = opts;
  if (!quiet) changeRequestsLoading.value = true;

  try {
    const items = await apiClient.changeRequests.list({ refresh, limit });
    changeRequests.value = Array.isArray(items) ? items : [];

    const hasActive = changeRequests.value.some((item) =>
      ACTIVE_CHANGE_STATUSES.has(item.status),
    );
    if (hasActive) {
      startChangeReqPolling();
    } else {
      stopChangeReqPolling();
    }
    return changeRequests.value;
  } catch (err) {
    if (!quiet) showToast(errorMessage(err), true);
    return changeRequests.value;
  } finally {
    if (!quiet) changeRequestsLoading.value = false;
  }
}

/** Poll every 6s while requests are active. */
export function startChangeReqPolling(): void {
  stopChangeReqPolling();
  changeReqPollTimer = setInterval(() => {
    if (!changeRequestModalOpen.value) {
      stopChangeReqPolling();
      return;
    }
    const hasActive = changeRequests.value.some((item) =>
      ACTIVE_CHANGE_STATUSES.has(item.status),
    );
    if (!hasActive) {
      stopChangeReqPolling();
      return;
    }
    void loadChangeRequests({ refresh: true, quiet: true });
  }, CHANGE_REQUEST_POLL_INTERVAL_MS);
}

export function stopChangeReqPolling(): void {
  if (changeReqPollTimer !== null) {
    clearInterval(changeReqPollTimer);
    changeReqPollTimer = null;
  }
}

/** Open the Request a Change modal (the modal effect primes status + list). */
export function openChangeRequestModal(): void {
  changeRequestModalOpen.value = true;
}

export function closeChangeRequestModal(): void {
  changeRequestModalOpen.value = false;
  stopChangeReqPolling();
}

/** Submit a new change request, tagged with the current tab name. */
export async function createChangeRequest(
  description: string,
): Promise<ChangeRequest | null> {
  const text = description.trim();
  if (text.length < 3) {
    showToast("Please describe what you'd like changed.", true);
    return null;
  }

  try {
    const created = await apiClient.changeRequests.create({
      description: text,
      page_context: tabFriendlyName(activeTab.value),
    });
    if (created.status === "pending_approval") {
      const adminName = readerSettings.value?.admin_name?.trim() || "the admin";
      showToast(`Wish sent to ${adminName} for approval!`);
    } else {
      showToast("Sent to T3 Code! It'll update FOIR once ready.");
    }
    await loadChangeRequests({ refresh: false, quiet: true });
    return created;
  } catch (err) {
    showToast(errorMessage(err), true);
    return null;
  }
}

/** Send a follow-up message on an existing request thread. */
export async function followUpChangeRequest(
  requestId: number,
  message: string,
): Promise<ChangeRequest | null> {
  const text = message.trim();
  if (!text) return null;

  try {
    const updated = await apiClient.changeRequests.followUp(requestId, { message: text });
    showToast("Follow-up sent to T3 Code!");
    await loadChangeRequests({ refresh: false, quiet: true });
    return updated;
  } catch (err) {
    showToast(errorMessage(err), true);
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* Paired devices                                                       */
/* ------------------------------------------------------------------ */

export const pairedDevices = signal<PairedDevice[]>([]);
/** Full `/api/auth/devices` payload for the status copy + current device id. */
export const pairedDevicesInfo = signal<AuthDevicesResponse | null>(null);
export const pairedDevicesLoading = signal<boolean>(false);
export const pairedDevicesError = signal<string>("");

export async function loadPairedDevices(): Promise<AuthDevicesResponse | null> {
  pairedDevicesLoading.value = true;
  pairedDevicesError.value = "";
  try {
    const data = await apiClient.auth.devices();
    pairedDevicesInfo.value = data;
    pairedDevices.value = Array.isArray(data.devices) ? data.devices : [];
    return data;
  } catch (err) {
    pairedDevicesError.value = errorMessage(err);
    return null;
  } finally {
    pairedDevicesLoading.value = false;
  }
}

/** Revoke one paired device, then refresh the list. */
export async function revokePairedDevice(deviceId: number): Promise<boolean> {
  try {
    await apiClient.auth.deleteDevice(deviceId);
    showToast("Device revoked.");
    await loadPairedDevices();
    return true;
  } catch (err) {
    showToast(errorMessage(err), true);
    return false;
  }
}
