/**
 * PWA registration and the e-reader status-bar clock.
 */

import { STATUS_CLOCK_INTERVAL_MS } from "./constants";

/** Register FOIR's service worker (quietly ignores unsupported browsers). */
export function registerPwa(): void {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) return;
  navigator.serviceWorker.register("/sw.js").catch(() => {
    // Offline support is a nicety; never block boot on it.
  });
}

/** Format the live status-bar clock exactly like the E-Ink status bar. */
export function formatStatusClock(date: Date = new Date()): string {
  return date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

/**
 * Start ticking the status-bar clock. Returns a cleanup function so a Preact
 * component can stop the interval on unmount.
 */
export function initStatusBar(clock?: HTMLElement | null): () => void {
  const el = clock ?? document.getElementById("status-clock");
  if (!el) return () => undefined;

  const tick = () => {
    el.textContent = formatStatusClock();
  };
  tick();
  const timer = window.setInterval(tick, STATUS_CLOCK_INTERVAL_MS);
  return () => window.clearInterval(timer);
}
