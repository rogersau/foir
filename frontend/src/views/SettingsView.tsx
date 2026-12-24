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
 *
 * Every import uses the typed API client, shows a shared result banner, and
 * refreshes the header count, shelves, and Discover quick picks when done.
 */

import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient, { ApiError, isGatewayBlip } from "../api/client";
import type {
  AcsmFulfillResult,
  BorrowBoxLoan,
  BorrowBoxStatus,
  ImportResult,
  ReaderSettings,
  SettingsUpdate,
  ZlibCliStatus,
} from "../api/types";
import { AcsmPanel } from "../components/AcsmPanel";
import {
  canNativeInstall,
  detectPwaPlatform,
  openInstallModal,
  pwaInstalled,
  triggerNativeInstall,
} from "../lib/pwa";
import { InstallAppIcon } from "../components/PwaInstallSteps";
import {
  activeTab,
  applyTheme,
  clippingDismissed,
  loadRandomClipping,
  loadSettings as loadReaderSettings,
  readerSettings,
  refreshHeaderStats,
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
  borrowboxUrl: string;
  borrowboxUsername: string;
  borrowboxPin: string;
  indyreadsEnabled: boolean;
  shareFavoritesWithFriends: boolean;
  shareNameOnFavorites: boolean;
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
    borrowboxUrl: "",
    borrowboxUsername: "",
    borrowboxPin: "",
    indyreadsEnabled: false,
    shareFavoritesWithFriends: true,
    shareNameOnFavorites: false,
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
    borrowboxUrl: settings.borrowbox_url || "",
    borrowboxUsername: settings.borrowbox_username || "",
    borrowboxPin: "",
    indyreadsEnabled: settings.indyreads_enabled === true,
    shareFavoritesWithFriends: settings.share_favorites_with_friends !== false,
    shareNameOnFavorites: settings.share_name_on_favorites === true,
  };
}

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/** Reader-friendly Z-Library connection status (no CLI jargon). */
function formatZlibStatus(status: ZlibCliStatus | null, error: string): string {
  if (error) return "Could not check Z-Library status right now.";
  if (!status) return "Checking Z-Library connection…";
  if (!status.binary || !status.enabled) {
    return "Z-Library isn't set up yet — ask your bookshop admin if you'd like it connected.";
  }
  if (!status.logged_in) {
    return "Not connected yet — ask your bookshop admin to connect Z-Library if needed.";
  }
  if (status.quota_known) {
    const remaining = status.daily_remaining ?? 0;
    return `Connected · ${remaining} download${remaining === 1 ? "" : "s"} left today`;
  }
  return "Connected";
}

/* ------------------------------------------------------------------ */
/* Shared import banner                                                 */
/* ------------------------------------------------------------------ */

interface ImportBannerState {
  kind: "success" | "info" | "error";
  title?: string;
  message: string;
  notes?: string[];
}

/** Live one-at-a-time EPUB import progress (files upload sequentially). */
interface EpubBatchProgress {
  total: number;
  completed: number;
  currentName: string;
  currentPhase: "uploading" | "processing";
  currentLoaded: number;
  currentTotal: number;
  totalBytes: number;
  completedBytes: number;
  imported: number;
  linked: number;
  skipped: number;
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

  const [borrowboxStatus, setBorrowboxStatus] = useState<BorrowBoxStatus | null>(null);
  const [borrowboxStatusErr, setBorrowboxStatusErr] = useState("");
  const [borrowboxTesting, setBorrowboxTesting] = useState(false);
  const [borrowboxLoans, setBorrowboxLoans] = useState<BorrowBoxLoan[] | null>(null);
  const [borrowboxLoansLibrary, setBorrowboxLoansLibrary] = useState("");
  const [borrowboxLoansBusy, setBorrowboxLoansBusy] = useState(false);
  const [borrowboxLoanActionId, setBorrowboxLoanActionId] = useState<string | null>(null);
  const [borrowboxFulfilled, setBorrowboxFulfilled] = useState<
    Record<string, AcsmFulfillResult>
  >({});
  const [borrowboxActiveShelf, setBorrowboxActiveShelf] = useState("currently-reading");
  const [borrowboxHistoryShelf, setBorrowboxHistoryShelf] = useState("read");
  const [borrowboxSyncBusy, setBorrowboxSyncBusy] = useState(false);

  const [quickList, setQuickList] = useState("");
  const [quickShelf, setQuickShelf] = useState("read");
  const [quickBusy, setQuickBusy] = useState(false);

  const [epubShelf, setEpubShelf] = useState("to-read");
  const [epubBusy, setEpubBusy] = useState(false);
  const [epubProgress, setEpubProgress] = useState<EpubBatchProgress | null>(null);
  const epubAbortRef = useRef<AbortController | null>(null);
  const [scanBusy, setScanBusy] = useState(false);
  const [epubBanner, setEpubBanner] = useState<ImportBannerState | null>(null);
  const epubFileInputRef = useRef<HTMLInputElement | null>(null);

