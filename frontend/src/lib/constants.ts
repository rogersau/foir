/**
 * Shared frontend constants.
 *
 * Values are copied faithfully from `app/static/app.js` (and the inline
 * head scripts in `app/static/index.html` / `pair.html`). Keep this module
 * free of DOM access so it can be imported by tests and the service worker
 * tooling alike.
 */

import type { TropeGroup, ValidShelf, ValidTab } from "../api/types";

export const TROPE_GROUPS: readonly TropeGroup[] = [
  {
    label: "Romance",
    items: [
      "Enemies to Lovers",
      "Slow Burn",
      "Grumpy x Sunshine",
      "Forced Proximity",
      "Fake Dating",
      "Friends to Lovers",
      "Second Chance",
      "Only One Bed",
      "Forbidden Love",
      "Morally Grey MMC",
      "Brother's Best Friend",
      "Single Dad",
      "Workplace Romance",
      "College / New Adult",
      "Young Adult",
      "LGBTQ+ Romance",
    ],
  },
  {
    label: "Spicy / Smut",
    items: [
      "Hockey Romance",
      "Sports Romance",
      "Why Choose / Reverse Harem",
      "MMF / Ménage",
      "MMF / Sword Crossing",
      "Cowboy / Ranch Romance",
      "Small Town Romance",
      "Possessive / Alpha MMC",
      "Billionaire Romance",
      "Dark Romance",
      "Mafia Romance",
      "Bully Romance",
      "Age Gap",
      "Omegaverse",
      "MM Romance",
    ],
  },
  {
    label: "Fantasy",
    items: [
      "Romantasy",
      "Dark Romantasy",
      "Paranormal Romance",
      "Fae / Court Intrigue",
      "Fated Mates",
      "Magic Academy",
      "Dragons",
      "Shifters / Wolves",
      "Vampires",
      "Deadly Trials",
      "Found Family",
      "Strong FMC",
      "Cozy Fantasy",
      "Political Intrigue",
      "Heist",
      "Dystopian",
    ],
  },
  {
    label: "Thriller",
    items: [
      "Unreliable Narrator",
      "Locked Room",
      "Small Town Secrets",
      "Dark Academia",
      "Twisty Ending",
      "Dual Timeline",
    ],
  },
  {
    label: "Vibe",
    items: [
      "Witty Banter",
      "Cozy & Comforting",
      "Emotional / Tearjerker",
      "Angsty",
      "Funny / Rom-Com",
      "Atmospheric",
      "Page-Turner",
    ],
  },
];

export const CONTENT_WARNINGS: readonly string[] = [
  "Cheating",
  "Cliffhanger Ending",
  "Love Triangle",
  "Animal Death",
  "Miscommunication",
  "Pregnancy Trope",
  "Sad Ending",
  "Non-Con / Dub-Con",
];

export const VALID_TABS: ReadonlySet<ValidTab> = new Set<ValidTab>([
  "swipe",
  "discover",
  "shelves",
  "profile",
  "settings",
]);

export const VALID_SHELVES: ReadonlySet<ValidShelf> = new Set<ValidShelf>([
  "all",
  "to-read",
  "read",
  "currently-reading",
  "dnf",
  "downloaded",
  "shared",
  "watchlist",
  "buddy",
]);

export const DEFAULT_TAB: ValidTab = "swipe";
export const DEFAULT_SHELF: ValidShelf = "all";

/** Book format filter labels used on shelves and in the detail modal. */
export const FORMAT_LABELS = {
  kindle: "Kindle",
  physical: "Physical",
  audiobook: "Audio",
  library: "Library",
} as const;

/** 1–5 star buttons, kept in sync with `renderShelfBookCard`. */
export const RATING_SCALE = [1, 2, 3, 4, 5] as const;

/** Ticks under the half-star rating track. */
export const RATING_TICKS = ["0.5", "2.5", "5.0 ★"] as const;

