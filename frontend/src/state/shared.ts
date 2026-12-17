/**
 * Anonymous Shared EPUB Library state.
 *
 * The shared library lists DRM-free EPUBs already saved anywhere in FOIR so
 * readers can add a copy to their own shelves or send it to Kindle without
 * touching anyone else's library. Uploader metadata is never exposed.
 */

import { computed, signal } from "@preact/signals";

import apiClient from "../api/client";
import type { Book, SharedEpub, Shelf } from "../api/types";
import { refreshHeaderStats, showToast } from "./app";
import { addBookToState } from "./shelves";

function errorMessage(err: unknown, fallback = "Something went wrong."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

/* ------------------------------------------------------------------ */
/* Signals                                                              */
/* ------------------------------------------------------------------ */

export const sharedEpubs = signal<SharedEpub[]>([]);
export const sharedEpubsLoading = signal<boolean>(false);
export const sharedEpubsLoaded = signal<boolean>(false);
export const sharedEpubsError = signal<string>("");

/** Badge count on the "Shared Library" shelf pill; null until first loaded. */
export const sharedEpubPillCount = computed<number | null>(() =>
  sharedEpubsLoaded.value ? sharedEpubs.value.length : null,
);

/* ------------------------------------------------------------------ */
/* Actions                                                              */
/* ------------------------------------------------------------------ */

let sharedRequestSeq = 0;

export async function loadSharedEpubs(options: {
  search?: string;
  quiet?: boolean;
} = {}): Promise<SharedEpub[]> {
  const search = options.search ?? "";
  const quiet = Boolean(options.quiet);

  // Background priming only needs to run once; an explicit load or a search
  // always refreshes so "in my library" badges and new files stay current.
  if (quiet && sharedEpubsLoaded.value && !search) {
    return sharedEpubs.value;
  }

  const seq = ++sharedRequestSeq;
  if (!quiet) {
    sharedEpubsLoading.value = true;
    sharedEpubsError.value = "";
  }

  try {
    const list = await apiClient.sharedEpubs.list(search);
    if (seq !== sharedRequestSeq) return sharedEpubs.value;
    sharedEpubs.value = Array.isArray(list) ? list : [];
    sharedEpubsLoaded.value = true;
    sharedEpubsError.value = "";
    return sharedEpubs.value;
  } catch (err) {
    if (seq !== sharedRequestSeq) return sharedEpubs.value;
    if (!quiet) {
      sharedEpubsError.value = errorMessage(
        err,
        "Couldn't load the Shared Library.",
      );
    }
    return sharedEpubs.value;
  } finally {
    if (!quiet && seq === sharedRequestSeq) {
      sharedEpubsLoading.value = false;
    }
  }
}

export async function addSharedEpubToLibrary(
  sharedId: number,
  shelf: Shelf = "to-read",
  options: { silent?: boolean } = {},
): Promise<Book | null> {
  try {
    const book = await apiClient.sharedEpubs.add(sharedId, shelf);
    sharedEpubs.value = sharedEpubs.value.map((item) =>
      item.id === sharedId
        ? {
            ...item,
            in_my_library: true,
            my_book_id: book.id,
            my_shelf: book.shelf,
          }
        : item,
    );
    addBookToState(book);
    void refreshHeaderStats();
    if (!options.silent) {
      showToast(`Added "${book.title}" to your shelf with EPUB linked.`);
    }
    return book;
  } catch (err) {
    if (!options.silent) {
      showToast(
        errorMessage(err, "Couldn't add that shared EPUB to your library."),
        true,
      );
    }
    return null;
  }
}

export async function sendSharedEpubToKindle(
  sharedId: number,
  title?: string,
): Promise<boolean> {
  try {
    const res = await apiClient.sharedEpubs.sendToKindle(sharedId);
    const fallback = title ? `"${title}" sent to Kindle.` : "EPUB sent to Kindle.";
    showToast(res.message || fallback);
    return true;
  } catch (err) {
    let message = errorMessage(err, "Couldn't send that EPUB to Kindle.");
    const lower = message.toLowerCase();
    const missingKindleEmail =
      lower.includes("kindle email") ||
      lower.includes("no kindle") ||
      (lower.includes("kindle") && lower.includes("email"));
    if (missingKindleEmail && !lower.includes("preferences")) {
      message = `${message} Set your Kindle email in Preferences to enable sending.`;
    }
    showToast(message, true);
    return false;
  }
}
