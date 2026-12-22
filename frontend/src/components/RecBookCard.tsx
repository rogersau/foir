/**
 * Recommendation card used by both Find a Book (`renderRecCardHtml` /
 * `wireRecCard`) and Mood Swipe's top matches (`renderSwipeMatchCardHtml` /
 * `wireSwipeMatchCard`).
 *
 * Visual structure, CSS classes, ids, and data attributes match the legacy
 * renderers. Interactive pieces are real Preact components now:
 * - the blurb clamp is local state (`wireBlurbToggle`),
 * - shelf saves default to `saveRecommendationToShelf` unless a callback is
 *   supplied by the view,
 * - verified download sources render exactly like `buildRecSourcesHtml`,
 *   with the legacy EPUB grab panel embedded underneath.
 */

import type { ComponentChildren } from "preact";
import { useState } from "preact/hooks";

import type { Recommendation } from "../api/types";
import {
  formatSeriesPos,
  formatSpiceDots,
  formatSpiceLabel,
} from "../lib/format";
import {
  lastRecommendationId,
  saveRecommendationToShelf,
} from "../state/discover";
import { showToast } from "../state/app";
import { swipeMatchRecommendationId } from "../state/swipe";
import BookCover from "./BookCover";
import EpubGrabPanel from "./EpubGrabPanel";
import FormattedBlurb from "./FormattedBlurb";

export type RecBookCardVariant = "discover" | "swipe";
export type RecBookCardShelf =
  | "to-read"
  | "read"
  | "currently-reading"
  | "dismissed";

export interface RecBookCardProps {
  book: Recommendation;
  index: number;
  variant?: RecBookCardVariant;
  /** Renders the `✦ Top Match for Tonight` flag (swipe results, first card). */
  isTopPick?: boolean;
  onSaveShelf?: (shelf: RecBookCardShelf) => Promise<void> | void;
}

/** Extra fields the server may include on enriched recommendation payloads. */
interface RecommendationExtras {
  series_name?: string | null;
  series_position?: number | null;
  spice_level?: string | number | null;
  rating?: number | null;
}

function errorText(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return "Something went wrong.";
}

const BLURB_PREVIEW_CHARS = 165;

/**
 * Truncate a blurb on a clean word boundary and strip trailing punctuation
 * before appending `…`, preventing mid-word hyphen cuts (`im-...`) and
 * double-dots (`....`).
 */
export function truncateBlurb(
  raw: string | null | undefined,
  maxChars = BLURB_PREVIEW_CHARS,
): { full: string; preview: string; isLong: boolean } {
  const full = (raw || "").trim().replace(/\.{4,}/g, "…");
  if (!full) return { full: "", preview: "", isLong: false };

  const flat = full.replace(/\s+/g, " ");
  const hasManyLines = full.split(/\r?\n/).length > 4;
  if (flat.length <= maxChars && !hasManyLines) {
    return { full, preview: full, isLong: false };
  }
  if (flat.length <= maxChars) {
    return { full, preview: flat, isLong: true };
  }

  let slice = flat.slice(0, maxChars);
  if (!/\s/.test(flat.charAt(maxChars))) {
    const lastSpace = slice.lastIndexOf(" ");
    if (lastSpace > Math.floor(maxChars * 0.5)) {
      slice = slice.slice(0, lastSpace);
    }
  }
  slice = slice.replace(/[\s.,;:\-–—…]+$/, "");
  return {
    full,
    preview: `${slice}…`,
    isLong: true,
  };
}

