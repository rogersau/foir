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
  TasteProfilePreferences,
  TasteProfileResponse,
  YearInReview,
} from "../api/types";
import { CONTENT_WARNINGS } from "../lib/constants";
import { splitCsv } from "../lib/format";
import {
  activeTab,
  latestProfile,
  navCount,
  readerSettings,
  restoreGiftCard,
  showToast,
  switchTab,
} from "../state/app";
import {
  selectedWarnings,
  setQuickPicksFromProfile,
} from "../state/discover";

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

/**
 * Raw text drafts for the comma-separated fields, so typing (and trailing
 * commas) is never rewritten until Save — exactly like the uncontrolled legacy
 * form.
 */
interface PreferencesFormState {
  favoriteTropes: string;
  avoidTropes: string;
  avoidWarnings: string[];
  favoriteAuthors: string;
  preferredSpice: string;
  preferredPacing: string;
  preferredLength: string;
  extraNotes: string;
}

function emptyPreferencesForm(): PreferencesFormState {
  return {
    favoriteTropes: "",
    avoidTropes: "",
    avoidWarnings: [],
    favoriteAuthors: "",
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
    favoriteTropes: normalized.favorite_tropes.join(", "),
    avoidTropes: normalized.avoid_tropes.join(", "),
    avoidWarnings: normalized.avoid_warnings,
    favoriteAuthors: normalized.favorite_authors.join(", "),
    preferredSpice: normalized.preferred_spice,
    preferredPacing: normalized.preferred_pacing,
    preferredLength: normalized.preferred_length,
    extraNotes: normalized.extra_notes,
  };
}

function formToPreferences(form: PreferencesFormState): TasteProfilePreferences {
  return {
    favorite_tropes: splitCsv(form.favoriteTropes),
    avoid_tropes: splitCsv(form.avoidTropes),
    avoid_warnings: form.avoidWarnings,
    favorite_authors: splitCsv(form.favoriteAuthors),
    preferred_spice: form.preferredSpice || "any",
    preferred_pacing: form.preferredPacing || "any",
    preferred_length: form.preferredLength || "any",
    extra_notes: form.extraNotes.trim(),
  };
}

/* ------------------------------------------------------------------ */
/* Year in Review                                                       */
/* ------------------------------------------------------------------ */

interface YearInReviewCardProps {
  yir: YearInReview | null;
  selectedYear: number | null;
  onYearChange: (year: number) => void;
}

