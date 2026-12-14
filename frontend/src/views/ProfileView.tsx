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
import { CONTENT_WARNINGS } from "../lib/constants";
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
/* Interactive tag pill input                                           */
/* ------------------------------------------------------------------ */

interface TagPillInputProps {
  id: string;
  tags: string[];
  draft: string;
  placeholder: string;
  variant?: "default" | "avoid";
  onTagsChange: (nextTags: string[]) => void;
  onDraftChange: (nextDraft: string) => void;
}

function TagPillInput({
  id,
  tags,
  draft,
  placeholder,
  variant = "default",
  onTagsChange,
  onDraftChange,
}: TagPillInputProps) {
  const inputRef = useRef<HTMLInputElement | null>(null);

  function commitRaw(raw: string): void {
    const incoming = splitCsv(raw);
    if (incoming.length > 0) {
      onTagsChange(mergeUniqueTags(tags, incoming));
    }
    onDraftChange("");
  }

  function handleInput(event: TargetedEvent<HTMLInputElement>): void {
    const value = event.currentTarget.value;
    if (value.includes(",")) {
      const parts = value.split(",");
      const remainder = parts.pop() ?? "";
      const incoming = parts.map((part) => part.trim()).filter(Boolean);
      if (incoming.length > 0) {
        onTagsChange(mergeUniqueTags(tags, incoming));
      }
      onDraftChange(remainder.trimStart());
      return;
    }
    onDraftChange(value);
  }

  function handleKeyDown(event: KeyboardEvent): void {
    if (event.key === "Enter" || event.key === ",") {
      if (draft.trim()) {
        event.preventDefault();
        commitRaw(draft);
      } else if (event.key === ",") {
        event.preventDefault();
      }
      return;
    }
    if (event.key === "Backspace" && draft === "" && tags.length > 0) {
      event.preventDefault();
      onTagsChange(tags.slice(0, -1));
    }
  }

  function handlePaste(event: ClipboardEvent): void {
    const pasted = event.clipboardData?.getData("text") ?? "";
    if (!pasted || (!pasted.includes(",") && !pasted.includes("\n"))) return;
    event.preventDefault();
    const combined = draft ? `${draft},${pasted}` : pasted;
    const incoming = combined
      .split(/[,\n]+/)
      .map((item) => item.trim())
      .filter(Boolean);
    if (incoming.length > 0) {
      onTagsChange(mergeUniqueTags(tags, incoming));
    }
    onDraftChange("");
  }

  function handleBlur(): void {
    if (draft.trim()) {
      commitRaw(draft);
    }
  }

  const pillClass = variant === "avoid" ? "tag-pill tag-pill-avoid" : "tag-pill";

  return (
    <div
      class="tag-pill-input"
      onClick={() => inputRef.current?.focus()}
    >
      {tags.map((tag, index) => (
        <span class={pillClass} key={`${tag.toLowerCase()}-${index}`}>
          <span class="tag-pill-text">{tag}</span>
          <button
            type="button"
            class="tag-pill-remove"
            aria-label={`Remove ${tag}`}
            onMouseDown={(event) => event.preventDefault()}
            onClick={(event) => {
              event.stopPropagation();
              onTagsChange(tags.filter((_, i) => i !== index));
            }}
          >
            ×
          </button>
        </span>
      ))}
      <input
        ref={inputRef}
        type="text"
        id={id}
        class="tag-pill-field"
        placeholder={tags.length > 0 ? "Add & press Enter…" : placeholder}
        value={draft}
        onInput={handleInput}
        onKeyDown={handleKeyDown}
        onPaste={handlePaste}
        onBlur={handleBlur}
      />
    </div>
  );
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
  const [prefs, setPrefs] = useState<PreferencesFormState>(emptyPreferencesForm);
  const [year, setYear] = useState<number | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [summaryOverride, setSummaryOverride] = useState<string | null>(null);
  const [summaryBusy, setSummaryBusy] = useState(false);
  const [saveBusy, setSaveBusy] = useState(false);
  const [openingBookId, setOpeningBookId] = useState<number | null>(null);

  const requestRef = useRef(0);
  const mountedRef = useRef(false);

  /** Adopt a freshly loaded profile and keep Discover's quick picks in sync. */
  function applyProfile(data: TasteProfileResponse): void {
    setProfile(data);
    setPrefs(preferencesToForm(data.preferences));
    setQuickPicksFromProfile(data);
    navCount.value = Number(data.stats?.total_books || 0);

    // Legacy loadProfile(): seed Discover's avoid-warnings from saved defaults
    // when the reader hasn't picked any this visit.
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

  async function handleSavePreferences(event: Event): Promise<void> {
    event.preventDefault();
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

      <div class="profile-layout">
        <div class="card">
          <h3>Reader Preferences</h3>
          <form
            id="profile-prefs-form"
            class="stack"
            onSubmit={(event) => void handleSavePreferences(event)}
          >
            <div class="field-group">
              <label class="field-label" for="pref-fav-tropes">
                All-Time Favorite Tropes
              </label>
              <TagPillInput
                id="pref-fav-tropes"
                tags={prefs.favoriteTropes}
                draft={prefs.favoriteTropesDraft}
                placeholder="enemies to lovers, slow burn, found family, grumpy x sunshine"
                onTagsChange={(nextTags) =>
                  setPrefs((current) => ({ ...current, favoriteTropes: nextTags }))
                }
                onDraftChange={(nextDraft) =>
                  setPrefs((current) => ({ ...current, favoriteTropesDraft: nextDraft }))
                }
              />
            </div>
            <div class="field-group">
              <label class="field-label" for="pref-avoid-tropes">
                Hard NOs / Avoid Tropes
              </label>
              <TagPillInput
                id="pref-avoid-tropes"
                variant="avoid"
                tags={prefs.avoidTropes}
                draft={prefs.avoidTropesDraft}
                placeholder="cheating, love triangle, cliffhanger ending, miscommunication"
                onTagsChange={(nextTags) =>
                  setPrefs((current) => ({ ...current, avoidTropes: nextTags }))
                }
                onDraftChange={(nextDraft) =>
                  setPrefs((current) => ({ ...current, avoidTropesDraft: nextDraft }))
                }
              />
            </div>
            <div class="field-group">
              <label class="field-label">Default Content Warnings to Avoid</label>
              <div id="pref-warning-chips" class="trope-group-row">
                {CONTENT_WARNINGS.map((warning) => (
                  <button
                    type="button"
                    key={warning}
                    class={warningSet.has(warning) ? "chip avoid-selected" : "chip"}
                    aria-pressed={warningSet.has(warning) ? "true" : "false"}
                    onClick={() => toggleWarning(warning)}
                  >
                    {warning}
                  </button>
                ))}
              </div>
            </div>
            <div class="field-group">
              <label class="field-label" for="pref-fav-authors">
                Auto-Buy / Favorite Authors
              </label>
              <TagPillInput
                id="pref-fav-authors"
                tags={prefs.favoriteAuthors}
                draft={prefs.favoriteAuthorsDraft}
                placeholder="Emily Henry, Taylor Jenkins Reid, Brandon Sanderson"
                onTagsChange={(nextTags) =>
                  setPrefs((current) => ({ ...current, favoriteAuthors: nextTags }))
                }
                onDraftChange={(nextDraft) =>
                  setPrefs((current) => ({ ...current, favoriteAuthorsDraft: nextDraft }))
                }
              />
            </div>
            <div class="two-col">
              <div class="field-group">
                <label class="field-label" for="pref-spice">
                  Default Spice Preference
                </label>
                <select
                  id="pref-spice"
                  value={prefs.preferredSpice}
                  onChange={(event) =>
                    setPrefs((current) => ({
                      ...current,
                      preferredSpice: event.currentTarget.value,
                    }))
                  }
                >
                  {SPICE_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
              <div class="field-group">
                <label class="field-label" for="pref-length">
                  Preferred Length
                </label>
                <select
                  id="pref-length"
                  value={prefs.preferredLength}
                  onChange={(event) =>
                    setPrefs((current) => ({
                      ...current,
                      preferredLength: event.currentTarget.value,
                    }))
                  }
                >
                  {LENGTH_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </div>
            </div>
            <div class="field-group">
              <label class="field-label" for="pref-pacing">
                Preferred Pacing
              </label>
              <select
                id="pref-pacing"
                value={prefs.preferredPacing}
                onChange={(event) =>
                  setPrefs((current) => ({
                    ...current,
                    preferredPacing: event.currentTarget.value,
                  }))
                }
              >
                {PACING_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </div>
            <div class="field-group">
              <label class="field-label" for="pref-notes">
                Extra Notes for Recommendations
              </label>
              <textarea
                id="pref-notes"
                class="profile-notes-textarea"
                rows={5}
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
            <button type="submit" class="btn btn-primary" disabled={saveBusy}>
              Save Preferences
            </button>
          </form>
        </div>

        <div class="stack">
          <div class="card">
            <h3>Top Authors From Your History</h3>
            <div class="pill-list" id="profile-top-authors" style="margin-top:0.6rem;">
              {topAuthors.length > 0 ? (
                topAuthors.map((author) => (
                  <span class="mini-pill" key={author.author}>
                    {author.author} ({author.count}
                    {author.avg_rating ? ` · ${author.avg_rating}★` : ""})
                  </span>
                ))
              ) : (
                <span class="small muted">
                  Import your reading history to see your top authors.
                </span>
              )}
            </div>
          </div>

          <div class="card">
            <h3>Frequent Genres &amp; Shelves</h3>
            <div class="pill-list" id="profile-top-genres" style="margin-top:0.6rem;">
              {topGenres.length > 0 ? (
                topGenres.map((genre) => (
                  <span class="mini-pill" key={genre.name}>
                    {genre.name} ({genre.count})
                  </span>
                ))
              ) : (
                <span class="small muted">
                  Genres &amp; shelves will appear as you import or add books.
                </span>
              )}
            </div>
          </div>

          <div class="card">
            <h3>{hasRatedLovedBooks ? "Books You Loved" : "Recently Read"}</h3>
            {!hasRatedLovedBooks && lovedBooks.length > 0 ? (
              <p class="small muted loved-books-subtitle">
                Star your favorites 4–5★ to curate your Loved Books
              </p>
            ) : null}
            <ul id="profile-loved-books" class="compact-list">
              {lovedBooks.length > 0 ? (
                lovedBooks.slice(0, 10).map((book) => {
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
                        onClick={() => void handleOpenBook(book.id, book.title)}
                      >
                        <span class="compact-list-main">
                          <strong>{book.title}</strong>{" "}
                          <span class="muted">by {book.author || "Unknown"}</span>
                        </span>
                        <span class="compact-list-meta">
                          {stars ? <span class="compact-list-stars">{stars}</span> : null}
                          <span class="compact-list-chevron" aria-hidden="true">
                            ›
                          </span>
                        </span>
                      </button>
                    </li>
                  );
                })
              ) : (
                <li class="muted">No rated or read books yet.</li>
              )}
            </ul>
          </div>
        </div>
      </div>
    </section>
  );
}

export default ProfileView;
