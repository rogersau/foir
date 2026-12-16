/**
 * Mood Swipe state: the swipe deck, decisions/undo, pinned & vetoed tropes,
 * TBR quick-saves, mood synthesis, and the "top matches" recommendation job.
 *
 * The deck is stored as an append-only array plus `swipeIndex` (the active
 * card). That keeps undo trivial and lets Wave 3 prefetch more cards without
 * shifting items. Components should render `activeSwipeCard` / `peekSwipeCard`
 * rather than indexing `swipeDeck` themselves.
 *
 * Behaviour preserved from `app/static/app.js` (lines 4688–6195):
 * - swipe decisions yes/no/super/skip-read, undo stack, 3-card prefetch
 * - pinned/vetoed trope cycling (boost → avoid → neutral)
 * - super likes auto-save to TBR; skip-read auto-saves to Read
 * - synthesize → top-match recommendation job polling (950ms, 15 retries)
 * - doom-scroll append batches capped by `MAX_AUTO_DOOM_SCROLL_BATCHES`
 */

import { computed, signal } from "@preact/signals";

import apiClient, { ApiError } from "../api/client";
import type {
  Book,
  BookCreate,
  DiscoveryDial,
  Recommendation,
  RecommendationJob,
  RecommendationRequest,
  SavedMood,
  SwipeCard,
  SwipeDeckRequest,
  SwipeDecision,
  SwipeMode,
  SwipeSynthesizeResponse,
  SwipeVote,
} from "../api/types";
import {
  MAX_AUTO_DOOM_SCROLL_BATCHES,
  SWIPE_DECK_PREFETCH_THRESHOLD,
  SWIPE_MATCH_MAX_POLL_FAILURES,
  SWIPE_MIN_VOTES,
} from "../lib/constants";
import { formatElapsed, normTitleKey } from "../lib/format";
import { activeTab, readerSettings, refreshHeaderStats, showToast, switchTab } from "./app";
import {
  loadRecommendationHistory,
  loadSavedMoods,
  saveRecommendationToShelf,
  type RecommendationShelfTarget,
} from "./discover";

/** A swipe decision, or the "already read" shortcut that skips voting. */
export type SwipeHistoryDecision = SwipeDecision | "skip-read";

export interface SwipeHangoverBook {
  id: number;
  title: string;
  author: string;
}

export interface SwipeHistoryEntry {
  card: SwipeCard;
  decision: SwipeHistoryDecision;
  mode?: SwipeMode;
  createdBookPromise?: Promise<Book | null>;
  cancelSuperFetch?: () => void;
}

export type SwipeTropePreference = "boost" | "avoid";

/** Swipe match job polling cadence (legacy: 950ms / 850–900ms first poll). */
const SWIPE_MATCH_POLL_INTERVAL_MS = 950;
const SWIPE_MATCH_RETRY_MS = 1600;
const SWIPE_MATCH_FIRST_POLL_MS = 850;
const SWIPE_MATCH_APPEND_FIRST_POLL_MS = 900;

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/* ------------------------------------------------------------------ */
/* Signals                                                              */
/* ------------------------------------------------------------------ */

/** Whether the deck draws from discovery or the reader's own TBR shelf. */
export const swipeMode = signal<SwipeMode>("discover");
/** Discovery Dial mixture forwarded to the deck and top-match requests. */
export const swipeDiscoveryDial = signal<DiscoveryDial>("balanced");
/** Optional "book hangover" seed: recommend books like this one. */
export const swipeHangoverBook = signal<SwipeHangoverBook | null>(null);
/** Tonight's picked winner in TBR Swipe mode / "Pick One for Me". */
export const swipeTbrPickedCard = signal<SwipeCard | null>(null);
/** Whether the TBR shortlist drawer is open. */
export const swipeTbrShortlistOpen = signal<boolean>(false);

/** Full deck, including already-swiped cards (see `swipeIndex`). */
export const swipeDeck = signal<SwipeCard[]>([]);
/** Index of the active card inside `swipeDeck`. */
export const swipeIndex = signal<number>(0);

export const swipeLoading = signal<boolean>(false);
export const swipePrefetching = signal<boolean>(false);
export const swipeWarning = signal<string>("");

/** Ordered decisions (undo stack of decisions + cards). */
export const swipeHistory = signal<SwipeHistoryEntry[]>([]);

export const swipeTropePrefs = signal<Record<string, SwipeTropePreference>>({});
export const swipeCardFlipped = signal<boolean>(false);
export const swipeRibbonExpanded = signal<boolean>(false);

/** Titles already saved to TBR from the deck (prevents duplicate quick-saves). */
export const swipeSavedToTbrTitles = signal<ReadonlySet<string>>(new Set<string>());

/* Synthesized mood */
export const swipeSynthesized = signal<SwipeSynthesizeResponse | null>(null);
export const swipeSynthesizing = signal<boolean>(false);

/* Editable fields on the synthesized-mood result card */
export const swipeMatchName = signal<string>("");
export const swipeMoodPrompt = signal<string>("");
export const swipeMoodSpice = signal<string>("any");
export const swipeMoodLength = signal<string>("any");

/* Top-match recommendation job */
export const swipeMatchJob = signal<RecommendationJob | null>(null);
export const swipeMatchRecs = signal<Recommendation[]>([]);
export const swipeMatchLoading = signal<boolean>(false);
export const swipeMatchLoadingMore = signal<boolean>(false);
export const swipeMatchStatus = signal<string>("");
export const swipeMatchError = signal<string>("");
export const swipeMatchAutoBatches = signal<number>(0);
export const swipeMatchExhausted = signal<boolean>(false);
/** Roman-numeral page number for append batches (starts at 1). */
export const swipeMatchBatchCount = signal<number>(1);
export const swipeMatchRecommendationId = signal<number | null>(null);
export const swipeMatchPayload = signal<RecommendationRequest | null>(null);
export const swipeMatchElapsedText = signal<string>("");

