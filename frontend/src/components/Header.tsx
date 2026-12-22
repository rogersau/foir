/**
 * FOIR running header: the e-reader status bar, masthead, tab navigation,
 * Release Radar, Request a Change, and the Paper/Night theme toggle.
 *
 * Markup, classes, and ids mirror `app/static/index.html` exactly so the
 * existing `header.css`, `swipe.css` (slim mobile header on the swipe tab),
 * and `responsive.css` rules keep working untouched.
 */

import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import { STATUS_CLOCK_INTERVAL_MS } from "../lib/constants";
import { formatStatusClock } from "../lib/pwa";
import { syncSlidingIndicator } from "../lib/slidingIndicator";
import {
  activeTab,
  cycleTheme,
  loadChangeRequestStatus,
  navCount,
  openChangeRequestModal,
  openReleaseRadarModal,
  readerSettings,
  releaseUnreadCount,
  resolvedTheme,
  switchTab,
  type TabName,
} from "../state/app";
import { discoverMode, openDirectBookSearch } from "../state/discover";

interface NavTab {
  tab: TabName;
  long: string;
  short: string;
  icon: () => ComponentChildren;
}

/** Tab order and copy are identical to the legacy top bar. */
const NAV_TABS: readonly NavTab[] = [
  {
    tab: "swipe",
    long: "Mood Swipe",
    short: "Swipe",
    icon: () => (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <rect x="6" y="4.5" width="12" height="15" rx="2" />
        <path d="M4 7.5v10a2 2 0 0 0 2 2h9" />
        <path d="M9.5 11.5h5M9.5 14.5h3.5" />
      </svg>
    ),
  },
  {
    tab: "discover",
    long: "Find a Book",
    short: "Find",
    icon: () => (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        aria-hidden="true"
      >
        <circle cx="11" cy="11" r="6.5" />
        <path d="M20 20l-4.2-4.2" />
      </svg>
    ),
  },
  {
    tab: "shelves",
    long: "My Shelves",
    short: "Shelves",
    icon: () => (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path d="M5 4.5h3v15H5zM10 4.5h3v15h-3zM15.2 5.3l2.9-.8 3.6 14.4-2.9.8z" />
        <path d="M3 19.5h18" />
      </svg>
    ),
  },
  {
    tab: "profile",
    long: "Taste Profile",
    short: "Taste",
    icon: () => (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        stroke-linejoin="round"
        aria-hidden="true"
      >
        <path d="M12 19.5s-7.5-4.4-7.5-9.6A3.9 3.9 0 0 1 12 7.6a3.9 3.9 0 0 1 7.5 2.3c0 5.2-7.5 9.6-7.5 9.6z" />
      </svg>
    ),
  },
  {
    tab: "settings",
    long: "Preferences",
    short: "Prefs",
    icon: () => (
      <svg
        viewBox="0 0 24 24"
        fill="none"
        stroke="currentColor"
        stroke-width="1.5"
        stroke-linecap="round"
        aria-hidden="true"
      >
        <path d="M4 7.5h9M17 7.5h3M4 16.5h3M11 16.5h9" />
        <circle cx="15" cy="7.5" r="2" />
        <circle cx="9" cy="16.5" r="2" />
      </svg>
    ),
  },
];

const QUICK_SEARCH_TITLE = "Search for a specific book (press /)";
const RELEASE_RADAR_TITLE = "New releases from your series & favorite authors";
const CHANGE_REQUEST_TITLE = "Wish List — request a tweak";

