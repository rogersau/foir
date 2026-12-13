/**
 * Save Current Mood modal.
 *
 * A Preact port of `initSaveMoodModal()` in `app/static/app.js` and the
 * `#save-mood-modal` markup in `app/static/index.html`. The legacy sheet only
 * had a name field; the preview below is a read-only summary of the signals
 * that `saveCurrentMood()` will persist so the reader can see exactly what the
 * preset captures before saving.
 */

import { useEffect, useRef, useState } from "preact/hooks";

import { formatSpiceLabel } from "../../lib/format";
import { closeSaveMoodModal, saveMoodModalOpen } from "../../state/app";
import {
  completedSeriesOnly,
  lengthPref,
  moodText,
  saveCurrentMood,
  selectedAvoidTropes,
  selectedTropes,
  selectedWarnings,
  similarAuthors,
  similarTo,
  spicePref,
  standaloneOnly,
} from "../../state/discover";

const LENGTH_LABELS: Readonly<Record<string, string>> = {
  any: "Any length",
  short: "Short (< 300p)",
  medium: "Medium (300–450p)",
  long: "Chunky (450p+)",
};

function formatLengthLabel(value: string): string {
  return LENGTH_LABELS[value] || value || "Any length";
}

function formatSeriesLabel(standalone: boolean, completed: boolean): string {
  if (standalone && completed) return "Standalone & completed only";
  if (standalone) return "Standalone only";
  if (completed) return "Completed series only";
  return "Any series";
}

function summariseList(values: readonly string[], limit = 8): string[] {
  return values.slice(0, limit);
}

function useEscapeToClose(open: boolean, onClose: () => void): void {
  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (event: KeyboardEvent): void => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", handleKeyDown);
    return () => document.removeEventListener("keydown", handleKeyDown);
  }, [open, onClose]);
}

export function SaveMoodModal() {
  const open = saveMoodModalOpen.value;

  const [name, setName] = useState("");
  const [saving, setSaving] = useState(false);
  const nameInputRef = useRef<HTMLInputElement | null>(null);

  useEscapeToClose(open, closeSaveMoodModal);

  useEffect(() => {
    if (!open) return;
    setName("");
    setSaving(false);
    const raf = requestAnimationFrame(() => {
      nameInputRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [open]);

  const tropes = Array.from(selectedTropes.value);
  const avoidedTropes = Array.from(selectedAvoidTropes.value);
  const warnings = Array.from(selectedWarnings.value);
  const spiceLabel = formatSpiceLabel(spicePref.value) || "Any spice";
  const lengthLabel = formatLengthLabel(lengthPref.value);
  const seriesLabel = formatSeriesLabel(
    standaloneOnly.value,
    completedSeriesOnly.value,
  );
  const prompt = moodText.value.trim();
  const bookCount = similarTo.value.trim()
    ? similarTo.value.split(",").filter((item) => item.trim()).length
    : 0;
  const authorCount = similarAuthors.value.trim()
    ? similarAuthors.value.split(",").filter((item) => item.trim()).length
    : 0;

  async function handleSubmit(event: Event): Promise<void> {
    event.preventDefault();
    if (saving) return;

    const trimmed = name.trim();
    if (!trimmed) return;

    setSaving(true);
    try {
      await saveCurrentMood(trimmed);
    } finally {
      setSaving(false);
    }
  }

  if (!open) return null;

  return (
    <div
      id="save-mood-modal"
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="save-mood-title"
    >
      <div class="modal-backdrop" id="close-mood-backdrop" onClick={closeSaveMoodModal} />
      <div class="modal-card" style="width: min(440px, 100%);">
        <div class="row-between nowrap">
          <h3 id="save-mood-title">Save Current Mood</h3>
          <button
            type="button"
            class="icon-btn"
            id="close-mood-btn"
            aria-label="Close"
            onClick={closeSaveMoodModal}
          >
            ×
          </button>
        </div>
        <p class="muted small" style="margin-top: 0.4rem;">
          Saves your selected tropes, avoid list, spice, length, and vibe prompt as a
          one-tap preset.
        </p>

        <div
          class="save-mood-preview"
          style="margin-top: 0.85rem; padding: 0.75rem 0.85rem; background: var(--page-tint); border: 1px solid var(--rule-soft); border-radius: var(--radius);"
        >
          <div class="small muted" style="margin-bottom: 0.35rem;">
            This preset will remember:
          </div>

          <div class="row-between small" style="gap: 0.35rem 0.75rem;">
            <span>
              <strong>{tropes.length}</strong> trope{tropes.length === 1 ? "" : "s"}
            </span>
            <span>
              <strong>{avoidedTropes.length + warnings.length}</strong> to avoid
            </span>
            <span>{spiceLabel}</span>
            <span>{lengthLabel}</span>
            <span>{seriesLabel}</span>
          </div>

          {tropes.length > 0 ? (
            <div class="pill-list" style="margin-top: 0.5rem;">
              {summariseList(tropes).map((trope) => (
                <span class="mini-pill" key={trope}>
                  {trope}
                </span>
              ))}
              {tropes.length > 8 ? (
                <span class="mini-pill">+{tropes.length - 8} more</span>
              ) : null}
            </div>
          ) : (
            <p class="small muted" style="margin: 0.5rem 0 0;">
              No tropes picked yet — this preset will save your vibe and preferences.
            </p>
          )}

          {avoidedTropes.length + warnings.length > 0 ? (
            <p class="small muted" style="margin: 0.5rem 0 0;">
              Avoiding: {[...avoidedTropes, ...warnings].slice(0, 6).join(", ")}
              {avoidedTropes.length + warnings.length > 6 ? "…" : ""}
            </p>
          ) : null}

          {bookCount + authorCount > 0 ? (
            <p class="small muted" style="margin: 0.35rem 0 0;">
              Similar to: {bookCount} book{bookCount === 1 ? "" : "s"} · {authorCount}{" "}
              author{authorCount === 1 ? "" : "s"}
            </p>
          ) : null}

          {prompt ? (
            <p
              class="small muted"
              style="margin: 0.5rem 0 0; font-style: italic; white-space: pre-wrap;"
            >
              “{prompt.length > 180 ? `${prompt.slice(0, 180)}…` : prompt}”
            </p>
          ) : null}
        </div>

        <form id="save-mood-form" class="stack" style="margin-top: 0.85rem;" onSubmit={handleSubmit}>
          <input
            type="text"
            id="mood-name-input"
            placeholder="e.g. Rainy Autumn Fantasy"
            maxLength={60}
            required
            value={name}
            ref={nameInputRef}
            onInput={(event) => setName(event.currentTarget.value)}
          />
          <button type="submit" class="btn btn-primary" disabled={saving}>
            {saving ? "Saving…" : "Save Mood Preset"}
          </button>
        </form>
      </div>
    </div>
  );
}

export default SaveMoodModal;
