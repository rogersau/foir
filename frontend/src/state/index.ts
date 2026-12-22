/**
 * State barrel for Wave 3 (components) and Wave 4 (views/modals).
 *
 * ```ts
 * import { activeTab, books, switchTab, loadShelves } from "../state";
 * ```
 *
 * All exports are collision-free across the four modules. `initStateLayer()`
 * and `registerDefaultTabLoadHooks()` are optional boot helpers; call
 * `initStateLayer()` once before rendering to wire theme + routing and (by
 * default) the swipe/shelves/discover/settings tab loaders.
 */

import {
  initRouting,
  initThemeListener,
  loadReleaseAlerts,
  loadSettings,
  refreshHeaderStats,
  registerTabLoadHook,
} from "./app";
import { loadShelves, setActiveShelf } from "./shelves";
import {
  loadRecommendationHistory,
  loadSavedMoods,
  loadTropeCounts,
  resumeActiveRecommendationJob,
  setDiscoverMode,
} from "./discover";
import { ensureSwipeDeckLoaded } from "./swipe";
import { loadWatchlist } from "./watchlist";
import { initOfflineReaderLifecycle } from "./reader";

export * from "./app";
export * from "./shelves";
export * from "./discover";
export * from "./swipe";
export * from "./shared";
export * from "./watchlist";
export * from "./reader";
export * from "./buddy";

/**
 * Wire the default tab loaders used by the legacy app:
 * - swipe → ensure a deck exists
 * - shelves → select the requested shelf, then fetch books/series/tags
 * - discover → saved moods, trope counts, recommendation history
 * - settings → reader settings (which also fetches the random clipping)
 *
 * Returns a disposer that removes every hook.
 */
export function registerDefaultTabLoadHooks(): () => void {
  const disposers = [
    registerTabLoadHook("swipe", () => {
      ensureSwipeDeckLoaded();
    }),
    registerTabLoadHook("shelves", ({ shelf }) => {
      if (shelf) {
        setActiveShelf(shelf, { updateUrl: false, reload: false });
      }
      void loadShelves();
    }),
    registerTabLoadHook("discover", ({ discoverMode }) => {
      if (discoverMode) {
        setDiscoverMode(discoverMode, { updateUrl: false });
      }
      void loadSavedMoods();
      void loadTropeCounts();
      void loadRecommendationHistory();
    }),
  ];

  return () => {
    for (const dispose of disposers) dispose();
  };
}

export interface InitStateLayerOptions {
  /** Register the default tab loaders (default true). */
  registerDefaultHooks?: boolean;
  /** Load the initial tab immediately (default true). */
  loadInitialTab?: boolean;
}

let stateLayerInitialized = false;

/**
 * One-call boot helper: install the theme listener, routing listeners, and
 * default tab loaders. Safe to call once per page; returns a cleanup function.
 */
export function initStateLayer(opts: InitStateLayerOptions = {}): () => void {
  if (stateLayerInitialized) return () => {};

  const { registerDefaultHooks = true, loadInitialTab = true } = opts;
  stateLayerInitialized = true;

  const cleanups: Array<() => void> = [
    initThemeListener(),
    initOfflineReaderLifecycle(),
  ];
  if (registerDefaultHooks) cleanups.push(registerDefaultTabLoadHooks());
  cleanups.push(initRouting({ load: loadInitialTab }));

  // Legacy boot fetches that are not tied to a single tab: reader settings
  // (also loads the Random Clipping + gift-note state), header count, release
  // badge, and any in-flight recommendation job from a previous visit.
  void loadSettings();
  void refreshHeaderStats();
  void loadReleaseAlerts();
  void loadWatchlist();
  void resumeActiveRecommendationJob();

  return () => {
    for (const cleanup of cleanups) cleanup();
    stateLayerInitialized = false;
  };
}
