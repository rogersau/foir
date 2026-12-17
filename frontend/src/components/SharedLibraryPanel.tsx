/**
 * Anonymous Shared EPUB Library panel inside My Shelves (`#shelves/shared`).
 *
 * Lists DRM-free EPUBs already saved anywhere in FOIR so readers can add any
 * of them to their own shelves or send them straight to Kindle. Uploader
 * details are intentionally never shown.
 */

import type { ComponentChildren } from "preact";
import { useEffect, useMemo, useState } from "preact/hooks";

import apiClient from "../api/client";
import type { SharedEpub } from "../api/types";
import BookCover, { cachedCoverUrl, cleanAuthorDisplay } from "./BookCover";
import {
  formatLibraryShelfBadge,
  formatSeriesPos,
} from "../lib/format";
import { openBookDetail, readerSettings, showToast } from "../state/app";
import { books } from "../state/shelves";
import {
  addSharedEpubToLibrary,
  loadSharedEpubs,
  sendSharedEpubToKindle,
  sharedEpubs,
  sharedEpubsError,
  sharedEpubsLoaded,
  sharedEpubsLoading,
} from "../state/shared";

type SharedFilter = "all" | "available" | "owned";

const SHARED_FILTERS: ReadonlyArray<{ value: SharedFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "available", label: "Available to add" },
  { value: "owned", label: "On my shelves" },
];

const SHARED_GROUP_SERIES_STORAGE_KEY = "foir_shared_group_series";

function readSharedGroupBySeries(): boolean {
  try {
    return localStorage.getItem(SHARED_GROUP_SERIES_STORAGE_KEY) === "true";
  } catch {
    return false;
  }
}

interface SharedSeriesGroupData {
  key: string;
  series_name: string;
  items: SharedEpub[];
  author: string;
  banner_url: string;
  series_total: number | null;
  owned_count: number;
  available_count: number;
}

/**
 * Group shared EPUBs by series name (case-insensitively), sorted in reading
 * order inside each group, with groups ordered by count desc then series name.
 */
function buildSharedSeriesGroups(items: readonly SharedEpub[]): {
  groups: SharedSeriesGroupData[];
  standalone: SharedEpub[];
} {
  const grouped = new Map<string, SharedSeriesGroupData>();
  const standalone: SharedEpub[] = [];

  for (const item of items) {
    const seriesName = (item.series_name || "").trim();
    if (!seriesName) {
      standalone.push(item);
      continue;
    }
    const key = seriesName.toLowerCase();
    let group = grouped.get(key);
    if (!group) {
      group = {
        key,
        series_name: seriesName,
        items: [],
        author: cleanAuthorDisplay(item.author),
        banner_url: (item.series_banner_url || "").trim(),
        series_total: item.series_total ?? null,
        owned_count: 0,
        available_count: 0,
      };
      grouped.set(key, group);
    }
    group.items.push(item);
    if (!group.author && item.author) {
      group.author = cleanAuthorDisplay(item.author);
    }
    if (!group.banner_url && item.series_banner_url) {
      group.banner_url = item.series_banner_url.trim();
    }
    if (
      item.series_total &&
      (!group.series_total || item.series_total > group.series_total)
    ) {
      group.series_total = item.series_total;
    }
    if (item.in_my_library) {
      group.owned_count += 1;
    } else {
      group.available_count += 1;
    }
  }

  const groups = Array.from(grouped.values());
  for (const group of groups) {
    group.items.sort((a, b) => {
      const posA = a.series_position ?? 9999;
      const posB = b.series_position ?? 9999;
      if (posA !== posB) return posA - posB;
      return (a.title || "").localeCompare(b.title || "");
    });
  }
  groups.sort((a, b) => {
    if (b.items.length !== a.items.length) return b.items.length - a.items.length;
    return a.series_name.localeCompare(b.series_name);
  });

  return { groups, standalone };
}

function formatFileSize(bytes: number | null | undefined): string {
  const n = Number(bytes);
  if (!Number.isFinite(n) || n <= 0) return "";
  if (n < 1024) return `${Math.round(n)} B`;
  const units = ["KB", "MB", "GB"];
  let value = n / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  const rounded = value >= 10 ? value.toFixed(0) : value.toFixed(1);
  return `${rounded} ${units[index]}`;
}

