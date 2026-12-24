/**
 * Book Detail & Bespoke Rating Modal — Option C: "Reading Desk".
 *
 * A Preact + signals port of the legacy modal markup
 * (`app/static/index.html` lines 1078–1253) and behaviour
 * (`app/static/app.js` lines 6367–6964):
 *
 * - atmospheric cover hero with the "Book Finished · Rate & Reflect" eyebrow
 * - shelf / format / would-reread / dates-log pills
 * - contextual progress (currently reading) & DNF strips
 * - collapsible dates + re-read log drawer
 * - half-star overall rating plus 0–5 spice and emotional-damage scales
 * - distraction-free notes journal and inline custom tags
 * - blurb, EPUB word stats (with `refining` retry polling), Kindle highlights
 * - save / delete / local EPUB download + send-to-Kindle footer actions
 *
 * The component is mounted once at the app root. It reads `bookDetailState`
 * and `bookDetailJustFinished`, and returns nothing while the modal is closed,
 * so every fetch/timer is cleaned up with the dialog itself.
 */

import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../../api/client";
import type {
  Book,
  BookFormat,
  BookUpdate,
  Clipping,
  DnfType,
  EpubQualityReport,
  Shelf,
  SourceOption,
  WordStatEntry,
  WordStatsResponse,
} from "../../api/types";
import { SPICE_SHORT_LABELS, TEARS_SHORT_LABELS } from "../../lib/constants";
import { clothThemeFor } from "../../lib/format";
import { cachedCoverUrl, cleanAuthorDisplay } from "../BookCover";
import FormattedBlurb from "../FormattedBlurb";
import SourceLinkButton from "../SourceLinkButton";
import {
  bookDetailJustFinished,
  bookDetailState,
  closeBookDetail,
  readerSettings,
  refreshHeaderStats,
  showToast,
} from "../../state/app";
import {
  offlineCachedBookIds,
  openEpubReader,
  saveBookForOffline,
} from "../../state/reader";
import {
  customTags,
  loadCurrentlyReading,
  loadCustomTags,
  loadShelves,
  removeBookFromState,
  updateBookInState,
} from "../../state/shelves";
import { startBookHangoverSwipe } from "../../state/swipe";

/* ------------------------------------------------------------------ */
/* Constants (kept byte-for-byte in sync with app.js)                   */
/* ------------------------------------------------------------------ */

const STAR_STEPS = [0.5, 1, 1.5, 2, 2.5, 3, 3.5, 4, 4.5, 5] as const;
const SCALE_STEPS = [0, 1, 2, 3, 4, 5] as const;

const SHELF_OPTIONS: ReadonlyArray<{ value: Shelf; label: string }> = [
  { value: "to-read", label: "To Be Read" },
  { value: "currently-reading", label: "Reading" },
  { value: "read", label: "Read" },
  { value: "dnf", label: "DNF" },
  { value: "dismissed", label: "Dismissed" },
];

const FORMAT_OPTIONS: ReadonlyArray<{ value: BookFormat; label: string }> = [
  { value: "", label: "Format" },
  { value: "kindle", label: "Kindle" },
  { value: "physical", label: "Physical" },
  { value: "audiobook", label: "Audiobook" },
  { value: "library", label: "Library" },
];

/** Legacy `#bd-dnf-type-group .chip` values. */
const DNF_TYPE_OPTIONS: ReadonlyArray<{ value: Exclude<DnfType, "">; label: string }> = [
  { value: "soft", label: "Soft DNF · Wrong Mood" },
  { value: "hard", label: "Hard DNF · Never Again" },
];

const DNF_QUICK_REASONS: ReadonlyArray<{ reason: string; label: string }> = [
  { reason: "Slow start", label: "Slow start" },
  { reason: "Wrong mood right now", label: "Wrong mood" },
  { reason: "Annoying characters", label: "Annoying characters" },
  { reason: "Too repetitive", label: "Too repetitive" },
];

/** Legacy quick chips; library tags are appended so the row stays useful. */
const DEFAULT_TAG_SUGGESTIONS = [
  "Comfort Re-read",
  "Book Hangover",
  "Beach Read",
  "Book Club",
] as const;

const MAX_QUICK_TAGS = 8;
const CLIPPINGS_LIMIT = 8;
const WORD_LIST_COLLAPSED_LIMIT = 5;
const WORD_LIST_LIMIT = 18;
const WORD_STATS_POLL_MS = 3000;
const WORD_STATS_MAX_RETRIES = 5;

type WordFilter = "all" | "words" | "names";

/* ------------------------------------------------------------------ */
/* Small helpers                                                        */
/* ------------------------------------------------------------------ */

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function todayISO(): string {
  return new Date().toISOString().slice(0, 10);
}

function numberOrNull(value: number | null | undefined): number | null {
  if (value === null || value === undefined) return null;
  const numeric = Number(value);
  return Number.isFinite(numeric) ? numeric : null;
}

function normalizeShelf(value: string | null | undefined): Shelf {
  return value === "to-read" ||
    value === "currently-reading" ||
    value === "read" ||
    value === "dnf" ||
    value === "dismissed"
    ? value
    : "to-read";
}

function normalizeFormat(value: string | null | undefined): BookFormat {
  return value === "kindle" ||
    value === "physical" ||
    value === "audiobook" ||
    value === "library"
    ? value
    : "";
}

function normalizeDnfType(value: string | null | undefined): DnfType {
  return value === "soft" || value === "hard" ? value : "";
}

function clampPercent(value: number | null | undefined): number {
  const numeric = Number(value || 0);
  if (!Number.isFinite(numeric)) return 0;
  return Math.max(0, Math.min(100, numeric));
}

function isNameCategory(category: string): boolean {
  return category === "character" || category === "place";
}

/** `readout` copy for the spice / tears segmented scales. */
function scaleReadout(value: number | null, labels: readonly string[]): string {
  if (value === null || value === undefined) return "Unrated";
  return labels[value] || `${value} / 5`;
}

