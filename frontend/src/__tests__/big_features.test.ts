import { beforeEach, describe, expect, it, vi } from "vitest";

import type {
  FormattingTrendPoint,
  ReaderHighlight,
  ReaderPackage,
  ReadingProgress,
} from "../api/types";
import { buildTrendChartGeometry } from "../admin/LibraryHealthPanel";
import { isNoteSpoilerHidden } from "../components/BuddyReadsPanel";
import {
  applyHighlightsToChapterHtml,
  computeBookPercent,
} from "../components/modals/EpubReaderModal";
import { formatRouteHash, parseRouteFromHash } from "../lib/format";
import {
  _resetOfflineReaderMemoryStore,
  enqueueSyncAction,
  flushReaderSyncQueue,
  getOfflinePackage,
  listOfflinePackageBookIds,
  listSyncActions,
  patchOfflinePackage,
  removeOfflinePackage,
  saveOfflinePackage,
} from "../lib/offlineReaderDb";

function makePackage(bookId = 42): ReaderPackage {
  return {
    book_id: bookId,
    title: "Synthetic Lanterns",
    author: "Test Author",
    cover_url: "",
    language: "en",
    epub_filename: "synthetic.epub",
    epub_saved_at: "2026-12-22T00:00:00Z",
    total_words: 1200,
    total_chapters: 2,
    est_total_minutes: 5,
    toc: [
      { index: 0, href: "ch1.xhtml", title: "Chapter 1", word_count: 600, est_minutes: 3, start_pct: 0 },
      { index: 1, href: "ch2.xhtml", title: "Chapter 2", word_count: 600, est_minutes: 2, start_pct: 50 },
    ],
    chapters: [
      {
        index: 0,
        href: "ch1.xhtml",
        title: "Chapter 1",
        html: '<p data-p="0">She whispered across the lantern glow.</p>',
        word_count: 600,
        paragraph_count: 1,
        est_minutes: 3,
        start_pct: 0,
        end_pct: 50,
      },
      {
        index: 1,
        href: "ch2.xhtml",
        title: "Chapter 2",
        html: '<p data-p="0">Rain tapped on the harbor window.</p>',
        word_count: 600,
        paragraph_count: 1,
        est_minutes: 2,
        start_pct: 50,
        end_pct: 100,
      },
    ],
    progress: null,
    highlights: [],
  };
}

describe("Offline EPUB Reader storage & sync queue", () => {
  beforeEach(() => {
    _resetOfflineReaderMemoryStore();
  });

  it("saves, patches, lists, and deletes offline reader packages", async () => {
    const pkg = makePackage(7);
    await saveOfflinePackage(pkg);
    expect(await listOfflinePackageBookIds()).toEqual([7]);

    const loaded = await getOfflinePackage(7);
    expect(loaded?.pkg.title).toBe("Synthetic Lanterns");

    await patchOfflinePackage(7, (prev) => ({
      ...prev,
      progress: {
        book_id: 7,
        chapter_index: 1,
        chapter_href: "ch2.xhtml",
        chapter_title: "Chapter 2",
        scroll_ratio: 0.5,
        percent: 75,
        anchor: "ch:1:p:0",
        font_size: 18,
        theme: "sepia",
        reading_seconds: 120,
        updated_at: "2026-12-22T01:00:00Z",
      },
    }));

    const patched = await getOfflinePackage(7);
    expect(patched?.pkg.progress?.percent).toBe(75);

    await removeOfflinePackage(7);
    expect(await getOfflinePackage(7)).toBeNull();
  });

  it("deduplicates queued progress updates and flushes highlights on reconnect", async () => {
    await saveOfflinePackage(makePackage(9));

    await enqueueSyncAction({
      id: "prog-1",
      kind: "progress",
      book_id: 9,
      payload: { chapter_index: 0, percent: 25 },
      created_at: "2026-12-22T01:00:00Z",
    });
    await enqueueSyncAction({
      id: "prog-2",
      kind: "progress",
      book_id: 9,
      payload: { chapter_index: 1, percent: 60 },
      created_at: "2026-12-22T01:01:00Z",
    });
    await enqueueSyncAction({
      id: "hl-1",
      kind: "create_highlight",
      book_id: 9,
      temp_id: -1,
      payload: { chapter_index: 0, quote: "lantern glow", mood_tags: ["Atmospheric"] },
      created_at: "2026-12-22T01:02:00Z",
    });

    // Only the latest progress update plus the highlight create remain queued
    const queued = await listSyncActions();
    expect(queued).toHaveLength(2);

    const savedProg: ReadingProgress = {
      book_id: 9,
      chapter_index: 1,
      chapter_href: "ch2.xhtml",
      chapter_title: "Chapter 2",
      scroll_ratio: 0.2,
      percent: 60,
      anchor: "ch:1:p:0",
      font_size: 18,
      theme: "paper",
      reading_seconds: 60,
      updated_at: "2026-12-22T01:05:00Z",
    };
    const createdHl: ReaderHighlight = {
      id: 101,
      book_id: 9,
      book_title: "Synthetic Lanterns",
      book_author: "Test Author",
      chapter_index: 0,
      chapter_title: "Chapter 1",
      quote: "lantern glow",
      note: "",
      color: "eucalyptus",
      mood_tags: ["Atmospheric"],
      anchor: "",
      created_at: "2026-12-22T01:05:00Z",
      updated_at: "2026-12-22T01:05:00Z",
    };

    const adapter = {
      saveProgress: vi.fn().mockResolvedValue(savedProg),
      createHighlight: vi.fn().mockResolvedValue(createdHl),
      deleteHighlight: vi.fn().mockResolvedValue({ deleted: true }),
    };

    const result = await flushReaderSyncQueue(adapter);
    expect(result).toEqual({ synced: 2, remaining: 0 });
    expect(adapter.saveProgress).toHaveBeenCalledTimes(1);
    expect(adapter.saveProgress).toHaveBeenCalledWith(9, {
      chapter_index: 1,
      percent: 60,
    });
    expect(adapter.createHighlight).toHaveBeenCalledTimes(1);

    const cached = await getOfflinePackage(9);
    expect(cached?.pkg.highlights.map((h) => h.id)).toEqual([101]);
  });
});

