/**
 * My Shelves — the personal library.
 *
 * A Preact + signals port of the legacy `#tab-shelves` section
 * (`app/static/index.html` lines 578–636) and its renderers/wiring in
 * `app/static/app.js`:
 *
 * - `renderCurrentlyReadingStrip` (pinned progress strip)
 * - `renderShelfTagFilters` (custom tag pills)
 * - `renderShelfBookCard` / `wireShelfBookCards` (the shelf card, its series &
 *   custom-cover editors, star rating, shelf dropdown, local EPUB actions and
 *   the inline EPUB grab panel)
 * - `renderMissingBooksHtml` / `addMissingSeriesBookToTbr` (series catalog gaps)
 * - `renderShelves` (flat grid, series grouping, illustrated banners,
 *   expand/collapse, on-demand catalog lookups, standalone section)
 * - `initGroupSeriesToggle`, `initDetectSeriesButton`,
 *   `initIllustrateSeriesButton`, `initEnrichButton` (header toolbar)
 * - `initShelfSortAndFilters`, `renderShelfTagFilters` and the 220ms search
 *   debounce
 *
 * Markup, CSS classes, ids, aria attributes and copy match the legacy UI so
 * `shelves.css`, `books.css` and `book-detail.css` keep styling it untouched.
 */

import { Fragment } from "preact";
import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  Book,
  BookUpdate,
  GenerateCoverInput,
  SeriesMissingBook,
  SeriesNextBook,
  SeriesOverviewItem,
  Shelf,
  ValidShelf,
} from "../api/types";
import BookCover, { cachedCoverUrl, cleanAuthorDisplay } from "../components/BookCover";
import BuddyReadsPanel from "../components/BuddyReadsPanel";
import EpubGrabPanel from "../components/EpubGrabPanel";
import FormattedBlurb from "../components/FormattedBlurb";
import SharedLibraryPanel from "../components/SharedLibraryPanel";
import WatchlistPanel from "../components/WatchlistPanel";
import { offlineCachedBookIds, openEpubReader } from "../state/reader";
import { FORMAT_LABELS } from "../lib/constants";
import { formatSeriesPos, formatSpiceBadge, formatTearsBadge } from "../lib/format";
import { syncSlidingIndicator } from "../lib/slidingIndicator";
import {
  activeTab,
  openAddBookModal,
  openBookDetail,
  refreshHeaderStats,
  showToast,
} from "../state/app";
import { runTbrPick } from "../state/discover";
import {
  addMissingSeriesBookToTbr,
  books,
  booksLoading,
  currentlyReadingBooks,
  currentFormat,
  currentShelf,
  currentSort,
  currentTag,
  effectiveShelfCounts,
  expandedSeries,
  groupBySeries,
  loadShelves,
  loadSeriesCatalog,
  removeBookFromState,
  searchQuery,
  seriesCatalogCache,
  seriesCatalogLoading,
  seriesOverview,
  setActiveShelf,
  setSearchQuery,
  setShelfFormat,
  setShelfSort,
  setShelfTag,
  tagCounts,
  toggleGroupBySeries,
  toggleShelfTag,
  toggleSeriesExpanded,
  updateBookInState,
} from "../state/shelves";
import {
  addToWatchlist,
  findMonitoredSeries,
  findWatchedItem,
  monitorSeries,
  unmonitorSeries,
} from "../state/watchlist";

/* ------------------------------------------------------------------ */
/* Constants (kept in sync with index.html / app.js)                    */
/* ------------------------------------------------------------------ */

/** Legacy `#shelf-filters .filter-pill[data-shelf]` labels, in order. */
const SHELF_FILTERS: ReadonlyArray<{ shelf: ValidShelf; label: string }> = [
  { shelf: "all", label: "All" },
  { shelf: "to-read", label: "To Be Read" },
  { shelf: "read", label: "Read" },
  { shelf: "currently-reading", label: "Reading" },
  { shelf: "dnf", label: "DNF / Skip" },
  { shelf: "downloaded", label: "↓ Downloaded" },
  { shelf: "shared", label: "✦ Shared Library" },
  { shelf: "watchlist", label: "◎ Watch List" },
  { shelf: "buddy", label: "♡ Buddy Reads" },
];

/** Legacy `#shelf-sort` options. */
const SORT_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "recent", label: "Sort: Recently Updated" },
  { value: "rating_desc", label: "Sort: Highest Rated ★" },
  { value: "spice_desc", label: "Sort: Spiciest 🌶️" },
  { value: "date_read_desc", label: "Sort: Recently Read" },
  { value: "pages_asc", label: "Sort: Shortest First" },
  { value: "pages_desc", label: "Sort: Longest First" },
  { value: "title_asc", label: "Sort: Title A–Z" },
  { value: "unrated", label: "Sort: Unrated First" },
];

/** Legacy `#shelf-format-filter` options. */
const FORMAT_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "", label: "Format: All" },
  { value: "kindle", label: "Kindle" },
  { value: "physical", label: "Physical" },
  { value: "audiobook", label: "Audiobook" },
  { value: "library", label: "Library" },
];

/** Legacy `.shelf-select` card dropdown order. */
const SHELF_DROPDOWN_OPTIONS: ReadonlyArray<{ value: Shelf; label: string }> = [
  { value: "to-read", label: "To Be Read" },
  { value: "currently-reading", label: "Reading" },
  { value: "read", label: "Read" },
  { value: "dnf", label: "DNF" },
  { value: "dismissed", label: "Dismissed" },
];

/** Legacy `.cover-edit-style` presets. */
const COVER_STYLE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "", label: "Style: Auto (Story-Matched)" },
  { value: "collectors", label: "Collector's Hardback" },
  { value: "discreet", label: "Discreet & Minimalist" },
  { value: "romcom", label: "Illustrated Rom-Com" },
  { value: "dark_fantasy", label: "Dark Fantasy & Foil" },
  { value: "bookplate", label: "Vintage Bookplate" },
];

const SEARCH_DEBOUNCE_MS = 220;

/* ------------------------------------------------------------------ */
/* Small helpers                                                        */
/* ------------------------------------------------------------------ */

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function todayIso(): string {
  return new Date().toISOString().slice(0, 10);
}

function clampPct(value: number | null | undefined): number {
  return Math.max(0, Math.min(100, Number(value || 0)));
}

function formatLabel(format: string): string {
  return (FORMAT_LABELS as Record<string, string>)[format] || "";
}

function formatReadableDate(raw: string | null | undefined): string {
  const value = (raw || "").trim();
  if (!value) return "";
  const match = value.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})/);
  if (match) {
    const year = Number(match[1]);
    const month = Number(match[2]);
    const day = Number(match[3]);
    if (month >= 1 && month <= 12 && day >= 1 && day <= 31) {
      const date = new Date(year, month - 1, day);
      if (!Number.isNaN(date.getTime())) {
        return date.toLocaleDateString(undefined, {
          month: "short",
          day: "numeric",
          year: "numeric",
        });
      }
    }
  }
  return value;
}

interface SeriesGroupData {
  key: string;
  series_name: string;
  books: Book[];
  overview: SeriesOverviewItem | null;
}

/**
 * Port of `renderShelves`' grouping block: books with a `series_name` are
 * grouped case-insensitively, sorted by reading order inside the group, and the
 * groups themselves sort by owned count (desc) then series name.
 */
function buildSeriesGroups(
  items: readonly Book[],
  overview: readonly SeriesOverviewItem[],
): { groups: SeriesGroupData[]; standalone: Book[] } {
  const overviewByName = new Map(
    overview.map((group) => [group.series_name.toLowerCase(), group]),
  );
  const grouped = new Map<string, SeriesGroupData>();
  const standalone: Book[] = [];

  for (const book of items) {
    const seriesName = (book.series_name || "").trim();
    if (!seriesName) {
      standalone.push(book);
      continue;
    }
    const key = seriesName.toLowerCase();
    let group = grouped.get(key);
    if (!group) {
      group = {
        key,
        series_name: seriesName,
        books: [],
        overview: overviewByName.get(key) ?? null,
      };
      grouped.set(key, group);
    }
    group.books.push(book);
  }

  const groups = Array.from(grouped.values());
  for (const group of groups) {
    group.books.sort((a, b) => {
      const posA = a.series_position ?? 9999;
      const posB = b.series_position ?? 9999;
      if (posA !== posB) return posA - posB;
      return (a.title || "").localeCompare(b.title || "");
    });
  }
  groups.sort((a, b) => {
    const countA = a.overview ? a.overview.owned_count : a.books.length;
    const countB = b.overview ? b.overview.owned_count : b.books.length;
    if (countB !== countA) return countB - countA;
    return a.series_name.localeCompare(b.series_name);
  });

  return { groups, standalone };
}

function seriesIdFor(group: SeriesGroupData): number | null {
  return (
    (group.overview && group.overview.series_id) ||
    group.books.find((book) => book.series_id)?.series_id ||
    null
  );
}

/* ------------------------------------------------------------------ */
/* Shelf card                                                           */
/* ------------------------------------------------------------------ */

interface ShelfBookCardProps {
  book: Book;
}

