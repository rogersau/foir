/**
 * Mood Swipe home view (Wave 4a).
 *
 * A faithful Preact port of the legacy `#tab-swipe` section in
 * `app/static/index.html` plus `initMoodSwipe()` / `renderSwipeDeck()` /
 * `renderSwipeRadar()` / `renderSynthesizedMoodResult()` in
 * `app/static/app.js` (roughly lines 496–6195).
 *
 * All state lives in `state/swipe.ts` and `state/app.ts`; this view only:
 * - binds signals to the exact legacy markup/ids/classes,
 * - owns the local gesture + fly-out animation (the legacy DOM wiring),
 * - owns small ephemeral UI state (edit panel, liked drawer, save label),
 * - performs the two legacy in-place mutations of the synthesized profile
 *   when a summary trope is removed (the backend re-reads the profile when
 *   saving the mood, so cloning the signal is the equivalent write).
 *
 * The dust-jacket cover, cloth fallback, and recommendation cards are the
 * shared Wave 3 components (`BookCover`, `RecBookCard`).
 */

import { Fragment } from "preact";
import type { TargetedMouseEvent, TargetedPointerEvent } from "preact";
import { createPortal } from "preact/compat";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../api/client";
import type { DiscoveryDial, SwipeCard, SwipeMode } from "../api/types";
import BookCover from "../components/BookCover";
import FormattedBlurb, { stripInlineMarkdown } from "../components/FormattedBlurb";
import RecBookCard from "../components/RecBookCard";
import { MAX_AUTO_DOOM_SCROLL_BATCHES, SWIPE_MIN_VOTES } from "../lib/constants";
import { formatSpiceDots, formatSpiceLabel, toRoman } from "../lib/format";
import {
  activeTab,
  clipping,
  clippingDismissed,
  dismissClippingCard,
  dismissGiftCard,
  giftDismissed,
  loadRandomClipping,
  openBookDetail,
  readerSettings,
  showToast,
} from "../state/app";
import { books, currentlyReadingBooks } from "../state/shelves";
import {
  activeSwipeCard,
  autoLoadMoreSwipeMatches,
  clearBookHangover,
  closeTbrShortlist,
  commitSwipe,
  computeCardMatchPct,
  ensureSwipeDeckLoaded,
  isSwipeCardSavedToTbr,
  loadMoreSwipeMatches,
  markSwipeCardAsRead,
  openTbrShortlist,
  peekSwipeCard,
  pickRandomFromTbrShortlist,
  resetSwipeSession,
  runSwipeSynthesize,
  saveSwipeCardToTbr,
  saveSynthesizedMood,
  setSwipeDiscoveryDial,
  setSwipeMode,
  startReadingTbrCard,
  stopSwipeMatchPolling,
  swipeBlindDate,
  swipeCalibrationPulse,
  swipeCanReveal,
  swipeCardFlipped,
  swipeDiscoveryDial,
  swipeHangoverBook,
  swipeHistory,
  swipeIndex,
  swipeLikedOrSuper,
  swipeLoading,
  swipeMatchAutoBatches,
  swipeMatchBatchCount,
  swipeMatchElapsedText,
  swipeMatchEnriching,
  swipeMatchError,
  swipeMatchExhausted,
  swipeMatchJob,
  swipeMatchLoading,
  swipeMatchLoadingMore,
  swipeMatchName,
  swipeMatchRecs,
  swipeMatchStatus,
  swipeMode,
  swipeMoodLength,
  swipeMoodLockPct,
  swipeMoodPrompt,
  swipeMoodSpice,
  swipePinnedTropes,
  swipePrefetching,
  swipeSynthesized,
  swipeSynthesizing,
  swipeTbrPickedCard,
  swipeTbrShortlistOpen,
  swipeTotalDecisions,
  swipeTropePrefs,
  swipeVetoedTropes,
  swipeVotes,
  swipeWarning,
  toggleActiveCardFlip,
  toggleSwipeBlindDate,
  toggleSwipeTrope,
  undoLastSwipe,
  vetoSwipeTrope,
  type SwipeHistoryDecision,
  type SwipeHistoryEntry,
  type SwipeTropePreference,
} from "../state/swipe";

/* ------------------------------------------------------------------ */
/* Constants & small helpers                                            */
/* ------------------------------------------------------------------ */

const FLIP_HINT_FRONT = "↻ Tap cover for blurb";
const FLIP_HINT_BACK = "↻ Tap for front cover";

const DEFAULT_BLURB =
  "No extra synopsis available — go with your gut on the vibe and tropes below!";
const DEFAULT_MOOD_NAME = "Tonight's Book Mood";
const DEFAULT_VIBE_SUMMARY =
  "Here's the reading mood we picked up from your swipes.";

const SWIPE_FLY_MS = 210;
const DRAG_COMMIT_X = 85;
const DRAG_COMMIT_Y = 82;

const DISCOVERY_DIAL_OPTIONS: ReadonlyArray<{ value: DiscoveryDial; label: string }> = [
  { value: "comfort", label: "Comfort Hits" },
  { value: "balanced", label: "Balanced" },
  { value: "hidden_gems", label: "Hidden Gems" },
];

type TropeChipState = "neutral" | "pinned" | "vetoed";

function tropeChipState(
  prefs: Record<string, SwipeTropePreference>,
  trope: string,
): TropeChipState {
  if (prefs[trope] === "boost") return "pinned";
  if (prefs[trope] === "avoid") return "vetoed";
  return "neutral";
}

function tropeChipAria(trope: string, state: TropeChipState): string {
  if (state === "pinned") return `${trope}: locked in. Tap to skip instead.`;
  if (state === "vetoed") return `${trope}: skipped. Tap to clear.`;
  return `${trope}. Tap to lock in this trope.`;
}

function isDistinctQuote(quote: string, blurb: string): boolean {
  const q = quote
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
  if (!q) return false;
  const b = blurb
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
  if (!b) return true;
  return !b.includes(q) && !q.includes(b);
}

function formatSpiceDetail(spice: string | null | undefined): string {
  const label = formatSpiceLabel(spice);
  if (!label) return "";
  const dots = formatSpiceDots(spice);
  const s = String(spice || "").toLowerCase();
  if (s.includes("none") || s.includes("closed")) {
    return "Closed door · sweet romance, nothing explicit";
  }
  if (s.includes("mild") || s.includes("fade")) {
    return `Mild spice (${dots}) · slow tension & fade-to-black`;
  }
  if (s.includes("high") || s.includes("spicy")) {
    return `High spice (${dots}) · very steamy & explicit`;
  }
  if (s.includes("medium") || s.includes("open")) {
    return `Open door (${dots}) · explicit romance scenes`;
  }
  return dots ? `${label} (${dots})` : label;
}

function formatReadingTime(pageCount: number | null | undefined): string {
  if (!pageCount || pageCount <= 0) return "";
  const hours = pageCount / 45;
  if (hours < 1) {
    const mins = Math.max(20, Math.round(hours * 60));
    return `~${mins} min read (${pageCount} pp)`;
  }
  const low = Math.max(1, Math.floor(hours));
  const high = Math.ceil(hours);
  if (low === high || hours < 2) {
    const rounded = Math.max(1, Math.round(hours));
    return `~${rounded} hr${rounded === 1 ? "" : "s"} (${pageCount} pp)`;
  }
  return `~${low}–${high} hrs (${pageCount} pp)`;
}

function seriesCommitmentText(card: SwipeCard): string {
  const statusRaw = (card.series_status || "").trim();
  const status = statusRaw.toLowerCase();
  if (card.series_name) {
    let pos = "";
    if (card.series_position !== null && card.series_position !== undefined) {
      const numeric = Number(card.series_position);
      if (Number.isFinite(numeric) && numeric > 0) {
        pos = ` #${Number.isInteger(numeric) ? numeric : card.series_position}`;
      }
    }
    let total = "";
    if (card.series_total !== null && card.series_total !== undefined) {
      const numericTotal = Number(card.series_total);
      if (Number.isFinite(numericTotal) && numericTotal > 0) {
        total = ` of ${numericTotal}`;
      }
    }
    let suffix = "";
    if (status === "complete" || status === "completed" || status === "finished") {
      suffix = " · Complete";
    } else if (status === "ongoing" || status === "in_progress" || status === "in progress") {
      suffix = " · Ongoing";
    } else if (statusRaw && status !== "standalone") {
      suffix = ` · ${statusRaw}`;
    }
    return `Series${pos}${total}${suffix}`;
  }
  if (status === "standalone") return "Standalone";
  return "";
}

function SwipeCommitmentStrip({ card }: { card: SwipeCard }) {
  const commitment = seriesCommitmentText(card);
  const readingMeta = card.page_count
    ? `~${Math.max(1, Math.round(card.page_count / 50))}h`
    : "";
  const spiceLabel = formatSpiceLabel(card.spice_level);
  const closedDoor = spiceLabel === "Closed door";
  const friendLovedLabel = (card.friend_loved_label || "").trim();

  if (!commitment && !readingMeta && !spiceLabel && !friendLovedLabel) {
    return null;
  }

  return (
    <div class="swipe-commitment-strip">
      {friendLovedLabel ? (
        <span
          class="swipe-friend-badge"
          title="Loved by readers in your circle"
        >
          ★ {friendLovedLabel}
        </span>
      ) : null}
      {commitment ? (
        <span
          class="swipe-commitment-badge"
          title={card.series_name ? `${card.series_name} · ${commitment}` : commitment}
        >
          {commitment}
        </span>
      ) : null}
      {readingMeta ? (
        <span
          class="swipe-commitment-item"
          title={card.page_count ? `${card.page_count} pages` : undefined}
        >
          {readingMeta}
        </span>
      ) : null}
      {spiceLabel ? (
        <span
          class="dj-spice-pill"
          title={`Spice level: ${spiceLabel}`}
          aria-label={`Spice level: ${spiceLabel}`}
        >
          {closedDoor ? null : <span aria-hidden="true">🌶️</span>}
          <span>{spiceLabel}</span>
        </span>
      ) : null}
    </div>
  );
}