describe("EPUB Reader progress & inline highlight helpers", () => {
  it("computes clamped book percent across chapter bounds", () => {
    expect(computeBookPercent(20, 40, 0.5)).toBe(30);
    expect(computeBookPercent(80, 100, 1.5)).toBe(100);
    expect(computeBookPercent(0, 50, -0.2)).toBe(0);
  });

  it("wraps matching prose text in mark tags without corrupting HTML attributes", () => {
    const html = '<p data-p="0" class="lantern">She stood beneath the lantern glow.</p>';
    const highlights: ReaderHighlight[] = [
      {
        id: 5,
        book_id: 1,
        book_title: "Test",
        book_author: "Author",
        chapter_index: 0,
        chapter_title: "Ch 1",
        quote: "lantern glow",
        note: "",
        color: "amber",
        mood_tags: [],
        anchor: "",
        created_at: "",
        updated_at: "",
      },
    ];
    const decorated = applyHighlightsToChapterHtml(html, highlights);
    expect(decorated).toContain('class="lantern"');
    expect(decorated).toContain(
      '<mark class="foir-hl foir-hl-amber" data-highlight-id="5">lantern glow</mark>',
    );
  });
});

describe("Admin Library Health trend chart geometry", () => {
  it("handles empty, single-point, and multi-point series cleanly", () => {
    expect(buildTrendChartGeometry([])).toEqual({
      polyline: "",
      areaPath: "",
      dots: [],
    });

    const pts: FormattingTrendPoint[] = [
      {
        date: "2026-12-20",
        avg_score: 62,
        min_score: 40,
        max_score: 100,
        sample_count: 5,
        ok_count: 2,
        warning_count: 2,
        poor_count: 1,
        repair_count: 0,
      },
      {
        date: "2026-12-22",
        avg_score: 94,
        min_score: 85,
        max_score: 100,
        sample_count: 5,
        ok_count: 5,
        warning_count: 0,
        poor_count: 0,
        repair_count: 2,
      },
    ];

    const geo = buildTrendChartGeometry(pts);
    expect(geo.dots).toHaveLength(2);
    // Higher score sits higher visually (smaller Y coordinate)
    expect(geo.dots[1].y).toBeLessThan(geo.dots[0].y);
    expect(geo.polyline).toContain(" ");
    expect(geo.areaPath.startsWith("M ")).toBe(true);
  });
});

describe("Household Buddy Reads spoiler gating & routing", () => {
  it("respects spoiler_locked until explicitly revealed", () => {
    const locked = { id: 10, spoiler_locked: true };
    const open = { id: 11, spoiler_locked: false };
    expect(isNoteSpoilerHidden(locked, new Set())).toBe(true);
    expect(isNoteSpoilerHidden(locked, new Set([10]))).toBe(false);
    expect(isNoteSpoilerHidden(open, new Set())).toBe(false);
  });

  it("parses and formats the #shelves/buddy route hash", () => {
    expect(parseRouteFromHash("#shelves/buddy")).toEqual({
      tab: "shelves",
      shelf: "buddy",
      discoverMode: null,
    });
    expect(formatRouteHash("shelves", "buddy")).toBe("#shelves/buddy");
  });
});
