/**
 * Release Radar modal.
 *
 * Port of the legacy `#release-radar-modal` markup and
 * `renderReleaseRadarList()` / `initReleaseRadar()` in `app/static/app.js`:
 * scan for new series installments and favorite-author releases, add one to
 * the TBR shelf, or dismiss it. Opening the sheet clears the unread badge via
 * `markReleasesSeen()` (the same behaviour as the legacy open handler).
 */

import { useEffect, useState } from "preact/hooks";

import type { ReleaseAlert } from "../../api/types";
import {
  activeTab,
  addReleaseToTbr,
  checkReleases,
  closeReleaseRadarModal,
  dismissReleaseAlert,
  loadReleaseAlerts,
  markReleasesSeen,
  releaseAlerts,
  releaseChecking,
  releaseLastCheckedAt,
  releaseLoading,
  releaseRadarModalOpen,
  releaseUnreadCount,
} from "../../state/app";
import { loadShelves } from "../../state/shelves";

function formatLastChecked(value: string): string {
  if (!value) {
    return "Not checked yet — tap Check Now to scan your series & authors";
  }
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return "Checked recently";
  return `Last checked ${dt.toLocaleDateString()} ${dt.toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
  })}`;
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

export function ReleaseRadarModal() {
  const open = releaseRadarModalOpen.value;
  const alerts = releaseAlerts.value;
  const loading = releaseLoading.value;
  const checking = releaseChecking.value;

  const [tbrPendingId, setTbrPendingId] = useState<number | null>(null);
  const [dismissPendingId, setDismissPendingId] = useState<number | null>(null);

  useEscapeToClose(open, closeReleaseRadarModal);

  useEffect(() => {
    if (!open) return;

    // `openReleaseRadarModal()` already kicks off the list request. This guard
    // also makes direct signal opens (or remounts) load the radar, then clears
    // the badge once the response is in.
    if (releaseLoading.value) return;
    void loadReleaseAlerts().then(() => {
      if (releaseUnreadCount.value > 0) void markReleasesSeen();
    });
  }, [open]);

  async function handleAddToTbr(alert: ReleaseAlert): Promise<void> {
    if (tbrPendingId !== null) return;
    setTbrPendingId(alert.id);
    try {
      const result = await addReleaseToTbr(alert.id);
      if (result && activeTab.value === "shelves") {
        void loadShelves();
      }
    } finally {
      setTbrPendingId(null);
    }
  }

  async function handleDismiss(alert: ReleaseAlert): Promise<void> {
    if (dismissPendingId !== null) return;
    setDismissPendingId(alert.id);
    try {
      await dismissReleaseAlert(alert.id);
    } finally {
      setDismissPendingId(null);
    }
  }

  if (!open) return null;

  return (
    <div
      id="release-radar-modal"
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="release-radar-title"
    >
      <div
        class="modal-backdrop"
        id="close-release-radar-backdrop"
        onClick={closeReleaseRadarModal}
      />
      <div class="modal-card release-radar-modal-card">
        <div class="row-between nowrap">
          <div>
            <div class="eyebrow" style="margin-bottom: 0.2rem;">
              Release Radar · New &amp; Upcoming
            </div>
            <h3 id="release-radar-title">New Releases For You</h3>
          </div>
          <button
            type="button"
            class="icon-btn"
            id="close-release-radar-btn"
            aria-label="Close"
            onClick={closeReleaseRadarModal}
          >
            ×
          </button>
        </div>

        <p class="muted small" style="margin-top: 0.35rem;">
          Watches series you're reading for the next book and authors you've read a lot
          of for brand-new releases.
        </p>

        <div
          class="row-between"
          style="margin-top: 0.75rem; margin-bottom: 0.75rem; flex-wrap: wrap; gap: 0.5rem;"
        >
          <span class="small muted" id="release-radar-last-checked">
            {formatLastChecked(releaseLastCheckedAt.value)}
          </span>
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            id="release-radar-check-btn"
            disabled={checking}
            onClick={() => void checkReleases()}
          >
            {checking ? "Scanning…" : "↻ Check Now"}
          </button>
        </div>

        <div id="release-radar-list" class="release-radar-list">
          {loading && alerts.length === 0 ? (
            <p class="small muted">Checking for new releases…</p>
          ) : null}

          {!loading && alerts.length === 0 ? (
            <p class="small muted">
              No new series installments or author releases right now. Tap{" "}
              <strong>↻ Check Now</strong> to scan your library!
            </p>
          ) : null}

          {alerts.map((alert) => {
            const isSeries = alert.alert_type === "series_next";
            const typeLabel = isSeries ? "Next in Series" : "New Author Release";
            const adding = tbrPendingId === alert.id;
            const dismissing = dismissPendingId === alert.id;

            return (
              <div
                class={`release-alert-card${alert.status === "new" ? " is-new" : ""}`}
                data-alert-id={alert.id}
                key={alert.id}
              >
                {alert.cover_url ? (
                  <div class="release-alert-cover">
                    <img
                      src={alert.cover_url}
                      alt={alert.title}
                      loading="lazy"
                    />
                  </div>
                ) : (
                  <div class="release-alert-cover">{alert.title}</div>
                )}
                <div class="release-alert-body">
                  <span class="release-alert-type">{typeLabel}</span>
                  <div class="release-alert-title">{alert.title}</div>
                  <div class="small muted">{alert.author || "Unknown author"}</div>
                  <div class="release-alert-trigger">{alert.trigger_label || ""}</div>
                  <div class="release-alert-actions">
                    <button
                      type="button"
                      class="btn btn-primary btn-sm release-add-tbr-btn"
                      data-id={alert.id}
                      disabled={adding}
                      onClick={() => void handleAddToTbr(alert)}
                    >
                      {adding ? "Adding…" : "+ Add to TBR"}
                    </button>
                    <button
                      type="button"
                      class="btn btn-ghost btn-sm release-dismiss-btn"
                      data-id={alert.id}
                      disabled={dismissing}
                      onClick={() => void handleDismiss(alert)}
                    >
                      Dismiss
                    </button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

export default ReleaseRadarModal;
