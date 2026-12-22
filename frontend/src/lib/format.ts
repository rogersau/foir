/**
 * Pure formatting and routing helpers.
 *
 * These mirror the corresponding functions in `app/static/app.js` so the
 * Preact rewrite renders identical HTML for badges, scales, history rows,
 * route hashes, and filenames.
 */

import type { DiscoverMode, Route, ValidShelf, ValidTab } from "../api/types";
import {
  ACTIVE_SHELF_STORAGE_KEY,
  ACTIVE_TAB_STORAGE_KEY,
  CLOTH_THEMES,
  DEFAULT_SHELF,
  DEFAULT_TAB,
  VALID_SHELVES,
  VALID_TABS,
  type ClothTheme,
} from "./constants";

/** Split a comma-separated input into trimmed, non-empty values. */
export function splitCsv(val: string | null | undefined): string[] {
  return (val || "")
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

/**
 * Normalize a title for de-duplication: lowercase, drop parentheticals,
 * collapse punctuation/whitespace.
 */
export function normTitleKey(title: string | null | undefined): string {
  return String(title || "")
    .toLowerCase()
    .replace(/\([^)]*\)/g, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();
}

/** Convert a positive integer to a Roman numeral (series position ornament). */
export function toRoman(num: number): string {
  const map: ReadonlyArray<readonly [number, string]> = [
    [10, "X"],
    [9, "IX"],
    [5, "V"],
    [4, "IV"],
    [1, "I"],
  ];
  let n = Math.max(1, Math.trunc(num));
  let out = "";
  for (const [val, sym] of map) {
    while (n >= val) {
      out += sym;
      n -= val;
    }
  }
  return out;
}

/** Render a series position as `#1` / `#2.5`; blank when absent. */
export function formatSeriesPos(pos: number | string | null | undefined): string {
  if (pos === null || pos === undefined || pos === "") return "";
  const n = Number(pos);
  if (Number.isNaN(n)) return "";
  return Number.isInteger(n) ? `#${n}` : `#${n}`;
}

/** Spice badge HTML used on shelf cards (0 => "Closed door"). */
export function formatSpiceBadge(spice: number | null | undefined): string {
  if (spice === null || spice === undefined) return "";
  if (spice === 0) {
    return '<span class="bespoke-pill bespoke-pill-spice" title="Spice: Closed door">Closed door</span>';
  }
  const level = Math.max(0, Math.min(5, Math.trunc(spice)));
  return `<span class="bespoke-pill bespoke-pill-spice" title="Spice: ${level}/5">${"🌶️".repeat(
    level,
  )}</span>`;
}

/** Human-readable spice preference label from a recommendation request value. */
export function formatSpiceLabel(spice: string | number | null | undefined): string {
  const s = String(spice || "").toLowerCase();
  if (!s || s === "any") return "";
  if (s.includes("none") || s.includes("closed")) return "Closed door";
  if (s.includes("mild") || s.includes("fade")) return "Mild spice";
  if (s.includes("high") || s.includes("spicy")) return "High spice";
  if (s.includes("medium") || s.includes("open")) return "Open door";
  return String(spice);
}

/** Five-dot spice gauge used in recommendation meta rows. */
export function formatSpiceDots(spice: string | number | null | undefined): string {
  const s = String(spice || "").toLowerCase();
  if (!s || s === "any") return "";
  if (s.includes("none") || s.includes("closed")) return "○○○○○";
  if (s.includes("mild") || s.includes("fade")) return "●●○○○";
  if (s.includes("high") || s.includes("spicy")) return "●●●●●";
  if (s.includes("medium") || s.includes("open")) return "●●●○○";
  return "";
}

/** Emotional-damage badge HTML used on shelf cards. */
export function formatTearsBadge(tears: number | null | undefined): string {
  if (tears === null || tears === undefined || tears === 0) return "";
  const level = Math.max(0, Math.min(5, Math.trunc(tears)));
  return `<span class="bespoke-pill" title="Emotional damage: ${level}/5">${"💧".repeat(
    level,
  )}</span>`;
}

/** Compact elapsed time for an in-flight AI job: `42s`, `2m 07s`. */
export function formatElapsed(ms: number): string {
  const sec = Math.max(0, Math.floor(ms / 1000));
  if (sec < 60) return `${sec}s`;
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}m ${String(s).padStart(2, "0")}s`;
}

/** Extract a filename from a Content-Disposition header (RFC 5987 aware). */
export function filenameFromContentDisposition(cd: string | null | undefined): string {
  if (!cd) return "";
  const star = cd.match(/filename\*\s*=\s*UTF-8''([^;]+)/i);
  if (star) {
    try {
      return decodeURIComponent(star[1].trim().replace(/^"|"$/g, ""));
    } catch {
      // fall through to the plain filename below
    }
  }
  const plain = cd.match(/filename\s*=\s*"([^"]+)"/i) || cd.match(/filename\s*=\s*([^;]+)/i);
  return plain ? plain[1].trim() : "";
}

/** Deterministic cloth-jacket theme for a title, used when covers fail. */
export function clothThemeFor(title: string | null | undefined): ClothTheme {
  let h = 0;
  const s = String(title || "");
  for (let i = 0; i < s.length; i += 1) {
    h = (h * 31 + s.charCodeAt(i)) >>> 0;
  }
  return CLOTH_THEMES[h % CLOTH_THEMES.length];
}

/** "§ On Your TBR" / "📖 Reading" / etc. badge for catalog search results. */
export function formatLibraryShelfBadge(shelf: string | null | undefined): string {
  if (shelf === "to-read") return '<span class="verified-tag">§ On Your TBR</span>';
  if (shelf === "currently-reading") return '<span class="verified-tag">📖 Reading</span>';
  if (shelf === "read") return '<span class="verified-tag">✓ Already Read</span>';
  if (shelf === "dnf") return '<span class="verified-tag">DNF</span>';
  return "";
}

export type ChangeStatusClass = "done" | "waiting" | "failed" | "working";

export interface ChangeStatusDisplay {
  label: string;
  cls: ChangeStatusClass;
}

/** Friendly label + CSS class for a T3 change-request status. */
export function formatChangeStatus(status: string | null | undefined): ChangeStatusDisplay {
  const s = String(status || "starting").toLowerCase();
  if (s === "pending_approval") return { label: "Waiting for approval", cls: "waiting" };
  if (s === "declined") return { label: "Not this time", cls: "failed" };
  if (s === "completed") return { label: "Done", cls: "done" };
  if (s === "waiting") return { label: "Needs reply", cls: "waiting" };
  if (s === "failed" || s === "cancelled" || s === "interrupted") {
    return { label: s, cls: "failed" };
  }
  return { label: "Working…", cls: "working" };
}

/** Display name for a top-level tab. */
export function tabFriendlyName(tab: string | null | undefined): string {
  const names: Record<string, string> = {
    swipe: "Mood Swipe",
    discover: "Find a Book",
    shelves: "My Shelves",
    profile: "Taste Profile",
    settings: "Preferences",
  };
  return names[tab || ""] || tab || "FOIR";
}

function currentHash(): string {
  return typeof window !== "undefined" ? window.location.hash : "";
}

/**
 * Parse `#shelves/read` style hashes. Legacy `#import` deep links are
 * redirected to `settings` because Import History moved into Preferences.
 */
export function parseRouteFromHash(hash: string = currentHash()): Route | null {
  const cleaned = String(hash || "")
    .replace(/^#\/?/, "")
    .split("?")[0];
  if (!cleaned) return null;
  const [rawTab, rawSub] = cleaned.split("/");
  const tab = (rawTab === "import" ? "settings" : rawTab) as ValidTab;
  if (!VALID_TABS.has(tab)) return null;
  const shelf: ValidShelf | null =
    tab === "shelves" && VALID_SHELVES.has(rawSub as ValidShelf)
      ? (rawSub as ValidShelf)
      : null;
  const discoverMode: DiscoverMode | null =
    tab === "discover"
      ? rawSub === "search"
        ? "search"
        : "mood"
      : null;
  return { tab, shelf, discoverMode };
}

/** Build the canonical hash for a tab (and optional shelf / discover mode). */
export function formatRouteHash(
  tab: ValidTab | string,
  shelf: string = DEFAULT_SHELF,
  discoverMode?: DiscoverMode | null,
): string {
  if (tab === "shelves" && shelf && shelf !== "all" && VALID_SHELVES.has(shelf as ValidShelf)) {
    return `#shelves/${shelf}`;
  }
  if (tab === "discover" && discoverMode === "search") {
    return "#discover/search";
  }
  return `#${tab}`;
}

/** Initial tab/shelf resolution shared by boot and hash navigation. */
export function getInitialRoute(): {
  tab: ValidTab;
  shelf: string;
  discoverMode: DiscoverMode;
} {
  const fromHash = parseRouteFromHash();
  if (fromHash) {
    return {
      tab: fromHash.tab,
      shelf: fromHash.tab === "shelves" ? fromHash.shelf || "all" : "all",
      discoverMode:
        fromHash.tab === "discover" && fromHash.discoverMode === "search"
          ? "search"
          : "mood",
    };
  }
  let savedTab: string | null = null;
  let savedShelf: string | null = null;
  try {
    savedTab = localStorage.getItem(ACTIVE_TAB_STORAGE_KEY);
    savedShelf = localStorage.getItem(ACTIVE_SHELF_STORAGE_KEY);
  } catch {
    // ignore storage errors
  }
  const tab = (
    savedTab === "import"
      ? "settings"
      : VALID_TABS.has(savedTab as ValidTab)
        ? savedTab
        : DEFAULT_TAB
  ) as ValidTab;
  const shelf: string =
    tab === "shelves" && VALID_SHELVES.has(savedShelf as ValidShelf)
      ? (savedShelf as string)
      : "all";
  return { tab, shelf, discoverMode: "mood" };
}
