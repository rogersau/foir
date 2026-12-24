/**
 * Adobe / ByteBooks ACSM Fulfillment panel (powered by acsm-calibre-plugin).
 *
 * Rendered in Preferences so each reader can:
 * - Authorize with a ByteBooks / Adobe ID, create an anonymous activation,
 *   or import/export a Calibre-compatible activation backup ZIP.
 * - Export their account encryption key (.der).
 * - Fulfill .acsm tickets into .epub or .pdf files directly in FOIR.
 * - View and return active ADEPT library loans early.
 */

import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../api/client";
import type { AcsmFulfillResult, AcsmLoan, AcsmStatus } from "../api/types";
import { showToast } from "../state/app";

const ACSM_SHELF_OPTIONS = [
  { value: "to-read", label: "New EPUBs → To Be Read" },
  { value: "currently-reading", label: "New EPUBs → Currently Reading" },
  { value: "read", label: "New EPUBs → Read" },
] as const;

export interface AcsmPanelProps {
  active: boolean;
  onStatusChange?: (status: AcsmStatus) => void;
  onLibraryChanged?: () => void;
}

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes <= 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function AcsmPanel({
  active,
  onStatusChange,
  onLibraryChanged,
}: AcsmPanelProps) {
  const [status, setStatus] = useState<AcsmStatus | null>(null);
  const [statusErr, setStatusErr] = useState("");
  const [loans, setLoans] = useState<AcsmLoan[]>([]);

  // Auth inputs (never stored in settings)
  const [authEmail, setAuthEmail] = useState("");
  const [authPassword, setAuthPassword] = useState("");
  const [authBusy, setAuthBusy] = useState(false);

  // Anonymous -> account link inputs
  const [linkEmail, setLinkEmail] = useState("");
  const [linkPassword, setLinkPassword] = useState("");
  const [linkBusy, setLinkBusy] = useState(false);

  // Backup ZIP import
  const [importBusy, setImportBusy] = useState(false);
  const backupInputRef = useRef<HTMLInputElement | null>(null);
  const replaceBackupInputRef = useRef<HTMLInputElement | null>(null);

  // Deauthorize
  const [deauthBusy, setDeauthBusy] = useState(false);

  // Fulfill .acsm
  const [fulfillShelf, setFulfillShelf] = useState("to-read");
  const [saveToLibrary, setSaveToLibrary] = useState(true);
  const [fulfillBusy, setFulfillBusy] = useState(false);
  const [fulfillResults, setFulfillResults] = useState<AcsmFulfillResult[]>([]);
  const [fulfillErr, setFulfillErr] = useState("");
  const acsmInputRef = useRef<HTMLInputElement | null>(null);

  // Loans actions
  const [loanActionId, setLoanActionId] = useState<string | null>(null);

  async function refreshAll(): Promise<void> {
    try {
      const [nextStatus, loanResp] = await Promise.all([
        apiClient.acsm.status(),
        apiClient.acsm.loans(),
      ]);
      setStatus(nextStatus);
      setLoans(loanResp.loans || []);
      setStatusErr("");
      onStatusChange?.(nextStatus);
    } catch (err) {
      setStatusErr(errorMessage(err, "Could not check ACSM status."));
    }
  }

  useEffect(() => {
    if (!active) return;
    void refreshAll();
  }, [active]);

  async function handleAccountAuthorize(event: Event): Promise<void> {
    event.preventDefault();
    if (authBusy) return;
    const email = authEmail.trim();
    if (!email || !authPassword) {
      showToast("Enter your ByteBooks / Adobe ID email and password.", true);
      return;
    }
    setAuthBusy(true);
    setStatusErr("");
    try {
      const next = await apiClient.acsm.authorize({
        mode: "account",
        email,
        password: authPassword,
      });
      setStatus(next);
      setAuthEmail("");
      setAuthPassword("");
      onStatusChange?.(next);
      showToast(next.detail || "ACSM authorized!");
      void refreshAll();
    } catch (err) {
      const msg = errorMessage(err, "Could not sign in to ByteBooks.");
      setStatusErr(msg);
      showToast(msg, true);
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleAnonymousAuthorize(): Promise<void> {
    if (authBusy) return;
    setAuthBusy(true);
    setStatusErr("");
    try {
      const next = await apiClient.acsm.authorize({ mode: "anonymous" });
      setStatus(next);
      onStatusChange?.(next);
      showToast("Anonymous ACSM authorization created — download a backup ZIP!");
      void refreshAll();
    } catch (err) {
      const msg = errorMessage(err, "Could not create anonymous authorization.");
      setStatusErr(msg);
      showToast(msg, true);
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleImportBackup(event: Event, replace: boolean): Promise<void> {
    event.preventDefault();
    if (importBusy) return;
    const input = replace ? replaceBackupInputRef.current : backupInputRef.current;
    const file = input?.files?.[0];
    if (!file) {
      showToast("Choose an activation backup .zip file first.", true);
      return;
    }
    if (replace) {
      const confirmed =
        typeof window === "undefined" ||
        window.confirm(
          "Replace your current ACSM activation with this backup ZIP? Export your current backup first if you still need it.",
        );
      if (!confirmed) return;
    }
    setImportBusy(true);
    setStatusErr("");
    try {
      const next = await apiClient.acsm.importBackup(file, replace);
      setStatus(next);
      if (input) input.value = "";
      onStatusChange?.(next);
      showToast(next.detail || "Activation backup imported!");
      void refreshAll();
    } catch (err) {
      const msg = errorMessage(err, "Could not import activation backup.");
      setStatusErr(msg);
      showToast(msg, true);
    } finally {
      setImportBusy(false);
    }
  }

  async function handleLinkAnonymous(event: Event): Promise<void> {
    event.preventDefault();
    if (linkBusy) return;
    const email = linkEmail.trim();
    if (!email || !linkPassword) {
      showToast("Enter your ByteBooks / Adobe ID email and password.", true);
      return;
    }
    setLinkBusy(true);
    setStatusErr("");
    try {
      const next = await apiClient.acsm.linkAccount({
        email,
        password: linkPassword,
      });
      setStatus(next);
      setLinkEmail("");
      setLinkPassword("");
      onStatusChange?.(next);
      showToast(next.detail || "Anonymous activation linked to account!");
    } catch (err) {
      const msg = errorMessage(err, "Could not link anonymous activation.");
      setStatusErr(msg);
      showToast(msg, true);
    } finally {
      setLinkBusy(false);
    }
  }

  async function handleDeauthorize(): Promise<void> {
    if (deauthBusy) return;
    const confirmed =
      typeof window === "undefined" ||
      window.confirm(
        "Remove this reader's ACSM authorization from FOIR? Make sure you have exported a backup ZIP if you want to keep this activation.",
      );
    if (!confirmed) return;
    setDeauthBusy(true);
    setStatusErr("");
    try {
      const next = await apiClient.acsm.deauthorize();
      setStatus(next);
      setFulfillResults([]);
      onStatusChange?.(next);
      showToast("ACSM authorization removed.");
      void refreshAll();
    } catch (err) {
      const msg = errorMessage(err, "Could not deauthorize.");
      setStatusErr(msg);
      showToast(msg, true);
    } finally {
      setDeauthBusy(false);
    }
  }

  async function handleFulfill(event: Event): Promise<void> {
    event.preventDefault();
    if (fulfillBusy) return;
    const input = acsmInputRef.current;
    const files = input?.files ? Array.from(input.files) : [];
    if (!files.length) {
      showToast("Choose one or more .acsm files first.", true);
      return;
    }

    setFulfillBusy(true);
    setFulfillErr("");
    const completed: AcsmFulfillResult[] = [];
    const errors: string[] = [];
    try {
      for (const file of files) {
        try {
          const res = await apiClient.acsm.fulfill(file, {
            shelf: fulfillShelf,
            saveToLibrary,
          });
          completed.push(res);
        } catch (err) {
          errors.push(`${file.name}: ${errorMessage(err, "Fulfillment failed.")}`);
        }
      }
      if (input) input.value = "";
      if (completed.length > 0) {
        setFulfillResults((prev) => [...completed, ...prev].slice(0, 10));
        showToast(
          completed.length === 1
            ? completed[0].message || `Fulfilled "${completed[0].title}"!`
            : `Fulfilled ${completed.length} ACSM files!`,
        );
        if (completed.some((r) => r.saved_to_library)) {
          onLibraryChanged?.();
        }
        void refreshAll();
      }
      if (errors.length > 0) {
        const msg = errors.join(" ");
        setFulfillErr(msg);
        if (completed.length === 0) showToast(msg, true);
      }
    } finally {
      setFulfillBusy(false);
    }
  }

  async function handleReturnLoan(loan: AcsmLoan): Promise<void> {
    if (loanActionId) return;
    const confirmed =
      typeof window === "undefined" ||
      window.confirm(`Return "${loan.book_name}" early to the library?`);
    if (!confirmed) return;
    setLoanActionId(loan.loan_id);
    try {
      const res = await apiClient.acsm.returnLoan(loan.loan_id);
      showToast(res.message || "Loan returned.");
      setLoans((prev) => prev.filter((item) => item.loan_id !== loan.loan_id));
      void refreshAll();
    } catch (err) {
      showToast(errorMessage(err, "Could not return loan."), true);
    } finally {
      setLoanActionId(null);
    }
  }

  async function handleDismissLoan(loan: AcsmLoan): Promise<void> {
    if (loanActionId) return;
    setLoanActionId(loan.loan_id);
    try {
      await apiClient.acsm.dismissLoan(loan.loan_id);
      setLoans((prev) => prev.filter((item) => item.loan_id !== loan.loan_id));
      showToast("Loan removed from list.");
      void refreshAll();
    } catch (err) {
      showToast(errorMessage(err, "Could not remove loan."), true);
    } finally {
      setLoanActionId(null);
    }
  }

  const authorized = Boolean(status?.authorized);

  return (
    <section class="card acsm-panel stack" id="acsm-panel">
      <div class="acsm-panel-head">
        <div>
          <span class="field-label">Adobe &amp; ByteBooks ACSM Fulfillment</span>
          <p class="small muted" style={{ margin: "0.2rem 0 0" }}>
            Turn <code>.acsm</code> tickets from BorrowBox, Kobo, Google Play Books, or
            OverDrive directly into <code>.epub</code> or <code>.pdf</code> files without
            installing Adobe or ByteBooks Digital Editions.
          </p>
        </div>
        <span class="acsm-engine-tag">acsm-calibre-plugin</span>
      </div>

      {statusErr ? (
        <p class="library-status-line is-error">{statusErr}</p>
      ) : status ? (
        <p class={authorized ? "library-status-line is-ok" : "library-status-line"}>
          {authorized ? "✓ " : ""}
          {status.detail}
        </p>
      ) : (
        <p class="library-status-line">Checking ACSM authorization…</p>
      )}

      {authorized && status ? (
        <>
          <div class="acsm-meta-strip">
            {status.client_version ? (
              <span class="acsm-pill">Client: {status.client_version}</span>
            ) : null}
            {status.has_bytebooks_cert ? (
              <span class="acsm-pill">ByteBooks cert</span>
            ) : null}
            {status.has_adobe_cert ? <span class="acsm-pill">Adobe cert</span> : null}
            {status.account_uuid ? (
              <span class="acsm-pill acsm-pill-mono" title="Account UUID">
                {status.account_uuid.slice(0, 13)}…
              </span>
            ) : null}
          </div>

          <form class="acsm-fulfill-form stack" onSubmit={(e) => void handleFulfill(e)}>
            <div class="acsm-fulfill-row">
              <input
                ref={acsmInputRef}
                type="file"
                name="acsm"
                accept=".acsm,application/vnd.adobe.adept+xml"
                multiple
                required
              />
              <select
                aria-label="Shelf for fulfilled EPUBs"
                value={fulfillShelf}
                onChange={(e) => setFulfillShelf(e.currentTarget.value)}
                disabled={!saveToLibrary}
              >
                {ACSM_SHELF_OPTIONS.map((opt) => (
                  <option value={opt.value} key={opt.value}>
                    {opt.label}
                  </option>
                ))}
              </select>
              <button
                type="submit"
                class="btn btn-primary btn-sm"
                id="acsm-fulfill-btn"
                disabled={fulfillBusy}
              >
                {fulfillBusy ? "Fulfilling…" : "Fulfill .acsm"}
              </button>
            </div>
            <label class="checkbox-pill">
              <input
                type="checkbox"
                checked={saveToLibrary}
                onChange={(e) => setSaveToLibrary(e.currentTarget.checked)}
              />
              <span>Save fulfilled EPUBs to my FOIR shelf automatically</span>
            </label>
          </form>

          {fulfillErr ? (
            <div class="banner banner-error" aria-live="polite">
              {fulfillErr}
            </div>
          ) : null}

          {fulfillResults.length > 0 ? (
            <div class="acsm-results-list" aria-live="polite">
              {fulfillResults.map((item) => (
                <div class="borrowbox-loan-item" key={item.download_id}>
                  <div class="borrowbox-loan-meta">
                    <div class="borrowbox-loan-title">{item.title || item.filename}</div>
                    <div class="borrowbox-loan-sub">
                      {item.author ? `${item.author} · ` : ""}
                      {item.format.toUpperCase()}
                      {item.size_bytes ? ` · ${formatBytes(item.size_bytes)}` : ""}
                      {" · "}
                      {item.has_drm ? "Adobe DRM" : "DRM-free"}
                    </div>
                    <div class="small muted" style={{ marginTop: "0.2rem" }}>
                      {item.message}
                    </div>
                  </div>
                  <div class="borrowbox-loan-actions">
                    <a
                      class="btn btn-primary btn-sm"
                      href={item.download_url}
                      download={item.filename}
                    >
                      ↓ Download {item.format.toUpperCase()}
                    </a>
                  </div>
                </div>
              ))}
            </div>
          ) : null}

          {loans.length > 0 ? (
            <div class="stack" style={{ gap: "0.45rem" }}>
              <span class="field-label">
                Active Fulfilled Library Loans ({loans.length})
              </span>
              <div class="borrowbox-loans-list" id="acsm-loans-list">
                {loans.map((loan) => (
                  <div class="borrowbox-loan-item" key={loan.loan_id}>
                    <div class="borrowbox-loan-meta">
                      <div class="borrowbox-loan-title">{loan.book_name}</div>
                      <div class="borrowbox-loan-due">
                        {loan.remaining_label
                          ? `Time left: ${loan.remaining_label}`
                          : loan.valid_until || "Returnable loan"}
                        {!loan.is_mine ? " · different account" : ""}
                      </div>
                    </div>
                    <div class="borrowbox-loan-actions">
                      {loan.download_url ? (
                        <a
                          class="btn btn-secondary btn-sm"
                          href={loan.download_url}
                          download={loan.filename || undefined}
                        >
                          ↓ {(loan.format || "epub").toUpperCase()}
                        </a>
                      ) : null}
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        disabled={loanActionId === loan.loan_id || !loan.is_mine}
                        title={
                          loan.is_mine
                            ? "Return this book early to the library"
                            : "This loan belongs to another account"
                        }
                        onClick={() => void handleReturnLoan(loan)}
                      >
                        {loanActionId === loan.loan_id ? "Returning…" : "Return Early"}
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm"
                        disabled={loanActionId === loan.loan_id}
                        title="Remove from list without returning"
                        onClick={() => void handleDismissLoan(loan)}
                      >
                        Remove
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : null}

          <details class="dedication-editor">
            <summary>Manage activation, backups &amp; encryption key</summary>
            <div class="dedication-editor-body stack">
              <div class="library-actions-row">
                <a
                  class="btn btn-secondary btn-sm"
                  href={apiClient.acsm.exportBackupUrl()}
                  download
                >
                  ↓ Export Activation Backup (.zip)
                </a>
                <a
                  class="btn btn-secondary btn-sm"
                  href={apiClient.acsm.exportKeyUrl()}
                  download
                >
                  ↓ Export Encryption Key (.der)
                </a>
                <button
                  type="button"
                  class="link-btn small"
                  disabled={deauthBusy}
                  onClick={() => void handleDeauthorize()}
                >
                  {deauthBusy ? "Removing…" : "Deauthorize"}
                </button>
              </div>
              <p class="small muted" style={{ margin: 0 }}>
                Backups are interchangeable with Calibre&apos;s ACSM Input plugin. Keep
                a backup ZIP safe so you never lose access to your device activation.
              </p>

              {status.is_anonymous ? (
                <form
                  class="stack acsm-subform"
                  onSubmit={(e) => void handleLinkAnonymous(e)}
                >
                  <span class="field-label">
                    Link Anonymous Activation to a ByteBooks ID
                  </span>
                  <div class="two-col">
                    <input
                      type="email"
                      placeholder="ByteBooks ID email"
                      autocomplete="username"
                      value={linkEmail}
                      onInput={(e) => setLinkEmail(e.currentTarget.value)}
                      required
                    />
                    <input
                      type="password"
                      placeholder="Password"
                      autocomplete="current-password"
                      value={linkPassword}
                      onInput={(e) => setLinkPassword(e.currentTarget.value)}
                      required
                    />
                  </div>
                  <div>
                    <button
                      type="submit"
                      class="btn btn-secondary btn-sm"
                      disabled={linkBusy}
                    >
                      {linkBusy ? "Linking…" : "Link to ByteBooks Account"}
                    </button>
                  </div>
                </form>
              ) : null}

              <form
                class="stack acsm-subform"
                onSubmit={(e) => void handleImportBackup(e, true)}
              >
                <span class="field-label">Replace with a Calibre / FOIR Backup ZIP</span>
                <div class="acsm-fulfill-row">
                  <input
                    ref={replaceBackupInputRef}
                    type="file"
                    accept=".zip,application/zip"
                    required
                  />
                  <button
                    type="submit"
                    class="btn btn-secondary btn-sm"
                    disabled={importBusy}
                  >
                    {importBusy ? "Importing…" : "Replace Activation"}
                  </button>
                </div>
              </form>
            </div>
          </details>
        </>
      ) : (
        <div class="acsm-setup-grid">
          <form
            class="acsm-setup-box stack"
            onSubmit={(e) => void handleAccountAuthorize(e)}
          >
            <span class="field-label">Sign in with ByteBooks / Adobe ID</span>
            <p class="small muted" style={{ margin: 0 }}>
              Links FOIR to your{" "}
              <a
                href="https://dtsbytebooks.com/register"
                target="_blank"
                rel="noopener noreferrer"
              >
                ByteBooks ID
              </a>{" "}
              (uses one activation). Your password is never saved.
            </p>
            <input
              type="email"
              id="acsm-auth-email"
              placeholder="ByteBooks ID email"
              autocomplete="username"
              value={authEmail}
              onInput={(e) => setAuthEmail(e.currentTarget.value)}
              required
            />
            <input
              type="password"
              id="acsm-auth-password"
              placeholder="Password"
              autocomplete="current-password"
              value={authPassword}
              onInput={(e) => setAuthPassword(e.currentTarget.value)}
              required
            />
            <div>
              <button
                type="submit"
                class="btn btn-primary btn-sm"
                id="acsm-authorize-btn"
                disabled={authBusy}
              >
                {authBusy ? "Authorizing…" : "Authorize ByteBooks ID"}
              </button>
            </div>
          </form>

          <div class="acsm-setup-box stack">
            <span class="field-label">Import Backup or Use Anonymous Auth</span>
            <p class="small muted" style={{ margin: 0 }}>
              Already activated Calibre&apos;s ACSM plugin? Import its activation backup
              ZIP to reuse the same activation without using another slot.
            </p>
            <form
              class="acsm-fulfill-row"
              onSubmit={(e) => void handleImportBackup(e, false)}
            >
              <input
                ref={backupInputRef}
                type="file"
                accept=".zip,application/zip"
                required
              />
              <button
                type="submit"
                class="btn btn-secondary btn-sm"
                id="acsm-import-backup-btn"
                disabled={importBusy}
              >
                {importBusy ? "Importing…" : "Import Backup ZIP"}
              </button>
            </form>
            <div class="acsm-or-divider">or</div>
            <div>
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                id="acsm-anon-btn"
                disabled={authBusy}
                onClick={() => void handleAnonymousAuthorize()}
              >
                {authBusy ? "Creating…" : "Create Anonymous Authorization"}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  );
}

export default AcsmPanel;
