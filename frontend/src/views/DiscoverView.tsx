/**
 * Find a Book (`#tab-discover`) — "One Line" edition.
 *
 * A calm, prompt-first discovery experience:
 * - Compose phase: one elevated prompt input with an inline Find button,
 *   quiet toggles underneath (Saved moods popover, Browse tropes sheet with
 *   Want/Skip + Hard no's, Fine-tune sheet with segmented controls), and a
 *   quiet empty state (Recent searches, From your shelf TBR Match / Roulette
 *   tiles, and catalog search / Mood Swipe links).
 * - Results phase: the form folds into a slim sticky summary bar ("Edit"
 *   reopens the prompt with previous results quietly below), putting the
 *   recommended book cards front and center immediately on both desktop and
 *   mobile.
 * - Direct catalog search: a dedicated, clutter-free lookup view with
 *   progressive EPUB/source enrichment.
 */

import { Fragment } from "preact";
import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  DirectSearchBook,
  DiscoveryDial,
  FriendFavorite,
  Recommendation,
  RecommendationHistoryItem,
  RecommendationRequest,
  SavedMood,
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
  latestProfile,
  openSaveMoodModal,
  readerSettings,
  refreshHeaderStats,
  showToast,
  switchTab,
} from "../state/app";
import {
  activeSavedMoodId,
  activeTropeTab,
  addCustomTrope,
  addFriendFavoriteToTbr,
  addSimilarAuthor,
  addSimilarBook,
  applyMoodToDiscover,
  autoDoomScrollCount,
  autoLoadMoreRecommendations,
  cancelActiveRecJob,
  clearActiveSavedMood,
  clearDirectBookSearch,
  clearRecentBookSearches,
  clearSelectedTropes,
  clearWarnings,
  completedSeriesOnly,
  deleteSavedMood,
  directSearchError,
  directSearchFocusNonce,
  directSearchHasRun,
  directSearchLoading,
  directSearchQuery,
  directSearchResults,
  discoverMode,
  discoveryDial,
  dismissRestoredHistory,
  doomScrollActive,
  doomScrollExhausted,
  friendFavorites,
  friendFavoritesLoaded,
  friendFavoritesLoading,
  lastRecPayload,
  lengthPref,
  loadFriendFavorites,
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
  recentBookSearches,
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
  setSeriesPreference,
  similarAuthors,
  similarTo,
  spicePref,
  standaloneOnly,
  tbrPickLoading,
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
import { setSwipeMode } from "../state/swipe";
import { addToWatchlist, findWatchedItem } from "../state/watchlist";

/* ------------------------------------------------------------------ */
/* Constants & formatting helpers                                      */
/* ------------------------------------------------------------------ */

interface SelectOption {
  value: string;
  label: string;
  short: string;
}

const SPICE_OPTIONS: readonly SelectOption[] = [
  { value: "any", label: "Any", short: "Any" },
  { value: "none / closed door", label: "No spice / Closed door", short: "None" },
  { value: "mild / fade to black", label: "Mild / Fade to black", short: "Mild" },
  { value: "medium / open door", label: "Medium / Open door", short: "Medium" },
  { value: "high / spicy", label: "High / Very spicy", short: "Spicy" },
];

const LENGTH_OPTIONS: readonly SelectOption[] = [
  { value: "any", label: "Any", short: "Any" },
  { value: "short", label: "Short (< 300p)", short: "Short" },
  { value: "medium", label: "Medium (300–450p)", short: "Medium" },
  { value: "long", label: "Chunky (450p+)", short: "Chunky" },
];

const COUNT_OPTIONS: readonly SelectOption[] = [
  { value: "4", label: "4 books", short: "4" },
  { value: "6", label: "6 books", short: "6" },
  { value: "9", label: "9 books", short: "9" },
];

const DISCOVERY_DIAL_OPTIONS: readonly {
  value: DiscoveryDial;
  label: string;
  short: string;
}[] = [
  { value: "comfort", label: "Comfort Hits", short: "Comfort hits" },
  { value: "balanced", label: "Balanced", short: "Balanced" },
  { value: "hidden_gems", label: "Hidden Gems", short: "Hidden gems" },
];

const HARD_NOS_TAB = "Hard no's";

const DEFAULT_LOADING_TEXT =
  "Searching published catalogs, verifying editions, and checking sources...";

type DiscoverPhase = "compose" | "results";
type ResultsKind = "mood" | "tbr" | "roulette";
type ActiveSheet = null | "tropes" | "tune";
type TropeSheetMode = "want" | "skip";

function optionShortLabel(
  options: readonly SelectOption[],
  value: string,
): string {
  const option = options.find((item) => item.value === value);
  return option ? option.short : "";
}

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

/** Count how many non-default adjustments are active in Fine-tune. */
function countFineTuneAdjustments(): number {
  let count = 0;
  if (spicePref.value !== "any") count += 1;
  if (lengthPref.value !== "any") count += 1;
  if (recsCount.value !== 6) count += 1;
  if (standaloneOnly.value) count += 1;
  if (completedSeriesOnly.value) count += 1;
  if (newReleasesOnly.value) count += 1;
  if (!useTasteProfile.value) count += 1;
  if (discoveryDial.value !== "balanced") count += 1;
  if (splitCsv(similarTo.value).length > 0) count += 1;
  if (splitCsv(similarAuthors.value).length > 0) count += 1;
  return count;
}

/** Build the concise subtitle for the sticky results summary bar. */
function buildActiveFilterBits(): string[] {
  const bits: string[] = [];
  for (const trope of selectedTropes.value) bits.push(trope);
  for (const avoid of selectedAvoidTropes.value) {
    bits.push(`no ${avoid.toLowerCase()}`);
  }
  for (const warning of selectedWarnings.value) {
    bits.push(`no ${warning.toLowerCase()}`);
  }
  if (spicePref.value !== "any") {
    const label = optionShortLabel(SPICE_OPTIONS, spicePref.value);
    if (label) bits.push(`${label} spice`);
  }
  if (lengthPref.value !== "any") {
    const label = optionShortLabel(LENGTH_OPTIONS, lengthPref.value);
    if (label) bits.push(`${label.toLowerCase()} read`);
  }
  if (standaloneOnly.value) bits.push("standalones");
  if (completedSeriesOnly.value) bits.push("finished series");
  if (newReleasesOnly.value) bits.push("new releases");
  if (discoveryDial.value !== "balanced") {
    const dialLabel = optionShortLabel(DISCOVERY_DIAL_OPTIONS, discoveryDial.value);
    if (dialLabel) bits.push(dialLabel);
  }

  const refCount =
    splitCsv(similarTo.value).length + splitCsv(similarAuthors.value).length;
  if (refCount > 0) {
    bits.push(`${refCount} reference${refCount === 1 ? "" : "s"}`);
  }
  return bits;
}

/** Short preview string for a saved mood inside the popover. */
function savedMoodPreview(mood: SavedMood): string {
  const bits: string[] = [];
  if (mood.mood_prompt?.trim()) bits.push(mood.mood_prompt.trim());
  if (mood.tropes?.length) bits.push(...mood.tropes.slice(0, 3));
  const spice = formatSpiceLabel(mood.spice_level);
  if (spice) bits.push(spice);
  if (mood.length_pref && mood.length_pref !== "any") {
    const len = optionShortLabel(LENGTH_OPTIONS, mood.length_pref);
    if (len) bits.push(len);
  }
  return bits.join(" · ") || "Saved preset";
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

function formatHistoryShortDate(raw: string | null | undefined): string {
  const parsed = parseHistoryDate(raw);
  if (!parsed) return (raw || "").slice(0, 10);
  return parsed.date.toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
  });
}

