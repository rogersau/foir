/**
 * Find a Book (`#tab-discover`).
 *
 * A faithful Preact port of the legacy discover tab:
 * - `renderSavedMoods` / `applyMoodToDiscover` / `deleteSavedMood`
 *   (saved-mood pills),
 * - `renderTropeGroups`, `renderSelectedTropesBar`, `renderWarningChips`,
 *   `addCustomTrope`, and `updateRefineSummary` (trope matrix, picks bar,
 *   hard-no chips, and the live fine-tune summary),
 * - `loadRecommendationHistory` + the history drawer click-to-restore,
 * - the recommendation job UI (`applyRecommendationJobState`, elapsed timer,
 *   cancel, load-more row, `initDoomScrollObserver`),
 * - `runTbrPick` (TBR Roulette cards),
 * - `setDiscoverMode` and the direct catalog search card renderer/wiring.
 *
 * Markup, ids, and CSS classes match `app/static/index.html` (lines 333–577)
 * and the legacy renderers exactly, so `discover.css`, `history.css`,
 * `controls.css`, and the responsive rules keep working untouched.
 */

import { Fragment } from "preact";
import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  DirectSearchBook,
  Recommendation,
  RecommendationHistoryItem,
  RecommendationRequest,
  Shelf,
  SourceOption,
} from "../api/types";
import BookCover from "../components/BookCover";
import EpubGrabPanel from "../components/EpubGrabPanel";
import RecBookCard from "../components/RecBookCard";
import {
  CONTENT_WARNINGS,
  MAX_AUTO_DOOM_SCROLL_BATCHES,
  TROPE_GROUPS,
} from "../lib/constants";
import {
  formatLibraryShelfBadge,
  normTitleKey,
  splitCsv,
  toRoman,
} from "../lib/format";
import { syncSlidingIndicator } from "../lib/slidingIndicator";
import {
  activeTab,
  openSaveMoodModal,
  readerSettings,
  refreshHeaderStats,
  showToast,
  switchTab,
} from "../state/app";
import {
  activeTropeTab,
  addCustomTrope,
  addSimilarAuthor,
  addSimilarBook,
  applyMoodToDiscover,
  autoDoomScrollCount,
  autoLoadMoreRecommendations,
  cancelActiveRecJob,
  clearSelectedTropes,
  clearWarnings,
  completedSeriesOnly,
  deleteSavedMood,
  directSearchError,
  directSearchHasRun,
  directSearchLoading,
  directSearchQuery,
  directSearchResults,
  discoverMode,
  doomScrollActive,
  doomScrollExhausted,
  lastRecPayload,
  lengthPref,
  loadMoreRecommendations,
  moodText,
  newReleasesOnly,
  quickPicks,
  recBatchCount,
  recElapsedText,
  recEnriching,
  recError,
  recJobActive,
  recLoading,
  recLoadingMore,
  recStatusMessage,
  recsCount,
  recommendationHistory,
  recommendations,
  restoreRecommendationHistoryItem,
  runDirectBookSearch,
  runRecommendations,
  runTbrPick,
  savedMoods,
  saveRecommendationToShelf,
  selectedAvoidTropes,
  selectedTropes,
  selectedWarnings,
  setActiveTropeTab,
  setDiscoverMode,
  similarAuthors,
  similarTo,
  spicePref,
  standaloneOnly,
  tbrPickResult,
  toggleAvoidTrope,
  toggleCompletedSeriesOnly,
  toggleStandaloneOnly,
  toggleTrope,
  toggleWarning,
  tropeCounts,
  useTasteProfile,
  type DiscoverMode,
} from "../state/discover";

/* ------------------------------------------------------------------ */
/* Constants & formatting helpers (mirroring app/static/app.js)         */
/* ------------------------------------------------------------------ */

interface SelectOption {
  value: string;
  label: string;
}

const SPICE_OPTIONS: readonly SelectOption[] = [
  { value: "any", label: "Any" },
  { value: "none / closed door", label: "No spice / Closed door" },
  { value: "mild / fade to black", label: "Mild / Fade to black" },
  { value: "medium / open door", label: "Medium / Open door" },
  { value: "high / spicy", label: "High / Very spicy" },
];

const LENGTH_OPTIONS: readonly SelectOption[] = [
  { value: "any", label: "Any" },
  { value: "short", label: "Short (< 300p)" },
  { value: "medium", label: "Medium (300–450p)" },
  { value: "long", label: "Chunky (450p+)" },
];

const COUNT_OPTIONS: readonly SelectOption[] = [
  { value: "4", label: "4 books" },
  { value: "6", label: "6 books" },
  { value: "9", label: "9 books" },
];

const DEFAULT_LOADING_TEXT =
  "Searching published catalogs, verifying editions, and checking sources...";

const BLURB_CLAMP_LENGTH = 190;

