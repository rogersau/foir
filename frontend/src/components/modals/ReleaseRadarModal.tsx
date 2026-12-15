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
import BookCover from "../BookCover";
import EpubGrabPanel from "../EpubGrabPanel";
import {
  activeTab,
  addReleaseToTbr,
  checkReleases,
  closeReleaseRadarModal,
  dismissReleaseAlert,
  loadReleaseAlerts,
  markReleasesSeen,
  refreshHeaderStats,
  releaseAlerts,
  releaseChecking,
  releaseLastCheckedAt,
  releaseLoading,
  releaseRadarModalOpen,
  releaseUnreadCount,
  switchTab,
} from "../../state/app";
import { loadShelves } from "../../state/shelves";
import { addToWatchlist, findWatchedItem } from "../../state/watchlist";

type ReleaseAlertWithSnippet = ReleaseAlert & {
  description?: string | null;
  blurb?: string | null;
};

function formatLastChecked(value: string): string {
  if (!value) {
    return "Not checked yet — tap Check Now to scan your series & authors";
  }
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return "Checked recently";
  return `Last checked ${dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  })}`;
}

function alertSnippet(alert: ReleaseAlert): string {
  const extended = alert as ReleaseAlertWithSnippet;
  const raw = (extended.description || extended.blurb || "").trim();
  if (!raw) return "";
  return raw.replace(/\s+/g, " ");
}

/** True when a release's publication date is on or before today. */
function isAlertPublished(alert: ReleaseAlert): boolean {
  const now = new Date();
  const todayY = now.getFullYear();
  const todayM = now.getMonth() + 1;
  const todayD = now.getDate();

  const rd = (alert.release_date || "").trim();
  if (rd) {
    const fullMatch = rd.match(/^(\d{4})-(\d{2})-(\d{2})/);
    if (fullMatch) {
      const y = Number(fullMatch[1]);
      const m = Number(fullMatch[2]);
      const d = Number(fullMatch[3]);
      if (y !== todayY) return y < todayY;
      if (m !== todayM) return m < todayM;
      return d <= todayD;
    }
    const ymMatch = rd.match(/^(\d{4})-(\d{2})$/);
    if (ymMatch) {
      const y = Number(ymMatch[1]);
      const m = Number(ymMatch[2]);
      if (y !== todayY) return y < todayY;
      return m <= todayM;
    }
    const yMatch = rd.match(/^(\d{4})$/);
    if (yMatch) {
      return Number(yMatch[1]) <= todayY;
    }
    const parsed = new Date(rd);
    if (!Number.isNaN(parsed.getTime())) {
      return parsed.getTime() <= now.getTime();
    }
  }

  if (alert.published_year !== null && alert.published_year !== undefined) {
    return alert.published_year <= todayY;
  }

  return false;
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
  const [watchPendingId, setWatchPendingId] = useState<number | null>(null);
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

  async function handleWatchAlert(alert: ReleaseAlert): Promise<void> {
    if (watchPendingId !== null) return;
    setWatchPendingId(alert.id);
    try {
      await addToWatchlist({
        title: alert.title,
        author: alert.author || "",
        isbn: alert.isbn || "",
        cover_url: alert.cover_url || "",
        release_date: alert.release_date || "",
        published_year: alert.published_year ?? null,
        series_name: alert.series_name || "",
        series_position: alert.series_position ?? null,
        auto_download: true,
      });
    } finally {
      setWatchPendingId(null);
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
          <div style="display: flex; align-items: center; gap: 0.45rem; flex-wrap: wrap;">
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              onClick={() => {
                closeReleaseRadarModal();
                switchTab("shelves", { shelf: "watchlist" });
              }}
            >
              ◎ Watch List →
            </button>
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
            const watchingNow = watchPendingId === alert.id;
            const alreadyWatched = Boolean(
              findWatchedItem(alert.title, alert.author || ""),
            );
            const dismissing = dismissPendingId === alert.id;
            const snippet = alertSnippet(alert);
            const published = isAlertPublished(alert);

            const addTbrBtn = (
              <button
                type="button"
                class="btn btn-primary btn-sm release-add-tbr-btn"
                data-id={alert.id}
                disabled={adding}
                onClick={() => void handleAddToTbr(alert)}
              >
                {adding ? "Adding…" : "+ Add to TBR"}
              </button>
            );

            const dismissBtn = (
              <button
                type="button"
                class="btn btn-ghost btn-sm release-dismiss-btn"
                data-id={alert.id}
                disabled={dismissing}
                onClick={() => void handleDismiss(alert)}
              >
                Dismiss
              </button>
            );

            return (
              <div
                class={`release-alert-card${alert.status === "new" ? " is-new" : ""}`}
                data-alert-id={alert.id}
                key={alert.id}
              >
                <BookCover
                  variant="card"
                  fallback="cloth"
                  className="release-alert-book-cover"
                  title={alert.title}
                  author={alert.author}
                  coverUrl={alert.cover_url}
                  alt={alert.title}
                  loading="lazy"
                />
                <div class="release-alert-body">
                  <span class="release-alert-type">{typeLabel}</span>
                  <div class="release-alert-title">{alert.title}</div>
                  <div class="small muted">{alert.author || "Unknown author"}</div>
                  {alert.trigger_label ? (
                    <div class="release-alert-trigger">{alert.trigger_label}</div>
                  ) : null}
                  {snippet ? <p class="release-alert-blurb">{snippet}</p> : null}
                  <div class="release-alert-actions">
                    {published ? (
                      <>
                        <EpubGrabPanel
                          book={{
                            title: alert.title,
                            author: alert.author || "",
                            isbn: alert.isbn || undefined,
                            cover_url: alert.cover_url || undefined,
                            published_year: alert.published_year ?? null,
                            series_name: alert.series_name || undefined,
                            series_position: alert.series_position ?? null,
                          }}
                          compact
                          buttonVariant="outline"
                          leadingActions={addTbrBtn}
                          context={{
                            onSaved: () => {
                              void refreshHeaderStats();
                              if (activeTab.value === "shelves") {
                                void loadShelves();
                              }
                            },
                          }}
                        />
                        {dismissBtn}
                      </>
                    ) : (
                      <>
                        <button
                          type="button"
                          class={
                            alreadyWatched
                              ? "btn btn-secondary btn-sm"
                              : "btn btn-primary btn-sm"
                          }
                          disabled={alreadyWatched || watchingNow}
                          title="Auto-download EPUB as soon as this book comes out"
                          onClick={() => void handleWatchAlert(alert)}
                        >
                          {alreadyWatched
                            ? "✓ Watching"
                            : watchingNow
                              ? "Watching…"
                              : "◎ Watch & Auto-DL"}
                        </button>
                        {addTbrBtn}
                        {dismissBtn}
                      </>
                    )}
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