/** True while the active match job is enriching covers/sources. */
export const swipeMatchEnriching = computed<boolean>(
  () => swipeMatchJob.value?.status === "enriching",
);

/** True while any match job is queued/running/enriching. */
export const swipeMatchActive = computed<boolean>(() => {
  const status = swipeMatchJob.value?.status;
  return status === "queued" || status === "running" || status === "enriching";
});

/* ------------------------------------------------------------------ */
/* Computed helpers                                                     */
/* ------------------------------------------------------------------ */

/** The card currently on top of the deck. */
export const activeSwipeCard = computed<SwipeCard | null>(
  () => swipeDeck.value[swipeIndex.value] ?? null,
);

/** The card peeking out behind the active one. */
export const peekSwipeCard = computed<SwipeCard | null>(
  () => swipeDeck.value[swipeIndex.value + 1] ?? null,
);

/** Votes sent to the API (skip-read decisions are excluded). */
export const swipeVotes = computed<SwipeVote[]>(() =>
  swipeHistory.value.flatMap((entry): SwipeVote[] =>
    entry.decision === "skip-read"
      ? []
      : [
          {
            title: entry.card.title,
            author: entry.card.author || "",
            decision: entry.decision,
            tropes: entry.card.tropes || [],
            vibe: entry.card.vibe || "",
            spice_level: entry.card.spice_level || "",
          },
        ],
  ),
);

export const swipeLiked = computed<SwipeCard[]>(() =>
  swipeHistory.value
    .filter((entry) => entry.decision === "yes")
    .map((entry) => entry.card),
);

export const swipeSuperLiked = computed<SwipeCard[]>(() =>
  swipeHistory.value
    .filter((entry) => entry.decision === "super")
    .map((entry) => entry.card),
);

/** Liked + super-liked, i.e. everything for the result-card "liked" drawer. */
export const swipeLikedOrSuper = computed<SwipeCard[]>(() =>
  swipeHistory.value
    .filter((entry) => entry.decision === "yes" || entry.decision === "super")
    .map((entry) => entry.card),
);

export const swipePassed = computed<SwipeCard[]>(() =>
  swipeHistory.value
    .filter((entry) => entry.decision === "no")
    .map((entry) => entry.card),
);

export const swipeAlreadyRead = computed<SwipeCard[]>(() =>
  swipeHistory.value
    .filter((entry) => entry.decision === "skip-read")
    .map((entry) => entry.card),
);

export const swipePinnedTropes = computed<string[]>(() =>
  Object.entries(swipeTropePrefs.value)
    .filter(([, pref]) => pref === "boost")
    .map(([trope]) => trope),
);

export const swipeVetoedTropes = computed<string[]>(() =>
  Object.entries(swipeTropePrefs.value)
    .filter(([, pref]) => pref === "avoid")
    .map(([trope]) => trope),
);

/** Total decisions made (including "already read"). */
export const swipeTotalDecisions = computed<number>(() => swipeHistory.value.length);

/** Likes + super likes, for the result-card stats line. */
export const swipeLikedCount = computed<number>(
  () =>
    swipeHistory.value.filter(
      (entry) => entry.decision === "yes" || entry.decision === "super",
    ).length,
);

/**
 * The bookmark ribbon unlocks after `SWIPE_MIN_VOTES` votes, or after one vote
 * when the reader has explicitly pinned/vetoed a trope.
 */
export const swipeCanReveal = computed<boolean>(() => {
  const votes = swipeVotes.value.length;
  const hasExplicit =
    swipePinnedTropes.value.length > 0 || swipeVetoedTropes.value.length > 0;
  return votes >= SWIPE_MIN_VOTES || (votes >= 1 && hasExplicit);
});

/* ------------------------------------------------------------------ */
/* Deck loading                                                         */
/* ------------------------------------------------------------------ */

/** Titles ever shown this session; sent as `exclude_titles`. */
const seenTitles = new Set<string>();
let deckPromise: Promise<void> | null = null;
let deckPromiseVersion = -1;
/**
 * Bumped whenever the swipe session context changes (mode, dial, seed,
 * reset). Late responses from older versions are discarded.
 */
let sessionVersion = 0;

/** Load the first deck if needed (safe to call on every swipe-tab activation). */
export function ensureSwipeDeckLoaded(): void {
  if (swipeSynthesized.value) return;
  if (activeSwipeCard.value || swipeLoading.value || swipePrefetching.value || deckPromise) {
    return;
  }
  void loadSwipeDeck({ initial: true });
}

export interface LoadSwipeDeckOptions {
  /** First deck for the session (clears the warning when the API is quiet). */
  initial?: boolean;
  /** Background prefetch once the queue runs low. */
  prefetch?: boolean;
}

/**
 * Fetch up to 6 cards, excluding every title already seen this session.
 * Concurrent calls share one request.
 */
