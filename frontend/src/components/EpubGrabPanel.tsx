/**
 * EPUB Grab panel — one grab button, a marked result, then Send to Kindle /
 * Download / Try another.
 *
 * Behaviour is a typed port of `epubGrabPanelHtml`, `fetchGrabbedEpub`,
 * `wireEpubGrab`, and `releaseGrabObjectUrls` from `app/static/app.js`:
 * - the server picks ONE validated EPUB per attempt,
 * - "Try another" excludes every candidate grabbed so far,
 * - the bytes live in this tab as a Blob ObjectURL until the next grab/unmount,
 * - Kindle failures highlight the Download fallback and keep the file usable.
 *
 * The `.epub-grab-*` classes and wrapper structure are unchanged so
 * `books.css` styles the panel identically.
 */

import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import apiClient, { ApiError } from "../api/client";
import type { FetchEpubParams, SourceOption } from "../api/types";
import { filenameFromContentDisposition } from "../lib/format";
import { showToast } from "../state/app";

export interface EpubGrabBook {
  title: string;
  author: string;
  isbn?: string | null;
  isbn13?: string | null;
  /** Legacy `book.published_year` / `book.year`. */
  year?: number | null;
  published_year?: number | null;
  page_count?: number | null;
  cover_url?: string | null;
  series_name?: string | null;
  series_position?: number | null;
  series_id?: number | null;
  /** Existing library row, when the panel is opened from a saved book. */
  book_id?: number | null;
  id?: number | null;
}

export interface EpubSavedInfo {
  bookId: number;
  filename: string;
  formattingStatus?: string;
  formattingScore?: number | null;
  formattingIssues?: string[];
  formattingRepairable?: boolean;
}

export interface EpubGrabContext {
  /** Restrict the server-side grab to one named source. */
  source?: string;
  /** Attach the grabbed file to this library book. */
  bookId?: number;
  /** Called after `/api/fetch-epub` saves the EPUB to the library. */
  onSaved?: (info: EpubSavedInfo) => void;
}

export interface EpubGrabPanelProps {
  book: EpubGrabBook;
  context?: EpubGrabContext;
  /**
   * Compact in-card presentation (legacy "↓ Grab Book" button). Standalone
   * panels default to the slightly larger "Grab EPUB" label.
   */
  compact?: boolean;
  /** Optional override for the primary grab button label (e.g. "↻ Replace EPUB"). */
  buttonLabel?: string;
  /** Visual weight of the grab button ("accent" solid pill or quieter "outline"). */
  buttonVariant?: "accent" | "outline";
  /** Optional buttons rendered inline beside the grab button in the same row. */
  leadingActions?: ComponentChildren;
  /** Automatically trigger a grab on mount (e.g. when launched from an overflow menu). */
  autoGrab?: boolean;
  /** Optional callback to dismiss the panel (renders a subtle close button). */
  onClose?: () => void;
  /** Link-only sources (Kindle Store, Libby…) rendered beside the grab button. */
  sources?: readonly SourceOption[];
}

interface GrabbedEpub {
  blob: Blob;
  filename: string;
  candidate: string;
  sourceName: string;
  epubTitle: string;
  epubCreator: string;
  details: string;
  saved: boolean;
  savedBookId: string;
  savedFilename: string;
  saveError: string;
  formattingStatus: string;
  formattingScore: number | null;
  formattingIssues: string;
  formattingRepairable: boolean;
  repairedNote: string;
}

interface GrabError {
  text: string;
  link?: {
    href: string;
    filename: string;
    label: string;
  };
}

/** Compact human file size for the grabbed-file metadata line. */
function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "";
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
  return `${bytes} B`;
}

