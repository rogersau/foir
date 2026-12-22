/**
 * Offline-capable in-browser EPUB reader modal inside the FOIR PWA.
 *
 * - Fetches sanitized chapter packages from `/api/books/{id}/reader/package`
 *   and mirrors them into IndexedDB so books remain readable completely offline.
 * - Persists reading position (chapter, paragraph anchor, scroll ratio, overall %)
 *   and reader preferences locally + to the backend (queued while offline).
 * - Captures quotes/highlights with optional margin notes and Reading DNA vibe
 *   tags, rendering highlights inline and feeding straight back into Reading DNA.
 */

import { Fragment } from "preact";
import { useCallback, useEffect, useMemo, useRef, useState } from "preact/hooks";

import apiClient from "../../api/client";
import type {
  Book,
  HighlightColor,
  ReaderHighlight,
  ReaderPackage,
  ReaderTheme,
  ReadingProgressUpdate,
} from "../../api/types";
import {
  enqueueSyncAction,
  getOfflinePackage,
  patchOfflinePackage,
  saveOfflinePackage,
} from "../../lib/offlineReaderDb";
import {
  openBookDetail,
  refreshHeaderStats,
  showToast,
} from "../../state/app";
import {
  closeEpubReader,
  epubReaderState,
  offlineCachedBookIds,
  pendingReaderSyncCount,
  refreshOfflineReaderInventory,
  removeBookFromOffline,
  syncPendingReaderActions,
} from "../../state/reader";
import { loadShelves, updateBookInState } from "../../state/shelves";

const HIGHLIGHT_COLORS: ReadonlyArray<{
  value: HighlightColor;
  label: string;
}> = [
  { value: "eucalyptus", label: "Eucalyptus" },
  { value: "amber", label: "Warm Gold" },
  { value: "rose", label: "Dusty Rose" },
  { value: "ink", label: "Ink Slate" },
];

const DNA_HIGHLIGHT_TAGS: readonly string[] = [
  "Witty Banter",
  "Emotional",
  "Atmospheric",
  "Romantic",
  "Slow Burn",
  "Plot Twist",
  "Favorite Line",
];

const READER_PREFS_KEY = "foir-reader-display-prefs";

interface DisplayPrefs {
  theme: ReaderTheme;
  fontSize: number;
  lineHeight: number;
  fontFamily: "serif" | "sans";
  widthMode: "comfortable" | "wide";
}

function loadDisplayPrefs(): DisplayPrefs {
  try {
    const raw = localStorage.getItem(READER_PREFS_KEY);
    if (raw) {
      const parsed = JSON.parse(raw) as Partial<DisplayPrefs>;
      return {
        theme:
          parsed.theme === "paper" ||
          parsed.theme === "sepia" ||
          parsed.theme === "night"
            ? parsed.theme
            : "paper",
        fontSize: Math.max(14, Math.min(26, Number(parsed.fontSize) || 18)),
        lineHeight: Math.max(1.4, Math.min(2.1, Number(parsed.lineHeight) || 1.72)),
        fontFamily: parsed.fontFamily === "sans" ? "sans" : "serif",
        widthMode: parsed.widthMode === "wide" ? "wide" : "comfortable",
      };
    }
  } catch {
    // ignore storage errors
  }
  const docDark =
    typeof document !== "undefined" &&
    document.documentElement.getAttribute("data-theme") === "dark";
  return {
    theme: docDark ? "night" : "paper",
    fontSize: 18,
    lineHeight: 1.72,
    fontFamily: "serif",
    widthMode: "comfortable",
  };
}

function saveDisplayPrefs(prefs: DisplayPrefs): void {
  try {
    localStorage.setItem(READER_PREFS_KEY, JSON.stringify(prefs));
  } catch {
    // ignore
  }
}

/** Compute overall book percentage from chapter bounds and local scroll ratio. */
export function computeBookPercent(
  startPct: number,
  endPct: number,
  scrollRatio: number,
): number {
  const ratio = Math.max(0, Math.min(1, scrollRatio));
  const span = Math.max(0, endPct - startPct);
  const raw = startPct + span * ratio;
  return Math.max(0, Math.min(100, Math.round(raw * 10) / 10));
}

/** Escape regex metacharacters for safe inline highlight matching. */
function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Decorate sanitized chapter HTML with `<mark>` elements for saved highlights
 * belonging to the active chapter (operates strictly on text outside HTML tags).
 */
export function applyHighlightsToChapterHtml(
  html: string,
  highlights: readonly ReaderHighlight[],
): string {
  if (!html || !highlights.length) return html;
  let result = html;
  for (const h of highlights) {
    const cleanQuote = (h.quote || "").trim();
    if (cleanQuote.length < 4) continue;
    // Match up to the first 120 chars cleanly inside text nodes
    const needle = cleanQuote.slice(0, 120);
    const pattern = new RegExp(`(?![^<]*>)(${escapeRegExp(needle)})`, "i");
    if (pattern.test(result)) {
      const color =
        h.color === "amber" || h.color === "rose" || h.color === "ink"
          ? h.color
          : "eucalyptus";
      result = result.replace(
        pattern,
        `<mark class="foir-hl foir-hl-${color}" data-highlight-id="${h.id}">$1</mark>`,
      );
    }
  }
  return result;
}