export function loadSwipeDeck(opts: LoadSwipeDeckOptions = {}): Promise<void> {
  const version = sessionVersion;
  if (deckPromise && deckPromiseVersion === version) return deckPromise;
  if (deckPromiseVersion !== version) {
    deckPromise = null;
    deckPromiseVersion = -1;
  }

  const { initial = false, prefetch = false } = opts;

  if (prefetch) {
    swipePrefetching.value = true;
  } else if (!activeSwipeCard.value) {
    swipeLoading.value = true;
  }

  const mode = swipeMode.value;
  const request: SwipeDeckRequest = {
    votes: swipeVotes.value.map((vote) => ({
      title: vote.title,
      author: vote.author || "",
      decision: vote.decision,
      tropes: vote.tropes || [],
      vibe: vote.vibe || "",
      spice_level: vote.spice_level || "",
    })),
    pinned_tropes: swipePinnedTropes.value,
    vetoed_tropes: swipeVetoedTropes.value,
    exclude_titles: Array.from(seenTitles),
    mode,
    discovery_dial: swipeDiscoveryDial.value,
    seed_book_id:
      mode === "discover" ? (swipeHangoverBook.value?.id ?? null) : null,
    exclude_tbr: mode === "discover",
    count: mode === "discover" ? 6 : 10,
  };

  const promise = (async () => {
    try {
      const data = await apiClient.swipe.deck(request);
      if (version !== sessionVersion) return;

      if (data.warning) {
        swipeWarning.value = data.warning;
      } else if (initial) {
        swipeWarning.value = "";
      }

      const existing = new Set(
        swipeDeck.value.map((card) => normTitleKey(card.title)).filter(Boolean),
      );
      const fresh = (data.cards ?? []).filter((card) => {
        const key = normTitleKey(card.title);
        if (!key || seenTitles.has(card.title) || existing.has(key)) return false;
        existing.add(key);
        return true;
      });

      for (const card of fresh) {
        if (card.title) seenTitles.add(card.title);
      }
      swipeDeck.value = [...swipeDeck.value, ...fresh];
    } catch (err) {
      if (version !== sessionVersion) return;
      if (!prefetch) {
        showToast(errorMessage(err, "Couldn't load swipe cards."), true);
      }
    } finally {
      if (version === sessionVersion) {
        swipeLoading.value = false;
        swipePrefetching.value = false;
      }
      if (deckPromiseVersion === version) {
        deckPromise = null;
        deckPromiseVersion = -1;
      }
    }
  })();

  deckPromise = promise;
  deckPromiseVersion = version;
  return promise;
}

/* ------------------------------------------------------------------ */
/* Deck interactions                                                    */
/* ------------------------------------------------------------------ */

/**
 * Cycle a trope: unpicked → pinned (`♥` / boost) → vetoed (`×` / avoid) → unpicked.
 */
export function toggleSwipeTrope(trope: string): SwipeTropePreference | null {
  if (!trope) return null;

  const next: Record<string, SwipeTropePreference> = { ...swipeTropePrefs.value };
  let result: SwipeTropePreference | null = null;

  if (next[trope] === "boost") {
    next[trope] = "avoid";
    result = "avoid";
  } else if (next[trope] === "avoid") {
    delete next[trope];
  } else {
    next[trope] = "boost";
    result = "boost";
  }

  swipeTropePrefs.value = next;

  if (
    swipeMode.value === "discover" &&
    swipeVotes.value.length >= 1 &&
    swipeDeck.value.length - swipeIndex.value <= SWIPE_DECK_PREFETCH_THRESHOLD &&
    !swipeSynthesized.value
  ) {
    void loadSwipeDeck({ prefetch: true });
  }

  return result;
}

/** Flip the active jacket between front cover and back-cover blurb. */
export function toggleActiveCardFlip(): boolean {
  swipeCardFlipped.value = !swipeCardFlipped.value;
  return swipeCardFlipped.value;
}

export function toggleSwipeRibbon(): boolean {
  swipeRibbonExpanded.value = !swipeRibbonExpanded.value;
  return swipeRibbonExpanded.value;
}

const SUPER_FETCH_CANCEL_WINDOW_MS = 2500;

async function runSuperFetchForCard(
  card: SwipeCard,
  bookId: number | null,
): Promise<void> {
  try {
    const res = await apiClient.swipe.superFetch({
      book_id: bookId,
      title: card.title,
      author: card.author || "",
      isbn: card.isbn || "",
      cover_url: card.cover_url || "",
      description: card.blurb || "",
      published_year: card.published_year ?? null,
      page_count: card.page_count ?? null,
      tropes: card.tropes || [],
      series_name: card.series_name || "",
      series_position: card.series_position ?? null,
      series_total: card.series_total ?? null,
    });
    void refreshHeaderStats();

    if (res.has_epub && res.book?.id) {
      const targetBookId = res.book.id;
      const kindleReady =
        !readerSettings.value || readerSettings.value.kindle_configured !== false;
      const readyLabel =
        res.status === "linked_shared"
          ? `✓ Shared EPUB linked for "${card.title}"!`
          : `✓ EPUB ready for "${card.title}"!`;

      showToast(
        readyLabel,
        false,
        kindleReady
          ? {
              durationMs: 6500,
              action: {
                label: "Send to Kindle →",
                pendingLabel: "Sending…",
                onClick: async () => {
                  try {
                    const sent = await apiClient.books.sendToKindle(targetBookId);
                    showToast(sent.message || `Sent "${card.title}" to Kindle!`);
                  } catch (err) {
                    const msg = errorMessage(err, "Could not send to Kindle.");
                    showToast(
                      msg.toLowerCase().includes("kindle email")
                        ? "Set your Kindle email in Preferences first."
                        : msg,
                      true,
                    );
                  }
                },
              },
            }
          : { durationMs: 4500 },
      );
      return;
    }

    showToast(res.message || `Saved "${card.title}" to TBR.`, false, {
      durationMs: 4500,
    });
  } catch (err) {
    showToast(
      errorMessage(err, `Saved "${card.title}" to TBR — couldn't auto-fetch EPUB.`),
      true,
    );
  }
}

function scheduleSuperFetch(
  card: SwipeCard,
  bookPromise: Promise<Book | null>,
): () => void {
  let cancelled = false;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const cancel = (): void => {
    cancelled = true;
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };

  const kickOff = async (): Promise<void> => {
    const saved = await bookPromise;
    if (cancelled) return;
    await runSuperFetchForCard(card, saved?.id ?? card.book_id ?? null);
  };

  // Shared Library EPUBs are already on disk (instant & 0 quota): link immediately.
  if (card.has_epub) {
    showToast(`★ Linking EPUB for "${card.title}"…`);
    void kickOff();
    return cancel;
  }

  // External auto-fetch: give a 2.5s cancel/undo window before hitting Z-Lib/mirrors.
  showToast(`★ Saved & grabbing EPUB for "${card.title}"…`, false, {
    durationMs: SUPER_FETCH_CANCEL_WINDOW_MS + 350,
    action: {
      label: "Cancel fetch",
      pendingLabel: "Cancelling…",
      onClick: () => {
        cancel();
        showToast(`Cancelled EPUB fetch — "${card.title}" stays on your TBR.`);
      },
    },
  });
  timer = setTimeout(() => {
    timer = null;
    if (cancelled) return;
    void kickOff();
  }, SUPER_FETCH_CANCEL_WINDOW_MS);

  return cancel;
}