  const [kindleBusy, setKindleBusy] = useState(false);
  const kindleFileInputRef = useRef<HTMLInputElement | null>(null);

  const zlibText = formatZlibStatus(zlibStatus, zlibError);
  const epubPercent = epubProgress
    ? epubProgress.totalBytes > 0
      ? Math.min(
          100,
          Math.round(
            ((epubProgress.completedBytes + epubProgress.currentLoaded) /
              epubProgress.totalBytes) *
              100,
          ),
        )
      : Math.round((epubProgress.completed / Math.max(1, epubProgress.total)) * 100)
    : 0;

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
        setHardcoverNote("Ask your bookshop admin to connect Hardcover if needed.");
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
    void apiClient.borrowbox
      .status()
      .then((status) => {
        if (!cancelled) {
          setBorrowboxStatus(status);
          setBorrowboxStatusErr("");
        }
      })
      .catch(() => {
        // non-blocking status load
      });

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
    const imported = result.imported || 0;
    const linked = result.linked || 0;
    const skipped = result.skipped || 0;
    const notes = result.notes || [];
    const nothingAdded = imported === 0 && linked === 0;
    const hasValidationFailure =
      nothingAdded &&
      skipped > 0 &&
      notes.some(
        (note) =>
          !note.includes("already in your library") &&
          !note.includes("already linked"),
      );
    const kind: ImportBannerState["kind"] = hasValidationFailure
      ? "error"
      : nothingAdded
        ? "info"
        : "success";
    const message = `${imported} new ${
      imported === 1 ? "book" : "books"
    } added, ${linked} linked to existing ${
      linked === 1 ? "book" : "books"
    }, ${skipped} skipped`;
    const bannerState: ImportBannerState = {
      kind,
      title: `${label}:`,
      message,
      notes,
    };
    setImportBanner(bannerState);
    setEpubBanner(bannerState);
    if (hasValidationFailure) {
      showToast(notes[0] || `${label}: ${message}`, true);
    } else {
      showToast(`${label}: ${message}`);
    }
    afterImportRefresh();
  }

  function reportEpubError(err: unknown): void {
    const message = errorMessage(err);
    const bannerState: ImportBannerState = { kind: "error", message };
    setImportBanner(bannerState);
    setEpubBanner(bannerState);
    showToast(message, true);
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
    if (!files.length) {
      showToast("Choose one or more .epub files first.", true);
      return;
    }

    // Upload one file at a time: a single giant request for dozens of books
    // gives no feedback until everything is done (and can hit size/time
    // limits at a proxy). One-by-one shows live progress, isolates a bad
    // file, and can be cancelled keeping whatever already imported.
    const controller = new AbortController();
    epubAbortRef.current = controller;
    const totalBytes = files.reduce((sum, file) => sum + (file.size || 0), 0);
    const aggregate: ImportResult = {
      source: "epub-upload",
      imported: 0,
      updated: 0,
      skipped: 0,
      total_seen: 0,
      linked: 0,
      sample_titles: [],
      notes: [],
    };
    let omittedNotes = 0;
    const addNote = (note: string): void => {
      if (aggregate.notes.length < 12) {
        aggregate.notes.push(note);
      } else {
        omittedNotes += 1;
      }
    };
    const progress: EpubBatchProgress = {
      total: files.length,
      completed: 0,
      currentName: "",
      currentPhase: "uploading",
      currentLoaded: 0,
      currentTotal: 0,
      totalBytes,
      completedBytes: 0,
      imported: 0,
      linked: 0,
      skipped: 0,
    };

    setEpubBusy(true);
    setEpubProgress({ ...progress });
    setEpubBanner(null);
    let cancelled = false;
    try {
      for (const file of files) {
        if (controller.signal.aborted) {
          cancelled = true;
          break;
        }
        progress.currentName = file.name;
        progress.currentPhase = "uploading";
        progress.currentLoaded = 0;
        progress.currentTotal = file.size || 0;
        setEpubProgress({ ...progress });

        let result: ImportResult | null = null;
        for (let attempt = 0; attempt < 2; attempt += 1) {
          try {
            result = await apiClient.imports.epub(file, epubShelf, {
              signal: controller.signal,
              onProgress: (upload) => {
                progress.currentPhase = upload.phase;
                progress.currentLoaded = upload.loaded;
                progress.currentTotal = upload.total || file.size || 0;
                setEpubProgress({ ...progress });
              },
            });
            break;
          } catch (err) {
            if (controller.signal.aborted) {
              cancelled = true;
              break;
            }
            const retryable = isGatewayBlip(err) || !(err instanceof ApiError);
            if (attempt === 0 && retryable) {
              progress.currentPhase = "uploading";
              progress.currentLoaded = 0;
              setEpubProgress({ ...progress });
              await new Promise<void>((resolve) => {
                setTimeout(resolve, 1500);
              });
              continue;
            }
            aggregate.skipped += 1;
            aggregate.total_seen += 1;
            addNote(`${file.name || "file"}: ${errorMessage(err)}`);
            result = null;
            break;
          }
        }
        if (cancelled) break;

        if (result) {
          aggregate.imported += result.imported || 0;
          aggregate.updated += result.updated || 0;
          aggregate.linked += result.linked || 0;
          aggregate.skipped += result.skipped || 0;
          aggregate.total_seen += result.total_seen || 1;
          for (const title of result.sample_titles || []) {
            if (aggregate.sample_titles.length < 8) aggregate.sample_titles.push(title);
          }
          for (const note of result.notes || []) addNote(note);
        }
        progress.completed += 1;
        progress.completedBytes += file.size || 0;
        progress.currentLoaded = 0;
        progress.imported = aggregate.imported;
        progress.linked = aggregate.linked;
        progress.skipped = aggregate.skipped;
        setEpubProgress({ ...progress });
      }

      if (omittedNotes > 0) {
        aggregate.notes.push(`…and ${omittedNotes} more skipped files.`);
      }
      if (cancelled) {
        if (aggregate.total_seen > 0 || progress.completed > 0) {
          aggregate.notes.push(
            `Stopped after ${progress.completed} of ${files.length} files. ` +
              "Books already imported were kept — choose the rest again to continue.",
          );
          reportEpubImport(aggregate, "EPUB import stopped");
        } else {
          const bannerState: ImportBannerState = {
            kind: "info",
            message: "Import cancelled — no files were imported.",
          };
          setImportBanner(bannerState);
          setEpubBanner(bannerState);
          showToast("EPUB import cancelled — no files were imported.");
        }
      } else {
        reportEpubImport(aggregate, "EPUB import complete");
      }
      if (input) input.value = "";
    } catch (err) {
      if (aggregate.total_seen > 0 || progress.completed > 0) {
        addNote(errorMessage(err));
        reportEpubImport(aggregate, "EPUB import stopped");
      } else {
        reportEpubError(err);
      }
    } finally {
      epubAbortRef.current = null;
      setEpubBusy(false);
      setEpubProgress(null);
    }
  }

  async function handleScanEpubs(): Promise<void> {
    if (scanBusy) return;
    setScanBusy(true);
    setEpubBanner(null);
    try {
      const result = await apiClient.imports.scanEpubs(epubShelf);
      reportEpubImport(result, "Books folder scanned");
    } catch (err) {
      reportEpubError(err);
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
  /* Preferences                                                      */
  /* -------------------------------------------------------------- */

  async function handleCopySenderEmail(): Promise<void> {
    const sender = readerSettings.value?.smtp_from_email?.trim() || "";
    if (!sender) return;
    try {
      await navigator.clipboard.writeText(sender);
      showToast("Sender email copied");
    } catch {
      showToast("Could not copy automatically — select the address above.", true);
    }
  }

  async function handleTestBorrowBox(testSignIn = false): Promise<void> {
    if (borrowboxTesting) return;
    setBorrowboxTesting(true);
    setBorrowboxStatusErr("");
    try {
      const typedUrl = form.borrowboxUrl.trim();
      const status = await apiClient.borrowbox.status({
        test: true,
        url: testSignIn ? undefined : typedUrl || undefined,
      });
      setBorrowboxStatus(status);
      if (status.base_url && !testSignIn) {
        setForm((current) => ({ ...current, borrowboxUrl: status.base_url }));
      }
      showToast(status.detail || "BorrowBox connected!");
    } catch (err) {
      const msg = errorMessage(err, "Could not reach BorrowBox.");
      setBorrowboxStatusErr(msg);
      showToast(msg, true);
    } finally {
      setBorrowboxTesting(false);
    }
  }

  async function handleLoadBorrowBoxLoans(): Promise<void> {
    if (borrowboxLoansBusy) return;
    setBorrowboxLoansBusy(true);
    setBorrowboxStatusErr("");
    try {
      const res = await apiClient.borrowbox.loans();
      setBorrowboxLoans(res.loans || []);
      setBorrowboxLoansLibrary(res.library_name || "");
      showToast(
        res.loans.length > 0
          ? `Loaded ${res.loans.length} active BorrowBox loan${res.loans.length === 1 ? "" : "s"}.`
          : "No active BorrowBox loans right now.",
      );
    } catch (err) {
      const msg = errorMessage(err, "Could not load BorrowBox loans.");
      setBorrowboxStatusErr(msg);
      showToast(msg, true);
    } finally {
      setBorrowboxLoansBusy(false);
    }
  }

  async function handleFulfillBorrowBoxLoan(loan: BorrowBoxLoan): Promise<void> {
    if (borrowboxLoanActionId || !loan.loan_id) return;
    setBorrowboxLoanActionId(loan.loan_id);
    try {
      const res = await apiClient.borrowbox.fulfill(loan.loan_id, {
        saveToLibrary: true,
        shelf: "currently-reading",
      });
      setBorrowboxFulfilled((prev) => ({ ...prev, [loan.loan_id]: res }));
      showToast(res.message || `Fulfilled "${res.title || loan.title}"!`);
      if (res.saved_to_library) {
        afterImportRefresh();
      }
    } catch (err) {
      showToast(errorMessage(err, "Could not fulfill BorrowBox eBook."), true);
    } finally {
      setBorrowboxLoanActionId(null);
    }
  }

  async function handleRenewBorrowBoxLoan(loan: BorrowBoxLoan): Promise<void> {
    if (borrowboxLoanActionId || !loan.loan_id || !loan.end_ms) return;
    setBorrowboxLoanActionId(loan.loan_id);
    try {
      const res = await apiClient.borrowbox.renew(loan.loan_id, loan.end_ms);
      showToast(res.message || "Loan renewed!");
      await handleLoadBorrowBoxLoans();
    } catch (err) {
      showToast(errorMessage(err, "Could not renew loan."), true);
    } finally {
      setBorrowboxLoanActionId(null);
    }
  }

  async function handleReturnBorrowBoxLoan(loan: BorrowBoxLoan): Promise<void> {
    if (borrowboxLoanActionId || !loan.loan_id) return;
    const ok =
      typeof window === "undefined" ||
      window.confirm(`Return "${loan.title}" to your library on BorrowBox?`);
    if (!ok) return;
    setBorrowboxLoanActionId(loan.loan_id);
    try {
      const res = await apiClient.borrowbox.returnLoan(loan.loan_id);
      showToast(res.message || "Loan returned.");
      setBorrowboxLoans((current) =>
        current ? current.filter((item) => item.loan_id !== loan.loan_id) : current,
      );
    } catch (err) {
      showToast(errorMessage(err, "Could not return loan."), true);
    } finally {
      setBorrowboxLoanActionId(null);
    }
  }

  async function handleClearBorrowBoxCredentials(): Promise<void> {
    const ok =
      typeof window === "undefined" ||
      window.confirm("Remove your saved BorrowBox card number and PIN from FOIR?");
    if (!ok) return;
    try {
      await apiClient.borrowbox.clearCredentials();
      setBorrowboxLoans(null);
      setForm((current) => ({
        ...current,
        borrowboxUsername: "",
        borrowboxPin: "",
      }));
      const reloaded = await loadReaderSettings();
      if (reloaded) setForm(settingsToForm(reloaded));
      const status = await apiClient.borrowbox.status();
      setBorrowboxStatus(status);
      showToast("BorrowBox card removed.");
    } catch (err) {
      showToast(errorMessage(err, "Could not clear BorrowBox credentials."), true);
    }
  }

  async function handleBorrowBoxSync(): Promise<void> {
    if (borrowboxSyncBusy) return;
    setBorrowboxSyncBusy(true);
    try {
      const result = await apiClient.imports.borrowbox({
        activeShelf: borrowboxActiveShelf,
        historyShelf: borrowboxHistoryShelf,
        includeActive: true,
        includeHistory: true,
      });
      setImportBanner({
        kind: "success",
        title: "BorrowBox sync complete:",
        message: `${result.imported} new books added, ${result.updated} updated`,
        notes: result.notes,
      });
      afterImportRefresh();
    } catch (err) {
      reportImportError(err);
    } finally {
      setBorrowboxSyncBusy(false);
    }
  }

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
      borrowbox_url: form.borrowboxUrl.trim(),
      borrowbox_username: form.borrowboxUsername.trim(),
      indyreads_enabled: form.indyreadsEnabled,
      share_favorites_with_friends: form.shareFavoritesWithFriends,
      share_name_on_favorites: form.shareNameOnFavorites,
    };
    if (form.borrowboxPin.trim()) {
      payload.borrowbox_pin = form.borrowboxPin.trim();
    }

    clippingDismissed.value = false;
    setSaveBusy(true);
    try {
      const updated = await apiClient.settings.update(payload);
      readerSettings.value = updated;
      setForm(settingsToForm(updated));
      setSettingsBanner({ kind: "success", message: "Preferences saved!" });
      void loadRandomClipping();
      void refreshQuickPicks();
      void apiClient.borrowbox
        .status()
        .then((status) => {
          setBorrowboxStatus(status);
          setBorrowboxStatusErr("");
        })
        .catch(() => {});
    } catch (err) {
      setSettingsBanner({ kind: "error", message: errorMessage(err) });
    } finally {
      setSaveBusy(false);
    }
  }

  /* -------------------------------------------------------------- */
  /* Render                                                          */
  /* -------------------------------------------------------------- */

  const theme = themePreference.value;
  const settingsInfo = readerSettings.value;
  const senderEmail = settingsInfo?.smtp_from_email?.trim() || "";
  const adminName = settingsInfo?.admin_name?.trim() || "your bookshop admin";
  const isFriendReader = Boolean(
    settingsInfo?.current_user && !settingsInfo.current_user.is_primary,
  );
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
      : "Import your Kindle My Clippings.txt under Import Reading History below to see a random highlight each time you open FOIR.";

  const effectiveHardcoverNote =
    hardcoverNote ||
    (settingsInfo && !settingsInfo.hardcover_configured
      ? "Ask your bookshop admin to connect Hardcover if needed."
      : "");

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

        <div class="card stack full-span pwa-pref-card" id="pref-install-app-card">
          <div class="pwa-pref-head">
            <div>
              <h3>Home Screen App</h3>
              <p class="muted small" style={{ margin: "0.2rem 0 0" }}>
                {pwaInstalled.value
                  ? "You're reading in the installed FOIR app — full-screen with no browser bars."
                  : canNativeInstall.value
                    ? "Install FOIR on your Home Screen for one-tap, full-screen reading."
                    : detectPwaPlatform().os === "ios"
                      ? "Add FOIR to your iPhone or iPad Home Screen so it opens like a native app."
                      : "Install FOIR as an app for a clean, full-screen reading window."}
              </p>
            </div>
            {pwaInstalled.value ? (
              <span class="pwa-installed-badge" aria-label="App installed">
                ✓ Installed
              </span>
            ) : (
              <div class="pwa-pref-actions">
                {canNativeInstall.value ? (
                  <button
                    type="button"
                    class="btn btn-primary btn-sm"
                    id="pref-install-app-btn"
                    onClick={async () => {
                      const outcome = await triggerNativeInstall();
                      if (outcome === "accepted") {
                        showToast("FOIR is installing to your Home Screen!");
                      } else if (outcome === "unavailable") {
                        openInstallModal();
                      }
                    }}
                  >
                    <InstallAppIcon />
                    <span>Install FOIR App</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    id="pref-install-guide-btn"
                    onClick={openInstallModal}
                  >
                    <InstallAppIcon />
                    <span>How to Install</span>
                  </button>
                )}
              </div>
            )}
          </div>
        </div>

        <div class="card stack full-span">
          <h3>Personalization &amp; Bookplate</h3>
          <p class="muted small">
            {isFriendReader
              ? "Personalizes your Ex Libris bookplate and welcome note on the home screen."
              : "Personalizes your Ex Libris bookplate, colophon, and welcome note on the home screen."}
          </p>
          <div class="field-group">
            <label class="field-label" for="set-reader-name">
              Your Name (Ex Libris)
            </label>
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
            <span>
              {isFriendReader
                ? "Show welcome note on home screen"
                : "Show Christmas dedication note on home screen"}
            </span>
          </label>
          <details class="dedication-editor">
            <summary>
              {isFriendReader ? "Edit welcome note" : "Edit dedication inscription"}
            </summary>
            <div class="dedication-editor-body stack">
              <div class="field-group">
                <label class="field-label" for="set-gift-from">
                  {isFriendReader ? "Signed From" : "Dedication Signed From"}
                </label>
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
              <div class="field-group">
                <label class="field-label" for="set-gift-note">
                  {isFriendReader ? "Welcome Note" : "Christmas / Welcome Note"}
                </label>
                <textarea
                  id="set-gift-note"
                  rows={3}
                  placeholder="A little note shown on your home screen..."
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
          </details>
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

        <div class="card stack full-span settings-friend-circle" id="friend-circle-card">
          <h3>Friend Circle</h3>
          <p class="muted small">
            Only books you finish and rate 4.5–5★ are ever shared with other
            readers on this FOIR. Your TBR, lower ratings, notes, and clippings
            always stay private.
          </p>
          <label class="checkbox-pill">
            <input
              type="checkbox"
              id="set-share-favorites"
              checked={form.shareFavoritesWithFriends}
              onChange={(event) => {
                const checked = event.currentTarget.checked;
                setForm((current) => ({
                  ...current,
                  shareFavoritesWithFriends: checked,
                }));
              }}
            />
            <span>
              Share my 4.5–5★ favorites with friends in this bookshop
            </span>
          </label>
          <label
            class={
              form.shareFavoritesWithFriends
                ? "checkbox-pill"
                : "checkbox-pill is-disabled"
            }
          >
            <input
              type="checkbox"
              id="set-share-name-favorites"
              checked={form.shareNameOnFavorites}
              disabled={!form.shareFavoritesWithFriends}
              onChange={(event) =>
                setForm((current) => ({
                  ...current,
                  shareNameOnFavorites: event.currentTarget.checked,
                }))
              }
            />
            <span>
              Show my name on my 5★ picks (off = anonymous &apos;Loved by a
              friend&apos;)
            </span>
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

          {senderEmail ? (
            <div class="kindle-onboarding" id="kindle-sender-onboarding">
              <div class="kindle-onboarding-head">
                <strong>Approve FOIR's sender address in Amazon</strong>
                <p class="small muted" style="margin: 0.2rem 0 0;">
                  Amazon only accepts Kindle books sent from addresses on your
                  Approved Personal Document E-mail List.
                </p>
              </div>
              <div class="kindle-sender-row">
                <code class="kindle-sender-address">{senderEmail}</code>
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  id="copy-kindle-sender-btn"
                  onClick={() => void handleCopySenderEmail()}
                >
                  Copy
                </button>
              </div>
              <details class="how-to">
                <summary>How to set up Send to Kindle</summary>
                <ol>
                  <li>
                    Find your <code>@kindle.com</code> address in Amazon{" "}
                    <strong>Manage Your Content and Devices → Devices → Kindle</strong>{" "}
                    and paste it above.
                  </li>
                  <li>
                    Open <strong>Preferences → Personal Document Settings → Approved
                    Personal Document E-mail List</strong>.
                  </li>
                  <li>
                    Add <code>{senderEmail}</code> so Amazon accepts books sent from
                    FOIR.
                  </li>
                </ol>
              </details>
            </div>
          ) : null}

          {settingsInfo && !settingsInfo.kindle_configured ? (
            <p class="small muted kindle-muted-note">
              Send to Kindle isn't turned on yet — ask {adminName} if you'd like it
              enabled.
            </p>
          ) : null}
        </div>

        <div class="card stack full-span" id="local-library-card">
          <h3>Local Library (BorrowBox &amp; indyreads)</h3>
          <p class="muted small">
            Check live eBook &amp; audiobook availability at your local library right on
            recommendations, search results, and books on your shelves.
          </p>

          <div class="field-group">
            <label class="field-label" for="set-borrowbox-url">
              BorrowBox Library Address
            </label>
            <div class="library-url-row">
              <input
                type="text"
                id="set-borrowbox-url"
                placeholder="bluemountains.borrowbox.com"
                value={form.borrowboxUrl}
                onInput={(event) =>
                  setForm((current) => ({
                    ...current,
                    borrowboxUrl: event.currentTarget.value,
                  }))
                }
              />
              <button
                type="button"
                class="btn btn-secondary btn-sm"
                id="test-borrowbox-btn"
                disabled={borrowboxTesting || !form.borrowboxUrl.trim()}
                onClick={() => void handleTestBorrowBox(false)}
              >
                {borrowboxTesting ? "Checking…" : "Test Library"}
              </button>
            </div>
            {borrowboxStatusErr ? (
              <p class="library-status-line is-error">{borrowboxStatusErr}</p>
            ) : borrowboxStatus?.configured ? (
              <p class="library-status-line is-ok">✓ {borrowboxStatus.detail}</p>
            ) : (
              <p class="small muted" style={{ margin: "0.2rem 0 0" }}>
                Leave blank to disable BorrowBox, or enter your council library address
                (e.g. <code>bluemountains.borrowbox.com</code>).
              </p>
            )}
          </div>

          <label class="checkbox-pill">
            <input
              type="checkbox"
              id="set-indyreads-enabled"
              checked={form.indyreadsEnabled}
              onChange={(event) =>
                setForm((current) => ({
                  ...current,
                  indyreadsEnabled: event.currentTarget.checked,
                }))
              }
            />
            <span>
              Show <strong>indyreads</strong> search links (State Library of NSW &amp;
              participating public libraries)
            </span>
          </label>

          <details class="dedication-editor">
            <summary>
              Connect BorrowBox library card (optional — for active loans &amp; history sync)
            </summary>
            <div class="dedication-editor-body stack">
              <p class="small muted" style={{ margin: 0 }}>
                Live availability works without signing in. Save your library card number
                and PIN to borrow or reserve directly from book cards, manage active loans,
                download Adobe Digital Editions (<code>.acsm</code>) tickets for eBooks, or
                import your BorrowBox borrowing history into FOIR.
              </p>
              <div class="two-col">
                <div class="field-group">
                  <label class="field-label" for="set-borrowbox-username">
                    Library Card Number / Barcode
                  </label>
                  <input
                    type="text"
                    id="set-borrowbox-username"
                    autocomplete="off"
                    placeholder="e.g. 21234000123456"
                    value={form.borrowboxUsername}
                    onInput={(event) =>
                      setForm((current) => ({
                        ...current,
                        borrowboxUsername: event.currentTarget.value,
                      }))
                    }
                  />
                </div>
                <div class="field-group">
                  <label class="field-label" for="set-borrowbox-pin">
                    Library PIN / Password
                  </label>
                  <input
                    type="password"
                    id="set-borrowbox-pin"
                    autocomplete="new-password"
                    placeholder={
                      settingsInfo?.borrowbox_pin_set
                        ? "Saved — enter a new PIN to replace"
                        : "Enter library PIN"
                    }
                    value={form.borrowboxPin}
                    onInput={(event) =>
                      setForm((current) => ({
                        ...current,
                        borrowboxPin: event.currentTarget.value,
                      }))
                    }
                  />
                </div>
              </div>
              {settingsInfo?.borrowbox_account_configured ? (
                <div class="library-actions-row">
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    disabled={borrowboxTesting}
                    onClick={() => void handleTestBorrowBox(true)}
                  >
                    {borrowboxTesting ? "Checking sign-in…" : "Test Sign-In"}
                  </button>
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    disabled={borrowboxLoansBusy}
                    onClick={() => void handleLoadBorrowBoxLoans()}
                  >
                    {borrowboxLoansBusy
                      ? "Loading loans…"
                      : borrowboxLoans === null
                        ? "View Active Loans"
                        : "↻ Refresh Loans"}
                  </button>
                  <button
                    type="button"
                    class="link-btn small"
                    onClick={() => void handleClearBorrowBoxCredentials()}
                  >
                    Disconnect Card
                  </button>
                </div>
              ) : (
                <p class="small muted" style={{ margin: 0 }}>
                  Enter your library address, card number, and PIN, then click{" "}
                  <strong>Save Preferences</strong> below to connect.
                </p>
              )}

              {borrowboxLoans !== null ? (
                <div class="borrowbox-loans-list" id="borrowbox-active-loans">
                  {borrowboxLoans.length === 0 ? (
                    <p class="small muted" style={{ margin: 0 }}>
                      No active BorrowBox loans
                      {borrowboxLoansLibrary ? ` at ${borrowboxLoansLibrary}` : ""}.
                    </p>
                  ) : (
                    borrowboxLoans.map((loan) => (
                      <div
                        class="borrowbox-loan-item"
                        key={loan.loan_id || loan.product_id || loan.title}
                      >
                        <div class="borrowbox-loan-meta">
                          <div class="borrowbox-loan-title">{loan.title}</div>
                          <div class="borrowbox-loan-sub">
                            {loan.author || "Unknown author"} ·{" "}
                            {loan.media_kind === "audiobook" ? "eAudiobook" : "eBook"}
                          </div>
                          {loan.due_label ? (
                            <div class="borrowbox-loan-due">
                              Due {loan.due_label}
                              {loan.days_left !== null
                                ? ` · ${loan.days_left} day${loan.days_left === 1 ? "" : "s"} left`
                                : ""}
                              {loan.renewals_left !== null
                                ? ` · ${loan.renewals_left} renewal${loan.renewals_left === 1 ? "" : "s"} left`
                                : ""}
                            </div>
                          ) : null}
                        </div>
                        <div class="borrowbox-loan-actions">
                          <a
                            class="btn btn-secondary btn-sm"
                            href={loan.product_url}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            Open ↗
                          </a>
                          {loan.loan_id && loan.media_kind === "ebook" ? (
                            <>
                              {settingsInfo?.acsm_authorized ? (
                                borrowboxFulfilled[loan.loan_id] ? (
                                  <a
                                    class="btn btn-primary btn-sm"
                                    href={borrowboxFulfilled[loan.loan_id].download_url}
                                    download={borrowboxFulfilled[loan.loan_id].filename}
                                  >
                                    ↓ Download{" "}
                                    {borrowboxFulfilled[loan.loan_id].format.toUpperCase()}
                                  </a>
                                ) : (
                                  <button
                                    type="button"
                                    class="btn btn-primary btn-sm"
                                    disabled={borrowboxLoanActionId === loan.loan_id}
                                    title="Fulfill this BorrowBox .acsm ticket directly into an EPUB/PDF"
                                    onClick={() => void handleFulfillBorrowBoxLoan(loan)}
                                  >
                                    {borrowboxLoanActionId === loan.loan_id
                                      ? "Fulfilling…"
                                      : "Fulfill eBook"}
                                  </button>
                                )
                              ) : null}
                              <a
                                class="btn btn-secondary btn-sm"
                                href={apiClient.borrowbox.acsmUrl(loan.loan_id)}
                                download
                                title="Download unmodified Adobe Digital Editions (.acsm) license ticket for PC/Mac or Kobo"
                              >
                                ↓ .acsm
                              </a>
                            </>
                          ) : null}
                          {loan.loan_id && loan.end_ms && loan.renewals_left !== 0 ? (
                            <button
                              type="button"
                              class="btn btn-ghost btn-sm"
                              disabled={borrowboxLoanActionId === loan.loan_id}
                              onClick={() => void handleRenewBorrowBoxLoan(loan)}
                            >
                              Renew
                            </button>
                          ) : null}
                          {loan.loan_id ? (
                            <button
                              type="button"
                              class="btn btn-ghost btn-sm"
                              disabled={borrowboxLoanActionId === loan.loan_id}
                              onClick={() => void handleReturnBorrowBoxLoan(loan)}
                            >
                              Return
                            </button>
                          ) : null}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              ) : null}
            </div>
          </details>
        </div>

        <div class="full-span">
          <button type="submit" class="btn btn-primary btn-lg" disabled={saveBusy}>
            Save Preferences
          </button>
        </div>
      </form>

      <AcsmPanel
        active={active}
        onStatusChange={() => {
          void loadReaderSettings();
        }}
        onLibraryChanged={afterImportRefresh}
      />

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
              <div class="card-badge">Live Sync · New Releases &amp; Shelves</div>
              <h3>Hardcover.app Library Sync</h3>
              <p class="muted">
                Pulls your Read, Want to Read, Currently Reading, and DNF shelves
                plus ratings directly from your Hardcover account.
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
              {effectiveHardcoverNote ? (
                <p class="small muted">{effectiveHardcoverNote}</p>
              ) : null}
            </div>

            <div class="card import-card featured-import">
              <div class="card-badge">Download History · Z-Library</div>
              <h3>Z-Library Download History</h3>
              <p class="muted">
                Adds every book from your Z-Library download history to your
                library. Nothing is downloaded again, and FOIR never asks for or
                stores your password.
              </p>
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

            <div class="card import-card featured-import">
              <div class="card-badge">Local Library · BorrowBox</div>
              <h3>BorrowBox Loans &amp; History</h3>
              <p class="muted">
                Pulls your active BorrowBox loans and past borrowing history into your
                FOIR shelves (books already marked Read stay Read).
              </p>
              <div class="import-actions">
                <select
                  id="borrowbox-active-shelf"
                  aria-label="Shelf for active BorrowBox loans"
                  value={borrowboxActiveShelf}
                  onChange={(event) => setBorrowboxActiveShelf(event.currentTarget.value)}
                >
                  <option value="currently-reading">Active loans → Currently Reading</option>
                  <option value="to-read">Active loans → To Be Read</option>
                  <option value="read">Active loans → Read</option>
                </select>
                <select
                  id="borrowbox-history-shelf"
                  aria-label="Shelf for past BorrowBox loans"
                  value={borrowboxHistoryShelf}
                  onChange={(event) => setBorrowboxHistoryShelf(event.currentTarget.value)}
                >
                  <option value="read">Past loans → Read</option>
                  <option value="to-read">Past loans → To Be Read</option>
                </select>
                <button
                  type="button"
                  id="borrowbox-sync-btn"
                  class="btn btn-primary"
                  disabled={borrowboxSyncBusy || !settingsInfo?.borrowbox_account_configured}
                  onClick={() => void handleBorrowBoxSync()}
                >
                  {borrowboxSyncBusy ? "Syncing BorrowBox..." : "↻ Sync BorrowBox History"}
                </button>
              </div>
              <p class="small muted">
                {settingsInfo?.borrowbox_account_configured
                  ? borrowboxStatus?.library_name
                    ? `Ready · ${borrowboxStatus.library_name}`
                    : "Library card connected — ready to sync."
                  : "Connect your BorrowBox library address, card number, and PIN under Local Library above first."}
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
                Select all your DRM-free EPUBs at once — they're uploaded one at a
                time so you can watch progress and stop partway. FOIR reads each
                book's title, author, and ISBN: known books are linked to their
                existing shelf entry, new books are added automatically, and every
                valid file is saved in your library.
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
                    ? epubProgress
                      ? `Importing ${epubProgress.completed} of ${epubProgress.total}…`
                      : "Importing…"
                    : "Import EPUBs"}
                </button>
              </form>
              {epubBusy && epubProgress ? (
                <div class="epub-import-progress" aria-live="polite">
                  <progress
                    class="epub-progress-bar"
                    value={epubPercent}
                    max={100}
                    aria-label={`Importing ${epubProgress.completed} of ${epubProgress.total} EPUBs (${epubPercent}%)`}
                  />
                  <div class="epub-progress-status">
                    {epubProgress.currentPhase === "processing"
                      ? "Reading"
                      : "Uploading"}{" "}
                    {epubProgress.completed + 1} of {epubProgress.total}
                    {epubProgress.currentName ? (
                      <>
                        {" "}
                        — <strong>{epubProgress.currentName}</strong>
                      </>
                    ) : null}
                    {epubProgress.currentPhase === "processing"
                      ? " (uploaded — FOIR is reading it now)"
                      : epubPercent > 0
                        ? ` · ${epubPercent}%`
                        : ""}
                    {(epubProgress.imported > 0 ||
                      epubProgress.linked > 0 ||
                      epubProgress.skipped > 0) && (
                      <>
                        {" "}
                        · {epubProgress.imported} added, {epubProgress.linked} linked,{" "}
                        {epubProgress.skipped} skipped so far
                      </>
                    )}
                  </div>
                  <div class="epub-progress-actions">
                    <button
                      type="button"
                      class="btn btn-secondary"
                      onClick={() => epubAbortRef.current?.abort()}
                    >
                      Stop here (keep books imported so far)
                    </button>
                  </div>
                </div>
              ) : null}
              <p class="small muted">
                Already added files to your books folder?{" "}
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
              {epubBanner ? (
                <div
                  id="epub-import-banner"
                  class={`banner banner-${epubBanner.kind}`}
                  aria-live="polite"
                >
                  {epubBanner.title ? <strong>{epubBanner.title}</strong> : null}
                  {epubBanner.title ? " " : null}
                  {epubBanner.message}
                  {epubBanner.notes && epubBanner.notes.length > 0 ? (
                    <>
                      <br />
                      <span class="small">{epubBanner.notes.join(" ")}</span>
                    </>
                  ) : null}
                </div>
              ) : null}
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

      <div class="settings-footnote">
        <a class="settings-admin-link" href="/admin">
          Admin
        </a>
      </div>
    </section>
  );
}

export default SettingsView;