function historyItemRecs(item: RecommendationHistoryItem): Recommendation[] {
  return item.response?.recommendations ?? [];
}

function historyItemLabel(item: RecommendationHistoryItem): string {
  const request: RecommendationRequest = item.request ?? {};
  const bits: string[] = [];

  const prompt = (request.mood_prompt ?? "").trim();
  if (prompt) {
    const snippet =
      prompt.length > 52
        ? `${prompt
            .slice(0, 52)
            .replace(/\s+\S*$/, "")
            .replace(/[\s.,;:\-–—]+$/, "")}…`
        : prompt;
    bits.push(snippet);
  }

  const tropes = (request.tropes ?? []).filter(Boolean);
  if (tropes.length > 0) bits.push(...tropes.slice(0, prompt ? 2 : 3));

  const authors = (request.similar_authors ?? []).filter(Boolean);
  if (authors.length > 0) bits.push(...authors.slice(0, 2));

  const books = (request.similar_books ?? []).filter(Boolean);
  if (books.length > 0) {
    bits.push(...books.slice(0, 2).map((title) => `Like ${shortBookTitle(title)}`));
  }

  const spice = formatSpiceLabel(request.spice_level);
  if (spice && bits.length < 3) bits.push(spice);

  if (request.length_pref && request.length_pref !== "any" && bits.length < 3) {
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

function errorText(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return "Something went wrong.";
}

function countWord(n: number): string {
  const words: Record<number, string> = {
    1: "One",
    2: "Two",
    3: "Three",
    4: "Four",
    5: "Five",
    6: "Six",
    7: "Seven",
    8: "Eight",
    9: "Nine",
  };
  return words[n] ?? String(n);
}

/* ------------------------------------------------------------------ */
/* Small shared pieces                                                 */
/* ------------------------------------------------------------------ */

interface SourceBook {
  title: string;
  author: string;
  isbn: string;
  published_year: number | null;
  page_count: number | null;
  cover_url: string;
  library_book_id?: number;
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

function shelfBadgeBits(shelf: string | null | undefined): ComponentChildren[] {
  const html = formatLibraryShelfBadge(shelf);
  return html ? [<span dangerouslySetInnerHTML={{ __html: html }} />] : [];
}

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

function RecSources({
  book,
  onSaved,
}: {
  book: SourceBook;
  onSaved?: (info: { bookId: number; filename: string }) => void;
}) {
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
          book_id: book.library_book_id ?? null,
        }}
        context={{
          bookId: book.library_book_id,
          onSaved,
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

function DirectSearchCard({ book, index }: DirectSearchCardProps) {
  const [savingShelf, setSavingShelf] = useState<Shelf | null>(null);
  const [watchBusy, setWatchBusy] = useState(false);

  const isWatched =
    Boolean(book.in_watchlist) || Boolean(findWatchedItem(book.title, book.author));

  const handleWatch = async (): Promise<void> => {
    if (watchBusy || isWatched) return;
    setWatchBusy(true);
    try {
      await addToWatchlist({
        title: book.title,
        author: book.author,
        isbn: book.isbn,
        cover_url: book.cover_url,
        release_date: book.release_date || "",
        published_year: book.published_year,
        auto_download: true,
      });
    } finally {
      setWatchBusy(false);
    }
  };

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
          <RecSources
            book={book}
            onSaved={({ bookId }) => {
              directSearchResults.value = directSearchResults.value.map(
                (item, idx) =>
                  idx === index && item.title === book.title
                    ? { ...item, has_epub: true, library_book_id: bookId }
                    : item,
              );
              void refreshHeaderStats();
            }}
          />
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
          {!book.has_epub ? (
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              disabled={watchBusy || isWatched}
              title="Watch this book — auto-downloads EPUB once available"
              onClick={() => void handleWatch()}
            >
              {isWatched ? "✓ Watching" : watchBusy ? "Watching…" : "◎ Watch"}
            </button>
          ) : null}
        </div>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* TBR Roulette / Match card                                           */
/* ------------------------------------------------------------------ */

type TbrShelfAction = "currently-reading" | "read" | "dismissed";

interface TbrPickCardProps {
  book: Recommendation;
  index: number;
}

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
          <RecSources
            book={book}
            onSaved={({ bookId }) => {
              directSearchResults.value = directSearchResults.value.map(
                (item, idx) =>
                  idx === index && item.title === book.title
                    ? { ...item, has_epub: true, library_book_id: bookId }
                    : item,
              );
              void refreshHeaderStats();
            }}
          />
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
/* Friends' 5★ favorite card                                          */
/* ------------------------------------------------------------------ */

function friendShelfLabel(shelf: string): string {
  switch (shelf) {
    case "to-read":
      return "On your TBR";
    case "currently-reading":
      return "Currently Reading";
    case "read":
      return "On your Read shelf";
    case "dnf":
      return "Set aside (DNF)";
    case "dismissed":
      return "Dismissed";
    default:
      return "In your library";
  }
}

function FriendFavoriteCard({ item }: { item: FriendFavorite }) {
  const [busy, setBusy] = useState(false);

  const handleAdd = async (): Promise<void> => {
    if (busy || item.in_my_library) return;
    setBusy(true);
    try {
      await addFriendFavoriteToTbr(item);
    } finally {
      setBusy(false);
    }
  };

  return (
    <article class="friend-pick-card">
      <div class="friend-pick-cover">
        <BookCover
          title={item.title}
          author={item.author}
          coverUrl={item.cover_url}
          variant="card"
          fallback="text"
          alt={item.title}
          loading="lazy"
        />
      </div>
      <div class="friend-pick-body">
        <div class="friend-pick-meta">
          <h4 class="friend-pick-title">{item.title}</h4>
          <div class="friend-pick-author">
            {item.author || "Unknown author"}
          </div>
        </div>
        <div class="friend-pick-badges">
          <span class="friend-loved-badge">★ {item.friend_label}</span>
          {item.has_epub ? (
            <span class="swipe-epub-badge">↓ EPUB ready</span>
          ) : null}
        </div>
        <div class="friend-pick-action">
          {item.in_my_library ? (
            <span class="friend-shelf-badge">
              {friendShelfLabel(item.my_shelf)}
            </span>
          ) : (
            <button
              type="button"
              class="btn btn-secondary btn-sm friend-add-tbr-btn"
              disabled={busy}
              onClick={() => void handleAdd()}
            >
              {busy ? "Adding…" : "+ Add to TBR"}
            </button>
          )}
        </div>
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* Bottom sheets: Browse Tropes & Fine-tune                            */
/* ------------------------------------------------------------------ */

function TropesSheet({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [sheetMode, setSheetMode] = useState<TropeSheetMode>("want");
  const [customInput, setCustomInput] = useState("");
  const tab = activeTropeTab.value;
  const counts = tropeCounts.value;

  if (!open) return null;

  const isHardNos = tab === HARD_NOS_TAB;
  const activeGroup =
    TROPE_GROUPS.find((group) => group.label === tab) ?? TROPE_GROUPS[0];

  const wantedCount = selectedTropes.value.size;
  const skippedCount =
    selectedAvoidTropes.value.size + selectedWarnings.value.size;

  const handleTropeTap = (trope: string): void => {
    if (sheetMode === "want") {
      if (selectedAvoidTropes.value.has(trope)) toggleAvoidTrope(trope);
      toggleTrope(trope);
    } else {
      if (selectedTropes.value.has(trope)) toggleTrope(trope);
      toggleAvoidTrope(trope);
    }
  };

  const handleAddCustom = (event: Event): void => {
    event.preventDefault();
    const trimmed = customInput.trim();
    if (!trimmed) return;
    if (sheetMode === "want") {
      addCustomTrope(trimmed);
    } else {
      const additions = splitCsv(trimmed);
      for (const item of additions) {
        if (selectedTropes.value.has(item)) toggleTrope(item);
        if (!selectedAvoidTropes.value.has(item)) toggleAvoidTrope(item);
      }
    }
    setCustomInput("");
  };

  const handleClearAll = (): void => {
    clearSelectedTropes();
    clearWarnings();
  };

  return (
    <div
      class="ol-sheet-layer"
      role="dialog"
      aria-modal="true"
      aria-label="Browse tropes"
    >
      <div class="ol-sheet-backdrop" onClick={onClose} />
      <div class="ol-bsheet">
        <div class="ol-sheet-head">
          <div>
            <span class="field-label">Tropes &amp; vibes</span>
            <h3>Browse tropes</h3>
          </div>
          <button
            type="button"
            class="ol-xbtn"
            aria-label="Close"
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <div class="ol-sheet-body">
          {!isHardNos ? (
            <div class="ol-sheet-mode-row">
              <div class="ol-seg" role="radiogroup" aria-label="Trope mode">
                <button
                  type="button"
                  role="radio"
                  aria-checked={sheetMode === "want" ? "true" : "false"}
                  class={sheetMode === "want" ? "on" : undefined}
                  onClick={() => setSheetMode("want")}
                >
                  ＋ Want
                </button>
                <button
                  type="button"
                  role="radio"
                  aria-checked={sheetMode === "skip" ? "true" : "false"}
                  class={sheetMode === "skip" ? "on" : undefined}
                  onClick={() => setSheetMode("skip")}
                >
                  ⊘ Skip
                </button>
              </div>
              <span class="ol-mode-hint">
                {sheetMode === "want"
                  ? "Tap what you're craving"
                  : "Tap anything that's a hard no"}
              </span>
            </div>
          ) : (
            <div class="ol-sheet-mode-row">
              <span class="ol-mode-hint" style={{ marginLeft: 0 }}>
                Tap any dealbreakers to exclude from recommendations
              </span>
            </div>
          )}

          <div class="ol-gtabs" role="tablist">
            {TROPE_GROUPS.map((group) => {
              const picked = group.items.filter(
                (t) =>
                  selectedTropes.value.has(t) ||
                  selectedAvoidTropes.value.has(t),
              ).length;
              const active = !isHardNos && group.label === activeGroup.label;
              return (
                <button
                  key={group.label}
                  type="button"
                  role="tab"
                  aria-selected={active ? "true" : "false"}
                  class={active ? "on" : undefined}
                  onClick={() => setActiveTropeTab(group.label)}
                >
                  {group.label}
                  {picked > 0 ? <span class="gc">{picked}</span> : null}
                </button>
              );
            })}
            <button
              type="button"
              role="tab"
              aria-selected={isHardNos ? "true" : "false"}
              class={isHardNos ? "on" : undefined}
              onClick={() => setActiveTropeTab(HARD_NOS_TAB)}
            >
              {HARD_NOS_TAB}
              {selectedWarnings.value.size > 0 ? (
                <span class="gc">{selectedWarnings.value.size}</span>
              ) : null}
            </button>
          </div>

          {isHardNos ? (
            <div class="ol-chip-grid" id="warning-chips">
              {CONTENT_WARNINGS.map((warning) => {
                const isSkipped = selectedWarnings.value.has(warning);
                return (
                  <button
                    key={warning}
                    type="button"
                    class={isSkipped ? "ol-chip no" : "ol-chip"}
                    aria-pressed={isSkipped ? "true" : "false"}
                    data-warning={warning}
                    onClick={() => toggleWarning(warning)}
                  >
                    {warning}
                  </button>
                );
              })}
            </div>
          ) : (
            <Fragment>
              <div class="ol-chip-grid" id="trope-groups">
                {activeGroup.items.map((trope) => {
                  const isWanted = selectedTropes.value.has(trope);
                  const isSkipped = selectedAvoidTropes.value.has(trope);
                  const count = counts[trope.toLowerCase()] ?? 0;
                  const cls = isWanted
                    ? "ol-chip on"
                    : isSkipped
                      ? "ol-chip no"
                      : "ol-chip";
                  return (
                    <button
                      key={trope}
                      type="button"
                      class={cls}
                      aria-pressed={isWanted || isSkipped ? "true" : "false"}
                      data-trope={trope}
                      title={
                        count > 0
                          ? `${count} book${count === 1 ? "" : "s"} in your library tagged with this trope`
                          : undefined
                      }
                      onClick={() => handleTropeTap(trope)}
                    >
                      {trope}
                    </button>
                  );
                })}
              </div>

              <form class="ol-add-row" onSubmit={handleAddCustom}>
                <input
                  type="text"
                  id="custom-trope-input"
                  class="ol-field-input"
                  placeholder={
                    sheetMode === "want"
                      ? "+ Add your own trope"
                      : "+ Add a trope to skip"
                  }
                  enterkeyhint="done"
                  value={customInput}
                  onInput={(event) => setCustomInput(event.currentTarget.value)}
                />
                <button
                  type="submit"
                  class="btn btn-secondary btn-sm"
                  id="add-trope-btn"
                >
                  Add
                </button>
              </form>
            </Fragment>
          )}
        </div>

        <div class="ol-sheet-foot">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            id="clear-tropes-btn"
            disabled={wantedCount === 0 && skippedCount === 0}
            onClick={handleClearAll}
          >
            Clear all
          </button>
          <span class="ol-sheet-count">
            {wantedCount} wanted · {skippedCount} skipped
          </span>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            onClick={onClose}
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}

function FineTuneSheet({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  if (!open) return null;

  const adjustments = countFineTuneAdjustments();

  const handleReset = (): void => {
    spicePref.value = "any";
    lengthPref.value = "any";
    recsCount.value = 6;
    setSeriesPreference("any");
    newReleasesOnly.value = false;
    useTasteProfile.value = true;
    discoveryDial.value = "balanced";
    similarTo.value = "";
    similarAuthors.value = "";
    clearActiveSavedMood();
  };

  return (
    <div
      class="ol-sheet-layer"
      role="dialog"
      aria-modal="true"
      aria-label="Fine-tune recommendations"
    >
      <div class="ol-sheet-backdrop" onClick={onClose} />
      <div class="ol-bsheet">
        <div class="ol-sheet-head">
          <div>
            <span class="field-label">Refine</span>
            <h3>Fine-tune</h3>
          </div>
          <button
            type="button"
            class="ol-xbtn"
            aria-label="Close"
            onClick={onClose}
          >
            ×
          </button>
        </div>

        <div class="ol-sheet-body">
          <div class="ol-fgroup">
            <span class="field-label">Spice</span>
            <div class="ol-seg full" role="radiogroup" aria-label="Spice level">
              {SPICE_OPTIONS.map((option) => {
                const active = spicePref.value === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={active ? "true" : "false"}
                    class={active ? "on" : undefined}
                    onClick={() => {
                      spicePref.value = option.value;
                      clearActiveSavedMood();
                    }}
                  >
                    {option.short}
                  </button>
                );
              })}
            </div>
          </div>

          <div class="ol-fgroup">
            <span class="field-label">Length</span>
            <div class="ol-seg full" role="radiogroup" aria-label="Book length">
              {LENGTH_OPTIONS.map((option) => {
                const active = lengthPref.value === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={active ? "true" : "false"}
                    class={active ? "on" : undefined}
                    onClick={() => {
                      lengthPref.value = option.value;
                      clearActiveSavedMood();
                    }}
                  >
                    {option.short}
                  </button>
                );
              })}
            </div>
          </div>

          <div class="ol-fgroup">
            <span class="field-label">Discovery Mix</span>
            <div
              class="ol-seg full"
              role="radiogroup"
              aria-label="Discovery mix"
            >
              {DISCOVERY_DIAL_OPTIONS.map((option) => {
                const active = discoveryDial.value === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={active ? "true" : "false"}
                    class={active ? "on" : undefined}
                    onClick={() => {
                      discoveryDial.value = option.value;
                      clearActiveSavedMood();
                    }}
                  >
                    {option.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div class="ol-fgroup">
            <span class="field-label">How many</span>
            <div class="ol-seg" role="radiogroup" aria-label="Number of books">
              {COUNT_OPTIONS.map((option) => {
                const active = String(recsCount.value) === option.value;
                return (
                  <button
                    key={option.value}
                    type="button"
                    role="radio"
                    aria-checked={active ? "true" : "false"}
                    class={active ? "on" : undefined}
                    onClick={() => {
                      recsCount.value = Number.parseInt(option.value, 10) || 6;
                    }}
                  >
                    {option.label}
                  </button>
                );
              })}
            </div>
          </div>

          <div class="ol-fgroup">
            <span class="field-label">Only show</span>
            <div class="ol-chip-grid">
              <button
                type="button"
                class={standaloneOnly.value ? "ol-chip on" : "ol-chip"}
                aria-pressed={standaloneOnly.value ? "true" : "false"}
                onClick={() => toggleStandaloneOnly()}
              >
                Standalone only
              </button>
              <button
                type="button"
                class={completedSeriesOnly.value ? "ol-chip on" : "ol-chip"}
                aria-pressed={completedSeriesOnly.value ? "true" : "false"}
                onClick={() => toggleCompletedSeriesOnly()}
              >
                Completed series only
              </button>
              <button
                type="button"
                class={newReleasesOnly.value ? "ol-chip on" : "ol-chip"}
                aria-pressed={newReleasesOnly.value ? "true" : "false"}
                title="Prioritize recently published books (works best with Hardcover configured)"
                onClick={() => {
                  newReleasesOnly.value = !newReleasesOnly.value;
                }}
              >
                New releases only
              </button>
              <button
                type="button"
                class={useTasteProfile.value ? "ol-chip on" : "ol-chip"}
                aria-pressed={useTasteProfile.value ? "true" : "false"}
                onClick={() => {
                  useTasteProfile.value = !useTasteProfile.value;
                }}
              >
                Use my Taste Profile
              </button>
            </div>
          </div>

          <div class="ol-fgroup">
            <span class="field-label">Books you've been loving lately</span>
            <input
              type="text"
              id="similar-books-input"
              class="ol-field-input"
              placeholder="e.g. Fourth Wing, The Night Circus"
              value={similarTo.value}
              onInput={(event) => {
                similarTo.value = event.currentTarget.value;
                clearActiveSavedMood();
              }}
            />
            {quickPicks.value.lovedBooks.length > 0 ? (
              <div id="quick-loved-books" class="quick-picks">
                {quickPicks.value.lovedBooks.map((book, index) => (
                  <button
                    key={`${book.id}:${index}`}
                    type="button"
                    class="quick-pick"
                    title={book.title}
                    onClick={() => addSimilarBook(book.title)}
                  >
                    + {shortBookTitle(book.title)}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <div class="ol-fgroup" style={{ marginBottom: 0 }}>
            <span class="field-label">Authors you enjoy</span>
            <input
              type="text"
              id="similar-authors-input"
              class="ol-field-input"
              placeholder="e.g. Emily Henry, T. Kingfisher"
              value={similarAuthors.value}
              onInput={(event) => {
                similarAuthors.value = event.currentTarget.value;
                clearActiveSavedMood();
              }}
            />
            {quickPicks.value.topAuthors.length > 0 ? (
              <div id="quick-fav-authors" class="quick-picks">
                {quickPicks.value.topAuthors.map((author, index) => (
                  <button
                    key={`${author.author}:${index}`}
                    type="button"
                    class="quick-pick"
                    onClick={() => addSimilarAuthor(author.author)}
                  >
                    + {author.author}
                  </button>
                ))}
              </div>
            ) : null}
          </div>
        </div>

        <div class="ol-sheet-foot">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            disabled={adjustments === 0}
            onClick={handleReset}
          >
            Reset
          </button>
          <span class="ol-sheet-count">
            {adjustments > 0
              ? `${adjustments} adjustment${adjustments === 1 ? "" : "s"}`
              : "Defaults"}
          </span>
          <button
            type="button"
            class="btn btn-primary btn-sm"
            onClick={onClose}
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Main DiscoverView ("One Line")                                      */
/* ------------------------------------------------------------------ */

export function DiscoverView() {
  const mode = discoverMode.value;
  const isSearch = mode === "search";
  const isActiveTab = activeTab.value === "discover";

  const promptRef = useRef<HTMLTextAreaElement | null>(null);
  const searchInputRef = useRef<HTMLInputElement | null>(null);
  const modeSwitchRef = useRef<HTMLDivElement | null>(null);
  const sentinelRef = useRef<HTMLDivElement | null>(null);
  const moodsWrapRef = useRef<HTMLDivElement | null>(null);

  const [phase, setPhase] = useState<DiscoverPhase>("compose");
  const [resultsKind, setResultsKind] = useState<ResultsKind>("mood");
  const [activeSheet, setActiveSheet] = useState<ActiveSheet>(null);
  const [moodsOpen, setMoodsOpen] = useState(false);
  const [editingMoods, setEditingMoods] = useState(false);
  const [showAllRecent, setShowAllRecent] = useState(false);
  const [searchedQuery, setSearchedQuery] = useState("");

  /* Track append-batch boundaries for "Page II · More picks" dividers. */
  const [batchStarts, setBatchStarts] = useState<number[]>([]);
  const prevRecStats = useRef({ length: 0, batch: recBatchCount.value });

  const recs = recommendations.value;
  const history = recommendationHistory.value;
  const restoredHistory = restoredHistoryItem.value;
  const tbrPick = tbrPickResult.value;
  const tbrRecs = tbrPick?.recommendations ?? [];
  const moods = savedMoods.value;
  const activeMoodId = activeSavedMoodId.value;
  const tbrCount = latestProfile.value?.stats?.to_read ?? 0;
  const friendPicks = friendFavorites.value;
  const friendCount = readerSettings.value?.friend_count ?? 0;

  const showLoadMore = doomScrollActive.value || recLoadingMore.value;
  const recCount = recs.length;
  const hasAnyResults = recCount > 0 || tbrRecs.length > 0;

  /* Keep the sliding pill under the active By Mood / Search a Book button. */
  useEffect(() => {
    if (!isActiveTab) return;
    const container = modeSwitchRef.current;
    if (!container) return;

    let resizeTimer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;

    const sync = (instant = false): void => {
      syncSlidingIndicator(container, ".discover-mode-btn.active", {
        mode: "pill",
        instant,
      });
    };

    const raf = requestAnimationFrame(() => sync(false));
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
          // Font loading failed — indicator is already positioned.
        });
    }

    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      window.removeEventListener("resize", onResize);
    };
  }, [mode, isActiveTab]);

  /* Focus the direct search box whenever Search a Book opens or is triggered. */
  const searchFocusNonce = directSearchFocusNonce.value;
  useEffect(() => {
    if (!isActiveTab || !isSearch) return;
    const raf = requestAnimationFrame(() => {
      searchInputRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [isActiveTab, isSearch, searchFocusNonce]);

  /* Lazily load friends' 4.5–5★ favorites when Discover opens (quietly). */
  useEffect(() => {
    if (!isActiveTab) return;
    if (friendCount <= 0) return;
    if (friendFavoritesLoaded.value || friendFavoritesLoading.value) return;
    void loadFriendFavorites({ quiet: true });
  }, [
    isActiveTab,
    friendCount,
    friendFavoritesLoaded.value,
    friendFavoritesLoading.value,
  ]);

  /* Auto-enter results phase if a recommendation job is resumed on boot. */
  const didCheckBootJob = useRef(false);
  useEffect(() => {
    if (didCheckBootJob.current) return;
    if (recLoading.value || recJobActive.value) {
      didCheckBootJob.current = true;
      setResultsKind(tbrPickLoading.value ? "tbr" : "mood");
      setPhase("results");
    }
  }, [recLoading.value, recJobActive.value, tbrPickLoading.value]);

  /* Auto-grow prompt textarea as user types. */
  useEffect(() => {
    const el = promptRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [moodText.value, phase, mode]);

  /* Close editing mode when last mood is removed. */
  useEffect(() => {
    if (moods.length === 0 && editingMoods) setEditingMoods(false);
  }, [moods.length, editingMoods]);

  /* Escape closes sheets and the saved moods popover. */
  useEffect(() => {
    if (!activeSheet && !moodsOpen) return;
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        if (activeSheet) setActiveSheet(null);
        else if (moodsOpen) setMoodsOpen(false);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [activeSheet, moodsOpen]);

  /* Close saved moods popover on outside click. */
  useEffect(() => {
    if (!moodsOpen) return;
    const onPointerDown = (event: MouseEvent): void => {
      const target = event.target as Node | null;
      if (moodsWrapRef.current && target && !moodsWrapRef.current.contains(target)) {
        setMoodsOpen(false);
      }
    };
    document.addEventListener("mousedown", onPointerDown);
    return () => document.removeEventListener("mousedown", onPointerDown);
  }, [moodsOpen]);

  /* Lock background scroll while a bottom sheet is open. */
  useEffect(() => {
    if (!activeSheet) return;
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previous;
    };
  }, [activeSheet]);

  /* Doom-scroll sentinel observer. */
  useEffect(() => {
    if (!showLoadMore || phase !== "results") return;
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
  }, [showLoadMore, phase]);

  /* Keep batch dividers in sync with appended doom-scroll batches. */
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

  /* ---------- Actions ---------- */

  const scrollToTop = (): void => {
    if (typeof window !== "undefined") {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  };

  const handleFindSubmit = (event?: Event): void => {
    event?.preventDefault();
    if (recommendBusy) return;
    setMoodsOpen(false);
    setActiveSheet(null);
    setResultsKind("mood");
    setPhase("results");
    scrollToTop();
    void runRecommendations();
  };

  const handleTbrPick = (pickMode: "mood" | "random"): void => {
    setMoodsOpen(false);
    setActiveSheet(null);
    setResultsKind(pickMode === "random" ? "roulette" : "tbr");
    setPhase("results");
    scrollToTop();
    void runTbrPick(pickMode);
  };

  const handleEditPrompt = (): void => {
    setPhase("compose");
    setDiscoverMode("mood");
    requestAnimationFrame(() => {
      const el = promptRef.current;
      if (el) {
        el.focus();
        el.setSelectionRange(el.value.length, el.value.length);
      }
    });
  };

  const handleClearResults = (): void => {
    dismissRestoredHistory();
    tbrPickResult.value = null;
    setPhase("compose");
  };

  const handleRestoreHistory = (item: RecommendationHistoryItem): void => {
    const restored = restoreRecommendationHistoryItem(item);
    const date = formatHistoryShortDate(item.created_at);
    setMoodsOpen(false);
    setResultsKind("mood");
    setPhase("results");
    scrollToTop();
    showToast(
      `Restored ${restored.length} ${restored.length === 1 ? "pick" : "picks"}${date ? ` from ${date}` : ""}.`,
    );
  };

  const handleModeChange = (next: DiscoverMode): void => {
    setDiscoverMode(next);
    setMoodsOpen(false);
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

  const handleRunRecentBookSearch = (term: string): void => {
    setSearchedQuery(term);
    void runDirectBookSearch(term);
  };

  const handleClearBookSearch = (): void => {
    setSearchedQuery("");
    clearDirectBookSearch();
  };

  /* ---------- Derived UI state ---------- */

  const selected = Array.from(selectedTropes.value);
  const avoided = Array.from(selectedAvoidTropes.value);
  const warnings = Array.from(selectedWarnings.value);
  const tropeBadgeCount = selected.length + avoided.length + warnings.length;
  const tuneBadgeCount = countFineTuneAdjustments();
  const hasAnyInput =
    Boolean(moodText.value.trim()) ||
    tropeBadgeCount > 0 ||
    tuneBadgeCount > 0;

  const searchTotal = directSearchResults.value.length;
  const searchDone = directSearchResults.value.filter(
    (book) => !book.enriching,
  ).length;
  const searchBusy =
    directSearchLoading.value && directSearchResults.value.length === 0;
  const searchEnriching = searchTotal > 0 && searchDone < searchTotal;
  const searchEmpty =
    directSearchHasRun.value &&
    !directSearchLoading.value &&
    !directSearchError.value &&
    searchTotal === 0;

  const recommendBusy =
    recLoading.value || (recJobActive.value && !recLoadingMore.value);
  const cancelVisible =
    recLoading.value && recJobActive.value && !recEnriching.value;
  const loadingText = recStatusMessage.value || DEFAULT_LOADING_TEXT;
  const enrichText =
    recStatusMessage.value || "Checking covers & download sources…";
  const showEnrichStatus = recEnriching.value && !recLoadingMore.value;

  const batchSize = lastRecPayload.value?.count || 6;
  const loadMoreHint =
    autoDoomScrollCount.value >= MAX_AUTO_DOOM_SCROLL_BATCHES
      ? `Showing ${recCount} picks — tap to keep scrolling`
      : "Keep scrolling for more picks";
  const loadMoreEnd = `That's all ${recCount} matching picks for this mood — tweak your prompt for a fresh set.`;

  const showEmptyCard = tbrPick
    ? tbrRecs.length === 0
    : !recLoading.value &&
      !recJobActive.value &&
      recCount === 0 &&
      lastRecPayload.value !== null;

  /* Sticky summary bar copy */
  const activeBits = buildActiveFilterBits();
  const summaryTitle =
    resultsKind === "roulette"
      ? "Shelf Roulette"
      : resultsKind === "tbr"
        ? "TBR Match"
        : restoredHistory
          ? historyItemLabel(restoredHistory)
          : moodText.value.trim()
            ? `“${moodText.value.trim()}”`
            : activeBits.length > 0
              ? activeBits.slice(0, 3).join(" · ")
              : "Personalized picks";

  const summarySub =
    resultsKind === "roulette"
      ? "One surprise pick from your To Be Read shelf"
      : resultsKind === "tbr"
        ? moodText.value.trim()
          ? `“${moodText.value.trim()}”${tbrCount > 0 ? ` · from your ${tbrCount} TBR books` : ""}`
          : tbrCount > 0
            ? `Best fits from your ${tbrCount} TBR books`
            : "Best fits from your To Be Read shelf"
        : restoredHistory
          ? [
              "Past search",
              formatHistoryShortDate(restoredHistory.created_at),
              `${recCount} ${recCount === 1 ? "book" : "books"}`,
            ]
              .filter(Boolean)
              .join(" · ")
          : activeBits.length > 0
            ? activeBits.join(" · ")
            : "Tuned to your Taste Profile";

  const visibleHistory = showAllRecent ? history : history.slice(0, 4);

  /* Shared results grid renderer (used in both Results phase and Edit peek) */
  const renderResultsCards = () => (
    <div id="rec-results" class="book-grid">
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
                    Page {toRoman(batchStarts.indexOf(index) + 2)} · More picks
                  </span>
                </div>
              ) : null}
              <RecBookCard book={book} index={index} variant="discover" />
            </Fragment>
          ))}

      {showEmptyCard ? (
        <div class="card">
          <p class="muted">
            No matches found — try tweaking your prompt or saving a few books to
            your shelves first!
          </p>
        </div>
      ) : null}
    </div>
  );

  const recentBooks = recentBookSearches.value;

  return (
    <section
      id="tab-discover"
      class={isActiveTab ? "tab-panel active" : "tab-panel"}
    >
      <div
        class="discover-mode-switch"
        role="tablist"
        aria-label="How would you like to find a book?"
        ref={modeSwitchRef}
      >
        <span class="sliding-indicator" aria-hidden="true" />
        <button
          type="button"
          role="tab"
          id="discover-mode-mood-btn"
          aria-selected={!isSearch ? "true" : "false"}
          class={!isSearch ? "discover-mode-btn active" : "discover-mode-btn"}
          onClick={() => handleModeChange("mood")}
        >
          <span aria-hidden="true">✦</span>
          <span>By Mood</span>
        </button>
        <button
          type="button"
          role="tab"
          id="discover-mode-search-btn"
          aria-selected={isSearch ? "true" : "false"}
          class={isSearch ? "discover-mode-btn active" : "discover-mode-btn"}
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
          <span>Search a Book</span>
        </button>
      </div>

      {/* ==================== DIRECT CATALOG SEARCH ==================== */}
      {isSearch ? (
        <div class="ol-wrap">
          <div class="ol-compose-col">
            <div class="eyebrow">Book Lookup</div>
            <h2 class="ol-heading">
              Search for a <em>book</em>
            </h2>

            <form
              id="direct-book-search-form"
              class="ol-searchbox"
              onSubmit={handleSearchSubmit}
            >
              <svg
                viewBox="0 0 24 24"
                width={18}
                height={18}
                fill="none"
                stroke="currentColor"
                stroke-width="1.75"
                stroke-linecap="round"
                aria-hidden="true"
              >
                <circle cx="11" cy="11" r="6.5" />
                <path d="M20 20l-4.2-4.2" />
              </svg>
              <input
                type="search"
                id="direct-book-search-input"
                placeholder="Title, author, ISBN, or Goodreads link…"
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
                class="btn btn-primary"
                id="direct-book-search-btn"
                disabled={searchBusy}
              >
                Search
              </button>
            </form>
            <p class="small muted ol-search-hint">
              Read the blurb, grab an EPUB, send to Kindle, or save straight to
              your shelves.
            </p>

            {!directSearchHasRun.value && recentBooks.length > 0 ? (
              <div class="ol-recent-searches" aria-label="Recent book searches">
                <div class="ol-section-row">
                  <span class="field-label">Recent lookups</span>
                  <button
                    type="button"
                    class="link-btn small"
                    onClick={clearRecentBookSearches}
                  >
                    Clear
                  </button>
                </div>
                <div class="ol-chip-grid">
                  {recentBooks.map((term) => (
                    <button
                      key={term}
                      type="button"
                      class="ol-chip"
                      onClick={() => handleRunRecentBookSearch(term)}
                    >
                      {term}
                    </button>
                  ))}
                </div>
              </div>
            ) : null}
          </div>

          <div id="discover-search-results-wrap" class="ol-results-area">
            <div
              id="book-search-loading"
              class={searchBusy ? "loading-box" : "loading-box hidden"}
            >
              <div class="spinner" />
              <p>Searching published catalogs…</p>
            </div>
            <div
              id="book-search-status"
              class={
                searchEnriching
                  ? "rec-enrich-status"
                  : "rec-enrich-status hidden"
              }
              aria-live="polite"
            >
              <span class="rec-enrich-dot" aria-hidden="true" />
              <span id="book-search-status-text">
                {searchTotal > 0
                  ? `Checking download sources (${searchDone}/${searchTotal})…`
                  : "Checking download sources…"}
              </span>
            </div>
            {!searchBusy && (searchTotal > 0 || searchEmpty || directSearchError.value) ? (
              <div class="ol-results-head">
                <h3>
                  {searchTotal > 0 ? (
                    <>
                      {searchTotal} {searchTotal === 1 ? "match" : "matches"} for{" "}
                      <em>“{searchedQuery || directSearchQuery.value}”</em>
                    </>
                  ) : (
                    <>
                      Results for{" "}
                      <em>“{searchedQuery || directSearchQuery.value}”</em>
                    </>
                  )}
                </h3>
                <div class="ol-results-head-acts">
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    onClick={handleClearBookSearch}
                  >
                    Clear
                  </button>
                </div>
              </div>
            ) : null}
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
                    <strong>{searchedQuery || directSearchQuery.value}</strong>.
                    Try checking the spelling or searching by author name.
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
        </div>
      ) : phase === "results" ? (
        /* ==================== RESULTS PHASE ==================== */
        <div class="ol-wrap" id="discover-mood-results-wrap">
          <div class="ol-summary-bar" role="region" aria-label="Active search">
            <span class="ol-sb-ico" aria-hidden="true">
              {resultsKind === "roulette"
                ? "⚄"
                : resultsKind === "tbr"
                  ? "◎"
                  : "✦"}
            </span>
            <div class="ol-sb-text">
              <span class="ol-sb-q">{summaryTitle}</span>
              <span class="ol-sb-sub">{summarySub}</span>
            </div>
            <div class="ol-sb-actions">
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                id="ol-edit-prompt-btn"
                onClick={handleEditPrompt}
              >
                Edit
              </button>
            </div>
          </div>

          <div
            id="rec-warning"
            class={
              recError.value
                ? "banner banner-info"
                : "banner banner-info hidden"
            }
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
            class={
              showEnrichStatus
                ? "rec-enrich-status"
                : "rec-enrich-status hidden"
            }
            aria-live="polite"
          >
            <span class="rec-enrich-dot" aria-hidden="true" />
            <span id="rec-enrich-text">{enrichText}</span>
          </div>

          {!recLoading.value && hasAnyResults ? (
            <div class="ol-results-head">
              <h3>
                {resultsKind === "roulette" ? (
                  <>
                    Tonight, fate <em>says…</em>
                  </>
                ) : resultsKind === "tbr" ? (
                  <>
                    {countWord(tbrRecs.length)} from your <em>TBR</em>
                  </>
                ) : (
                  <>
                    {countWord(recCount)} {recCount === 1 ? "book" : "books"}{" "}
                    for <em>tonight</em>
                  </>
                )}
              </h3>
              <div class="ol-results-head-acts">
                {resultsKind === "roulette" ? (
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    id="tbr-spin-again-btn"
                    onClick={() => handleTbrPick("random")}
                  >
                    ⚄ Spin again
                  </button>
                ) : resultsKind === "mood" ? (
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    id="save-mood-results-btn"
                    onClick={openSaveMoodModal}
                  >
                    ☆ Save mood
                  </button>
                ) : null}
                {restoredHistory ? (
                  <button
                    type="button"
                    class="btn btn-ghost btn-sm"
                    onClick={handleClearResults}
                  >
                    Dismiss
                  </button>
                ) : null}
              </div>
            </div>
          ) : null}

          {renderResultsCards()}

          <div
            id="rec-load-more-wrap"
            class={showLoadMore ? "rec-load-more" : "rec-load-more hidden"}
          >
            <div
              id="rec-load-more-sentinel"
              aria-hidden="true"
              ref={sentinelRef}
            />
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
                doomScrollExhausted.value
                  ? "small muted"
                  : "small muted hidden"
              }
            >
              {loadMoreEnd}
            </div>
          </div>
        </div>
      ) : (
        /* ==================== COMPOSE PHASE ==================== */
        <div class="ol-wrap" id="discover-mood-panel">
          <div class="ol-compose-col">
            <div class="eyebrow">Chapter II · Discovery</div>
            <h2 class="ol-heading">
              What are you in the mood to <em>disappear into?</em>
            </h2>

            <form class="ol-composer" onSubmit={handleFindSubmit}>
              <textarea
                ref={promptRef}
                id="mood-prompt-input"
                rows={1}
                placeholder="Cozy fantasy, witty banter, no cliffhangers…"
                aria-label="Describe what you want to read"
                value={moodText.value}
                onInput={(event) => {
                  moodText.value = event.currentTarget.value;
                  clearActiveSavedMood();
                }}
                onKeyDown={(event) => {
                  if (event.key === "Enter" && !event.shiftKey) {
                    event.preventDefault();
                    handleFindSubmit();
                  }
                }}
              />
              <button
                type="submit"
                class="btn btn-primary"
                id="recommend-btn"
                disabled={recommendBusy}
              >
                Find
              </button>
            </form>

            {/* Quiet utility chips under the prompt */}
            <div class="ol-quiet-chips">
              {moods.length > 0 || hasAnyInput ? (
                <div class="ol-moods-anchor" ref={moodsWrapRef}>
                  <button
                    type="button"
                    class={moodsOpen ? "ol-qchip open" : "ol-qchip"}
                    aria-expanded={moodsOpen ? "true" : "false"}
                    onClick={() => setMoodsOpen((open) => !open)}
                  >
                    <span aria-hidden="true">☾</span> Saved moods
                    {moods.length > 0 ? (
                      <span class="ol-caret" aria-hidden="true">
                        ▾
                      </span>
                    ) : null}
                  </button>

                  {moodsOpen ? (
                    <div class="ol-popover" id="saved-moods-list" role="menu">
                      {moods.length > 0 ? (
                        <Fragment>
                          <div class="ol-popover-head">
                            <span class="field-label">Your moods</span>
                            <button
                              type="button"
                              class={
                                editingMoods
                                  ? "link-btn mood-edit-toggle is-active"
                                  : "link-btn mood-edit-toggle"
                              }
                              id="edit-moods-btn"
                              onClick={() => setEditingMoods((v) => !v)}
                            >
                              {editingMoods ? "Done" : "Edit"}
                            </button>
                          </div>
                          {moods.map((mood) => {
                            const isActive = activeMoodId === mood.id;
                            return (
                              <div
                                key={mood.id}
                                class={
                                  isActive
                                    ? "ol-pm-row is-active"
                                    : "ol-pm-row"
                                }
                              >
                                <button
                                  type="button"
                                  class="ol-pm"
                                  onClick={() => {
                                    applyMoodToDiscover(mood);
                                    setMoodsOpen(false);
                                    showToast(`Loaded mood: ${mood.name}`);
                                  }}
                                >
                                  <span class="ol-pm-name">{mood.name}</span>
                                  <small>{savedMoodPreview(mood)}</small>
                                </button>
                                {editingMoods ? (
                                  <button
                                    type="button"
                                    class="ol-pm-del"
                                    title={`Delete "${mood.name}"`}
                                    aria-label={`Delete saved mood ${mood.name}`}
                                    onClick={() => {
                                      void deleteSavedMood(mood.id, mood.name);
                                    }}
                                  >
                                    ×
                                  </button>
                                ) : null}
                              </div>
                            );
                          })}
                        </Fragment>
                      ) : null}

                      {hasAnyInput ? (
                        <button
                          type="button"
                          class="ol-pm ol-pm-save"
                          id="save-mood-btn"
                          onClick={() => {
                            setMoodsOpen(false);
                            openSaveMoodModal();
                          }}
                        >
                          + Save current mood
                        </button>
                      ) : null}
                    </div>
                  ) : null}
                </div>
              ) : null}

              <button
                type="button"
                class="ol-qchip"
                id="ol-browse-tropes-btn"
                onClick={() => {
                  setMoodsOpen(false);
                  setActiveSheet("tropes");
                }}
              >
                Browse tropes
                {tropeBadgeCount > 0 ? (
                  <span class="ol-badge">{tropeBadgeCount}</span>
                ) : null}
              </button>

              <button
                type="button"
                class="ol-qchip"
                id="ol-fine-tune-btn"
                onClick={() => {
                  setMoodsOpen(false);
                  setActiveSheet("tune");
                }}
              >
                <svg
                  viewBox="0 0 24 24"
                  width={14}
                  height={14}
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.75"
                  stroke-linecap="round"
                  aria-hidden="true"
                >
                  <path d="M4 7h16M4 17h16" />
                  <circle cx="9" cy="7" r="2.2" fill="var(--page)" />
                  <circle cx="15" cy="17" r="2.2" fill="var(--page)" />
                </svg>
                Fine-tune
                {discoveryDial.value !== "balanced" ? (
                  <span class="small muted">
                    {optionShortLabel(DISCOVERY_DIAL_OPTIONS, discoveryDial.value)}
                  </span>
                ) : null}
                {tuneBadgeCount > 0 ? (
                  <span class="ol-badge">{tuneBadgeCount}</span>
                ) : null}
              </button>
            </div>

            {/* Active picks row (only when tropes/skips/hard no's are chosen) */}
            {tropeBadgeCount > 0 ? (
              <div class="ol-picks-row" id="selected-tropes-bar">
                {selected.map((trope) => (
                  <button
                    key={`inc:${trope}`}
                    type="button"
                    class="ol-chip on"
                    title="Remove"
                    onClick={() => toggleTrope(trope)}
                  >
                    {trope}
                    <span class="x" aria-hidden="true">
                      ×
                    </span>
                  </button>
                ))}
                {avoided.map((trope) => (
                  <button
                    key={`skip:${trope}`}
                    type="button"
                    class="ol-chip no"
                    title="Stop skipping"
                    onClick={() => toggleAvoidTrope(trope)}
                  >
                    {trope}
                    <span class="x" aria-hidden="true">
                      ×
                    </span>
                  </button>
                ))}
                {warnings.map((warning) => (
                  <button
                    key={`warn:${warning}`}
                    type="button"
                    class="ol-chip no"
                    title="Remove hard no"
                    onClick={() => toggleWarning(warning)}
                  >
                    {warning}
                    <span class="x" aria-hidden="true">
                      ×
                    </span>
                  </button>
                ))}
                <button
                  type="button"
                  class="link-btn small"
                  onClick={() => {
                    clearSelectedTropes();
                    clearWarnings();
                  }}
                >
                  Clear
                </button>
              </div>
            ) : null}

            {/* Empty state (Recent + From your shelf + quiet links) */}
            {!hasAnyResults ? (
              <Fragment>
                {history.length > 0 ? (
                  <section class="ol-quiet-section" aria-label="Recent searches">
                    <div class="ol-section-row">
                      <span class="field-label">Recent</span>
                      {history.length > 4 ? (
                        <button
                          type="button"
                          class="link-btn small"
                          onClick={() => setShowAllRecent((v) => !v)}
                        >
                          {showAllRecent
                            ? "Show fewer"
                            : `Show all (${history.length})`}
                        </button>
                      ) : null}
                    </div>
                    <ul class="ol-recent-list" id="history-list">
                      {visibleHistory.map((item, index) => {
                        const dateTime = formatHistoryDateTime(item.created_at);
                        return (
                          <li key={`${item.id}:${index}`}>
                            <button
                              type="button"
                              onClick={() => handleRestoreHistory(item)}
                            >
                              <span class="r-q">{historyItemLabel(item)}</span>
                              {dateTime ? (
                                <span class="r-meta">{dateTime}</span>
                              ) : null}
                              <span class="r-go" aria-hidden="true">
                                ↻
                              </span>
                            </button>
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                ) : null}

                <section class="ol-quiet-section" aria-label="From your shelf">
                  <div class="ol-section-row">
                    <span class="field-label">From your shelf</span>
                    {tbrCount > 0 ? (
                      <span class="small muted">{tbrCount} on your TBR</span>
                    ) : null}
                  </div>
                  <div class="ol-tiles">
                    <button
                      type="button"
                      class="ol-tile"
                      id="tbr-mood-btn"
                      onClick={() => handleTbrPick("mood")}
                    >
                      <span class="t-ico" aria-hidden="true">
                        ◎
                      </span>
                      <span>
                        <b>TBR Match</b>
                        <span class="d">
                          Which of your waiting books fits tonight?
                        </span>
                      </span>
                    </button>
                    <button
                      type="button"
                      class="ol-tile"
                      id="tbr-spin-btn"
                      onClick={() => handleTbrPick("random")}
                    >
                      <span class="t-ico" aria-hidden="true">
                        ⚄
                      </span>
                      <span>
                        <b>Roulette</b>
                        <span class="d">
                          Let fate pick one from your TBR.
                        </span>
                      </span>
                    </button>
                  </div>
                </section>

                <div class="ol-footer-links">
                  <p class="ol-footer-sub">
                    Not sure what you want?{" "}
                    <button
                      type="button"
                      class="link-btn"
                      id="goto-swipe-btn"
                      onClick={() => switchTab("swipe")}
                    >
                      Try Mood Swipe →
                    </button>
                  </p>
                </div>
              </Fragment>
            ) : null}

            {friendPicks.length > 0 ? (
              <section
                class="ol-quiet-section friend-loves-section"
                aria-label="Loved by Friends"
              >
                <div class="ol-section-row friend-lane-head">
                  <span class="field-label">
                    Loved by Friends · 5★ Picks
                  </span>
                  <div style={{ display: "flex", gap: "0.85rem", alignItems: "center" }}>
                    <button
                      type="button"
                      class="link-btn small"
                      onClick={() =>
                        switchTab("shelves", { shelf: "buddy" })
                      }
                    >
                      ♡ Buddy Reads &amp; Overlap →
                    </button>
                    <button
                      type="button"
                      class="link-btn small friend-lane-swipe-link"
                      onClick={() => {
                        setSwipeMode("friends");
                        switchTab("swipe");
                      }}
                    >
                      Swipe Friends&apos; 5★ →
                    </button>
                  </div>
                </div>
                <div class="friend-lane" id="friend-favorites-lane">
                  {friendPicks.slice(0, 12).map((item, index) => (
                    <FriendFavoriteCard
                      key={`${item.isbn || item.title}:${index}`}
                      item={item}
                    />
                  ))}
                </div>
              </section>
            ) : null}
          </div>

          {/* When editing after a search, keep last results quietly below */}
          {hasAnyResults ? (
            <div class="ol-last-results">
              <hr class="ol-hairline" />
              <div class="ol-results-head">
                <span class="field-label">Your last results</span>
                <div class="ol-results-head-acts">
                  <button
                    type="button"
                    class="link-btn small"
                    onClick={() => setPhase("results")}
                  >
                    Back to results →
                  </button>
                  <button
                    type="button"
                    class="link-btn small"
                    onClick={handleClearResults}
                  >
                    Clear
                  </button>
                </div>
              </div>
              {renderResultsCards()}
            </div>
          ) : null}
        </div>
      )}

      {/* ==================== BOTTOM SHEETS ==================== */}
      <TropesSheet
        open={activeSheet === "tropes"}
        onClose={() => setActiveSheet(null)}
      />
      <FineTuneSheet
        open={activeSheet === "tune"}
        onClose={() => setActiveSheet(null)}
      />
    </section>
  );
}

export default DiscoverView;
