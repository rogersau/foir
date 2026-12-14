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
import RecBookCard, { truncateBlurb } from "../components/RecBookCard";
import {
  CONTENT_WARNINGS,
  MAX_AUTO_DOOM_SCROLL_BATCHES,
  TROPE_GROUPS,
} from "../lib/constants";
import {
  formatLibraryShelfBadge,
  formatSpiceLabel,
  normTitleKey,
  splitCsv,
  toRoman,
} from "../lib/format";
import { syncSlidingIndicator } from "../lib/slidingIndicator";
import {
  activeTab,
  openSaveMoodModal,
  refreshHeaderStats,
  showToast,
  switchTab,
} from "../state/app";
import {
  activeSavedMoodId,
  activeTropeTab,
  addCustomTrope,
  addSimilarAuthor,
  addSimilarBook,
  applyMoodToDiscover,
  autoDoomScrollCount,
  autoLoadMoreRecommendations,
  cancelActiveRecJob,
  clearActiveSavedMood,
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
  dismissRestoredHistory,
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
  restoredHistoryItem,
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

/** `optText` from `updateRefineSummary`: first word-ish chunk of the option. */
function optionShortLabel(
  options: readonly SelectOption[],
  value: string,
): string {
  const option = options.find((item) => item.value === value);
  if (!option) return "";
  return option.label.split(/\s[/(]/)[0].trim();
}

/**
 * Trim verbose parenthetical series notes and colon subtitles for compact
 * chips and history summaries (full title stays in tooltips).
 */
function shortBookTitle(raw: string | null | undefined): string {
  const full = (raw || "").trim();
  if (!full) return "";
  const withoutParens = full.replace(/\s*\([^)]*\)/g, "").trim();
  const colonIdx = withoutParens.indexOf(":");
  const base =
    colonIdx > 1 ? withoutParens.slice(0, colonIdx).trim() : withoutParens;
  const candidate = base || withoutParens || full;
  if (candidate.length <= 36) return candidate;
  const clipped = candidate
    .slice(0, 36)
    .replace(/\s+\S*$/, "")
    .replace(/[\s.,;:\-–—]+$/, "");
  return clipped ? `${clipped}…` : `${candidate.slice(0, 35)}…`;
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

function parseHistoryDate(
  raw: string | null | undefined,
): { date: Date; hasTime: boolean } | null {
  const s = (raw || "").trim();
  if (!s) return null;
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) {
    const [year, month, day] = s.split("-").map(Number);
    return { date: new Date(year, month - 1, day), hasTime: false };
  }
  const normalized =
    /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}/.test(s) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(s)
      ? `${s.replace(" ", "T")}Z`
      : s;
  const date = new Date(normalized);
  if (Number.isNaN(date.getTime())) return null;
  return { date, hasTime: true };
}