/**
 * Commit a decision on the active card. Waves 3/4 should animate the fly-out
 * first if desired, then call this; the card advances immediately.
 */
export function commitSwipe(decision: SwipeHistoryDecision): boolean {
  const card = activeSwipeCard.value;
  if (!card || swipeSynthesized.value) return false;

  const mode = swipeMode.value;
  const entry: SwipeHistoryEntry = { card, decision, mode };
  swipeHistory.value = [...swipeHistory.value, entry];
  swipeIndex.value += 1;
  swipeCardFlipped.value = false;

  if (mode === "discover" || mode === "friends") {
    void apiClient.swipe
      .vote({
        title: card.title,
        author: card.author || "",
        decision,
        tropes: card.tropes || [],
        vibe: card.vibe || "",
        spice_level: card.spice_level || "",
      })
      .catch(() => {});

    if (decision === "yes") {
      entry.createdBookPromise = saveSwipeCardToTbr(card, {
        toastMessage: `♥ Saved "${card.title}" to your TBR`,
      });
    } else if (decision === "super") {
      const bookPromise = saveSwipeCardToTbr(card, { silent: true });
      entry.createdBookPromise = bookPromise;
      entry.cancelSuperFetch = scheduleSuperFetch(card, bookPromise);
    } else if (decision === "skip-read") {
      entry.createdBookPromise = markSwipeCardAsRead(card);
    } else if (decision === "hide") {
      showToast(`Hid "${card.title}" — won't show up again.`);
    }
  } else {
    if (decision === "super") {
      void startReadingTbrCard(card);
    } else if (decision === "skip-read") {
      void markTbrCardAsRead(card);
    } else if (decision === "hide") {
      void hideTbrCard(card);
    }
  }

  if (
    swipeDeck.value.length - swipeIndex.value <= SWIPE_DECK_PREFETCH_THRESHOLD &&
    !swipeSynthesized.value
  ) {
    void loadSwipeDeck({ prefetch: true });
  }

  return true;
}

/** Undo the most recent decision, roll back shelf changes / pending fetch, and bring its card back on top. */
export function undoLastSwipe(): boolean {
  const history = swipeHistory.value;
  if (!history.length) return false;

  const last = history[history.length - 1];
  last.cancelSuperFetch?.();

  swipeHistory.value = history.slice(0, -1);
  swipeIndex.value = Math.max(0, swipeIndex.value - 1);
  swipeCardFlipped.value = false;

  const entryMode = last.mode ?? swipeMode.value;
  if (entryMode === "tbr") {
    const bookId = last.card.book_id;
    if (
      bookId !== null &&
      bookId !== undefined &&
      (last.decision === "super" || last.decision === "skip-read" || last.decision === "hide")
    ) {
      if (swipeTbrPickedCard.value?.book_id === bookId) {
        swipeTbrPickedCard.value = null;
      }
      void apiClient.books
        .update(bookId, { shelf: "to-read" })
        .then(() => {
          void refreshHeaderStats();
          showToast(`↩ Moved "${last.card.title}" back to TBR.`);
        })
        .catch(() => {});
    }
  } else if (
    last.createdBookPromise &&
    (last.decision === "yes" || last.decision === "super" || last.decision === "skip-read")
  ) {
    const key = cardSavedKey(last.card);
    if (key && swipeSavedToTbrTitles.value.has(key)) {
      const next = new Set(swipeSavedToTbrTitles.value);
      next.delete(key);
      swipeSavedToTbrTitles.value = next;
    }
    void last.createdBookPromise
      .then(async (book) => {
        if (!book?.id) return;
        await apiClient.books.remove(book.id);
        void refreshHeaderStats();
        showToast(`↩ Undid "${last.card.title}" — removed from shelf.`);
      })
      .catch(() => {});
  }

  return true;
}

function cardSavedKey(card: SwipeCard): string {
  return normTitleKey(card.title);
}

export function isSwipeCardSavedToTbr(card: SwipeCard): boolean {
  const key = cardSavedKey(card);
  return Boolean(key) && swipeSavedToTbrTitles.value.has(key);
}

export interface SaveSwipeTbrOptions {
  silent?: boolean;
  toastMessage?: string;
}

/**
 * Save a swipe card to TBR. Marks it locally immediately (optimistic) and
 * rolls the marker back if the request fails.
 */
export async function saveSwipeCardToTbr(
  card: SwipeCard,
  options: SaveSwipeTbrOptions = {},
): Promise<Book | null> {
  if (!card?.title) return null;

  const key = cardSavedKey(card);
  if (!key || swipeSavedToTbrTitles.value.has(key)) return null;

  swipeSavedToTbrTitles.value = new Set(swipeSavedToTbrTitles.value).add(key);

  const payload: BookCreate = {
    title: card.title,
    author: card.author || "",
    isbn: card.isbn || "",
    shelf: "to-read",
    cover_url: card.cover_url || "",
    description: card.blurb || "",
    published_year: card.published_year ?? null,
    page_count: card.page_count ?? null,
    tropes: card.tropes || [],
    series_name: card.series_name || "",
    series_position: card.series_position ?? null,
    series_total: card.series_total ?? null,
    source_origin: "mood-swipe",
  };

  try {
    const book = await apiClient.books.create(payload);
    if (!options.silent) {
      showToast(
        options.toastMessage || `♥ Saved "${card.title}" to your To Be Read shelf!`,
      );
    }
    void refreshHeaderStats();
    return book;
  } catch (err) {
    const reverted = new Set(swipeSavedToTbrTitles.value);
    reverted.delete(key);
    swipeSavedToTbrTitles.value = reverted;
    showToast(errorMessage(err), true);
    return null;
  }
}

