/**
 * Preferences tab — "Chapter V · Preferences".
 *
 * A Preact + signals port of the `#tab-settings` markup in
 * `app/static/index.html` (lines 756–977) and the behaviour in
 * `app/static/app.js`:
 *
 * - `initImports` (3659–3866): Goodreads / Amazon / StoryGraph / Kindle
 *   clippings uploads, Hardcover sync, Z-Library history, quick-paste lists,
 *   local EPUB upload + `./books` folder scan, and Send-to-Kindle.
 * - `loadZlibCliStatus` / `loadSettings` / `initSettingsForm` (4055–4179):
 *   reader personalization, bookplate, Kindle email, random clipping, theme.
 * - `loadPairedDevices` / `initPairedDevicesUI` (4307–4412), surfaced here as
 *   a compact device manager with a link to the full Admin Console.
 *
 * Every import uses the typed API client, shows a shared result banner, and
 * refreshes the header count, shelves, and Discover quick picks when done.
 */

import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient, { ApiError } from "../api/client";
import type {
  ImportResult,
  PairCodeResponse,
  ReaderSettings,
  SettingsUpdate,
  ZlibCliStatus,
} from "../api/types";
import {
  activeTab,
  applyTheme,
  clippingDismissed,
  loadPairedDevices,
  loadRandomClipping,
  loadSettings as loadReaderSettings,
  pairedDevices,
  pairedDevicesError,
  pairedDevicesInfo,
  readerSettings,
  refreshHeaderStats,
  revokePairedDevice,
  showToast,
  themePreference,
  type ThemePreference,
} from "../state/app";
import { setQuickPicksFromProfile } from "../state/discover";
import { loadShelves } from "../state/shelves";

/* ------------------------------------------------------------------ */
/* Constants & helpers                                                  */
/* ------------------------------------------------------------------ */

const AMAZON_DOMAINS = ["amazon.com", "amazon.com.au", "amazon.co.uk", "amazon.ca"] as const;

const ZLIB_SHELF_OPTIONS = [
  { value: "to-read", label: "Mark as To Be Read" },
  { value: "read", label: "Mark as Read" },
  { value: "currently-reading", label: "Currently Reading" },
] as const;

const QUICK_LIST_SHELF_OPTIONS = [
  { value: "read", label: "Mark as Read" },
  { value: "to-read", label: "Mark as To Be Read" },
  { value: "currently-reading", label: "Currently Reading" },
] as const;

const EPUB_SHELF_OPTIONS = [
  { value: "to-read", label: "New books → To Be Read" },
  { value: "read", label: "New books → Read" },
  { value: "currently-reading", label: "New books → Currently Reading" },
  { value: "dnf", label: "New books → DNF" },
] as const;

const QUICK_LIST_PLACEHOLDER =
  "Fourth Wing - Rebecca Yarros\nBook Lovers - Emily Henry\nThe House in the Cerulean Sea by TJ Klune";

interface SettingsFormState {
  readerName: string;
  giftNote: string;
  giftNoteFrom: string;
  christmasGreetingEnabled: boolean;
  showRandomClipping: boolean;
  kindleEmail: string;
  amazonDomain: string;
}

function emptySettingsForm(): SettingsFormState {
  return {
    readerName: "",
    giftNote: "",
    giftNoteFrom: "",
    christmasGreetingEnabled: true,
    showRandomClipping: true,
    kindleEmail: "",
    amazonDomain: "amazon.com",
  };
}

function settingsToForm(settings: ReaderSettings): SettingsFormState {
  return {
    readerName: settings.reader_name || "",
    giftNote: settings.gift_note || "",
    giftNoteFrom: settings.gift_note_from || "",
    christmasGreetingEnabled: settings.christmas_greeting_enabled !== false,
    showRandomClipping: settings.show_random_clipping !== false,
    kindleEmail: settings.kindle_email || "",
    amazonDomain: settings.amazon_domain || "amazon.com",
  };
}

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/** Pairing is admin-only when device auth is enabled; keep the 401 friendly. */
function authErrorMessage(err: unknown): string {
  if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
    return "Sign in at the Admin Console to manage paired devices.";
  }
  return errorMessage(err);
}

function isAdminOnlyError(message: string): boolean {
  return /401|403|unauthor|forbidden|authenticat|admin/i.test(message);
}

/** Legacy `loadZlibCliStatus()` copy. */
function formatZlibStatus(status: ZlibCliStatus | null, error: string): string {
  if (error) return `Could not check the zlib CLI: ${error}`;
  if (!status) return "Checking the zlib CLI…";
  if (!status.binary) return status.detail || "zlib was not found.";

  const parts = [status.version || "zlib"];
  if (!status.enabled) {
    parts.push("disabled in Settings");
  } else if (!status.logged_in) {
    parts.push(status.detail || "not logged in");
  } else if (status.quota_known) {
    parts.push(
      `logged in · ${status.daily_remaining ?? 0} of ${
        status.daily_allowed ?? 0
      } downloads left today`,
    );
  } else {
    parts.push("logged in");
  }
  return parts.join(" · ");
}

