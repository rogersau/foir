/**
 * Wish List / Request a Change modal.
 *
 * Backed by the Signals actions in `src/state/app.ts`:
 * - friendly availability status pill + copy
 * - starter chips and a context-tagged request form (`page_context` uses the
 *   friendly name of the tab that is open right now)
 * - past/active wishes with status pills, timestamps, replies, and per-thread
 *   follow-up forms
 * - the "reload to see it" banner when an active request transitions to
 *   completed, plus the 6s polling lifecycle while work is in progress
 */

import { useEffect, useRef, useState } from "preact/hooks";

import type { ChangeRequest } from "../../api/types";
import { ACTIVE_CHANGE_STATUSES } from "../../lib/constants";
import { formatChangeStatus, tabFriendlyName } from "../../lib/format";
import {
  activeTab,
  changeRequestModalOpen,
  changeRequests,
  changeRequestsLoading,
  changeRequestStatus,
  closeChangeRequestModal,
  createChangeRequest,
  followUpChangeRequest,
  loadChangeRequestStatus,
  loadChangeRequests,
  readerSettings,
  startChangeReqPolling,
  stopChangeReqPolling,
} from "../../state/app";

const STARTERS: ReadonlyArray<{ label: string; prefix: string }> = [
  { label: "On this page…", prefix: "On this page, could you " },
  { label: "Add a feature…", prefix: "Add a feature so I can " },
  { label: "Fix a bug…", prefix: "Fix an issue where " },
];

const NAP_MESSAGE = "Wish list is taking a quick nap — try again in a bit.";

