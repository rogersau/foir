/**
 * Taste Profile tab — "Chapter IV · Ex Libris".
 *
 * A Preact + signals port of the `#tab-profile` markup in
 * `app/static/index.html` (lines 637–755) and the behaviour in
 * `app/static/app.js`:
 *
 * - `renderProfileWarningChips` (917–936)
 * - `renderYearInReview` / `loadProfile` / `initProfileForm` (3867–4054)
 *
 * The Ex Libris bookplate, stat tiles, Year-in-Review ledger, reader
 * preferences, top authors/genres, and loved-books list all use the legacy
 * classes so `profile.css` and `history.css` keep working untouched.
 */

import type { TargetedEvent } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  Book,
  HallOfFameBook,
  TasteProfilePreferences,
  TasteProfileResponse,
  TasteProfileStats,
  YearInReview,
} from "../api/types";
import { CONTENT_WARNINGS, TROPE_GROUPS } from "../lib/constants";
import { splitCsv } from "../lib/format";
import {
  activeTab,
  latestProfile,
  navCount,
  openBookDetail,
  readerSettings,
  restoreGiftCard,
  showToast,
  switchTab,
} from "../state/app";
import {
  selectedWarnings,
  setQuickPicksFromProfile,
} from "../state/discover";
import {
  books as shelvesBooks,
  currentlyReadingBooks,
} from "../state/shelves";

/* ------------------------------------------------------------------ */
/* Constants & helpers                                                  */
/* ------------------------------------------------------------------ */

const LOADING_DNA = "Loading your taste profile...";
const EMPTY_DNA =
  "Click 'Refresh Reading DNA' once you've imported a few books to generate your personalized reading summary.";

const SPICE_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "any", label: "Any" },
  { value: "none / closed door", label: "No spice / Closed door" },
  { value: "mild / fade to black", label: "Mild / Fade to black" },
  { value: "medium / open door", label: "Medium / Open door" },
  { value: "high / spicy", label: "High / Very spicy" },
];

const LENGTH_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "any", label: "Any" },
  { value: "short", label: "Short (< 300p)" },
  { value: "medium", label: "Medium (300–450p)" },
  { value: "long", label: "Chunky (450p+)" },
];

const PACING_OPTIONS: ReadonlyArray<{ value: string; label: string }> = [
  { value: "any", label: "Any" },
  { value: "fast-paced page-turner", label: "Fast-paced page-turner" },
  { value: "medium balanced pacing", label: "Balanced" },
  { value: "slow atmospheric character-driven", label: "Slow & atmospheric" },
];

const DIAL_PHRASES: Readonly<{
  spice: Record<string, string>;
  length: Record<string, string>;
  pacing: Record<string, string>;
}> = {
  spice: {
    any: "any heat level",
    "none / closed door": "closed-door",
    "mild / fade to black": "fade-to-black",
    "medium / open door": "open-door",
    "high / spicy": "very spicy",
  },
  length: {
    any: "any length",
    short: "short",
    medium: "medium-length",
    long: "chunky",
  },
  pacing: {
    any: "any pacing",
    "fast-paced page-turner": "page-turner pacing",
    "medium balanced pacing": "balanced pacing",
    "slow atmospheric character-driven": "slow, atmospheric pacing",
  },
};

type SentenceSlotKey =
  | "fav"
  | "avoid"
  | "warnings"
  | "authors"
  | "spice"
  | "length"
  | "pacing";

const SLOT_LABELS: Readonly<Record<SentenceSlotKey, string>> = {
  fav: "All-Time Favorite Tropes",
  avoid: "Hard NOs / Avoid Tropes",
  warnings: "Content Warnings to Avoid",
  authors: "Auto-Buy / Favorite Authors",
  spice: "Default Spice",
  length: "Preferred Length",
  pacing: "Preferred Pacing",
};

const FAV_TROPE_SUGGESTIONS: readonly string[] = TROPE_GROUPS.flatMap(
  (group) => group.items,
);

const AVOID_TROPE_SUGGESTIONS: readonly string[] = [
  "Cheating",
  "Love Triangle",
  "Cliffhanger Ending",
  "Miscommunication",
  "Third-Act Breakup",
  "Secret Baby",
  "Bully Romance",
  "Insta-Love",
];

function padRank(index: number): string {
  return String(index + 1).padStart(2, "0");
}

function arePreferencesEqual(
  a: PreferencesFormState,
  b: PreferencesFormState,
): boolean {
  return (
    JSON.stringify(formToPreferences(a)) === JSON.stringify(formToPreferences(b))
  );
}

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/** Route external http(s) cover URLs through the local disk cover cache. */
function coverCacheUrl(url: string | null | undefined): string {
  const trimmed = (url || "").trim();
  if (!trimmed) return "";
  if (/^https?:\/\//i.test(trimmed)) {
    return `/api/cover-cache?url=${encodeURIComponent(trimmed)}`;
  }
  return trimmed;
}

/** Format a whole or half-star rating for compact lists. */
function formatCompactStars(rating: number | null | undefined): string {
  if (rating === null || rating === undefined || rating <= 0) return "";
  if (Number.isInteger(rating)) return "★".repeat(rating);
  return `${rating}★`;
}

/** Append trimmed tags to an existing list without case-insensitive duplicates. */
function mergeUniqueTags(existing: readonly string[], incoming: readonly string[]): string[] {
  const seen = new Set(existing.map((item) => item.trim().toLowerCase()));
  const next = [...existing];
  for (const raw of incoming) {
    const cleaned = raw.trim();
    if (!cleaned) continue;
    const key = cleaned.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    next.push(cleaned);
  }
  return next;
}

/**
 * Form state for Reader Preferences: pill arrays plus any live in-progress
 * typed draft so submitting the form always commits pending text.
 */
interface PreferencesFormState {
  favoriteTropes: string[];
  favoriteTropesDraft: string;
  avoidTropes: string[];
  avoidTropesDraft: string;
  avoidWarnings: string[];
  favoriteAuthors: string[];
  favoriteAuthorsDraft: string;
  preferredSpice: string;
  preferredPacing: string;
  preferredLength: string;
  extraNotes: string;
}

