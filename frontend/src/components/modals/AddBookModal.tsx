/**
 * Add Book modal.
 *
 * Reproduces the legacy `#add-book-modal` catalog search from
 * `app/static/index.html` + `initAddBookModal()` in `app/static/app.js`, with a
 * collapsible manual-entry form for the fields readers occasionally need to
 * type themselves (title, author, shelf, ratings, notes, series, etc.).
 *
 * Both paths call `POST /api/books`, fold the new book into local state,
 * refresh the header count and shelves, and toast like the legacy UI.
 */

import { useEffect, useRef, useState } from "preact/hooks";

import apiClient from "../../api/client";
import type {
  BookCreate,
  BookFormat,
  CatalogSearchHit,
  Shelf,
} from "../../api/types";
import { splitCsv } from "../../lib/format";
import { cachedCoverUrl, cleanAuthorDisplay } from "../BookCover";
import {
  addBookModalOpen,
  closeAddBookModal,
  refreshHeaderStats,
  showToast,
} from "../../state/app";
import { addBookToState, loadShelves } from "../../state/shelves";
import { addToWatchlist, findWatchedItem } from "../../state/watchlist";

const SHELF_OPTIONS: ReadonlyArray<{ value: Shelf; label: string }> = [
  { value: "to-read", label: "To Be Read" },
  { value: "currently-reading", label: "Reading" },
  { value: "read", label: "Read" },
  { value: "dnf", label: "DNF" },
  { value: "dismissed", label: "Dismissed" },
];

const FORMAT_OPTIONS: ReadonlyArray<{ value: BookFormat; label: string }> = [
  { value: "", label: "Format" },
  { value: "kindle", label: "Kindle" },
  { value: "physical", label: "Physical" },
  { value: "audiobook", label: "Audiobook" },
  { value: "library", label: "Library" },
];

interface ManualBookForm {
  title: string;
  author: string;
  shelf: Shelf;
  book_format: BookFormat;
  rating: string;
  spice_rating: string;
  series_name: string;
  series_position: string;
  isbn: string;
  published_year: string;
  page_count: string;
  notes: string;
  custom_tags: string;
}

const EMPTY_MANUAL_FORM: ManualBookForm = {
  title: "",
  author: "",
  shelf: "to-read",
  book_format: "",
  rating: "",
  spice_rating: "",
  series_name: "",
  series_position: "",
  isbn: "",
  published_year: "",
  page_count: "",
  notes: "",
  custom_tags: "",
};