/** Clean local date/time for history rows (e.g. "Dec 13, 8:42 PM"). */
function formatHistoryDateTime(raw: string | null | undefined): string {
  const parsed = parseHistoryDate(raw);
  if (!parsed) return (raw || "").slice(0, 10);
  if (!parsed.hasTime) {
    return parsed.date.toLocaleDateString(undefined, {
      month: "short",
      day: "numeric",
    });
  }
  return parsed.date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

/** Compact date for the restored-search banner (e.g. "Dec 13"). */
function formatHistoryShortDate(raw: string | null | undefined): string {
  const parsed = parseHistoryDate(raw);
  if (!parsed) return (raw || "").slice(0, 10);
  return parsed.date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

/** History row label: tropes/references/prompt/spice/length, or top titles. */
function historyItemLabel(item: RecommendationHistoryItem): string {
  const request: RecommendationRequest = item.request ?? {};
  const bits: string[] = [];

  const tropes = (request.tropes ?? []).filter(Boolean);
  if (tropes.length > 0) bits.push(...tropes.slice(0, 3));

  const authors = (request.similar_authors ?? []).filter(Boolean);
  if (authors.length > 0) bits.push(...authors.slice(0, 2));

  const books = (request.similar_books ?? []).filter(Boolean);
  if (books.length > 0) {
    bits.push(...books.slice(0, 2).map((title) => `Like ${shortBookTitle(title)}`));
  }

  const prompt = (request.mood_prompt ?? "").trim();
  if (prompt) {
    const snippet =
      prompt.length > 42
        ? `${prompt
            .slice(0, 42)
            .replace(/\s+\S*$/, "")
            .replace(/[\s.,;:\-–—]+$/, "")}…`
        : prompt;
    bits.push(`"${snippet}"`);
  }

  const spice = formatSpiceLabel(request.spice_level);
  if (spice) bits.push(spice);

  if (request.length_pref && request.length_pref !== "any") {
    const lengthLabel = optionShortLabel(LENGTH_OPTIONS, request.length_pref);
    if (lengthLabel) bits.push(`${lengthLabel} read`);
  }

  if (bits.length > 0) return bits.join(" · ");

  const titles = historyItemRecs(item)
    .map((rec) => shortBookTitle(rec.title))
    .filter(Boolean);
  if (titles.length === 1) return titles[0];
  if (titles.length === 2) return `${titles[0]} & ${titles[1]}`;
  if (titles.length > 2) {
    return `${titles[0]}, ${titles[1]} & ${titles.length - 2} more`;
  }

  return "Personalized picks";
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
  if (bits.length === 0) return null;
  return (
    <div class="rec-submeta">
      {bits.map((bit, index) => (
        <span key={index} class="rec-submeta-item">
          {bit}
        </span>
      ))}
    </div>
  );
}

/** Shelf badge via `formatLibraryShelfBadge` (kept as the legacy HTML). */
function shelfBadgeBits(shelf: string | null | undefined): ComponentChildren[] {
  const html = formatLibraryShelfBadge(shelf);
  return html ? [<span dangerouslySetInnerHTML={{ __html: html }} />] : [];
}

/** Blurb with clean word-boundary preview + expand toggle. */
function Blurb({ text, id }: { text: string; id: string }) {
  const [expanded, setExpanded] = useState(false);
  const blurb = truncateBlurb(text);
  if (!blurb.full) return null;

  return (
    <div class="rec-blurb-wrap">
      <div class="blurb-label">Blurb</div>
      <p class="rec-desc" id={id}>
        {expanded || !blurb.isLong ? blurb.full : blurb.preview}
      </p>
      {blurb.isLong ? (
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
  const hasEpubSources =
    Array.isArray(book.sources) &&
    book.sources.some((source) => source.can_send_to_kindle);
  const promoteSaveToTbr = !book.enriching && !hasEpubSources;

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

      <div class="rec-card-footer">
        <div
          class="rec-sources-slot"
          data-wired={book.enriching ? "0" : "1"}
        >
          <RecSources book={book} />
        </div>

        <div class="shelf-actions">
          <button
            type="button"
            class={
              promoteSaveToTbr
                ? "btn btn-primary btn-sm search-save-shelf-btn"
                : "btn btn-secondary btn-sm search-save-shelf-btn"
            }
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
            class="btn btn-ghost btn-sm search-save-shelf-btn"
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

  const hasEpubSources =
    Array.isArray(book.sources) &&
    book.sources.some((source) => source.can_send_to_kindle);
  const promoteStartReading = !book.enriching && !hasEpubSources;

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

      <div class="rec-card-footer">
        <div
          class="rec-sources-slot"
          data-wired={book.enriching ? "0" : "1"}
        >
          <RecSources book={book} />
        </div>

        <div class="shelf-actions">
          <button
            type="button"
            class={
              promoteStartReading
                ? "btn btn-primary btn-sm save-shelf-btn"
                : "btn btn-secondary btn-sm save-shelf-btn"
            }
            data-idx={index}
            data-shelf="currently-reading"
            disabled={savingShelf !== null || savedShelf === "currently-reading"}
            onClick={() => {
              void handleSave("currently-reading");
            }}
          >
            {savedShelf === "currently-reading" ? "✓ Reading" : "Start Reading"}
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
            {savedShelf === "read" ? "✓ Read" : "Already Read"}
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
            {savedShelf === "dismissed" ? "✓ Dismissed" : "Not for Me"}
          </button>
        </div>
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
  const restoreBannerRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  const [customTropeInput, setCustomTropeInput] = useState("");
  const [searchedQuery, setSearchedQuery] = useState("");
  const [editingMoods, setEditingMoods] = useState(false);

  /* Track append-batch boundaries so the "Page II · More picks" divider can be
     rendered between doom-scroll batches (legacy `appendRecommendationCards`). */
  const [batchStarts, setBatchStarts] = useState<number[]>([]);
  const prevRecStats = useRef({ length: 0, batch: recBatchCount.value });

  const recs = recommendations.value;
  const history = recommendationHistory.value;
  const restoredHistory = restoredHistoryItem.value;
  const tbrPick = tbrPickResult.value;
  const tbrRecs = tbrPick?.recommendations ?? [];
  const selectedSet = selectedTropes.value;
  const activeMoodId = activeSavedMoodId.value;
  const moodsCount = savedMoods.value.length;

  const showLoadMore = doomScrollActive.value || recLoadingMore.value;
  const recCount = recs.length;

  useEffect(() => {
    if (moodsCount === 0 && editingMoods) {
      setEditingMoods(false);
    }
  }, [moodsCount, editingMoods]);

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
    const date = formatHistoryShortDate(item.created_at);
    showToast(
      `Restored ${restored.length} ${restored.length === 1 ? "pick" : "picks"}${date ? ` from ${date}` : ""}.`,
    );
    requestAnimationFrame(() => {
      const target = restoreBannerRef.current ?? recResultsRef.current;
      target?.scrollIntoView({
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
  const hasAnyTropeCount = TROPE_GROUPS.some((group) =>
    group.items.some((trope) => (counts[trope.toLowerCase()] ?? 0) > 0),
  );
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
          <div class="hero-top-row row-between">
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
              placeholder="Search by title, author, ISBN, or Goodreads link..."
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
              <div class="section-label-actions">
                {moodsCount > 0 ? (
                  <button
                    type="button"
                    class={
                      editingMoods
                        ? "link-btn mood-edit-toggle is-active"
                        : "link-btn mood-edit-toggle"
                    }
                    id="edit-moods-btn"
                    aria-pressed={editingMoods ? "true" : "false"}
                    onClick={() => setEditingMoods((value) => !value)}
                  >
                    {editingMoods ? "Done" : "Edit"}
                  </button>
                ) : null}
                <button
                  type="button"
                  class="link-btn"
                  id="save-mood-btn"
                  onClick={openSaveMoodModal}
                >
                  + Save Current Mood
                </button>
              </div>
            </div>
            <div id="saved-moods-list" class="mood-chips">
              {savedMoods.value.length === 0 ? (
                <span class="small muted">
                  No saved moods yet — pick some tropes or use Mood Swipe to
                  create one.
                </span>
              ) : (
                savedMoods.value.map((mood) => {
                  const isActive = activeMoodId === mood.id;
                  const wrapClasses = ["mood-pill-wrap"];
                  if (isActive) wrapClasses.push("is-active");
                  if (editingMoods) wrapClasses.push("is-editing");
                  return (
                    <span key={mood.id} class={wrapClasses.join(" ")}>
                      <button
                        type="button"
                        class="mood-pill-btn"
                        data-mood-id={mood.id}
                        aria-pressed={isActive ? "true" : "false"}
                        onClick={() => {
                          applyMoodToDiscover(mood);
                          showToast(`Loaded mood: ${mood.name}`);
                        }}
                      >
                        {mood.name}
                      </button>
                      {editingMoods ? (
                        <button
                          type="button"
                          class="mood-pill-del"
                          data-del-mood={mood.id}
                          title={`Delete "${mood.name}"`}
                          aria-label={`Delete saved mood ${mood.name}`}
                          onClick={() => {
                            void deleteSavedMood(mood.id, mood.name);
                          }}
                        >
                          ×
                        </button>
                      ) : null}
                    </span>
                  );
                })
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
            {hasAnyTropeCount ? (
              <p class="small muted trope-count-note">
                (n) = books in your library tagged with that trope
              </p>
            ) : null}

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
                  const count = counts[trope.toLowerCase()] ?? 0;
                  return (
                    <button
                      key={trope}
                      type="button"
                      class={isSelected ? "chip selected" : "chip"}
                      aria-pressed={isSelected ? "true" : "false"}
                      data-trope={trope}
                      title={
                        count > 0
                          ? `${count} book${count === 1 ? "" : "s"} in your library tagged with this trope`
                          : undefined
                      }
                      onClick={() => {
                        toggleTrope(trope);
                      }}
                    >
                      {trope}
                      {count > 0 ? (
                        <span class="chip-count">({count})</span>
                      ) : null}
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
                clearActiveSavedMood();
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
                    class={
                      selectedWarnings.value.size === 0
                        ? "link-btn hidden"
                        : "link-btn"
                    }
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
                      clearActiveSavedMood();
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
                      clearActiveSavedMood();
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
                      clearActiveSavedMood();
                    }}
                  />
                  <div id="quick-loved-books" class="quick-picks">
                    {quickPicks.value.lovedBooks.map((book, index) => (
                      <button
                        key={`${book.id}:${index}`}
                        type="button"
                        class="quick-pick"
                        data-book={book.title}
                        title={book.title}
                        onClick={() => addSimilarBook(book.title)}
                      >
                        + {shortBookTitle(book.title)}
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
                      clearActiveSavedMood();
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
                title="Match books already on your To Be Read shelf to your selected mood & tropes"
                onClick={() => {
                  void handleTbrPick("mood");
                }}
              >
                § Match From My TBR
              </button>
              <button
                type="button"
                class="btn btn-ghost btn-lg"
                id="tbr-spin-btn"
                title="Pick a random surprise book from your To Be Read shelf"
                onClick={() => {
                  void handleTbrPick("random");
                }}
              >
                ↻ TBR Roulette
              </button>
            </div>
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
            {history.map((item, index) => {
              const count = historyItemRecs(item).length;
              const dateTime = formatHistoryDateTime(item.created_at);
              const isRestored = restoredHistory?.id === item.id;
              return (
                <button
                  key={`${item.id}:${index}`}
                  type="button"
                  class={isRestored ? "history-item is-active" : "history-item"}
                  data-hist-idx={index}
                  onClick={() => handleRestoreHistory(item)}
                >
                  <span class="history-item-title">
                    <strong>{historyItemLabel(item)}</strong>
                  </span>
                  <span class="small muted history-item-meta">
                    {`${count} ${count === 1 ? "book" : "books"}${
                      dateTime ? ` · ${dateTime}` : ""
                    }`}
                  </span>
                </button>
              );
            })}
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

        {restoredHistory && recs.length > 0 && !tbrPick ? (
          <div
            class="history-restore-banner"
            role="status"
            ref={restoreBannerRef}
          >
            <div class="history-restore-info">
              <span class="history-restore-eyebrow">
                {[
                  "Past Search",
                  formatHistoryShortDate(restoredHistory.created_at),
                  `${recs.length} ${recs.length === 1 ? "book" : "books"}`,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
              <span class="history-restore-label">
                {historyItemLabel(restoredHistory)}
              </span>
            </div>
            <button
              type="button"
              class="link-btn history-restore-dismiss"
              onClick={dismissRestoredHistory}
            >
              Dismiss
            </button>
          </div>
        ) : null}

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