export function EpubReaderModal() {
  const state = epubReaderState.value;
  if (!state.open || !state.book) return null;
  return (
    <EpubReaderDialog
      key={state.book.id}
      book={state.book}
      initialChapter={state.initialChapter}
    />
  );
}

export default EpubReaderModal;

interface EpubReaderDialogProps {
  book: Book;
  initialChapter?: number;
}

function EpubReaderDialog({ book, initialChapter }: EpubReaderDialogProps) {
  const [pkg, setPkg] = useState<ReaderPackage | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [loadError, setLoadError] = useState<string>("");
  const [loadedFromOffline, setLoadedFromOffline] = useState<boolean>(false);
  const [isOnline, setIsOnline] = useState<boolean>(() =>
    typeof navigator === "undefined" ? true : navigator.onLine !== false,
  );

  const [chapterIndex, setChapterIndex] = useState<number>(initialChapter ?? 0);
  const [scrollRatio, setScrollRatio] = useState<number>(0);
  const [bookPercent, setBookPercent] = useState<number>(book.progress_pct || 0);
  const [highlights, setHighlights] = useState<ReaderHighlight[]>([]);

  const [display, setDisplay] = useState<DisplayPrefs>(loadDisplayPrefs);
  const [activeDrawer, setActiveDrawer] = useState<
    null | "toc" | "highlights" | "display"
  >(null);

  /* Highlight capture composer state */
  const [captureOpen, setCaptureOpen] = useState<boolean>(false);
  const [captureQuote, setCaptureQuote] = useState<string>("");
  const [captureAnchor, setCaptureAnchor] = useState<string>("");
  const [captureNote, setCaptureNote] = useState<string>("");
  const [captureColor, setCaptureColor] = useState<HighlightColor>("eucalyptus");
  const [captureTags, setCaptureTags] = useState<string[]>([]);
  const [savingHighlight, setSavingHighlight] = useState<boolean>(false);
  const [savingOffline, setSavingOffline] = useState<boolean>(false);
  const [finishingBook, setFinishingBook] = useState<boolean>(false);

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const proseRef = useRef<HTMLDivElement | null>(null);
  const progressTimerRef = useRef<number | null>(null);
  const sessionStartRef = useRef<number>(Date.now());
  const pendingRestoreRatioRef = useRef<number | null>(null);
  const pendingRestoreAnchorRef = useRef<string>("");

  const isCachedOffline = offlineCachedBookIds.value.has(book.id);
  const queuedSyncCount = pendingReaderSyncCount.value;

  /* Lock background body scroll while fullscreen reader is open. */
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = prev;
    };
  }, []);

  /* Track online/offline status live. */
  useEffect(() => {
    const handleOnline = () => {
      setIsOnline(true);
      void syncPendingReaderActions({ quiet: false });
    };
    const handleOffline = () => setIsOnline(false);
    window.addEventListener("online", handleOnline);
    window.addEventListener("offline", handleOffline);
    return () => {
      window.removeEventListener("online", handleOnline);
      window.removeEventListener("offline", handleOffline);
    };
  }, []);

  /* Load reader package: online first (and auto-cache to IndexedDB), fallback to IndexedDB offline. */
  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setLoadError("");

    const load = async () => {
      try {
        const fetched = await apiClient.reader.getPackage(book.id);
        if (cancelled) return;
        await saveOfflinePackage(fetched);
        await refreshOfflineReaderInventory();
        if (cancelled) return;
        setPkg(fetched);
        setLoadedFromOffline(false);
        setHighlights(Array.isArray(fetched.highlights) ? fetched.highlights : []);
        const startIdx =
          initialChapter !== undefined
            ? Math.max(0, Math.min(fetched.chapters.length - 1, initialChapter))
            : Math.max(
                0,
                Math.min(
                  fetched.chapters.length - 1,
                  fetched.progress?.chapter_index ?? 0,
                ),
              );
        setChapterIndex(startIdx);
        const startRatio = fetched.progress?.scroll_ratio ?? 0;
        pendingRestoreRatioRef.current = startRatio;
        pendingRestoreAnchorRef.current = fetched.progress?.anchor || "";
        setScrollRatio(startRatio);
        setBookPercent(
          fetched.progress?.percent ??
            fetched.chapters[startIdx]?.start_pct ??
            book.progress_pct ??
            0,
        );
      } catch (networkErr) {
        const cached = await getOfflinePackage(book.id);
        if (cancelled) return;
        if (cached?.pkg) {
          setPkg(cached.pkg);
          setLoadedFromOffline(true);
          setHighlights(
            Array.isArray(cached.pkg.highlights) ? cached.pkg.highlights : [],
          );
          const startIdx =
            initialChapter !== undefined
              ? Math.max(0, Math.min(cached.pkg.chapters.length - 1, initialChapter))
              : Math.max(
                  0,
                  Math.min(
                    cached.pkg.chapters.length - 1,
                    cached.pkg.progress?.chapter_index ?? 0,
                  ),
                );
          setChapterIndex(startIdx);
          const startRatio = cached.pkg.progress?.scroll_ratio ?? 0;
          pendingRestoreRatioRef.current = startRatio;
          pendingRestoreAnchorRef.current = cached.pkg.progress?.anchor || "";
          setScrollRatio(startRatio);
          setBookPercent(
            cached.pkg.progress?.percent ??
              cached.pkg.chapters[startIdx]?.start_pct ??
              book.progress_pct ??
              0,
          );
        } else {
          setLoadError(
            networkErr instanceof Error
              ? networkErr.message
              : "Could not load this EPUB. Save it offline while connected to read anywhere.",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    };

    void load();
    return () => {
      cancelled = true;
    };
  }, [book.id, book.progress_pct, initialChapter]);

  const currentChapter = pkg?.chapters[chapterIndex] ?? null;

  /* Restore scroll position or paragraph anchor after chapter mounts. */
  useEffect(() => {
    if (!currentChapter) return;
    const container = scrollContainerRef.current;
    if (!container) return;

    const raf = requestAnimationFrame(() => {
      const anchor = pendingRestoreAnchorRef.current;
      const ratio = pendingRestoreRatioRef.current;
      pendingRestoreAnchorRef.current = "";
      pendingRestoreRatioRef.current = null;

      if (anchor && proseRef.current) {
        const pMatch = anchor.match(/p:(\d+)/);
        if (pMatch) {
          const el = proseRef.current.querySelector<HTMLElement>(
            `[data-p="${pMatch[1]}"]`,
          );
          if (el) {
            el.scrollIntoView({ block: "start" });
            return;
          }
        }
      }
      if (ratio !== null && ratio > 0) {
        const maxScroll = Math.max(
          0,
          container.scrollHeight - container.clientHeight,
        );
        container.scrollTop = Math.round(maxScroll * ratio);
      } else {
        container.scrollTop = 0;
      }
    });
    return () => cancelAnimationFrame(raf);
  }, [chapterIndex, currentChapter?.href]);

  /* Persist reading progress to IndexedDB + API (or sync queue if offline). */
  const persistProgress = useCallback(
    async (
      chIdx: number,
      ratio: number,
      pct: number,
      anchor: string,
      flushElapsed = false,
    ) => {
      if (!pkg) return;
      const ch = pkg.chapters[chIdx];
      if (!ch) return;
      const now = Date.now();
      const addSec = flushElapsed
        ? Math.max(0, Math.min(3600, Math.round((now - sessionStartRef.current) / 1000)))
        : 0;
      if (flushElapsed) sessionStartRef.current = now;

      const payload: ReadingProgressUpdate = {
        chapter_index: chIdx,
        chapter_href: ch.href,
        chapter_title: ch.title,
        scroll_ratio: Math.round(ratio * 1000) / 1000,
        percent: pct,
        anchor,
        font_size: display.fontSize,
        theme: display.theme,
        add_reading_seconds: addSec,
      };

      const optimisticProgress = {
        book_id: book.id,
        chapter_index: chIdx,
        chapter_href: ch.href,
        chapter_title: ch.title,
        scroll_ratio: payload.scroll_ratio ?? 0,
        percent: pct,
        anchor,
        font_size: display.fontSize,
        theme: display.theme,
        reading_seconds: (pkg.progress?.reading_seconds ?? 0) + addSec,
        updated_at: new Date().toISOString(),
      };

      await patchOfflinePackage(book.id, (existing) => ({
        ...existing,
        progress: optimisticProgress,
      }));
      updateBookInState({
        ...book,
        progress_pct: Math.round(pct),
        shelf: book.shelf === "to-read" && pct > 0 ? "currently-reading" : book.shelf,
      });

      try {
        await apiClient.reader.saveProgress(book.id, payload);
      } catch {
        await enqueueSyncAction({
          id: `progress-${book.id}-${Date.now()}`,
          kind: "progress",
          book_id: book.id,
          payload,
          created_at: new Date().toISOString(),
        });
        await refreshOfflineReaderInventory();
      }
    },
    [book, display.fontSize, display.theme, pkg],
  );

  /* Detect topmost visible paragraph anchor while scrolling. */
  const findVisibleParagraphAnchor = useCallback((): string => {
    const container = scrollContainerRef.current;
    const prose = proseRef.current;
    if (!container || !prose) return "";
    const topEdge = container.getBoundingClientRect().top + 24;
    const nodes = prose.querySelectorAll<HTMLElement>("[data-p]");
    for (const node of Array.from(nodes)) {
      const rect = node.getBoundingClientRect();
      if (rect.bottom >= topEdge) {
        return `ch:${chapterIndex}:p:${node.dataset.p ?? "0"}`;
      }
    }
    return "";
  }, [chapterIndex]);

  const handleScroll = () => {
    const container = scrollContainerRef.current;
    if (!container || !currentChapter) return;
    const maxScroll = Math.max(1, container.scrollHeight - container.clientHeight);
    const ratio = Math.max(0, Math.min(1, container.scrollTop / maxScroll));
    const pct = computeBookPercent(
      currentChapter.start_pct,
      currentChapter.end_pct,
      ratio,
    );
    setScrollRatio(ratio);
    setBookPercent(pct);

    if (progressTimerRef.current !== null) {
      window.clearTimeout(progressTimerRef.current);
    }
    progressTimerRef.current = window.setTimeout(() => {
      const anchor = findVisibleParagraphAnchor();
      void persistProgress(chapterIndex, ratio, pct, anchor, false);
    }, 650);
  };

  /* Save progress on close/unmount. */
  const handleClose = () => {
    if (progressTimerRef.current !== null) {
      window.clearTimeout(progressTimerRef.current);
      progressTimerRef.current = null;
    }
    const anchor = findVisibleParagraphAnchor();
    void persistProgress(chapterIndex, scrollRatio, bookPercent, anchor, true);
    closeEpubReader();
  };

  /* Navigate to another chapter. */
  const goToChapter = useCallback(
    (nextIndex: number) => {
      if (!pkg) return;
      const clamped = Math.max(0, Math.min(pkg.chapters.length - 1, nextIndex));
      const ch = pkg.chapters[clamped];
      if (!ch) return;
      pendingRestoreRatioRef.current = 0;
      pendingRestoreAnchorRef.current = "";
      setChapterIndex(clamped);
      setScrollRatio(0);
      setBookPercent(ch.start_pct);
      setActiveDrawer(null);
      void persistProgress(clamped, 0, ch.start_pct, `ch:${clamped}:p:0`, true);
    },
    [persistProgress, pkg],
  );

  /* Keyboard shortcuts: Escape closes, Left/Right switch chapters when not typing. */
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      const typing =
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable);
      if (event.key === "Escape") {
        if (captureOpen) {
          setCaptureOpen(false);
        } else if (activeDrawer) {
          setActiveDrawer(null);
        } else {
          handleClose();
        }
        return;
      }
      if (typing || captureOpen) return;
      if (event.key === "ArrowRight") {
        goToChapter(chapterIndex + 1);
      } else if (event.key === "ArrowLeft") {
        goToChapter(chapterIndex - 1);
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [activeDrawer, captureOpen, chapterIndex, goToChapter]);

  /* Capture text selected by the reader in the chapter prose. */
  const handleSelectionCapture = () => {
    if (typeof window === "undefined") return;
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) return;
    const text = sel.toString().replace(/\s+/g, " ").trim();
    if (text.length < 4) return;
    if (proseRef.current && sel.anchorNode && !proseRef.current.contains(sel.anchorNode)) {
      return;
    }
    let anchorEl: HTMLElement | null =
      sel.anchorNode instanceof HTMLElement
        ? sel.anchorNode
        : sel.anchorNode?.parentElement ?? null;
    anchorEl = anchorEl?.closest("[data-p]") ?? null;
    const pIdx = anchorEl?.dataset.p ?? "0";
    setCaptureQuote(text.slice(0, 1500));
    setCaptureAnchor(`ch:${chapterIndex}:p:${pIdx}`);
    setCaptureNote("");
    setCaptureTags([]);
    setCaptureOpen(true);
  };

  /* Handle clicks on internal cross-chapter links inside sanitized chapter HTML. */
  const handleProseClick = (event: MouseEvent) => {
    const target = event.target as HTMLElement | null;
    const link = target?.closest("a[data-chapter-index]") as HTMLAnchorElement | null;
    if (link) {
      event.preventDefault();
      const idx = Number(link.dataset.chapterIndex);
      if (Number.isFinite(idx)) goToChapter(idx);
    }
  };

  const toggleCaptureTag = (tag: string) => {
    setCaptureTags((prev) =>
      prev.includes(tag) ? prev.filter((t) => t !== tag) : [...prev, tag].slice(0, 5),
    );
  };

  const handleSaveHighlight = async (event: Event) => {
    event.preventDefault();
    const quote = captureQuote.replace(/\s+/g, " ").trim();
    if (!quote || savingHighlight || !currentChapter) return;
    setSavingHighlight(true);

    const payload = {
      chapter_index: chapterIndex,
      chapter_title: currentChapter.title,
      quote,
      note: captureNote.trim(),
      color: captureColor,
      mood_tags: captureTags,
      anchor: captureAnchor || findVisibleParagraphAnchor(),
    };

    try {
      const created = await apiClient.reader.createHighlight(book.id, payload);
      setHighlights((prev) => [...prev, created]);
      await patchOfflinePackage(book.id, (existing) => ({
        ...existing,
        highlights: [...existing.highlights, created],
      }));
      void refreshHeaderStats();
      showToast("Quote saved & linked to your Reading DNA!");
    } catch {
      // Offline fallback: store locally + enqueue for sync when back online
      const tempId = -Date.now();
      const now = new Date().toISOString();
      const localHighlight: ReaderHighlight = {
        id: tempId,
        book_id: book.id,
        book_title: book.title,
        book_author: book.author,
        chapter_index: payload.chapter_index,
        chapter_title: payload.chapter_title,
        quote: payload.quote,
        note: payload.note,
        color: payload.color,
        mood_tags: payload.mood_tags,
        anchor: payload.anchor,
        created_at: now,
        updated_at: now,
      };
      setHighlights((prev) => [...prev, localHighlight]);
      await patchOfflinePackage(book.id, (existing) => ({
        ...existing,
        highlights: [...existing.highlights, localHighlight],
      }));
      await enqueueSyncAction({
        id: `hl-create-${book.id}-${Date.now()}`,
        kind: "create_highlight",
        book_id: book.id,
        temp_id: tempId,
        payload,
        created_at: now,
      });
      await refreshOfflineReaderInventory();
      showToast("Saved quote offline — will sync to Reading DNA once online.");
    } finally {
      setSavingHighlight(false);
      setCaptureOpen(false);
      setCaptureQuote("");
      setCaptureNote("");
      setCaptureTags([]);
      window.getSelection()?.removeAllRanges();
    }
  };

  const handleDeleteHighlight = async (item: ReaderHighlight) => {
    setHighlights((prev) => prev.filter((h) => h.id !== item.id));
    await patchOfflinePackage(book.id, (existing) => ({
      ...existing,
      highlights: existing.highlights.filter((h) => h.id !== item.id),
    }));
    if (item.id > 0) {
      try {
        await apiClient.reader.deleteHighlight(book.id, item.id);
        void refreshHeaderStats();
        showToast("Highlight removed.");
      } catch {
        await enqueueSyncAction({
          id: `hl-del-${book.id}-${item.id}-${Date.now()}`,
          kind: "delete_highlight",
          book_id: book.id,
          highlight_id: item.id,
          created_at: new Date().toISOString(),
        });
        await refreshOfflineReaderInventory();
        showToast("Removed offline — deletion queued.");
      }
    }
  };

  const updateDisplay = (patch: Partial<DisplayPrefs>) => {
    setDisplay((prev) => {
      const next = { ...prev, ...patch };
      saveDisplayPrefs(next);
      return next;
    });
  };

  const handleToggleOfflineCache = async () => {
    if (savingOffline) return;
    setSavingOffline(true);
    try {
      if (isCachedOffline) {
        await removeBookFromOffline(book.id, book.title);
      } else if (pkg) {
        await saveOfflinePackage({ ...pkg, highlights });
        await refreshOfflineReaderInventory();
        showToast(`"${book.title}" ready for offline reading.`);
      }
    } finally {
      setSavingOffline(false);
    }
  };

  const handleMarkBookFinished = async () => {
    if (finishingBook) return;
    setFinishingBook(true);
    try {
      await persistProgress(chapterIndex, 1.0, 100, "", true);
      const updated = await apiClient.books.update(book.id, {
        shelf: "read",
        progress_pct: 100,
        date_read: book.date_read || new Date().toISOString().slice(0, 10),
      });
      updateBookInState(updated);
      void refreshHeaderStats();
      void loadShelves();
      closeEpubReader();
      openBookDetail(updated, { justFinished: true });
    } catch {
      showToast("Marked 100% locally — connect online to save to Read shelf.", true);
    } finally {
      setFinishingBook(false);
    }
  };

  const chapterHighlights = useMemo(
    () => highlights.filter((h) => h.chapter_index === chapterIndex),
    [highlights, chapterIndex],
  );

  const renderedChapterHtml = useMemo(
    () =>
      currentChapter
        ? applyHighlightsToChapterHtml(currentChapter.html, chapterHighlights)
        : "",
    [currentChapter, chapterHighlights],
  );

  const totalChapters = pkg?.chapters.length ?? 0;
  const isFirstChapter = chapterIndex <= 0;
  const isLastChapter = totalChapters > 0 && chapterIndex >= totalChapters - 1;

  return (
    <div
      id="epub-reader-overlay"
      class={`foir-reader-overlay theme-${display.theme}`}
      role="dialog"
      aria-modal="true"
      aria-label={`Reading ${book.title}`}
    >
      {/* Top E-Ink reading toolbar */}
      <header class="foir-reader-topbar">
        <div class="foir-reader-topbar-left">
          <button
            type="button"
            class="foir-reader-btn"
            id="reader-close-btn"
            onClick={handleClose}
          >
            ← Library
          </button>
          <div class="foir-reader-title-wrap">
            <div class="foir-reader-book-title">{book.title}</div>
            <div class="foir-reader-chapter-subtitle">
              {currentChapter ? currentChapter.title : book.author}
            </div>
          </div>
        </div>

        <div class="foir-reader-topbar-right">
          <span
            class={`foir-reader-status-pill${!isOnline || loadedFromOffline ? " is-offline" : isCachedOffline ? " is-cached" : ""}`}
            title={
              !isOnline
                ? "Reading offline from device storage"
                : isCachedOffline
                  ? "Stored in IndexedDB for instant offline reading"
                  : "Online stream"
            }
          >
            {!isOnline || loadedFromOffline
              ? "● Offline Mode"
              : isCachedOffline
                ? "✓ Offline Ready"
                : "Online"}
            {queuedSyncCount > 0 ? ` · ${queuedSyncCount} queued` : ""}
          </span>

          <button
            type="button"
            class="foir-reader-btn"
            id="reader-capture-quote-btn"
            title="Capture a quote & feed it into Reading DNA"
            onClick={() => {
              const sel = window.getSelection()?.toString().replace(/\s+/g, " ").trim();
              setCaptureQuote(sel || "");
              setCaptureAnchor(findVisibleParagraphAnchor());
              setCaptureOpen((v) => !v);
            }}
          >
            ❝ Quote
          </button>

          <button
            type="button"
            class={`foir-reader-btn${activeDrawer === "highlights" ? " is-active" : ""}`}
            id="reader-highlights-btn"
            onClick={() =>
              setActiveDrawer((d) => (d === "highlights" ? null : "highlights"))
            }
          >
            Highlights ({highlights.length})
          </button>

          <button
            type="button"
            class={`foir-reader-btn${activeDrawer === "toc" ? " is-active" : ""}`}
            id="reader-toc-btn"
            onClick={() => setActiveDrawer((d) => (d === "toc" ? null : "toc"))}
          >
            Contents
          </button>

          <button
            type="button"
            class={`foir-reader-btn${activeDrawer === "display" ? " is-active" : ""}`}
            id="reader-display-btn"
            aria-label="Typography and display settings"
            onClick={() =>
              setActiveDrawer((d) => (d === "display" ? null : "display"))
            }
          >
            Aa
          </button>
        </div>
      </header>

      {/* Progress hairline */}
      <div class="foir-reader-progress-track" aria-hidden="true">
        <div
          class="foir-reader-progress-fill"
          style={{ width: `${Math.max(1, Math.min(100, bookPercent))}%` }}
        />
      </div>

      {/* Main reader workspace + optional side drawers */}
      <div class="foir-reader-body">
        <div
          ref={scrollContainerRef}
          class={`foir-reader-scroll width-${display.widthMode}`}
          onScroll={handleScroll}
        >
          {loading ? (
            <div class="foir-reader-state-box">
              <div class="eyebrow">Opening Edition</div>
              <h3>Typesetting "{book.title}"…</h3>
              <p class="muted small">
                Preparing sanitized chapters and saving an offline reading copy.
              </p>
            </div>
          ) : loadError ? (
            <div class="foir-reader-state-box">
              <div class="eyebrow">Reader Unavailable</div>
              <h3>Couldn't open this EPUB</h3>
              <p class="muted small">{loadError}</p>
              <button
                type="button"
                class="btn btn-primary btn-sm"
                onClick={handleClose}
              >
                Return to Library
              </button>
            </div>
          ) : currentChapter ? (
            <article
              class={`foir-reader-page font-${display.fontFamily}`}
              style={{
                fontSize: `${display.fontSize}px`,
                lineHeight: String(display.lineHeight),
              }}
            >
              <div class="foir-reader-chapter-meta">
                <span>
                  Chapter {chapterIndex + 1} of {totalChapters}
                </span>
                <span>·</span>
                <span>~{currentChapter.est_minutes} min read</span>
                <span>·</span>
                <span>{Math.round(bookPercent)}% through book</span>
              </div>

              <div
                ref={proseRef}
                id="reader-chapter-prose"
                class="foir-reader-prose"
                onMouseUp={handleSelectionCapture}
                onTouchEnd={handleSelectionCapture}
                onClick={(event) => handleProseClick(event as unknown as MouseEvent)}
                dangerouslySetInnerHTML={{ __html: renderedChapterHtml }}
              />

              <nav class="foir-reader-chapter-nav" aria-label="Chapter navigation">
                <button
                  type="button"
                  class="btn btn-secondary"
                  id="reader-prev-chapter-btn"
                  disabled={isFirstChapter}
                  onClick={() => goToChapter(chapterIndex - 1)}
                >
                  ← Previous Chapter
                </button>

                {isLastChapter ? (
                  <button
                    type="button"
                    class="btn btn-primary"
                    id="reader-finish-book-btn"
                    disabled={finishingBook}
                    onClick={() => void handleMarkBookFinished()}
                  >
                    {finishingBook ? "Finishing…" : "✓ Finish & Rate Book"}
                  </button>
                ) : (
                  <button
                    type="button"
                    class="btn btn-primary"
                    id="reader-next-chapter-btn"
                    onClick={() => goToChapter(chapterIndex + 1)}
                  >
                    Next Chapter →
                  </button>
                )}
              </nav>
            </article>
          ) : null}
        </div>

        {/* Side Drawer: TOC / Highlights / Typography & Offline */}
        {activeDrawer ? (
          <aside class="foir-reader-drawer" aria-label="Reader panel">
            <div class="foir-reader-drawer-head">
              <strong>
                {activeDrawer === "toc"
                  ? "Table of Contents"
                  : activeDrawer === "highlights"
                    ? `Highlights & Notes (${highlights.length})`
                    : "Reading Room & Offline"}
              </strong>
              <button
                type="button"
                class="foir-reader-btn"
                onClick={() => setActiveDrawer(null)}
              >
                ✕
              </button>
            </div>

            {activeDrawer === "toc" && pkg ? (
              <div class="foir-reader-drawer-content">
                <div class="small muted" style={{ marginBottom: "0.75rem" }}>
                  {pkg.total_words.toLocaleString()} words · ~
                  {pkg.est_total_minutes} min total
                </div>
                <ol class="foir-reader-toc-list">
                  {pkg.toc.map((item) => (
                    <li key={item.index}>
                      <button
                        type="button"
                        class={
                          item.index === chapterIndex
                            ? "foir-reader-toc-item active"
                            : "foir-reader-toc-item"
                        }
                        onClick={() => goToChapter(item.index)}
                      >
                        <span class="foir-reader-toc-title">{item.title}</span>
                        <span class="foir-reader-toc-meta">
                          {Math.round(item.start_pct)}% · {item.est_minutes}m
                        </span>
                      </button>
                    </li>
                  ))}
                </ol>
              </div>
            ) : null}

            {activeDrawer === "highlights" ? (
              <div class="foir-reader-drawer-content">
                <p class="small muted" style={{ marginTop: 0 }}>
                  Select any passage while reading (or tap <strong>❝ Quote</strong>)
                  to capture highlights. Saved quotes feed directly into your Reading DNA.
                </p>
                {highlights.length === 0 ? (
                  <p class="small muted">No highlights in this book yet.</p>
                ) : (
                  <div class="foir-reader-hl-list">
                    {highlights.map((item) => (
                      <div
                        key={item.id}
                        class={`foir-reader-hl-card hl-border-${item.color || "eucalyptus"}`}
                      >
                        <blockquote class="foir-reader-hl-quote">
                          “{item.quote}”
                        </blockquote>
                        {item.note ? (
                          <p class="foir-reader-hl-note">{item.note}</p>
                        ) : null}
                        {item.mood_tags?.length ? (
                          <div class="foir-reader-hl-tags">
                            {item.mood_tags.map((tag) => (
                              <span key={tag} class="foir-reader-hl-tag">
                                {tag}
                              </span>
                            ))}
                          </div>
                        ) : null}
                        <div class="foir-reader-hl-foot">
                          <button
                            type="button"
                            class="link-btn small"
                            onClick={() => {
                              pendingRestoreAnchorRef.current = item.anchor || "";
                              goToChapter(item.chapter_index);
                            }}
                          >
                            {item.chapter_title || `Chapter ${item.chapter_index + 1}`}
                          </button>
                          <button
                            type="button"
                            class="link-btn small"
                            onClick={() => void handleDeleteHighlight(item)}
                          >
                            Delete
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ) : null}

            {activeDrawer === "display" ? (
              <div class="foir-reader-drawer-content stack">
                <div>
                  <div class="field-label" style={{ marginBottom: "0.4rem" }}>
                    Paper Surface
                  </div>
                  <div class="foir-reader-seg-row">
                    {(["paper", "sepia", "night"] as const).map((t) => (
                      <button
                        key={t}
                        type="button"
                        class={
                          display.theme === t
                            ? "foir-reader-seg active"
                            : "foir-reader-seg"
                        }
                        onClick={() => updateDisplay({ theme: t })}
                      >
                        {t === "paper" ? "Paper" : t === "sepia" ? "Sepia" : "Night"}
                      </button>
                    ))}
                  </div>
                </div>

                <div>
                  <div class="field-label" style={{ marginBottom: "0.4rem" }}>
                    Text Size ({display.fontSize}px)
                  </div>
                  <div class="foir-reader-seg-row">
                    <button
                      type="button"
                      class="foir-reader-seg"
                      onClick={() =>
                        updateDisplay({ fontSize: Math.max(14, display.fontSize - 1) })
                      }
                    >
                      A−
                    </button>
                    <button
                      type="button"
                      class="foir-reader-seg"
                      onClick={() => updateDisplay({ fontSize: 18 })}
                    >
                      Reset
                    </button>
                    <button
                      type="button"
                      class="foir-reader-seg"
                      onClick={() =>
                        updateDisplay({ fontSize: Math.min(26, display.fontSize + 1) })
                      }
                    >
                      A+
                    </button>
                  </div>
                </div>

                <div>
                  <div class="field-label" style={{ marginBottom: "0.4rem" }}>
                    Typeface &amp; Measure
                  </div>
                  <div class="foir-reader-seg-row">
                    <button
                      type="button"
                      class={
                        display.fontFamily === "serif"
                          ? "foir-reader-seg active"
                          : "foir-reader-seg"
                      }
                      onClick={() => updateDisplay({ fontFamily: "serif" })}
                    >
                      Book Serif
                    </button>
                    <button
                      type="button"
                      class={
                        display.fontFamily === "sans"
                          ? "foir-reader-seg active"
                          : "foir-reader-seg"
                      }
                      onClick={() => updateDisplay({ fontFamily: "sans" })}
                    >
                      Clean Sans
                    </button>
                  </div>
                  <div class="foir-reader-seg-row" style={{ marginTop: "0.4rem" }}>
                    <button
                      type="button"
                      class={
                        display.widthMode === "comfortable"
                          ? "foir-reader-seg active"
                          : "foir-reader-seg"
                      }
                      onClick={() => updateDisplay({ widthMode: "comfortable" })}
                    >
                      Book Column
                    </button>
                    <button
                      type="button"
                      class={
                        display.widthMode === "wide"
                          ? "foir-reader-seg active"
                          : "foir-reader-seg"
                      }
                      onClick={() => updateDisplay({ widthMode: "wide" })}
                    >
                      Wide Page
                    </button>
                  </div>
                </div>

                <hr />

                <div class="stack" style={{ gap: "0.45rem" }}>
                  <div class="field-label">Offline PWA Storage</div>
                  <p class="small muted" style={{ margin: 0 }}>
                    {isCachedOffline
                      ? "This book's chapters and highlights are saved in IndexedDB for offline airplane reading."
                      : "Save a copy locally so you can keep reading without Wi-Fi."}
                  </p>
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    disabled={savingOffline || !pkg}
                    onClick={() => void handleToggleOfflineCache()}
                  >
                    {savingOffline
                      ? "Updating…"
                      : isCachedOffline
                        ? "Remove Offline Copy"
                        : "↓ Save for Offline Reading"}
                  </button>
                  {queuedSyncCount > 0 ? (
                    <button
                      type="button"
                      class="btn btn-primary btn-sm"
                      onClick={() => void syncPendingReaderActions({ quiet: false })}
                    >
                      ↻ Sync {queuedSyncCount} Offline Update
                      {queuedSyncCount === 1 ? "" : "s"}
                    </button>
                  ) : null}
                </div>
              </div>
            ) : null}
          </aside>
        ) : null}
      </div>

      {/* Quote & Highlight Capture Composer Sheet */}
      {captureOpen ? (
        <div class="foir-reader-capture-bar" role="region" aria-label="Save highlight">
          <form class="foir-reader-capture-form" onSubmit={(e) => void handleSaveHighlight(e)}>
            <div class="row-between">
              <span class="eyebrow" style={{ marginBottom: 0 }}>
                Capture Quote · Feeds Reading DNA
              </span>
              <button
                type="button"
                class="link-btn small"
                onClick={() => setCaptureOpen(false)}
              >
                Cancel
              </button>
            </div>

            <textarea
              id="reader-capture-quote-input"
              rows={2}
              required
              placeholder="Paste or edit the passage you loved…"
              value={captureQuote}
              onInput={(event) => setCaptureQuote(event.currentTarget.value)}
            />

            <input
              type="text"
              id="reader-capture-note-input"
              placeholder="Optional margin note (why this line hit you)…"
              value={captureNote}
              onInput={(event) => setCaptureNote(event.currentTarget.value)}
            />

            <div class="foir-reader-capture-meta">
              <div class="foir-reader-color-row" role="radiogroup" aria-label="Highlight color">
                {HIGHLIGHT_COLORS.map((c) => (
                  <button
                    key={c.value}
                    type="button"
                    class={`foir-color-dot dot-${c.value}${captureColor === c.value ? " active" : ""}`}
                    title={c.label}
                    aria-label={c.label}
                    aria-checked={captureColor === c.value ? "true" : "false"}
                    onClick={() => setCaptureColor(c.value)}
                  />
                ))}
              </div>

              <div class="foir-reader-tag-row">
                {DNA_HIGHLIGHT_TAGS.map((tag) => {
                  const selected = captureTags.includes(tag);
                  return (
                    <button
                      key={tag}
                      type="button"
                      class={selected ? "mini-pill active" : "mini-pill"}
                      onClick={() => toggleCaptureTag(tag)}
                    >
                      {tag}
                    </button>
                  );
                })}
              </div>

              <button
                type="submit"
                id="reader-save-highlight-btn"
                class="btn btn-primary btn-sm"
                disabled={savingHighlight || !captureQuote.trim()}
              >
                {savingHighlight ? "Saving…" : "✦ Save to Reading DNA"}
              </button>
            </div>
          </form>
        </div>
      ) : null}

      {/* Quiet E-Ink Footer */}
      <footer class="foir-reader-footer">
        <span>
          {currentChapter
            ? `${chapterIndex + 1} / ${totalChapters} · ${currentChapter.title}`
            : book.title}
        </span>
        <span>
          {Math.round(bookPercent)}% read
          {highlights.length > 0 ? ` · ${highlights.length} saved quote${highlights.length === 1 ? "" : "s"}` : ""}
        </span>
      </footer>
    </div>
  );
}