function errorMessage(err: unknown, fallback = "Couldn't add that book."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

function optionalNumber(value: string): number | null {
  const trimmed = value.trim();
  if (!trimmed) return null;
  const parsed = Number(trimmed);
  return Number.isFinite(parsed) ? parsed : null;
}

function hitKey(hit: CatalogSearchHit): string {
  return `${hit.title}|${hit.author}|${hit.isbn}`;
}

function hitActionKey(hit: CatalogSearchHit, shelf: Shelf): string {
  return `${hitKey(hit)}|${shelf}`;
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

function CatalogResultThumb({ coverUrl, title }: { coverUrl: string; title: string }) {
  const src = cachedCoverUrl(coverUrl);
  const [failed, setFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const imgRef = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    setFailed(false);
    setLoaded(false);
  }, [src]);

  useEffect(() => {
    const img = imgRef.current;
    if (!img || !src || failed || !img.complete) return;
    if (img.naturalWidth <= 1) {
      setFailed(true);
    } else {
      setLoaded(true);
    }
  }, [src, failed]);

  if (!src || failed) return null;

  return (
    <div class={loaded ? "catalog-thumb" : "catalog-thumb book-cover-loading"}>
      {!loaded ? <div class="book-cover-shimmer" aria-hidden="true" /> : null}
      <img
        ref={imgRef}
        class={loaded ? "book-cover-img is-loaded" : "book-cover-img"}
        src={src}
        alt={title}
        loading="lazy"
        onError={() => setFailed(true)}
        onLoad={(event) => {
          if (event.currentTarget.naturalWidth <= 1) {
            setFailed(true);
          } else {
            setLoaded(true);
          }
        }}
      />
    </div>
  );
}

export function AddBookModal() {
  const open = addBookModalOpen.value;

  const [query, setQuery] = useState("");
  const [results, setResults] = useState<CatalogSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState("");
  const [hasSearched, setHasSearched] = useState(false);
  const [addingKey, setAddingKey] = useState("");
  const [addedKeys, setAddedKeys] = useState<ReadonlySet<string>>(new Set());
  const [manual, setManual] = useState<ManualBookForm>(EMPTY_MANUAL_FORM);
  const [savingManual, setSavingManual] = useState(false);

  const searchInputRef = useRef<HTMLInputElement | null>(null);

  useEscapeToClose(open, closeAddBookModal);

  useEffect(() => {
    if (!open) return;
    setManual(EMPTY_MANUAL_FORM);
    setSavingManual(false);
    const raf = requestAnimationFrame(() => {
      searchInputRef.current?.focus();
    });
    return () => cancelAnimationFrame(raf);
  }, [open]);

  function updateManual<K extends keyof ManualBookForm>(
    key: K,
    value: ManualBookForm[K],
  ): void {
    setManual((current) => ({ ...current, [key]: value }));
  }

  async function runSearch(): Promise<void> {
    const q = query.trim();
    if (!q || searching) return;

    setSearching(true);
    setSearchError("");
    setHasSearched(true);
    setResults([]);
    setAddedKeys(new Set());

    try {
      const hits = await apiClient.catalog.search(q);
      setResults(Array.isArray(hits) ? hits : []);
    } catch (err) {
      setSearchError(errorMessage(err, "Search failed. Try again in a moment."));
    } finally {
      setSearching(false);
    }
  }

  async function addCatalogHit(hit: CatalogSearchHit, shelf: Shelf): Promise<void> {
    const key = hitActionKey(hit, shelf);
    if (addingKey || addedKeys.has(key)) return;

    setAddingKey(key);
    try {
      const payload: BookCreate = {
        title: hit.title,
        author: hit.author,
        isbn: hit.isbn,
        cover_url: hit.cover_url,
        description: hit.description,
        published_year: hit.published_year,
        page_count: hit.page_count,
        genres: hit.genres,
        shelf,
        source_origin: "manual",
      };
      const created = await apiClient.books.create(payload);
      setAddedKeys((current) => new Set(current).add(key));
      addBookToState(created);
      showToast(`Added "${created.title || hit.title}"!`);
      void loadShelves();
      void refreshHeaderStats();
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setAddingKey("");
    }
  }

  async function watchCatalogHit(hit: CatalogSearchHit): Promise<void> {
    const key = `${hitKey(hit)}|watch`;
    if (addingKey || addedKeys.has(key)) return;
    setAddingKey(key);
    try {
      const created = await addToWatchlist({
        title: hit.title,
        author: hit.author,
        isbn: hit.isbn,
        cover_url: hit.cover_url,
        release_date: hit.release_date || "",
        published_year: hit.published_year,
        auto_download: true,
      });
      if (created) {
        setAddedKeys((current) => new Set(current).add(key));
      }
    } finally {
      setAddingKey("");
    }
  }

  async function handleManualSubmit(event: Event): Promise<void> {
    event.preventDefault();
    if (savingManual) return;

    const title = manual.title.trim();
    if (!title) {
      showToast("Please enter a book title.", true);
      return;
    }

    setSavingManual(true);
    try {
      const payload: BookCreate = {
        title,
        author: manual.author.trim(),
        isbn: manual.isbn.trim(),
        shelf: manual.shelf,
        book_format: manual.book_format,
        rating: optionalNumber(manual.rating),
        spice_rating: optionalNumber(manual.spice_rating),
        series_name: manual.series_name.trim(),
        series_position: optionalNumber(manual.series_position),
        published_year: optionalNumber(manual.published_year),
        page_count: optionalNumber(manual.page_count),
        notes: manual.notes.trim(),
        custom_tags: splitCsv(manual.custom_tags),
        source_origin: "manual",
      };
      const created = await apiClient.books.create(payload);

      addBookToState(created);
      showToast(`Added "${created.title}"!`);
      setManual(EMPTY_MANUAL_FORM);
      closeAddBookModal();
      void loadShelves();
      void refreshHeaderStats();
    } catch (err) {
      showToast(errorMessage(err), true);
    } finally {
      setSavingManual(false);
    }
  }

  if (!open) return null;

  return (
    <div
      id="add-book-modal"
      class="modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="add-book-title"
    >
      <div class="modal-backdrop" id="close-modal-backdrop" onClick={closeAddBookModal} />
      <div class="modal-card">
        <div class="row-between nowrap">
          <h3 id="add-book-title">Add a Book to Your Shelves</h3>
          <button
            type="button"
            class="icon-btn"
            id="close-modal-btn"
            aria-label="Close"
            onClick={closeAddBookModal}
          >
            ×
          </button>
        </div>

        <div class="search-row" style="margin-top: 0.75rem;">
          <input
            type="text"
            id="catalog-search-input"
            placeholder="Search by title, author, ISBN, or Goodreads link..."
            value={query}
            ref={searchInputRef}
            onInput={(event) => setQuery(event.currentTarget.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void runSearch();
              }
            }}
          />
          <button
            type="button"
            class="btn btn-primary"
            id="catalog-search-btn"
            onClick={() => void runSearch()}
          >
            Search
          </button>
        </div>

        <div id="catalog-results" class="catalog-results">
          {searching ? (
            <p class="muted">Searching catalogs...</p>
          ) : null}
          {!searching && searchError ? <p class="muted">{searchError}</p> : null}
          {!searching && !searchError && hasSearched && results.length === 0 ? (
            <p class="muted">No results found.</p>
          ) : null}
          {!searching
            ? results.map((hit, index) => {
                const key = hitKey(hit);
                const readKey = hitActionKey(hit, "read");
                const tbrKey = hitActionKey(hit, "to-read");
                const watchKey = `${key}|watch`;
                const isReadAdded = addedKeys.has(readKey);
                const isTbrAdded = addedKeys.has(tbrKey);
                const isWatchAdded =
                  addedKeys.has(watchKey) ||
                  Boolean(hit.in_watchlist) ||
                  Boolean(findWatchedItem(hit.title, hit.author));
                const isReadAdding = addingKey === readKey;
                const isTbrAdding = addingKey === tbrKey;
                const isWatchAdding = addingKey === watchKey;
                const anyAdding = addingKey !== "";
                return (
                  <div class="catalog-item" key={`${key}-${index}`}>
                    <div class="catalog-item-main">
                      {hit.cover_url ? (
                        <CatalogResultThumb coverUrl={hit.cover_url} title={hit.title} />
                      ) : null}
                      <div style="min-width: 0; flex: 1;">
                        <strong>{hit.title}</strong>
                        <div class="small muted">
                          {cleanAuthorDisplay(hit.author) || "Unknown"}
                          {hit.published_year ? ` · ${hit.published_year}` : ""}
                          {hit.page_count ? ` · ${hit.page_count.toLocaleString()} pp` : ""}
                        </div>
                        {hit.description ? (
                          <p class="catalog-blurb">{hit.description}</p>
                        ) : null}
                      </div>
                    </div>
                    <div class="source-actions" style="flex-shrink: 0;">
                      <button
                        type="button"
                        class="btn btn-primary btn-sm add-hit-btn"
                        data-idx={index}
                        data-shelf="read"
                        disabled={isReadAdded || anyAdding}
                        onClick={() => void addCatalogHit(hit, "read")}
                      >
                        {isReadAdded ? "✓ Added" : isReadAdding ? "Adding…" : "+ Read"}
                      </button>
                      <button
                        type="button"
                        class="btn btn-secondary btn-sm add-hit-btn"
                        data-idx={index}
                        data-shelf="to-read"
                        disabled={isTbrAdded || anyAdding}
                        onClick={() => void addCatalogHit(hit, "to-read")}
                      >
                        {isTbrAdded ? "✓ Added" : isTbrAdding ? "Adding…" : "+ TBR"}
                      </button>
                      <button
                        type="button"
                        class="btn btn-ghost btn-sm add-hit-btn"
                        data-idx={index}
                        data-shelf="watchlist"
                        title="Add to Watch List — auto-download EPUB when released"
                        disabled={isWatchAdded || anyAdding}
                        onClick={() => void watchCatalogHit(hit)}
                      >
                        {isWatchAdded
                          ? "✓ Watching"
                          : isWatchAdding
                            ? "Adding…"
                            : "◎ Watch"}
                      </button>
                    </div>
                  </div>
                );
              })
            : null}
        </div>

        <details class="shelf-blurb" style="margin-top: 1rem;">
          <summary>Add a book manually</summary>
          <form class="stack" style="margin-top: 0.75rem;" onSubmit={handleManualSubmit}>
            <div class="two-col">
              <label class="field-group">
                <span class="field-label">Title</span>
                <input
                  type="text"
                  id="manual-add-title"
                  placeholder="Book title"
                  required
                  value={manual.title}
                  onInput={(event) => updateManual("title", event.currentTarget.value)}
                />
              </label>
              <label class="field-group">
                <span class="field-label">Author</span>
                <input
                  type="text"
                  id="manual-add-author"
                  placeholder="Author"
                  value={manual.author}
                  onInput={(event) => updateManual("author", event.currentTarget.value)}
                />
              </label>
            </div>

            <div class="two-col">
              <label class="field-group">
                <span class="field-label">Shelf</span>
                <select
                  id="manual-add-shelf"
                  value={manual.shelf}
                  onChange={(event) =>
                    updateManual("shelf", event.currentTarget.value as Shelf)
                  }
                >
                  {SHELF_OPTIONS.map((option) => (
                    <option value={option.value} key={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
              <label class="field-group">
                <span class="field-label">Format</span>
                <select
                  id="manual-add-format"
                  value={manual.book_format}
                  onChange={(event) =>
                    updateManual("book_format", event.currentTarget.value as BookFormat)
                  }
                >
                  {FORMAT_OPTIONS.map((option) => (
                    <option value={option.value} key={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <div class="two-col">
              <label class="field-group">
                <span class="field-label">Overall Rating</span>
                <input
                  type="number"
                  id="manual-add-rating"
                  placeholder="Unrated"
                  min="0.5"
                  max="5"
                  step="0.5"
                  value={manual.rating}
                  onInput={(event) => updateManual("rating", event.currentTarget.value)}
                />
              </label>
              <label class="field-group">
                <span class="field-label">Spice Level</span>
                <input
                  type="number"
                  id="manual-add-spice"
                  placeholder="0 = closed door"
                  min="0"
                  max="5"
                  step="1"
                  value={manual.spice_rating}
                  onInput={(event) =>
                    updateManual("spice_rating", event.currentTarget.value)
                  }
                />
              </label>
            </div>

            <div class="two-col">
              <label class="field-group">
                <span class="field-label">Series</span>
                <input
                  type="text"
                  id="manual-add-series"
                  placeholder="Series name"
                  value={manual.series_name}
                  onInput={(event) =>
                    updateManual("series_name", event.currentTarget.value)
                  }
                />
              </label>
              <label class="field-group">
                <span class="field-label">Series Position</span>
                <input
                  type="number"
                  id="manual-add-series-position"
                  placeholder="#"
                  min="0"
                  step="0.5"
                  value={manual.series_position}
                  onInput={(event) =>
                    updateManual("series_position", event.currentTarget.value)
                  }
                />
              </label>
            </div>

            <div class="two-col">
              <label class="field-group">
                <span class="field-label">ISBN</span>
                <input
                  type="text"
                  id="manual-add-isbn"
                  placeholder="Optional"
                  value={manual.isbn}
                  onInput={(event) => updateManual("isbn", event.currentTarget.value)}
                />
              </label>
              <label class="field-group">
                <span class="field-label">Published Year</span>
                <input
                  type="number"
                  id="manual-add-year"
                  placeholder="e.g. 2025"
                  min="0"
                  step="1"
                  value={manual.published_year}
                  onInput={(event) =>
                    updateManual("published_year", event.currentTarget.value)
                  }
                />
              </label>
            </div>

            <label class="field-group">
              <span class="field-label">Page Count</span>
              <input
                type="number"
                id="manual-add-pages"
                placeholder="Optional"
                min="0"
                step="1"
                value={manual.page_count}
                onInput={(event) => updateManual("page_count", event.currentTarget.value)}
              />
            </label>

            <label class="field-group">
              <span class="field-label">Notes</span>
              <textarea
                id="manual-add-notes"
                rows={3}
                placeholder="Why you added it, who recommended it, favorite lines..."
                value={manual.notes}
                onInput={(event) => updateManual("notes", event.currentTarget.value)}
              />
            </label>

            <label class="field-group">
              <span class="field-label">Custom Tags</span>
              <input
                type="text"
                id="manual-add-tags"
                placeholder="Comfort Re-read, Book Club (comma separated)"
                value={manual.custom_tags}
                onInput={(event) =>
                  updateManual("custom_tags", event.currentTarget.value)
                }
              />
            </label>

            <div class="row-between">
              <span class="small muted">Only the title is required.</span>
              <button type="submit" class="btn btn-primary" disabled={savingManual}>
                {savingManual ? "Adding…" : "Add Book"}
              </button>
            </div>
          </form>
        </details>
      </div>
    </div>
  );
}

export default AddBookModal;