function ShelfBookCard({ book }: ShelfBookCardProps) {
  const [menuOpen, setMenuOpen] = useState(false);
  const [replaceEpubOpen, setReplaceEpubOpen] = useState(false);
  const [seriesEditOpen, setSeriesEditOpen] = useState(false);
  const [coverEditOpen, setCoverEditOpen] = useState(false);
  const [seriesNameDraft, setSeriesNameDraft] = useState(book.series_name || "");
  const [seriesPosDraft, setSeriesPosDraft] = useState(
    book.series_position !== null && book.series_position !== undefined
      ? String(book.series_position)
      : "",
  );
  const [coverStyle, setCoverStyle] = useState("");
  const [coverHint, setCoverHint] = useState("");
  const [coverRefId, setCoverRefId] = useState("");
  const [coverRefUrl, setCoverRefUrl] = useState("");

  const [ratingBusy, setRatingBusy] = useState(false);
  const [shelfBusy, setShelfBusy] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [removingEpub, setRemovingEpub] = useState(false);
  const [sendingKindle, setSendingKindle] = useState(false);
  const [coverBusy, setCoverBusy] = useState(false);
  const [revertBusy, setRevertBusy] = useState(false);
  const [seriesSaving, setSeriesSaving] = useState(false);
  const [blurbFetching, setBlurbFetching] = useState(false);
  const [blurbAutoOpen, setBlurbAutoOpen] = useState(false);
  const [blurbNotFound, setBlurbNotFound] = useState(false);

  const menuWrapRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const handlePointerDown = (event: MouseEvent): void => {
      if (menuWrapRef.current && !menuWrapRef.current.contains(event.target as Node)) {
        setMenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setMenuOpen(false);
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [menuOpen]);

  /* Re-sync the inline series editor after a reload replaces the book row. */
  useEffect(() => {
    setSeriesNameDraft(book.series_name || "");
    setSeriesPosDraft(
      book.series_position !== null && book.series_position !== undefined
        ? String(book.series_position)
        : "",
    );
  }, [book.id, book.series_name, book.series_position]);

  const ratingVal =
    book.rating !== null && book.rating !== undefined ? Number(book.rating) : 0;

  const hasCustomCover = Boolean(
    book.cover_url && book.cover_url.startsWith("/api/book-covers/"),
  );

  const hasNotesOrBespoke = Boolean(
    book.notes ||
      (book.spice_rating !== null && book.spice_rating !== undefined) ||
      (book.tears_rating !== null && book.tears_rating !== undefined) ||
      book.would_reread ||
      (book.custom_tags && book.custom_tags.length),
  );

  const formatText = formatLabel(book.book_format);
  const displayAuthor = cleanAuthorDisplay(book.author);

  const metaBits = [
    book.page_count ? `${book.page_count.toLocaleString()} pp` : "",
    formatText,
    formatReadableDate(book.date_read),
  ]
    .filter(Boolean)
    .join(" · ");

  const isFinishedShelf =
    book.shelf === "read" || book.shelf === "dnf" || book.shelf === "dismissed";

  const posText = formatSeriesPos(book.series_position);

  /* ----- Actions ---------------------------------------------------- */

  const handleRate = async (clicked: number): Promise<void> => {
    if (ratingBusy) return;
    setRatingBusy(true);
    try {
      // Tapping the same full star toggles down to half-star (5 -> 4.5).
      const nextRating = book.rating === clicked ? clicked - 0.5 : clicked;
      const updated = await apiClient.books.update(book.id, { rating: nextRating });
      updateBookInState(updated);
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Couldn't save that rating."), true);
    } finally {
      setRatingBusy(false);
    }
  };

  const handleShelfChange = async (value: string): Promise<void> => {
    if (shelfBusy) return;
    setShelfBusy(true);
    const patch: BookUpdate = { shelf: value as Shelf };
    if (value === "read") {
      if (!book.date_read) patch.date_read = todayIso();
      patch.progress_pct = 100;
    }
    try {
      const updated = await apiClient.books.update(book.id, patch);
      showToast("Shelf updated.");
      void refreshHeaderStats();
      updateBookInState(updated);
      void loadShelves();
      if (value === "read" || value === "dnf") {
        openBookDetail(updated, { justFinished: value === "read" });
      }
    } catch (err) {
      showToast(errorMessage(err, "Couldn't update that shelf."), true);
    } finally {
      setShelfBusy(false);
    }
  };

  const handleDelete = async (): Promise<void> => {
    if (deleting) return;
    const confirmed =
      typeof window === "undefined" ||
      window.confirm(`Remove "${book.title}" from your shelves? This can't be undone.`);
    if (!confirmed) return;
    setDeleting(true);
    try {
      await apiClient.books.remove(book.id);
      removeBookFromState(book.id);
      showToast("Removed from library.");
      void refreshHeaderStats();
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Couldn't remove that book."), true);
      setDeleting(false);
    }
  };

  const handleRemoveEpub = async (): Promise<void> => {
    if (removingEpub) return;
    if (!window.confirm("Remove the saved EPUB file? The book stays on your shelf.")) {
      return;
    }
    setRemovingEpub(true);
    try {
      await apiClient.books.removeEpub(book.id);
      updateBookInState({ ...book, has_epub: false, epub_filename: "" });
      showToast("Saved EPUB removed.");
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Couldn't remove that EPUB."), true);
    } finally {
      setRemovingEpub(false);
    }
  };

  const handleSendKindle = async (): Promise<void> => {
    if (sendingKindle || !book.has_epub) return;
    setSendingKindle(true);
    try {
      const response = await apiClient.books.downloadEpub(book.id);
      const blob = await response.blob();
      const filename = book.epub_filename || "book.epub";
      const file =
        typeof File !== "undefined"
          ? new File([blob], filename, { type: "application/epub+zip" })
          : blob;
      const result = await apiClient.kindle.sendUpload(
        file,
        book.title || "",
        book.author || "",
      );
      showToast(result.message || "EPUB sent to Kindle!");
    } catch (err) {
      showToast(errorMessage(err, "Could not send this EPUB to Kindle."), true);
    } finally {
      setSendingKindle(false);
    }
  };

  const handleSeriesSave = async (): Promise<void> => {
    if (seriesSaving) return;
    const nameVal = seriesNameDraft.trim();
    const rawPos = seriesPosDraft.trim();
    const payload: BookUpdate = { series_name: nameVal };
    if (nameVal && rawPos !== "") {
      payload.series_position = Number(rawPos);
    } else if (!nameVal) {
      payload.series_position = 0;
    }

    setSeriesSaving(true);
    try {
      await apiClient.books.update(book.id, payload);
      showToast(nameVal ? `Assigned to ${nameVal}.` : "Cleared series.");
      setSeriesEditOpen(false);
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Couldn't save the series."), true);
    } finally {
      setSeriesSaving(false);
    }
  };

  const handleGenerateCover = async (): Promise<void> => {
    if (coverBusy) return;
    const payload: GenerateCoverInput = {
      prompt_hint: coverHint.trim(),
      style_preset: coverStyle.trim(),
    };
    if (coverRefId) payload.style_from_book_id = Number(coverRefId);

    setCoverBusy(true);
    try {
      const res = await apiClient.books.generateCover(book.id, payload);
      const epubMsg = res.patched_epubs
        ? ` Updated ${res.patched_epubs} saved EPUB${res.patched_epubs === 1 ? "" : "s"} too.`
        : " Future EPUB grabs & Kindle sends will use it.";
      showToast(`New cover created!${epubMsg}`);
      setCoverEditOpen(false);
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not generate cover."), true);
    } finally {
      setCoverBusy(false);
    }
  };

  const handleRevertCover = async (): Promise<void> => {
    if (revertBusy) return;
    setRevertBusy(true);
    try {
      await apiClient.books.revertCover(book.id);
      showToast("Original cover restored.");
      setCoverEditOpen(false);
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not revert cover."), true);
    } finally {
      setRevertBusy(false);
    }
  };

  const handleFetchBlurb = async (): Promise<void> => {
    if (blurbFetching) return;
    setBlurbFetching(true);
    setBlurbNotFound(false);
    try {
      const updated = await apiClient.books.enrichOne(book.id);
      updateBookInState(updated);
      if ((updated.description || "").trim()) {
        setBlurbAutoOpen(true);
      } else {
        setBlurbNotFound(true);
        showToast("Couldn't find a blurb for this edition yet.");
      }
    } catch (err) {
      showToast(errorMessage(err, "Couldn't fetch a blurb right now."), true);
    } finally {
      setBlurbFetching(false);
    }
  };

  /* ----- Cover "copy style from" options (populated on open) -------- */

  let coverRefGroups: Array<{ label: string; books: Book[] }> = [];
  if (coverEditOpen) {
    const currentSeries = (book.series_name || "").trim().toLowerCase();
    const candidates = books.value.filter(
      (item) => Number(item.id) !== Number(book.id) && Boolean(item.cover_url),
    );
    const sameSeries: Book[] = [];
    const others: Book[] = [];
    for (const candidate of candidates) {
      if (
        currentSeries &&
        (candidate.series_name || "").trim().toLowerCase() === currentSeries
      ) {
        sameSeries.push(candidate);
      } else {
        others.push(candidate);
      }
    }
    sameSeries.sort(
      (a, b) =>
        (a.series_position ?? 999) - (b.series_position ?? 999) ||
        (a.title || "").localeCompare(b.title || ""),
    );
    others.sort((a, b) => (a.title || "").localeCompare(b.title || ""));
    coverRefGroups = [
      { label: "Same Series", books: sameSeries },
      { label: "Your Library", books: others },
    ].filter((group) => group.books.length > 0);
  }

  /* ----- Derived bits ----------------------------------------------- */

  const bespokeBits: ComponentChildren[] = [];

  const spiceBadge = formatSpiceBadge(book.spice_rating);
  if (spiceBadge) {
    bespokeBits.push(
      <span key="spice" dangerouslySetInnerHTML={{ __html: spiceBadge }} />,
    );
  }
  const tearsBadge = formatTearsBadge(book.tears_rating);
  if (tearsBadge) {
    bespokeBits.push(
      <span key="tears" dangerouslySetInnerHTML={{ __html: tearsBadge }} />,
    );
  }
  if (book.would_reread) {
    bespokeBits.push(
      <span key="reread" class="bespoke-pill" title="Would re-read">
        ♥ Re-read
      </span>,
    );
  }
  if (book.reread_count > 0) {
    bespokeBits.push(
      <span key="reread-count" class="bespoke-pill" title="Re-read count">
        ↻ Read {book.reread_count + 1}×
      </span>,
    );
  }
  if (book.shelf === "dnf" && book.dnf_type) {
    bespokeBits.push(
      <span key="dnf" class="bespoke-pill bespoke-pill-dnf">
        {book.dnf_type === "soft" ? "Soft DNF" : "Hard DNF"}
        {book.dnf_reason ? `: ${book.dnf_reason}` : ""}
      </span>,
    );
  } else if (book.shelf === "dnf" && book.dnf_reason) {
    bespokeBits.push(
      <span key="dnf-reason" class="bespoke-pill bespoke-pill-dnf">
        DNF: {book.dnf_reason}
      </span>,
    );
  }
  if (book.shelf === "currently-reading" && book.progress_pct > 0) {
    bespokeBits.push(
      <span key="progress" class="bespoke-pill">
        {book.progress_pct}% read
      </span>,
    );
  }
  if (
    book.has_epub &&
    (book.epub_quality_status === "warning" || book.epub_quality_status === "poor")
  ) {
    const firstIssue =
      book.epub_quality_issues && book.epub_quality_issues.length
        ? book.epub_quality_issues[0]
        : "Formatting issues detected — click to inspect or clean up";
    bespokeBits.push(
      <button
        key="epub-quality"
        type="button"
        class={
          book.epub_quality_status === "poor"
            ? "bespoke-pill bespoke-pill-quality-poor"
            : "bespoke-pill bespoke-pill-quality-warn"
        }
        title={firstIssue}
        onClick={() => openBookDetail(book, { scrollTo: "formatting" })}
      >
        {book.epub_quality_status === "poor" ? "⚠ Formatting issues" : "⚠ Formatting"}
      </button>,
    );
  }

  const customTagPills = (book.custom_tags || []).map((tag, index) => (
    <span key={`${tag}-${index}`} class="bespoke-pill">
      #{tag}
    </span>
  ));

  const epubGrabBook = {
    title: book.title,
    author: book.author,
    isbn: book.isbn,
    published_year: book.published_year,
    page_count: book.page_count,
    cover_url: book.cover_url,
    series_name: book.series_name,
    series_position: book.series_position,
    series_id: book.series_id,
    book_id: book.id,
  };

  const epubGrabContext = {
    bookId: book.id,
    onSaved: ({
      filename,
      formattingStatus,
      formattingScore,
      formattingIssues,
      formattingRepairable,
    }: {
      filename: string;
      formattingStatus?: string;
      formattingScore?: number | null;
      formattingIssues?: string[];
      formattingRepairable?: boolean;
    }) => {
      updateBookInState({
        ...book,
        has_epub: true,
        epub_filename: filename || book.epub_filename,
        epub_quality_status:
          formattingStatus === "ok" ||
          formattingStatus === "warning" ||
          formattingStatus === "poor"
            ? formattingStatus
            : book.epub_quality_status,
        epub_quality_score:
          formattingScore !== undefined ? formattingScore : book.epub_quality_score,
        epub_quality_issues:
          formattingIssues !== undefined ? formattingIssues : book.epub_quality_issues,
        epub_quality_repairable:
          formattingRepairable !== undefined
            ? formattingRepairable
            : book.epub_quality_repairable,
      });
      void refreshHeaderStats();
    },
  };

  return (
    <div class={menuOpen ? "shelf-card menu-open" : "shelf-card"} data-book-id={book.id}>
      <div class="shelf-card-main">
        <BookCover
          title={book.title}
          author={book.author}
          coverUrl={book.cover_url}
          variant="shelf"
          fallback="text"
          className="shelf-thumb-clickable"
          titleAttr="Open ratings & notes"
          alt={book.title}
          loading="lazy"
          onClick={() => openBookDetail(book)}
        />

        <div class="shelf-card-info">
          <div class="shelf-card-head">
            <div class="shelf-card-title-block">
              {book.series_name ? (
                <button
                  type="button"
                  class="shelf-series-eyebrow edit-series-trigger"
                  title="Edit series"
                  onClick={() => {
                    setCoverEditOpen(false);
                    setSeriesEditOpen((open) => !open);
                  }}
                >
                  {book.series_name}
                  {posText ? ` · ${posText}` : ""}
                </button>
              ) : null}
              <h3
                class="shelf-title-clickable"
                onClick={() => openBookDetail(book)}
              >
                {book.title}
              </h3>
              <div class="rec-author">{displayAuthor || "Unknown author"}</div>
            </div>

            <div class="shelf-menu-wrap" ref={menuWrapRef}>
              <button
                type="button"
                class="icon-btn shelf-menu-trigger"
                title="More actions"
                aria-label="More actions"
                aria-haspopup="menu"
                aria-expanded={menuOpen ? "true" : "false"}
                onClick={() => setMenuOpen((open) => !open)}
              >
                ⋯
              </button>
              {menuOpen ? (
                <div class="shelf-menu" role="menu">
                  <button
                    type="button"
                    role="menuitem"
                    class="shelf-menu-item"
                    onClick={() => {
                      setMenuOpen(false);
                      openBookDetail(book);
                    }}
                  >
                    <span class="shelf-menu-icon" aria-hidden="true">✎</span>
                    <span>{hasNotesOrBespoke ? "Review & Notes" : "Rate & Notes"}</span>
                  </button>
                  {book.has_epub ? (
                    <button
                      type="button"
                      role="menuitem"
                      class="shelf-menu-item open-words-trigger"
                      onClick={() => {
                        setMenuOpen(false);
                        openBookDetail(book, { scrollTo: "words" });
                      }}
                    >
                      <span class="shelf-menu-icon" aria-hidden="true">✦</span>
                      <span>Word Stats</span>
                    </button>
                  ) : null}
                  {book.has_epub ? (
                    <button
                      type="button"
                      role="menuitem"
                      class="shelf-menu-item"
                      onClick={() => {
                        setMenuOpen(false);
                        openBookDetail(book, { scrollTo: "formatting" });
                      }}
                    >
                      <span class="shelf-menu-icon" aria-hidden="true">
                        {book.epub_quality_status === "warning" ||
                        book.epub_quality_status === "poor"
                          ? "⚠"
                          : "✓"}
                      </span>
                      <span>EPUB Formatting</span>
                    </button>
                  ) : null}
                  <button
                    type="button"
                    role="menuitem"
                    class="shelf-menu-item custom-cover-trigger"
                    onClick={() => {
                      setMenuOpen(false);
                      setSeriesEditOpen(false);
                      setCoverEditOpen((open) => !open);
                    }}
                  >
                    <span class="shelf-menu-icon" aria-hidden="true">
                      {hasCustomCover ? "✦" : "↻"}
                    </span>
                    <span>{hasCustomCover ? "Edit Custom Cover" : "Custom Cover"}</span>
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    class="shelf-menu-item edit-series-trigger"
                    onClick={() => {
                      setMenuOpen(false);
                      setCoverEditOpen(false);
                      setSeriesEditOpen((open) => !open);
                    }}
                  >
                    <span class="shelf-menu-icon" aria-hidden="true">#</span>
                    <span>{book.series_name ? "Edit Series" : "Add to Series"}</span>
                  </button>

                  <div class="shelf-menu-sep" role="separator" />

                  {book.has_epub ? (
                    <button
                      type="button"
                      role="menuitem"
                      class="shelf-menu-item"
                      onClick={() => {
                        setMenuOpen(false);
                        setReplaceEpubOpen(true);
                      }}
                    >
                      <span class="shelf-menu-icon" aria-hidden="true">↻</span>
                      <span>Replace EPUB</span>
                    </button>
                  ) : null}
                  {book.has_epub ? (
                    <button
                      type="button"
                      role="menuitem"
                      class="shelf-menu-item shelf-menu-danger epub-remove-btn"
                      disabled={removingEpub}
                      onClick={() => {
                        setMenuOpen(false);
                        void handleRemoveEpub();
                      }}
                    >
                      <span class="shelf-menu-icon" aria-hidden="true">×</span>
                      <span>Remove EPUB File</span>
                    </button>
                  ) : null}
                  <button
                    type="button"
                    role="menuitem"
                    class="shelf-menu-item shelf-menu-danger delete-book-btn"
                    disabled={deleting}
                    onClick={() => {
                      setMenuOpen(false);
                      void handleDelete();
                    }}
                  >
                    <span class="shelf-menu-icon" aria-hidden="true">×</span>
                    <span>Remove from Shelf</span>
                  </button>
                </div>
              ) : null}
            </div>
          </div>

          {book.genres && book.genres.length ? (
            <div class="shelf-genres-inline">
              {book.genres.slice(0, 3).join(" · ")}
            </div>
          ) : null}
        </div>
      </div>

      {/* Inline series editor (full-width) */}
      {seriesEditOpen ? (
        <div class="series-edit-row" data-edit-for={book.id}>
          <input
            type="text"
            class="series-edit-name"
            value={seriesNameDraft}
            placeholder="Series name"
            onInput={(event) => setSeriesNameDraft(event.currentTarget.value)}
          />
          <input
            type="number"
            step="0.5"
            min="0"
            class="series-edit-pos"
            value={seriesPosDraft}
            placeholder="#"
            onInput={(event) => setSeriesPosDraft(event.currentTarget.value)}
          />
          <button
            type="button"
            class="btn btn-primary btn-sm series-edit-save"
            data-id={book.id}
            disabled={seriesSaving}
            onClick={() => void handleSeriesSave()}
          >
            {seriesSaving ? "Saving…" : "Save"}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm series-edit-cancel"
            data-id={book.id}
            onClick={() => setSeriesEditOpen(false)}
          >
            Cancel
          </button>
        </div>
      ) : null}

      {/* Inline custom-cover editor (full-width) */}
      {coverEditOpen ? (
        <div class="cover-edit-row" data-cover-edit-for={book.id}>
          <div class="cover-edit-controls">
            <select
              class="cover-edit-style"
              aria-label="Cover style preset"
              value={coverStyle}
              onChange={(event) => setCoverStyle(event.currentTarget.value)}
            >
              {COVER_STYLE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <div class="cover-ref-wrap">
              <select
                class="cover-edit-ref"
                aria-label="Copy style from another book"
                value={coverRefId}
                onChange={(event) => {
                  const select = event.currentTarget;
                  const option = select.selectedOptions[0];
                  setCoverRefId(select.value);
                  setCoverRefUrl(option ? option.getAttribute("data-cover") || "" : "");
                }}
              >
                <option value="">Copy style from a book…</option>
                {coverRefGroups.map((group) => (
                  <optgroup key={group.label} label={group.label}>
                    {group.books.map((candidate) => (
                      <option
                        key={candidate.id}
                        value={candidate.id}
                        data-cover={candidate.cover_url}
                      >
                        {candidate.author
                          ? `${candidate.title} — ${candidate.author}`
                          : candidate.title}
                      </option>
                    ))}
                  </optgroup>
                ))}
              </select>
              <img
                class={coverRefUrl ? "cover-ref-thumb" : "cover-ref-thumb hidden"}
                src={coverRefUrl ? cachedCoverUrl(coverRefUrl) : undefined}
                alt=""
              />
            </div>
            <input
              type="text"
              class="cover-edit-hint"
              placeholder="Optional details (e.g. snowy forest, silver crown)"
              value={coverHint}
              onInput={(event) => setCoverHint(event.currentTarget.value)}
            />
          </div>
          <div class="cover-edit-actions">
            <button
              type="button"
              class="btn btn-primary btn-sm cover-edit-generate"
              data-id={book.id}
              disabled={coverBusy}
              onClick={() => void handleGenerateCover()}
            >
              {coverBusy ? "Generating…" : "✦ Generate Cover"}
            </button>
            {hasCustomCover ? (
              <button
                type="button"
                class="btn btn-secondary btn-sm cover-edit-revert"
                data-id={book.id}
                disabled={revertBusy}
                onClick={() => void handleRevertCover()}
              >
                {revertBusy ? "Reverting…" : "Revert"}
              </button>
            ) : null}
            <button
              type="button"
              class="btn btn-ghost btn-sm cover-edit-cancel"
              data-id={book.id}
              onClick={() => setCoverEditOpen(false)}
            >
              Cancel
            </button>
          </div>
        </div>
      ) : null}

      <div class="shelf-card-controls">
        <div class="stars">
          {[1, 2, 3, 4, 5].map((n) => {
            let starClass = "star-btn";
            if (ratingVal >= n) starClass += " filled";
            else if (ratingVal >= n - 0.5) starClass += " half";
            return (
              <button
                key={n}
                type="button"
                class={starClass}
                data-book-id={book.id}
                data-rating={n}
                title={`Rate ${n} stars (tap again for half-star)`}
                disabled={ratingBusy}
                onClick={() => void handleRate(n)}
              >
                ★
              </button>
            );
          })}
          {ratingVal > 0 && !Number.isInteger(ratingVal) ? (
            <span class="rating-num-badge">{ratingVal}</span>
          ) : null}
        </div>

        <select
          class="shelf-select"
          data-id={book.id}
          value={book.shelf}
          disabled={shelfBusy}
          onChange={(event) => void handleShelfChange(event.currentTarget.value)}
        >
          {SHELF_DROPDOWN_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>

      {bespokeBits.length || customTagPills.length ? (
        <div class="shelf-bespoke-row">
          {bespokeBits}
          {customTagPills}
        </div>
      ) : null}

      {book.notes ? (
        <div
          class="shelf-note-preview"
          title="Click to read or edit notes"
          onClick={() => openBookDetail(book)}
        >
          “{book.notes}”
        </div>
      ) : null}

      <div class="shelf-card-meta-row">
        {book.description ? (
          <details
            class="shelf-blurb"
            open={blurbAutoOpen}
            onToggle={(event) => setBlurbAutoOpen(event.currentTarget.open)}
          >
            <summary>Blurb</summary>
            <p>
              <FormattedBlurb text={book.description} />
            </p>
          </details>
        ) : (
          <button
            type="button"
            class="link-btn shelf-blurb-fetch-btn"
            disabled={blurbFetching}
            onClick={() => void handleFetchBlurb()}
          >
            {blurbFetching
              ? "Finding blurb…"
              : blurbNotFound
                ? "↻ Retry blurb"
                : "› Fetch blurb"}
          </button>
        )}
        {metaBits ? <span class="shelf-meta-mono">{metaBits}</span> : null}
      </div>

      <div class="shelf-card-footer">
        {book.has_epub ? (
          <>
            <div class="shelf-footer-actions">
              <button
                type="button"
                class={
                  isFinishedShelf
                    ? "btn btn-secondary btn-sm shelf-footer-primary epub-grab-outline"
                    : "btn btn-primary btn-sm shelf-footer-primary"
                }
                title={
                  offlineCachedBookIds.value.has(book.id)
                    ? "Open in offline EPUB reader (cached on this device)"
                    : "Read this EPUB in browser (automatically saves for offline reading)"
                }
                onClick={() => openEpubReader(book)}
              >
                {offlineCachedBookIds.value.has(book.id) ? "📖 Read · Offline" : "📖 Read"}
              </button>
              <button
                type="button"
                class="btn btn-secondary btn-sm shelf-footer-secondary"
                disabled={sendingKindle}
                onClick={() => void handleSendKindle()}
              >
                {sendingKindle ? "Sending…" : "Kindle →"}
              </button>
              <a
                class="btn btn-secondary btn-sm shelf-footer-secondary"
                href={`/api/books/${book.id}/epub`}
                download={book.epub_filename || ""}
                title={
                  book.epub_filename
                    ? `Download saved EPUB: ${book.epub_filename}`
                    : "Download saved EPUB"
                }
              >
                ↓
              </a>
            </div>
            {replaceEpubOpen ? (
              <div class="shelf-replace-drawer">
                <EpubGrabPanel
                  compact
                  autoGrab
                  buttonLabel="↻ Replace EPUB"
                  onClose={() => setReplaceEpubOpen(false)}
                  book={epubGrabBook}
                  context={epubGrabContext}
                />
              </div>
            ) : null}
          </>
        ) : (
          <EpubGrabPanel
            compact
            buttonVariant={isFinishedShelf ? "outline" : "accent"}
            buttonLabel="↓ Grab Book"
            book={epubGrabBook}
            context={epubGrabContext}
          />
        )}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Missing / next series books                                          */
/* ------------------------------------------------------------------ */

function isSeriesNovella(book: SeriesMissingBook): boolean {
  const pos = book.position;
  if (pos === null || pos === undefined) return false;
  return !Number.isInteger(pos) || pos < 1;
}

interface MissingSeriesBookCardProps {
  book: SeriesMissingBook;
  index: number;
  seriesName: string;
  seriesId: number | null;
}

function MissingSeriesBookRow({
  book,
  index,
  seriesName,
  seriesId,
}: MissingSeriesBookCardProps) {
  const [adding, setAdding] = useState(false);
  const [watchingBusy, setWatchingBusy] = useState(false);

  const watchedItem = findWatchedItem(book.title, book.author || "");
  const isWatched = Boolean(watchedItem);

  const pos = formatSeriesPos(book.position) || "Book";
  const novella = isSeriesNovella(book);
  const meta = [
    book.release_date || book.published_year || "",
    book.page_count ? `${book.page_count.toLocaleString()} pp` : "",
    book.upcoming ? "Upcoming" : "",
  ]
    .filter(Boolean)
    .join(" · ");

  const handleAdd = async (): Promise<void> => {
    if (adding) return;
    setAdding(true);
    try {
      await addMissingSeriesBookToTbr(book, seriesName, seriesId);
    } finally {
      setAdding(false);
    }
  };

  const handleWatch = async (): Promise<void> => {
    if (watchingBusy || isWatched) return;
    setWatchingBusy(true);
    try {
      await addToWatchlist({
        title: book.title,
        author: book.author || "",
        cover_url: book.cover_url || "",
        release_date: book.release_date || "",
        published_year: book.published_year ?? null,
        series_name: seriesName,
        series_position: book.position ?? null,
        series_id: seriesId,
        auto_download: true,
      });
    } finally {
      setWatchingBusy(false);
    }
  };

  const tbrButton = (
    <button
      type="button"
      class="btn btn-secondary btn-sm shelf-footer-secondary add-missing-tbr-btn"
      data-missing-idx={index}
      disabled={adding}
      onClick={() => void handleAdd()}
    >
      {adding ? "Adding…" : "+ TBR"}
    </button>
  );

  return (
    <div
      class={novella ? "series-ledger-row is-novella" : "series-ledger-row"}
      data-missing-idx={index}
    >
      <span class="series-ledger-pos">{pos}</span>
      <div class="series-ledger-main">
        <span class="series-ledger-title">{book.title}</span>
        {meta ? <span class="series-ledger-meta">{meta}</span> : null}
      </div>
      <div class="series-ledger-actions">
        {book.upcoming ? (
          <Fragment>
            <button
              type="button"
              class={
                isWatched
                  ? "btn btn-secondary btn-sm"
                  : "btn btn-primary btn-sm"
              }
              disabled={watchingBusy || isWatched}
              title="Watch and auto-download EPUB once released"
              onClick={() => void handleWatch()}
            >
              {isWatched ? "✓ Watching" : watchingBusy ? "Watching…" : "◎ Watch"}
            </button>
            {tbrButton}
          </Fragment>
        ) : (
          <EpubGrabPanel
            compact
            buttonVariant="outline"
            buttonLabel="↓ Grab"
            leadingActions={tbrButton}
            book={{
              title: book.title,
              author: book.author,
              cover_url: book.cover_url,
              published_year: book.published_year ?? null,
              page_count: book.page_count ?? null,
              series_name: seriesName,
              series_position: book.position,
              series_id: seriesId,
              book_id: book.book_id ?? null,
            }}
          />
        )}
      </div>
    </div>
  );
}

interface MissingBooksListProps {
  missing: readonly SeriesMissingBook[];
  seriesName: string;
  seriesId: number | null;
  hideNovellas: boolean;
}

function MissingBooksList({
  missing,
  seriesName,
  seriesId,
  hideNovellas,
}: MissingBooksListProps) {
  if (!missing.length) {
    return (
      <p class="small muted series-ledger-empty">
        You have all known books in this series on your shelves!
      </p>
    );
  }

  const visible = hideNovellas ? missing.filter((book) => !isSeriesNovella(book)) : missing;

  return (
    <div class="series-ledger">
      {visible.map((book, index) => (
        <MissingSeriesBookRow
          key={`${book.title}-${book.position ?? index}`}
          book={book}
          index={index}
          seriesName={seriesName}
          seriesId={seriesId}
        />
      ))}
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Series group                                                         */
/* ------------------------------------------------------------------ */

interface SeriesGroupProps {
  group: SeriesGroupData;
  /** Legacy forces every group open while the search box has text. */
  searchActive: boolean;
}

function SeriesGroup({ group, searchActive }: SeriesGroupProps) {
  const overview = group.overview;
  const expanded = expandedSeries.value.has(group.key) || searchActive;

  const author = cleanAuthorDisplay(
    (overview && overview.author) ||
      group.books.find((book) => book.author)?.author ||
      "",
  );
  const seriesId = seriesIdFor(group);
  const totalBooks =
    (overview && overview.series_total) ||
    group.books.find((book) => book.series_total)?.series_total ||
    null;
  const ownedCount = overview ? overview.owned_count : group.books.length;
  const readCount = overview
    ? overview.read_count
    : group.books.filter((book) => book.shelf === "read").length;
  const tbrCount = overview
    ? overview.tbr_count
    : group.books.filter((book) => book.shelf === "to-read").length;
  const readingCount = overview
    ? overview.reading_count
    : group.books.filter((book) => book.shelf === "currently-reading").length;

  const cache = seriesCatalogCache.value[group.key] ?? null;
  const catalogLoading = Boolean(seriesCatalogLoading.value[group.key]);
  const nextBook: SeriesNextBook | null =
    (cache && cache.next_book) || (overview && overview.next_book) || null;
  const missingBooks: SeriesMissingBook[] =
    (cache && cache.missing_books) || (overview && overview.missing_books) || [];
  const hasCatalog = Boolean(cache || (overview && overview.has_catalog));

  const [artBusy, setArtBusy] = useState(false);
  const [monitorBusy, setMonitorBusy] = useState(false);
  const [catalogBusy, setCatalogBusy] = useState(false);
  const [addingNext, setAddingNext] = useState(false);
  const [missingOpen, setMissingOpen] = useState(false);
  const [hideNovellas, setHideNovellas] = useState(true);
  const autoCatalogRef = useRef(false);

  const monitoredRecord = findMonitoredSeries(group.series_name, seriesId);
  const isMonitored = monitoredRecord
    ? !monitoredRecord.paused
    : Boolean(overview?.is_monitored);
  const monitoredId = monitoredRecord?.id ?? overview?.monitored_series_id ?? null;

  const handleToggleMonitor = async (): Promise<void> => {
    if (monitorBusy) return;
    setMonitorBusy(true);
    try {
      if (isMonitored && monitoredId !== null) {
        await unmonitorSeries(monitoredId);
      } else {
        const firstCover = group.books.find((b) => b.cover_url)?.cover_url || "";
        await monitorSeries({
          series_name: group.series_name,
          author:
            (overview && overview.author) ||
            group.books.find((b) => b.author)?.author ||
            "",
          series_id: seriesId,
          cover_url: firstCover,
          auto_download: true,
        });
      }
    } finally {
      setMonitorBusy(false);
    }
  };

  const novellaCount = missingBooks.filter((book) => isSeriesNovella(book)).length;
  const mainMissingCount = missingBooks.length - novellaCount;
  const effectiveHideNovellas = hideNovellas && mainMissingCount > 0 && novellaCount > 0;

  /* Lazy-load the Hardcover catalog the first time a group is opened. */
  useEffect(() => {
    if (!expanded || searchActive || hasCatalog || autoCatalogRef.current) return;
    autoCatalogRef.current = true;
    void loadSeriesCatalog(group.series_name, { seriesId, key: group.key });
  }, [expanded, searchActive, hasCatalog, group.series_name, group.key, seriesId]);

  const toggle = (): void => {
    toggleSeriesExpanded(group.key);
  };

  const handleArt = async (): Promise<void> => {
    if (artBusy) return;
    setArtBusy(true);
    try {
      await apiClient.series.generateArt(group.series_name);
      showToast(`Banner updated for ${group.series_name}.`);
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not generate series artwork."), true);
    } finally {
      setArtBusy(false);
    }
  };

  const handleFetchCatalog = async (): Promise<void> => {
    if (catalogBusy) return;
    setCatalogBusy(true);
    setMissingOpen(true);
    try {
      await loadSeriesCatalog(group.series_name, { seriesId, key: group.key });
    } finally {
      setCatalogBusy(false);
    }
  };

  const handleAddNext = async (): Promise<void> => {
    if (!nextBook || addingNext) return;
    setAddingNext(true);
    try {
      await addMissingSeriesBookToTbr(nextBook, group.series_name, seriesId);
    } finally {
      setAddingNext(false);
    }
  };

  const fanCovers = group.books.slice(0, 4).map((book, index) =>
    book.cover_url ? (
      <div key={`${book.id}-${index}`} class="series-fan-item">
        <img src={cachedCoverUrl(book.cover_url)} alt={book.title} loading="lazy" />
      </div>
    ) : (
      <div key={`${book.id}-${index}`} class="series-fan-item">
        <span>{formatSeriesPos(book.series_position) || book.title.slice(0, 14)}</span>
      </div>
    ),
  );

  const pills: ComponentChildren[] = [
    <span key="count" class="mini-pill">
      {ownedCount}
      {totalBooks && totalBooks >= ownedCount ? ` of ${totalBooks}` : ""}{" "}
      {ownedCount === 1 ? "book" : "books"}
    </span>,
  ];
  if (readCount) {
    pills.push(
      <span key="read" class="mini-pill">
        {readCount} read
      </span>,
    );
  }
  if (readingCount) {
    pills.push(
      <span key="reading" class="mini-pill">
        {readingCount} reading
      </span>,
    );
  }
  if (tbrCount) {
    pills.push(
      <span key="tbr" class="mini-pill">
        {tbrCount} TBR
      </span>,
    );
  }
  if (isMonitored) {
    pills.push(
      <span
        key="monitored"
        class="mini-pill series-monitored-pill"
        title="Monitoring this series for upcoming releases (auto-downloads when out)"
      >
        ● Monitoring
      </span>,
    );
  }

  const bannerUrl = overview && overview.banner_url ? overview.banner_url : "";
  const nextPos = nextBook ? formatSeriesPos(nextBook.position) : "";
  const catalogButtonLabel =
    catalogBusy || catalogLoading
      ? "Checking…"
      : hasCatalog
        ? "↻ Refresh"
        : "✦ Check Series";

  const seriesHeaderInfo = (
    <>
      <div class="series-title-row">
        <h3>{group.series_name}</h3>
        {author ? <span class="rec-author">{author}</span> : null}
      </div>
      <div class="series-meta-row">{pills}</div>
    </>
  );

  return (
    <div
      class={`series-group${expanded ? " expanded" : ""}${bannerUrl ? " has-banner" : ""}`}
      data-series-key={group.key}
      data-series-name={group.series_name}
      data-series-id={seriesId ?? ""}
    >
      {bannerUrl ? (
        <div
          class="series-header series-banner"
          role="button"
          tabindex={0}
          aria-expanded={expanded ? "true" : "false"}
          onClick={toggle}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              toggle();
            }
          }}
        >
          <img class="series-banner-img" src={bannerUrl} alt="" loading="lazy" />
          <div class="series-banner-scrim" />
          <div class="series-banner-top-actions">
            <button
              type="button"
              class={
                isMonitored
                  ? "series-art-btn series-monitor-btn is-monitored"
                  : "series-art-btn series-monitor-btn"
              }
              title={
                isMonitored
                  ? "Series is monitored — click to stop monitoring"
                  : "Monitor this series and auto-download upcoming books when released"
              }
              disabled={monitorBusy}
              onClick={(event) => {
                event.stopPropagation();
                void handleToggleMonitor();
              }}
            >
              {monitorBusy
                ? "Saving…"
                : isMonitored
                  ? "● Monitoring"
                  : "◎ Monitor"}
            </button>
            <button
              type="button"
              class={artBusy ? "series-art-btn is-busy" : "series-art-btn"}
              data-series-name={group.series_name}
              title="Regenerate series banner artwork"
              disabled={artBusy}
              onClick={(event) => {
                event.stopPropagation();
                void handleArt();
              }}
            >
              {artBusy ? "Drawing…" : "↻ Art"}
            </button>
          </div>
          <div class="series-banner-content">
            <div class="series-header-info">{seriesHeaderInfo}</div>
            <span class="series-expand-cue" aria-hidden="true">
              <span class="series-expand-label">
                {expanded
                  ? "Hide"
                  : `${group.books.length} ${group.books.length === 1 ? "book" : "books"}`}
              </span>
              <span class="series-chevron">{expanded ? "▾" : "▸"}</span>
            </span>
          </div>
        </div>
      ) : (
        <div
          class="series-header"
          role="button"
          tabindex={0}
          aria-expanded={expanded ? "true" : "false"}
          onClick={toggle}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              toggle();
            }
          }}
        >
          <div class="series-covers-fan">{fanCovers}</div>
          <div class="series-header-info">{seriesHeaderInfo}</div>
          <button
            type="button"
            class={
              isMonitored
                ? "series-art-btn series-art-btn-light series-monitor-btn is-monitored"
                : "series-art-btn series-art-btn-light series-monitor-btn"
            }
            title={
              isMonitored
                ? "Series is monitored — click to stop monitoring"
                : "Monitor this series and auto-download upcoming books when released"
            }
            disabled={monitorBusy}
            onClick={(event) => {
              event.stopPropagation();
              void handleToggleMonitor();
            }}
          >
            {monitorBusy
              ? "Saving…"
              : isMonitored
                ? "● Monitoring"
                : "◎ Monitor"}
          </button>
          <button
            type="button"
            class={
              artBusy
                ? "series-art-btn series-art-btn-light is-busy"
                : "series-art-btn series-art-btn-light"
            }
            data-series-name={group.series_name}
            title="Generate full-bleed series banner artwork"
            disabled={artBusy}
            onClick={(event) => {
              event.stopPropagation();
              void handleArt();
            }}
          >
            {artBusy ? "Drawing…" : "✦ Art"}
          </button>
          <span class="series-expand-cue series-expand-cue-light" aria-hidden="true">
            <span class="series-expand-label">
              {expanded
                ? "Hide"
                : `${group.books.length} ${group.books.length === 1 ? "book" : "books"}`}
            </span>
            <span class="series-chevron">{expanded ? "▾" : "▸"}</span>
          </span>
        </div>
      )}

      {nextBook ? (
        <div class="series-next-strip" data-series-next={group.key}>
          <div class="series-next-label">
            <span class="series-next-tag">
              {nextBook.in_library ? "Next on TBR" : "Next in Series"}
            </span>
            <strong class="series-next-title">{nextBook.title}</strong>
            {nextPos ? <span class="series-next-pos">{nextPos}</span> : null}
          </div>
          <div class="series-next-controls">
            <EpubGrabPanel
              key={`${nextBook.book_id ?? ""}:${nextBook.title}:${nextBook.author ?? ""}`}
              compact
              buttonLabel="↓ Grab Book"
              leadingActions={
                nextBook.in_library ? null : (
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm shelf-footer-secondary next-add-tbr-btn"
                    data-series-key={group.key}
                    disabled={addingNext}
                    onClick={() => void handleAddNext()}
                  >
                    {addingNext ? "Adding…" : "+ Add to TBR"}
                  </button>
                )
              }
              book={{
                title: nextBook.title,
                author: nextBook.author || "",
                cover_url: nextBook.cover_url,
                series_name: group.series_name,
                series_position: nextBook.position,
                series_id: seriesId,
                book_id: nextBook.book_id ?? null,
              }}
            />
          </div>
        </div>
      ) : null}

      <div class={expanded ? "series-body" : "series-body hidden"}>
        <div class="series-books-grid">
          {group.books.map((book) => (
            <ShelfBookCard key={book.id} book={book} />
          ))}
        </div>

        <div class="series-missing-box">
          <div class="series-missing-head">
            <button
              type="button"
              class="series-missing-toggle"
              aria-expanded={missingOpen ? "true" : "false"}
              onClick={() => {
                if (!hasCatalog && !catalogLoading && !catalogBusy) {
                  void handleFetchCatalog();
                } else {
                  setMissingOpen((open) => !open);
                }
              }}
            >
              <span class="series-missing-chev" aria-hidden="true">›</span>
              <span>Other books in {group.series_name}</span>
              {hasCatalog ? (
                <span class="series-missing-count">{missingBooks.length}</span>
              ) : null}
            </button>
            <div class="series-missing-head-right">
              {hasCatalog && missingOpen && mainMissingCount > 0 && novellaCount > 0 ? (
                <button
                  type="button"
                  class={
                    effectiveHideNovellas
                      ? "series-novella-filter active"
                      : "series-novella-filter"
                  }
                  onClick={() => setHideNovellas((hide) => !hide)}
                >
                  {effectiveHideNovellas
                    ? `Hide novellas (${novellaCount})`
                    : `Showing novellas (${novellaCount})`}
                </button>
              ) : null}
              <button
                type="button"
                class="btn btn-ghost btn-sm fetch-series-catalog-btn"
                data-series-key={group.key}
                disabled={catalogBusy || catalogLoading}
                onClick={() => void handleFetchCatalog()}
              >
                {catalogButtonLabel}
              </button>
            </div>
          </div>
          {hasCatalog && missingOpen ? (
            <div class="series-missing-container" data-missing-for={group.key}>
              <MissingBooksList
                missing={missingBooks}
                seriesName={group.series_name}
                seriesId={seriesId}
                hideNovellas={effectiveHideNovellas}
              />
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Pinned currently-reading strip                                       */
/* ------------------------------------------------------------------ */

function CurrentlyReadingCard({ book }: { book: Book }) {
  const [pct, setPct] = useState<number>(() => clampPct(book.progress_pct));
  const [saving, setSaving] = useState(false);
  const [finishing, setFinishing] = useState(false);
  const [coverFailed, setCoverFailed] = useState(false);

  const coverSrc = cachedCoverUrl(book.cover_url);
  const displayAuthor = cleanAuthorDisplay(book.author);

  useEffect(() => {
    setPct(clampPct(book.progress_pct));
  }, [book.id, book.progress_pct]);

  useEffect(() => {
    setCoverFailed(false);
  }, [book.id, book.cover_url]);

  const saveProgress = async (value: number): Promise<void> => {
    if (saving) return;
    setSaving(true);
    try {
      const updated = await apiClient.books.update(book.id, { progress_pct: value });
      updateBookInState(updated);
      if (value >= 100) {
        showToast("100%! Tap Finished to rate & log it.");
      }
    } catch (err) {
      showToast(errorMessage(err, "Couldn't save your progress."), true);
      setPct(clampPct(book.progress_pct));
    } finally {
      setSaving(false);
    }
  };

  const handleBump = (): void => {
    const next = Math.min(100, clampPct(pct + 10));
    setPct(next);
    void saveProgress(next);
  };

  const handleFinish = async (): Promise<void> => {
    if (finishing) return;
    setFinishing(true);
    try {
      const updated = await apiClient.books.update(book.id, {
        shelf: "read",
        progress_pct: 100,
        date_read: todayIso(),
      });
      showToast(`Finished "${updated.title}"! Add your rating & notes.`);
      void refreshHeaderStats();
      updateBookInState(updated);
      void loadShelves();
      openBookDetail(updated, { justFinished: true });
    } catch (err) {
      showToast(errorMessage(err, "Couldn't mark that book finished."), true);
    } finally {
      setFinishing(false);
    }
  };

  return (
    <div class="cr-card" data-cr-id={book.id}>
      {coverSrc && !coverFailed ? (
        <div class="cr-thumb" onClick={() => openBookDetail(book)}>
          <img
            src={coverSrc}
            alt={book.title}
            onError={() => setCoverFailed(true)}
          />
        </div>
      ) : (
        <div class="cr-thumb" onClick={() => openBookDetail(book)}>
          {book.title}
        </div>
      )}
      <div class="cr-body">
        <div class="cr-title" onClick={() => openBookDetail(book)}>
          {book.title}
        </div>
        <div class="small muted">{displayAuthor || "Unknown author"}</div>
        <div class="cr-progress-row">
          <input
            type="range"
            class="cr-progress-slider"
            data-id={book.id}
            min="0"
            max="100"
            step="5"
            value={pct}
            aria-label={`Reading progress for ${book.title}`}
            onInput={(event) => setPct(Number(event.currentTarget.value))}
            onChange={(event) => void saveProgress(Number(event.currentTarget.value))}
          />
          <span class="cr-progress-pct">{pct}%</span>
        </div>
        <div class="cr-actions">
          {book.has_epub ? (
            <button
              type="button"
              class="btn btn-secondary btn-sm cr-read-btn"
              data-id={book.id}
              onClick={() => openEpubReader(book)}
            >
              📖 Read
            </button>
          ) : null}
          <button
            type="button"
            class="link-btn cr-notes-btn"
            data-id={book.id}
            onClick={() => openBookDetail(book)}
          >
            ✎ Notes
          </button>
          <button
            type="button"
            class="link-btn cr-bump-btn"
            data-id={book.id}
            title="Add 10% to your progress"
            disabled={saving || pct >= 100}
            onClick={handleBump}
          >
            +10%
          </button>
          <button
            type="button"
            class="btn btn-primary btn-sm cr-finish-btn"
            data-id={book.id}
            disabled={finishing}
            onClick={() => void handleFinish()}
          >
            {finishing ? "Finishing…" : "✓ Finished!"}
          </button>
        </div>
      </div>
    </div>
  );
}

function CurrentlyReadingStrip() {
  const list = currentlyReadingBooks.value;
  const shelf = currentShelf.value;

  if (!list.length || shelf === "currently-reading") {
    return <div id="currently-reading-strip" class="cr-strip hidden" />;
  }

  return (
    <div id="currently-reading-strip" class="cr-strip">
      <div class="cr-strip-header">
        <div class="eyebrow" style={{ marginBottom: "0" }}>
          Currently Reading ({list.length})
        </div>
        <span class="small muted">Slide progress or tap Finished to rate</span>
      </div>
      <div class="cr-cards">
        {list.map((book) => (
          <CurrentlyReadingCard key={book.id} book={book} />
        ))}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* View                                                                 */
/* ------------------------------------------------------------------ */

export function ShelvesView() {
  const shelf = currentShelf.value;
  const sort = currentSort.value;
  const format = currentFormat.value;
  const activeTag = currentTag.value;
  const tags = tagCounts.value;
  const grouped = groupBySeries.value;
  const search = searchQuery.value;
  const allBooks = books.value;
  const loading = booksLoading.value;
  const isActive = activeTab.value === "shelves";
  const counts = effectiveShelfCounts.value;
  const countsKey = SHELF_FILTERS.map((f) => counts[f.shelf] ?? "").join(",");
  const tbrCount = counts["to-read"];
  const showSpinTbr = tbrCount === null || tbrCount > 0;

  const [searchDraft, setSearchDraft] = useState(search);
  const searchTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const filtersRef = useRef<HTMLDivElement>(null);
  const organizeWrapRef = useRef<HTMLDivElement>(null);

  const [organizeOpen, setOrganizeOpen] = useState(false);
  const [fadeLeft, setFadeLeft] = useState(false);
  const [fadeRight, setFadeRight] = useState(false);

  const [bannerText, setBannerText] = useState("");
  const [detectBusy, setDetectBusy] = useState(false);
  const [detectRunning, setDetectRunning] = useState(false);
  const [detectLabel, setDetectLabel] = useState("✦ Pair Series");
  const [illustrateBusy, setIllustrateBusy] = useState(false);
  const [illustrateLabel, setIllustrateLabel] = useState("✦ Illustrate Series");
  const [enrichBusy, setEnrichBusy] = useState(false);
  const [enrichRunning, setEnrichRunning] = useState(false);
  const [enrichLabel, setEnrichLabel] = useState("✦ Enrich Blurbs & Covers");
  const [qualityScanBusy, setQualityScanBusy] = useState(false);
  const [qualityScanLabel, setQualityScanLabel] = useState("✓ Check EPUB Formatting");

  const detectRunningRef = useRef(false);
  const detectStopRef = useRef(false);
  const enrichRunningRef = useRef(false);
  const enrichStopRef = useRef(false);

  const organizeRunning = detectRunning || illustrateBusy || enrichRunning || qualityScanBusy;

  const isWatchlistShelf = shelf === "watchlist";
  const isSharedShelf = shelf === "shared";
  const isBuddyShelf = shelf === "buddy";
  const { groups, standalone } = buildSeriesGroups(allBooks, seriesOverview.value);
  const showGrouped =
    !isWatchlistShelf &&
    !isSharedShelf &&
    !isBuddyShelf &&
    grouped &&
    allBooks.length > 0 &&
    groups.length > 0;

  const syncFilterFades = (): void => {
    const el = filtersRef.current;
    if (!el) return;
    const maxScroll = el.scrollWidth - el.clientWidth;
    if (maxScroll <= 2) {
      setFadeLeft(false);
      setFadeRight(false);
      return;
    }
    setFadeLeft(el.scrollLeft > 4);
    setFadeRight(el.scrollLeft < maxScroll - 4);
  };

  /* Close the Organize popover on outside click or Escape. */
  useEffect(() => {
    if (!organizeOpen) return;
    const handlePointerDown = (event: MouseEvent): void => {
      if (
        organizeWrapRef.current &&
        !organizeWrapRef.current.contains(event.target as Node)
      ) {
        setOrganizeOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setOrganizeOpen(false);
    };
    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [organizeOpen]);

  /* Keep the shelf filter sliding pill & mobile scroll fades aligned. */
  useEffect(() => {
    if (!isActive) return;
    const container = filtersRef.current;
    if (!container) return;
    let cancelled = false;

    const sync = (instant = false): void => {
      syncSlidingIndicator(container, ".filter-pill[data-shelf].active", {
        mode: "pill",
        instant,
      });
      syncFilterFades();
    };

    const raf = requestAnimationFrame(() => sync(false));
    const onResize = (): void => sync(true);
    window.addEventListener("resize", onResize);

    if (document.fonts?.ready) {
      document.fonts.ready
        .then(() => {
          if (!cancelled) sync(true);
        })
        .catch(() => {
          // Font loading failed — the indicator is already positioned.
        });
    }

    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      window.removeEventListener("resize", onResize);
    };
  }, [isActive, shelf, tags.length, countsKey]);

  useEffect(() => {
    return () => {
      if (searchTimerRef.current !== null) clearTimeout(searchTimerRef.current);
    };
  }, []);

  const handleSearchInput = (value: string): void => {
    setSearchDraft(value);
    if (searchTimerRef.current !== null) clearTimeout(searchTimerRef.current);
    searchTimerRef.current = setTimeout(() => {
      searchTimerRef.current = null;
      setSearchQuery(value, { reload: true });
    }, SEARCH_DEBOUNCE_MS);
  };

  /* ----- Toolbar: Pair Series (detect) ------------------------------ */

  const handleDetectSeries = async (): Promise<void> => {
    if (detectRunningRef.current) {
      detectStopRef.current = true;
      setDetectBusy(true);
      setDetectLabel("Stopping…");
      return;
    }

    detectRunningRef.current = true;
    detectStopRef.current = false;
    setDetectRunning(true);
    setDetectBusy(false);
    setDetectLabel("■ Stop Pairing");
    setBannerText(
      "Matching books into series with Hardcover, fuzzy matching, and AI…",
    );

    let totalChecked = 0;
    let totalMatched = 0;
    let totalTarget: number | null = null;
    let lastRemaining = 0;

    try {
      while (!detectStopRef.current) {
        const res = await apiClient.books.detectSeries(25);
        if (totalTarget === null) {
          totalTarget = res.total_needing_before ?? res.checked + res.remaining;
        }
        totalChecked += res.checked;
        totalMatched += res.matched;
        lastRemaining = res.remaining;

        if (res.checked === 0) break;

        if (res.remaining > 0 && !detectStopRef.current) {
          setBannerText(
            `Pairing series… ${totalChecked} of ${totalTarget} checked (${totalMatched} placed into series, ${res.remaining} remaining).`,
          );
          setDetectLabel(`■ Stop (${totalChecked}/${totalTarget})`);
        }

        void loadShelves();
        if (res.remaining === 0) break;
      }

      const doneMessage =
        totalChecked === 0
          ? "All books on your shelves have already been checked for series!"
          : detectStopRef.current && lastRemaining > 0
            ? `Paused after checking ${totalChecked} books (${totalMatched} placed into series). ${lastRemaining} remaining — click again to resume.`
            : `Done! Checked ${totalChecked} books and paired ${totalMatched} into series.`;
      setBannerText(doneMessage);
      showToast(doneMessage);
      void loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not pair series."), true);
      if (totalChecked > 0) {
        setBannerText(
          `Paired ${totalMatched} of ${totalChecked} checked books before an error occurred. Click again to resume.`,
        );
      }
    } finally {
      detectRunningRef.current = false;
      detectStopRef.current = false;
      setDetectRunning(false);
      setDetectBusy(false);
      setDetectLabel("✦ Pair Series");
    }
  };

  /* ----- Toolbar: Enrich metadata ----------------------------------- */

  const handleEnrich = async (): Promise<void> => {
    if (enrichRunningRef.current) {
      enrichStopRef.current = true;
      setEnrichBusy(true);
      setEnrichLabel("Stopping...");
      return;
    }

    enrichRunningRef.current = true;
    enrichStopRef.current = false;
    setEnrichRunning(true);
    setEnrichBusy(false);
    setEnrichLabel("■ Stop Enriching");
    setBannerText("Fetching blurbs, covers, page counts, and genres...");

    let totalChecked = 0;
    let totalEnriched = 0;
    let totalTarget: number | null = null;
    let lastRemaining = 0;

    try {
      while (!enrichStopRef.current) {
        const res = await apiClient.books.enrich(20);
        if (totalTarget === null) {
          totalTarget = res.total_needing_before ?? res.checked + res.remaining;
        }
        totalChecked += res.checked;
        totalEnriched += res.enriched;
        lastRemaining = res.remaining;

        if (res.checked === 0) break;

        if (res.remaining > 0 && !enrichStopRef.current) {
          setBannerText(
            `Enriching library… ${totalChecked} of ${totalTarget} checked (${totalEnriched} enriched, ${res.remaining} remaining).`,
          );
          setEnrichLabel(`■ Stop (${totalChecked}/${totalTarget})`);
        }

        void loadShelves();
        if (res.remaining === 0) break;
      }

      const doneMessage =
        totalChecked === 0
          ? "Every book on your shelves has already been checked for blurbs, covers, page counts, and genres!"
          : enrichStopRef.current && lastRemaining > 0
            ? `Paused after checking ${totalChecked} books (${totalEnriched} enriched). ${lastRemaining} remaining — click again to resume.`
            : `Done! Enriched ${totalEnriched} of ${totalChecked} checked books with blurbs, covers, pages, and genres.`;
      setBannerText(doneMessage);
      showToast(doneMessage);
      void loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not enrich your library."), true);
      if (totalChecked > 0) {
        setBannerText(
          `Enriched ${totalEnriched} of ${totalChecked} checked books before an error occurred. Click again to resume.`,
        );
      }
    } finally {
      enrichRunningRef.current = false;
      enrichStopRef.current = false;
      setEnrichRunning(false);
      setEnrichBusy(false);
      setEnrichLabel("✦ Enrich Blurbs & Covers");
    }
  };

  /* ----- Toolbar: Illustrate Series (batch banners) ----------------- */

  const handleIllustrateSeries = async (): Promise<void> => {
    if (illustrateBusy) return;
    setIllustrateBusy(true);
    setIllustrateLabel("Illustrating…");
    setBannerText("Illustrating full-bleed series banners…");

    try {
      const res = await apiClient.series.generateArtBatch(6);
      let message: string;
      if (res.generated > 0) {
        message = `Illustrated ${res.generated} series${
          res.remaining ? ` (${res.remaining} remaining — click again for more)` : ""
        }.`;
      } else if (res.remaining === 0) {
        message = "Every series on your shelf already has banner artwork!";
      } else {
        message =
          (res.failed && res.failed[0] && res.failed[0].error) ||
          "Could not generate banners.";
      }
      setBannerText(message);
      showToast(message);
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not illustrate series."), true);
      setBannerText("");
    } finally {
      setIllustrateBusy(false);
      setIllustrateLabel("✦ Illustrate Series");
    }
  };

  const handleScanEpubQuality = async (): Promise<void> => {
    if (qualityScanBusy) return;
    setQualityScanBusy(true);
    setQualityScanLabel("Checking EPUBs…");
    setBannerText("Scanning saved EPUBs for mid-sentence paragraph breaks & PDF glitches…");
    try {
      const res = await apiClient.books.scanEpubQuality(false);
      const flaggedCount = res.warning_count + res.poor_count;
      let message = "";
      if (res.total_epubs === 0) {
        message = "No saved EPUBs found on your shelves to inspect.";
      } else if (flaggedCount === 0) {
        message = `Checked ${res.total_epubs} EPUB${res.total_epubs === 1 ? "" : "s"} — all clean!`;
      } else {
        const preview = res.flagged
          .slice(0, 3)
          .map((item) => item.title)
          .join(", ");
        const extra = res.flagged.length > 3 ? ` (+${res.flagged.length - 3} more)` : "";
        message = `Checked ${res.total_epubs} EPUBs · ${res.ok_count} clean · ${flaggedCount} with formatting issues: ${preview}${extra}. Click any ⚠ badge to inspect, repair, or replace.`;
      }
      setBannerText(message);
      showToast(
        flaggedCount > 0
          ? `Found ${flaggedCount} EPUB${flaggedCount === 1 ? "" : "s"} with formatting issues.`
          : message,
      );
      await loadShelves();
    } catch (err) {
      showToast(errorMessage(err, "Could not scan EPUB formatting."), true);
      setBannerText("");
    } finally {
      setQualityScanBusy(false);
      setQualityScanLabel("✓ Check EPUB Formatting");
    }
  };

  /* ----- Shelf list body -------------------------------------------- */

  let listBody: ComponentChildren = null;

  if (isWatchlistShelf) {
    listBody = <WatchlistPanel search={search} />;
  } else if (isSharedShelf) {
    listBody = <SharedLibraryPanel search={search} />;
  } else if (isBuddyShelf) {
    listBody = <BuddyReadsPanel search={search} />;
  } else if (!allBooks.length) {
    // Legacy leaves the grid empty until the first fetch resolves.
    listBody = loading ? null : (
      <div class="card">
        <p class="muted">
          No books on this shelf yet. Import your Goodreads / Amazon history or
          click <strong>+ Add a Book</strong>.
        </p>
      </div>
    );
  } else if (!grouped) {
    listBody = allBooks.map((book) => <ShelfBookCard key={book.id} book={book} />);
  } else if (!groups.length) {
    listBody = standalone.map((book) => <ShelfBookCard key={book.id} book={book} />);
  } else {
    listBody = (
      <Fragment>
        <div>
          <div class="series-section-heading">
            <h3>Series on Your Shelf</h3>
            <span class="small muted">{groups.length} series</span>
          </div>
          <div class="series-groups">
            {groups.map((group) => (
              <SeriesGroup
                key={group.key}
                group={group}
                searchActive={Boolean(search.trim())}
              />
            ))}
          </div>
        </div>

        {standalone.length ? (
          <div>
            <div class="series-section-heading">
              <h3>{"Standalone & Unpaired Books"}</h3>
              <span class="small muted">
                {standalone.length} {standalone.length === 1 ? "book" : "books"}
              </span>
            </div>
            <div class="shelf-grid">
              {standalone.map((book) => (
                <ShelfBookCard key={book.id} book={book} />
              ))}
            </div>
          </div>
        ) : null}
      </Fragment>
    );
  }

  const filterWrapClass = [
    "shelf-filters-wrap",
    fadeLeft ? "has-fade-left" : "",
    fadeRight ? "has-fade-right" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <section id="tab-shelves" class={isActive ? "tab-panel active" : "tab-panel"}>
      <div class="panel-header shelves-panel-header">
        <div>
          <div class="eyebrow">Chapter III · Personal Library</div>
          <h2>My Shelves</h2>
          <p class="muted">
            Books marked Read, DNF, or Currently Reading are automatically
            excluded from future recommendations.
          </p>
        </div>
        <div class="header-actions shelves-header-actions">
          <button
            type="button"
            class="btn btn-primary"
            id="open-add-book-btn"
            onClick={openAddBookModal}
          >
            + Add a Book
          </button>
          {showSpinTbr ? (
            <button
              type="button"
              class="btn btn-secondary shelves-spin-btn"
              id="shelves-tbr-spin-btn"
              title="Pick a random book from your To Be Read shelf"
              onClick={() => void runTbrPick("random")}
            >
              ↻ Spin TBR
            </button>
          ) : null}
          <div class="organize-menu-wrap" ref={organizeWrapRef}>
            <button
              type="button"
              class={
                organizeRunning
                  ? "btn btn-secondary organize-trigger is-running"
                  : "btn btn-secondary organize-trigger"
              }
              id="shelves-organize-btn"
              aria-haspopup="menu"
              aria-expanded={organizeOpen ? "true" : "false"}
              title="Organize library: pair series, illustrate banners, enrich metadata"
              onClick={() => setOrganizeOpen((open) => !open)}
            >
              {organizeRunning ? (
                <>
                  <span class="organize-running-dot" aria-hidden="true" />
                  <span>Organizing…</span>
                </>
              ) : (
                <span>⋯ Organize</span>
              )}
            </button>
            {organizeOpen ? (
              <div class="organize-menu" role="menu" aria-label="Organize library">
                <button
                  type="button"
                  role="menuitem"
                  class="organize-menu-item"
                  id="detect-series-btn"
                  title="Automatically pair books into series using Hardcover, fuzzy matching, and AI"
                  disabled={detectBusy}
                  onClick={() => {
                    setOrganizeOpen(false);
                    void handleDetectSeries();
                  }}
                >
                  <span class="organize-menu-title">{detectLabel}</span>
                  <span class="organize-menu-desc">
                    Group books into series in reading order
                  </span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  class="organize-menu-item"
                  id="illustrate-series-btn"
                  title="Generate full-bleed banner artwork for series without art"
                  disabled={illustrateBusy}
                  onClick={() => {
                    setOrganizeOpen(false);
                    void handleIllustrateSeries();
                  }}
                >
                  <span class="organize-menu-title">{illustrateLabel}</span>
                  <span class="organize-menu-desc">
                    Paint atmospheric banners for your series
                  </span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  class="organize-menu-item"
                  id="enrich-library-btn"
                  title="Fetch missing blurbs, covers, page counts, and genres"
                  disabled={enrichBusy}
                  onClick={() => {
                    setOrganizeOpen(false);
                    void handleEnrich();
                  }}
                >
                  <span class="organize-menu-title">{enrichLabel}</span>
                  <span class="organize-menu-desc">
                    Fill in missing blurbs, covers, pages, and genres
                  </span>
                </button>
                <button
                  type="button"
                  role="menuitem"
                  class="organize-menu-item"
                  id="scan-epub-quality-btn"
                  title="Scan saved EPUBs for broken paragraphs, PDF artifacts, and garbled text"
                  disabled={qualityScanBusy}
                  onClick={() => {
                    setOrganizeOpen(false);
                    void handleScanEpubQuality();
                  }}
                >
                  <span class="organize-menu-title">{qualityScanLabel}</span>
                  <span class="organize-menu-desc">
                    Audit saved EPUBs for broken paragraphs &amp; PDF rips
                  </span>
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </div>

      <div
        id="enrich-banner"
        class={
          bannerText
            ? "banner banner-info shelves-status-banner"
            : "banner banner-info shelves-status-banner hidden"
        }
      >
        <span>{bannerText}</span>
        {detectRunning ? (
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            disabled={detectBusy}
            onClick={() => void handleDetectSeries()}
          >
            {detectBusy ? "Stopping…" : "■ Stop"}
          </button>
        ) : null}
        {enrichRunning ? (
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            disabled={enrichBusy}
            onClick={() => void handleEnrich()}
          >
            {enrichBusy ? "Stopping…" : "■ Stop"}
          </button>
        ) : null}
      </div>

      <CurrentlyReadingStrip />

      <div class="toolbar shelves-toolbar">
        <div class={filterWrapClass}>
          <div
            class="shelf-filters"
            id="shelf-filters"
            ref={filtersRef}
            onScroll={syncFilterFades}
          >
            <span class="sliding-indicator" aria-hidden="true" />
            {SHELF_FILTERS.map((filter) => {
              const count = counts[filter.shelf];
              return (
                <button
                  key={filter.shelf}
                  type="button"
                  class={filter.shelf === shelf ? "filter-pill active" : "filter-pill"}
                  data-shelf={filter.shelf}
                  onClick={() =>
                    setActiveShelf(filter.shelf, { updateUrl: true, reload: true })
                  }
                >
                  <span class="filter-pill-label">{filter.label}</span>
                  {count !== null ? (
                    <span
                      class={
                        count === 0
                          ? "filter-pill-count is-zero"
                          : "filter-pill-count"
                      }
                    >
                      {count}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </div>
        </div>

        <div class="shelf-toolbar-controls">
          {!isWatchlistShelf && !isSharedShelf && !isBuddyShelf ? (
            <Fragment>
              <select
                id="shelf-sort"
                class="shelf-control-select"
                aria-label="Sort books"
                value={sort}
                onChange={(event) => setShelfSort(event.currentTarget.value)}
              >
                {SORT_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <select
                id="shelf-format-filter"
                class="shelf-control-select"
                aria-label="Filter by format"
                value={format}
                onChange={(event) => setShelfFormat(event.currentTarget.value)}
              >
                {FORMAT_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                class={grouped ? "series-view-toggle is-active" : "series-view-toggle"}
                id="group-series-toggle"
                aria-pressed={grouped ? "true" : "false"}
                title="Group books by series in reading order"
                onClick={() => {
                  toggleGroupBySeries();
                }}
              >
                <span class="series-view-toggle-icon" aria-hidden="true">
                  ◫
                </span>
                <span>Group Series</span>
              </button>
            </Fragment>
          ) : null}
          <input
            type="search"
            id="shelf-search"
            class="search-input"
            placeholder={
              isWatchlistShelf
                ? "Filter watched books & monitored series..."
                : isSharedShelf
                  ? "Search shared EPUBs by title, author, series, filename..."
                  : isBuddyShelf
                    ? "Filter household buddy reads..."
                    : "Search title, author, series, notes, tags..."
            }
            value={searchDraft}
            onInput={(event) => handleSearchInput(event.currentTarget.value)}
          />
        </div>
      </div>

      <div
        id="shelf-tag-filters"
        class={
          !isWatchlistShelf && !isSharedShelf && !isBuddyShelf && tags.length
            ? "shelf-tag-filters"
            : "shelf-tag-filters hidden"
        }
      >
        {tags.length ? (
          <Fragment>
            <span class="small muted" style={{ marginRight: "0.2rem" }}>
              Tags:
            </span>
            {tags.map((tag) => (
              <button
                key={tag.tag}
                type="button"
                class={
                  activeTag && activeTag.toLowerCase() === tag.tag.toLowerCase()
                    ? "shelf-tag-pill active"
                    : "shelf-tag-pill"
                }
                data-tag={tag.tag}
                onClick={() => {
                  toggleShelfTag(tag.tag);
                }}
              >
                #{tag.tag} <span class="muted">({tag.count})</span>
              </button>
            ))}
            {activeTag ? (
              <button
                type="button"
                class="link-btn"
                id="clear-shelf-tag-btn"
                onClick={() => setShelfTag("")}
              >
                Clear tag
              </button>
            ) : null}
          </Fragment>
        ) : null}
      </div>

      <div
        id="shelves-list"
        class={
          isWatchlistShelf
            ? "shelves-watchlist-root"
            : isSharedShelf || isBuddyShelf
              ? "shelves-shared-root"
              : showGrouped
                ? "shelves-grouped-root"
                : "shelf-grid"
        }
      >
        {listBody}
      </div>
    </section>
  );
}

export default ShelvesView;