function genreTropeChips(item: SharedEpub): string[] {
  const seen = new Set<string>();
  const chips: string[] = [];
  for (const raw of [...(item.genres || []), ...(item.tropes || [])]) {
    const value = String(raw || "").trim();
    if (!value) continue;
    const key = value.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    chips.push(value);
    if (chips.length >= 3) break;
  }
  return chips;
}

/* ------------------------------------------------------------------ */
/* Card                                                                 */
/* ------------------------------------------------------------------ */

function SharedLibraryCard({ item }: { item: SharedEpub }) {
  const [adding, setAdding] = useState(false);
  const [sending, setSending] = useState(false);
  const [opening, setOpening] = useState(false);

  const displayAuthor = cleanAuthorDisplay(item.author);
  const posText = formatSeriesPos(item.series_position);
  const seriesLabel = item.series_name
    ? `${item.series_name}${posText ? ` · ${posText}` : ""}`
    : posText
      ? `Series ${posText}`
      : "";
  const sizeText = formatFileSize(item.size_bytes);
  const metaBits = [
    item.published_year ? String(item.published_year) : "",
    item.page_count ? `${item.page_count.toLocaleString()} pp` : "",
    sizeText,
  ]
    .filter(Boolean)
    .join(" · ");
  const chips = useMemo(() => genreTropeChips(item), [item]);
  const shelfBadgeHtml = formatLibraryShelfBadge(item.my_shelf);

  const kindleConfigured =
    !readerSettings.value || readerSettings.value.kindle_configured;

  const handleAdd = async (): Promise<void> => {
    if (adding) return;
    setAdding(true);
    try {
      await addSharedEpubToLibrary(item.id, "to-read");
    } finally {
      setAdding(false);
    }
  };

  const handleSendKindle = async (): Promise<void> => {
    if (sending || !kindleConfigured) return;
    setSending(true);
    try {
      await sendSharedEpubToKindle(item.id, item.title);
    } finally {
      setSending(false);
    }
  };

  const handleOpenBook = async (): Promise<void> => {
    if (!item.my_book_id || opening) return;
    const local = books.value.find((book) => book.id === item.my_book_id);
    if (local) {
      openBookDetail(local);
      return;
    }
    setOpening(true);
    try {
      const all = await apiClient.books.list({ shelf: "all" });
      const found = all.find((book) => book.id === item.my_book_id);
      if (found) {
        openBookDetail(found);
      } else {
        showToast("Book moved or deleted from your shelves.", true);
      }
    } catch {
      showToast("Couldn't open book details.", true);
    } finally {
      setOpening(false);
    }
  };

  return (
    <div
      class={
        item.in_my_library
          ? "shared-library-card is-owned"
          : "shared-library-card"
      }
      data-shared-id={item.id}
    >
      <div class="shared-library-card-main">
        <BookCover
          title={item.title}
          author={item.author}
          coverUrl={item.cover_url}
          variant="shelf"
          fallback="cloth"
          alt={item.title}
          loading="lazy"
        />

        <div class="shared-library-card-info">
          {seriesLabel ? (
            <div class="shared-library-series-tag">{seriesLabel}</div>
          ) : null}
          <h4 class="shared-library-title">{item.title}</h4>
          <div class="shared-library-author">
            {displayAuthor || "Unknown author"}
          </div>
          {metaBits ? (
            <div class="shared-library-meta">{metaBits}</div>
          ) : null}
          {chips.length ? (
            <div class="shared-library-chips">
              {chips.map((chip) => (
                <span key={chip} class="shared-library-chip">
                  {chip}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </div>

      {item.in_my_library ? (
        <div class="shared-library-status-row">
          {shelfBadgeHtml ? (
            <span
              class="shared-library-owned-badge"
              dangerouslySetInnerHTML={{ __html: shelfBadgeHtml }}
            />
          ) : (
            <span class="shared-library-owned-badge">✓ In your library</span>
          )}
        </div>
      ) : null}

      <div class="shared-library-actions">
        {item.in_my_library ? (
          item.my_book_id ? (
            <button
              type="button"
              class="btn btn-primary btn-sm"
              disabled={opening}
              onClick={() => void handleOpenBook()}
            >
              {opening ? "Opening…" : "Open Book"}
            </button>
          ) : null
        ) : (
          <button
            type="button"
            class="btn btn-primary btn-sm shared-library-add-btn"
            disabled={adding}
            onClick={() => void handleAdd()}
          >
            {adding ? "Adding…" : "+ Add to TBR"}
          </button>
        )}

        <button
          type="button"
          class="btn btn-secondary btn-sm shared-library-kindle-btn"
          disabled={sending || !kindleConfigured}
          title={
            kindleConfigured
              ? "Send this EPUB straight to your Kindle"
              : "Set your Kindle email in Preferences to send EPUBs"
          }
          onClick={() => void handleSendKindle()}
        >
          {sending ? "Sending…" : "Send to Kindle"}
        </button>

        <a
          class="btn btn-secondary btn-sm shared-library-download-btn"
          href={apiClient.sharedEpubs.downloadUrl(item.id)}
          download={item.filename}
          title={
            item.filename
              ? `Download EPUB: ${item.filename}`
              : "Download this EPUB"
          }
        >
          Download
        </a>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Series Group                                                         */
/* ------------------------------------------------------------------ */

interface SharedSeriesGroupProps {
  group: SharedSeriesGroupData;
  expanded: boolean;
  onToggle: (key: string) => void;
}

function SharedSeriesGroup({
  group,
  expanded,
  onToggle,
}: SharedSeriesGroupProps) {
  const [addingAll, setAddingAll] = useState(false);

  const availableItems = useMemo(
    () => group.items.filter((item) => !item.in_my_library),
    [group.items],
  );

  const handleToggle = (): void => {
    onToggle(group.key);
  };

  const handleAddAll = async (): Promise<void> => {
    if (addingAll || !availableItems.length) return;
    setAddingAll(true);
    let added = 0;
    try {
      for (const item of availableItems) {
        const res = await addSharedEpubToLibrary(item.id, "to-read", {
          silent: true,
        });
        if (res) added += 1;
      }
      if (added > 0) {
        showToast(
          `Added ${added} ${added === 1 ? "book" : "books"} from ${group.series_name} to your TBR.`,
        );
      } else {
        showToast(`Couldn't add books from ${group.series_name}.`, true);
      }
    } finally {
      setAddingAll(false);
    }
  };

  const fanCovers = group.items.slice(0, 4).map((item, index) =>
    item.cover_url ? (
      <div key={`${item.id}-${index}`} class="series-fan-item">
        <img src={cachedCoverUrl(item.cover_url)} alt={item.title} loading="lazy" />
      </div>
    ) : (
      <div key={`${item.id}-${index}`} class="series-fan-item">
        <span>{formatSeriesPos(item.series_position) || item.title.slice(0, 14)}</span>
      </div>
    ),
  );

  const count = group.items.length;
  const pills: ComponentChildren[] = [
    <span key="count" class="mini-pill">
      {count}
      {group.series_total && group.series_total >= count
        ? ` of ${group.series_total}`
        : ""}{" "}
      {count === 1 ? "book" : "books"}
    </span>,
  ];
  if (group.owned_count > 0) {
    pills.push(
      <span key="owned" class="mini-pill">
        {group.owned_count} on your shelves
      </span>,
    );
  }
  if (group.available_count > 0) {
    pills.push(
      <span key="available" class="mini-pill">
        {group.available_count} available
      </span>,
    );
  }

  const headerInfo = (
    <>
      <div class="series-title-row">
        <h3>{group.series_name}</h3>
        {group.author ? <span class="rec-author">{group.author}</span> : null}
      </div>
      <div class="series-meta-row">{pills}</div>
    </>
  );

  const expandCueText = expanded
    ? "Hide"
    : `${count} ${count === 1 ? "book" : "books"}`;

  return (
    <div
      class={`series-group${expanded ? " expanded" : ""}${group.banner_url ? " has-banner" : ""}`}
      data-shared-series-key={group.key}
      data-series-name={group.series_name}
    >
      {group.banner_url ? (
        <div
          class="series-header series-banner"
          role="button"
          tabindex={0}
          aria-expanded={expanded ? "true" : "false"}
          onClick={handleToggle}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              handleToggle();
            }
          }}
        >
          <img
            class="series-banner-img"
            src={group.banner_url}
            alt=""
            loading="lazy"
          />
          <div class="series-banner-scrim" />
          <div class="series-banner-content">
            <div class="series-header-info">{headerInfo}</div>
            <span class="series-expand-cue" aria-hidden="true">
              <span class="series-expand-label">{expandCueText}</span>
              <span class="series-chevron">{expanded ? "▾" : "▸"}</span>
            </span>
          </div>
        </div>
      ) : (
        <div
          class="series-header"
          role="button"
          tabindex={0}
          aria-expanded={expanded ? "true" : "false"}
          onClick={handleToggle}
          onKeyDown={(event) => {
            if (event.key === "Enter" || event.key === " ") {
              event.preventDefault();
              handleToggle();
            }
          }}
        >
          <div class="series-covers-fan">{fanCovers}</div>
          <div class="series-header-info">{headerInfo}</div>
          <span class="series-expand-cue series-expand-cue-light" aria-hidden="true">
            <span class="series-expand-label">{expandCueText}</span>
            <span class="series-chevron">{expanded ? "▾" : "▸"}</span>
          </span>
        </div>
      )}

      <div class={expanded ? "series-body" : "series-body hidden"}>
        {availableItems.length > 1 ? (
          <div class="shared-series-body-bar">
            <span class="small muted">
              {availableItems.length} books in this series not on your shelves yet
            </span>
            <button
              type="button"
              class="btn btn-primary btn-sm"
              disabled={addingAll}
              onClick={() => void handleAddAll()}
            >
              {addingAll
                ? "Adding…"
                : `+ Add All ${availableItems.length} to TBR`}
            </button>
          </div>
        ) : null}
        <div class="shared-library-grid">
          {group.items.map((item) => (
            <SharedLibraryCard key={item.id} item={item} />
          ))}
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Main Panel                                                           */
/* ------------------------------------------------------------------ */

export function SharedLibraryPanel({ search = "" }: { search?: string }) {
  const [filter, setFilter] = useState<SharedFilter>("all");
  const [groupBySeries, setGroupBySeries] = useState<boolean>(
    readSharedGroupBySeries,
  );
  const [expandedSeries, setExpandedSeries] = useState<Record<string, boolean>>(
    {},
  );

  const items = sharedEpubs.value;
  const loading = sharedEpubsLoading.value;
  const loaded = sharedEpubsLoaded.value;
  const error = sharedEpubsError.value;
  const q = search.trim().toLowerCase();

  useEffect(() => {
    if (!sharedEpubsLoaded.value && !sharedEpubsLoading.value) {
      void loadSharedEpubs();
    }
  }, []);

  const filtered = useMemo(() => {
    return items.filter((item) => {
      if (filter === "available" && item.in_my_library) return false;
      if (filter === "owned" && !item.in_my_library) return false;
      if (!q) return true;
      return [item.title, item.author, item.series_name, item.filename].some(
        (value) => String(value || "").toLowerCase().includes(q),
      );
    });
  }, [items, filter, q]);

  const { groups, standalone } = useMemo(
    () => buildSharedSeriesGroups(filtered),
    [filtered],
  );

  const handleToggleGroupSeries = (): void => {
    setGroupBySeries((prev) => {
      const next = !prev;
      try {
        localStorage.setItem(SHARED_GROUP_SERIES_STORAGE_KEY, String(next));
      } catch {
        // Ignore storage errors (e.g., private browsing).
      }
      return next;
    });
  };

  const handleToggleSeriesExpanded = (key: string): void => {
    setExpandedSeries((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const emptyText = !items.length
    ? "No shared EPUBs yet — whenever someone saves a DRM-free EPUB in FOIR, it appears here anonymously for everyone."
    : q
      ? `No shared EPUBs match "${search.trim()}"${
          filter === "available"
            ? " in available to add"
            : filter === "owned"
              ? " on your shelves"
              : ""
        }.`
      : filter === "available"
        ? "Every shared EPUB is already on your shelves!"
        : "No shared EPUBs are on your shelves yet.";

  return (
    <div class="shared-library-panel" id="shared-library-panel">
      <div class="shared-library-hero card">
        <div class="shared-library-hero-copy">
          <div class="eyebrow" style={{ marginBottom: "0.2rem" }}>
            Anonymous EPUB Shelf
          </div>
          <h3>Shared Library</h3>
          <p class="muted small" style={{ margin: "0.25rem 0 0" }}>
            DRM-free EPUBs already saved in FOIR — add any to your own shelves
            or send straight to your Kindle without cluttering anyone else's
            library.
          </p>
        </div>
      </div>

      <div class="shared-library-toolbar">
        <div class="shared-library-filters" role="group" aria-label="Filter shared library">
          {SHARED_FILTERS.map((option) => (
            <button
              key={option.value}
              type="button"
              class={
                filter === option.value
                  ? "shared-library-filter-pill active"
                  : "shared-library-filter-pill"
              }
              aria-pressed={filter === option.value ? "true" : "false"}
              onClick={() => setFilter(option.value)}
            >
              {option.label}
            </button>
          ))}
        </div>
        <div class="shared-library-toolbar-actions">
          <button
            type="button"
            id="shared-group-series-toggle"
            class={
              groupBySeries
                ? "series-view-toggle is-active"
                : "series-view-toggle"
            }
            aria-pressed={groupBySeries ? "true" : "false"}
            title="Group shared EPUBs by series in reading order"
            onClick={handleToggleGroupSeries}
          >
            <span class="series-view-toggle-icon" aria-hidden="true">
              ◫
            </span>
            <span>Group Series</span>
          </button>
          <button
            type="button"
            class="btn btn-ghost btn-sm shared-library-refresh-btn"
            disabled={loading}
            onClick={() => void loadSharedEpubs()}
          >
            {loading ? "Refreshing…" : "↻ Refresh"}
          </button>
        </div>
      </div>

      {error && !loading ? (
        <div class="banner banner-error shared-library-error">{error}</div>
      ) : null}

      {!loaded && loading ? (
        <div class="card shared-library-empty">
          <p class="muted" style={{ margin: 0 }}>
            Loading the Shared Library…
          </p>
        </div>
      ) : null}

      {!loaded && !loading && error ? (
        <div class="card shared-library-empty">
          <p class="muted" style={{ margin: 0 }}>
            Couldn't load the Shared Library. Tap Refresh to try again.
          </p>
        </div>
      ) : null}

      {loaded && filtered.length === 0 ? (
        <div class="card shared-library-empty">
          <p class="muted" style={{ margin: 0 }}>
            {emptyText}
          </p>
        </div>
      ) : null}

      {filtered.length > 0 && (!groupBySeries || groups.length === 0) ? (
        <div class="shared-library-grid">
          {filtered.map((item) => (
            <SharedLibraryCard key={item.id} item={item} />
          ))}
        </div>
      ) : null}

      {filtered.length > 0 && groupBySeries && groups.length > 0 ? (
        <div class="shared-series-sections">
          <div>
            <div class="series-section-heading">
              <h3>Series in Shared Library</h3>
              <span class="small muted">{groups.length} series</span>
            </div>
            <div class="series-groups">
              {groups.map((group) => (
                <SharedSeriesGroup
                  key={group.key}
                  group={group}
                  expanded={Boolean(q) || Boolean(expandedSeries[group.key])}
                  onToggle={handleToggleSeriesExpanded}
                />
              ))}
            </div>
          </div>

          {standalone.length > 0 ? (
            <div>
              <div class="series-section-heading">
                <h3>{"Standalone & Unpaired Books"}</h3>
                <span class="small muted">
                  {standalone.length}{" "}
                  {standalone.length === 1 ? "book" : "books"}
                </span>
              </div>
              <div class="shared-library-grid">
                {standalone.map((item) => (
                  <SharedLibraryCard key={item.id} item={item} />
                ))}
              </div>
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
}

export default SharedLibraryPanel;