/** `buildRecSubmetaHtml`: year, pages, series, spice, rating (+ genuine exceptions). */
function RecSubmeta({ book }: { book: Recommendation }) {
  const extras = book as Recommendation & RecommendationExtras;
  const bits: ComponentChildren[] = [];
  const currentYear = new Date().getFullYear();

  const seriesName = (extras.series_name || "").trim();
  if (seriesName) {
    const position = formatSeriesPos(extras.series_position);
    bits.push(position ? `${seriesName} ${position}` : seriesName);
  }
  if (book.published_year) {
    if (book.published_year > currentYear) {
      bits.push(
        <span class="verified-tag">Upcoming · {book.published_year}</span>,
      );
    } else {
      bits.push(`${book.published_year}`);
    }
  }
  if (book.page_count) bits.push(`${book.page_count} pp`);

  const spiceDots = formatSpiceDots(extras.spice_level);
  if (spiceDots) {
    bits.push(
      <span class="dj-spice-dots" title={formatSpiceLabel(extras.spice_level)}>
        {spiceDots}
      </span>,
    );
  }
  if (typeof extras.rating === "number" && extras.rating > 0) {
    bits.push(`★ ${extras.rating}`);
  }

  if (!book.verified) {
    bits.push(
      book.enriching ? (
        <span>Verifying…</span>
      ) : (
        <span
          class="unverified-tag"
          title="Could not confirm this title and author in book catalogs — double-check before downloading."
        >
          Unverified title
        </span>
      ),
    );
  }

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

function shelfButtonLabel(shelf: RecBookCardShelf, saved: boolean): string {
  if (saved) {
    if (shelf === "to-read") return "✓ On TBR";
    if (shelf === "currently-reading") return "✓ Reading";
    if (shelf === "read") return "✓ Read";
    return "✓ Dismissed";
  }
  if (shelf === "to-read") return "+ Save to TBR";
  if (shelf === "currently-reading") return "Start Reading";
  if (shelf === "read") return "Already Read";
  return "Not for Me";
}

export function RecBookCard({
  book,
  index,
  variant = "discover",
  isTopPick = false,
  onSaveShelf,
}: RecBookCardProps) {
  const [blurbExpanded, setBlurbExpanded] = useState(false);
  const [savedShelf, setSavedShelf] = useState<RecBookCardShelf | null>(null);
  const [savingShelf, setSavingShelf] = useState<RecBookCardShelf | null>(null);

  const blurb = truncateBlurb(book.description);
  const blurbId =
    variant === "swipe" ? `swipe-rec-blurb-${index}` : `rec-blurb-${index}`;

  const tropes = (book.matched_tropes || []).map((trope, tropeIndex) => (
    <span key={`${trope}-${tropeIndex}`} class="mini-pill">
      {trope}
    </span>
  ));

  const friendLovedLabel =
    (book.friend_loved_label || "").trim() ||
    ((book.friend_loved_count ?? 0) > 0
      ? `Loved by ${book.friend_loved_count} friend${
          book.friend_loved_count === 1 ? "" : "s"
        }`
      : "");

  const allSources = Array.isArray(book.sources) ? book.sources : [];
  const epubSources = allSources.filter((source) => source.can_send_to_kindle);
  const linkSources = allSources.filter((source) => !source.can_send_to_kindle);
  const promoteSaveToTbr = !book.enriching && epubSources.length === 0;

  const handleSave = async (shelf: RecBookCardShelf): Promise<void> => {
    if (savingShelf !== null) return;
    setSavingShelf(shelf);

    try {
      if (onSaveShelf) {
        await Promise.resolve(onSaveShelf(shelf));
      } else {
        const saved = await saveRecommendationToShelf(book, shelf, {
          recommendationId:
            variant === "swipe"
              ? swipeMatchRecommendationId.value
              : lastRecommendationId.value,
          sourceOrigin: variant === "swipe" ? "mood-swipe" : "recommendation",
        });
        if (!saved) return;
      }
      setSavedShelf(shelf);
    } catch (err) {
      showToast(errorText(err), true);
    } finally {
      setSavingShelf(null);
    }
  };

  const cardClasses = ["rec-card"];
  if (book.enriching) cardClasses.push("is-enriching");
  if (isTopPick) cardClasses.push("is-top-match");

  const extras = book as Recommendation & RecommendationExtras;
  const sourceSlot = book.enriching ? (
    <div class="rec-sources-pending">
      Checking catalog &amp; download sources…
    </div>
  ) : epubSources.length > 0 ? (
    <EpubGrabPanel
      book={{
        title: book.title,
        author: book.author,
        isbn: book.isbn,
        published_year: book.published_year,
        page_count: book.page_count,
        cover_url: book.cover_url,
        series_name: extras.series_name,
        series_position: extras.series_position,
      }}
      sources={linkSources}
      compact
    />
  ) : linkSources.length > 0 ? (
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
  ) : null;

  return (
    <article
      class={cardClasses.join(" ")}
      data-rec-idx={variant === "discover" ? index : undefined}
      data-swipe-rec-idx={variant === "swipe" ? index : undefined}
      data-blurb-toggled={blurbExpanded ? "1" : undefined}
    >
      {isTopPick ? (
        <div class="swipe-top-pick-badge">✦ Top Match for Tonight</div>
      ) : null}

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
          {friendLovedLabel ? (
            <div class="friend-loved-badge">★ {friendLovedLabel}</div>
          ) : null}
          <RecSubmeta book={book} />
          <div class="pill-list" style={{ marginTop: "0.5rem" }}>
            {tropes}
          </div>
        </div>
      </div>

      <div class="rec-blurb-slot">
        {blurb.full ? (
          <div class="rec-blurb-wrap">
            <div class="blurb-label">Blurb</div>
            <p class="rec-desc" id={blurbId}>
              <FormattedBlurb
                text={blurbExpanded || !blurb.isLong ? blurb.full : blurb.preview}
              />
            </p>
            {blurb.isLong ? (
              <button
                type="button"
                class="link-btn blurb-toggle-btn"
                data-target={blurbId}
                aria-expanded={blurbExpanded ? "true" : "false"}
                onClick={() => setBlurbExpanded((expanded) => !expanded)}
              >
                {blurbExpanded ? "Show less ▴" : "Read full blurb ▾"}
              </button>
            ) : null}
          </div>
        ) : null}
      </div>

      {book.reason ? <div class="rec-reason">{book.reason}</div> : null}

      <div class="rec-card-footer">
        <div
          class="rec-sources-slot"
          data-wired={book.enriching ? "0" : "1"}
        >
          {sourceSlot}
        </div>

        <div class="shelf-actions">
          <button
            type="button"
            class={
              promoteSaveToTbr
                ? "btn btn-primary btn-sm save-shelf-btn"
                : "btn btn-secondary btn-sm save-shelf-btn"
            }
            data-idx={index}
            data-shelf="to-read"
            disabled={savingShelf !== null || savedShelf === "to-read"}
            onClick={() => {
              void handleSave("to-read");
            }}
          >
            {shelfButtonLabel("to-read", savedShelf === "to-read")}
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm save-shelf-btn"
            data-idx={index}
            data-shelf="currently-reading"
            disabled={savingShelf !== null || savedShelf === "currently-reading"}
            onClick={() => {
              void handleSave("currently-reading");
            }}
          >
            {shelfButtonLabel(
              "currently-reading",
              savedShelf === "currently-reading",
            )}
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
            {shelfButtonLabel("read", savedShelf === "read")}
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
            {shelfButtonLabel("dismissed", savedShelf === "dismissed")}
          </button>
        </div>
      </div>
    </article>
  );
}

export default RecBookCard;