function emptyPreferencesForm(): PreferencesFormState {
  return {
    favoriteTropes: [],
    favoriteTropesDraft: "",
    avoidTropes: [],
    avoidTropesDraft: "",
    avoidWarnings: [],
    favoriteAuthors: [],
    favoriteAuthorsDraft: "",
    preferredSpice: "any",
    preferredPacing: "any",
    preferredLength: "any",
    extraNotes: "",
  };
}

/** Defensive normalisation of a possibly-partial preferences payload. */
function normalizePreferences(
  prefs: TasteProfilePreferences | null | undefined,
): TasteProfilePreferences {
  return {
    favorite_tropes: Array.isArray(prefs?.favorite_tropes)
      ? prefs.favorite_tropes
      : [],
    avoid_tropes: Array.isArray(prefs?.avoid_tropes) ? prefs.avoid_tropes : [],
    avoid_warnings: Array.isArray(prefs?.avoid_warnings)
      ? prefs.avoid_warnings
      : [],
    favorite_authors: Array.isArray(prefs?.favorite_authors)
      ? prefs.favorite_authors
      : [],
    preferred_spice: prefs?.preferred_spice || "any",
    preferred_pacing: prefs?.preferred_pacing || "any",
    preferred_length: prefs?.preferred_length || "any",
    extra_notes: prefs?.extra_notes || "",
  };
}

function preferencesToForm(
  prefs: TasteProfilePreferences | null | undefined,
): PreferencesFormState {
  const normalized = normalizePreferences(prefs);
  return {
    favoriteTropes: normalized.favorite_tropes,
    favoriteTropesDraft: "",
    avoidTropes: normalized.avoid_tropes,
    avoidTropesDraft: "",
    avoidWarnings: normalized.avoid_warnings,
    favoriteAuthors: normalized.favorite_authors,
    favoriteAuthorsDraft: "",
    preferredSpice: normalized.preferred_spice,
    preferredPacing: normalized.preferred_pacing,
    preferredLength: normalized.preferred_length,
    extraNotes: normalized.extra_notes,
  };
}

function formToPreferences(form: PreferencesFormState): TasteProfilePreferences {
  return {
    favorite_tropes: mergeUniqueTags(form.favoriteTropes, splitCsv(form.favoriteTropesDraft)),
    avoid_tropes: mergeUniqueTags(form.avoidTropes, splitCsv(form.avoidTropesDraft)),
    avoid_warnings: form.avoidWarnings,
    favorite_authors: mergeUniqueTags(form.favoriteAuthors, splitCsv(form.favoriteAuthorsDraft)),
    preferred_spice: form.preferredSpice || "any",
    preferred_pacing: form.preferredPacing || "any",
    preferred_length: form.preferredLength || "any",
    extra_notes: form.extraNotes.trim(),
  };
}

interface HeroStatTile {
  value: string;
  label: string;
  compact?: boolean;
}

/**
 * Choose 4 hero stat tiles that celebrate the reader's existing library
 * instead of showing a row of empty zeros/dashes on Day 1.
 */
function buildHeroStats(stats: TasteProfileStats): HeroStatTile[] {
  const tiles: HeroStatTile[] = [
    { value: stats.read.toLocaleString(), label: "Books Read" },
  ];

  // Tile 2: Series count when available (celebrates multi-book series); otherwise Reading Now
  if (stats.series_count > 0) {
    tiles.push({ value: stats.series_count.toLocaleString(), label: "Series" });
  } else {
    tiles.push({
      value: stats.currently_reading.toLocaleString(),
      label: "Reading Now",
    });
  }

  // Tile 3: Reading Now if active and not already shown, else To Be Read
  const hasReadingTile = tiles.some((tile) => tile.label === "Reading Now");
  if (!hasReadingTile && stats.currently_reading > 0 && stats.to_read === 0) {
    tiles.push({
      value: stats.currently_reading.toLocaleString(),
      label: "Reading Now",
    });
  } else {
    tiles.push({ value: stats.to_read.toLocaleString(), label: "To Be Read" });
  }

  // Tile 4: Avg Star Rating when rated; otherwise Pages Read when logged
  if (stats.avg_rating !== null && stats.avg_rating !== undefined) {
    tiles.push({ value: `${stats.avg_rating}★`, label: "Avg Star Rating" });
  } else if (stats.total_pages_read > 0) {
    const formattedPages = stats.total_pages_read.toLocaleString();
    tiles.push({
      value: formattedPages,
      label: "Pages Read",
      compact: formattedPages.length >= 6,
    });
  } else {
    tiles.push({ value: "—", label: "Avg Star Rating" });
  }

  return tiles;
}

/* ------------------------------------------------------------------ */
/* Year in Review                                                       */
/* ------------------------------------------------------------------ */

interface HofBookCoverProps {
  book: HallOfFameBook;
}