export function Header() {
  const tab = activeTab.value;
  const bookSearchActive = tab === "discover" && discoverMode.value === "search";
  const bookCount = navCount.value;
  const unreadReleases = releaseUnreadCount.value;
  const theme = resolvedTheme.value;
  const readerName = (readerSettings.value?.reader_name || "").trim();

  const [clock, setClock] = useState(() => formatStatusClock());
  const navRef = useRef<HTMLElement>(null);

  /* Live e-reader clock (15s cadence, same as the legacy status bar). */
  useEffect(() => {
    setClock(formatStatusClock());
    const timer = window.setInterval(
      () => setClock(formatStatusClock()),
      STATUS_CLOCK_INTERVAL_MS,
    );
    return () => window.clearInterval(timer);
  }, []);

  /* Slim mobile header on the Mood Swipe home tab. */
  useEffect(() => {
    if (typeof document === "undefined") return;
    document.body.classList.toggle("swipe-home-active", tab === "swipe");
  }, [tab]);

  /* Prime Wish List availability so the modal opens with fresh status. */
  useEffect(() => {
    void loadChangeRequestStatus();
  }, []);

  /* Global `/` shortcut jumps straight into direct book search. */
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent): void => {
      if (
        event.key !== "/" ||
        event.metaKey ||
        event.ctrlKey ||
        event.altKey ||
        event.defaultPrevented
      ) {
        return;
      }
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (document.querySelector(".modal, .ol-sheet-layer")) return;
      event.preventDefault();
      openDirectBookSearch();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  /* Keep the sliding underline under the active nav tab (and on resize). */
  useEffect(() => {
    const nav = navRef.current;
    if (!nav) return;

    let resizeTimer: ReturnType<typeof setTimeout> | null = null;
    let cancelled = false;

    const sync = (instant = false): void => {
      const isMobileNav =
        typeof window.matchMedia === "function" &&
        window.matchMedia("(max-width: 768px)").matches;
      const active = nav.querySelector<HTMLElement>(".nav-tab.active");
      const insetX = isMobileNav
        ? Math.round((active ? active.offsetWidth : 0) * 0.28)
        : 8;
      syncSlidingIndicator(nav, ".nav-tab.active", {
        mode: "underline",
        insetX,
        instant,
      });
    };

    const raf = requestAnimationFrame(() => sync(false));

    const onResize = (): void => {
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      resizeTimer = setTimeout(() => sync(true), 80);
    };
    window.addEventListener("resize", onResize);

    if (typeof document !== "undefined" && document.fonts?.ready) {
      document.fonts.ready
        .then(() => {
          if (!cancelled) sync(true);
        })
        .catch(() => {
          // Font loading failed — the indicator is already aligned.
        });
    }

    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
      if (resizeTimer !== null) clearTimeout(resizeTimer);
      window.removeEventListener("resize", onResize);
    };
  }, [tab]);

  const isDark = theme === "dark";
  const statusLeft = readerName
    ? `FOIR · ${readerName.slice(0, 24).toUpperCase()}`
    : "FOIR";
  const unreadBadgeText = unreadReleases > 99 ? "99+" : String(unreadReleases);

  return (
    <header class="topbar">
      <div class="statusbar" aria-hidden="true">
        <div class="statusbar-inner">
          <span id="status-left">{statusLeft}</span>
          <span class="status-center">Do not disturb</span>
          <span class="status-right">
            <span id="status-clock">{clock}</span>
            <span class="battery" />
          </span>
        </div>
      </div>

      <div class="topbar-inner">
        <div class="brand">
          <div class="brand-mark" aria-hidden="true">
            <img src="/static/logo-mark.png?v=2" alt="" width={36} height={36} />
          </div>
          <div>
            <h1>FOIR</h1>
            <p class="tagline">Fuck Off, I'm Reading</p>
          </div>
        </div>

        <div class="header-controls">
          <nav class="nav-tabs" role="tablist" ref={navRef}>
            <span class="sliding-indicator" aria-hidden="true" />
            {NAV_TABS.map((item) => {
              const isActive = item.tab === tab;
              return (
                <button
                  key={item.tab}
                  type="button"
                  class={isActive ? "nav-tab active" : "nav-tab"}
                  data-tab={item.tab}
                  role="tab"
                  aria-selected={isActive ? "true" : "false"}
                  onClick={() => switchTab(item.tab)}
                >
                  {item.icon()}
                  <span class="tab-long">{item.long}</span>
                  <span class="tab-short">{item.short}</span>
                  {item.tab === "shelves" ? (
                    <span class="badge" id="nav-count">
                      {bookCount}
                    </span>
                  ) : null}
                </button>
              );
            })}
          </nav>

          <div class="header-utils">
            <button
              type="button"
              class={
                bookSearchActive
                  ? "theme-toggle quick-search-trigger is-active"
                  : "theme-toggle quick-search-trigger"
              }
              id="open-book-search-btn"
              title={QUICK_SEARCH_TITLE}
              aria-label="Search for a book"
              aria-pressed={bookSearchActive ? "true" : "false"}
              onClick={() => openDirectBookSearch()}
            >
              <svg
                class="quick-search-icon"
                viewBox="0 0 24 24"
                width={15}
                height={15}
                fill="none"
                stroke="currentColor"
                stroke-width="1.75"
                stroke-linecap="round"
                aria-hidden="true"
              >
                <circle cx="11" cy="11" r="6.5" />
                <path d="M20 20l-4.2-4.2" />
              </svg>
              <span class="quick-search-btn-label">Search</span>
            </button>

            <button
              type="button"
              class={
                unreadReleases > 0
                  ? "theme-toggle release-radar-trigger has-unread"
                  : "theme-toggle release-radar-trigger"
              }
              id="open-release-radar-btn"
              title={RELEASE_RADAR_TITLE}
              aria-label={
                unreadReleases > 0
                  ? `Release alerts (${unreadReleases} new)`
                  : "Release alerts"
              }
              onClick={openReleaseRadarModal}
            >
              <svg
                class="release-radar-bell-icon"
                viewBox="0 0 24 24"
                width={15}
                height={15}
                fill="none"
                stroke="currentColor"
                stroke-width="1.65"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M18 8a6 6 0 0 0-12 0c0 7-3 8.5-3 8.5h18s-3-1.5-3-8.5" />
                <path d="M13.73 21a2 2 0 0 1-3.46 0" />
              </svg>
              <span class="release-radar-btn-label">Releases</span>
              <span
                class={
                  unreadReleases > 0
                    ? "badge release-radar-badge"
                    : "badge release-radar-badge hidden"
                }
                id="release-radar-badge"
              >
                {unreadBadgeText}
              </span>
            </button>

            <button
              type="button"
              class="theme-toggle change-req-trigger"
              id="open-change-request-btn"
              title={CHANGE_REQUEST_TITLE}
              aria-label={CHANGE_REQUEST_TITLE}
              onClick={openChangeRequestModal}
            >
              <span aria-hidden="true">✎</span>
              <span id="change-request-btn-label">Wish List</span>
            </button>

            <button
              type="button"
              class="theme-toggle"
              id="theme-toggle-btn"
              title="Switch between Paper and Night Reading mode"
              aria-label="Toggle dark mode"
              onClick={() => {
                cycleTheme();
              }}
            >
              <span id="theme-toggle-icon" aria-hidden="true">
                {isDark ? "☀" : "☾"}
              </span>
              <span id="theme-toggle-label">{isDark ? "Paper" : "Night"}</span>
            </button>
          </div>
        </div>
      </div>
    </header>
  );
}

export default Header;
