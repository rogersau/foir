/**
 * Offline IndexedDB storage & sync queue for FOIR's in-browser EPUB reader.
 *
 * Stores:
 * - `packages`: full sanitized EPUB chapter packages keyed by `book_id`
 * - `sync_queue`: pending reading progress & highlight operations captured offline
 *
 * Falls back transparently to an in-memory map when IndexedDB is unavailable
 * (e.g. strict private browsing or Node/Vitest environments).
 */

import type {
  ReaderHighlight,
  ReaderHighlightCreate,
  ReaderPackage,
  ReadingProgress,
  ReadingProgressUpdate,
} from "../api/types";

const DB_NAME = "foir-offline-reader";
const DB_VERSION = 1;
const PACKAGES_STORE = "packages";
const SYNC_QUEUE_STORE = "sync_queue";

export interface CachedReaderPackage {
  book_id: number;
  cached_at: string;
  pkg: ReaderPackage;
}

export type ReaderSyncAction =
  | {
      id: string;
      kind: "progress";
      book_id: number;
      payload: ReadingProgressUpdate;
      created_at: string;
    }
  | {
      id: string;
      kind: "create_highlight";
      book_id: number;
      temp_id: number;
      payload: ReaderHighlightCreate;
      created_at: string;
    }
  | {
      id: string;
      kind: "delete_highlight";
      book_id: number;
      highlight_id: number;
      created_at: string;
    };

export interface ReaderSyncApiAdapter {
  saveProgress(bookId: number, payload: ReadingProgressUpdate): Promise<ReadingProgress>;
  createHighlight(bookId: number, payload: ReaderHighlightCreate): Promise<ReaderHighlight>;
  deleteHighlight(bookId: number, highlightId: number): Promise<{ deleted: boolean }>;
}

const memoryPackages = new Map<number, CachedReaderPackage>();
const memoryQueue = new Map<string, ReaderSyncAction>();

function hasIndexedDb(): boolean {
  return typeof indexedDB !== "undefined" && indexedDB !== null;
}

function openReaderDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains(PACKAGES_STORE)) {
        db.createObjectStore(PACKAGES_STORE, { keyPath: "book_id" });
      }
      if (!db.objectStoreNames.contains(SYNC_QUEUE_STORE)) {
        db.createObjectStore(SYNC_QUEUE_STORE, { keyPath: "id" });
      }
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error ?? new Error("Could not open IndexedDB"));
  });
}

function txRequest<T>(
  storeName: string,
  mode: IDBTransactionMode,
  fn: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  return openReaderDb().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(storeName, mode);
        const store = tx.objectStore(storeName);
        const req = fn(store);
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error ?? new Error("IndexedDB operation failed"));
        tx.oncomplete = () => db.close();
        tx.onabort = () => {
          db.close();
          reject(tx.error ?? new Error("IndexedDB transaction aborted"));
        };
      }),
  );
}

export async function saveOfflinePackage(pkg: ReaderPackage): Promise<CachedReaderPackage> {
  const record: CachedReaderPackage = {
    book_id: pkg.book_id,
    cached_at: new Date().toISOString(),
    pkg,
  };
  if (!hasIndexedDb()) {
    memoryPackages.set(pkg.book_id, record);
    return record;
  }
  try {
    await txRequest(PACKAGES_STORE, "readwrite", (s) => s.put(record));
  } catch {
    memoryPackages.set(pkg.book_id, record);
  }
  return record;
}

export async function getOfflinePackage(
  bookId: number,
): Promise<CachedReaderPackage | null> {
  if (!hasIndexedDb()) {
    return memoryPackages.get(bookId) ?? null;
  }
  try {
    const found = await txRequest<CachedReaderPackage | undefined>(
      PACKAGES_STORE,
      "readonly",
      (s) => s.get(bookId),
    );
    return found ?? memoryPackages.get(bookId) ?? null;
  } catch {
    return memoryPackages.get(bookId) ?? null;
  }
}

export async function removeOfflinePackage(bookId: number): Promise<void> {
  memoryPackages.delete(bookId);
  if (!hasIndexedDb()) return;
  try {
    await txRequest(PACKAGES_STORE, "readwrite", (s) => s.delete(bookId));
  } catch {
    // ignore storage errors
  }
}