function HofBookCover({ book }: HofBookCoverProps) {
  const [failed, setFailed] = useState(false);
  const src = coverCacheUrl(book.cover_url);

  useEffect(() => {
    setFailed(false);
  }, [src]);

  if (!src || failed) {
    return <>★</>;
  }
  return (
    <img
      src={src}
      alt={book.title}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}

interface YearInReviewCardProps {
  yir: YearInReview | null;
  stats: TasteProfileStats | null;
  selectedYear: number | null;
  onYearChange: (year: number) => void;
  onOpenBook: (bookId: number, title: string) => void;
}

function YearInReviewCard({
  yir,
  stats,
  selectedYear,
  onYearChange,
  onOpenBook,
}: YearInReviewCardProps) {
  const years =
    yir && yir.available_years?.length ? yir.available_years : yir ? [yir.year] : [];
  const yearValue = selectedYear ?? yir?.year ?? "";

  const isEmptyYear = Boolean(yir && yir.books_read === 0);
  const showYearSelector = Boolean(yir) && (!isEmptyYear || years.length > 1);

  const topAuthorStr = yir?.top_author
    ? `${yir.top_author.author} (${yir.top_author.count})`
    : "—";

  const monthly = yir?.monthly ?? [];
  const maxCount = Math.max(1, ...monthly.map((month) => month.count));
  const hallOfFame = yir?.hall_of_fame ?? [];

  if (!yir) {
    return (
      <div class="card year-review-card yir-empty-card" id="year-review-card">
        <div class="row-between">
          <div>
            <div class="eyebrow">Annual Reading Ledger</div>
            <h3 id="yir-title">Year in Review</h3>
          </div>
        </div>
        <p class="small muted yir-empty-note">Loading your reading ledger…</p>
      </div>
    );
  }

  if (isEmptyYear) {
    const booksRead = stats?.read ?? 0;
    const pagesRead = stats?.total_pages_read ?? 0;

    return (
      <div class="card year-review-card yir-empty-card" id="year-review-card">
        <div class="row-between">
          <div>
            <div class="eyebrow">Annual Reading Ledger</div>
            <h3 id="yir-title">{yir.year} Year in Review</h3>
          </div>
          {showYearSelector ? (
            <select
              id="yir-year-select"
              style="width: auto;"
              value={yearValue}
              aria-label="Year in review"
              onChange={(event: TargetedEvent<HTMLSelectElement>) => {
                const next = Number(event.currentTarget.value);
                if (Number.isFinite(next) && next > 0) onYearChange(next);
              }}
            >
              {years.map((yr) => (
                <option key={yr} value={yr}>
                  {yr}
                </option>
              ))}
            </select>
          ) : null}
        </div>

        <div class="yir-empty-body">
          {booksRead > 0 ? (
            <p class="yir-empty-library">
              <span class="yir-empty-ornament" aria-hidden="true">
                ❦
              </span>{" "}
              Your library already holds{" "}
              <strong>
                {booksRead.toLocaleString()} {booksRead === 1 ? "book" : "books"} read
              </strong>
              {pagesRead > 0 ? (
                <>
                  {" "}
                  and <strong>{pagesRead.toLocaleString()} pages</strong> logged
                </>
              ) : null}
              .
            </p>
          ) : null}
          <p class="small muted yir-empty-note">
            Log finish dates in Reading Desk as you finish books to watch your{" "}
            {yir.year} Reading Ledger come to life.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div class="card year-review-card" id="year-review-card">
      <div class="row-between" style="margin-bottom: 1rem;">
        <div>
          <div class="eyebrow">Annual Reading Ledger</div>
          <h3 id="yir-title">{yir.year} Year in Review</h3>
        </div>
        {showYearSelector ? (
          <select
            id="yir-year-select"
            style="width: auto;"
            value={yearValue}
            aria-label="Year in review"
            onChange={(event: TargetedEvent<HTMLSelectElement>) => {
              const next = Number(event.currentTarget.value);
              if (Number.isFinite(next) && next > 0) onYearChange(next);
            }}
          >
            {years.map((yr) => (
              <option key={yr} value={yr}>
                {yr}
              </option>
            ))}
          </select>
        ) : null}
      </div>

      <div class="yir-metrics" id="yir-metrics">
        <div class="yir-metric">
          <div class="yir-metric-val">{yir.books_read}</div>
          <div class="yir-metric-lbl">Books in {yir.year}</div>
        </div>
        <div class="yir-metric">
          <div class="yir-metric-val">
            {(yir.pages_read || 0).toLocaleString()}
          </div>
          <div class="yir-metric-lbl">Pages Logged</div>
        </div>
        <div class="yir-metric">
          <div class="yir-metric-val">{yir.avg_rating ?? "—"}</div>
          <div class="yir-metric-lbl">Avg Rating</div>
        </div>
        {yir.avg_spice !== null && yir.avg_spice !== undefined ? (
          <div class="yir-metric">
            <div class="yir-metric-val">{yir.avg_spice} 🌶️</div>
            <div class="yir-metric-lbl">Avg Spice</div>
          </div>
        ) : null}
        <div class="yir-metric">
          <div class="yir-metric-val" style="font-size:1.05rem;">
            {topAuthorStr}
          </div>
          <div class="yir-metric-lbl">Most-Read Author</div>
        </div>
      </div>

      <div class="yir-chart-wrap">
        <div class="field-label" style="margin-bottom: 0.5rem;">
          Books Finished by Month
        </div>
        <div class="yir-bars" id="yir-bars">
          {monthly.map((month) => {
            const pct =
              month.count > 0
                ? Math.max(12, Math.round((month.count / maxCount) * 76))
                : 0;
            return (
              <div
                class="yir-bar-col"
                key={month.month}
                title={`${month.month}: ${month.count} book(s)`}
              >
                <span class="yir-bar-count">{month.count > 0 ? month.count : ""}</span>
                <div
                  class={month.count === 0 ? "yir-bar-fill empty" : "yir-bar-fill"}
                  style={`height: ${pct}px;`}
                />
                <span class="yir-bar-lbl">{month.month}</span>
              </div>
            );
          })}
        </div>
      </div>

      <div class="yir-hof-wrap">
        <div class="field-label" style="margin-bottom: 0.55rem;">
          5-Star Hall of Fame
        </div>
        <div class="yir-hof" id="yir-hof">
          {hallOfFame.length > 0 ? (
            hallOfFame.map((book) => (
              <button
                type="button"
                class="hof-item hof-item-btn"
                key={book.id}
                onClick={() => onOpenBook(book.id, book.title)}
              >
                <div class="hof-mini-cover">
                  <HofBookCover book={book} />
                </div>
                <div style="min-width:0;">
                  <div style="font-weight:600; font-size:0.9rem; line-height:1.2;">
                    {book.title}
                  </div>
                  <div class="small muted">{book.author || ""}</div>
                </div>
              </button>
            ))
          ) : (
            <span class="small muted">
              Rate your favorite reads 5★ to see your {yir.year} Hall of Fame here.
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Profile view                                                         */
/* ------------------------------------------------------------------ */

export function ProfileView() {
  const active = activeTab.value === "profile";
  const sharedProfile = latestProfile.value;

  const [profile, setProfile] = useState<TasteProfileResponse | null>(null);
  const [savedPrefs, setSavedPrefs] =
    useState<PreferencesFormState>(emptyPreferencesForm);
  const [prefs, setPrefs] = useState<PreferencesFormState>(emptyPreferencesForm);
  const [year, setYear] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [summaryOverride, setSummaryOverride] = useState<string | null>(null);
  const [summaryBusy, setSummaryBusy] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [openingBookId, setOpeningBookId] = useState<number | null>(null);

  /* In-a-Sentence interactive UI state */
  const [openSlot, setOpenSlot] = useState<SentenceSlotKey | null>(null);
  const [popPos, setPopPos] = useState<{ left: number; top: number } | null>(
    null,
  );
  const [popDraft, setPopDraft] = useState("");
  const [historyTab, setHistoryTab] = useState<"authors" | "genres">("authors");
  const [showAllAuthors, setShowAllAuthors] = useState(false);
  const [activeGenre, setActiveGenre] = useState<string | null>(null);
  const [bookGenreIndex, setBookGenreIndex] = useState<
    Record<number, string[]> | null
  >(null);

  const sentenceSectionRef = useRef<HTMLDivElement | null>(null);
  const popRef = useRef<HTMLDivElement | null>(null);
  const popInputRef = useRef<HTMLInputElement | null>(null);

  const requestRef = useRef(0);
  const mountedRef = useRef(false);

  /** Adopt a freshly loaded profile and keep Discover's quick picks in sync. */
  function applyProfile(data: TasteProfileResponse): void {
    const nextForm = preferencesToForm(data.preferences);
    setProfile(data);
    setSavedPrefs(nextForm);
    setPrefs(nextForm);
    setQuickPicksFromProfile(data);
    navCount.value = Number(data.stats?.total_books || 0);

    // Seed Discover's avoid-warnings from saved defaults when none picked yet.
    const warnings = data.preferences?.avoid_warnings ?? [];
    if (selectedWarnings.value.size === 0 && warnings.length > 0) {
      selectedWarnings.value = new Set(warnings);
    }
  }

  /* Adopt the boot/refreshed profile snapshot from `refreshHeaderStats()`
     without firing a duplicate `/api/profile` build on initial page load. */
  useEffect(() => {
    if (!sharedProfile) return;
    if (year !== null && sharedProfile.year_in_review?.year !== year) return;
    setSummaryOverride(null);
    applyProfile(sharedProfile);
  }, [sharedProfile, year]);

  /* Refresh `/api/profile` when returning to the Profile tab after mount or
     when the reader selects a specific Year in Review. */
  useEffect(() => {
    const isInitialMount = !mountedRef.current;
    mountedRef.current = true;
    if (!active) return;
    if (isInitialMount && year === null) return;

    let cancelled = false;
    const requestId = ++requestRef.current;
    setLoading(true);
    setError("");

    apiClient.profile
      .get(year)
      .then((data) => {
        if (cancelled || requestId !== requestRef.current) return;
        setSummaryOverride(null);
        applyProfile(data);
      })
      .catch((err) => {
        if (cancelled || requestId !== requestRef.current) return;
        setError(`Couldn't load your taste profile. ${errorMessage(err)}`);
      })
      .finally(() => {
        if (!cancelled && requestId === requestRef.current) setLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [active, year]);

  /* Close popover on Escape or outside click */
  useEffect(() => {
    if (!openSlot) return;
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") setOpenSlot(null);
    };
    const onMouseDown = (event: MouseEvent): void => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (popRef.current?.contains(target)) return;
      if (target.closest(".tp-slot")) return;
      setOpenSlot(null);
    };
    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("mousedown", onMouseDown);
    return () => {
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("mousedown", onMouseDown);
    };
  }, [openSlot]);

  /* Position the popover beneath the active slot */
  useEffect(() => {
    if (!openSlot) {
      setPopPos(null);
      return;
    }
    const raf = requestAnimationFrame(() => {
      const container = sentenceSectionRef.current;
      const pop = popRef.current;
      if (!container || !pop) return;
      const slotEl = container.querySelector<HTMLElement>(
        `.tp-slot[data-slot="${openSlot}"]`,
      );
      if (!slotEl) return;
      const cr = container.getBoundingClientRect();
      const rects = slotEl.getClientRects();
      const sr = rects[rects.length - 1] || slotEl.getBoundingClientRect();
      const popW = pop.offsetWidth || 340;
      const left = Math.max(0, Math.min(sr.left - cr.left, cr.width - popW));
      const top = sr.bottom - cr.top + 8;
      setPopPos({ left, top });
      if (
        openSlot === "fav" ||
        openSlot === "avoid" ||
        openSlot === "authors"
      ) {
        popInputRef.current?.focus();
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [openSlot]);

  function toggleWarning(warning: string): void {
    setPrefs((current) => {
      const next = new Set(current.avoidWarnings);
      if (next.has(warning)) {
        next.delete(warning);
      } else {
        next.add(warning);
      }
      return { ...current, avoidWarnings: Array.from(next) };
    });
  }

  function toggleAutoBuyAuthor(author: string): void {
    const trimmed = author.trim();
    if (!trimmed) return;
    setPrefs((current) => {
      const exists = current.favoriteAuthors.some(
        (item) => item.trim().toLowerCase() === trimmed.toLowerCase(),
      );
      if (exists) {
        return {
          ...current,
          favoriteAuthors: current.favoriteAuthors.filter(
            (item) => item.trim().toLowerCase() !== trimmed.toLowerCase(),
          ),
        };
      }
      return {
        ...current,
        favoriteAuthors: mergeUniqueTags(current.favoriteAuthors, [trimmed]),
      };
    });
  }

  function isAutoBuyAuthor(author: string): boolean {
    const key = author.trim().toLowerCase();
    return prefs.favoriteAuthors.some((item) => item.trim().toLowerCase() === key);
  }

  function handleSlotClick(key: SentenceSlotKey): void {
    setPopDraft("");
    setOpenSlot((current) => (current === key ? null : key));
  }

  function addTagToSlot(key: "fav" | "avoid" | "authors", raw: string): void {
    const incoming = splitCsv(raw);
    if (incoming.length === 0) return;
    setPrefs((current) => {
      if (key === "fav") {
        return {
          ...current,
          favoriteTropes: mergeUniqueTags(current.favoriteTropes, incoming),
        };
      }
      if (key === "avoid") {
        return {
          ...current,
          avoidTropes: mergeUniqueTags(current.avoidTropes, incoming),
        };
      }
      return {
        ...current,
        favoriteAuthors: mergeUniqueTags(current.favoriteAuthors, incoming),
      };
    });
  }

  function removeTagFromSlot(key: "fav" | "avoid" | "authors", value: string): void {
    const targetKey = value.trim().toLowerCase();
    setPrefs((current) => {
      if (key === "fav") {
        return {
          ...current,
          favoriteTropes: current.favoriteTropes.filter(
            (item) => item.trim().toLowerCase() !== targetKey,
          ),
        };
      }
      if (key === "avoid") {
        return {
          ...current,
          avoidTropes: current.avoidTropes.filter(
            (item) => item.trim().toLowerCase() !== targetKey,
          ),
        };
      }
      return {
        ...current,
        favoriteAuthors: current.favoriteAuthors.filter(
          (item) => item.trim().toLowerCase() !== targetKey,
        ),
      };
    });
  }

  function handleDiscardPreferences(): void {
    setPrefs(savedPrefs);
    setOpenSlot(null);
    setPopDraft("");
  }

  async function handleSelectGenre(genre: string): Promise<void> {
    if (activeGenre === genre) {
      setActiveGenre(null);
      return;
    }
    setActiveGenre(genre);
    if (bookGenreIndex !== null) return;

    const indexFromBooks = (list: readonly Book[]): Record<number, string[]> => {
      const map: Record<number, string[]> = {};
      for (const b of list) {
        const tags = [...(b.genres ?? []), ...(b.tropes ?? [])]
          .map((t) => String(t).trim().toLowerCase())
          .filter(Boolean);
        map[b.id] = tags;
      }
      return map;
    };

    if (shelvesBooks.value.length > 0) {
      setBookGenreIndex(indexFromBooks(shelvesBooks.value));
      return;
    }
    try {
      const all = await apiClient.books.list({ shelf: "all" });
      setBookGenreIndex(indexFromBooks(all));
    } catch {
      // Leave index null if fetch fails
    }
  }

  async function handleSavePreferences(event?: Event): Promise<void> {
    event?.preventDefault();
    if (saveBusy) return;

    const payload = formToPreferences(prefs);
    setPrefs((current) => ({
      ...current,
      favoriteTropes: payload.favorite_tropes,
      favoriteTropesDraft: "",
      avoidTropes: payload.avoid_tropes,
      avoidTropesDraft: "",
      favoriteAuthors: payload.favorite_authors,
      favoriteAuthorsDraft: "",
      extraNotes: payload.extra_notes,
    }));

    requestRef.current += 1;
    setLoading(false);
    setSaveBusy(true);
    try {
      const updated = await apiClient.profile.savePreferences(payload);
      applyProfile(updated);
      selectedWarnings.value = new Set(payload.avoid_warnings);
      setOpenSlot(null);
      showToast("Taste preferences saved!");
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setSaveBusy(false);
    }
  }

  async function handleOpenBook(bookId: number, title: string): Promise<void> {
    if (openingBookId !== null) return;

    const cached =
      shelvesBooks.value.find((item) => item.id === bookId) ||
      currentlyReadingBooks.value.find((item) => item.id === bookId);
    if (cached) {
      openBookDetail(cached);
      return;
    }

    setOpeningBookId(bookId);
    try {
      let found: Book | undefined;
      if (title.trim()) {
        const matches = await apiClient.books.list({
          shelf: "all",
          search: title.trim(),
        });
        found = matches.find((item) => item.id === bookId);
      }
      if (!found) {
        const allBooks = await apiClient.books.list({ shelf: "all" });
        found = allBooks.find((item) => item.id === bookId);
      }
      if (found) {
        openBookDetail(found);
      } else {
        showToast("Couldn't find that book on your shelves.", true);
      }
    } catch (err) {
      showToast(errorMessage(err, "Couldn't open that book."), true);
    } finally {
      setOpeningBookId(null);
    }
  }

  async function handleRefreshSummary(): Promise<void> {
    if (summaryBusy) return;
    setSummaryBusy(true);
    try {
      const res = await apiClient.profile.refreshSummary();
      setSummaryOverride(res.ai_summary);
      showToast("Reading DNA refreshed!");
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setSummaryBusy(false);
    }
  }

  function handleShowGiftNote(): void {
    restoreGiftCard();
    // The dedication card lives at the top of the Mood Swipe home tab.
    switchTab("swipe");
    if (typeof window !== "undefined") {
      window.scrollTo({ top: 0, behavior: "smooth" });
    }
  }

  const settings = readerSettings.value;
  const giftVisible =
    Boolean((settings?.gift_note || "").trim()) &&
    settings?.christmas_greeting_enabled !== false;

  const yir = profile?.year_in_review ?? null;
  const stats = profile?.stats ?? null;
  const topAuthors = profile?.top_authors ?? [];
  const topGenres = profile?.top_genres ?? [];
  const lovedBooks = profile?.loved_books ?? [];

  const readerName = (profile?.reader_name || settings?.reader_name || "").trim();
  const heroStats = stats ? buildHeroStats(stats) : [];
  const hasRatedLovedBooks = lovedBooks.some((book) => (book.rating ?? 0) >= 4);

  const dnaSummary =
    summaryOverride ||
    profile?.ai_summary ||
    error ||
    (loading ? LOADING_DNA : EMPTY_DNA);

  const warningSet = new Set(prefs.avoidWarnings);

  return (
    <section id="tab-profile" class={active ? "tab-panel active" : "tab-panel"}>
      <div class="panel-header">
        <div>
          <div class="eyebrow" id="profile-eyebrow">
            Chapter IV · Ex Libris
          </div>
          <h2 id="profile-heading">Taste Profile</h2>
          <p class="muted">
            Distilled from your reading history and fine-tuned with your favorite
            tropes and hard no's.
          </p>
        </div>
      </div>

      <div class="dna-card">
        <div class="dna-label" id="dna-label">
          {readerName ? (
            <>
              Ex Libris · {readerName}&rsquo;s{" "}
              <span class="dna-label-nowrap">Reading DNA</span>
            </>
          ) : (
            <>
              Ex Libris · Your <span class="dna-label-nowrap">Reading DNA</span>
            </>
          )}
        </div>
        <p id="dna-summary" class="dna-text">
          {dnaSummary}
        </p>
        <div class="dna-actions">
          <button
            type="button"
            class="btn btn-ghost btn-sm dna-action-btn"
            id="refresh-dna-btn"
            aria-label="Refresh AI Taste Summary"
            disabled={summaryBusy}
            onClick={() => void handleRefreshSummary()}
          >
            {summaryBusy ? "Generating..." : "✦ Refresh Reading DNA"}
          </button>
          <button
            type="button"
            class={
              giftVisible
                ? "btn btn-ghost btn-sm dna-action-btn"
                : "btn btn-ghost btn-sm dna-action-btn hidden"
            }
            id="show-gift-again-btn"
            onClick={handleShowGiftNote}
          >
            Read Dedication Note
          </button>
        </div>
      </div>

      <div class="stats-grid" id="profile-stats">
        {heroStats.map((tile) => (
          <div class="stat-tile" key={tile.label}>
            <div
              class={tile.compact ? "stat-value stat-value-compact" : "stat-value"}
            >
              {tile.value}
            </div>
            <div class="stat-label">{tile.label}</div>
          </div>
        ))}
      </div>

      <YearInReviewCard
        yir={yir}
        stats={stats}
        selectedYear={year}
        onYearChange={setYear}
        onOpenBook={(bookId, title) => void handleOpenBook(bookId, title)}
      />

      {profile?.highlight_signals &&
      profile.highlight_signals.total_highlights > 0 ? (
        <section class="card dna-highlights-card" id="profile-dna-highlights">
          <div class="row-between" style={{ gap: "0.75rem", flexWrap: "wrap" }}>
            <div>
              <div class="eyebrow">From Your In-App Reader · Reading DNA</div>
              <h3>
                Highlighted Passages ({profile.highlight_signals.total_highlights})
              </h3>
            </div>
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              disabled={summaryBusy}
              onClick={() => void handleRefreshSummary()}
            >
              {summaryBusy ? "Refreshing…" : "✦ Blend Into Reading DNA"}
            </button>
          </div>
          {profile.highlight_signals.resonance_themes.length > 0 ? (
            <div class="dna-resonance-row">
              {profile.highlight_signals.resonance_themes.map((theme) => (
                <span key={theme} class="mini-pill">
                  ✦ {theme}
                </span>
              ))}
            </div>
          ) : null}
          <div class="dna-highlights-grid">
            {profile.highlight_signals.recent_highlights.slice(0, 6).map((hl) => (
              <div key={hl.id} class="dna-highlight-quote-card">
                <blockquote>“{hl.quote}”</blockquote>
                {hl.note ? <div class="small muted">{hl.note}</div> : null}
                <div class="row-between small muted">
                  <button
                    type="button"
                    class="link-btn small"
                    onClick={() => void handleOpenBook(hl.book_id, hl.book_title)}
                  >
                    {hl.book_title}
                  </button>
                  {hl.chapter_title ? <span>{hl.chapter_title}</span> : null}
                </div>
              </div>
            ))}
          </div>
        </section>
      ) : null}

      <div class="tp-wrap" ref={sentenceSectionRef}>
        {/* Sticky save bar — slides in only when preferences have unsaved edits */}
        {!arePreferencesEqual(prefs, savedPrefs) ? (
          <div class="tp-save-bar" role="status" aria-live="polite">
            <span class="tp-sb-ico" aria-hidden="true">
              ✎
            </span>
            <span class="tp-sb-tx">
              Your taste has changed — picks will follow once saved.
            </span>
            <button
              type="button"
              class="link-btn small"
              disabled={saveBusy}
              onClick={handleDiscardPreferences}
            >
              Discard
            </button>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              disabled={saveBusy}
              onClick={() => void handleSavePreferences()}
            >
              {saveBusy ? "Saving…" : "Save"}
            </button>
          </div>
        ) : null}

        {/* Hero "In a Sentence" Reader Preferences card */}
        <section class="card tp-sentence-card" id="profile-prefs-form">
          <div class="eyebrow">Reader Preferences</div>

          {(() => {
            const renderListSlot = (
              key: "fav" | "avoid" | "warnings" | "authors",
              maxShown: number,
              isNever = false,
            ) => {
              const items =
                key === "fav"
                  ? prefs.favoriteTropes
                  : key === "avoid"
                    ? prefs.avoidTropes
                    : key === "warnings"
                      ? prefs.avoidWarnings.map((w) => w.toLowerCase())
                      : prefs.favoriteAuthors;
              const isOpen = openSlot === key;
              const cls = [
                "tp-slot",
                isNever ? "never" : "",
                items.length === 0 ? "empty" : "",
                isOpen ? "open" : "",
              ]
                .filter(Boolean)
                .join(" ");

              if (items.length === 0) {
                return (
                  <button
                    type="button"
                    class={cls}
                    data-slot={key}
                    aria-expanded={isOpen ? "true" : "false"}
                    onClick={() => handleSlotClick(key)}
                  >
                    {key === "warnings" ? "nothing in particular" : "…anything"}
                  </button>
                );
              }

              const shown = items.slice(0, maxShown);
              const rest = items.length - shown.length;
              const label =
                shown.length > 1 && rest === 0
                  ? `${shown.slice(0, -1).join(", ")} & ${shown[shown.length - 1]}`
                  : shown.join(", ");

              return (
                <button
                  type="button"
                  class={cls}
                  data-slot={key}
                  aria-expanded={isOpen ? "true" : "false"}
                  onClick={() => handleSlotClick(key)}
                >
                  {label}
                  {rest > 0 ? <span class="more">+{rest}</span> : null}
                </button>
              );
            };

            const renderDialSlot = (key: "spice" | "length" | "pacing") => {
              const current =
                key === "spice"
                  ? prefs.preferredSpice
                  : key === "length"
                    ? prefs.preferredLength
                    : prefs.preferredPacing;
              const isOpen = openSlot === key;
              const phrase = DIAL_PHRASES[key][current] || current || "any";
              return (
                <button
                  type="button"
                  class={isOpen ? "tp-slot open" : "tp-slot"}
                  data-slot={key}
                  aria-expanded={isOpen ? "true" : "false"}
                  onClick={() => handleSlotClick(key)}
                >
                  {phrase}
                </button>
              );
            };

            return (
              <p class="tp-sentence">
                I fall hardest for {renderListSlot("fav", 3)}. Hard no to{" "}
                {renderListSlot("avoid", 3, true)} — and please spare me{" "}
                {renderListSlot("warnings", 2, true)}. I&rsquo;ll auto-buy
                anything by {renderListSlot("authors", 2)}. Make it{" "}
                {renderDialSlot("spice")}, {renderDialSlot("length")}, with{" "}
                {renderDialSlot("pacing")}.
              </p>
            );
          })()}

          <div class="tp-ps">
            <label class="field-label tp-ps-lbl" for="pref-notes">
              P.S.
            </label>
            <textarea
              id="pref-notes"
              class="profile-notes-textarea tp-ps-ta"
              rows={2}
              placeholder="e.g. Love witty dialogue, strong female leads, and satisfying endings."
              value={prefs.extraNotes}
              onInput={(event) =>
                setPrefs((current) => ({
                  ...current,
                  extraNotes: event.currentTarget.value,
                }))
              }
            />
          </div>

          <div class="tp-sentence-foot">
            <span class="tp-hint">
              Tap any underlined phrase to change it.
            </span>
            <span class="small muted tp-saved-state">
              {arePreferencesEqual(prefs, savedPrefs)
                ? "✓ Saved"
                : "Unsaved changes"}
            </span>
          </div>
        </section>

        {/* Anchored popover editor for the active underlined slot */}
        {openSlot ? (
          <div
            ref={popRef}
            class="tp-pop"
            role="dialog"
            aria-label={SLOT_LABELS[openSlot]}
            style={
              popPos
                ? { left: `${popPos.left}px`, top: `${popPos.top}px` }
                : undefined
            }
          >
            <div class="tp-pop-head">
              <span class="field-label">{SLOT_LABELS[openSlot]}</span>
              <button
                type="button"
                class="link-btn small"
                onClick={() => setOpenSlot(null)}
              >
                Done
              </button>
            </div>

            {openSlot === "fav" ||
            openSlot === "avoid" ||
            openSlot === "authors" ? (
              (() => {
                const list =
                  openSlot === "fav"
                    ? prefs.favoriteTropes
                    : openSlot === "avoid"
                      ? prefs.avoidTropes
                      : prefs.favoriteAuthors;
                const existingLower = new Set(
                  list.map((item) => item.trim().toLowerCase()),
                );
                const pool =
                  openSlot === "fav"
                    ? FAV_TROPE_SUGGESTIONS
                    : openSlot === "avoid"
                      ? AVOID_TROPE_SUGGESTIONS
                      : topAuthors.map((a) => a.author);
                const suggestions = pool
                  .filter((item) => !existingLower.has(item.trim().toLowerCase()))
                  .slice(0, 4);
                const placeholder =
                  openSlot === "fav"
                    ? "Add a trope you love…"
                    : openSlot === "avoid"
                      ? "Add a hard no…"
                      : "Add an author…";

                const handleAdd = (event: Event): void => {
                  event.preventDefault();
                  if (!popDraft.trim()) return;
                  addTagToSlot(openSlot, popDraft);
                  setPopDraft("");
                };

                return (
                  <div>
                    <div class="tp-xchips">
                      {list.length > 0 ? (
                        list.map((value) => (
                          <button
                            key={value}
                            type="button"
                            class={
                              openSlot === "avoid"
                                ? "tp-xchip no"
                                : "tp-xchip"
                            }
                            title={`Remove ${value}`}
                            onClick={() => removeTagFromSlot(openSlot, value)}
                          >
                            {value} <span class="x">×</span>
                          </button>
                        ))
                      ) : (
                        <span class="small muted" style={{ fontStyle: "italic" }}>
                          Nothing here yet.
                        </span>
                      )}
                    </div>
                    <form class="tp-addrow" onSubmit={handleAdd}>
                      <input
                        ref={popInputRef}
                        type="text"
                        class="ol-field-input"
                        placeholder={placeholder}
                        value={popDraft}
                        onInput={(event) =>
                          setPopDraft(event.currentTarget.value)
                        }
                      />
                      <button type="submit" class="btn btn-secondary btn-sm">
                        Add
                      </button>
                    </form>
                    {suggestions.length > 0 ? (
                      <div class="tp-sugg">
                        <span class="field-label">Try</span>
                        {suggestions.map((s) => (
                          <button
                            key={s}
                            type="button"
                            class="quick-pick"
                            onClick={() => addTagToSlot(openSlot, s)}
                          >
                            + {s}
                          </button>
                        ))}
                      </div>
                    ) : null}
                  </div>
                );
              })()
            ) : openSlot === "warnings" ? (
              <div class="tp-xchips" id="pref-warning-chips">
                {CONTENT_WARNINGS.map((warning) => {
                  const activeWarn = warningSet.has(warning);
                  return (
                    <button
                      key={warning}
                      type="button"
                      class={activeWarn ? "tp-xchip on-warn" : "tp-xchip off"}
                      aria-pressed={activeWarn ? "true" : "false"}
                      onClick={() => toggleWarning(warning)}
                    >
                      {warning}
                    </button>
                  );
                })}
              </div>
            ) : (
              (() => {
                const options =
                  openSlot === "spice"
                    ? SPICE_OPTIONS
                    : openSlot === "length"
                      ? LENGTH_OPTIONS
                      : PACING_OPTIONS;
                const current =
                  openSlot === "spice"
                    ? prefs.preferredSpice
                    : openSlot === "length"
                      ? prefs.preferredLength
                      : prefs.preferredPacing;
                return (
                  <div class="tp-dial-opts" role="radiogroup">
                    {options.map((opt) => {
                      const selected = current === opt.value;
                      return (
                        <button
                          key={opt.value}
                          type="button"
                          role="radio"
                          aria-checked={selected ? "true" : "false"}
                          class={selected ? "tp-dial-btn on" : "tp-dial-btn"}
                          onClick={() =>
                            setPrefs((curr) =>
                              openSlot === "spice"
                                ? { ...curr, preferredSpice: opt.value }
                                : openSlot === "length"
                                  ? { ...curr, preferredLength: opt.value }
                                  : { ...curr, preferredPacing: opt.value },
                            )
                          }
                        >
                          {opt.label}
                        </button>
                      );
                    })}
                  </div>
                );
              })()
            )}
          </div>
        ) : null}

        {/* Two-column lower history & loved books grid */}
        <div class="tp-lower-grid">
          <section class="card">
            <div class="eyebrow">From your history</div>
            <h3>Your shelves say</h3>
            <div class="tp-qtabs" role="tablist">
              <button
                type="button"
                role="tab"
                aria-selected={historyTab === "authors" ? "true" : "false"}
                class={historyTab === "authors" ? "tp-qtab on" : "tp-qtab"}
                onClick={() => setHistoryTab("authors")}
              >
                Authors
                <span class="n">{topAuthors.length}</span>
              </button>
              <button
                type="button"
                role="tab"
                aria-selected={historyTab === "genres" ? "true" : "false"}
                class={historyTab === "genres" ? "tp-qtab on" : "tp-qtab"}
                onClick={() => setHistoryTab("genres")}
              >
                Genres &amp; shelves
                <span class="n">{topGenres.length}</span>
              </button>
            </div>

            {historyTab === "authors" ? (
              (() => {
                const visibleAuthors = showAllAuthors
                  ? topAuthors
                  : topAuthors.slice(0, 8);
                const nudgeAuthor = topAuthors.find(
                  (a) => a.count >= 3 && !isAutoBuyAuthor(a.author),
                );
                if (topAuthors.length === 0) {
                  return (
                    <p class="small muted" style={{ marginTop: "0.75rem" }}>
                      Import your reading history to see your top authors.
                    </p>
                  );
                }
                return (
                  <div id="profile-top-authors">
                    <ul class="tp-ledger">
                      {visibleAuthors.map((author, index) => {
                        const inAuto = isAutoBuyAuthor(author.author);
                        return (
                          <li key={author.author}>
                            <div class="tp-arow">
                              <span class="rk">{padRank(index)}</span>
                              <span class="nm" title={author.author}>
                                {author.author}
                              </span>
                              <span class="dots" aria-hidden="true" />
                              <span class="num">
                                {author.count}
                                {author.avg_rating
                                  ? ` · ${author.avg_rating.toFixed(1)}★`
                                  : ""}
                              </span>
                              <button
                                type="button"
                                class={inAuto ? "tp-ab-toggle on" : "tp-ab-toggle"}
                                aria-pressed={inAuto ? "true" : "false"}
                                onClick={() => toggleAutoBuyAuthor(author.author)}
                              >
                                {inAuto ? "✦ auto-buy" : "+ auto-buy"}
                              </button>
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                    {topAuthors.length > 8 ? (
                      <button
                        type="button"
                        class="link-btn small"
                        style={{ marginTop: "0.5rem" }}
                        onClick={() => setShowAllAuthors((v) => !v)}
                      >
                        {showAllAuthors
                          ? "Show fewer"
                          : `Show all ${topAuthors.length}`}
                      </button>
                    ) : null}
                    {nudgeAuthor ? (
                      <div class="tp-nudge">
                        <span class="ic" aria-hidden="true">
                          ✦
                        </span>
                        <span>
                          You&rsquo;ve read {nudgeAuthor.count} by{" "}
                          <strong>{nudgeAuthor.author}</strong>
                          {nudgeAuthor.avg_rating
                            ? ` (avg ${nudgeAuthor.avg_rating.toFixed(1)}★)`
                            : ""}{" "}
                          — not on your auto-buy list yet.{" "}
                          <button
                            type="button"
                            class="link-btn"
                            onClick={() =>
                              toggleAutoBuyAuthor(nudgeAuthor.author)
                            }
                          >
                            Add them
                          </button>
                        </span>
                      </div>
                    ) : null}
                  </div>
                );
              })()
            ) : (
              (() => {
                if (topGenres.length === 0) {
                  return (
                    <p class="small muted" style={{ marginTop: "0.75rem" }}>
                      Genres &amp; shelves will appear as you import or add
                      books.
                    </p>
                  );
                }
                const maxGenreCount = Math.max(1, topGenres[0]?.count ?? 1);
                return (
                  <ul class="tp-ledger" id="profile-top-genres">
                    {topGenres.map((genre) => {
                      const isSelected = activeGenre === genre.name;
                      const pct = Math.round(
                        (genre.count / maxGenreCount) * 100,
                      );
                      return (
                        <li key={genre.name}>
                          <button
                            type="button"
                            class={isSelected ? "tp-grow g-on" : "tp-grow"}
                            aria-pressed={isSelected ? "true" : "false"}
                            onClick={() => void handleSelectGenre(genre.name)}
                          >
                            <span class="nm">{genre.name}</span>
                            <span class="tp-gbar" aria-hidden="true">
                              <i style={{ width: `${pct}%` }} />
                            </span>
                            <span class="num">{genre.count}</span>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                );
              })()
            )}
          </section>

          <section class="card">
            <h3>{hasRatedLovedBooks ? "Books You Loved" : "Recently Read"}</h3>
            {activeGenre ? (
              <div class="tp-filter-note">
                Shelved under <strong>{activeGenre}</strong>{" "}
                <button
                  type="button"
                  class="link-btn small"
                  onClick={() => setActiveGenre(null)}
                >
                  clear
                </button>
              </div>
            ) : !hasRatedLovedBooks && lovedBooks.length > 0 ? (
              <p class="small muted loved-books-subtitle">
                Star your favorites 4–5★ to curate your Loved Books
              </p>
            ) : null}

            {(() => {
              const filteredLoved = activeGenre
                ? lovedBooks.filter((book) => {
                    const tags = bookGenreIndex?.[book.id];
                    if (!tags) return true;
                    return tags.includes(activeGenre.trim().toLowerCase());
                  })
                : lovedBooks;
              const shownBooks = filteredLoved.slice(0, 10);

              return (
                <ul id="profile-loved-books" class="compact-list">
                  {shownBooks.length > 0 ? (
                    shownBooks.map((book) => {
                      const stars = formatCompactStars(book.rating);
                      const isOpening = openingBookId === book.id;
                      return (
                        <li key={book.id} class="compact-list-row">
                          <button
                            type="button"
                            class={
                              isOpening
                                ? "compact-list-btn is-loading"
                                : "compact-list-btn"
                            }
                            disabled={openingBookId !== null}
                            onClick={() =>
                              void handleOpenBook(book.id, book.title)
                            }
                          >
                            <span class="compact-list-main">
                              <strong>{book.title}</strong>{" "}
                              <span class="muted">
                                by {book.author || "Unknown"}
                              </span>
                            </span>
                            <span class="compact-list-meta">
                              {stars ? (
                                <span class="compact-list-stars">{stars}</span>
                              ) : null}
                              <span
                                class="compact-list-chevron"
                                aria-hidden="true"
                              >
                                ›
                              </span>
                            </span>
                          </button>
                        </li>
                      );
                    })
                  ) : (
                    <li class="muted">
                      {activeGenre
                        ? `No books in this list tagged "${activeGenre}".`
                        : "No rated or read books yet."}
                    </li>
                  )}
                </ul>
              );
            })()}
          </section>
        </div>
      </div>
    </section>
  );
}

export default ProfileView;