function safeFilename(book: EpubGrabBook): string {
  return (
    `${book.title || "book"}${book.author ? ` - ${book.author}` : ""}.epub`
      .replace(/[\\/:*?"<>|]/g, "")
      .trim() || "book.epub"
  );
}

function decodeHeader(response: Response, name: string): string {
  const value = response.headers.get(name);
  if (!value) return "";
  try {
    return decodeURIComponent(value);
  } catch {
    return value;
  }
}

function errorDetails(err: unknown): { message: string; status: number } {
  if (err instanceof ApiError) {
    return { message: err.message || `Grab failed (${err.status})`, status: err.status };
  }
  if (err instanceof Error && err.message) {
    return { message: err.message, status: 0 };
  }
  return { message: "Something went wrong while grabbing the EPUB.", status: 0 };
}

function buildFetchParams(book: EpubGrabBook, context: EpubGrabContext): FetchEpubParams {
  const bookId = context.bookId ?? book.book_id ?? book.id ?? null;
  const seriesName = book.series_name || "";
  const seriesPosition = book.series_position ?? null;
  const seriesId = book.series_id ?? null;

  return {
    title: book.title || "",
    author: book.author || "",
    isbn: book.isbn || book.isbn13 || "",
    source: context.source,
    save: true,
    book_id: bookId,
    series_name: seriesName || undefined,
    series_position: seriesPosition,
    series_id: seriesId,
    cover_url: book.cover_url || undefined,
    published_year: book.published_year ?? book.year ?? null,
    page_count: book.page_count ?? null,
  };
}

async function fetchGrabbedEpub(
  book: EpubGrabBook,
  context: EpubGrabContext,
  excludedKeys: readonly string[],
): Promise<GrabbedEpub> {
  const response = await apiClient.sources.fetchEpub(
    buildFetchParams(book, context),
    excludedKeys,
  );

  const blob = await response.blob();

  const rawFmtScore = response.headers.get("x-foir-formatting-score");
  const parsedFmtScore =
    rawFmtScore !== null && rawFmtScore !== "" && Number.isFinite(Number(rawFmtScore))
      ? Number(rawFmtScore)
      : null;

  return {
    blob,
    filename:
      filenameFromContentDisposition(response.headers.get("content-disposition")) ||
      safeFilename(book),
    candidate: decodeHeader(response, "x-foir-candidate"),
    sourceName:
      decodeHeader(response, "x-foir-source-name") ||
      response.headers.get("x-foir-source") ||
      "",
    epubTitle: response.headers.get("x-foir-epub-title") || "",
    epubCreator: decodeHeader(response, "x-foir-epub-creator"),
    details: decodeHeader(response, "x-foir-option-details"),
    saved: response.headers.get("x-foir-saved") === "1",
    savedBookId: response.headers.get("x-foir-book-id") || "",
    savedFilename: decodeHeader(response, "x-foir-library-filename"),
    saveError: decodeHeader(response, "x-foir-save-error"),
    formattingStatus: (response.headers.get("x-foir-formatting-status") || "").trim(),
    formattingScore: parsedFmtScore,
    formattingIssues: decodeHeader(response, "x-foir-formatting-issues"),
    formattingRepairable: response.headers.get("x-foir-formatting-repairable") === "1",
    repairedNote: "",
  };
}

export function EpubGrabPanel({
  book,
  context = {},
  compact = false,
  buttonLabel,
  buttonVariant = "accent",
  leadingActions,
  autoGrab = false,
  onClose,
  sources = [],
}: EpubGrabPanelProps) {
  const [grabbed, setGrabbed] = useState<GrabbedEpub | null>(null);
  const [objectUrl, setObjectUrl] = useState<string>("");
  const [tries, setTries] = useState(0);
  const [busy, setBusy] = useState<"grab" | "send" | "repair" | null>(null);
  const [panelVisible, setPanelVisible] = useState(false);
  const [error, setError] = useState<GrabError | null>(null);
  const [sendLabel, setSendLabel] = useState("Send to Kindle →");
  const [downloadFallback, setDownloadFallback] = useState(false);

  const excludedRef = useRef<string[]>([]);
  const objectUrlRef = useRef<string | null>(null);
  const busyRef = useRef(false);
  const mountedRef = useRef(true);
  const didAutoGrabRef = useRef(false);

  const grabLabel = buttonLabel || (compact ? "↓ Grab Book" : "Grab EPUB");
  const bookKey = `${book.book_id ?? book.id ?? ""}:${book.title}:${book.author}`;
  const lastBookKeyRef = useRef(bookKey);

  useEffect(() => {
    if (lastBookKeyRef.current === bookKey) return;
    lastBookKeyRef.current = bookKey;
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
    excludedRef.current = [];
    setGrabbed(null);
    setObjectUrl("");
    setTries(0);
    setPanelVisible(false);
    setError(null);
    setSendLabel("Send to Kindle →");
    setDownloadFallback(false);
  }, [bookKey]);

  useEffect(() => {
    mountedRef.current = true;
    if (autoGrab && !didAutoGrabRef.current) {
      didAutoGrabRef.current = true;
      void grabNext();
    }
    return () => {
      mountedRef.current = false;
      if (objectUrlRef.current) {
        URL.revokeObjectURL(objectUrlRef.current);
        objectUrlRef.current = null;
      }
    };
  }, []);

  const releaseObjectUrl = (): void => {
    if (objectUrlRef.current) {
      URL.revokeObjectURL(objectUrlRef.current);
      objectUrlRef.current = null;
    }
  };

  const grabNext = async (): Promise<void> => {
    if (busyRef.current) return;

    const previous = grabbed;
    if (previous && !previous.candidate) {
      setError({
        text: "This server didn't identify which EPUB it grabbed, so I can't fetch a different one.",
      });
      return;
    }

    const excludeList = [...excludedRef.current];
    if (previous) excludeList.push(previous.candidate);

    busyRef.current = true;
    setBusy("grab");
    setError(null);

    try {
      const next = await fetchGrabbedEpub(book, context, excludeList);

      if (previous) excludedRef.current.push(previous.candidate);

      if (!mountedRef.current) {
        // The reader navigated away while the server was grabbing.
        return;
      }

      releaseObjectUrl();
      const url = URL.createObjectURL(next.blob);
      objectUrlRef.current = url;
      setObjectUrl(url);
      setGrabbed(next);
      setTries((count) => count + 1);
      setSendLabel("Send to Kindle →");
      setDownloadFallback(false);
      setPanelVisible(true);

      if (!next.saved && next.saveError) {
        setError({
          text: `Grabbed, but couldn't save it to your library: ${next.saveError}. You can still download or send it.`,
        });
      } else {
        setError(null);
      }

      if (next.saved && next.savedBookId && context.onSaved) {
        const savedId = Number(next.savedBookId);
        if (Number.isFinite(savedId)) {
          context.onSaved({
            bookId: savedId,
            filename: next.savedFilename || next.filename,
            formattingStatus: next.formattingStatus,
            formattingScore: next.formattingScore,
            formattingIssues: next.formattingIssues
              ? next.formattingIssues.split("; ").filter(Boolean)
              : [],
            formattingRepairable: next.formattingRepairable,
          });
        }
      }
    } catch (err) {
      if (!mountedRef.current) return;
      const { message, status } = errorDetails(err);

      if (previous) {
        setError({
          text:
            status === 404 || status === 422
              ? "No other EPUB found — that's the last one. This one is still grabbed above."
              : `Couldn't grab another (${message}) — keeping the last one grabbed.`,
        });
      } else {
        setPanelVisible(true);
        setError({ text: message });
      }
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(null);
    }
  };

  const sendCurrent = async (): Promise<void> => {
    if (busyRef.current || !grabbed) return;

    busyRef.current = true;
    setBusy("send");
    setSendLabel("Sending…");
    setError(null);

    try {
      const filename = grabbed.filename || "book.epub";
      const file =
        typeof File !== "undefined"
          ? new File([grabbed.blob], filename, { type: "application/epub+zip" })
          : grabbed.blob;

      const result = await apiClient.kindle.sendUpload(
        file,
        grabbed.epubTitle || book.title || filename,
        grabbed.epubCreator || book.author || "",
      );

      if (!mountedRef.current) return;
      showToast(result.message || "Sent to Kindle!");
      setSendLabel("✓ Sent to Kindle");
      setDownloadFallback(false);
    } catch (err) {
      if (!mountedRef.current) return;
      const { message } = errorDetails(err);
      setSendLabel("Retry Send to Kindle →");
      setDownloadFallback(true);
      setError({
        text: `Couldn't send to Kindle: ${message} — `,
        link:
          objectUrl && grabbed.filename
            ? {
                href: objectUrl,
                filename: grabbed.filename,
                label: "download it on this device instead ↓",
              }
            : undefined,
      });
      showToast("Kindle send failed — you can download the EPUB instead.", true);
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(null);
    }
  };

  const repairCurrent = async (): Promise<void> => {
    if (busyRef.current || !grabbed || !grabbed.saved || !grabbed.savedBookId) return;
    const bookIdNum = Number(grabbed.savedBookId);
    if (!Number.isFinite(bookIdNum) || bookIdNum <= 0) return;

    busyRef.current = true;
    setBusy("repair");
    setError(null);

    try {
      const res = await apiClient.books.repairEpub(bookIdNum);
      if (!mountedRef.current) return;

      if (!res.repaired) {
        showToast(res.reason || "No formatting repairs could be applied.");
        return;
      }

      const freshResp = await apiClient.books.downloadEpub(bookIdNum);
      const freshBlob = await freshResp.blob();
      if (!mountedRef.current) return;

      releaseObjectUrl();
      const url = URL.createObjectURL(freshBlob);
      objectUrlRef.current = url;
      setObjectUrl(url);

      const fixBits: string[] = [];
      if (res.merged_paragraphs > 0) {
        fixBits.push(
          `rejoined ${res.merged_paragraphs.toLocaleString()} broken paragraph${res.merged_paragraphs === 1 ? "" : "s"}`,
        );
      }
      if (res.removed_page_numbers > 0) {
        fixBits.push(`removed ${res.removed_page_numbers.toLocaleString()} stray page numbers`);
      }
      if (res.collapsed_double_spaces > 0) {
        fixBits.push("cleaned PDF spacing");
      }
      const note = fixBits.length ? `Formatting cleaned up (${fixBits.join(", ")}).` : "Formatting cleaned up.";
      const after = res.after;

      setGrabbed((cur) =>
        cur
          ? {
              ...cur,
              blob: freshBlob,
              formattingStatus: after?.status || "ok",
              formattingScore: after?.score ?? 100,
              formattingIssues: (after?.issues || []).join("; "),
              formattingRepairable: Boolean(after?.repairable),
              repairedNote: note,
            }
          : cur,
      );

      if (context.onSaved) {
        context.onSaved({
          bookId: bookIdNum,
          filename: grabbed.savedFilename || grabbed.filename,
          formattingStatus: after?.status || "ok",
          formattingScore: after?.score ?? 100,
          formattingIssues: after?.issues || [],
          formattingRepairable: Boolean(after?.repairable),
        });
      }
      showToast(note);
    } catch (err) {
      if (!mountedRef.current) return;
      const { message } = errorDetails(err);
      setError({ text: `Couldn't repair formatting: ${message}` });
      showToast("Couldn't repair EPUB formatting.", true);
    } finally {
      busyRef.current = false;
      if (mountedRef.current) setBusy(null);
    }
  };

  const heading = grabbed
    ? [grabbed.epubTitle, grabbed.epubCreator].filter(Boolean).join(" — ")
    : "";
  const statusLabel = grabbed?.saved
    ? "✓ Saved to your library"
    : "✓ EPUB ready";
  const sizeLabel = grabbed ? formatFileSize(grabbed.blob.size) : "";
  const metaBits = grabbed
    ? [
        sizeLabel ? `${sizeLabel} EPUB` : "EPUB",
        tries > 1 ? `grab #${tries}` : "",
      ].filter(Boolean)
    : [];

  const downloadClass = downloadFallback
    ? "btn btn-secondary btn-sm epub-download-btn epub-download-fallback"
    : "btn btn-secondary btn-sm epub-download-btn";

  const grabButtonClass =
    buttonVariant === "outline"
      ? "btn btn-secondary btn-sm grab-epub-btn epub-grab-outline"
      : "btn btn-accent btn-sm grab-epub-btn";

  return (
    <div class="epub-grab">
      <div class="source-actions">
        {leadingActions}
        {grabbed ? null : (
          <button
            type="button"
            class={grabButtonClass}
            disabled={busy !== null}
            aria-busy={busy !== null ? "true" : "false"}
            onClick={() => {
              void grabNext();
            }}
          >
            {busy === "grab" ? "Grabbing…" : grabLabel}
          </button>
        )}
        {!grabbed && onClose ? (
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            disabled={busy !== null}
            onClick={onClose}
          >
            Cancel
          </button>
        ) : null}
        {sources.map((source) => (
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

      <div class={panelVisible ? "epub-grab-panel" : "epub-grab-panel hidden"}>
        <p
          class={grabbed ? "epub-grabbed-mark" : "epub-grabbed-mark hidden"}
          title={heading || undefined}
        >
          {grabbed ? (
            <>
              <strong>{statusLabel}</strong>
              {metaBits.length > 0 ? (
                <span class="muted">
                  {" · "}
                  {metaBits.join(" · ")}
                </span>
              ) : null}
            </>
          ) : null}
        </p>

        {grabbed &&
        (grabbed.formattingStatus === "warning" || grabbed.formattingStatus === "poor") ? (
          <div
            class={
              grabbed.formattingStatus === "poor"
                ? "epub-format-alert is-poor"
                : "epub-format-alert is-warning"
            }
          >
            <div class="epub-format-alert-head">
              <strong>
                {grabbed.formattingStatus === "poor"
                  ? "⚠ Formatting issues detected"
                  : "⚠ Minor formatting issues"}
              </strong>
              {grabbed.formattingScore !== null ? (
                <span class="epub-format-score">{grabbed.formattingScore}/100</span>
              ) : null}
            </div>
            {grabbed.formattingIssues ? (
              <p class="epub-format-alert-text">{grabbed.formattingIssues}</p>
            ) : null}
          </div>
        ) : null}

        {grabbed && grabbed.repairedNote ? (
          <p class="epub-format-repaired-note">✓ {grabbed.repairedNote}</p>
        ) : null}

        <div class={grabbed ? "epub-grab-actions" : "epub-grab-actions hidden"}>
          <button
            type="button"
            class="btn btn-primary btn-sm epub-send-btn"
            disabled={busy !== null || !grabbed}
            onClick={() => {
              void sendCurrent();
            }}
          >
            {sendLabel}
          </button>
          <a
            class={downloadClass}
            href={grabbed ? objectUrl : "#"}
            download={grabbed ? grabbed.filename : undefined}
            onClick={(event) => {
              if (!grabbed) event.preventDefault();
            }}
          >
            Download ↓
          </a>
          {grabbed &&
          grabbed.saved &&
          grabbed.savedBookId &&
          grabbed.formattingRepairable &&
          (grabbed.formattingStatus === "warning" || grabbed.formattingStatus === "poor") ? (
            <button
              type="button"
              class="btn btn-secondary btn-sm epub-repair-btn"
              disabled={busy !== null}
              onClick={() => {
                void repairCurrent();
              }}
            >
              {busy === "repair" ? "Cleaning up…" : "✦ Fix formatting"}
            </button>
          ) : null}
          <button
            type="button"
            class="btn btn-ghost btn-sm epub-try-another-btn"
            disabled={busy !== null}
            onClick={() => {
              void grabNext();
            }}
          >
            {busy === "grab" ? "Grabbing…" : "↻ Try another"}
          </button>
          {onClose ? (
            <button
              type="button"
              class="btn btn-ghost btn-sm"
              disabled={busy !== null}
              onClick={onClose}
            >
              Done
            </button>
          ) : null}
        </div>

        <p class={error ? "epub-grab-error" : "epub-grab-error hidden"}>
          {error ? (
            <>
              {error.text}
              {error.link ? (
                <a href={error.link.href} download={error.link.filename}>
                  {error.link.label}
                </a>
              ) : null}
            </>
          ) : null}
        </p>
      </div>
    </div>
  );
}

export default EpubGrabPanel;
