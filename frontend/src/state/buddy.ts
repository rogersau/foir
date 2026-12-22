/**
 * Shared household buddy reads & profile overlap discovery state.
 */

import { computed, signal } from "@preact/signals";

import apiClient from "../api/client";
import type {
  BuddyRead,
  BuddyReadCreateInput,
  BuddyReadNote,
  BuddyReadNoteCreateInput,
  BuddyReadUpdateInput,
  HouseholdOverlaps,
} from "../api/types";
import { showToast } from "./app";

export const householdOverlaps = signal<HouseholdOverlaps | null>(null);
export const buddyReads = signal<BuddyRead[]>([]);
export const buddyLoading = signal<boolean>(false);
export const buddyLoaded = signal<boolean>(false);
export const buddyError = signal<string>("");

export const activeBuddyReadsCount = computed<number | null>(() => {
  if (!buddyLoaded.value) return null;
  return buddyReads.value.filter((item) => item.status === "active").length;
});

function errorMessage(err: unknown, fallback = "Couldn't load household buddy reads."): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

export async function loadBuddyAndOverlaps(
  opts: { quiet?: boolean } = {},
): Promise<void> {
  if (buddyLoading.value) return;
  buddyLoading.value = true;
  buddyError.value = "";
  try {
    const [overlaps, reads] = await Promise.all([
      apiClient.household.overlaps(24),
      apiClient.buddyReads.list(false),
    ]);
    householdOverlaps.value = overlaps;
    buddyReads.value = Array.isArray(reads) ? reads : [];
    buddyLoaded.value = true;
  } catch (err) {
    const msg = errorMessage(err);
    buddyError.value = msg;
    if (!opts.quiet) showToast(msg, true);
  } finally {
    buddyLoading.value = false;
  }
}

export async function createBuddyRead(
  payload: BuddyReadCreateInput,
): Promise<BuddyRead | null> {
  try {
    const created = await apiClient.buddyReads.create(payload);
    buddyReads.value = [
      created,
      ...buddyReads.value.filter((b) => b.id !== created.id),
    ];
    showToast(`Started buddy read for "${created.title}"!`);
    void loadBuddyAndOverlaps({ quiet: true });
    return created;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't start buddy read."), true);
    return null;
  }
}

export async function joinHouseholdBuddyRead(
  buddyReadId: number,
): Promise<BuddyRead | null> {
  try {
    const updated = await apiClient.buddyReads.join(buddyReadId);
    buddyReads.value = buddyReads.value.map((b) =>
      b.id === updated.id ? updated : b,
    );
    showToast(`Joined "${updated.title}" buddy read!`);
    return updated;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't join buddy read."), true);
    return null;
  }
}

export async function updateHouseholdBuddyRead(
  buddyReadId: number,
  payload: BuddyReadUpdateInput,
): Promise<BuddyRead | null> {
  try {
    const updated = await apiClient.buddyReads.update(buddyReadId, payload);
    buddyReads.value = buddyReads.value.map((b) =>
      b.id === updated.id ? updated : b,
    );
    return updated;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't update buddy read."), true);
    return null;
  }
}

export async function postBuddyReadCheckIn(
  buddyReadId: number,
  payload: BuddyReadNoteCreateInput,
): Promise<BuddyReadNote | null> {
  try {
    const created = await apiClient.buddyReads.addNote(buddyReadId, payload);
    buddyReads.value = buddyReads.value.map((b) =>
      b.id === buddyReadId ? { ...b, notes: [...b.notes, created] } : b,
    );
    showToast("Posted check-in note!");
    return created;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't post check-in."), true);
    return null;
  }
}

export async function deleteBuddyReadCheckIn(
  buddyReadId: number,
  noteId: number,
): Promise<boolean> {
  try {
    await apiClient.buddyReads.deleteNote(buddyReadId, noteId);
    buddyReads.value = buddyReads.value.map((b) =>
      b.id === buddyReadId
        ? { ...b, notes: b.notes.filter((n) => n.id !== noteId) }
        : b,
    );
    showToast("Removed check-in note.");
    return true;
  } catch (err) {
    showToast(errorMessage(err, "Couldn't delete note."), true);
    return false;
  }
}