function YearInReviewCard({ yir, selectedYear, onYearChange }: YearInReviewCardProps) {
  const years =
    yir && yir.available_years?.length ? yir.available_years : yir ? [yir.year] : [];
  const yearValue = selectedYear ?? yir?.year ?? "";

  const topAuthorStr = yir?.top_author
    ? `${yir.top_author.author} (${yir.top_author.count})`
    : "—";

  const monthly = yir?.monthly ?? [];
  const maxCount = Math.max(1, ...monthly.map((month) => month.count));
  const hallOfFame = yir?.hall_of_fame ?? [];

  return (
    <div class="card year-review-card" id="year-review-card">
      <div class="row-between" style="margin-bottom: 1rem;">
        <div>
          <div class="eyebrow">Annual Reading Ledger</div>
          <h3 id="yir-title">{yir ? `${yir.year} Year in Review` : "Year in Review"}</h3>
        </div>
        <select
          id="yir-year-select"
          style="width: auto;"
          value={yearValue}
          disabled={!yir}
          aria-label="Year in review"
          onChange={(event: TargetedEvent<HTMLSelectElement>) => {
            const next = Number(event.currentTarget.value);
            if (Number.isFinite(next) && next > 0) onYearChange(next);
          }}
        >
          {years.map((year) => (
            <option key={year} value={year}>
              {year}
            </option>
          ))}
        </select>
      </div>

      <div class="yir-metrics" id="yir-metrics">
        {yir ? (
          <>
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
          </>
        ) : null}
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
          {!yir ? null : hallOfFame.length > 0 ? (
            hallOfFame.map((book) => (
              <div class="hof-item" key={book.id}>
                <div class="hof-mini-cover">
                  {book.cover_url ? (
                    <img src={book.cover_url} alt={book.title} loading="lazy" />
                  ) : (
                    "★"
                  )}
                </div>
                <div style="min-width:0;">
                  <div style="font-weight:600; font-size:0.9rem; line-height:1.2;">
                    {book.title}
                  </div>
                  <div class="small muted">{book.author || ""}</div>
                </div>
              </div>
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
    if (!sharedProfile || year !== null) return;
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
    requestRef.current += 1;
    setLoading(false);
    setSaveBusy(true);
    try {
      const updated = await apiClient.profile.savePreferences(payload);
      applyProfile(updated);
      setYear(updated.year_in_review?.year ?? null);
      selectedWarnings.value = new Set(payload.avoid_warnings);
      showToast("Taste preferences saved!");
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setSaveBusy(false);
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
  const dnaLabel = readerName
    ? `Ex Libris · ${readerName}'s Reading DNA`
    : "Ex Libris · Your Reading DNA";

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
        <div class="header-actions">
          <button
            type="button"
            class={giftVisible ? "btn btn-ghost" : "btn btn-ghost hidden"}
            id="show-gift-again-btn"
            onClick={handleShowGiftNote}
          >
            Read Dedication Note
          </button>
          <button
            type="button"
            class="btn btn-secondary"
            id="refresh-dna-btn"
            aria-label="Refresh AI Taste Summary"
            disabled={summaryBusy}
            onClick={() => void handleRefreshSummary()}
          >
            {summaryBusy ? "Generating..." : "✦ Refresh Reading DNA"}
          </button>
        </div>
      </div>

      <div class="dna-card">
        <div class="dna-label" id="dna-label">
          {dnaLabel}
        </div>
        <p id="dna-summary" class="dna-text">
          {dnaSummary}
        </p>
      </div>

      <div class="stats-grid" id="profile-stats">
        {stats ? (
          <>
            <div class="stat-tile">
              <div class="stat-value">{stats.read}</div>
              <div class="stat-label">Books Read</div>
            </div>
            <div class="stat-tile">
              <div class="stat-value">{stats.to_read}</div>
              <div class="stat-label">To Be Read</div>
            </div>
            <div class="stat-tile">
              <div class="stat-value">{stats.currently_reading}</div>
              <div class="stat-label">Reading Now</div>
            </div>
            <div class="stat-tile">
              <div class="stat-value">{stats.avg_rating ?? "—"}</div>
              <div class="stat-label">Avg Star Rating</div>
            </div>
          </>
        ) : null}
      </div>

      <YearInReviewCard yir={yir} selectedYear={year} onYearChange={setYear} />

      <div class="profile-layout">
        <div class="card">
          <h3>Reader Preferences</h3>
          <form
            id="profile-prefs-form"
            class="stack"
            onSubmit={(event) => void handleSavePreferences(event)}
          >
            <div class="field-group">
              <label class="field-label">
                All-Time Favorite Tropes (comma-separated)
              </label>
              <input
                type="text"
                id="pref-fav-tropes"
                placeholder="enemies to lovers, slow burn, found family, grumpy x sunshine"
                value={prefs.favoriteTropes}
                onInput={(event) =>
                  setPrefs((current) => ({
                    ...current,
                    favoriteTropes: event.currentTarget.value,
                  }))
                }
              />
            </div>
            <div class="field-group">
              <label class="field-label">
                Hard NOs / Avoid Tropes (comma-separated)
              </label>
              <input
                type="text"
                id="pref-avoid-tropes"
                placeholder="cheating, love triangle, cliffhanger ending, miscommunication"
                value={prefs.avoidTropes}
                onInput={(event) =>
                  setPrefs((current) => ({
                    ...current,
                    avoidTropes: event.currentTarget.value,
                  }))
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
              <label class="field-label">
                Auto-Buy / Favorite Authors (comma-separated)
              </label>
              <input
                type="text"
                id="pref-fav-authors"
                placeholder="Emily Henry, Taylor Jenkins Reid, Brandon Sanderson"
                value={prefs.favoriteAuthors}
                onInput={(event) =>
                  setPrefs((current) => ({
                    ...current,
                    favoriteAuthors: event.currentTarget.value,
                  }))
                }
              />
            </div>
            <div class="two-col">
              <div class="field-group">
                <label class="field-label">Default Spice Preference</label>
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
                <label class="field-label">Preferred Length</label>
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
              <label class="field-label">Preferred Pacing</label>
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
              <label class="field-label">Extra Notes for Recommendations</label>
              <textarea
                id="pref-notes"
                rows={3}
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
            <h3>Books You Loved</h3>
            <ul id="profile-loved-books" class="compact-list">
              {lovedBooks.length > 0 ? (
                lovedBooks.slice(0, 10).map((book) => (
                  <li key={book.id}>
                    <span>
                      <strong>{book.title}</strong>{" "}
                      <span class="muted">by {book.author || "Unknown"}</span>
                    </span>
                    <span>
                      {book.rating ? "★".repeat(book.rating) : ""}
                    </span>
                  </li>
                ))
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