/**
 * Track where append batches start so the feed can show the legacy
 * `Page II · More matches` divider. Boundaries are recorded when the batch
 * counter grows and the recommendation list actually got longer.
 */
function useRecBatchBoundaries(recsLength: number, batchCount: number): number[] {
  const [boundaries, setBoundaries] = useState<number[]>([]);
  const prevRef = useRef({ length: 0, batch: 1 });

  useEffect(() => {
    if (batchCount <= 1) {
      prevRef.current = { length: recsLength, batch: 1 };
      setBoundaries((current) => (current.length ? [] : current));
      return;
    }

    const prev = prevRef.current;
    if (batchCount > prev.batch) {
      if (recsLength > prev.length && prev.length > 0) {
        setBoundaries((current) =>
          current.includes(prev.length) ? current : [...current, prev.length],
        );
      }
      prevRef.current = { length: recsLength, batch: batchCount };
    } else if (recsLength < prev.length) {
      prevRef.current = { length: recsLength, batch: batchCount };
      setBoundaries([]);
    } else {
      prevRef.current = { length: recsLength, batch: prev.batch };
    }
  }, [recsLength, batchCount]);

  return boundaries;
}

/* ------------------------------------------------------------------ */
/* The dust jacket (front cover / back blurb + drag gestures)           */
/* ------------------------------------------------------------------ */

type FlyDirection = "right" | "left" | "up" | "down";
type DragAxis = "x" | "y-up" | "y-down" | null;

interface DragState {
  startX: number;
  startY: number;
  dx: number;
  dy: number;
  dragging: boolean;
  didMove: boolean;
  lockedAxis: "x" | "y-up" | "y-down" | "scroll" | null;
  pointerId: number | null;
}

function createDragState(): DragState {
  return {
    startX: 0,
    startY: 0,
    dx: 0,
    dy: 0,
    dragging: false,
    didMove: false,
    lockedAxis: null,
    pointerId: null,
  };
}

interface SwipeCardJacketProps {
  card: SwipeCard;
  mode: SwipeMode;
  blindDate: boolean;
  matchPct: number | null;
  flipped: boolean;
  flyDirection: FlyDirection | null;
  onDecision: (decision: SwipeHistoryDecision) => void;
  onFlip: () => void;
}

/**
 * One active dust jacket. Remounted (via `key`) whenever the active card
 * changes, so gesture state, inline transforms, and stamp opacity always
 * start clean for the next book.
 */