/** Spice scale labels (book detail modal). */
export const SPICE_LABELS: readonly string[] = [
  "0 · Closed door / No spice",
  "1 · Glimpses & kisses",
  "2 · Mild / Behind closed doors",
  "3 · Open door / Steamy",
  "4 · Explicit & plentiful",
  "5 · Unhinged / Scorching",
];

export const SPICE_SHORT_LABELS: readonly string[] = [
  "0 / 5 · Closed door",
  "1 / 5 · Glimpses 🌶️",
  "2 / 5 · Mild 🌶️",
  "3 / 5 · Steamy 🌶️",
  "4 / 5 · Explicit 🌶️",
  "5 / 5 · Scorching 🌶️",
];

/** Emotional-damage scale labels (book detail modal). */
export const TEARS_SHORT_LABELS: readonly string[] = [
  "0 / 5 · Dry eyes",
  "1 / 5 · Misty 💧",
  "2 / 5 · In the feels 💧",
  "3 / 5 · Definitely cried 💧",
  "4 / 5 · Ugly crying 💧",
  "5 / 5 · Destroyed 💧",
];

/** Tick labels beneath the spice & tears tracks. */
export const SPICE_TICKS = ["Closed door", "Steamy", "Scorching 🌶️"] as const;
export const TEARS_TICKS = ["Dry eyes", "Cried", "Destroyed 💧"] as const;

/** Cloth jacket fallbacks used when a cover image fails to load. */
export const CLOTH_THEMES = [
  "dj-cloth-ink",
  "dj-cloth-euc",
  "dj-cloth-clay",
  "dj-cloth-slate",
] as const;

export type ClothTheme = (typeof CLOTH_THEMES)[number];

/* ------------------------------------------------------------------ */
/* Local storage keys                                                   */
/* ------------------------------------------------------------------ */

export const THEME_STORAGE_KEY = "foir-theme";
export const ACTIVE_TAB_STORAGE_KEY = "foir-active-tab";
export const ACTIVE_SHELF_STORAGE_KEY = "foir-active-shelf";
export const GROUP_SERIES_STORAGE_KEY = "foir-group-series";
export const REC_JOB_STORAGE_KEY = "foir-active-rec-job";
export const GIFT_DISMISSED_STORAGE_PREFIX = "foir-gift-dismissed:";
export const BLIND_DATE_STORAGE_KEY = "foir-swipe-blind-date";

/* ------------------------------------------------------------------ */
/* Behaviour tuning                                                     */
/* ------------------------------------------------------------------ */

/** Auto-load another recommendation batch when the doom-scroll sentinel nears. */
export const MAX_AUTO_DOOM_SCROLL_BATCHES = 6;

/** Prefetch the next swipe deck once the queue drops to this many cards. */
export const SWIPE_DECK_PREFETCH_THRESHOLD = 6;

/** Minimum cards swiped before "reveal my matches" unlocks. */
export const SWIPE_MIN_VOTES = 3;

/** Recommendation jobs abandoned for longer than this are not resumed. */
export const REC_JOB_MAX_AGE_MS = 30 * 60 * 1000;

/** Statuses that mean a T3 change-request thread is still being worked on. */
export const ACTIVE_CHANGE_STATUSES: ReadonlySet<string> = new Set([
  "idle",
  "preparing",
  "queued",
  "starting",
  "running",
  "waiting",
]);

/** How often to poll a running recommendation job. */
export const REC_JOB_POLL_INTERVAL_MS = 1000;
export const REC_JOB_APPEND_POLL_INTERVAL_MS = 950;
export const REC_JOB_MAX_POLL_FAILURES = 20;
export const SWIPE_MATCH_MAX_POLL_FAILURES = 15;

/** Status-bar clock refresh interval. */
export const STATUS_CLOCK_INTERVAL_MS = 15_000;

/** Theme colours mirrored into `<meta name="theme-color">`. */
export const THEME_META_COLORS = {
  light: "#f3f0e8",
  dark: "#151514",
} as const;

export const DEFAULT_AMAZON_DOMAIN = "amazon.com";