function formatWhen(value: string): string {
  if (!value) return "";
  const dt = new Date(value);
  if (Number.isNaN(dt.getTime())) return value;
  return dt.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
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

export function ChangeRequestModal() {
  const open = changeRequestModalOpen.value;
  const items = changeRequests.value;
  const status = changeRequestStatus.value;

  const [description, setDescription] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [followUpDrafts, setFollowUpDrafts] = useState<Record<number, string>>({});
  const [followUpPendingId, setFollowUpPendingId] = useState<number | null>(null);
  const [showReloadBanner, setShowReloadBanner] = useState(false);
  const [statusError, setStatusError] = useState("");

  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const knownStatusesRef = useRef<Map<number, string>>(new Map());

  const hasActive = items.some((item) => ACTIVE_CHANGE_STATUSES.has(item.status));
  const statusSignature = items.map((item) => `${item.id}:${item.status}`).join("|");
  const adminName = readerSettings.value?.admin_name?.trim() || "the admin";
  const currentTab = tabFriendlyName(activeTab.value);

  const requiresApproval = Boolean(status?.requires_approval);
  const reachable = Boolean(status?.reachable) && !statusError;
  const canSubmit = requiresApproval || reachable;
  const connectionText = requiresApproval
    ? `Your wishes go to ${adminName} for approval before being built.`
    : statusError
      ? statusError
      : status
        ? reachable
          ? "Ready to take your wish."
          : `Wish list is taking a quick nap — let ${adminName} know or try again in a bit.`
        : "Checking availability…";
  const connectionPill = requiresApproval
    ? "Approval Queue"
    : statusError
      ? "Resting"
      : !status
        ? "Checking…"
        : reachable
          ? "Ready"
          : "Resting";

  useEscapeToClose(open, closeChangeRequestModal);

  function refreshStatus(): void {
    void loadChangeRequestStatus().then((result) => {
      if (result || changeRequestStatus.value?.reachable) {
        setStatusError("");
        return;
      }
      setStatusError(NAP_MESSAGE);
    });
  }

  // Prime the list on open. `openChangeRequestModal()` already sets the
  // loading flag synchronously, so this only fetches for direct signal opens.
  useEffect(() => {
    if (!open) return;
    setStatusError("");
    if (!changeRequestsLoading.value) {
      void loadChangeRequests({ refresh: true, quiet: true });
    }
    refreshStatus();
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const timer = setTimeout(() => textareaRef.current?.focus(), 50);
    return () => clearTimeout(timer);
  }, [open]);

  // Notice active -> completed transitions once per request and offer a reload.
  useEffect(() => {
    if (!open) return;

    let newlyCompleted = false;
    for (const item of changeRequests.value) {
      const previous = knownStatusesRef.current.get(item.id);
      if (
        previous &&
        ACTIVE_CHANGE_STATUSES.has(previous) &&
        item.status === "completed"
      ) {
        newlyCompleted = true;
      }
      knownStatusesRef.current.set(item.id, item.status);
    }
    if (newlyCompleted) setShowReloadBanner(true);
  }, [open, statusSignature]);

  // Poll while the sheet is open and at least one request is still moving.
  useEffect(() => {
    if (!open) return;
    if (hasActive) startChangeReqPolling();
    return () => stopChangeReqPolling();
  }, [open, hasActive]);

  // If the parent unmounts the sheet mid-poll, don't leave the interval behind.
  useEffect(() => () => stopChangeReqPolling(), []);

  function applyStarter(prefix: string): void {
    if (!description.trim()) setDescription(prefix);
    requestAnimationFrame(() => {
      const el = textareaRef.current;
      if (!el) return;
      el.focus();
      el.setSelectionRange(el.value.length, el.value.length);
    });
  }

  function handleRefresh(): void {
    refreshStatus();
    void loadChangeRequests({ refresh: true });
  }

  async function handleSubmit(event: Event): Promise<void> {
    event.preventDefault();
    if (submitting) return;

    setSubmitting(true);
    try {
      const created = await createChangeRequest(description);
      if (created) {
        setDescription("");
        if (created.status !== "pending_approval") {
          startChangeReqPolling();
        }
      }
    } finally {
      setSubmitting(false);
    }
  }

  async function handleFollowUp(
    event: Event,
    request: ChangeRequest,
  ): Promise<void> {
    event.preventDefault();
    if (followUpPendingId !== null) return;

    const message = (followUpDrafts[request.id] ?? "").trim();
    if (!message) return;

    setFollowUpPendingId(request.id);
    try {
      const updated = await followUpChangeRequest(request.id, message);
      if (updated) {
        setFollowUpDrafts((current) => ({ ...current, [request.id]: "" }));
        startChangeReqPolling();
      }
    } finally {
      setFollowUpPendingId(null);
    }
  }

  if (!open) return null;

  return (
    <div
      id="change-request-modal"
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="change-request-modal-title"
    >
      <div
        class="modal-backdrop"
        id="close-change-request-backdrop"
        onClick={closeChangeRequestModal}
      />
      <div class="modal-card change-request-modal-card">
        <div class="row-between nowrap">
          <div>
            <div class="eyebrow" style="margin-bottom: 0.25rem;">
              Marginalia · Wish List
            </div>
            <h3 id="change-request-modal-title">Request a Change</h3>
          </div>
          <button
            type="button"
            class="icon-btn"
            id="close-change-request-btn"
            aria-label="Close"
            onClick={closeChangeRequestModal}
          >
            ×
          </button>
        </div>

        <p class="muted small" style="margin-top: 0.45rem;">
          Describe anything you'd like tweaked, fixed, or added in plain English.
          We'll build it and update the app for you.
        </p>

        <div id="change-request-status-bar" class="change-request-status-bar">
          <span class="small muted" id="change-request-conn-text">
            {connectionText}
          </span>
          <span
            class={`source-status ${canSubmit ? "on" : "off"}`}
            id="change-request-conn-pill"
          >
            {connectionPill}
          </span>
        </div>

        <div
          id="change-request-reload-banner"
          class={`banner banner-success${showReloadBanner ? "" : " hidden"}`}
          style="margin-top: 0.75rem;"
        >
          <div class="row-between">
            <span>Your change is finished and live! Reload to see it.</span>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              id="reload-after-change-btn"
              onClick={() => window.location.reload()}
            >
              Reload FOIR
            </button>
          </div>
        </div>

        <form
          id="change-request-form"
          class="stack"
          style="margin-top: 0.85rem;"
          onSubmit={handleSubmit}
        >
          <div class="change-request-starters">
            {STARTERS.map((starter) => (
              <button
                type="button"
                class="chip change-starter-chip"
                data-prefix={starter.prefix}
                key={starter.label}
                onClick={() => applyStarter(starter.prefix)}
              >
                {starter.label}
              </button>
            ))}
          </div>

          <div class="field-group">
            <label class="field-label" for="change-request-input">
              What would you like changed?
            </label>
            <textarea
              id="change-request-input"
              rows={4}
              placeholder="e.g. Add a filter on My Shelves for 5-star reads, or make the book titles a little bigger on mobile..."
              required
              value={description}
              ref={textareaRef}
              onInput={(event) => setDescription(event.currentTarget.value)}
            />
          </div>

          <div class="row-between">
            <span class="small muted" id="change-request-context-hint">
              Current screen: {currentTab}
            </span>
            <button
              type="submit"
              class="btn btn-primary"
              id="submit-change-request-btn"
              disabled={submitting || !canSubmit}
            >
              {submitting
                ? "Sending…"
                : requiresApproval
                  ? `Send to ${adminName}`
                  : "Send Request"}
            </button>
          </div>
        </form>

        <hr style="margin: 1.1rem 0;" />

        <div class="row-between" style="margin-bottom: 0.55rem;">
          <span class="field-label">Recent Requests</span>
          <button
            type="button"
            class="link-btn"
            id="refresh-change-requests-btn"
            onClick={handleRefresh}
          >
            Refresh status
          </button>
        </div>

        <div id="change-requests-list" class="change-requests-list">
          {items.length === 0 ? (
            <p class="small muted">
              No wishes yet. Describe anything you'd like tweaked above and we'll get
              right on it.
            </p>
          ) : null}

          {items.map((item) => {
            const badge = formatChangeStatus(item.status);
            const when = formatWhen(item.created_at);
            const followupPlaceholder =
              item.status === "waiting"
                ? "Reply to the question…"
                : "Send a follow-up or tweak…";
            const followUpBusy = followUpPendingId === item.id;

            return (
              <div class="change-req-item" key={item.id}>
                <div class="change-req-header">
                  <div>
                    <div class="change-req-title">
                      {item.title || "Change request"}
                    </div>
                    <div class="change-req-meta">
                      {when}
                      {item.page_context ? ` · ${item.page_context}` : ""}
                    </div>
                  </div>
                  <span class={`change-req-status ${badge.cls}`}>
                    {badge.label}
                  </span>
                </div>

                <div class="change-req-desc">{item.description}</div>

                {item.status === "pending_approval" ? (
                  <p class="small muted change-req-pending-note" style="margin: 0;">
                    Waiting for {adminName} to approve this wish.
                  </p>
                ) : null}

                {(item.reader_summary || item.last_reply) ? (
                  <div class="change-req-reply">
                    {item.reader_summary || item.last_reply}
                  </div>
                ) : null}

                {item.git_state === "reverted" ? (
                  <p class="small muted" style="margin: 0;">
                    This change was rolled back by {adminName}.
                  </p>
                ) : null}

                {item.error ? (
                  <p class="small change-req-error">
                    Something went wrong with this wish — let {adminName} know.
                  </p>
                ) : null}

                {item.thread_id &&
                item.status !== "pending_approval" &&
                item.status !== "declined" ? (
                  <form
                    class="change-req-followup"
                    data-request-id={item.id}
                    onSubmit={(event) => void handleFollowUp(event, item)}
                  >
                    <input
                      type="text"
                      placeholder={followupPlaceholder}
                      maxLength={4000}
                      required
                      value={followUpDrafts[item.id] ?? ""}
                      onInput={(event) => {
                        const value = event.currentTarget.value;
                        setFollowUpDrafts((current) => ({
                          ...current,
                          [item.id]: value,
                        }));
                      }}
                    />
                    <button
                      type="submit"
                      class="btn btn-secondary btn-sm"
                      disabled={followUpBusy}
                    >
                      Reply
                    </button>
                  </form>
                ) : null}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

export default ChangeRequestModal;
