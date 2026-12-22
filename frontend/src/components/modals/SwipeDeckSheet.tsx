/**
 * Deck Mix & Presentation sheet for Mood Swipe (Option B).
 *
 * Groups discovery mix selection (Comfort Hits / Balanced / Hidden Gems),
 * the persistent Blind Date cover-wrap switch, and active hangover seed
 * controls into a single calm library-slip sheet so the main swipe screen
 * stays focused on the book.
 */

import { createPortal } from "preact/compat";
import { useEffect } from "preact/hooks";

import type { DiscoveryDial, SwipeMode } from "../../api/types";
import type { SwipeHangoverBook } from "../../state/swipe";

export interface SwipeDeckSheetProps {
  open: boolean;
  mode: SwipeMode;
  dial: DiscoveryDial;
  blindDate: boolean;
  hangoverBook: SwipeHangoverBook | null;
  leaning: readonly string[];
  rulingOut: readonly string[];
  onClose: () => void;
  onSelectDial: (dial: DiscoveryDial) => void;
  onToggleBlindDate: () => void;
  onClearHangover: () => void;
}

const DIAL_ITEMS: ReadonlyArray<{
  value: DiscoveryDial;
  label: string;
  description: string;
}> = [
  {
    value: "comfort",
    label: "Comfort Hits",
    description: "Popular favorites closely matching your shelves",
  },
  {
    value: "balanced",
    label: "Balanced",
    description: "Familiar picks mixed with fresh discoveries",
  },
  {
    value: "hidden_gems",
    label: "Hidden Gems",
    description: "Under-read titles outside the main spotlight",
  },
];

export function SwipeDeckSheet({
  open,
  mode,
  dial,
  blindDate,
  hangoverBook,
  leaning,
  rulingOut,
  onClose,
  onSelectDial,
  onToggleBlindDate,
  onClearHangover,
}: SwipeDeckSheetProps) {
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") {
        event.stopPropagation();
        onClose();
      }
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const isDiscover = mode === "discover";
  const hasSignal = leaning.length > 0 || rulingOut.length > 0;

  const content = (
    <div
      id="swipe-deck-sheet"
      class="modal swipe-sheet-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="swipe-sheet-title"
    >
      <div class="modal-backdrop" onClick={onClose} />
      <div class="modal-card swipe-sheet-card">
        <div class="swipe-sheet-head">
          <div class="eyebrow" id="swipe-sheet-title" style="margin-bottom: 0;">
            {isDiscover ? "Deck Mix & Presentation" : "Deck Presentation"}
          </div>
          <button
            type="button"
            class="icon-btn"
            aria-label="Close deck options"
            onClick={onClose}
          >
            ×
          </button>
        </div>

        {isDiscover ? (
          <div class="swipe-sheet-section">
            <div class="swipe-sheet-radio-list" role="radiogroup" aria-label="Discovery mix">
              {DIAL_ITEMS.map((item) => {
                const selected = dial === item.value;
                return (
                  <button
                    key={item.value}
                    type="button"
                    role="radio"
                    aria-checked={selected ? "true" : "false"}
                    class={
                      selected
                        ? "swipe-sheet-radio is-selected"
                        : "swipe-sheet-radio"
                    }
                    onClick={() => onSelectDial(item.value)}
                  >
                    <span class="swipe-sheet-radio-copy">
                      <span class="swipe-sheet-radio-label">{item.label}</span>
                      <span class="swipe-sheet-radio-desc">{item.description}</span>
                    </span>
                    <span class="swipe-sheet-radio-mark" aria-hidden="true">
                      {selected ? "●" : "○"}
                    </span>
                  </button>
                );
              })}
            </div>
          </div>
        ) : null}

        <div class="swipe-sheet-section swipe-sheet-switch-row">
          <div class="swipe-sheet-switch-copy">
            <span class="swipe-sheet-switch-title">✦ Blind Date mode</span>
            <span class="swipe-sheet-switch-desc">
              Wrap covers in brown paper so you judge by voice &amp; tropes.
            </span>
          </div>
          <button
            type="button"
            id="swipe-blind-date-btn"
            role="switch"
            aria-checked={blindDate ? "true" : "false"}
            class={blindDate ? "swipe-switch is-on" : "swipe-switch"}
            onClick={onToggleBlindDate}
          >
            <span class="swipe-switch-thumb" aria-hidden="true" />
          </button>
        </div>

        {isDiscover && hangoverBook ? (
          <div class="swipe-sheet-section swipe-sheet-hangover">
            <div class="swipe-sheet-hangover-copy">
              <span class="swipe-sheet-label">Book hangover seed</span>
              <span class="swipe-sheet-hangover-title">
                Books like “{hangoverBook.title}”
              </span>
            </div>
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              onClick={() => {
                onClearHangover();
                onClose();
              }}
            >
              × Clear
            </button>
          </div>
        ) : null}

        {isDiscover && hasSignal ? (
          <div class="swipe-sheet-section swipe-sheet-signal">
            <span class="swipe-sheet-label">Tonight’s live signal</span>
            <div class="swipe-sheet-signal-lines">
              {leaning.length ? (
                <span>
                  Leaning ♥ <b>{leaning.join(", ")}</b>
                </span>
              ) : null}
              {rulingOut.length ? (
                <span>
                  Ruling out <s>{rulingOut.join(", ")}</s>
                </span>
              ) : null}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );

  return typeof document !== "undefined" ? createPortal(content, document.body) : content;
}

export default SwipeDeckSheet;