/** Default quick tags first, then any library tags not already applied. */
function buildTagSuggestions(
  currentTags: readonly string[],
  libraryTags: readonly string[],
): string[] {
  const taken = new Set(currentTags.map((tag) => String(tag).trim().toLowerCase()));
  const suggestions: string[] = [];

  for (const candidate of [...DEFAULT_TAG_SUGGESTIONS, ...libraryTags]) {
    const cleaned = String(candidate || "")
      .trim()
      .replace(/^#/, "");
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (taken.has(key)) continue;
    if (suggestions.some((tag) => tag.toLowerCase() === key)) continue;
    suggestions.push(cleaned);
    if (suggestions.length >= MAX_QUICK_TAGS) break;
  }

  return suggestions;
}

/* ------------------------------------------------------------------ */
/* Public component                                                     */
/* ------------------------------------------------------------------ */

/**
 * Root-mounted book detail dialog. Renders nothing unless a book has been
 * opened through `openBookDetail()` / the shelves UI.
 */
export function BookDetailModal() {
  const state = bookDetailState.value;
  const justFinished = bookDetailJustFinished.value;

  if (!state.open || !state.book) return null;

  return (
    <BookDetailDialog
      key={state.book.id}
      book={state.book}
      justFinished={justFinished}
      scrollTo={state.scrollTo}
    />
  );
}

export default BookDetailModal;

/* ------------------------------------------------------------------ */
/* Dialog body (fresh local draft per book)                             */
/* ------------------------------------------------------------------ */

interface BookDetailDialogProps {
  book: Book;
  justFinished: boolean;
  scrollTo?: string;
}

function BookDetailDialog({ book, justFinished, scrollTo }: BookDetailDialogProps) {
  /* ----- Ratings, shelf & metadata draft ---------------------------- */
  const [rating, setRating] = useState<number | null>(() => numberOrNull(book.rating));
  const [spiceRating, setSpiceRating] = useState<number | null>(() =>
    numberOrNull(book.spice_rating),
  );
  const [tearsRating, setTearsRating] = useState<number | null>(() =>
    numberOrNull(book.tears_rating),
  );
  const [wouldReread, setWouldReread] = useState<boolean>(() => Boolean(book.would_reread));
  const [dnfType, setDnfType] = useState<DnfType>(() => normalizeDnfType(book.dnf_type));
  const [rereadCount, setRereadCount] = useState<number>(() => Number(book.reread_count || 0));
  const [readDates, setReadDates] = useState<string[]>(() =>
    Array.isArray(book.read_dates) ? [...book.read_dates] : [],
  );
  const [tags, setTags] = useState<string[]>(() =>
    Array.isArray(book.custom_tags) ? [...book.custom_tags] : [],
  );

  const [shelf, setShelf] = useState<Shelf>(() => normalizeShelf(book.shelf));
  const [bookFormat, setBookFormat] = useState<BookFormat>(() =>
    normalizeFormat(book.book_format),
  );
  const [progress, setProgress] = useState<number>(() => clampPercent(book.progress_pct));
  const [dnfReason, setDnfReason] = useState<string>(() => book.dnf_reason || "");
  const [dateStarted, setDateStarted] = useState<string>(() =>
    (book.date_started || "").slice(0, 10),
  );
  const [dateRead, setDateRead] = useState<string>(() => (book.date_read || "").slice(0, 10));
  const [notes, setNotes] = useState<string>(() => book.notes || "");

  const [logOpen, setLogOpen] = useState<boolean>(false);
  /** The pill label is captured once (legacy only rewrites it when opening). */
  const [logLabel] = useState<string>(() =>
    book.date_read ? `${book.date_read.slice(0, 10)} ▾` : "Dates & Log ▾",
  );

  const [tagInput, setTagInput] = useState<string>("");

  /* ----- Blurb hydration -------------------------------------------- */
  const [description, setDescription] = useState<string>(() => (book.description || "").trim());
  const [blurbLoading, setBlurbLoading] = useState<boolean>(false);
  const [blurbNotFound, setBlurbNotFound] = useState<boolean>(false);
  const [blurbOpen, setBlurbOpen] = useState<boolean>(
    () => normalizeShelf(book.shelf) === "to-read",
  );

  /* ----- Async sections --------------------------------------------- */
  const [wordStats, setWordStats] = useState<WordStatsResponse | null>(null);
  const [wordFilter, setWordFilter] = useState<WordFilter>("all");
  const [wordsExpanded, setWordsExpanded] = useState<boolean>(() => scrollTo === "words");
  const [expandedWordGroups, setExpandedWordGroups] = useState<Set<string>>(
    () => new Set(),
  );
  const [wordsError, setWordsError] = useState<string>("");
  const [wordsRefreshing, setWordsRefreshing] = useState<boolean>(false);
  const [epubQuality, setEpubQuality] = useState<EpubQualityReport | null>(null);
  const [qualityLoading, setQualityLoading] = useState<boolean>(false);
  const [qualityRepairing, setQualityRepairing] = useState<boolean>(false);
  const [qualityRepairNote, setQualityRepairNote] = useState<string>("");
  const [qualityError, setQualityError] = useState<string>("");
  const [clippings, setClippings] = useState<Clipping[]>([]);
  const [librarySources, setLibrarySources] = useState<SourceOption[]>([]);
  const [libraryLoading, setLibraryLoading] = useState<boolean>(false);
  const [coverFailed, setCoverFailed] = useState<boolean>(false);
  const [coverLoaded, setCoverLoaded] = useState<boolean>(false);
  const [saving, setSaving] = useState<boolean>(false);
  const [deleting, setDeleting] = useState<boolean>(false);
  const [sendingKindle, setSendingKindle] = useState<boolean>(false);

  const wordsWrapRef = useRef<HTMLDivElement | null>(null);
  const qualityWrapRef = useRef<HTMLDivElement | null>(null);
  const tagInputRef = useRef<HTMLInputElement | null>(null);
  const heroImgRef = useRef<HTMLImageElement | null>(null);
  const wordRetryTimerRef = useRef<number | null>(null);
  const didScrollAfterWordsLoadRef = useRef<boolean>(false);
  const aliveRef = useRef<boolean>(true);

  const coverSrc = cachedCoverUrl(book.cover_url);
  const displayAuthor = cleanAuthorDisplay(book.author);

  /* ----- Mount/unmount: Escape close + timer hygiene ----------------- */
  useEffect(() => {
    aliveRef.current = true;

    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") closeBookDetail();
    };
    document.addEventListener("keydown", onKeyDown);

    return () => {
      aliveRef.current = false;
      document.removeEventListener("keydown", onKeyDown);
      if (wordRetryTimerRef.current !== null) {
        window.clearTimeout(wordRetryTimerRef.current);
        wordRetryTimerRef.current = null;
      }
    };
  }, []);

  /* ----- Blurb: auto-hydrate once on open when missing -------------- */
  const fetchBlurb = async (silent = false): Promise<void> => {
    setBlurbLoading(true);
    setBlurbNotFound(false);
    try {
      const updated = await apiClient.books.enrichOne(book.id);
      if (!aliveRef.current) return;
      updateBookInState(updated);
      const nextDesc = (updated.description || "").trim();
      if (nextDesc) {
        setDescription(nextDesc);
        setBlurbOpen(true);
      } else {
        setBlurbNotFound(true);
        if (!silent) showToast("Couldn't find a blurb for this edition yet.");
      }
    } catch (err) {
      if (!aliveRef.current) return;
      setBlurbNotFound(true);
      if (!silent) showToast(errorMessage(err, "Couldn't fetch a blurb right now."), true);
    } finally {
      if (aliveRef.current) setBlurbLoading(false);
    }
  };

  useEffect(() => {
    const initial = (book.description || "").trim();
    setDescription(initial);
    setBlurbNotFound(false);
    setBlurbOpen(normalizeShelf(book.shelf) === "to-read");
    if (!initial) {
      void fetchBlurb(true);
    }
  }, [book.id]);

  /* ----- Word groups: start collapsed for each newly opened book ----- */
  useEffect(() => {
    setExpandedWordGroups(new Set());
  }, [book.id]);

  /* ----- Word stats: initial fetch + `refining` retry polling -------- */
  useEffect(() => {
    if (!book.has_epub) return;

    let cancelled = false;

    const run = async (attempt: number): Promise<void> => {
      try {
        const data = await apiClient.books.wordStats(book.id);
        if (cancelled || !aliveRef.current) return;

        setWordStats(data);
        setWordsError("");

        if (data?.status === "refining" && attempt < WORD_STATS_MAX_RETRIES) {
          wordRetryTimerRef.current = window.setTimeout(() => {
            void run(attempt + 1);
          }, WORD_STATS_POLL_MS);
        }
      } catch (err) {
        if (cancelled || !aliveRef.current) return;
        setWordsError(
          errorMessage(err, "Could not load word stats — tap Refresh to try again."),
        );
      }
    };

    void run(0);

    return () => {
      cancelled = true;
      if (wordRetryTimerRef.current !== null) {
        window.clearTimeout(wordRetryTimerRef.current);
        wordRetryTimerRef.current = null;
      }
    };
  }, [book.id, book.has_epub]);

  /* ----- EPUB formatting quality check ------------------------------- */
  useEffect(() => {
    if (!book.has_epub) {
      setEpubQuality(null);
      return;
    }
    let cancelled = false;
    setQualityLoading(true);
    setQualityError("");
    setQualityRepairNote("");
    apiClient.books
      .epubQuality(book.id)
      .then((res) => {
        if (cancelled || !aliveRef.current) return;
        setEpubQuality(res.report || null);
      })
      .catch((err) => {
        if (cancelled || !aliveRef.current) return;
        setQualityError(errorMessage(err, "Could not inspect EPUB formatting."));
      })
      .finally(() => {
        if (!cancelled && aliveRef.current) setQualityLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [book.id, book.has_epub]);

  useEffect(() => {
    if (scrollTo !== "formatting" || !book.has_epub) return;
    const timer = window.setTimeout(() => {
      qualityWrapRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 60);
    return () => window.clearTimeout(timer);
  }, [scrollTo, book.has_epub, epubQuality]);

  const hasBorrowBoxConfigured = Boolean(readerSettings.value?.borrowbox_configured);
  const hasIndyreadsEnabled = Boolean(readerSettings.value?.indyreads_enabled);
  const borrowBoxBaseUrl = (readerSettings.value?.borrowbox_url || "").trim().replace(/\/+$/, "");
  const showLocalLibraryStrip = hasBorrowBoxConfigured || hasIndyreadsEnabled;

  /* ----- Local library (BorrowBox / indyreads) live lookup ---------- */
  useEffect(() => {
    if (!showLocalLibraryStrip || !book.title) {
      setLibrarySources([]);
      setLibraryLoading(false);
      return;
    }
    let cancelled = false;
    setLibraryLoading(true);
    setLibrarySources([]);
    apiClient.sources
      .lookup({
        title: book.title || "",
        author: book.author || "",
        isbn: book.isbn || "",
        sources: "borrowbox,indyreads",
      })
      .then((opts) => {
        if (cancelled || !aliveRef.current) return;
        setLibrarySources(Array.isArray(opts) ? opts : []);
      })
      .catch(() => {
        if (!cancelled && aliveRef.current) setLibrarySources([]);
      })
      .finally(() => {
        if (!cancelled && aliveRef.current) setLibraryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [book.id, book.title, book.author, book.isbn, showLocalLibraryStrip]);

  /* ----- Kindle highlights for this book ---------------------------- */
  useEffect(() => {
    let cancelled = false;

    setClippings([]);
    apiClient.books
      .clippings(book.id)
      .then((items) => {
        if (cancelled || !aliveRef.current) return;
        setClippings(Array.isArray(items) ? items.slice(0, CLIPPINGS_LIMIT) : []);
      })
      .catch(() => {
        // Legacy silently ignores highlight failures.
      });

    return () => {
      cancelled = true;
    };
  }, [book.id]);

  /* ----- Optional deep link into the word stats section -------------- */
  useEffect(() => {
    if (scrollTo === "words") {
      setWordsExpanded(true);
    }
  }, [scrollTo]);

  useEffect(() => {
    if (scrollTo !== "words" || !book.has_epub) return;
    didScrollAfterWordsLoadRef.current = false;
    const timer = window.setTimeout(() => {
      wordsWrapRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    }, 60);
    return () => window.clearTimeout(timer);
  }, [scrollTo, book.has_epub]);

  useEffect(() => {
    if (scrollTo !== "words" || !book.has_epub || !wordStats) return;
    if (didScrollAfterWordsLoadRef.current) return;
    didScrollAfterWordsLoadRef.current = true;
    const raf = requestAnimationFrame(() => {
      wordsWrapRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
    });
    return () => cancelAnimationFrame(raf);
  }, [scrollTo, book.has_epub, wordStats]);

  /* ----- Hero cover cached-image completion check -------------------- */
  useEffect(() => {
    setCoverFailed(false);
    setCoverLoaded(false);
  }, [coverSrc]);

  useEffect(() => {
    const img = heroImgRef.current;
    if (!img || !coverSrc || coverFailed || !img.complete) return;
    if (img.naturalWidth <= 1) {
      setCoverFailed(true);
    } else {
      setCoverLoaded(true);
    }
  }, [coverSrc, coverFailed]);

  /* ----- Tag helpers ------------------------------------------------- */
  const addTag = (rawTag: string): void => {
    const cleaned = String(rawTag || "")
      .trim()
      .replace(/^#/, "");
    if (!cleaned) return;
    setTags((current) =>
      current.some((tag) => tag.toLowerCase() === cleaned.toLowerCase())
        ? current
        : [...current, cleaned],
    );
  };

  const handleAddTagClick = (): void => {
    addTag(tagInput);
    setTagInput("");
    tagInputRef.current?.focus();
  };

  const handleTagInputKeyDown = (event: KeyboardEvent): void => {
    if (event.key !== "Enter") return;
    event.preventDefault();
    addTag(tagInput);
    setTagInput("");
  };

  /* ----- Shelf / would-reread / drawer ------------------------------- */
  const handleMarkFinished = (): void => {
    setShelf("read");
    setProgress(100);
    if (!dateRead) setDateRead(todayISO());
    showToast("Marked finished! Add your rating & tap Save.");
  };

  const handleLogReread = (): void => {
    const nextCount = rereadCount + 1;
    const today = todayISO();
    setRereadCount(nextCount);
    setReadDates((dates) => [...dates, today]);
    setDateRead(today);
    setShelf("read");
    showToast(`Logged re-read #${nextCount}!`);
  };

  /* ----- Word stats actions ------------------------------------------ */
  const handleRefreshWordStats = async (): Promise<void> => {
    if (wordsRefreshing) return;
    setWordsRefreshing(true);
    try {
      const data = await apiClient.books.refreshWordStats(book.id);
      if (aliveRef.current) {
        setWordStats(data);
        setWordsError("");
      }
      showToast("Word analysis updated.");
    } catch (err) {
      showToast(errorMessage(err, "Could not refresh word stats."), true);
    } finally {
      if (aliveRef.current) setWordsRefreshing(false);
    }
  };

  const handleRecheckQuality = async (): Promise<void> => {
    if (qualityLoading || !book.has_epub) return;
    setQualityLoading(true);
    setQualityError("");
    try {
      const res = await apiClient.books.epubQuality(book.id, true);
      if (!aliveRef.current) return;
      setEpubQuality(res.report || null);
      if (res.report) {
        updateBookInState({
          ...book,
          epub_quality_status: res.report.status,
          epub_quality_score: res.report.score,
          epub_quality_issues: res.report.issues.slice(0, 4),
          epub_quality_repairable: res.report.repairable,
        });
      }
      showToast("EPUB formatting re-checked.");
    } catch (err) {
      if (!aliveRef.current) return;
      setQualityError(errorMessage(err, "Could not check EPUB formatting."));
      showToast("Could not check EPUB formatting.", true);
    } finally {
      if (aliveRef.current) setQualityLoading(false);
    }
  };

  const handleRepairEpub = async (): Promise<void> => {
    if (qualityRepairing || !book.has_epub) return;
    setQualityRepairing(true);
    setQualityError("");
    try {
      const res = await apiClient.books.repairEpub(book.id);
      if (!aliveRef.current) return;
      if (!res.repaired) {
        showToast(res.reason || "No safely repairable issues found.");
        return;
      }
      if (res.after) setEpubQuality(res.after);
      if (res.book) updateBookInState(res.book);
      const fixBits: string[] = [];
      if (res.merged_paragraphs > 0) {
        fixBits.push(
          `rejoined ${res.merged_paragraphs.toLocaleString()} broken paragraph${res.merged_paragraphs === 1 ? "" : "s"}`,
        );
      }
      if (res.rejoined_hyphens > 0) {
        fixBits.push(`fixed ${res.rejoined_hyphens.toLocaleString()} split hyphens`);
      }
      if (res.removed_page_numbers > 0) {
        fixBits.push(`removed ${res.removed_page_numbers.toLocaleString()} stray page numbers`);
      }
      if (res.collapsed_double_spaces > 0) {
        fixBits.push("cleaned PDF spacing");
      }
      const note = fixBits.length
        ? `Formatting cleaned up (${fixBits.join(", ")}).`
        : "Formatting cleaned up.";
      setQualityRepairNote(note);
      showToast(note);
      void loadShelves();
    } catch (err) {
      if (!aliveRef.current) return;
      setQualityError(errorMessage(err, "Could not repair EPUB formatting."));
      showToast("Could not repair EPUB formatting.", true);
    } finally {
      if (aliveRef.current) setQualityRepairing(false);
    }
  };

  /* ----- Persistence -------------------------------------------------- */
  const handleSave = async (): Promise<void> => {
    if (saving) return;
    setSaving(true);

    const payload: BookUpdate = {
      shelf,
      book_format: bookFormat,
      progress_pct: progress,
      date_started: dateStarted,
      date_read: dateRead,
      rating: rating === null ? 0 : rating,
      spice_rating: spiceRating === null ? -1 : spiceRating,
      tears_rating: tearsRating === null ? -1 : tearsRating,
      would_reread: Boolean(wouldReread),
      reread_count: rereadCount,
      read_dates: readDates,
      dnf_type: dnfType,
      dnf_reason: dnfReason.trim(),
      custom_tags: tags,
      notes: notes.trim(),
    };

    try {
      const updated = await apiClient.books.update(book.id, payload);
      updateBookInState(updated);
      closeBookDetail();
      showToast("Saved!");
      void loadShelves();
      void refreshHeaderStats();
      void loadCustomTags();
      void loadCurrentlyReading();
    } catch (err) {
      showToast(errorMessage(err), true);
      if (aliveRef.current) setSaving(false);
    }
  };

  const handleDelete = async (): Promise<void> => {
    if (deleting) return;
    const confirmed =
      typeof window === "undefined" ||
      window.confirm(`Remove "${book.title || "this book"}" from your library? This can't be undone.`);
    if (!confirmed) return;

    setDeleting(true);
    try {
      await apiClient.books.remove(book.id);
      removeBookFromState(book.id);
      closeBookDetail();
      showToast("Removed from library.");
      void refreshHeaderStats();
      void loadCustomTags();
      void loadCurrentlyReading();
    } catch (err) {
      showToast(errorMessage(err, "Couldn't remove that book."), true);
      if (aliveRef.current) setDeleting(false);
    }
  };

  const handleSwipeSimilar = (): void => {
    closeBookDetail();
    startBookHangoverSwipe({
      id: book.id,
      title: book.title || "Untitled",
      author: book.author || "",
    });
  };

  const handleSendToKindle = async (): Promise<void> => {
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
      const result = await apiClient.kindle.sendUpload(file, book.title || "", book.author || "");
      showToast(result.message || "EPUB sent to Kindle!");
    } catch (err) {
      showToast(errorMessage(err, "Could not send this EPUB to Kindle."), true);
    } finally {
      if (aliveRef.current) setSendingKindle(false);
    }
  };

  /* ----- Derived copy ------------------------------------------------- */
  const eyebrow = justFinished ? "Book Finished · Rate & Reflect" : "Reading Desk";

  const subBits = [
    book.series_name
      ? `${book.series_name}${book.series_position ? ` #${book.series_position}` : ""}`
      : "",
    book.page_count ? `${book.page_count.toLocaleString()} pp` : "",
    book.published_year ? String(book.published_year) : "",
  ].filter(Boolean);

  const hasCover = Boolean(coverSrc) && !coverFailed;
  const coverIsLoading = hasCover && !coverLoaded;

  const hasRating = rating !== null && rating > 0;
  const spiceIsSet = spiceRating !== null && spiceRating !== undefined;
  const tearsIsSet = tearsRating !== null && tearsRating !== undefined;

  const rereadLabel =
    rereadCount > 0
      ? `Read ${rereadCount + 1}×${
          readDates.length ? ` · ${readDates.slice(-2).join(", ")}` : ""
        }`
      : "First read";

  const tagSuggestions = buildTagSuggestions(tags, customTags.value);

  const stats = wordStats?.stats ?? null;
  const statWords = stats && Array.isArray(stats.words) ? stats.words : [];
  const hasNameWords = statWords.some((word) => isNameCategory(word.category));
  const hasOtherWords = statWords.some((word) => !isNameCategory(word.category));
  const filtersVisible =
    Boolean(stats) && statWords.length > 0 && hasNameWords && hasOtherWords;
  const effectiveFilter: WordFilter = filtersVisible ? wordFilter : "all";
  const filteredWords = statWords.filter((word) => {
    if (effectiveFilter === "names") return isNameCategory(word.category);
    if (effectiveFilter === "words") return !isNameCategory(word.category);
    return true;
  });
  const cappedWords = filteredWords.slice(0, WORD_LIST_LIMIT);
  const visibleWords = wordsExpanded
    ? cappedWords
    : cappedWords.slice(0, WORD_LIST_COLLAPSED_LIMIT);
  const hasMoreWords = cappedWords.length > WORD_LIST_COLLAPSED_LIMIT;
  const maxWordCount = Math.max(1, ...filteredWords.map((word) => Number(word.count || 0)));

  /**
   * Groups are keyed by their position in the full (unfiltered) stats list so
   * expansion survives the All / Words / Characters filter tabs.
   */
  const wordGroupKey = (word: WordStatEntry): string =>
    `${word.label}::${statWords.indexOf(word)}`;
  const expandableWords = visibleWords.filter(
    (word) => Array.isArray(word.members) && word.members.length > 1,
  );
  const allWordGroupsExpanded =
    expandableWords.length > 0 &&
    expandableWords.every((word) => expandedWordGroups.has(wordGroupKey(word)));

  const toggleWordGroup = (key: string): void => {
    setExpandedWordGroups((open) => {
      const next = new Set(open);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  };
  const toggleAllWordGroups = (): void => {
    setExpandedWordGroups(
      allWordGroupsExpanded ? new Set() : new Set(expandableWords.map(wordGroupKey)),
    );
  };

  const totalWords = Number(stats?.total_words || 0);
  const metaParts: string[] = [];
  if (totalWords > 0) metaParts.push(`${totalWords.toLocaleString()} words`);
  if (wordStats?.status === "refining") {
    metaParts.push("Grouping similar words with AI…");
  } else if (stats?.llm_refined) {
    metaParts.push("Grouped with AI");
  }

  const wordsVisible = Boolean(book.has_epub) && wordStats?.has_epub !== false;
  let wordsMeta = "Loading word breakdown…";
  if (!wordStats) {
    wordsMeta = wordsError || "Loading word breakdown…";
  } else if (!stats || !Array.isArray(stats.words) || !stats.words.length) {
    wordsMeta = "No word stats yet — tap Refresh to analyze this EPUB.";
  } else {
    wordsMeta = metaParts.join(" · ");
  }

  const wordsSummaryVisible =
    Boolean(stats?.summary) && Boolean(stats?.words?.length) && wordsVisible;

  const clippingsVisible = clippings.length > 0;

  return (
    <div
      id="book-detail-modal"
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="bd-title"
    >
      <div
        id="close-book-detail-backdrop"
        class="modal-backdrop"
        onClick={() => closeBookDetail()}
      />

      <div class="modal-card book-detail-card oc-modal">
        <button
          type="button"
          class="icon-btn oc-close-btn"
          id="close-book-detail-btn"
          aria-label="Close"
          onClick={() => closeBookDetail()}
        >
          ×
        </button>

        {/* Centered Atmospheric Cover Hero */}
        <div class="oc-hero" style={{ position: "relative", overflow: "hidden" }}>
          {hasCover ? (
            <>
              <div
                aria-hidden="true"
                class="oc-hero-backdrop"
                style={{
                  backgroundImage: `url(${JSON.stringify(coverSrc)})`,
                }}
              />
              <div aria-hidden="true" class="oc-hero-veil" />
            </>
          ) : null}
          <div class="oc-hero-content">
            <div class="oc-eyebrow" id="bd-eyebrow">
              {eyebrow}
            </div>
            {justFinished ? (
              <div
                class="small"
                id="bd-just-finished"
                style={{
                  marginTop: "-0.4rem",
                  marginBottom: "0.6rem",
                  color: "var(--euc)",
                }}
              >
                ✓ Just finished! Add your rating &amp; notes.
              </div>
            ) : null}
            <div
              class={coverIsLoading ? "oc-cover-wrap book-cover-loading" : "oc-cover-wrap"}
              id="bd-cover-wrap"
              style={{ position: "relative" }}
            >
              {hasCover ? (
                <>
                  {coverIsLoading ? (
                    <div class="book-cover-shimmer" aria-hidden="true" />
                  ) : null}
                  <img
                    ref={heroImgRef}
                    class={coverLoaded ? "book-cover-img is-loaded" : "book-cover-img"}
                    src={coverSrc}
                    alt={book.title}
                    onError={() => setCoverFailed(true)}
                    onLoad={(event) => {
                      if (event.currentTarget.naturalWidth <= 1) {
                        setCoverFailed(true);
                      } else {
                        setCoverLoaded(true);
                      }
                    }}
                  />
                </>
              ) : (
                <div
                  class={`dj-cloth ${clothThemeFor(book.title)}`}
                  style={{ padding: "0.45rem 0.35rem", gap: "0.2rem" }}
                >
                  <span class="dj-cloth-mark" style={{ fontSize: "0.72rem" }}>
                    ❧
                  </span>
                  <span
                    class="dj-cloth-title"
                    style={{ fontSize: "0.62rem", lineHeight: 1.18 }}
                  >
                    {book.title || "Untitled"}
                  </span>
                  <span
                    class="dj-cloth-author"
                    style={{ fontSize: "0.4rem", letterSpacing: "0.08em" }}
                  >
                    {displayAuthor || "Unknown author"}
                  </span>
                </div>
              )}
            </div>
            <h3 id="bd-title" class="oc-title">
              {book.title || "Untitled"}
            </h3>
            <div id="bd-author" class="oc-author">
              {displayAuthor || "Unknown author"}
            </div>
            {subBits.length ? (
              <div id="bd-submeta" class="oc-submeta">
                {subBits.join(" · ")}
              </div>
            ) : (
              <div id="bd-submeta" class="oc-submeta hidden" />
            )}

            {/* Inline Interactive Pills */}
            <div class="oc-inline-pills">
              <select
                id="bd-shelf"
                class="oc-pill-select"
                aria-label="Shelf"
                value={shelf}
                onChange={(event) => setShelf(event.currentTarget.value as Shelf)}
              >
                {SHELF_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <select
                id="bd-format"
                class="oc-pill-select"
                aria-label="Format"
                value={bookFormat}
                onChange={(event) => setBookFormat(event.currentTarget.value as BookFormat)}
              >
                {FORMAT_OPTIONS.map((option) => (
                  <option key={option.value || "none"} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <button
                type="button"
                class={wouldReread ? "oc-pill-btn active" : "oc-pill-btn"}
                id="bd-would-reread-btn"
                aria-pressed={wouldReread ? "true" : "false"}
                onClick={() => setWouldReread((value) => !value)}
              >
                ♥ Re-read
              </button>
              <button
                type="button"
                class={logOpen ? "oc-pill-btn active" : "oc-pill-btn"}
                id="bd-toggle-log-btn"
                aria-expanded={logOpen ? "true" : "false"}
                onClick={() => setLogOpen((open) => !open)}
              >
                {logLabel}
              </button>
            </div>
          </div>
        </div>

        <div class="oc-body">
          {/* Contextual Progress Strip (Currently Reading) */}
          <div
            id="bd-progress-row"
            class={shelf === "currently-reading" ? "oc-context-strip" : "oc-context-strip hidden"}
          >
            <div class="row-between">
              <span class="oc-scale-name">Reading Progress</span>
              <span class="small mono" id="bd-progress-val">
                {progress}%
              </span>
            </div>
            <div class="oc-progress-line">
              <input
                type="range"
                id="bd-progress"
                min={0}
                max={100}
                step={5}
                value={progress}
                onInput={(event) =>
                  setProgress(Number(event.currentTarget.value) || 0)
                }
              />
              <button
                type="button"
                class="btn btn-primary btn-sm"
                id="bd-mark-finished-btn"
                onClick={handleMarkFinished}
              >
                ✓ Finished!
              </button>
            </div>
            {book.page_count ? (
              <div class="small muted" style={{ marginTop: "0.35rem" }}>
                {Math.round((progress / 100) * book.page_count).toLocaleString()} of{" "}
                {book.page_count.toLocaleString()} pages
              </div>
            ) : null}
          </div>

          {/* Contextual DNF Strip */}
          <div
            id="bd-dnf-row"
            class={shelf === "dnf" ? "oc-context-strip" : "oc-context-strip hidden"}
          >
            <div class="oc-scale-name" style={{ marginBottom: "0.4rem" }}>
              DNF Details
            </div>
            <div class="bd-pill-group" id="bd-dnf-type-group">
              {DNF_TYPE_OPTIONS.map((option) => (
                <button
                  key={option.value}
                  type="button"
                  class={dnfType === option.value ? "chip selected" : "chip"}
                  data-dnf-type={option.value}
                  onClick={() =>
                    setDnfType((current) => (current === option.value ? "" : option.value))
                  }
                >
                  {option.label}
                </button>
              ))}
            </div>
            <input
              type="text"
              id="bd-dnf-reason"
              style={{ marginTop: "0.55rem" }}
              placeholder="Why did you drop it? (optional)"
              value={dnfReason}
              onInput={(event) => setDnfReason(event.currentTarget.value)}
            />
            <div class="bd-quick-chips" id="bd-dnf-quick-reasons">
              {DNF_QUICK_REASONS.map((item) => (
                <button
                  key={item.reason}
                  type="button"
                  class="mini-pill bd-dnf-chip"
                  data-reason={item.reason}
                  onClick={() =>
                    setDnfReason((current) =>
                      current.trim() ? `${current.trim()}; ${item.reason}` : item.reason,
                    )
                  }
                >
                  {item.label}
                </button>
              ))}
            </div>
          </div>

          {/* Collapsible Dates & Re-read Log Drawer */}
          <div id="bd-log-drawer" class={logOpen ? "oc-log-drawer" : "oc-log-drawer hidden"}>
            <div class="two-col">
              <label class="field-group">
                <span class="oc-scale-name">Date Started</span>
                <input
                  type="date"
                  id="bd-date-started"
                  value={dateStarted}
                  onInput={(event) => setDateStarted(event.currentTarget.value)}
                />
              </label>
              <label class="field-group">
                <span class="oc-scale-name">Date Finished</span>
                <input
                  type="date"
                  id="bd-date-read"
                  value={dateRead}
                  onInput={(event) => setDateRead(event.currentTarget.value)}
                />
              </label>
            </div>
            <div class="row-between" style={{ marginTop: "0.65rem" }}>
              <span class="small muted" id="bd-reread-label">
                {rereadLabel}
              </span>
              <button
                type="button"
                class="btn btn-ghost btn-sm"
                id="bd-log-reread-btn"
                onClick={handleLogReread}
              >
                + Log Re-read
              </button>
            </div>
          </div>

          {/* 3 Minimalist Segmented Scales */}
          <div class="oc-scales">
            <div class="oc-scale-block">
              <div class="oc-scale-head">
                <span class="oc-scale-name">Overall Rating</span>
                <div class="oc-scale-right">
                  <span class="oc-scale-val oc-val-gold" id="bd-star-readout">
                    {hasRating ? `${rating} ★` : "Unrated"}
                  </span>
                  <button
                    type="button"
                    class={hasRating ? "oc-clear-link" : "oc-clear-link hidden"}
                    id="bd-star-clear"
                    onClick={() => setRating(null)}
                  >
                    Clear
                  </button>
                </div>
              </div>
              <div
                class="oc-track oc-track-10"
                id="bd-star-track"
                role="group"
                aria-label="Star rating"
              >
                {STAR_STEPS.map((value) => (
                  <button
                    key={value}
                    type="button"
                    class={`oc-seg ${hasRating && value <= rating! ? "on-gold" : ""}`}
                    data-val={value}
                    title={`${value} ★`}
                    aria-label={`Rate ${value} stars`}
                    onClick={() =>
                      setRating((current) => (current === value ? null : value))
                    }
                  />
                ))}
              </div>
              <div class="oc-ticks">
                <span>0.5</span>
                <span>2.5</span>
                <span>5.0 ★</span>
              </div>
            </div>

            <div class="oc-scale-block">
              <div class="oc-scale-head">
                <span class="oc-scale-name">Spice Level</span>
                <div class="oc-scale-right">
                  <span class="oc-scale-val oc-val-spice" id="bd-spice-readout">
                    {scaleReadout(spiceRating, SPICE_SHORT_LABELS)}
                  </span>
                  <button
                    type="button"
                    class={spiceIsSet ? "oc-clear-link" : "oc-clear-link hidden"}
                    id="bd-spice-clear"
                    onClick={() => setSpiceRating(null)}
                  >
                    Clear
                  </button>
                </div>
              </div>
              <div
                class="oc-track oc-track-6"
                id="bd-spice-track"
                role="group"
                aria-label="Spice rating"
              >
                {SCALE_STEPS.map((value) => (
                  <button
                    key={value}
                    type="button"
                    class={`oc-seg ${spiceIsSet && value <= spiceRating! ? "on-spice" : ""}`}
                    data-val={value}
                    title={SPICE_SHORT_LABELS[value]}
                    aria-label={SPICE_SHORT_LABELS[value]}
                    onClick={() =>
                      setSpiceRating((current) => (current === value ? null : value))
                    }
                  />
                ))}
              </div>
              <div class="oc-ticks">
                <span>Closed door</span>
                <span>Steamy</span>
                <span>Scorching 🌶️</span>
              </div>
            </div>

            <div class="oc-scale-block">
              <div class="oc-scale-head">
                <span class="oc-scale-name">Emotional Damage</span>
                <div class="oc-scale-right">
                  <span class="oc-scale-val oc-val-tears" id="bd-tears-readout">
                    {scaleReadout(tearsRating, TEARS_SHORT_LABELS)}
                  </span>
                  <button
                    type="button"
                    class={tearsIsSet ? "oc-clear-link" : "oc-clear-link hidden"}
                    id="bd-tears-clear"
                    onClick={() => setTearsRating(null)}
                  >
                    Clear
                  </button>
                </div>
              </div>
              <div
                class="oc-track oc-track-6"
                id="bd-tears-track"
                role="group"
                aria-label="Emotional damage rating"
              >
                {SCALE_STEPS.map((value) => (
                  <button
                    key={value}
                    type="button"
                    class={`oc-seg ${tearsIsSet && value <= tearsRating! ? "on-tears" : ""}`}
                    data-val={value}
                    title={TEARS_SHORT_LABELS[value]}
                    aria-label={TEARS_SHORT_LABELS[value]}
                    onClick={() =>
                      setTearsRating((current) => (current === value ? null : value))
                    }
                  />
                ))}
              </div>
              <div class="oc-ticks">
                <span>Dry eyes</span>
                <span>Cried</span>
                <span>Destroyed 💧</span>
              </div>
            </div>
          </div>

          {/* Distraction-Free Personal Notes Journal */}
          <div class="oc-journal">
            <label class="oc-scale-name" for="bd-notes">
              Notes &amp; Favorite Lines
            </label>
            <textarea
              id="bd-notes"
              rows={4}
              placeholder="Jot down your thoughts, favorite quotes, who recommended it, or what gave you a book hangover..."
              value={notes}
              onInput={(event) => setNotes(event.currentTarget.value)}
            />
          </div>

          {/* Inline Custom Tags */}
          <div class="oc-tags-section">
            <div id="bd-tags-list" class="pill-list">
              {tags.map((tag, index) => (
                <span class="bd-tag-chip" key={`${tag}-${index}`}>
                  #{tag}{" "}
                  <button
                    type="button"
                    data-remove-tag={index}
                    aria-label={`Remove ${tag}`}
                    onClick={() =>
                      setTags((current) => current.filter((_, idx) => idx !== index))
                    }
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
            <div class="oc-tag-add-row">
              <input
                ref={tagInputRef}
                type="text"
                id="bd-tag-input"
                class="oc-tag-input"
                placeholder="+ Add tag (Comfort Re-read, Book Hangover…)"
                enterkeyhint="done"
                value={tagInput}
                onInput={(event) => setTagInput(event.currentTarget.value)}
                onKeyDown={handleTagInputKeyDown}
              />
              <button
                type="button"
                class="link-btn"
                id="bd-add-tag-btn"
                onClick={handleAddTagClick}
              >
                Add
              </button>
            </div>
            <div class="bd-quick-chips" id="bd-tag-suggestions">
              {tagSuggestions.map((tag) => (
                <button
                  key={tag}
                  type="button"
                  class="mini-pill bd-tag-suggest"
                  data-tag={tag}
                  onClick={() => addTag(tag)}
                >
                  + {tag}
                </button>
              ))}
            </div>
          </div>

          {/* Collapsible Blurb (auto-opened for TBR books; fetches on demand if missing) */}
          <details
            id="bd-blurb-wrap"
            class="shelf-blurb"
            open={blurbOpen}
            onToggle={(event) => setBlurbOpen(event.currentTarget.open)}
            style={{ marginTop: "0.75rem" }}
          >
            <summary>
              {blurbLoading ? "Book Blurb · Loading…" : "Book Blurb"}
            </summary>
            {description ? (
              <p id="bd-blurb-text">
                <FormattedBlurb text={description} />
              </p>
            ) : blurbLoading ? (
              <p id="bd-blurb-text" class="small muted">
                Looking up the jacket blurb…
              </p>
            ) : (
              <div class="bd-blurb-empty">
                <span class="small muted">
                  {blurbNotFound
                    ? "No jacket blurb found for this edition yet."
                    : "No blurb saved yet."}
                </span>
                <button
                  type="button"
                  class="link-btn small"
                  id="bd-fetch-blurb-btn"
                  disabled={blurbLoading}
                  onClick={() => void fetchBlurb(false)}
                >
                  {blurbNotFound ? "↻ Try again" : "✦ Fetch blurb"}
                </button>
              </div>
            )}
          </details>

          {/* EPUB Formatting Quality */}
          {book.has_epub ? (
            <div ref={qualityWrapRef} id="bd-quality-wrap" class="bd-quality-wrap">
              <div class="row-between" style={{ marginBottom: "0.35rem" }}>
                <span class="oc-scale-name">EPUB Formatting</span>
                <button
                  type="button"
                  class="link-btn small"
                  id="bd-quality-recheck-btn"
                  disabled={qualityLoading || qualityRepairing}
                  onClick={() => void handleRecheckQuality()}
                >
                  {qualityLoading ? "Checking…" : "↻ Re-check"}
                </button>
              </div>
              {qualityError ? (
                <p class="small muted">{qualityError}</p>
              ) : !epubQuality ? (
                <p class="small muted">Inspecting paragraph structure &amp; text formatting…</p>
              ) : (
                <div class={`bd-quality-card is-${epubQuality.status}`}>
                  <div class="bd-quality-head">
                    <span class={`bd-quality-pill is-${epubQuality.status}`}>
                      {epubQuality.status === "ok"
                        ? "✓ Clean formatting"
                        : epubQuality.status === "warning"
                          ? "⚠ Minor formatting issues"
                          : "⚠ Formatting issues detected"}
                    </span>
                    <span class="bd-quality-meta">
                      Score {epubQuality.score}/100
                      {epubQuality.total_words > 0
                        ? ` · ${epubQuality.total_words.toLocaleString()} words`
                        : ""}
                    </span>
                  </div>

                  {epubQuality.issues.length > 0 ? (
                    <ul class="bd-quality-issues">
                      {epubQuality.issues.map((issue, idx) => (
                        <li key={idx}>{issue}</li>
                      ))}
                    </ul>
                  ) : (
                    <p class="small muted" style={{ margin: "0.3rem 0 0" }}>
                      Paragraph flow, punctuation boundaries, and text encoding look clean.
                    </p>
                  )}

                  {epubQuality.samples.length > 0 ? (
                    <details class="bd-quality-samples">
                      <summary>Preview detected breaks ({epubQuality.samples.length})</summary>
                      <div class="bd-quality-sample-list">
                        {epubQuality.samples.map((sample, idx) => (
                          <div class="bd-quality-sample" key={idx}>
                            <span class="bd-quality-sample-part">…{sample.before}</span>
                            <span class="bd-quality-sample-break" aria-label="broken paragraph">
                              ↵
                            </span>
                            <span class="bd-quality-sample-part">{sample.after}…</span>
                          </div>
                        ))}
                      </div>
                    </details>
                  ) : null}

                  {qualityRepairNote ? (
                    <p class="bd-quality-repaired-note">✓ {qualityRepairNote}</p>
                  ) : null}

                  {epubQuality.status !== "ok" && epubQuality.repairable ? (
                    <div class="bd-quality-actions">
                      <button
                        type="button"
                        class="btn btn-accent btn-sm"
                        id="bd-quality-repair-btn"
                        disabled={qualityRepairing || qualityLoading}
                        onClick={() => void handleRepairEpub()}
                      >
                        {qualityRepairing ? "Cleaning up…" : "✦ Clean Up Formatting"}
                      </button>
                      <span class="small muted">
                        Rejoins broken mid-sentence paragraphs in place (or use ⋯ → Replace EPUB on the shelf to grab a cleaner copy).
                      </span>
                    </div>
                  ) : epubQuality.status !== "ok" ? (
                    <p class="small muted" style={{ margin: "0.4rem 0 0" }}>
                      Use <strong>⋯ → Replace EPUB</strong> on the shelf card to try another edition.
                    </p>
                  ) : null}
                </div>
              )}
            </div>
          ) : null}

          {/* EPUB Word Stats */}
          <div
            ref={wordsWrapRef}
            id="bd-words-wrap"
            class={wordsVisible ? "bd-words-wrap" : "bd-words-wrap hidden"}
          >
            <div class="row-between" style={{ marginBottom: "0.35rem" }}>
              <span class="oc-scale-name">Most Mentioned Words</span>
              <div class="bd-words-actions">
                {expandableWords.length > 0 ? (
                  <button
                    type="button"
                    class="link-btn small"
                    id="bd-words-expand-all"
                    onClick={toggleAllWordGroups}
                  >
                    {allWordGroupsExpanded ? "Collapse all" : "Expand all"}
                  </button>
                ) : null}
                <button
                  type="button"
                  class="link-btn small"
                  id="bd-words-refresh-btn"
                  disabled={wordsRefreshing}
                  onClick={() => void handleRefreshWordStats()}
                >
                  {wordsRefreshing ? "Analyzing…" : "↻ Refresh"}
                </button>
              </div>
            </div>
            <div id="bd-words-meta" class="small muted">
              {wordsMeta}
            </div>
            <p
              id="bd-words-summary"
              class={wordsSummaryVisible ? "bd-words-summary" : "bd-words-summary hidden"}
            >
              {wordsSummaryVisible ? stats?.summary : ""}
            </p>
            <div
              id="bd-words-filters"
              class={filtersVisible ? "bd-words-filters" : "bd-words-filters hidden"}
              role="tablist"
              aria-label="Word filter"
            >
              <button
                type="button"
                class={effectiveFilter === "all" ? "mini-pill active" : "mini-pill"}
                data-word-filter="all"
                onClick={() => setWordFilter("all")}
              >
                All
              </button>
              <button
                type="button"
                class={effectiveFilter === "words" ? "mini-pill active" : "mini-pill"}
                data-word-filter="words"
                onClick={() => setWordFilter("words")}
              >
                Words &amp; Motifs
              </button>
              <button
                type="button"
                class={effectiveFilter === "names" ? "mini-pill active" : "mini-pill"}
                data-word-filter="names"
                onClick={() => setWordFilter("names")}
              >
                Characters &amp; Places
              </button>
            </div>
            <div id="bd-words-list" class="bd-words-list">
              {stats && statWords.length > 0
                ? visibleWords.map((word, index) => {
                    const count = Number(word.count || 0);
                    const pct = Math.max(6, Math.round((count / maxWordCount) * 100));
                    const members = Array.isArray(word.members) ? word.members : [];
                    const memberCounts =
                      word.member_counts && typeof word.member_counts === "object"
                        ? word.member_counts
                        : {};
                    const groupKey = wordGroupKey(word);
                    const isOpen = expandedWordGroups.has(groupKey);
                    const canExpand = members.length > 1;
                    const showCategory =
                      word.category === "character" ||
                      word.category === "place" ||
                      word.category === "motif";

                    return (
                      <div
                        class={isOpen ? "bd-word-row is-open" : "bd-word-row"}
                        key={groupKey}
                      >
                        <div class="bd-word-bar" style={{ width: `${pct}%` }} />
                        <div class="bd-word-top">
                          <div class="bd-word-main">
                            <span class="bd-word-label">{word.label}</span>
                            {showCategory ? (
                              <span class="bd-word-cat">{word.category}</span>
                            ) : null}
                            {canExpand ? (
                              <button
                                type="button"
                                class="bd-word-expander"
                                aria-expanded={isOpen ? "true" : "false"}
                                aria-controls={`bd-word-chips-${index}`}
                                onClick={() => toggleWordGroup(groupKey)}
                              >
                                {members.length} words
                                <span class="bd-word-chevron" aria-hidden="true">
                                  ⌄
                                </span>
                              </button>
                            ) : null}
                          </div>
                          <span class="bd-word-count">{count.toLocaleString()}</span>
                        </div>
                        {canExpand && isOpen ? (
                          <div class="bd-word-chips" id={`bd-word-chips-${index}`}>
                            {members.map((member) => {
                              const memberCount = Number(memberCounts[member] ?? 0);
                              return (
                                <span class="bd-word-chip" key={member}>
                                  <span class="bd-word-chip-word">{member}</span>
                                  {memberCount > 0 ? (
                                    <span class="bd-word-chip-count">{memberCount}</span>
                                  ) : null}
                                </span>
                              );
                            })}
                          </div>
                        ) : null}
                      </div>
                    );
                  })
                : null}
            </div>
            {stats && hasMoreWords ? (
              <button
                type="button"
                class="link-btn small bd-words-toggle-btn"
                id="bd-words-toggle-btn"
                aria-expanded={wordsExpanded ? "true" : "false"}
                onClick={() => setWordsExpanded((open) => !open)}
              >
                {wordsExpanded
                  ? "Show fewer words"
                  : `Show all ${cappedWords.length} words`}
              </button>
            ) : null}
          </div>

          {/* Kindle Highlights */}
          <div
            id="bd-clippings-wrap"
            class={clippingsVisible ? "bd-clippings-wrap" : "bd-clippings-wrap hidden"}
          >
            <div class="oc-scale-name" style={{ marginBottom: "0.45rem" }}>
              Your Highlights
            </div>
            <div id="bd-clippings-list" class="bd-clippings-list">
              {clippings.map((clipping) => (
                <blockquote class="bd-clipping-item" key={clipping.id}>
                  {`\u201C${clipping.quote}\u201D`}
                </blockquote>
              ))}
            </div>
          </div>

          {/* Local Library (BorrowBox & indyreads) */}
          {showLocalLibraryStrip ? (
            <div class="bd-library-wrap" id="bd-local-library-wrap">
              <div class="bd-library-head">
                <span class="oc-scale-name">Local Library</span>
              </div>
              {libraryLoading ? (
                <p class="bd-library-note">Checking local library availability…</p>
              ) : (
                <>
                  <div class="source-actions">
                    {librarySources.map((source) => (
                      <SourceLinkButton
                        key={`${source.source_id}:${source.file_id}:${source.url}`}
                        source={source}
                      />
                    ))}
                    {hasBorrowBoxConfigured &&
                    !librarySources.some((s) => s.source_id === "borrowbox") &&
                    borrowBoxBaseUrl ? (
                      <a
                        class="btn btn-secondary btn-sm source-link-library"
                        href={`${borrowBoxBaseUrl}/search?q=${encodeURIComponent(
                          `${book.title || ""} ${book.author || ""}`.trim(),
                        )}`}
                        target="_blank"
                        rel="noopener noreferrer"
                      >
                        Search BorrowBox ↗
                      </a>
                    ) : null}
                  </div>
                  {hasBorrowBoxConfigured &&
                  !librarySources.some((s) => s.source_id === "borrowbox") ? (
                    <p class="bd-library-note">
                      Not matched in your BorrowBox catalog — you can still search manually above.
                    </p>
                  ) : null}
                </>
              )}
            </div>
          ) : null}

          {/* Local EPUB utilities + destructive action */}
          <div class="row-between oc-utility-row">
            <div class="oc-utility-links">
              {book.has_epub ? (
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  id="bd-read-epub-btn"
                  onClick={() => {
                    closeBookDetail();
                    openEpubReader(book);
                  }}
                >
                  📖 Read Now
                  {offlineCachedBookIds.value.has(book.id) ? " (Offline)" : ""}
                </button>
              ) : null}
              {book.has_epub && !offlineCachedBookIds.value.has(book.id) ? (
                <button
                  type="button"
                  class="link-btn"
                  id="bd-save-offline-btn"
                  onClick={() => void saveBookForOffline(book)}
                >
                  ↓ Save Offline
                </button>
              ) : null}
              {book.has_epub ? (
                <a
                  class="link-btn"
                  id="bd-download-epub"
                  href={`/api/books/${book.id}/epub`}
                  download={book.epub_filename || ""}
                >
                  ↓ Download EPUB
                </a>
              ) : null}
              {book.has_epub ? (
                <button
                  type="button"
                  class="link-btn"
                  id="bd-send-kindle-btn"
                  disabled={sendingKindle}
                  onClick={() => void handleSendToKindle()}
                >
                  {sendingKindle ? "Sending…" : "Send to Kindle →"}
                </button>
              ) : null}
            </div>
            <button
              type="button"
              class="link-btn oc-delete-link"
              id="bd-delete-btn"
              disabled={deleting}
              onClick={() => void handleDelete()}
            >
              {deleting ? "Removing…" : "Delete book"}
            </button>
          </div>
        </div>

        <div class="oc-footer oc-footer-sticky">
          <div class="oc-footer-left">
            <button
              type="button"
              class="link-btn"
              id="bd-cancel-btn"
              onClick={() => closeBookDetail()}
            >
              Cancel
            </button>
            {book.id ? (
              <button
                type="button"
                class="btn btn-secondary btn-sm bd-hangover-btn"
                id="bd-swipe-similar-btn"
                title={
                  book.shelf === "read"
                    ? "Find books to cure your hangover from this one"
                    : "Swipe books with a similar vibe"
                }
                onClick={handleSwipeSimilar}
              >
                {book.shelf === "read" ? "✦ Cure Book Hangover" : "✦ Swipe Similar"}
              </button>
            ) : null}
          </div>
          <button
            type="button"
            class="btn btn-primary"
            id="bd-save-btn"
            disabled={saving}
            onClick={() => void handleSave()}
          >
            {saving ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
    </div>
  );
}