/* ------------------------------------------------------------------ */
/* Shared import banner                                                 */
/* ------------------------------------------------------------------ */

interface ImportBannerState {
  kind: "success" | "error";
  title?: string;
  message: string;
  notes?: string[];
}

interface PageBannerState {
  kind: "success" | "error";
  message: string;
}

/* ------------------------------------------------------------------ */
/* Reusable file-upload card                                            */
/* ------------------------------------------------------------------ */

interface UploadImportCardProps {
  endpoint: string;
  title: ComponentChildren;
  description: ComponentChildren;
  badge?: string;
  featured?: boolean;
  accept: string;
  buttonLabel: string;
  buttonClass?: string;
  howTo?: ComponentChildren;
  upload: (file: File) => Promise<ImportResult>;
  onComplete: (result: ImportResult) => void;
  onError: (err: unknown) => void;
}

function UploadImportCard({
  endpoint,
  title,
  description,
  badge,
  featured = false,
  accept,
  buttonLabel,
  buttonClass = "btn-primary",
  howTo,
  upload,
  onComplete,
  onError,
}: UploadImportCardProps) {
  const [busy, setBusy] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  async function handleSubmit(event: Event): Promise<void> {
    event.preventDefault();
    if (busy) return;

    const input = fileInputRef.current;
    const file = input?.files?.[0];
    if (!file) return;

    setBusy(true);
    try {
      const result = await upload(file);
      if (input) input.value = "";
      onComplete(result);
    } catch (err) {
      onError(err);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div class={featured ? "card import-card featured-import" : "card import-card"}>
      {badge ? <div class="card-badge">{badge}</div> : null}
      <h3>{title}</h3>
      <p class="muted">{description}</p>
      {howTo}
      <form
        class="upload-form"
        data-endpoint={endpoint}
        onSubmit={(event) => void handleSubmit(event)}
      >
        <input ref={fileInputRef} type="file" name="file" accept={accept} required />
        <button type="submit" class={`btn ${buttonClass}`} disabled={busy}>
          {busy ? "Importing..." : buttonLabel}
        </button>
      </form>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Settings view                                                        */
/* ------------------------------------------------------------------ */

export function SettingsView() {
  const active = activeTab.value === "settings";

  const [form, setForm] = useState<SettingsFormState>(() => {
    const current = readerSettings.value;
    return current ? settingsToForm(current) : emptySettingsForm();
  });
  const [settingsBanner, setSettingsBanner] = useState<PageBannerState | null>(null);
  const [saveBusy, setSaveBusy] = useState(false);

  const [importBanner, setImportBanner] = useState<ImportBannerState | null>(null);
  const [hardcoverBusy, setHardcoverBusy] = useState(false);
  const [hardcoverNote, setHardcoverNote] = useState("");

  const [zlibStatus, setZlibStatus] = useState<ZlibCliStatus | null>(null);
  const [zlibError, setZlibError] = useState("");
  const [zlibShelf, setZlibShelf] = useState("to-read");
  const [zlibBusy, setZlibBusy] = useState(false);

  const [quickList, setQuickList] = useState("");
  const [quickShelf, setQuickShelf] = useState("read");
  const [quickBusy, setQuickBusy] = useState(false);

  const [epubShelf, setEpubShelf] = useState("to-read");
  const [epubBusy, setEpubBusy] = useState(false);
  const [epubCount, setEpubCount] = useState(0);
  const [scanBusy, setScanBusy] = useState(false);
  const epubFileInputRef = useRef<HTMLInputElement | null>(null);

  const [kindleBusy, setKindleBusy] = useState(false);
  const kindleFileInputRef = useRef<HTMLInputElement | null>(null);

  const [pairLabel, setPairLabel] = useState("");
  const [pairBusy, setPairBusy] = useState(false);
  const [generatedPair, setGeneratedPair] = useState<PairCodeResponse | null>(null);

  const zlibText = formatZlibStatus(zlibStatus, zlibError);
  const deviceInfo = pairedDevicesInfo.value;
  const deviceError = pairedDevicesError.value;
  const devices = pairedDevices.value;

  /* -------------------------------------------------------------- */
  /* Loading                                                         */
  /* -------------------------------------------------------------- */

  async function loadZlibStatus(): Promise<void> {
    try {
      const status = await apiClient.sources.zlibCliStatus();
      setZlibStatus(status);
      setZlibError("");
    } catch (err) {
      setZlibStatus(null);
      setZlibError(errorMessage(err));
    }
  }

  async function loadHardcoverStatus(): Promise<void> {
    try {
      const status = await apiClient.hardcover.status();
      if (status.ok) {
        const handle = status.username || status.name || "Hardcover";
        setHardcoverNote(
          `Connected as @${handle}${
            status.books_count ? ` · ${status.books_count} books` : ""
          }`,
        );
      } else if (status.configured) {
        setHardcoverNote(status.error || "Hardcover is not reachable right now.");
      } else {
        setHardcoverNote("No Hardcover token yet — add one in the Admin Console.");
      }
    } catch {
      setHardcoverNote("");
    }
  }

  useEffect(() => {
    if (!active) return;
    let cancelled = false;

    void loadReaderSettings().then((loaded) => {
      if (cancelled) return;
      if (loaded) {
        setForm(settingsToForm(loaded));
      } else if (!readerSettings.value) {
        setSettingsBanner({
          kind: "error",
          message: "Couldn't load your preferences. Try switching tabs and back.",
        });
      }
    });

    void loadZlibStatus();
    void loadHardcoverStatus();
    void loadPairedDevices();

    return () => {
      cancelled = true;
    };
  }, [active]);

  /* -------------------------------------------------------------- */
  /* Post-import refreshes                                           */
  /* -------------------------------------------------------------- */

  async function refreshQuickPicks(): Promise<void> {
    try {
      const profile = await apiClient.profile.get();
      setQuickPicksFromProfile(profile);
    } catch {
      // Quick picks are a nicety; imports still succeeded.
    }
  }

  function afterImportRefresh(): void {
    void refreshHeaderStats();
    void loadShelves();
    void refreshQuickPicks();
    void loadReaderSettings();
    void loadRandomClipping();
  }

  function reportGenericImport(result: ImportResult): void {
    setImportBanner({
      kind: "success",
      title: `Import complete (${result.source}):`,
      message: `${result.imported} new books added, ${result.updated} updated`,
      notes: result.notes,
    });
    afterImportRefresh();
  }

  function reportEpubImport(result: ImportResult, label: string): void {
    const linked = result.linked || 0;
    setImportBanner({
      kind: "success",
      title: `${label}:`,
      message: `${result.imported} new ${
        result.imported === 1 ? "book" : "books"
      } added, ${linked} linked to existing ${
        linked === 1 ? "book" : "books"
      }, ${result.skipped} skipped`,
      notes: result.notes,
    });
    afterImportRefresh();
  }

  function reportImportError(err: unknown): void {
    setImportBanner({ kind: "error", message: errorMessage(err) });
  }

  /* -------------------------------------------------------------- */
  /* Import actions                                                   */
  /* -------------------------------------------------------------- */

  async function handleHardcoverSync(): Promise<void> {
    if (hardcoverBusy) return;
    setHardcoverBusy(true);
    try {
      const result = await apiClient.imports.hardcover();
      setImportBanner({
        kind: "success",
        title: "Hardcover sync complete:",
        message: `${result.imported} new books added, ${result.updated} updated`,
        notes: result.notes,
      });
      afterImportRefresh();
      await loadHardcoverStatus();
    } catch (err) {
      reportImportError(err);
    } finally {
      setHardcoverBusy(false);
    }
  }

  async function handleZlibSync(): Promise<void> {
    if (zlibBusy) return;
    setZlibBusy(true);
    try {
      const result = await apiClient.imports.zlibHistory(zlibShelf);
      setImportBanner({
        kind: "success",
        title: "Z-Library import complete:",
        message: `${result.imported} new books added, ${result.updated} updated`,
        notes: result.notes,
      });
      afterImportRefresh();
      void loadZlibStatus();
    } catch (err) {
      reportImportError(err);
    } finally {
      setZlibBusy(false);
    }
  }

  async function handleQuickListImport(event: Event): Promise<void> {
    event.preventDefault();
    const text = quickList.trim();
    if (!text || quickBusy) return;

    setQuickBusy(true);
    try {
      const result = await apiClient.imports.quickList(text, quickShelf);
      setImportBanner({
        kind: "success",
        message: `Imported ${result.imported} new books (${result.updated} updated).`,
      });
      setQuickList("");
      afterImportRefresh();
    } catch (err) {
      reportImportError(err);
    } finally {
      setQuickBusy(false);
    }
  }

  async function handleEpubImport(event: Event): Promise<void> {
    event.preventDefault();
    if (epubBusy) return;

    const input = epubFileInputRef.current;
    const files = input?.files ? Array.from(input.files) : [];
    if (!files.length) return;

    setEpubBusy(true);
    setEpubCount(files.length);
    try {
      const result = await apiClient.imports.epubs(files, epubShelf);
      reportEpubImport(result, "EPUB import complete");
      if (input) input.value = "";
    } catch (err) {
      reportImportError(err);
    } finally {
      setEpubBusy(false);
      setEpubCount(0);
    }
  }

  async function handleScanEpubs(): Promise<void> {
    if (scanBusy) return;
    setScanBusy(true);
    try {
      const result = await apiClient.imports.scanEpubs(epubShelf);
      reportEpubImport(result, "Books folder scanned");
    } catch (err) {
      reportImportError(err);
    } finally {
      setScanBusy(false);
    }
  }

  async function handleKindleUpload(event: Event): Promise<void> {
    event.preventDefault();
    if (kindleBusy) return;

    const input = kindleFileInputRef.current;
    const file = input?.files?.[0];
    if (!file) return;

    setKindleBusy(true);
    try {
      const result = await apiClient.kindle.sendUpload(file);
      showToast(result.message || "Sent to Kindle!");
      if (input) input.value = "";
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setKindleBusy(false);
    }
  }

  /* -------------------------------------------------------------- */
  /* Preferences & devices                                            */
  /* -------------------------------------------------------------- */

  async function handleSaveSettings(event: Event): Promise<void> {
    event.preventDefault();
    if (saveBusy) return;

    const payload: SettingsUpdate = {
      reader_name: form.readerName.trim(),
      gift_note: form.giftNote.trim(),
      gift_note_from: form.giftNoteFrom.trim(),
      christmas_greeting_enabled: form.christmasGreetingEnabled,
      show_random_clipping: form.showRandomClipping,
      kindle_email: form.kindleEmail.trim(),
      amazon_domain: form.amazonDomain.trim(),
    };

    clippingDismissed.value = false;
    setSaveBusy(true);
    try {
      const updated = await apiClient.settings.update(payload);
      readerSettings.value = updated;
      setForm(settingsToForm(updated));
      setSettingsBanner({ kind: "success", message: "Preferences saved!" });
      void loadRandomClipping();
      void refreshQuickPicks();
    } catch (err) {
      setSettingsBanner({ kind: "error", message: errorMessage(err) });
    } finally {
      setSaveBusy(false);
    }
  }

  async function handleGeneratePairCode(): Promise<void> {
    if (pairBusy) return;
    setPairBusy(true);
    try {
      const created = await apiClient.auth.createPairCode({ label: pairLabel.trim() });
      setGeneratedPair(created);
      setPairLabel("");
      showToast("Pairing code generated!");
    } catch (err) {
      showToast(authErrorMessage(err), true);
    } finally {
      setPairBusy(false);
    }
  }

  async function handleCopyPairLink(): Promise<void> {
    if (!generatedPair?.pair_url) return;
    try {
      await navigator.clipboard.writeText(generatedPair.pair_url);
      showToast("Pairing link copied!");
    } catch {
      showToast("Could not copy automatically — select the link below.", true);
    }
  }

  async function handleRevokeDevice(deviceId: number): Promise<void> {
    await revokePairedDevice(deviceId);
  }

  /* -------------------------------------------------------------- */
  /* Render                                                          */
  /* -------------------------------------------------------------- */

  const theme = themePreference.value;
  const settingsInfo = readerSettings.value;
  const amazonOptions: string[] = [...AMAZON_DOMAINS];
  if (form.amazonDomain && !amazonOptions.includes(form.amazonDomain)) {
    amazonOptions.push(form.amazonDomain);
  }

  const clippingsCount = Number(settingsInfo?.clippings_count || 0);
  const clippingsHint =
    clippingsCount > 0
      ? `You have ${clippingsCount} Kindle highlight${
          clippingsCount === 1 ? "" : "s"
        } saved. A random one will greet you each time you open FOIR.`
      : "Import your Kindle My Clippings.txt under Import Reading History in Preferences to see a random highlight each time you open FOIR.";

  const devicePillClass = deviceInfo
    ? deviceInfo.auth_enabled
      ? "source-status on"
      : "source-status off"
    : "source-status";
  const devicePillText = deviceInfo
    ? deviceInfo.auth_enabled
      ? "Protected"
      : "Open (Local)"
    : "Checking…";
  const deviceStatusText = deviceError
    ? isAdminOnlyError(deviceError)
      ? "Device management is available from the Admin Console. Open /admin to sign in."
      : `Could not load paired devices: ${deviceError}`
    : deviceInfo
      ? deviceInfo.auth_enabled
        ? `Device pairing is ON. Paired devices stay signed in for ${deviceInfo.session_days} days (auto-renews on use).`
        : "Device pairing is currently OFF (set DEVICE_AUTH_ENABLED=true in .env when exposing via Cloudflare Tunnel). You can still generate pairing codes below."
      : "Checking device pairing status…";

  const themeButtonClass = (pref: ThemePreference): string =>
    theme === pref ? "btn btn-primary" : "btn btn-secondary";

  return (
    <section id="tab-settings" class={active ? "tab-panel active" : "tab-panel"}>
      <div class="panel-header">
        <div>
          <div class="eyebrow">Chapter V · Preferences</div>
          <h2>Your Preferences</h2>
          <p class="muted">
            Personalize your reading room, bookplate, and Kindle delivery email.
          </p>
        </div>
      </div>

      <div
        id="settings-banner"
        class={
          settingsBanner
            ? `banner banner-${settingsBanner.kind}`
            : "banner hidden"
        }
        aria-live="polite"
      >
        {settingsBanner?.message}
      </div>

      <form
        id="settings-form"
        class="settings-grid"
        onSubmit={(event) => void handleSaveSettings(event)}
      >
        <div class="card stack full-span">
          <h3>Reading Appearance</h3>
          <p class="muted small">
            Choose warm Paper mode for daytime, soft Night mode for late-night
            reading, or Device to match your system setting automatically.
          </p>
          <div class="theme-pref-group">
            <button
              type="button"
              class={themeButtonClass("light")}
              id="pref-theme-light"
              aria-pressed={theme === "light" ? "true" : "false"}
              onClick={() => applyTheme("light")}
            >
              ☀ Paper (Light)
            </button>
            <button
              type="button"
              class={themeButtonClass("dark")}
              id="pref-theme-dark"
              aria-pressed={theme === "dark" ? "true" : "false"}
              onClick={() => applyTheme("dark")}
            >
              ☾ Night (Dark)
            </button>
            <button
              type="button"
              class={themeButtonClass("auto")}
              id="pref-theme-device"
              aria-pressed={theme === "auto" ? "true" : "false"}
              onClick={() => applyTheme("auto")}
            >
              ◐ Device
            </button>
          </div>
        </div>

        <div class="card stack full-span">
          <h3>Personalization &amp; Bookplate</h3>
          <p class="muted small">
            Personalizes your <em>Ex Libris</em> bookplate, colophon, and welcome
            note on the home page.
          </p>
          <div class="two-col">
            <div class="field-group">
              <label class="field-label">Your Name (Ex Libris)</label>
              <input
                type="text"
                id="set-reader-name"
                placeholder="e.g. Alex"
                value={form.readerName}
                onInput={(event) =>
                  setForm((current) => ({
                    ...current,
                    readerName: event.currentTarget.value,
                  }))
                }
              />
            </div>
            <div class="field-group">
              <label class="field-label">Dedication Signed From</label>
              <input
                type="text"
                id="set-gift-from"
                placeholder="e.g. Love, Sam."
                value={form.giftNoteFrom}
                onInput={(event) =>
                  setForm((current) => ({
                    ...current,
                    giftNoteFrom: event.currentTarget.value,
                  }))
                }
              />
            </div>
          </div>
          <label class="checkbox-pill">
            <input
              type="checkbox"
              id="set-christmas-greeting-enabled"
              checked={form.christmasGreetingEnabled}
              onChange={(event) =>
                setForm((current) => ({
                  ...current,
                  christmasGreetingEnabled: event.currentTarget.checked,
                }))
              }
            />
            <span>Show Christmas greeting on Find a Book</span>
          </label>
          <div class="field-group">
            <label class="field-label">Christmas / Welcome Note</label>
            <textarea
              id="set-gift-note"
              rows={2}
              placeholder="A little note shown at the top of Find a Book..."
              value={form.giftNote}
              onInput={(event) =>
                setForm((current) => ({
                  ...current,
                  giftNote: event.currentTarget.value,
                }))
              }
            />
          </div>
        </div>

        <div class="card stack full-span">
          <h3>Kindle Highlights</h3>
          <p class="muted small" id="clippings-pref-hint">
            {clippingsHint}
          </p>
          <label class="checkbox-pill">
            <input
              type="checkbox"
              id="set-show-random-clipping"
              checked={form.showRandomClipping}
              onChange={(event) =>
                setForm((current) => ({
                  ...current,
                  showRandomClipping: event.currentTarget.checked,
                }))
              }
            />
            <span>Show a random Kindle clipping each time I open FOIR</span>
          </label>
        </div>

        <div class="card stack full-span">
          <h3>Kindle &amp; Bookstore</h3>
          <p class="muted small">
            Where FOIR sends books when you tap <strong>Send to Kindle</strong>,
            and which Amazon store to open.
          </p>
          <div class="two-col">
            <div class="field-group">
              <label class="field-label">Kindle Email Address</label>
              <input
                type="email"
                id="set-kindle-email"
                placeholder="yourname_123@kindle.com"
                value={form.kindleEmail}
                onInput={(event) =>
                  setForm((current) => ({
                    ...current,
                    kindleEmail: event.currentTarget.value,
                  }))
                }
              />
            </div>
            <div class="field-group">
              <label class="field-label">Amazon Store</label>
              <select
                id="set-amazon-domain"
                value={form.amazonDomain}
                onChange={(event) =>
                  setForm((current) => ({
                    ...current,
                    amazonDomain: event.currentTarget.value,
                  }))
                }
              >
                {amazonOptions.map((domain) => (
                  <option value={domain} key={domain}>
                    {domain === "amazon.com"
                      ? "Amazon US (amazon.com)"
                      : domain === "amazon.com.au"
                        ? "Amazon Australia (amazon.com.au)"
                        : domain === "amazon.co.uk"
                          ? "Amazon UK (amazon.co.uk)"
                          : domain === "amazon.ca"
                            ? "Amazon Canada (amazon.ca)"
                            : domain}
                  </option>
                ))}
              </select>
            </div>
          </div>
        </div>

        <div class="full-span">
          <button type="submit" class="btn btn-primary btn-lg" disabled={saveBusy}>
            Save Preferences
          </button>
        </div>
      </form>

      <details class="card refine settings-import" id="settings-import">
        <summary>
          <span class="refine-title">Import Reading History</span>
          <span class="refine-summary">
            Goodreads, Kindle, Hardcover, Z-Library, EPUBs &amp; more
          </span>
        </summary>
        <div class="refine-body">
          <p class="muted small">
            Bring in your Goodreads, Amazon Kindle, and Z-Library history to build
            your taste profile and prevent repeat suggestions.
          </p>

          <div
            id="import-banner"
            class={
              importBanner
                ? `banner banner-${importBanner.kind}`
                : "banner hidden"
            }
            aria-live="polite"
          >
            {importBanner ? (
              <>
                {importBanner.title ? (
                  <strong>{importBanner.title}</strong>
                ) : null}
                {importBanner.title ? " " : null}
                {importBanner.message}
                {importBanner.notes && importBanner.notes.length > 0 ? (
                  <>
                    <br />
                    <span class="small">{importBanner.notes.join(" ")}</span>
                  </>
                ) : null}
              </>
            ) : null}
          </div>

          <div class="import-grid">
            <div class="card import-card featured-import">
              <div class="card-badge">Live API Sync · New Releases &amp; Shelves</div>
              <h3>Hardcover.app Library Sync</h3>
              <p class="muted">
                Pulls your Read, Want to Read, Currently Reading, and DNF shelves
                plus ratings directly from your Hardcover account (add your API
                token in <strong>Preferences</strong> first).
              </p>
              <div class="import-actions">
                <button
                  type="button"
                  id="hardcover-sync-btn"
                  class="btn btn-primary"
                  disabled={hardcoverBusy}
                  onClick={() => void handleHardcoverSync()}
                >
                  {hardcoverBusy ? "Syncing from Hardcover..." : "↻ Sync Hardcover Library"}
                </button>
              </div>
              {hardcoverNote ? <p class="small muted">{hardcoverNote}</p> : null}
            </div>

            <div class="card import-card featured-import">
              <div class="card-badge">Download History · zlib CLI</div>
              <h3>Z-Library Download History</h3>
              <p class="muted">
                Adds every book in your Z-Library download history to your library.
                Nothing is downloaded again, and FOIR never sees your password —
                the <code>zlib</code> CLI answers from the session saved by{" "}
                <code>zlib login</code>.
              </p>
              <details class="how-to">
                <summary>How to connect Z-Library</summary>
                <ol>
                  <li>
                    Find a reachable domain:{" "}
                    <code>docker compose exec foir zlib doctor</code>
                  </li>
                  <li>
                    Log in once:{" "}
                    <code>docker compose exec foir zlib login --domain https://…</code>{" "}
                    (or <code>zlib login</code> on the host).
                  </li>
                  <li>Come back here and import.</li>
                </ol>
              </details>
              <p class="small muted">
                Downloading a book isn't reading it, so imports land on To Be Read
                by default; books already marked Read stay Read.
              </p>
              <div class="import-actions">
                <select
                  id="zlib-history-shelf"
                  aria-label="Shelf for imported books"
                  value={zlibShelf}
                  onChange={(event) => setZlibShelf(event.currentTarget.value)}
                >
                  {ZLIB_SHELF_OPTIONS.map((option) => (
                    <option value={option.value} key={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  id="zlib-history-sync-btn"
                  class="btn btn-primary"
                  disabled={zlibBusy}
                  onClick={() => void handleZlibSync()}
                >
                  {zlibBusy ? "Importing Z-Library history..." : "↻ Import Z-Library History"}
                </button>
              </div>
              <p class="small muted" id="zlib-cli-status">
                {zlibText}
              </p>
            </div>

            <UploadImportCard
              endpoint="/api/import/goodreads"
              title="Goodreads CSV Export"
              badge="Recommended · Includes Star Ratings"
              featured
              accept=".csv"
              buttonLabel="Import Goodreads CSV"
              description={
                <>
                  Imports your Read, TBR, Currently Reading shelves, star ratings,
                  dates read, and custom bookshelves.
                </>
              }
              howTo={
                <details class="how-to">
                  <summary>How to export from Goodreads</summary>
                  <ol>
                    <li>
                      Go to <strong>Goodreads.com → My Books</strong> (on
                      desktop/browser).
                    </li>
                    <li>
                      Under <em>Tools</em> on the left sidebar, click{" "}
                      <strong>Import and export</strong>.
                    </li>
                    <li>
                      Click <strong>Export Library</strong> and download{" "}
                      <code>goodreads_library_export.csv</code>.
                    </li>
                  </ol>
                </details>
              }
              upload={(file) => apiClient.imports.goodreads(file)}
              onComplete={reportGenericImport}
              onError={reportImportError}
            />

            <UploadImportCard
              endpoint="/api/import/amazon"
              title="Amazon Kindle Data Export"
              badge="Full Kindle History"
              featured
              accept=".zip,.csv,.json"
              buttonLabel="Import Amazon Export"
              description={
                <>
                  Upload the ZIP archive from Amazon{" "}
                  <em>Request Your Data → Kindle</em>, or any individual Kindle
                  CSV/JSON file (Digital Content Ownership, Reading Sessions, or
                  Order History).
                </>
              }
              howTo={
                <details class="how-to">
                  <summary>How to request your Amazon Kindle data</summary>
                  <ol>
                    <li>
                      Visit <strong>Amazon → Account → Request Your Data</strong>{" "}
                      (Privacy Central).
                    </li>
                    <li>
                      Select <strong>Kindle</strong> and submit the request.
                    </li>
                    <li>
                      Confirm via email, wait for Amazon's download link, and upload
                      the <code>.zip</code> directly here.
                    </li>
                  </ol>
                </details>
              }
              upload={(file) => apiClient.imports.amazon(file)}
              onComplete={reportGenericImport}
              onError={reportImportError}
            />

            <UploadImportCard
              endpoint="/api/import/storygraph"
              title="StoryGraph CSV"
              accept=".csv"
              buttonLabel="Import StoryGraph CSV"
              buttonClass="btn-secondary"
              description={
                <>Imports titles, authors, read status, star ratings, moods, and tags.</>
              }
              upload={(file) => apiClient.imports.storygraph(file)}
              onComplete={reportGenericImport}
              onError={reportImportError}
            />

            <UploadImportCard
              endpoint="/api/import/clippings"
              title={
                <>
                  Kindle <code>My Clippings.txt</code>
                </>
              }
              accept=".txt"
              buttonLabel="Import Clippings"
              buttonClass="btn-secondary"
              description={
                <>
                  Plug in your Kindle via USB and grab{" "}
                  <code>documents/My Clippings.txt</code> to import every book
                  you've highlighted.
                </>
              }
              upload={(file) => apiClient.imports.clippings(file)}
              onComplete={reportGenericImport}
              onError={reportImportError}
            />

            <div class="card import-card">
              <h3>Quick Paste Book List</h3>
              <p class="muted">
                One book per line: <code>Title - Author</code> or{" "}
                <code>Title by Author</code>.
              </p>
              <form
                id="quick-list-form"
                class="upload-form"
                onSubmit={(event) => void handleQuickListImport(event)}
              >
                <textarea
                  id="quick-list-text"
                  rows={4}
                  placeholder={QUICK_LIST_PLACEHOLDER}
                  value={quickList}
                  onInput={(event) => setQuickList(event.currentTarget.value)}
                />
                <select
                  id="quick-list-shelf"
                  aria-label="Shelf for imported books"
                  value={quickShelf}
                  onChange={(event) => setQuickShelf(event.currentTarget.value)}
                >
                  {QUICK_LIST_SHELF_OPTIONS.map((option) => (
                    <option value={option.value} key={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button type="submit" class="btn btn-secondary" disabled={quickBusy}>
                  {quickBusy ? "Importing..." : "Import List"}
                </button>
              </form>
            </div>

            <div class="card import-card featured-import">
              <div class="card-badge">EPUB Library · Files Kept</div>
              <h3>Import Your EPUBs</h3>
              <p class="muted">
                Select all your DRM-free EPUBs at once. FOIR reads each book's
                title, author, and ISBN: known books are linked to their existing
                shelf entry, new books are added automatically, and every valid
                file is kept in <code>./books</code>.
              </p>
              <form
                id="epub-library-import-form"
                class="upload-form"
                onSubmit={(event) => void handleEpubImport(event)}
              >
                <input
                  ref={epubFileInputRef}
                  type="file"
                  name="files"
                  accept=".epub,application/epub+zip"
                  multiple
                  required
                />
                <select
                  id="epub-import-shelf"
                  aria-label="Shelf for new imported EPUBs"
                  value={epubShelf}
                  onChange={(event) => setEpubShelf(event.currentTarget.value)}
                >
                  {EPUB_SHELF_OPTIONS.map((option) => (
                    <option value={option.value} key={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
                <button type="submit" class="btn btn-primary" disabled={epubBusy}>
                  {epubBusy
                    ? `Importing ${epubCount} EPUB${epubCount === 1 ? "" : "s"}…`
                    : "Import EPUBs"}
                </button>
              </form>
              <p class="small muted">
                Already copied them into the <code>./books</code> folder?{" "}
                <button
                  type="button"
                  id="scan-epubs-btn"
                  class="link-btn"
                  disabled={scanBusy}
                  onClick={() => void handleScanEpubs()}
                >
                  {scanBusy ? "Scanning books folder…" : "Scan that folder instead"}
                </button>{" "}
                (files stay where they are).
              </p>
            </div>

            <div class="card import-card">
              <h3>Send Local EPUB to Kindle</h3>
              <p class="muted">
                Already have a DRM-free <code>.epub</code> on your device? Send it
                straight to your configured Kindle email.
              </p>
              <form
                id="epub-upload-kindle-form"
                class="upload-form"
                onSubmit={(event) => void handleKindleUpload(event)}
              >
                <input
                  ref={kindleFileInputRef}
                  type="file"
                  name="file"
                  accept=".epub"
                  required
                />
                <button type="submit" class="btn btn-accent" disabled={kindleBusy}>
                  {kindleBusy ? "Sending..." : "Send EPUB to Kindle →"}
                </button>
              </form>
            </div>
          </div>
        </div>
      </details>

      <div
        class="card stack"
        id="paired-devices-card"
        style="margin-top: 1.5rem;"
      >
        <div class="row-between">
          <div>
            <h3>Remote Access &amp; Paired Devices</h3>
            <p class="muted small" id="device-auth-status-text">
              {deviceStatusText}
            </p>
          </div>
          <span class={devicePillClass} id="device-auth-pill">
            {devicePillText}
          </span>
        </div>

        <div class="search-row" style="margin-top: 0.25rem;">
          <input
            type="text"
            id="new-pair-label"
            placeholder="Optional label (e.g. Wife's iPhone)"
            maxlength={80}
            value={pairLabel}
            onInput={(event) => setPairLabel(event.currentTarget.value)}
          />
          <button
            type="button"
            class="btn btn-primary"
            id="generate-pair-code-btn"
            disabled={pairBusy}
            onClick={() => void handleGeneratePairCode()}
          >
            Generate Pairing Code
          </button>
        </div>

        <div
          id="generated-pair-box"
          class={
            generatedPair ? "banner banner-success" : "banner banner-success hidden"
          }
        >
          <div class="stack" style="gap: 0.45rem;">
            <div class="row-between">
              <span>
                One-time pairing code (valid{" "}
                <strong id="generated-pair-ttl">
                  {String(generatedPair?.ttl_minutes || 15)}
                </strong>{" "}
                min):
              </span>
              <button
                type="button"
                class="btn btn-sm"
                id="copy-pair-link-btn"
                onClick={() => void handleCopyPairLink()}
              >
                Copy One-Tap Link
              </button>
            </div>
            <div
              id="generated-pair-code"
              style="font-family: var(--font-mono); font-size: 1.5rem; font-weight: 600; letter-spacing: 0.14em;"
            >
              {generatedPair?.code ?? ""}
            </div>
            <div
              class="small muted"
              id="generated-pair-url"
              style="word-break: break-all;"
            >
              {generatedPair?.pair_url ?? ""}
            </div>
          </div>
        </div>

        <div id="paired-devices-list" class="stack" style="gap: 0.5rem;">
          {devices.length > 0 ? (
            devices.map((device) => {
              const isCurrent = deviceInfo?.current_device_id === device.id;
              const lastSeen = device.last_seen_at
                ? new Date(device.last_seen_at).toLocaleDateString()
                : "";
              return (
                <div class="source-tile row-between" key={device.id}>
                  <div>
                    <strong>{device.name}</strong>
                    {isCurrent ? (
                      <span class="mini-pill" style="margin-left: 0.4rem;">
                        This device
                      </span>
                    ) : null}
                    <p class="small muted" style="margin-top: 0.2rem;">
                      Last active: {lastSeen || "just now"}
                    </p>
                  </div>
                  <button
                    type="button"
                    class="btn btn-sm revoke-device-btn"
                    data-device-id={device.id}
                    onClick={() => void handleRevokeDevice(device.id)}
                  >
                    Revoke
                  </button>
                </div>
              );
            })
          ) : deviceInfo ? (
            <p class="small muted">
              No paired devices yet. Generate a pairing code to link a phone or
              tablet.
            </p>
          ) : null}
        </div>
      </div>

      <div class="card stack" id="admin-console-card" style="margin-top: 1.4rem;">
        <div class="row-between">
          <div>
            <h3>Admin Console</h3>
            <p class="muted small">
              API keys, SMTP, OPDS, the T3 Code bridge, backups, and paired-device
              controls live in the technical settings.
            </p>
          </div>
          <a class="btn btn-secondary" href="/admin">
            Open /admin →
          </a>
        </div>
      </div>
    </section>
  );
}

export default SettingsView;