/** Add a swipe card straight to the Read shelf ("Already Read" decision). */
export async function markSwipeCardAsRead(card: SwipeCard): Promise<Book | null> {
  if (!card?.title) return null;

  const payload: BookCreate = {
    title: card.title,
    author: card.author || "",
    isbn: card.isbn || "",
    shelf: "read",
    cover_url: card.cover_url || "",
    description: card.blurb || "",
    published_year: card.published_year ?? null,
    page_count: card.page_count ?? null,
    tropes: card.tropes || [],
    source_origin: "mood-swipe",
  };

  try {
    const book = await apiClient.books.create(payload);
    showToast(`✓ Added "${card.title}" to your Read shelf.`);
    void refreshHeaderStats();
    return book;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't add book to Read shelf."), true);
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* TBR Swipe mode                                                       */
/* ------------------------------------------------------------------ */

/** Move a TBR swipe card onto the "Currently Reading" shelf ("Read Tonight!"). */
export async function startReadingTbrCard(card: SwipeCard): Promise<Book | null> {
  if (!card?.title) return null;
  const bookId = card.book_id;
  if (bookId === null || bookId === undefined) {
    showToast(`Couldn't find "${card.title}" on your shelf.`, true);
    return null;
  }

  try {
    const book = await apiClient.books.update(bookId, { shelf: "currently-reading" });
    swipeTbrPickedCard.value = card;
    showToast(`Started "${card.title}" — moved to Currently Reading!`);
    void refreshHeaderStats();
    return book;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't start that book right now."), true);
    return null;
  }
}

/** Mark a TBR swipe card as read (patch existing book, or fall back to create). */
async function markTbrCardAsRead(card: SwipeCard): Promise<Book | null> {
  if (!card?.title) return null;
  const bookId = card.book_id;
  if (bookId === null || bookId === undefined) {
    return markSwipeCardAsRead(card);
  }

  try {
    const book = await apiClient.books.update(bookId, { shelf: "read" });
    showToast(`✓ Marked "${card.title}" as read.`);
    void refreshHeaderStats();
    return book;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't mark that book as read."), true);
    return null;
  }
}

/** Hide/dismiss a TBR swipe card so it leaves the active TBR pile. */
async function hideTbrCard(card: SwipeCard): Promise<void> {
  if (!card?.title) return;
  const bookId = card.book_id;

  if (bookId !== null && bookId !== undefined) {
    try {
      await apiClient.books.update(bookId, { shelf: "dismissed" });
    } catch (err) {
      showToast(errorMessage(err, "Couldn't dismiss that book."), true);
      return;
    }
  } else {
    void apiClient.swipe
      .vote({
        title: card.title,
        author: card.author || "",
        decision: "hide",
        tropes: card.tropes || [],
        vibe: card.vibe || "",
        spice_level: card.spice_level || "",
      })
      .catch(() => {});
  }

  showToast(`Hid "${card.title}" — won't show up again.`);
  void refreshHeaderStats();
}

/** Open the TBR shortlist drawer. */
export function openTbrShortlist(): void {
  swipeTbrShortlistOpen.value = true;
}

/** Close the TBR shortlist drawer. */
export function closeTbrShortlist(): void {
  swipeTbrShortlistOpen.value = false;
}

/**
 * Pick a random book from the TBR shortlist (liked/super-liked cards), falling
 * back to the remaining TBR deck when the shortlist is empty.
 */
export function pickRandomFromTbrShortlist(): SwipeCard | null {
  let pool = swipeLikedOrSuper.value;
  if (!pool.length) {
    pool = swipeDeck.value.slice(swipeIndex.value);
  }
  if (!pool.length) return null;

  const picked = pool[Math.floor(Math.random() * pool.length)] ?? null;
  swipeTbrPickedCard.value = picked;
  return picked;
}

/* ------------------------------------------------------------------ */
/* Top-match recommendation job                                         */
/* ------------------------------------------------------------------ */

let matchJobId: string | null = null;
let matchMode: "replace" | "append" = "replace";
let matchStartedAt: number | null = null;
let matchPollTimer: ReturnType<typeof setTimeout> | null = null;
let matchElapsedTimer: ReturnType<typeof setInterval> | null = null;
let matchPollFailures = 0;
let matchRenderedForJob: string | null = null;
let matchAppendAdded = 0;

function updateMatchElapsed(): void {
  swipeMatchElapsedText.value = matchStartedAt
    ? formatElapsed(Date.now() - matchStartedAt)
    : "";
}

function replaceMatchBatch(recs: Recommendation[]): void {
  swipeMatchRecs.value = (recs ?? []).map((rec) => ({ ...rec }));
}

function mergeMatchBatch(recs: Recommendation[]): number {
  const next = [...swipeMatchRecs.value];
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

  swipeMatchRecs.value = next;
  return added;
}

function applyMatchAppendBatch(jobId: string, recs: Recommendation[]): void {
  if (matchRenderedForJob !== jobId) {
    matchRenderedForJob = jobId;
    matchAppendAdded = mergeMatchBatch(recs);
    if (matchAppendAdded > 0) swipeMatchBatchCount.value += 1;
  } else {
    mergeMatchBatch(recs);
  }
}

export interface StopSwipeMatchPollingOptions {
  /** Ask the server to cancel the in-flight job. */
  cancelServer?: boolean;
}

/** Stop polling and clear the active job (optionally cancelling server work). */
export function stopSwipeMatchPolling(
  opts: StopSwipeMatchPollingOptions = {},
): void {
  const { cancelServer = false } = opts;
  const previousJobId = matchJobId;

  if (matchPollTimer !== null) {
    clearTimeout(matchPollTimer);
    matchPollTimer = null;
  }
  if (matchElapsedTimer !== null) {
    clearInterval(matchElapsedTimer);
    matchElapsedTimer = null;
  }

  matchJobId = null;
  matchStartedAt = null;
  matchPollFailures = 0;
  swipeMatchJob.value = null;
  swipeMatchElapsedText.value = "";

  if (cancelServer && previousJobId) {
    apiClient.recommendations.cancelJob(previousJobId).catch(() => {
      // best effort
    });
  }
}

/** Translate a swipe-match job snapshot into signals. */
function applySwipeMatchJob(job: RecommendationJob): boolean {
  const isAppend = matchMode === "append";
  swipeMatchJob.value = job;

  if (!isAppend) {
    swipeMatchError.value = job.warning || "";
  }

  if (job.status === "queued" || job.status === "running") {
    swipeMatchStatus.value =
      job.stage_message ||
      (isAppend
        ? "Digging deeper for more matches…"
        : "Finding your top book matches for tonight…");
    swipeMatchLoading.value = !isAppend;
    swipeMatchLoadingMore.value = isAppend;
    return true;
  }

  if (job.status === "enriching") {
    const recs = job.recommendations ?? [];
    swipeMatchStatus.value =
      job.stage_message || "Checking covers & download sources…";

    if (isAppend) {
      applyMatchAppendBatch(job.id, recs);
      swipeMatchLoadingMore.value = true;
    } else {
      swipeMatchLoading.value = false;
      replaceMatchBatch(recs);
    }
    return true;
  }

  if (job.status === "completed") {
    const recs = job.recommendations ?? [];

    if (isAppend) {
      applyMatchAppendBatch(job.id, recs);
      if (matchAppendAdded === 0) swipeMatchExhausted.value = true;
      stopSwipeMatchPolling();
      swipeMatchLoadingMore.value = false;
      swipeMatchStatus.value = "";
      return false;
    }

    swipeMatchLoading.value = false;
    swipeMatchRecommendationId.value = job.recommendation_id ?? null;
    replaceMatchBatch(recs);
    stopSwipeMatchPolling();
    swipeMatchStatus.value = "";
    void loadRecommendationHistory();
    return false;
  }

  if (job.status === "failed") {
    if (isAppend) {
      stopSwipeMatchPolling();
      swipeMatchAutoBatches.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
      swipeMatchLoadingMore.value = false;
      swipeMatchStatus.value = "";
      showToast(job.error || "Couldn't load more matches.", true);
      return false;
    }

    swipeMatchLoading.value = false;
    swipeMatchStatus.value = "";
    swipeMatchError.value = job.error || "Couldn't load book matches right now.";
    stopSwipeMatchPolling();
    showToast(swipeMatchError.value, true);
    return false;
  }

  // cancelled or unknown terminal state
  if (isAppend) {
    stopSwipeMatchPolling();
    swipeMatchAutoBatches.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
    swipeMatchLoadingMore.value = false;
  } else {
    swipeMatchLoading.value = false;
  }
  swipeMatchStatus.value = "";
  stopSwipeMatchPolling();
  return false;
}

async function pollSwipeMatchJob(jobId: string): Promise<void> {
  if (matchJobId !== jobId) return;

  try {
    const job = await apiClient.recommendations.getJob(jobId);
    if (matchJobId !== jobId) return;

    matchPollFailures = 0;
    if (applySwipeMatchJob(job) && matchJobId === jobId) {
      matchPollTimer = setTimeout(() => {
        void pollSwipeMatchJob(jobId);
      }, SWIPE_MATCH_POLL_INTERVAL_MS);
    }
  } catch (err) {
    if (matchJobId !== jobId) return;

    matchPollFailures += 1;
    const notFound = err instanceof ApiError && err.status === 404;
    if (matchPollFailures <= SWIPE_MATCH_MAX_POLL_FAILURES && !notFound) {
      matchPollTimer = setTimeout(() => {
        void pollSwipeMatchJob(jobId);
      }, SWIPE_MATCH_RETRY_MS);
      return;
    }

    stopSwipeMatchPolling();
    swipeMatchLoading.value = false;
    swipeMatchLoadingMore.value = false;
    swipeMatchStatus.value = "";
    swipeMatchError.value = "Lost connection while loading matches.";
    showToast("Lost connection while loading matches.", true);
  }
}

/** Build the top-match request from the synthesized mood + edited fields. */
export function buildSwipeMatchPayload(): RecommendationRequest {
  const profile = swipeSynthesized.value;
  const rejectedTitles = swipeVotes.value
    .filter((vote) => vote.decision === "no")
    .map((vote) => vote.title)
    .filter(Boolean);

  return {
    tropes: profile?.tropes ?? [],
    avoid_tropes: profile?.avoid_tropes ?? [],
    avoid_warnings: profile?.avoid_warnings ?? [],
    similar_books: profile?.similar_books ?? [],
    similar_authors: profile?.similar_authors ?? [],
    mood_prompt: (swipeMoodPrompt.value || profile?.mood_prompt || "").trim(),
    spice_level: swipeMoodSpice.value || profile?.spice_level || "any",
    length_pref: swipeMoodLength.value || profile?.length_pref || "any",
    standalone_only: Boolean(profile?.standalone_only),
    completed_series_only: Boolean(profile?.completed_series_only),
    use_taste_profile: true,
    discovery_dial: swipeDiscoveryDial.value,
    count: 6,
    exclude_titles: rejectedTitles,
  };
}

/** Kick off "top matches" for the synthesized mood (replaces prior matches). */
export async function startSwipeMatchRecommendations(): Promise<RecommendationJob | null> {
  if (!swipeSynthesized.value) return null;

  stopSwipeMatchPolling({ cancelServer: true });

  matchMode = "replace";
  matchRenderedForJob = null;
  matchAppendAdded = 0;
  swipeMatchBatchCount.value = 1;
  swipeMatchAutoBatches.value = 0;
  swipeMatchExhausted.value = false;
  swipeMatchRecs.value = [];
  swipeMatchRecommendationId.value = null;
  swipeMatchError.value = "";
  swipeMatchLoadingMore.value = false;
  swipeMatchStatus.value = "Finding your top book matches for tonight…";
  swipeMatchLoading.value = true;

  const payload = buildSwipeMatchPayload();
  swipeMatchPayload.value = payload;

  try {
    const job = await apiClient.recommendations.createJob(payload);
    matchJobId = job.id;
    matchStartedAt = Date.now();
    updateMatchElapsed();
    matchElapsedTimer = setInterval(updateMatchElapsed, 1000);
    swipeMatchJob.value = job;

    if (applySwipeMatchJob(job)) {
      matchPollTimer = setTimeout(() => {
        void pollSwipeMatchJob(job.id);
      }, SWIPE_MATCH_FIRST_POLL_MS);
    }
    return job;
  } catch (err) {
    swipeMatchLoading.value = false;
    swipeMatchStatus.value = "";
    swipeMatchError.value = errorMessage(err, "Couldn't fetch book matches.");
    showToast(swipeMatchError.value, true);
    return null;
  }
}

export interface LoadMoreSwipeMatchesOptions {
  /** Triggered by the scroll sentinel (respects the auto-batch cap). */
  auto?: boolean;
}

/** Load another page of matches, excluding rejected + already shown titles. */
export async function loadMoreSwipeMatches(
  opts: LoadMoreSwipeMatchesOptions = {},
): Promise<RecommendationJob | null> {
  const { auto = false } = opts;
  if (
    !swipeSynthesized.value ||
    swipeMatchExhausted.value ||
    swipeMatchLoading.value ||
    swipeMatchLoadingMore.value ||
    swipeMatchJob.value ||
    matchJobId ||
    !swipeMatchPayload.value
  ) {
    return null;
  }

  if (!auto) swipeMatchAutoBatches.value = 0;

  const shownTitles = swipeMatchRecs.value.map((rec) => rec?.title).filter(Boolean);
  const rejectedTitles = swipeVotes.value
    .filter((vote) => vote.decision === "no")
    .map((vote) => vote.title)
    .filter(Boolean);

  const payload: RecommendationRequest = {
    ...swipeMatchPayload.value,
    exclude_titles: Array.from(new Set([...rejectedTitles, ...shownTitles])),
  };

  matchMode = "append";
  matchRenderedForJob = null;
  matchAppendAdded = 0;
  swipeMatchLoadingMore.value = true;
  swipeMatchStatus.value = "Digging deeper for more matches…";

  try {
    const job = await apiClient.recommendations.createJob(payload);
    matchJobId = job.id;
    if (matchStartedAt === null) {
      matchStartedAt = Date.now();
      updateMatchElapsed();
      matchElapsedTimer = setInterval(updateMatchElapsed, 1000);
    }
    swipeMatchJob.value = job;

    if (applySwipeMatchJob(job)) {
      matchPollTimer = setTimeout(() => {
        void pollSwipeMatchJob(job.id);
      }, SWIPE_MATCH_APPEND_FIRST_POLL_MS);
    }
    return job;
  } catch (err) {
    swipeMatchAutoBatches.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
    swipeMatchLoadingMore.value = false;
    swipeMatchStatus.value = "";
    swipeMatchError.value = errorMessage(err, "Couldn't load more matches.");
    showToast(swipeMatchError.value, true);
    return null;
  }
}

/** Scroll-sentinel helper with the same guards as the legacy observer. */
export function autoLoadMoreSwipeMatches(): void {
  if (activeTab.value !== "swipe" || !swipeSynthesized.value) return;
  if (
    swipeMatchExhausted.value ||
    swipeMatchLoading.value ||
    swipeMatchLoadingMore.value ||
    swipeMatchJob.value ||
    matchJobId ||
    !swipeMatchRecs.value.length
  ) {
    return;
  }
  if (swipeMatchAutoBatches.value >= MAX_AUTO_DOOM_SCROLL_BATCHES) return;
  swipeMatchAutoBatches.value += 1;
  void loadMoreSwipeMatches({ auto: true });
}

/* ------------------------------------------------------------------ */
/* Synthesize / save mood                                               */
/* ------------------------------------------------------------------ */

/** Decode the swipes into a mood profile, then immediately fetch matches. */
export async function runSwipeSynthesize(): Promise<SwipeSynthesizeResponse | null> {
  if (swipeSynthesizing.value || !swipeVotes.value.length) return null;

  swipeSynthesizing.value = true;
  swipeMatchError.value = "";

  try {
    const raw = await apiClient.swipe.synthesize({
      votes: swipeVotes.value,
      pinned_tropes: swipePinnedTropes.value,
      vetoed_tropes: swipeVetoedTropes.value,
    });

    const profile: SwipeSynthesizeResponse = {
      ...raw,
      tropes: [...(raw.tropes ?? [])],
      avoid_tropes: [...(raw.avoid_tropes ?? [])],
      avoid_warnings: [...(raw.avoid_warnings ?? [])],
    };

    swipeSynthesized.value = profile;
    swipeMatchName.value = profile.suggested_name || "Tonight's Book Mood";
    swipeMoodPrompt.value = profile.mood_prompt || "";
    swipeMoodSpice.value = profile.spice_level || "any";
    swipeMoodLength.value = profile.length_pref || "any";
    swipeRibbonExpanded.value = false;

    void startSwipeMatchRecommendations();
    return profile;
  } catch (err) {
    swipeMatchError.value = errorMessage(err, "Couldn't decode mood right now.");
    showToast(swipeMatchError.value, true);
    return null;
  } finally {
    swipeSynthesizing.value = false;
  }
}

export interface SaveSynthesizedMoodOptions {
  /** Re-run top matches after saving (legacy "Save & Find"). */
  refreshMatches?: boolean;
  /** Override the name input. */
  name?: string;
}

/** Save the synthesized mood as a preset, optionally refreshing matches. */
export async function saveSynthesizedMood(
  opts: SaveSynthesizedMoodOptions = {},
): Promise<SavedMood | null> {
  const profile = swipeSynthesized.value;
  if (!profile) return null;

  const name = (
    opts.name?.trim() ||
    swipeMatchName.value.trim() ||
    profile.suggested_name ||
    "Tonight's Mood"
  ).trim();

  if (!name) {
    showToast("Give your mood profile a name first.", true);
    return null;
  }

  try {
    const saved = await apiClient.moods.create({
      name,
      tropes: profile.tropes ?? [],
      avoid_tropes: profile.avoid_tropes ?? [],
      avoid_warnings: profile.avoid_warnings ?? [],
      similar_books: profile.similar_books ?? [],
      similar_authors: profile.similar_authors ?? [],
      mood_prompt: swipeMoodPrompt.value.trim(),
      spice_level: swipeMoodSpice.value || "any",
      length_pref: swipeMoodLength.value || "any",
      standalone_only: Boolean(profile.standalone_only),
      completed_series_only: Boolean(profile.completed_series_only),
    });

    swipeMatchName.value = saved.name;
    showToast(`Saved "${saved.name}" to your Saved Moods!`);
    await loadSavedMoods();

    if (opts.refreshMatches) {
      void startSwipeMatchRecommendations();
    }
    return saved;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't save mood profile."), true);
    return null;
  }
}

/* ------------------------------------------------------------------ */
/* Matches → shelves                                                    */
/* ------------------------------------------------------------------ */

/** Save a top match to a shelf (book + feedback, mood-swipe provenance). */
export function saveSwipeMatchRecommendationToShelf(
  rec: Recommendation,
  shelf: RecommendationShelfTarget,
): Promise<Book | null> {
  return saveRecommendationToShelf(rec, shelf, {
    recommendationId: swipeMatchRecommendationId.value,
    sourceOrigin: "mood-swipe",
  });
}

/* ------------------------------------------------------------------ */
/* Mode, dial, hangover seed & reset                                    */
/* ------------------------------------------------------------------ */

function bumpSwipeSessionVersion(): void {
  sessionVersion += 1;
  deckPromise = null;
  deckPromiseVersion = -1;
}

/** Clear all per-session deck decisions, mood synthesis, and TBR extras. */
function clearSwipeSessionData(): void {
  stopSwipeMatchPolling({ cancelServer: true });

  swipeDeck.value = [];
  swipeIndex.value = 0;
  swipeHistory.value = [];
  seenTitles.clear();
  swipeCardFlipped.value = false;
  swipeRibbonExpanded.value = false;
  swipeSynthesized.value = null;
  swipeWarning.value = "";

  swipeTbrPickedCard.value = null;
  swipeTbrShortlistOpen.value = false;

  swipeMatchRecs.value = [];
  swipeMatchExhausted.value = false;
  swipeMatchBatchCount.value = 1;
  swipeMatchAutoBatches.value = 0;
  swipeMatchRecommendationId.value = null;
  swipeMatchPayload.value = null;
  swipeMatchName.value = "";
  swipeMatchStatus.value = "";
  swipeMatchError.value = "";
  swipeMoodPrompt.value = "";
  swipeMoodSpice.value = "any";
  swipeMoodLength.value = "any";
  swipeMatchLoading.value = false;
  swipeMatchLoadingMore.value = false;
  swipeLoading.value = false;
  swipePrefetching.value = false;
}

/** Start over: clear the mood, decisions, and matches, then load a new deck. */
export function resetSwipeSession(): Promise<void> {
  bumpSwipeSessionVersion();
  clearSwipeSessionData();
  swipeTropePrefs.value = {};
  return loadSwipeDeck({ initial: true });
}

/** Switch between Discover, TBR, and Friends' 5★ Swipe modes with a fresh deck. */
export function setSwipeMode(mode: SwipeMode): void {
  if (mode === swipeMode.value) return;
  swipeMode.value = mode;
  if (mode !== "discover") {
    swipeHangoverBook.value = null;
  }
  bumpSwipeSessionVersion();
  clearSwipeSessionData();
  void loadSwipeDeck({ initial: true });
}

/** Change the Discovery Dial and reload the discover deck with the new mix. */
export function setSwipeDiscoveryDial(dial: DiscoveryDial): void {
  if (dial === swipeDiscoveryDial.value) return;
  swipeDiscoveryDial.value = dial;
  if (swipeMode.value !== "discover") return;
  bumpSwipeSessionVersion();
  clearSwipeSessionData();
  void loadSwipeDeck({ initial: true });
}

/** Start a seeded "Book Hangover Cure" deck and jump to the Swipe tab. */
export function startBookHangoverSwipe(book: {
  id: number;
  title: string;
  author?: string;
}): void {
  swipeMode.value = "discover";
  swipeHangoverBook.value = {
    id: book.id,
    title: book.title,
    author: book.author || "",
  };
  bumpSwipeSessionVersion();
  clearSwipeSessionData();
  switchTab("swipe");
  void loadSwipeDeck({ initial: true });
}

/** Drop the hangover seed and reload a standard discovery deck. */
export function clearBookHangover(): void {
  swipeHangoverBook.value = null;
  bumpSwipeSessionVersion();
  clearSwipeSessionData();
  void loadSwipeDeck({ initial: true });
}