/** `optText` from `updateRefineSummary`: first word-ish chunk of the option. */
function optionShortLabel(
  options: readonly SelectOption[],
  value: string,
): string {
  const option = options.find((item) => item.value === value);
  if (!option) return "";
  return option.label.split(/\s[/(]/)[0].trim();
}

/** Live fine-tune summary (`updateRefineSummary` parity). */
function buildRefineSummary(): string {
  const spice = spicePref.value;
  const length = lengthPref.value;

  const parts = [
    spice === "any" ? "Any spice" : optionShortLabel(SPICE_OPTIONS, spice),
    length === "any"
      ? "any length"
      : optionShortLabel(LENGTH_OPTIONS, length).toLowerCase(),
    optionShortLabel(COUNT_OPTIONS, String(recsCount.value)) ||
      `${recsCount.value} books`,
  ];

  if (standaloneOnly.value) parts.push("standalones");
  if (completedSeriesOnly.value) parts.push("finished series");
  if (newReleasesOnly.value) parts.push("new releases");

  const warnings = selectedWarnings.value.size;
  if (warnings) parts.push(`${warnings} hard no${warnings > 1 ? "'s" : ""}`);

  const likes =
    splitCsv(similarTo.value).length + splitCsv(similarAuthors.value).length;
  if (likes) parts.push(`${likes} reference${likes > 1 ? "s" : ""}`);

  return parts.join(" · ");
}

/** `#provider-indicator` copy, derived exactly like `loadSettings()` did. */
function providerLabel(): string {
  const settings = readerSettings.value;
  if (!settings) return "Engine: checking...";

  let engine = settings.effective_llm_provider;
  if (engine === "none") {
    engine = settings.hardcover_configured ? "Hardcover" : "Book Catalog";
  } else if (settings.hardcover_configured) {
    engine = `${engine} + Hardcover`;
  }
  return `Engine: ${engine}`;
}

/** History row label: first few tropes/authors + a quoted mood prompt. */
function historyItemLabel(item: RecommendationHistoryItem): string {
  const request: RecommendationRequest = item.request ?? {};
  const bits = [
    ...(request.tropes ?? []).slice(0, 3),
    ...(request.similar_authors ?? []).slice(0, 2),
    request.mood_prompt ? `"${request.mood_prompt.slice(0, 40)}"` : "",
  ].filter(Boolean);
  return bits.length ? bits.join(" · ") : "General recommendation";
}

function historyItemRecs(item: RecommendationHistoryItem): Recommendation[] {
  return item.response?.recommendations ?? [];
}

function errorText(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return "Something went wrong.";
}

/* ------------------------------------------------------------------ */
/* Small shared pieces                                                  */
/* ------------------------------------------------------------------ */

/** Minimal shape both catalog hits and recommendations share. */
interface SourceBook {
  title: string;
  author: string;
  isbn: string;
  published_year: number | null;
  page_count: number | null;
  cover_url: string;
  sources: SourceOption[];
  enriching: boolean;
}

function Submeta({ bits }: { bits: ComponentChildren[] }) {
  return (
    <div class="rec-submeta">
      {bits.map((bit, index) => (
        <Fragment key={index}>
          {index > 0 ? " · " : null}
          {bit}
        </Fragment>
      ))}
    </div>
  );
}

/** Shelf badge via `formatLibraryShelfBadge` (kept as the legacy HTML). */
function shelfBadgeBits(shelf: string | null | undefined): ComponentChildren[] {
  const html = formatLibraryShelfBadge(shelf);
  return html ? [<span dangerouslySetInnerHTML={{ __html: html }} />] : [];
}

/** Blurb with the legacy 190-char clamp + toggle (`wireBlurbToggle`). */
function Blurb({ text, id }: { text: string; id: string }) {
  const [expanded, setExpanded] = useState(false);
  const desc = (text || "").trim();
  if (!desc) return null;

  const isLong = desc.length > BLURB_CLAMP_LENGTH;
  return (
    <div class="rec-blurb-wrap">
      <div class="blurb-label">Blurb</div>
      <p class={isLong && !expanded ? "rec-desc clamped" : "rec-desc"} id={id}>
        {desc}
      </p>
      {isLong ? (
        <button
          type="button"
          class="link-btn blurb-toggle-btn"
          data-target={id}
          aria-expanded={expanded ? "true" : "false"}
          onClick={() => setExpanded((value) => !value)}
        >
          {expanded ? "Show less ▴" : "Read full blurb ▾"}
        </button>
      ) : null}
    </div>
  );
}

/** `buildRecSourcesHtml`: pending → grab panel → link-only → nothing. */
function RecSources({ book }: { book: SourceBook }) {
  if (book.enriching) {
    return (
      <div class="rec-sources-pending">
        Checking catalog &amp; download sources…
      </div>
    );
  }

  const all = Array.isArray(book.sources) ? book.sources : [];
  const epubSources = all.filter((source) => source.can_send_to_kindle);
  const linkSources = all.filter((source) => !source.can_send_to_kindle);

  if (epubSources.length > 0) {
    return (
      <EpubGrabPanel
        book={{
          title: book.title,
          author: book.author,
          isbn: book.isbn,
          published_year: book.published_year,
          page_count: book.page_count,
          cover_url: book.cover_url,
        }}
        sources={linkSources}
        compact
      />
    );
  }

  if (linkSources.length > 0) {
    return (
      <div class="source-actions">
        {linkSources.map((source) => (
          <a
            key={`${source.source_id}:${source.file_id}:${source.url}`}
            class="btn btn-secondary btn-sm"
            href={source.url}
            target="_blank"
            rel="noopener noreferrer"
          >
            {source.label} ↗
          </a>
        ))}
      </div>
    );
  }

  return null;
}

/* ------------------------------------------------------------------ */
/* Direct catalog search card                                          */
/* ------------------------------------------------------------------ */

interface DirectSearchCardProps {
  book: DirectSearchBook;
  index: number;
}

/** `renderDirectSearchCardHtml` + `wireDirectSearchCard`. */
function DirectSearchCard({ book, index }: DirectSearchCardProps) {
  const [savingShelf, setSavingShelf] = useState<Shelf | null>(null);

  const shelf = book.library_shelf ?? "";
  const onTbr = shelf === "to-read";
  const isReading = shelf === "currently-reading";
  const isRead = shelf === "read";

  const saveToShelf = async (target: Shelf): Promise<void> => {
    if (savingShelf !== null) return;
    setSavingShelf(target);

    try {
      await apiClient.books.create({
        title: book.title,
        author: book.author,
        isbn: book.isbn,
        shelf: target,
        cover_url: book.cover_url,
        description: book.description,
        published_year: book.published_year,
        page_count: book.page_count,
        genres: book.genres,
        source_origin: "search",
      });

      /* Update the enriched catalog row so the badge + buttons follow along. */
      directSearchResults.value = directSearchResults.value.map((item, idx) =>
        idx === index && item.title === book.title
          ? { ...item, library_shelf: target }
          : item,
      );

      const label =
        target === "currently-reading"
          ? "Moved to Currently Reading — happy reading!"
          : target === "to-read"
            ? "Saved to To Be Read!"
            : "Marked as Read!";
      showToast(label);
      void refreshHeaderStats();
    } catch (err) {
      showToast(errorText(err), true);
    } finally {
      setSavingShelf(null);
    }
  };

  const bits = [
    ...shelfBadgeBits(book.library_shelf),
    ...(book.has_epub
      ? [<span class="verified-tag">↓ EPUB Saved</span>]
      : []),
    ...(book.published_year ? [String(book.published_year)] : []),
    ...(book.page_count ? [`${book.page_count} pp`] : []),
  ];

  const genres = (book.genres ?? []).slice(0, 4);

  return (
    <article
      class={book.enriching ? "rec-card is-enriching" : "rec-card"}
      data-search-idx={index}
    >
      <div class="rec-top">
        <BookCover
          title={book.title}
          author={book.author}
          coverUrl={book.cover_url}
          variant="card"
          fallback="text"
          alt={book.title}
          loading="lazy"
        />
        <div class="rec-meta">
          <h3>{book.title}</h3>
          <div class="rec-author">{book.author || "Unknown author"}</div>
          <Submeta bits={bits} />
          {genres.length > 0 ? (
            <div class="pill-list" style={{ marginTop: "0.5rem" }}>
              {genres.map((genre) => (
                <span key={genre} class="mini-pill">
                  {genre}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </div>

      <div class="rec-blurb-slot">
        <Blurb text={book.description} id={`search-blurb-${index}`} />
      </div>

      <div
        class="rec-sources-slot"
        data-wired={book.enriching ? "0" : "1"}
      >
        <RecSources book={book} />
      </div>

      <div class="shelf-actions">
        <button
          type="button"
          class="btn btn-primary btn-sm search-save-shelf-btn"
          data-idx={index}
          data-shelf="to-read"
          disabled={savingShelf !== null || onTbr}
          onClick={() => {
            void saveToShelf("to-read");
          }}
        >
          {onTbr ? "✓ On TBR" : "+ Save to TBR"}
        </button>
        <button
          type="button"
          class="btn btn-secondary btn-sm search-save-shelf-btn"
          data-idx={index}
          data-shelf="currently-reading"
          disabled={savingShelf !== null || isReading}
          onClick={() => {
            void saveToShelf("currently-reading");
          }}
        >
          {isReading ? "✓ Reading" : "Start Reading"}
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm search-save-shelf-btn"
          data-idx={index}
          data-shelf="read"
          disabled={savingShelf !== null || isRead}
          onClick={() => {
            void saveToShelf("read");
          }}
        >
          {isRead ? "✓ Read" : "Already Read"}
        </button>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* TBR Roulette card                                                   */
/* ------------------------------------------------------------------ */

type TbrShelfAction = "currently-reading" | "read" | "dismissed";

interface TbrPickCardProps {
  book: Recommendation;
  index: number;
}

/**
 * `renderRecCardHtml(book, idx, { isTbrPick: true })`: the TBR badge instead
 * of the published/verifying state, and Start Reading / Already Read /
 * Not for Me shelf actions.
 */
function TbrPickCard({ book, index }: TbrPickCardProps) {
  const [savedShelf, setSavedShelf] = useState<TbrShelfAction | null>(null);
  const [savingShelf, setSavingShelf] = useState<TbrShelfAction | null>(null);

  const handleSave = async (target: TbrShelfAction): Promise<void> => {
    if (savingShelf !== null) return;
    setSavingShelf(target);

    try {
      const saved = await saveRecommendationToShelf(book, target);
      if (saved) setSavedShelf(target);
    } finally {
      setSavingShelf(null);
    }
  };

  const bits = [
    ...shelfBadgeBits("to-read"),
    ...(book.published_year ? [String(book.published_year)] : []),
    ...(book.page_count ? [`${book.page_count} pp`] : []),
  ];

  const tropes = (book.matched_tropes ?? []).map((trope, tropeIndex) => (
    <span key={`${trope}-${tropeIndex}`} class="mini-pill">
      {trope}
    </span>
  ));

  return (
    <article
      class={book.enriching ? "rec-card is-enriching" : "rec-card"}
      data-rec-idx={index}
    >
      <div class="rec-top">
        <BookCover
          title={book.title}
          author={book.author}
          coverUrl={book.cover_url}
          variant="card"
          fallback="text"
          alt={book.title}
          loading="lazy"
        />
        <div class="rec-meta">
          <h3>{book.title}</h3>
          <div class="rec-author">{book.author || "Unknown author"}</div>
          <Submeta bits={bits} />
          <div class="pill-list" style={{ marginTop: "0.5rem" }}>
            {tropes}
          </div>
        </div>
      </div>

      <div class="rec-blurb-slot">
        <Blurb text={book.description} id={`rec-blurb-${index}`} />
      </div>

      {book.reason ? <div class="rec-reason">{book.reason}</div> : null}

      <div
        class="rec-sources-slot"
        data-wired={book.enriching ? "0" : "1"}
      >
        <RecSources book={book} />
      </div>

      <div class="shelf-actions">
        <button
          type="button"
          class="btn btn-primary btn-sm save-shelf-btn"
          data-idx={index}
          data-shelf="currently-reading"
          disabled={savingShelf !== null || savedShelf === "currently-reading"}
          onClick={() => {
            void handleSave("currently-reading");
          }}
        >
          {savedShelf === "currently-reading" ? "✓ Saved" : "Start Reading"}
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm save-shelf-btn"
          data-idx={index}
          data-shelf="read"
          disabled={savingShelf !== null || savedShelf === "read"}
          onClick={() => {
            void handleSave("read");
          }}
        >
          {savedShelf === "read" ? "✓ Saved" : "Already Read"}
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm save-shelf-btn"
          data-idx={index}
          data-shelf="dismissed"
          disabled={savingShelf !== null || savedShelf === "dismissed"}
          onClick={() => {
            void handleSave("dismissed");
          }}
        >
          {savedShelf === "dismissed" ? "✓ Saved" : "Not for Me"}
        </button>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* The view                                                            */
/* ------------------------------------------------------------------ */

export function DiscoverView() {
  const mode = discoverMode.value;
  const isSearch = mode === "search";
  const isActiveTab = activeTab.value === "discover";
  const tropeTab = activeTropeTab.value;

  const modeSwitchRef = useRef<HTMLDivElement | null>(null);
  const tropeTabsRef = useRef<HTMLDivElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const recResultsRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  const [customTropeInput, setCustomTropeInput] = useState("");
  const [searchedQuery, setSearchedQuery] = useState("");

  /* Track append-batch boundaries so the "Page II · More picks" divider can be
     rendered between doom-scroll batches (legacy `appendRecommendationCards`). */
  const [batchStarts, setBatchStarts] = useState<number[]>([]);
  const prevRecStats = useRef({ length: 0, batch: recBatchCount.value });

  const recs = recommendations.value;
  const history = recommendationHistory.value;
  const tbrPick = tbrPickResult.value;
  const tbrRecs = tbrPick?.recommendations ?? [];
  const selectedSet = selectedTropes.value;

  const showLoadMore = doomScrollActive.value || recLoadingMore.value;
  const recCount = recs.length;

  /* Sliding indicators: mode pill + trope-tab underline. Re-syncs when a
     selection changes because the per-tab picked counts resize the tabs. */
  useEffect(() => {
    if (!isActiveTab) return;
    const raf = requestAnimationFrame(() => {
      syncSlidingIndicator(
        modeSwitchRef.current,
        ".discover-mode-btn.active",
        { mode: "pill" },
      );
      if (discoverMode.value === "mood") {
        syncSlidingIndicator(
          tropeTabsRef.current,
          ".trope-tab.active",
          { mode: "underline" },
        );
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [mode, tropeTab, isActiveTab, selectedSet]);

  /* Legacy global resize handler re-syncs the indicators after layout. */
  useEffect(() => {
    let resizeTimer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;

    const sync = (instant: boolean): void => {
      syncSlidingIndicator(
        modeSwitchRef.current,
        ".discover-mode-btn.active",
        { mode: "pill", instant },
      );
      syncSlidingIndicator(
        tropeTabsRef.current,
        ".trope-tab.active",
        { mode: "underline", instant },
      );
    };

    const onResize = (): void => {
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => sync(true), 80);
    };

    window.addEventListener("resize", onResize);

    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready
        .then(() => {
          if (!cancelled) sync(true);
        })
        .catch(() => {
          // Font loading failed — the indicators are already aligned.
        });
    }

    return () => {
      cancelled = true;
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      window.removeEventListener("resize", onResize);
    };
  }, []);

  /* `initDoomScrollObserver`: sentinel near the load-more row. */
  useEffect(() => {
    if (!showLoadMore) return;
    const sentinel = sentinelRef.current;
    if (!sentinel || typeof IntersectionObserver === "undefined") return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (!entries.some((entry) => entry.isIntersecting)) return;
        autoLoadMoreRecommendations();
      },
      { rootMargin: "320px 0px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [showLoadMore]);

  /* Keep the batch dividers in step with appended doom-scroll batches. */
  useEffect(() => {
    const previous = prevRecStats.current;
    prevRecStats.current = { length: recCount, batch: recBatchCount.value };

    if (recBatchCount.value <= 1 || recCount < previous.length) {
      setBatchStarts((starts) => (starts.length ? [] : starts));
      return;
    }

    if (recBatchCount.value > previous.batch && recCount > previous.length) {
      setBatchStarts((starts) =>
        starts.includes(previous.length)
          ? starts
          : [...starts, previous.length],
      );
    }
  }, [recCount, recBatchCount.value]);

  /* ---------- Handlers ---------- */

  const handleModeChange = (next: DiscoverMode): void => {
    setDiscoverMode(next);
    if (next === "search") {
      requestAnimationFrame(() => searchInputRef.current?.focus());
    }
  };

  const handleSearchSubmit = (event: Event): void => {
    event.preventDefault();
    const query = directSearchQuery.value.trim();
    if (!query) {
      searchInputRef.current?.focus();
      return;
    }
    setSearchedQuery(query);
    void runDirectBookSearch();
  };

  const handleAddCustomTrope = (): void => {
    const value = customTropeInput.trim();
    if (!value) return;
    addCustomTrope(value);
    setCustomTropeInput("");
  };

  const handleRestoreHistory = (item: RecommendationHistoryItem): void => {
    const restored = restoreRecommendationHistoryItem(item);
    const date = (item.created_at || "").slice(0, 10);
    showToast(`Restored ${restored.length} recommendations from ${date}.`);
    requestAnimationFrame(() => {
      recResultsRef.current?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    });
  };

  const handleTbrPick = async (pickMode: "mood" | "random"): Promise<void> => {
    const data = await runTbrPick(pickMode);
    if (data && (data.recommendations?.length ?? 0) > 0) {
      requestAnimationFrame(() => {
        recResultsRef.current?.scrollIntoView({
          behavior: "smooth",
          block: "start",
        });
      });
    }
  };

  /* ---------- Derived UI state ---------- */

  const selected = Array.from(selectedTropes.value);
  const avoided = Array.from(selectedAvoidTropes.value);
  const counts = tropeCounts.value;
  const countsLoaded = Object.keys(counts).length > 0;
  const activeGroup =
    TROPE_GROUPS.find((group) => group.label === tropeTab) ?? TROPE_GROUPS[0];

  const searchTotal = directSearchResults.value.length;
  const searchDone = directSearchResults.value.filter(
    (book) => !book.enriching,
  ).length;
  /* The catalog request ends as soon as hits arrive; the shared state keeps
     `directSearchLoading` true through source enrichment, so only treat it as
     "searching" while there is nothing to show yet (legacy hid the spinner the
     moment the cards were painted). */
  const searchBusy =
    directSearchLoading.value && directSearchResults.value.length === 0;
  const searchEnriching = searchTotal > 0 && searchDone < searchTotal;
  const searchEmpty =
    directSearchHasRun.value &&
    !directSearchLoading.value &&
    !directSearchError.value &&
    searchTotal === 0;

  const historyVisible = history.length > 0;
  const recommendBusy =
    recLoading.value || (recJobActive.value && !recLoadingMore.value);
  const cancelVisible =
    recLoading.value && recJobActive.value && !recEnriching.value;
  const loadingText = recStatusMessage.value || DEFAULT_LOADING_TEXT;
  const enrichText =
    recStatusMessage.value || "Checking covers & download sources…";
  /* Append jobs report enrichment through the load-more row, not the top bar. */
  const showEnrichStatus = recEnriching.value && !recLoadingMore.value;

  const batchSize = lastRecPayload.value?.count || 6;
  const loadMoreHint =
    autoDoomScrollCount.value >= MAX_AUTO_DOOM_SCROLL_BATCHES
      ? `Showing ${recCount} picks — tap to keep scrolling`
      : "Keep scrolling for more picks";
  const loadMoreEnd = `That's all ${recCount} matching picks for this mood — tweak your tropes for a fresh set.`;

  const showEmptyCard = tbrPick
    ? tbrRecs.length === 0
    : !recLoading.value &&
      !recJobActive.value &&
      recCount === 0 &&
      lastRecPayload.value !== null;

  const refineSummary = buildRefineSummary();

  return (
    <section
      id="tab-discover"
      class={isActiveTab ? "tab-panel active" : "tab-panel"}
    >
      <div class="hero-card">
        <div class="hero-head">
          <div class="row-between" style={{ flexWrap: "wrap", gap: "0.5rem" }}>
            <div class="eyebrow" style={{ marginBottom: "0" }}>
              Chapter II · Discovery
            </div>
            <button
              type="button"
              class="link-btn"
              id="goto-swipe-btn"
              onClick={() => switchTab("swipe")}
            >
              Not sure what you want? Try Mood Swipe →
            </button>
          </div>
          <h2>
            What are you in the mood to <em>disappear into?</em>
          </h2>
          <p class="muted">
            Select your tropes, load a saved mood, or search directly for a
            specific book by title or author.
          </p>
        </div>

        <div
          class="discover-mode-switch"
          role="tablist"
          aria-label="Find a book mode"
          ref={modeSwitchRef}
        >
          <span class="sliding-indicator" aria-hidden="true" />
          <button
            type="button"
            class={
              isSearch ? "discover-mode-btn" : "discover-mode-btn active"
            }
            id="discover-mode-mood-btn"
            data-discover-mode="mood"
            role="tab"
            aria-selected={isSearch ? "false" : "true"}
            onClick={() => handleModeChange("mood")}
          >
            ✦ By Mood &amp; Tropes
          </button>
          <button
            type="button"
            class={
              isSearch ? "discover-mode-btn active" : "discover-mode-btn"
            }
            id="discover-mode-search-btn"
            data-discover-mode="search"
            role="tab"
            aria-selected={isSearch ? "true" : "false"}
            onClick={() => handleModeChange("search")}
          >
            <svg
              viewBox="0 0 24 24"
              width={15}
              height={15}
              fill="none"
              stroke="currentColor"
              stroke-width="1.75"
              stroke-linecap="round"
              aria-hidden="true"
            >
              <circle cx="11" cy="11" r="6.5" />
              <path d="M20 20l-4.2-4.2" />
            </svg>
            Search a Book
          </button>
        </div>

        {/* ---------------- Direct book search ---------------- */}
        <div
          id="discover-book-search-panel"
          class={
            isSearch ? "discover-book-search" : "discover-book-search hidden"
          }
        >
          <form
            id="direct-book-search-form"
            class="direct-book-search-form"
            onSubmit={handleSearchSubmit}
          >
            <input
              type="search"
              id="direct-book-search-input"
              class="direct-book-search-input"
              placeholder="Search by title, author, or ISBN (e.g. Fourth Wing, Emily Henry)…"
              autocomplete="off"
              enterkeyhint="search"
              ref={searchInputRef}
              value={directSearchQuery.value}
              onInput={(event) => {
                directSearchQuery.value = event.currentTarget.value;
              }}
            />
            <button
              type="submit"
              class="btn btn-primary btn-lg"
              id="direct-book-search-btn"
              disabled={searchBusy}
            >
              Search
            </button>
          </form>
          <p class="small muted direct-book-search-hint">
            Look up any book directly to read its blurb, grab an EPUB, send to
            Kindle, or save to your shelves.
          </p>
        </div>

        {/* ---------------- Mood finder ---------------- */}
        <div
          id="discover-mood-panel"
          class={isSearch ? "hidden" : undefined}
        >
          {/* Saved Mood Presets */}
          <div class="moods-bar">
            <div class="section-label-row">
              <label class="field-label">Saved Moods</label>
              <button
                type="button"
                class="link-btn"
                id="save-mood-btn"
                onClick={openSaveMoodModal}
              >
                + Save Current Mood
              </button>
            </div>
            <div id="saved-moods-list" class="mood-chips">
              {savedMoods.value.length === 0 ? (
                <span class="small muted">
                  No saved moods yet — pick some tropes or use Mood Swipe to
                  create one.
                </span>
              ) : (
                savedMoods.value.map((mood) => (
                  <span key={mood.id} class="mood-pill-wrap">
                    <button
                      type="button"
                      class="mood-pill-btn"
                      data-mood-id={mood.id}
                      onClick={() => {
                        applyMoodToDiscover(mood);
                        showToast(`Loaded mood: ${mood.name}`);
                      }}
                    >
                      {mood.name}
                    </button>
                    <button
                      type="button"
                      class="mood-pill-del"
                      data-del-mood={mood.id}
                      title="Delete mood"
                      onClick={() => {
                        void deleteSavedMood(mood.id);
                      }}
                    >
                      ×
                    </button>
                  </span>
                ))
              )}
            </div>
          </div>

          <div class="trope-section">
            <div class="section-label-row">
              <label class="field-label">Tropes &amp; Vibes</label>
              <button
                type="button"
                class={
                  selected.length === 0 ? "link-btn hidden" : "link-btn"
                }
                id="clear-tropes-btn"
                onClick={clearSelectedTropes}
              >
                Clear all
              </button>
            </div>
            <p class="small muted trope-count-note">
              (n) = books in your library tagged with that trope
            </p>

            <div
              class="trope-tabs"
              id="trope-tabs"
              role="tablist"
              ref={tropeTabsRef}
            >
              <span class="sliding-indicator" aria-hidden="true" />
              {TROPE_GROUPS.map((group) => {
                const picked = group.items.filter((trope) =>
                  selectedTropes.value.has(trope),
                ).length;
                const active = group.label === activeGroup.label;
                return (
                  <button
                    key={group.label}
                    type="button"
                    role="tab"
                    aria-selected={active ? "true" : "false"}
                    class={active ? "trope-tab active" : "trope-tab"}
                    data-tab-label={group.label}
                    onClick={() => setActiveTropeTab(group.label)}
                  >
                    {group.label}
                    {picked ? (
                      <span class="trope-tab-count">{picked}</span>
                    ) : null}
                  </button>
                );
              })}
            </div>

            <div id="trope-groups" class="trope-groups">
              <div class="trope-group-row" role="tabpanel">
                {activeGroup.items.map((trope) => {
                  const isSelected = selectedTropes.value.has(trope);
                  const count = countsLoaded
                    ? (counts[trope.toLowerCase()] ?? 0)
                    : null;
                  return (
                    <button
                      key={trope}
                      type="button"
                      class={isSelected ? "chip selected" : "chip"}
                      aria-pressed={isSelected ? "true" : "false"}
                      data-trope={trope}
                      title={
                        count === null
                          ? undefined
                          : `${count} book${count === 1 ? "" : "s"} in your library tagged with this trope`
                      }
                      onClick={() => {
                        toggleTrope(trope);
                      }}
                    >
                      {trope}
                      {count === null ? null : (
                        <span
                          class={
                            count ? "chip-count" : "chip-count is-zero"
                          }
                        >
                          ({count})
                        </span>
                      )}
                    </button>
                  );
                })}
              </div>
            </div>

            <div class="custom-chip-row">
              <input
                type="text"
                id="custom-trope-input"
                class="chip-input"
                placeholder="+ Add your own trope"
                enterkeyhint="done"
                value={customTropeInput}
                onInput={(event) => {
                  setCustomTropeInput(event.currentTarget.value);
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter") {
                    event.preventDefault();
                    handleAddCustomTrope();
                  }
                }}
              />
              <button
                type="button"
                class="link-btn"
                id="add-trope-btn"
                onClick={handleAddCustomTrope}
              >
                Add
              </button>
            </div>

            <div
              id="selected-tropes-bar"
              class={selected.length === 0 ? "selected-bar hidden" : "selected-bar"}
            >
              {selected.length === 0 ? null : (
                <Fragment>
                  <span class="selected-bar-label">Your picks</span>
                  {selected.map((trope) => (
                    <button
                      key={trope}
                      type="button"
                      class="picked"
                      data-remove={trope}
                      title="Remove"
                      onClick={() => {
                        toggleTrope(trope);
                      }}
                    >
                      {trope}
                      <span aria-hidden="true">×</span>
                    </button>
                  ))}
                </Fragment>
              )}
            </div>

            <div
              id="selected-avoid-tropes-bar"
              class={
                avoided.length === 0
                  ? "selected-bar selected-avoid-bar hidden"
                  : "selected-bar selected-avoid-bar"
              }
            >
              {avoided.length === 0 ? null : (
                <Fragment>
                  <span class="selected-bar-label">Skipping</span>
                  {avoided.map((trope) => (
                    <button
                      key={trope}
                      type="button"
                      class="picked mini-pill-avoid"
                      data-remove-avoid={trope}
                      title="Stop skipping"
                      onClick={() => {
                        toggleAvoidTrope(trope);
                      }}
                    >
                      {trope}
                      <span aria-hidden="true">×</span>
                    </button>
                  ))}
                </Fragment>
              )}
            </div>
          </div>

          <div class="field-group vibe-field">
            <label class="field-label" for="mood-prompt-input">
              Or describe the vibe
            </label>
            <textarea
              id="mood-prompt-input"
              rows={2}
              placeholder="Cozy fantasy with witty banter, a grumpy hero who secretly bakes, and zero cliffhangers..."
              value={moodText.value}
              onInput={(event) => {
                moodText.value = event.currentTarget.value;
              }}
            />
          </div>

          {/* Fine-tune drawer: hard no's, scales, and reference picks */}
          <details class="refine" id="refine-panel">
            <summary>
              <span class="refine-title">Fine-tune</span>
              <span class="refine-summary" id="refine-summary">
                {refineSummary}
              </span>
            </summary>

            <div class="refine-body">
              <div class="avoid-section">
                <div class="section-label-row">
                  <label class="field-label">Hard no's</label>
                  <button
                    type="button"
                    class="link-btn"
                    id="clear-warnings-btn"
                    onClick={clearWarnings}
                  >
                    Clear
                  </button>
                </div>
                <div id="warning-chips" class="trope-group-row">
                  {CONTENT_WARNINGS.map((warning) => {
                    const isSelected = selectedWarnings.value.has(warning);
                    return (
                      <button
                        key={warning}
                        type="button"
                        class={isSelected ? "chip avoid-selected" : "chip"}
                        aria-pressed={isSelected ? "true" : "false"}
                        data-warning={warning}
                        onClick={() => {
                          toggleWarning(warning);
                        }}
                      >
                        {warning}
                      </button>
                    );
                  })}
                </div>
              </div>

              <div class="refine-grid">
                <label class="field-group">
                  <span class="field-label">Spice</span>
                  <select
                    id="spice-select"
                    value={spicePref.value}
                    onChange={(event) => {
                      spicePref.value = event.currentTarget.value;
                    }}
                  >
                    {SPICE_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label class="field-group">
                  <span class="field-label">Length</span>
                  <select
                    id="length-select"
                    value={lengthPref.value}
                    onChange={(event) => {
                      lengthPref.value = event.currentTarget.value;
                    }}
                  >
                    {LENGTH_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label class="field-group">
                  <span class="field-label">How many</span>
                  <select
                    id="count-select"
                    value={String(recsCount.value)}
                    onChange={(event) => {
                      recsCount.value =
                        Number.parseInt(event.currentTarget.value, 10) || 6;
                    }}
                  >
                    {COUNT_OPTIONS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>

              <div class="refine-checks">
                <label class="checkbox-pill">
                  <input
                    type="checkbox"
                    id="standalone-check"
                    checked={standaloneOnly.value}
                    onChange={() => {
                      toggleStandaloneOnly();
                    }}
                  />
                  <span>Standalone only</span>
                </label>
                <label class="checkbox-pill">
                  <input
                    type="checkbox"
                    id="completed-check"
                    checked={completedSeriesOnly.value}
                    onChange={() => {
                      toggleCompletedSeriesOnly();
                    }}
                  />
                  <span>Completed series only</span>
                </label>
                <label
                  class="checkbox-pill"
                  title="Prioritize recently published books (works best with Hardcover configured)"
                >
                  <input
                    type="checkbox"
                    id="new-releases-check"
                    checked={newReleasesOnly.value}
                    onChange={() => {
                      newReleasesOnly.value = !newReleasesOnly.value;
                    }}
                  />
                  <span>New releases only</span>
                </label>
                <label class="checkbox-pill">
                  <input
                    type="checkbox"
                    id="use-profile-check"
                    checked={useTasteProfile.value}
                    onChange={() => {
                      useTasteProfile.value = !useTasteProfile.value;
                    }}
                  />
                  <span>Use my Taste Profile</span>
                </label>
              </div>

              <div class="two-col">
                <div class="field-group">
                  <label class="field-label" for="similar-books-input">
                    Books you've been loving lately
                  </label>
                  <input
                    type="text"
                    id="similar-books-input"
                    placeholder="e.g. Fourth Wing, The Night Circus"
                    value={similarTo.value}
                    onInput={(event) => {
                      similarTo.value = event.currentTarget.value;
                    }}
                  />
                  <div id="quick-loved-books" class="quick-picks">
                    {quickPicks.value.lovedBooks.map((book, index) => (
                      <button
                        key={`${book.id}:${index}`}
                        type="button"
                        class="quick-pick"
                        data-book={book.title}
                        onClick={() => addSimilarBook(book.title)}
                      >
                        + {book.title}
                      </button>
                    ))}
                  </div>
                </div>
                <div class="field-group">
                  <label class="field-label" for="similar-authors-input">
                    Authors you enjoy
                  </label>
                  <input
                    type="text"
                    id="similar-authors-input"
                    placeholder="e.g. Emily Henry, T. Kingfisher"
                    value={similarAuthors.value}
                    onInput={(event) => {
                      similarAuthors.value = event.currentTarget.value;
                    }}
                  />
                  <div id="quick-fav-authors" class="quick-picks">
                    {quickPicks.value.topAuthors.map((author, index) => (
                      <button
                        key={`${author.author}:${index}`}
                        type="button"
                        class="quick-pick"
                        data-author={author.author}
                        onClick={() => addSimilarAuthor(author.author)}
                      >
                        + {author.author}
                      </button>
                    ))}
                  </div>
                </div>
              </div>
            </div>
          </details>

          <div class="cta-row">
            <div class="cta-buttons">
              <button
                type="button"
                class="btn btn-primary btn-lg"
                id="recommend-btn"
                disabled={recommendBusy}
                onClick={() => {
                  void runRecommendations();
                }}
              >
                ✦ Find My Next Read
              </button>
              <button
                type="button"
                class="btn btn-secondary btn-lg"
                id="tbr-mood-btn"
                title="Pick from books already on your To Be Read shelf matching tonight's mood"
                onClick={() => {
                  void handleTbrPick("mood");
                }}
              >
                § Pick From My TBR
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-lg"
                id="tbr-spin-btn"
                title="Pure random serendipity pick from your TBR shelf"
                onClick={() => {
                  void handleTbrPick("random");
                }}
              >
                ↻ Spin TBR Roulette
              </button>
            </div>
            <span class="provider-pill" id="provider-indicator">
              {providerLabel()}
            </span>
          </div>
        </div>
      </div>

      {/* ---------------- Direct search results ---------------- */}
      <div
        id="discover-search-results-wrap"
        class={isSearch ? undefined : "hidden"}
      >
        <div
          id="book-search-loading"
          class={searchBusy ? "loading-box" : "loading-box hidden"}
        >
          <div class="spinner" />
          <p>Searching published catalogs…</p>
        </div>
        <div
          id="book-search-status"
          class={searchEnriching ? "rec-enrich-status" : "rec-enrich-status hidden"}
          aria-live="polite"
        >
          <span class="rec-enrich-dot" aria-hidden="true" />
          <span id="book-search-status-text">
            {searchTotal > 0
              ? `Checking download sources (${searchDone}/${searchTotal})…`
              : "Checking download sources…"}
          </span>
        </div>
        <div id="book-search-results" class="book-grid">
          {directSearchResults.value.map((book, index) => (
            <DirectSearchCard
              key={`${index}:${normTitleKey(book.title)}`}
              book={book}
              index={index}
            />
          ))}
          {searchEmpty ? (
            <div class="card">
              <p class="muted">
                No books found for{" "}
                <strong>{searchedQuery || directSearchQuery.value}</strong>. Try
                checking the spelling or searching by author name.
              </p>
            </div>
          ) : null}
          {directSearchError.value ? (
            <div class="card">
              <p class="muted">{directSearchError.value}</p>
            </div>
          ) : null}
        </div>
      </div>

      {/* ---------------- Mood results ---------------- */}
      <div id="discover-mood-results-wrap" class={isSearch ? "hidden" : undefined}>
        {/* Recent Recommendation History */}
        <details
          id="history-drawer"
          class={historyVisible ? "history-drawer" : "history-drawer hidden"}
        >
          <summary>
            Recent Recommendation Searches (
            <span id="history-count">{history.length}</span>)
          </summary>
          <div id="history-list" class="history-list">
            {history.map((item, index) => (
              <button
                key={`${item.id}:${index}`}
                type="button"
                class="history-item"
                data-hist-idx={index}
                onClick={() => handleRestoreHistory(item)}
              >
                <span>
                  <strong>{historyItemLabel(item)}</strong>
                </span>
                <span class="small muted" style={{ whiteSpace: "nowrap" }}>
                  {`${historyItemRecs(item).length} books · ${(
                    item.created_at || ""
                  ).slice(0, 10)}`}
                </span>
              </button>
            ))}
          </div>
        </details>

        <div
          id="rec-warning"
          class={recError.value ? "banner banner-info" : "banner banner-info hidden"}
        >
          {recError.value}
        </div>

        <div
          id="rec-loading"
          class={recLoading.value ? "loading-box" : "loading-box hidden"}
        >
          <div class="spinner" />
          <p id="rec-loading-text">{loadingText}</p>
          <div class="rec-loading-meta">
            <span id="rec-loading-elapsed" class="small muted">
              {recElapsedText.value}
            </span>
            <button
              type="button"
              class={cancelVisible ? "link-btn" : "link-btn hidden"}
              id="rec-cancel-btn"
              onClick={() => {
                void cancelActiveRecJob();
              }}
            >
              Cancel
            </button>
          </div>
        </div>

        <div
          id="rec-enrich-status"
          class={showEnrichStatus ? "rec-enrich-status" : "rec-enrich-status hidden"}
          aria-live="polite"
        >
          <span class="rec-enrich-dot" aria-hidden="true" />
          <span id="rec-enrich-text">{enrichText}</span>
        </div>

        <div id="rec-results" class="book-grid" ref={recResultsRef}>
          {tbrPick
            ? tbrRecs.map((book, index) => (
                <TbrPickCard
                  key={`tbr:${index}:${normTitleKey(book.title)}`}
                  book={book}
                  index={index}
                />
              ))
            : recs.map((book, index) => (
                <Fragment key={`rec:${index}:${normTitleKey(book.title)}`}>
                  {batchStarts.includes(index) ? (
                    <div class="rec-batch-divider">
                      <span>
                        Page {toRoman(batchStarts.indexOf(index) + 2)} · More
                        picks
                      </span>
                    </div>
                  ) : null}
                  <RecBookCard book={book} index={index} variant="discover" />
                </Fragment>
              ))}

          {showEmptyCard ? (
            <div class="card">
              <p class="muted">
                No matches found — try tweaking your tropes or saving a few
                books to your shelves first!
              </p>
            </div>
          ) : null}
        </div>

        <div
          id="rec-load-more-wrap"
          class={showLoadMore ? "rec-load-more" : "rec-load-more hidden"}
        >
          <div id="rec-load-more-sentinel" aria-hidden="true" ref={sentinelRef} />
          <div
            id="rec-load-more-idle"
            class={
              recLoadingMore.value || doomScrollExhausted.value
                ? "rec-load-more-row hidden"
                : "rec-load-more-row"
            }
          >
            <span id="rec-load-more-hint" class="small muted">
              {loadMoreHint}
            </span>
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              id="rec-load-more-btn"
              onClick={() => {
                void loadMoreRecommendations({ auto: false });
              }}
            >
              + Load {batchSize} More
            </button>
          </div>
          <div
            id="rec-load-more-loading"
            class={
              recLoadingMore.value
                ? "rec-load-more-loading"
                : "rec-load-more-loading hidden"
            }
          >
            <div class="spinner spinner-sm" />
            <span id="rec-load-more-text">
              {recStatusMessage.value || "Digging deeper for more picks…"}
            </span>
            <span id="rec-load-more-elapsed" class="small muted">
              {recLoadingMore.value ? recElapsedText.value : ""}
            </span>
            <button
              type="button"
              class="link-btn"
              id="rec-load-more-stop-btn"
              onClick={() => {
                void cancelActiveRecJob();
              }}
            >
              Stop
            </button>
          </div>
          <div
            id="rec-load-more-end"
            class={
              doomScrollExhausted.value ? "small muted" : "small muted hidden"
            }
          >
            {loadMoreEnd}
          </div>
        </div>
      </div>
    </section>
  );
}

export default DiscoverView;