export async function listOfflinePackageBookIds(): Promise<number[]> {
  if (!hasIndexedDb()) {
    return Array.from(memoryPackages.keys());
  }
  try {
    const keys = await txRequest<IDBValidKey[]>(PACKAGES_STORE, "readonly", (s) =>
      s.getAllKeys(),
    );
    return keys
      .map((k) => Number(k))
      .filter((n) => Number.isFinite(n) && n > 0);
  } catch {
    return Array.from(memoryPackages.keys());
  }
}

/** Update progress or highlights directly inside a cached offline package. */
export async function patchOfflinePackage(
  bookId: number,
  mutator: (pkg: ReaderPackage) => ReaderPackage,
): Promise<void> {
  const existing = await getOfflinePackage(bookId);
  if (!existing) return;
  const next = mutator(existing.pkg);
  await saveOfflinePackage(next);
}

export async function enqueueSyncAction(action: ReaderSyncAction): Promise<void> {
  if (!hasIndexedDb()) {
    // Deduplicate progress updates per book so only the latest progress syncs
    if (action.kind === "progress") {
      for (const [k, existing] of memoryQueue.entries()) {
        if (existing.kind === "progress" && existing.book_id === action.book_id) {
          memoryQueue.delete(k);
        }
      }
    }
    memoryQueue.set(action.id, action);
    return;
  }
  try {
    if (action.kind === "progress") {
      const existingAll = await listSyncActions();
      for (const item of existingAll) {
        if (item.kind === "progress" && item.book_id === action.book_id) {
          await deleteSyncAction(item.id);
        }
      }
    }
    await txRequest(SYNC_QUEUE_STORE, "readwrite", (s) => s.put(action));
  } catch {
    memoryQueue.set(action.id, action);
  }
}

export async function listSyncActions(): Promise<ReaderSyncAction[]> {
  if (!hasIndexedDb()) {
    return Array.from(memoryQueue.values()).sort((a, b) =>
      a.created_at.localeCompare(b.created_at),
    );
  }
  try {
    const all = await txRequest<ReaderSyncAction[]>(
      SYNC_QUEUE_STORE,
      "readonly",
      (s) => s.getAll(),
    );
    return all.sort((a, b) => a.created_at.localeCompare(b.created_at));
  } catch {
    return Array.from(memoryQueue.values()).sort((a, b) =>
      a.created_at.localeCompare(b.created_at),
    );
  }
}

export async function deleteSyncAction(actionId: string): Promise<void> {
  memoryQueue.delete(actionId);
  if (!hasIndexedDb()) return;
  try {
    await txRequest(SYNC_QUEUE_STORE, "readwrite", (s) => s.delete(actionId));
  } catch {
    // ignore
  }
}

/** Flush queued offline progress and highlight mutations to the backend. */
export async function flushReaderSyncQueue(
  adapter: ReaderSyncApiAdapter,
): Promise<{ synced: number; remaining: number }> {
  const queue = await listSyncActions();
  if (queue.length === 0) return { synced: 0, remaining: 0 };

  let synced = 0;
  let remaining = 0;

  for (const action of queue) {
    try {
      if (action.kind === "progress") {
        const saved = await adapter.saveProgress(action.book_id, action.payload);
        await patchOfflinePackage(action.book_id, (pkg) => ({
          ...pkg,
          progress: saved,
        }));
      } else if (action.kind === "create_highlight") {
        const created = await adapter.createHighlight(action.book_id, action.payload);
        await patchOfflinePackage(action.book_id, (pkg) => ({
          ...pkg,
          highlights: [
            ...pkg.highlights.filter((h) => h.id !== action.temp_id && h.id !== created.id),
            created,
          ],
        }));
      } else if (action.kind === "delete_highlight") {
        if (action.highlight_id > 0) {
          await adapter.deleteHighlight(action.book_id, action.highlight_id);
        }
      }
      await deleteSyncAction(action.id);
      synced += 1;
    } catch {
      remaining += 1;
    }
  }

  return { synced, remaining };
}

/** Reset in-memory fallback caches (used by unit tests). */
export function _resetOfflineReaderMemoryStore(): void {
  memoryPackages.clear();
  memoryQueue.clear();
}