function SwipeCardJacket({
  card,
  mode,
  blindDate,
  matchPct,
  flipped,
  flyDirection,
  onDecision,
  onFlip,
}: SwipeCardJacketProps) {
  const [dragAxis, setDragAxis] = useState<DragAxis>(null);
  const cardElRef = useRef<HTMLElement | null>(null);
  const stampYesRef = useRef<HTMLDivElement | null>(null);
  const stampNoRef = useRef<HTMLDivElement | null>(null);
  const stampSuperRef = useRef<HTMLDivElement | null>(null);
  const stampReadRef = useRef<HTMLDivElement | null>(null);
  const dragRef = useRef<DragState>(createDragState());

  const isTbr = mode === "tbr";
  const openingLine = stripInlineMarkdown((card.opening_line || "").trim());
  const rawQuote = stripInlineMarkdown((card.quote || "").trim());
  const compHook = stripInlineMarkdown((card.comp_hook || "").trim());
  const redFlag = stripInlineMarkdown((card.red_flag || "").trim());
  const whyForYou = stripInlineMarkdown((card.why_for_you || "").trim());
  const quoteDuplicatesCompHook =
    Boolean(rawQuote) && Boolean(compHook) && !isDistinctQuote(rawQuote, compHook);
  const hasQuote = Boolean(rawQuote) && !quoteDuplicatesCompHook;
  const rawBlurb = (card.blurb || "").trim();
  const plainBlurb = stripInlineMarkdown(rawBlurb);

  // Slip priority: real Page-1 EPUB prose excerpt > BookTok quote > jacket teaser
  const hasOpening = Boolean(openingLine);
  const slipText = hasOpening ? openingLine : hasQuote ? rawQuote : plainBlurb;
  const slipKicker = hasOpening
    ? "✦ Page 1 · Read the voice"
    : hasQuote
      ? "♪ Overheard on BookTok"
      : "From the jacket";
  const showDistinctBackQuote =
    hasQuote && isDistinctQuote(rawQuote, rawBlurb) && (!compHook || isDistinctQuote(rawQuote, compHook));

  const spiceDetail = formatSpiceDetail(card.spice_level);
  const readingTime = formatReadingTime(card.page_count);
  const ratingText =
    typeof card.community_rating === "number" &&
    Number.isFinite(card.community_rating) &&
    card.community_rating > 0
      ? `★ ${card.community_rating.toFixed(1)}`
      : "";
  const allTropes = (card.tropes || []).filter(Boolean);
  const backSpecs: Array<{ label: string; value: string }> = [];
  if (card.vibe) backSpecs.push({ label: "Vibe", value: card.vibe });
  if (spiceDetail) backSpecs.push({ label: "Spice", value: spiceDetail });
  if (readingTime) backSpecs.push({ label: "Read time", value: readingTime });
  if (ratingText) backSpecs.push({ label: "Rating", value: ratingText });
  if (card.published_year) {
    backSpecs.push({ label: "Published", value: String(card.published_year) });
  }
  if (card.has_epub) {
    backSpecs.push({ label: "Library", value: "EPUB ready on server" });
  }

  function resetVisual(): void {
    const el = cardElRef.current;
    if (el) el.style.transform = "";
    if (stampYesRef.current) stampYesRef.current.style.opacity = "0";
    if (stampNoRef.current) stampNoRef.current.style.opacity = "0";
    if (stampSuperRef.current) stampSuperRef.current.style.opacity = "0";
    if (stampReadRef.current) stampReadRef.current.style.opacity = "0";
    setDragAxis(null);
  }

  function handlePointerDown(event: TargetedPointerEvent<HTMLElement>): void {
    if (flyDirection) return;
    if (event.button !== 0 && event.pointerType === "mouse") return;
    const target = event.target as HTMLElement | null;
    if (target && target.closest("button")) return;

    dragRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      dx: 0,
      dy: 0,
      dragging: true,
      didMove: false,
      lockedAxis: null,
      pointerId: event.pointerId,
    };
  }

  function handlePointerMove(event: TargetedPointerEvent<HTMLElement>): void {
    const gesture = dragRef.current;
    const el = cardElRef.current;
    if (!gesture.dragging || event.pointerId !== gesture.pointerId || !el) return;

    gesture.dx = event.clientX - gesture.startX;
    gesture.dy = event.clientY - gesture.startY;

    if (!gesture.lockedAxis) {
      const absX = Math.abs(gesture.dx);
      const absY = Math.abs(gesture.dy);
      if (absX < 10 && absY < 10) return;
      gesture.didMove = true;

      if (absX >= absY * 0.9) {
        gesture.lockedAxis = "x";
        setDragAxis("x");
        try {
          el.setPointerCapture(event.pointerId);
        } catch {
          // Pointer capture can fail on some touch browsers — the gesture
          // still tracks via the element listeners.
        }
      } else if (gesture.dy < 0 && absY > absX * 1.1 && !flipped) {
        gesture.lockedAxis = "y-up";
        setDragAxis("y-up");
        try {
          el.setPointerCapture(event.pointerId);
        } catch {
          // See above.
        }
      } else if (gesture.dy > 0 && absY > absX * 1.1 && !flipped) {
        gesture.lockedAxis = "y-down";
        setDragAxis("y-down");
        try {
          el.setPointerCapture(event.pointerId);
        } catch {
          // See above.
        }
      } else {
        gesture.lockedAxis = "scroll";
        gesture.dragging = false;
        return;
      }
    }

    if (gesture.lockedAxis === "x") {
      const rotation = Math.max(-14, Math.min(14, gesture.dx * 0.045));
      el.style.transform = `translate3d(${gesture.dx}px, ${gesture.dy * 0.14}px, 0) rotate(${rotation}deg)`;

      const strength = Math.min(1, Math.max(0, (Math.abs(gesture.dx) - 20) / 75));
      if (stampYesRef.current) {
        stampYesRef.current.style.opacity = gesture.dx > 20 ? String(strength) : "0";
      }
      if (stampNoRef.current) {
        stampNoRef.current.style.opacity = gesture.dx < -20 ? String(strength) : "0";
      }
      if (stampSuperRef.current) stampSuperRef.current.style.opacity = "0";
      if (stampReadRef.current) stampReadRef.current.style.opacity = "0";
    } else if (gesture.lockedAxis === "y-up") {
      const clampedY = Math.min(0, gesture.dy);
      el.style.transform = `translate3d(${gesture.dx * 0.25}px, ${clampedY}px, 0)`;

      const strength = Math.min(1, Math.max(0, (-clampedY - 25) / 80));
      if (stampSuperRef.current) stampSuperRef.current.style.opacity = String(strength);
      if (stampYesRef.current) stampYesRef.current.style.opacity = "0";
      if (stampNoRef.current) stampNoRef.current.style.opacity = "0";
      if (stampReadRef.current) stampReadRef.current.style.opacity = "0";
    } else if (gesture.lockedAxis === "y-down") {
      const clampedY = Math.max(0, gesture.dy);
      el.style.transform = `translate3d(${gesture.dx * 0.25}px, ${clampedY}px, 0) scale(${Math.max(0.94, 1 - clampedY * 0.0004)})`;

      const strength = Math.min(1, Math.max(0, (clampedY - 25) / 80));
      if (stampReadRef.current) stampReadRef.current.style.opacity = String(strength);
      if (stampYesRef.current) stampYesRef.current.style.opacity = "0";
      if (stampNoRef.current) stampNoRef.current.style.opacity = "0";
      if (stampSuperRef.current) stampSuperRef.current.style.opacity = "0";
    }
  }

  function handlePointerEnd(event: TargetedPointerEvent<HTMLElement>): void {
    const gesture = dragRef.current;
    if (!gesture.dragging || event.pointerId !== gesture.pointerId) return;

    gesture.dragging = false;
    const el = cardElRef.current;
    if (el && gesture.pointerId !== null) {
      try {
        el.releasePointerCapture(gesture.pointerId);
      } catch {
        // Capture may never have been taken.
      }
    }

    if (gesture.lockedAxis === "x" && gesture.dx > DRAG_COMMIT_X) {
      setDragAxis(null);
      onDecision("yes");
      return;
    }
    if (gesture.lockedAxis === "x" && gesture.dx < -DRAG_COMMIT_X) {
      setDragAxis(null);
      onDecision("no");
      return;
    }
    if (gesture.lockedAxis === "y-up" && gesture.dy < -DRAG_COMMIT_Y) {
      setDragAxis(null);
      onDecision("super");
      return;
    }
    if (gesture.lockedAxis === "y-down" && gesture.dy > DRAG_COMMIT_Y) {
      setDragAxis(null);
      onDecision("skip-read");
      return;
    }

    resetVisual();

    // A clean tap (no movement) flips between cover and blurbs.
    if (!gesture.didMove && event.type === "pointerup") onFlip();
  }

  const cardClasses = ["dj-card", "swipe-card-active"];
  if (flipped) cardClasses.push("is-flipped");
  if (blindDate) cardClasses.push("is-blind-date");
  if (dragAxis) cardClasses.push("is-dragging");
  if (flyDirection) cardClasses.push(`swipe-card-fly-${flyDirection}`);

  function handleFlipClick(event: TargetedMouseEvent<HTMLButtonElement>): void {
    event.stopPropagation();
    onFlip();
  }

  return (
    <article
      class={cardClasses.join(" ")}
      ref={cardElRef}
      onPointerDown={handlePointerDown}
      onPointerMove={handlePointerMove}
      onPointerUp={handlePointerEnd}
      onPointerCancel={handlePointerEnd}
    >
      <div class="swipe-stamp swipe-stamp-yes" aria-hidden="true" ref={stampYesRef}>
        {isTbr ? "★ Shortlist" : "♥ Save to TBR"}
      </div>
      <div class="swipe-stamp swipe-stamp-no" aria-hidden="true" ref={stampNoRef}>
        {isTbr ? "Skip tonight" : "Not tonight"}
      </div>
      <div class="swipe-stamp swipe-stamp-super" aria-hidden="true" ref={stampSuperRef}>
        {isTbr ? "★ Read tonight!" : "★ Grab EPUB"}
      </div>
      <div class="swipe-stamp swipe-stamp-read" aria-hidden="true" ref={stampReadRef}>
        ✓ Already read
      </div>

      <div class="dj-front">
        <button
          type="button"
          class="dj-flip-pill"
          data-dj-flip="1"
          onClick={handleFlipClick}
        >
          {blindDate ? "↻ Unwrap" : "↻ Blurb"}
        </button>
        {matchPct !== null && !isTbr ? (
          <span
            class="dj-match-pill"
            title="Estimated match with tonight's swipes"
          >
            {matchPct}% match
          </span>
        ) : null}
        <span class="dj-side-cue left" aria-hidden="true">
          {isTbr ? "← Skip" : "← Pass"}
        </span>
        <span class="dj-side-cue right" aria-hidden="true">
          {isTbr ? "Shortlist →" : "TBR →"}
        </span>

        {blindDate ? (
          <div class="dj-cover-frame dj-blind-wrap" aria-label="Wrapped blind date book">
            <div class="dj-blind-twine-v" aria-hidden="true" />
            <div class="dj-blind-twine-h" aria-hidden="true" />
            <div class="dj-blind-tag">
              <span class="dj-blind-stamp">✦ Blind Date</span>
              <span class="dj-blind-sub">
                {card.vibe || "Judge by the voice & tropes"}
              </span>
              <span class="dj-blind-hint">Tap to unwrap cover</span>
            </div>
          </div>
        ) : (
          <BookCover
            variant="jacket"
            fallback="cloth"
            title={card.title}
            author={card.author}
            coverUrl={card.cover_url}
            alt={card.title}
            loading="eager"
          />
        )}

        {slipText ? (
          <div class={hasOpening ? "dj-slip dj-slip-prose" : "dj-slip"}>
            <div class="dj-tape" aria-hidden="true" />
            <div class="dj-slip-kicker">
              <span>{slipKicker}</span>
              <span>
                {hasOpening
                  ? "Real opening"
                  : !hasQuote && rawBlurb.length > 95
                    ? "Tap for blurb ↻"
                    : card.page_count
                      ? `${card.page_count} pp`
                      : null}
              </span>
            </div>
            <p class={hasOpening ? "dj-slip-quote dj-slip-opening" : hasQuote ? "dj-slip-quote" : "dj-slip-quote dj-slip-teaser"}>
              {hasOpening ? slipText : hasQuote ? `“${slipText}”` : slipText}
            </p>
          </div>
        ) : null}
      </div>

      <div class="dj-back">
        <div class="dj-back-top">
          <span>Back Cover{card.vibe ? ` · ${card.vibe}` : ""}</span>
          <button type="button" class="link-btn" data-dj-flip="1" onClick={handleFlipClick}>
            ↻ Front cover
          </button>
        </div>
        <div class="dj-back-head">
          <h4 class="dj-back-title">{card.title}</h4>
          <div class="dj-back-author">
            {card.author ? `by ${card.author}` : "Unknown author"}
          </div>
        </div>
        {whyForYou && !isTbr ? (
          <p class="dj-back-why">
            <span aria-hidden="true">✦ </span>
            {whyForYou}
          </p>
        ) : null}
        {redFlag ? (
          <p class="dj-back-redflag">
            <span aria-hidden="true">⚑ Heads up: </span>
            {redFlag}
          </p>
        ) : null}
        {showDistinctBackQuote ? (
          <blockquote class="dj-back-quote">“{card.quote}”</blockquote>
        ) : null}
        <p class="dj-back-blurb">
          {rawBlurb ? <FormattedBlurb text={rawBlurb} /> : DEFAULT_BLURB}
        </p>
        {backSpecs.length ? (
          <dl class="dj-back-specs">
            {backSpecs.map((spec) => (
              <div class="dj-back-spec-row" key={spec.label}>
                <dt>{spec.label}</dt>
                <dd>{spec.value}</dd>
              </div>
            ))}
          </dl>
        ) : null}
        {allTropes.length ? (
          <div class="dj-back-tropes">
            <span class="dj-back-tropes-label">Tropes &amp; Themes</span>
            <div class="dj-back-tropes-list">
              {allTropes.map((trope, idx) => (
                <span class="dj-back-trope-tag" key={`${trope}-${idx}`}>
                  {trope}
                </span>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </article>
  );
}

/* ------------------------------------------------------------------ */
/* Liked-books drawer row                                               */
/* ------------------------------------------------------------------ */

function LikedBookRow({ entry }: { entry: SwipeHistoryEntry }) {
  const card = entry.card;
  const savedToTbr = isSwipeCardSavedToTbr(card);
  const [readState, setReadState] = useState<"idle" | "busy" | "done">("idle");

  async function handleAlreadyRead(): Promise<void> {
    if (readState !== "idle") return;
    setReadState("busy");
    const book = await markSwipeCardAsRead(card);
    setReadState(book ? "done" : "idle");
  }

  return (
    <div class="swipe-liked-row">
      <div class="swipe-liked-book">
        <span class="swipe-liked-mark" aria-hidden="true">
          {entry.decision === "super" ? "★" : "♥"}
        </span>
        <strong>{card.title}</strong>
        {card.author ? <span class="muted"> by {card.author}</span> : null}
      </div>

      <div style="display: flex; gap: 0.35rem; flex-shrink: 0;">
        <button
          type="button"
          class="btn btn-secondary btn-sm swipe-quick-tbr-btn"
          disabled={savedToTbr}
          onClick={() => {
            void saveSwipeCardToTbr(card);
          }}
        >
          {savedToTbr ? "✓ On TBR" : "+ Save to TBR"}
        </button>
        <button
          type="button"
          class="btn btn-ghost btn-sm"
          title="Add to your Read shelf"
          disabled={readState !== "idle"}
          onClick={() => {
            void handleAlreadyRead();
          }}
        >
          {readState === "done"
            ? "✓ On Read shelf"
            : readState === "busy"
              ? "Adding…"
              : "Already Read"}
        </button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* The view                                                             */
/* ------------------------------------------------------------------ */

export function SwipeView() {
  const tab = activeTab.value;
  const profile = swipeSynthesized.value;
  const card = activeSwipeCard.value;
  const peek = peekSwipeCard.value;

  const reader = readerSettings.value;
  const clip = clipping.value?.clipping ?? null;
  const totalClippings = clipping.value?.total ?? 0;

  const votes = swipeVotes.value;
  const history = swipeHistory.value;
  const canReveal = swipeCanReveal.value;
  const pinnedTropes = swipePinnedTropes.value;
  const vetoedTropes = swipeVetoedTropes.value;
  const tropePrefs = swipeTropePrefs.value;

  const recs = swipeMatchRecs.value;
  const batchStarts = useRecBatchBoundaries(recs.length, swipeMatchBatchCount.value);
  const matchJob = swipeMatchJob.value;

  const [flying, setFlying] = useState<FlyDirection | null>(null);
  const flyTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const flyingRef = useRef(false);
  flyingRef.current = flying !== null;
  const advanceRef = useRef<(decision: SwipeHistoryDecision) => void>(() => {});

  const [editOpen, setEditOpen] = useState(false);
  const [moodSaved, setMoodSaved] = useState(false);
  const [savingMood, setSavingMood] = useState(false);
  const [likedOpen, setLikedOpen] = useState(false);
  const [openingDetailsId, setOpeningDetailsId] = useState<number | null>(null);

  const hadProfileRef = useRef(false);
  const sentinelRef = useRef<HTMLDivElement | null>(null);

  /* ------------------------- derived copy ------------------------- */

  const readerName = (reader?.reader_name || "").trim();
  const giftNote = (reader?.gift_note || "").trim();
  const giftFrom = (reader?.gift_note_from || "").trim();
  const showGiftCard =
    Boolean(giftNote) &&
    reader?.christmas_greeting_enabled !== false &&
    !giftDismissed.value;

  const showClippingCard =
    Boolean(clip) && reader?.show_random_clipping !== false && !clippingDismissed.value;

  const mode = swipeMode.value;
  const isTbr = mode === "tbr";
  const isFriends = mode === "friends";
  const friendCount = reader?.friend_count ?? 0;
  const showFriendsPill = friendCount > 0 || isFriends;
  const dial = swipeDiscoveryDial.value;
  const hangoverBook = swipeHangoverBook.value;
  const tbrPicked = swipeTbrPickedCard.value;
  const tbrShortlistOpen = swipeTbrShortlistOpen.value;
  const showTbrShortlist =
    isTbr && (tbrShortlistOpen || Boolean(tbrPicked));

  const showResult = Boolean(profile);
  const showDeck = Boolean(card);
  const tbrEmpty =
    isTbr &&
    !card &&
    !swipeLoading.value &&
    !swipePrefetching.value &&
    !showTbrShortlist;
  const friendsEmpty =
    isFriends && !card && !swipeLoading.value && !swipePrefetching.value;
  const cardKey = card ? `${swipeIndex.value}:${card.title}` : "empty";

  const flipHint = swipeCardFlipped.value ? FLIP_HINT_BACK : FLIP_HINT_FRONT;
  const loadingText = isTbr
    ? "Opening your To Be Read pile…"
    : isFriends
      ? "Gathering 5★ picks from your reading circle…"
      : votes.length > 0
        ? "Adapting the next stack to your mood…"
        : "Pulling a stack of books & quotes to read your mood…";

  const likedCards = swipeLikedOrSuper.value;
  const likedEntries = history.filter(
    (entry) => entry.decision === "yes" || entry.decision === "super",
  );
  const tbrShortlistCount = likedCards.length;
  const tbrPickedHook = (tbrPicked?.comp_hook || "").trim();

  const totalVotes = votes.length;
  const likedCount = votes.filter(
    (vote) => vote.decision === "yes" || vote.decision === "super",
  ).length;
  const passedCount = votes.filter((vote) => vote.decision === "no").length;
  const statsText = totalVotes
    ? `Read from ${totalVotes} swipe${totalVotes === 1 ? "" : "s"} · ${likedCount} liked · ${passedCount} passed`
    : "";

  const profileTropes = profile?.tropes ?? [];
  const profileAvoidTropes = profile?.avoid_tropes ?? [];
  const resultName =
    swipeMatchName.value || profile?.suggested_name || DEFAULT_MOOD_NAME;
  const vibeSummary = profile?.vibe_summary || DEFAULT_VIBE_SUMMARY;

  const matchError = swipeMatchError.value;
  const matchLoadingText =
    swipeMatchStatus.value || "Finding your top book matches for tonight…";
  const matchEnrichText =
    swipeMatchStatus.value || "Checking covers & download sources…";
  const showMatchEnrich =
    swipeMatchEnriching.value && !swipeMatchLoadingMore.value;

  const showMoreWrap =
    swipeMatchLoadingMore.value ||
    (recs.length > 0 &&
      !swipeMatchLoading.value &&
      !swipeMatchEnriching.value &&
      !matchJob);

  const showNoMatches =
    recs.length === 0 &&
    !swipeMatchLoading.value &&
    !swipeMatchLoadingMore.value &&
    !matchError &&
    (!matchJob || matchJob.status === "enriching");

  const moreIdleVisible =
    !swipeMatchLoadingMore.value && !swipeMatchExhausted.value;
  const moreHint =
    swipeMatchAutoBatches.value >= MAX_AUTO_DOOM_SCROLL_BATCHES
      ? `Showing ${recs.length} matches — tap to load more`
      : "Keep scrolling for more matches";
  const moreEndText = `That's all ${recs.length} matches for this mood — tap Keep Swiping to shift the vibe.`;

  /* --------------------- live mood signal ------------------------- */

  const yesScores = new Map<string, number>();
  const noScores = new Map<string, number>();
  pinnedTropes.forEach((trope) => {
    yesScores.set(trope, (yesScores.get(trope) || 0) + 3);
  });
  vetoedTropes.forEach((trope) => {
    noScores.set(trope, (noScores.get(trope) || 0) + 3);
  });
  votes.forEach((vote) => {
    const weight = vote.decision === "super" ? 2 : 1;
    (vote.tropes || []).forEach((trope) => {
      if (vote.decision === "no") {
        noScores.set(trope, (noScores.get(trope) || 0) + 1);
      } else {
        yesScores.set(trope, (yesScores.get(trope) || 0) + weight);
      }
    });
  });

  const vetoedSet = new Set(vetoedTropes);
  const leaning = Array.from(yesScores.entries())
    .filter(
      ([trope, score]) =>
        score > (noScores.get(trope) || 0) && !vetoedSet.has(trope),
    )
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([trope]) => trope);
  const rulingOut = Array.from(noScores.entries())
    .filter(
      ([trope, score]) => score > (yesScores.get(trope) || 0) || vetoedSet.has(trope),
    )
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([trope]) => trope);
  const signalVisible = leaning.length > 0 || rulingOut.length > 0;

  /* --------------------- card metadata bits ----------------------- */

  const blindDate = swipeBlindDate.value;
  const moodLockPct = swipeMoodLockPct.value;
  const calibrationPulse = swipeCalibrationPulse.value;
  const cardMatchPct = computeCardMatchPct(card);
  const cardTropes = (card?.tropes || []).slice(0, 3);
  const cardCompHook = stripInlineMarkdown((card?.comp_hook || "").trim());
  const cardWhyForYou = stripInlineMarkdown((card?.why_for_you || "").trim());
  const cardRedFlag = stripInlineMarkdown((card?.red_flag || "").trim());
  const showFrontWhy = Boolean(cardWhyForYou) && (Boolean(hangoverBook) || isFriends);

  /* --------------------------- effects ---------------------------- */

  /* Allow Escape to fold away the keepsake dedication modal. */
  useEffect(() => {
    if (!showGiftCard || tab !== "swipe") return;
    const onKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") dismissGiftCard();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [showGiftCard, tab]);

  /* Make sure the first deck exists whenever the swipe tab is visible. */
  useEffect(() => {
    if (tab !== "swipe" || swipeSynthesized.value) return;
    ensureSwipeDeckLoaded();
  }, [tab, profile, card]);

  /* Clear the fly-out state / timer when the active card changes. */
  useEffect(() => {
    setFlying(null);
    if (flyTimerRef.current !== null) {
      clearTimeout(flyTimerRef.current);
      flyTimerRef.current = null;
    }
  }, [cardKey]);

  /* Never leave a pending commit timer behind on unmount. */
  useEffect(
    () => () => {
      if (flyTimerRef.current !== null) {
        clearTimeout(flyTimerRef.current);
        flyTimerRef.current = null;
      }
    },
    [],
  );

  /* Keep the keyboard listener pointed at the newest runDecision closure. */
  useEffect(() => {
    advanceRef.current = runDecision;
  });

  /* Entering the result view: scroll up, close transient panels. */
  useEffect(() => {
    if (!profile) {
      hadProfileRef.current = false;
      setEditOpen(false);
      setMoodSaved(false);
      return;
    }
    if (!hadProfileRef.current) {
      hadProfileRef.current = true;
      setEditOpen(false);
      setMoodSaved(false);
      setLikedOpen(false);
      if (typeof window !== "undefined") {
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    }
  }, [profile]);

  /* Doom-scroll more matches when the sentinel nears the viewport. */
  useEffect(() => {
    const sentinel = sentinelRef.current;
    if (!showResult || !showMoreWrap || !sentinel) return;
    if (typeof IntersectionObserver === "undefined") return;

    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          autoLoadMoreSwipeMatches();
        }
      },
      { rootMargin: "320px 0px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  }, [showResult, showMoreWrap]);

  /* Keyboard shortcuts, only while Mood Swipe is the active tab. */
  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent): void {
      if (activeTab.value !== "swipe" || swipeSynthesized.value) return;

      const target = event.target as HTMLElement | null;
      const tag = target?.tagName || "";
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
      if (document.querySelector(".modal:not(.hidden)")) return;

      if (event.key === "ArrowLeft") {
        event.preventDefault();
        advanceRef.current("no");
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        advanceRef.current("yes");
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        advanceRef.current("super");
      } else if (event.key === "ArrowDown") {
        event.preventDefault();
        advanceRef.current("skip-read");
      } else if (event.key === " ") {
        event.preventDefault();
        if (activeSwipeCard.value) toggleActiveCardFlip();
      } else if (
        (event.key === "z" || event.key === "Z" || event.key === "Backspace") &&
        swipeHistory.value.length &&
        !flyingRef.current
      ) {
        event.preventDefault();
        undoLastSwipe();
      }
    }

    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, []);

  /* --------------------------- actions ---------------------------- */

  /**
   * Play the legacy fly-out, then commit the swipe. The state layer advances
   * the deck immediately when `commitSwipe` runs; the 210ms delay matches the
   * CSS `swipe-card-fly-*` transition in `swipe.css`.
   */
  function runDecision(decision: SwipeHistoryDecision): void {
    if (flying || swipeSynthesized.value) return;
    if (!activeSwipeCard.value) return;

    const direction: FlyDirection =
      decision === "yes"
        ? "right"
        : decision === "super"
          ? "up"
          : decision === "skip-read"
            ? "down"
            : "left";

    setFlying(direction);
    if (flyTimerRef.current !== null) clearTimeout(flyTimerRef.current);
    flyTimerRef.current = setTimeout(() => {
      flyTimerRef.current = null;
      setFlying(null);
      commitSwipe(decision);
    }, SWIPE_FLY_MS);
  }

  function cancelFly(): void {
    if (flyTimerRef.current !== null) {
      clearTimeout(flyTimerRef.current);
      flyTimerRef.current = null;
    }
    setFlying(null);
  }

  function handleRibbonClick(): void {
    if (isTbr) {
      if (tbrShortlistCount < 1) {
        showToast("Shortlist a book first to build tonight's TBR shortlist.");
        return;
      }
      cancelFly();
      openTbrShortlist();
      return;
    }
    if (canReveal) {
      void runSwipeSynthesize();
      return;
    }
    const remaining = Math.max(1, SWIPE_MIN_VOTES - votes.length);
    showToast(
      `Swipe ${remaining} more book${remaining === 1 ? "" : "s"} to unlock your matches!`,
    );
  }

  function handleReset(): void {
    cancelFly();
    void resetSwipeSession();
  }

  function handleKeepSwiping(): void {
    cancelFly();
    stopSwipeMatchPolling({ cancelServer: true });
    swipeSynthesized.value = null;
    setEditOpen(false);
    setMoodSaved(false);
  }

  function handleStartOver(): void {
    cancelFly();
    setEditOpen(false);
    setMoodSaved(false);
    void resetSwipeSession();
  }

  function handleCloseTbrShortlist(): void {
    cancelFly();
    swipeTbrPickedCard.value = null;
    closeTbrShortlist();
  }

  function handleTbrStartOver(): void {
    cancelFly();
    swipeTbrPickedCard.value = null;
    closeTbrShortlist();
    setEditOpen(false);
    setMoodSaved(false);
    void resetSwipeSession();
  }

  function handlePickRandomTbr(): void {
    const picked = pickRandomFromTbrShortlist();
    if (!picked) {
      showToast("Shortlist or swipe a few TBR books first.", true);
      return;
    }
    openTbrShortlist();
  }

  async function handleOpenTbrCard(tbrCard: SwipeCard): Promise<void> {
    const bookId = tbrCard.book_id;
    if (bookId === null || bookId === undefined) {
      showToast("This book isn't linked to your shelf yet.", true);
      return;
    }
    const cached =
      books.value.find((book) => book.id === bookId) ??
      currentlyReadingBooks.value.find((book) => book.id === bookId);
    if (cached) {
      openBookDetail(cached);
      return;
    }
    if (openingDetailsId !== null) return;
    setOpeningDetailsId(bookId);
    try {
      const all = await apiClient.books.list({ shelf: "all" });
      const found = all.find((book) => book.id === bookId);
      if (found) {
        openBookDetail(found);
      } else {
        showToast("Couldn't find that book on your shelves.", true);
      }
    } catch (err) {
      showToast(
        err instanceof Error && err.message ? err.message : "Couldn't open that book.",
        true,
      );
    } finally {
      setOpeningDetailsId((current) => (current === bookId ? null : current));
    }
  }

  function handleTurnOffHangover(): void {
    cancelFly();
    clearBookHangover();
  }

  async function handleSaveMood(refreshMatches: boolean): Promise<void> {
    if (savingMood) return;

    setSavingMood(true);
    try {
      const saved = await saveSynthesizedMood({ refreshMatches });
      if (saved) {
        setMoodSaved(true);
        if (refreshMatches) setEditOpen(false);
      }
    } finally {
      setSavingMood(false);
    }
  }

  function removeMoodTrope(kind: "tropes" | "avoid_tropes", trope: string): void {
    const current = swipeSynthesized.value;
    if (!current) return;

    if (kind === "tropes") {
      swipeSynthesized.value = {
        ...current,
        tropes: current.tropes.filter((item) => item !== trope),
      };
    } else {
      swipeSynthesized.value = {
        ...current,
        avoid_tropes: current.avoid_tropes.filter((item) => item !== trope),
      };
    }
  }

  function handleStopMore(): void {
    stopSwipeMatchPolling({ cancelServer: true });
    swipeMatchAutoBatches.value = MAX_AUTO_DOOM_SCROLL_BATCHES;
    swipeMatchLoadingMore.value = false;
    swipeMatchStatus.value = "";
    showToast("Paused loading more matches.");
  }

  function handleNextClipping(): void {
    if (!clip) return;
    void loadRandomClipping({ excludeId: clip.id });
  }

  const ribbonClasses = ["swipe-ribbon"];
  if (showResult || showTbrShortlist || isFriends) ribbonClasses.push("hidden");
  if (isTbr) {
    ribbonClasses.push("is-tbr");
    if (tbrShortlistCount < 1) ribbonClasses.push("hidden");
    if (tbrShortlistCount >= 2) ribbonClasses.push("is-ready");
  } else if (!isFriends && canReveal) {
    ribbonClasses.push("is-ready");
  }

  const giftModal =
    showGiftCard && tab === "swipe" ? (
      <div
        id="gift-modal"
        class="modal gift-modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby="gift-eyebrow"
      >
        <div class="modal-backdrop" onClick={dismissGiftCard} />
        <div id="gift-card" class="gift-card gift-modal-card">
          <div class="gift-card-top">
            <div class="eyebrow" id="gift-eyebrow">
              {readerName ? `Ex Libris · For ${readerName}` : "Ex Libris · A Note For You"}
            </div>
            <button
              type="button"
              class="icon-btn"
              id="dismiss-gift-btn"
              title="Fold note away"
              aria-label="Fold note away"
              onClick={dismissGiftCard}
            >
              ×
            </button>
          </div>
          <p class="gift-note-text" id="gift-note-text">
            {giftNote}
          </p>
          <div class="gift-signoff" id="gift-signoff">
            {giftFrom || null}
          </div>
          <div class="gift-card-actions">
            <button
              type="button"
              class="btn btn-primary"
              id="gift-start-reading-btn"
              onClick={dismissGiftCard}
            >
              Start Reading →
            </button>
          </div>
        </div>
      </div>
    ) : null;

  /* ---------------------------- markup ---------------------------- */

  return (
    <section id="tab-swipe" class={tab === "swipe" ? "tab-panel active" : "tab-panel"}>
      {/* Optional Christmas / Personal Dedication Keepsake Overlay (portaled to body above header/nav) */}
      {giftModal && typeof document !== "undefined"
        ? createPortal(giftModal, document.body)
        : giftModal}

      {/* Optional Random Kindle Highlight Card */}
      {showClippingCard && clip ? (
        <div id="clipping-card" class="clipping-card">
          <div class="clipping-card-top">
            <div class="eyebrow" style="margin-bottom: 0;">
              From Your Kindle · Highlight
            </div>
            <div class="clipping-card-actions">
              <button
                type="button"
                class={totalClippings > 1 ? "link-btn" : "link-btn hidden"}
                id="next-clipping-btn"
                title="Show another highlight"
                onClick={handleNextClipping}
              >
                ↻ Another
              </button>
              <button
                type="button"
                class="icon-btn"
                id="dismiss-clipping-btn"
                title="Hide for now"
                onClick={dismissClippingCard}
              >
                ×
              </button>
            </div>
          </div>
          <blockquote class="clipping-quote" id="clipping-quote-text">
            “{clip.quote}”
          </blockquote>
          <div class="clipping-source" id="clipping-quote-source">
            {clip.book_author
              ? `— ${clip.book_title}, ${clip.book_author}`
              : `— ${clip.book_title}`}
          </div>
        </div>
      ) : null}

      <div
        class={
          showResult || showTbrShortlist
            ? "swipe-shell swipe-dust-jacket hidden"
            : "swipe-shell swipe-dust-jacket"
        }
      >
        {/* Bookmark ribbon pinned to the top-right edge */}
        <button
          type="button"
          id="swipe-ribbon-btn"
          class={ribbonClasses.join(" ")}
          title={
            isTbr
              ? tbrShortlistCount >= 2
                ? `Pick for me from your shortlist (${tbrShortlistCount})`
                : `Shortlist (${tbrShortlistCount})`
              : "Swipe at least 3 books, then tap to reveal & save your mood profile"
          }
          aria-label={
            isTbr
              ? tbrShortlistCount >= 2
                ? `Pick for me — shortlist (${tbrShortlistCount})`
                : `Shortlist (${tbrShortlistCount})`
              : undefined
          }
          aria-live="polite"
          onClick={handleRibbonClick}
        >
          <span class="swipe-ribbon-num" id="swipe-ribbon-count">
            {isTbr ? tbrShortlistCount : totalVotes}
          </span>
          <span class="swipe-ribbon-state" id="swipe-ribbon-state">
            {isTbr
              ? tbrShortlistCount >= 2
                ? "Pick for me"
                : "Shortlist"
              : swipeSynthesizing.value
                ? "…"
                : canReveal
                  ? "Ready"
                  : `of ${SWIPE_MIN_VOTES}`}
          </span>
          <span class="swipe-ribbon-star" aria-hidden="true">
            ✦
          </span>
        </button>

        {/* Compact mode switch, discovery mix dial, and hangover cure banner */}
        <div class="swipe-controls" aria-label="Swipe deck controls">
          <div class="swipe-mode-toggle" role="group" aria-label="Recommendation source">
            <button
              type="button"
              class={
                mode === "discover"
                  ? "swipe-mode-btn is-active"
                  : "swipe-mode-btn"
              }
              aria-pressed={mode === "discover" ? "true" : "false"}
              onClick={() => setSwipeMode("discover")}
            >
              New Books
            </button>
            <button
              type="button"
              class={isTbr ? "swipe-mode-btn is-active" : "swipe-mode-btn"}
              aria-pressed={isTbr ? "true" : "false"}
              onClick={() => setSwipeMode("tbr")}
            >
              My TBR
            </button>
            {showFriendsPill ? (
              <button
                type="button"
                class={
                  isFriends ? "swipe-mode-btn is-active" : "swipe-mode-btn"
                }
                aria-pressed={isFriends ? "true" : "false"}
                onClick={() => setSwipeMode("friends")}
              >
                Friends&apos; 5★
              </button>
            ) : null}
          </div>

          <div class="swipe-subcontrols">
            {mode === "discover" ? (
              <div class="swipe-discovery-dial" role="group" aria-label="Discovery mix">
                {DISCOVERY_DIAL_OPTIONS.map((option) => (
                  <button
                    key={option.value}
                    type="button"
                    class={
                      dial === option.value
                        ? "swipe-dial-btn is-active"
                        : "swipe-dial-btn"
                    }
                    aria-pressed={dial === option.value ? "true" : "false"}
                    onClick={() => setSwipeDiscoveryDial(option.value)}
                  >
                    {option.label}
                  </button>
                ))}
              </div>
            ) : null}

            <button
              type="button"
              id="swipe-blind-date-btn"
              class={blindDate ? "swipe-blind-toggle is-active" : "swipe-blind-toggle"}
              aria-pressed={blindDate ? "true" : "false"}
              title="Wrap covers in brown paper so you judge by voice & tropes"
              onClick={() => toggleSwipeBlindDate()}
            >
              <span aria-hidden="true">{blindDate ? "✦" : "○"}</span>
              <span>Blind Date</span>
            </button>
          </div>

          {mode === "discover" && hangoverBook ? (
            <div class="swipe-hangover-banner" role="status">
              <span class="swipe-hangover-text">
                Curing your hangover from "<strong>{hangoverBook.title}</strong>"
              </span>
              <button
                type="button"
                class="swipe-hangover-clear"
                title="Clear hangover seed"
                onClick={handleTurnOffHangover}
              >
                × Clear
              </button>
            </div>
          ) : null}
        </div>

        <div
          id="swipe-warning"
          class={
            swipeWarning.value && !tbrEmpty && !friendsEmpty
              ? "banner banner-info"
              : "banner banner-info hidden"
          }
        >
          {tbrEmpty || friendsEmpty ? "" : swipeWarning.value}
        </div>

        {/* Swipe Stage (Option B: The Dust Jacket) */}
        <div id="swipe-stage" class="dj-stage-root">
          <div class="dj-top-bar">
            <span class="dj-top-left">
              <span class="swipe-live-dot" aria-hidden="true" />
              <span id="swipe-card-counter">
                Card {swipeTotalDecisions.value + 1}
              </span>
              {mode === "discover" && moodLockPct > 0 ? (
                <span
                  class={canReveal ? "dj-mood-lock is-ready" : "dj-mood-lock"}
                  title="Mood calibration confidence"
                >
                  <span class="dj-mood-lock-bar" aria-hidden="true">
                    <span
                      class="dj-mood-lock-fill"
                      style={`width: ${moodLockPct}%`}
                    />
                  </span>
                  <span>{canReveal ? `Mood ${moodLockPct}%` : `${moodLockPct}%`}</span>
                </span>
              ) : null}
            </span>
            <span class="dj-top-cue" id="swipe-flip-hint">
              {flipHint}
            </span>
          </div>

          {(totalVotes === 0 || isFriends) && showDeck ? (
            <p class="swipe-intro-hint" id="swipe-intro-hint">
              {isTbr
                ? "Swipe your TBR — ♥ to shortlist, ★ to start reading tonight"
                : isFriends
                  ? "5★ favorites from your reading circle — ♥ to save to TBR, ★ to grab EPUB"
                  : `Swipe ${SWIPE_MIN_VOTES} books to dial in tonight's vibe — ♥ save TBR, ★ grab EPUB`}
            </p>
          ) : null}

          <div
            id="swipe-loading"
            class={
              showDeck || tbrEmpty || friendsEmpty
                ? "loading-box swipe-loading hidden"
                : "loading-box swipe-loading"
            }
          >
            <div class="spinner" />
            <p id="swipe-loading-text">{loadingText}</p>
          </div>

          {tbrEmpty ? (
            <div class="card swipe-empty-state" id="swipe-tbr-empty">
              <div class="eyebrow">
                {swipeWarning.value ? "Your TBR Shelf" : "TBR Cleared"}
              </div>
              <h3>
                {swipeWarning.value
                  ? "Your TBR shelf is empty"
                  : "You've been through your whole TBR"}
              </h3>
              <p class="muted">
                {swipeWarning.value ||
                  "No more books in tonight's pile — revisit your shortlist or start over."}
              </p>
              <div class="swipe-empty-actions">
                {tbrShortlistCount > 0 ? (
                  <button
                    type="button"
                    class="btn btn-primary btn-sm"
                    onClick={() => openTbrShortlist()}
                  >
                    View Shortlist ({tbrShortlistCount})
                  </button>
                ) : null}
                {tbrShortlistCount > 0 || !swipeWarning.value ? (
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    onClick={handleReset}
                  >
                    Start Over
                  </button>
                ) : null}
                <button
                  type="button"
                  class={
                    tbrShortlistCount > 0 || !swipeWarning.value
                      ? "btn btn-ghost btn-sm"
                      : "btn btn-primary btn-sm"
                  }
                  onClick={() => setSwipeMode("discover")}
                >
                  Browse New Books
                </button>
              </div>
            </div>
          ) : null}

          {friendsEmpty ? (
            <div class="card swipe-empty-state" id="swipe-friends-empty">
              <div class="eyebrow">Friends&apos; 5★</div>
              <h3>No friend 5★ picks yet</h3>
              <p class="muted">
                When friends in your bookshop finish and rate a book 4.5–5★,
                their unread favorites will gather here for you.
              </p>
              <div class="swipe-empty-actions">
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  onClick={() => setSwipeMode("discover")}
                >
                  Browse New Books
                </button>
              </div>
            </div>
          ) : null}

          <div id="swipe-deck-area" class={showDeck ? "dj-deck-area" : "dj-deck-area hidden"}>
            {/* Tilted Dust Jacket stack (active + next-book peek) */}
            <div id="swipe-deck" class="dj-deck" aria-live="polite">
              {peek ? (
                <div class="dj-peek" aria-hidden="true">
                  <BookCover
                    variant="jacket"
                    fallback="cloth"
                    className="dj-peek-cover"
                    title={peek.title}
                    author={peek.author}
                    coverUrl={peek.cover_url}
                    alt={peek.title}
                    loading="eager"
                  />
                </div>
              ) : null}

              {card ? (
                <SwipeCardJacket
                  key={cardKey}
                  card={card}
                  mode={mode}
                  blindDate={blindDate}
                  matchPct={cardMatchPct}
                  flipped={swipeCardFlipped.value}
                  flyDirection={flying}
                  onDecision={runDecision}
                  onFlip={toggleActiveCardFlip}
                />
              ) : null}
            </div>

            {/* Book title, vibe, metadata, wrapped tropes */}
            <div id="swipe-meta-below" class="dj-meta-below">
              {card ? (
                <Fragment>
                  <div class="dj-title-row">
                    <div class="dj-title-left">
                      <h3>{blindDate && !swipeCardFlipped.value ? "Mystery Book" : card.title}</h3>
                      <div class="dj-title-by">
                        {blindDate && !swipeCardFlipped.value
                          ? "Tap jacket to unwrap title & cover"
                          : card.author
                            ? `by ${card.author}`
                            : "Unknown author"}
                      </div>
                    </div>
                    <div class="dj-title-right">
                      {card.vibe ? <span class="dj-vibe-tag">{card.vibe}</span> : null}
                    </div>
                  </div>

                  <SwipeCommitmentStrip card={card} />

                  {cardCompHook ? (
                    <p class="swipe-card-hook">{cardCompHook}</p>
                  ) : null}

                  {showFrontWhy ? (
                    <p class="swipe-card-why">
                      <span aria-hidden="true">✦ </span>
                      {cardWhyForYou}
                    </p>
                  ) : null}

                  {cardRedFlag ? (
                    <p class="swipe-card-redflag">
                      <span aria-hidden="true">⚑ </span>
                      {cardRedFlag}
                    </p>
                  ) : null}

                  {cardTropes.length ? (
                    <div class="dj-tropes-wrap">
                      {cardTropes.map((trope, index) => {
                        const state = tropeChipState(tropePrefs, trope);
                        const chipClasses = ["swipe-trope-chip"];
                        if (state === "pinned") chipClasses.push("is-pinned");
                        if (state === "vetoed") chipClasses.push("is-vetoed");

                        return (
                          <button
                            key={`${trope}-${index}`}
                            type="button"
                            class={chipClasses.join(" ")}
                            data-swipe-trope={trope}
                            aria-label={tropeChipAria(trope, state)}
                            onClick={(event) => {
                              event.stopPropagation();
                              toggleSwipeTrope(trope);
                            }}
                          >
                            {state === "pinned" ? (
                              <span aria-hidden="true">♥</span>
                            ) : state === "vetoed" ? (
                              <span aria-hidden="true">×</span>
                            ) : null}
                            <span>{trope}</span>
                          </button>
                        );
                      })}
                    </div>
                  ) : null}
                </Fragment>
              ) : null}
            </div>

            {/* Calibration pulse on Left-swipe — makes learning visible & rewarding */}
            {calibrationPulse ? (
              <div
                key={calibrationPulse.id}
                class="dj-calibration-pulse"
                role="status"
                aria-live="polite"
              >
                <span class="dj-calibration-text">
                  <span aria-hidden="true">✓ </span>
                  {calibrationPulse.message}
                </span>
                {calibrationPulse.trope ? (
                  <button
                    type="button"
                    class="dj-calibration-veto"
                    onClick={() => vetoSwipeTrope(calibrationPulse.trope!)}
                  >
                    × Veto {calibrationPulse.trope}
                  </button>
                ) : null}
              </div>
            ) : null}

            {/* Live 1-line mood signal */}
            <div
              id="swipe-signal-line"
              class={signalVisible ? "dj-signal-line" : "dj-signal-line hidden"}
            >
              {leaning.length ? (
                <span>
                  Leaning ♥ <b>{leaning.join(", ")}</b>
                </span>
              ) : null}
              {rulingOut.length ? (
                <span>
                  Out <s>{rulingOut.join(", ")}</s>
                </span>
              ) : null}
            </div>

            {/* Ergonomic 3-button thumb-zone dock */}
            <div class="dj-dock dj-dock-trio">
              <button
                type="button"
                class="dj-big dj-pass-btn"
                id="swipe-no-btn"
                title={
                  isTbr
                    ? "Skip tonight (Left arrow)"
                    : "Not tonight — skip without hiding (Left arrow)"
                }
                aria-label={isTbr ? "Skip tonight" : "Not tonight — skip this book for now"}
                onClick={() => runDecision("no")}
              >
                <span aria-hidden="true">✕</span>
                <small>{isTbr ? "Skip" : "Pass"}</small>
              </button>

              <button
                type="button"
                class={
                  card?.has_epub && !isTbr
                    ? "dj-big dj-super-btn has-epub"
                    : "dj-big dj-super-btn"
                }
                id="swipe-super-btn"
                title={
                  isTbr
                    ? "Read tonight! Move to Currently Reading (Swipe up / Up arrow)"
                    : card?.has_epub
                      ? "Super Like — instant EPUB already on server! (Swipe up / Up arrow)"
                      : "Super Like — save to TBR & grab EPUB (Swipe up / Up arrow)"
                }
                aria-label={isTbr ? "Read tonight!" : "Grab EPUB"}
                onClick={() => runDecision("super")}
              >
                <span aria-hidden="true">★</span>
                {card?.has_epub && !isTbr ? (
                  <span class="dj-super-ready-dot" aria-hidden="true" />
                ) : null}
                <small>
                  {isTbr ? "Read now" : card?.has_epub ? "EPUB ready" : "Grab EPUB"}
                </small>
              </button>

              <button
                type="button"
                class="dj-big dj-yes-btn"
                id="swipe-yes-btn"
                title={
                  isTbr
                    ? "Shortlist this book (Right arrow)"
                    : "Save to TBR & lean into this vibe (Right arrow)"
                }
                aria-label={isTbr ? "Shortlist" : "Save to TBR"}
                onClick={() => runDecision("yes")}
              >
                <span aria-hidden="true">♥</span>
                <small>{isTbr ? "Shortlist" : "Save TBR"}</small>
              </button>
            </div>

            <div class="dj-dock-utilities">
              <button
                type="button"
                class="link-btn"
                id="swipe-undo-btn"
                title="Undo last swipe (Z)"
                disabled={history.length === 0 || flying !== null}
                onClick={() => {
                  undoLastSwipe();
                }}
              >
                ↩ Undo
              </button>
              <span class="muted" aria-hidden="true">·</span>
              <button
                type="button"
                class="link-btn"
                id="swipe-already-read-btn"
                title={
                  isTbr
                    ? "Mark as read and skip tonight (Swipe down / Down arrow)"
                    : "Add to your Read shelf and skip (Swipe down / Down arrow)"
                }
                onClick={() => runDecision("skip-read")}
              >
                ↓ Already read
              </button>
              {!isTbr ? (
                <Fragment>
                  <span class="muted" aria-hidden="true">·</span>
                  <button
                    type="button"
                    class="link-btn swipe-hide-forever-btn"
                    id="swipe-hide-forever-btn"
                    title="Hide forever — never recommend this book again"
                    onClick={() => runDecision("hide")}
                  >
                    Hide forever
                  </button>
                </Fragment>
              ) : null}
              {swipeTotalDecisions.value > 0 ? (
                <Fragment>
                  <span class="muted" aria-hidden="true">·</span>
                  <button
                    type="button"
                    class="link-btn"
                    id="swipe-reset-btn"
                    onClick={handleReset}
                  >
                    Start fresh
                  </button>
                </Fragment>
              ) : null}
            </div>

            <div
              id="swipe-reveal-bar"
              class={mode === "discover" && canReveal ? "dj-reveal-bar" : "dj-reveal-bar hidden"}
            >
              <button
                type="button"
                class="btn btn-primary btn-sm"
                id="swipe-synthesize-btn"
                disabled={!canReveal || swipeSynthesizing.value}
                onClick={() => {
                  void runSwipeSynthesize();
                }}
              >
                {swipeSynthesizing.value ? "Finding your matches…" : "✦ See My Book Matches"}
              </button>
            </div>

            <div class="swipe-kbd-hint" aria-hidden="true">
              <span>
                <kbd>←</kbd>
                {isTbr ? "Skip" : "Pass"}
              </span>
              <span>
                <kbd>↓</kbd>Read
              </span>
              <span>
                <kbd>Space</kbd>Flip
              </span>
              <span>
                <kbd>Z</kbd>Undo
              </span>
              <span>
                <kbd>↑</kbd>
                {isTbr ? "Read now" : "EPUB"}
              </span>
              <span>
                <kbd>→</kbd>
                {isTbr ? "Shortlist" : "TBR"}
              </span>
            </div>
          </div>
        </div>
      </div>

      {/* TBR Shortlist Reveal Panel */}
      <div
        id="swipe-tbr-shortlist"
        class={showTbrShortlist ? "card swipe-tbr-panel" : "card swipe-tbr-panel hidden"}
      >
        <div class="swipe-result-top">
          <div class="eyebrow" style="margin-bottom: 0;">
            My TBR · Tonight's Shortlist
          </div>
          <div class="swipe-match-nav-links">
            <button
              type="button"
              class="link-btn"
              id="swipe-tbr-keep-swiping-btn"
              onClick={handleCloseTbrShortlist}
            >
              ← Keep Swiping
            </button>
            <span class="muted" aria-hidden="true">
              ·
            </span>
            <button
              type="button"
              class="link-btn"
              id="swipe-tbr-start-over-btn"
              onClick={handleTbrStartOver}
            >
              Start Over
            </button>
          </div>
        </div>

        <div class="swipe-tbr-head">
          <h2 class="swipe-result-title">Tonight's TBR Shortlist</h2>
          <button
            type="button"
            class="btn btn-primary btn-sm swipe-tbr-roulette-btn"
            id="swipe-tbr-pick-random-btn"
            onClick={handlePickRandomTbr}
          >
            🎲 Pick One for Me
          </button>
        </div>

        {tbrPicked ? (
          <div class="swipe-tbr-pick">
            <BookCover
              variant="jacket"
              fallback="cloth"
              className="swipe-tbr-cover"
              title={tbrPicked.title}
              author={tbrPicked.author}
              coverUrl={tbrPicked.cover_url}
              alt={tbrPicked.title}
              loading="eager"
            />
            <div class="swipe-tbr-pick-info">
              <span class="swipe-top-pick-badge">Tonight's Pick</span>
              <h3 class="swipe-tbr-pick-title">{tbrPicked.title}</h3>
              {tbrPicked.author ? (
                <div class="swipe-tbr-pick-author">by {tbrPicked.author}</div>
              ) : null}
              {tbrPickedHook ? (
                <p class="swipe-card-hook">{tbrPickedHook}</p>
              ) : null}
              <SwipeCommitmentStrip card={tbrPicked} />
              <div class="swipe-tbr-pick-actions">
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  id="swipe-tbr-pick-start-btn"
                  onClick={() => {
                    void startReadingTbrCard(tbrPicked);
                  }}
                >
                  Start Reading
                </button>
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  id="swipe-tbr-pick-details-btn"
                  disabled={
                    tbrPicked.book_id === null ||
                    tbrPicked.book_id === undefined ||
                    openingDetailsId === tbrPicked.book_id
                  }
                  onClick={() => {
                    void handleOpenTbrCard(tbrPicked);
                  }}
                >
                  {openingDetailsId === tbrPicked.book_id ? "Opening…" : "Open Details"}
                </button>
              </div>
            </div>
          </div>
        ) : null}

        <div class="swipe-result-section-label swipe-tbr-list-label">
          Shortlisted · {likedCards.length}
        </div>

        {likedCards.length ? (
          <div class="swipe-tbr-list">
            {likedCards.map((item, index) => (
              <div class="swipe-tbr-row" key={`${item.title}-${index}`}>
                <BookCover
                  variant="jacket"
                  fallback="cloth"
                  className="swipe-tbr-thumb"
                  title={item.title}
                  author={item.author}
                  coverUrl={item.cover_url}
                  alt={item.title}
                  loading="lazy"
                />
                <div class="swipe-tbr-row-info">
                  <strong class="swipe-tbr-row-title">{item.title}</strong>
                  {item.author ? (
                    <span class="swipe-tbr-row-author">by {item.author}</span>
                  ) : null}
                  {item.has_epub ? (
                    <span class="swipe-epub-badge">↓ EPUB ready</span>
                  ) : null}
                </div>
                <div class="swipe-tbr-row-actions">
                  <button
                    type="button"
                    class="btn btn-primary btn-sm"
                    onClick={() => {
                      void startReadingTbrCard(item);
                    }}
                  >
                    Start Reading
                  </button>
                </div>
              </div>
            ))}
          </div>
        ) : (
          <p class="small muted swipe-tbr-empty-note">
            No shortlisted books yet — keep swiping and tap ♥ on the ones you're in
            the mood for tonight.
          </p>
        )}
      </div>

      {/* Match Reveal: Instant Book Recommendations + 1-Tap Save Mood */}
      <div
        id="swipe-result"
        class={showResult ? "swipe-match-view" : "swipe-match-view hidden"}
      >
        <div class="card swipe-match-banner">
          <div class="swipe-result-top">
            <div class="eyebrow" style="margin-bottom: 0;">
              Your Match · Tonight's Mood
            </div>
            <div class="swipe-match-nav-links">
              <button
                type="button"
                class="link-btn"
                id="swipe-keep-swiping-btn"
                onClick={handleKeepSwiping}
              >
                ← Keep Swiping
              </button>
              <span class="muted" aria-hidden="true">
                ·
              </span>
              <button
                type="button"
                class="link-btn"
                id="swipe-start-over-btn"
                onClick={handleStartOver}
              >
                Start Over
              </button>
            </div>
          </div>

          <h2 id="swipe-match-name-display" class="swipe-result-title">
            {resultName}
          </h2>
          <div id="swipe-result-stats" class="swipe-result-stats">
            {statsText || null}
          </div>

          <blockquote id="swipe-vibe-summary" class="swipe-vibe-summary">
            {vibeSummary}
          </blockquote>

          <div id="swipe-match-summary-pills" class="swipe-match-summary-pills">
            {profileTropes.map((trope, index) => (
              <span key={`trope-${trope}-${index}`} class="mini-pill">
                ♥ {trope}
              </span>
            ))}
            {profileAvoidTropes.map((trope, index) => (
              <span key={`avoid-${trope}-${index}`} class="mini-pill mini-pill-avoid">
                × {trope}
              </span>
            ))}
          </div>

          <div class="swipe-match-actions">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              id="swipe-save-only-btn"
              disabled={savingMood || moodSaved}
              onClick={() => {
                void handleSaveMood(false);
              }}
            >
              {moodSaved ? "✓ Saved to Moods" : "+ Save Mood for Later"}
            </button>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              id="swipe-toggle-edit-btn"
              onClick={() => setEditOpen((open) => !open)}
            >
              ✎ Rename / Tweak Mood
            </button>
          </div>

          <div
            id="swipe-edit-mood-panel"
            class={editOpen ? "swipe-edit-panel" : "swipe-edit-panel hidden"}
          >
            <div class="field-group">
              <label class="field-label" for="swipe-mood-name">
                Mood profile name
              </label>
              <input
                type="text"
                id="swipe-mood-name"
                maxLength={60}
                placeholder="e.g. Witty Slow-Burn Romantasy"
                value={swipeMatchName.value}
                onInput={(event) => {
                  swipeMatchName.value = event.currentTarget.value;
                }}
              />
            </div>

            <div class="swipe-result-pills">
              <div>
                <div class="field-label">Craving</div>
                <div id="swipe-result-tropes" class="pill-list">
                  {profileTropes.length ? (
                    profileTropes.map((trope, index) => (
                      <button
                        key={`${trope}-${index}`}
                        type="button"
                        class="mini-pill mini-pill-removable"
                        data-rm-win={trope}
                        title="Remove"
                        onClick={() => removeMoodTrope("tropes", trope)}
                      >
                        {trope} ×
                      </button>
                    ))
                  ) : (
                    <span class="small muted">None selected</span>
                  )}
                </div>
              </div>
              <div>
                <div class="field-label">Ruling out</div>
                <div id="swipe-result-avoid" class="pill-list">
                  {profileAvoidTropes.length ? (
                    profileAvoidTropes.map((trope, index) => (
                      <button
                        key={`${trope}-${index}`}
                        type="button"
                        class="mini-pill mini-pill-avoid mini-pill-removable"
                        data-rm-avoid={trope}
                        title="Remove"
                        onClick={() => removeMoodTrope("avoid_tropes", trope)}
                      >
                        {trope} ×
                      </button>
                    ))
                  ) : (
                    <span class="small muted">No strict exclusions</span>
                  )}
                </div>
              </div>
            </div>

            <div class="field-group" style="margin-top: 0.9rem;">
              <label class="field-label" for="swipe-mood-prompt">
                Mood recipe
              </label>
              <textarea
                id="swipe-mood-prompt"
                rows={2}
                value={swipeMoodPrompt.value}
                onInput={(event) => {
                  swipeMoodPrompt.value = event.currentTarget.value;
                }}
              />
            </div>

            <div class="refine-grid" style="margin-top: 0.85rem;">
              <label class="field-group">
                <span class="field-label">Spice</span>
                <select
                  id="swipe-mood-spice"
                  value={swipeMoodSpice.value}
                  onChange={(event) => {
                    swipeMoodSpice.value = event.currentTarget.value;
                  }}
                >
                  <option value="any">Any</option>
                  <option value="none / closed door">No spice / Closed door</option>
                  <option value="mild / fade to black">Mild / Fade to black</option>
                  <option value="medium / open door">Medium / Open door</option>
                  <option value="high / spicy">High / Very spicy</option>
                </select>
              </label>
              <label class="field-group">
                <span class="field-label">Length</span>
                <select
                  id="swipe-mood-length"
                  value={swipeMoodLength.value}
                  onChange={(event) => {
                    swipeMoodLength.value = event.currentTarget.value;
                  }}
                >
                  <option value="any">Any</option>
                  <option value="short">Short (&lt; 300p)</option>
                  <option value="medium">Medium (300–450p)</option>
                  <option value="long">Chunky (450p+)</option>
                </select>
              </label>
            </div>

            <div class="cta-buttons" style="margin-top: 1rem;">
              <button
                type="button"
                class="btn btn-primary btn-sm"
                id="swipe-save-and-find-btn"
                disabled={savingMood}
                onClick={() => {
                  void handleSaveMood(true);
                }}
              >
                ✦ Save &amp; Refresh Matches
              </button>
            </div>
          </div>
        </div>

        {/* Recommended Books Feed */}
        <div
          id="swipe-rec-warning"
          class={matchError ? "banner banner-info" : "banner banner-info hidden"}
        >
          {matchError}
        </div>
        <div
          id="swipe-rec-loading"
          class={swipeMatchLoading.value ? "loading-box" : "loading-box hidden"}
        >
          <div class="spinner" />
          <p id="swipe-rec-loading-text">{matchLoadingText}</p>
          <span id="swipe-rec-loading-elapsed" class="small muted">
            {swipeMatchElapsedText.value}
          </span>
        </div>
        <div
          id="swipe-rec-enrich-status"
          class={showMatchEnrich ? "rec-enrich-status" : "rec-enrich-status hidden"}
          aria-live="polite"
        >
          <span class="rec-enrich-dot" aria-hidden="true" />
          <span id="swipe-rec-enrich-text">{matchEnrichText}</span>
        </div>
        <div id="swipe-rec-results" class="book-grid">
          {recs.map((book, index) => {
            const boundaryIndex = batchStarts.indexOf(index);
            return (
              <Fragment key={`${book.title}-${index}`}>
                {boundaryIndex >= 0 ? (
                  <div class="rec-batch-divider">
                    <span>Page {toRoman(2 + boundaryIndex)} · More matches</span>
                  </div>
                ) : null}
                <RecBookCard
                  book={book}
                  index={index}
                  variant="swipe"
                  isTopPick={index === 0}
                />
              </Fragment>
            );
          })}
          {showNoMatches ? (
            <div class="card">
              <p class="muted">
                No matches found — tap Keep Swiping or tweak the mood above.
              </p>
            </div>
          ) : null}
        </div>

        <div
          id="swipe-rec-more-wrap"
          class={showMoreWrap ? "rec-load-more" : "rec-load-more hidden"}
        >
          <div id="swipe-rec-more-sentinel" aria-hidden="true" ref={sentinelRef} />
          <div
            id="swipe-rec-more-idle"
            class={moreIdleVisible ? "rec-load-more-row" : "rec-load-more-row hidden"}
          >
            <span id="swipe-rec-more-hint" class="small muted">
              {moreHint}
            </span>
            <button
              type="button"
              class="btn btn-secondary btn-sm"
              id="swipe-rec-more-btn"
              onClick={() => {
                void loadMoreSwipeMatches({ auto: false });
              }}
            >
              + Load 6 More
            </button>
          </div>
          <div
            id="swipe-rec-more-loading"
            class={
              swipeMatchLoadingMore.value
                ? "rec-load-more-loading"
                : "rec-load-more-loading hidden"
            }
          >
            <div class="spinner spinner-sm" />
            <span id="swipe-rec-more-text">
              {swipeMatchStatus.value || "Digging deeper for more matches…"}
            </span>
            <button
              type="button"
              class="link-btn"
              id="swipe-rec-more-stop-btn"
              onClick={handleStopMore}
            >
              Stop
            </button>
          </div>
          <div
            id="swipe-rec-more-end"
            class={swipeMatchExhausted.value ? "small muted" : "small muted hidden"}
          >
            {moreEndText}
          </div>
        </div>

        {/* Collapsible list of swipe cards she liked */}
        <details
          id="swipe-liked-books-wrap"
          class={
            likedCards.length
              ? "history-drawer swipe-liked-drawer"
              : "history-drawer swipe-liked-drawer hidden"
          }
          open={likedOpen}
          onToggle={(event) => setLikedOpen(event.currentTarget.open)}
        >
          <summary>
            Books you swiped Yes on (<span id="swipe-liked-count">{likedCards.length}</span>)
          </summary>
          <div
            id="swipe-result-liked-books"
            class="swipe-liked-list"
            style="margin-top: 0.6rem;"
          >
            {likedEntries.map((entry, index) => (
              <LikedBookRow key={`${entry.card.title}-${index}`} entry={entry} />
            ))}
          </div>
        </details>
      </div>
    </section>
  );
}

export default SwipeView;
