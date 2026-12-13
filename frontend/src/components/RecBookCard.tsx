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

import { Fragment } from "preact";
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

/** `buildRecSubmetaHtml`: year, pages, verified state (+ optional rich extras). */
function RecSubmeta({ book }: { book: Recommendation }) {
  const extras = book as Recommendation & RecommendationExtras;
  const bits: ComponentChildren[] = [];

  const seriesName = (extras.series_name || "").trim();
  if (seriesName) {
    const position = formatSeriesPos(extras.series_position);
    bits.push(position ? `${seriesName} ${position}` : seriesName);
  }
  if (book.published_year) bits.push(`${book.published_year}`);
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

  if (book.verified) {
    bits.push(<span class="verified-tag">✓ Published</span>);
  } else if (book.enriching) {
    bits.push(<span>Verifying…</span>);
  }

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

function shelfButtonLabel(shelf: RecBookCardShelf, saved: boolean): string {
  if (saved) return shelf === "dismissed" ? "✓ Dismissed" : "✓ Saved";
  if (shelf === "to-read") return "+ Save to TBR";
  if (shelf === "read") return "Already Read";
  if (shelf === "dismissed") return "Not for Me";
  return "Currently Reading";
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

  const descText = (book.description || "").trim();
  const isLongDesc = descText.length > 190;
  const blurbId =
    variant === "swipe" ? `swipe-rec-blurb-${index}` : `rec-blurb-${index}`;

  const tropes = (book.matched_tropes || []).map((trope, tropeIndex) => (
    <span key={`${trope}-${tropeIndex}`} class="mini-pill">
      {trope}
    </span>
  ));

  const allSources = Array.isArray(book.sources) ? book.sources : [];
  const epubSources = allSources.filter((source) => source.can_send_to_kindle);
  const linkSources = allSources.filter((source) => !source.can_send_to_kindle);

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
          <RecSubmeta book={book} />
          <div class="pill-list" style={{ marginTop: "0.5rem" }}>
            {tropes}
          </div>
        </div>
      </div>

      <div class="rec-blurb-slot">
        {descText ? (
          <div class="rec-blurb-wrap">
            <div class="blurb-label">Blurb</div>
            <p
              class={
                isLongDesc && !blurbExpanded ? "rec-desc clamped" : "rec-desc"
              }
              id={blurbId}
            >
              {descText}
            </p>
            {isLongDesc ? (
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

      <div
        class="rec-sources-slot"
        data-wired={book.enriching ? "0" : "1"}
      >
        {sourceSlot}
      </div>

      <div class="shelf-actions">
        <button
          type="button"
          class="btn btn-primary btn-sm save-shelf-btn"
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
          data-shelf="currently-reading"
          disabled={savingShelf !== null || savedShelf === "currently-reading"}
          onClick={() => {
            void handleSave("currently-reading");
          }}
        >
          {shelfButtonLabel("currently-reading", savedShelf === "currently-reading")}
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
    </article>
  );
}

export default RecBookCard;
