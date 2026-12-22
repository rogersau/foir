/**
 * In-browser offline-capable EPUB reader state (Preact Signals).
 */

import { signal } from "@preact/signals";

import apiClient from "../api/client";
import type { Book, ReaderPackage } from "../api/types";
import {
  flushReaderSyncQueue,
  getOfflinePackage,
  listOfflinePackageBookIds,
  listSyncActions,
  removeOfflinePackage,
  saveOfflinePackage,
} from "../lib/offlineReaderDb";
import { showToast } from "./app";

export interface EpubReaderModalState {
  open: boolean;
  book: Book | null;
  initialChapter?: number;
}

export const epubReaderState = signal<EpubReaderModalState>({
  open: false,
  book: null,
});

/** Set of book IDs currently stored in IndexedDB for instant offline reading. */
export const offlineCachedBookIds = signal<Set<number>>(new Set());

/** Count of unsynced offline reading progress / highlight mutations. */
export const pendingReaderSyncCount = signal<number>(0);

export function openEpubReader(
  book: Book,
  opts: { initialChapter?: number } = {},
): void {
  epubReaderState.value = {
    open: true,
    book,
    initialChapter: opts.initialChapter,
  };
}

export function closeEpubReader(): void {
  epubReaderState.value = { open: false, book: null };
}

export async function refreshOfflineReaderInventory(): Promise<void> {
  const [ids, queue] = await Promise.all([
    listOfflinePackageBookIds(),
    listSyncActions(),
  ]);
  offlineCachedBookIds.value = new Set(ids);
  pendingReaderSyncCount.value = queue.length;
}

export async function saveBookForOffline(book: Book): Promise<ReaderPackage | null> {
  try {
    const pkg = await apiClient.reader.getPackage(book.id);
    await saveOfflinePackage(pkg);
    await refreshOfflineReaderInventory();
    showToast(`"${book.title}" saved for offline reading.`);
    return pkg;
  } catch (err) {
    const existing = await getOfflinePackage(book.id);
    if (existing) {
      showToast(`"${book.title}" is already cached offline.`);
      return existing.pkg;
    }
    showToast(
      err instanceof Error ? err.message : "Could not save EPUB for offline reading.",
      true,
    );
    return null;
  }
}

export async function removeBookFromOffline(bookId: number, title = "Book"): Promise<void> {
  await removeOfflinePackage(bookId);
  await refreshOfflineReaderInventory();
  showToast(`Removed offline copy of "${title}".`);
}

export async function syncPendingReaderActions(
  opts: { quiet?: boolean } = {},
): Promise<{ synced: number; remaining: number }> {
  const result = await flushReaderSyncQueue(apiClient.reader);
  await refreshOfflineReaderInventory();
  if (result.synced > 0 && !opts.quiet) {
    showToast(
      `Synced ${result.synced} offline reading ${result.synced === 1 ? "update" : "updates"}.`,
    );
  }
  return result;
}

/** Boot listener: hydrate offline badge state and auto-flush sync queue on reconnect. */
export function initOfflineReaderLifecycle(): () => void {
  void refreshOfflineReaderInventory();
  if (typeof window === "undefined") return () => {};
  const onOnline = (): void => {
    void syncPendingReaderActions({ quiet: false });
  };
  window.addEventListener("online", onOnline);
  if (typeof navigator === "undefined" || navigator.onLine !== false) {
    void syncPendingReaderActions({ quiet: true });
  }
  return () => {
    window.removeEventListener("online", onOnline);
  };
}
