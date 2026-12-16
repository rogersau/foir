/**
 * PWA registration, install prompt orchestration, platform detection,
 * and the e-reader status-bar clock.
 */

import { computed, signal } from "@preact/signals";

import { STATUS_CLOCK_INTERVAL_MS } from "./constants";

/* ------------------------------------------------------------------ */
/* Types                                                               */
/* ------------------------------------------------------------------ */

export interface BeforeInstallPromptEvent extends Event {
  readonly platforms?: string[];
  readonly userChoice: Promise<{ outcome: "accepted" | "dismissed"; platform: string }>;
  prompt(): Promise<void>;
}

export type PwaOs = "ios" | "android" | "desktop";

export type PwaBrowser =
  | "safari"
  | "ios-chrome"
  | "ios-firefox"
  | "ios-edge"
  | "ios-inapp"
  | "android-chrome"
  | "android-samsung"
  | "android-firefox"
  | "android-inapp"
  | "desktop-chromium"
  | "desktop-safari"
  | "other";

export interface PwaPlatformInfo {
  os: PwaOs;
  browser: PwaBrowser;
  isMobile: boolean;
  isInAppBrowser: boolean;
  isStandalone: boolean;
}

/* ------------------------------------------------------------------ */
/* Standalone & platform detection                                     */
/* ------------------------------------------------------------------ */

const DISMISS_STORAGE_KEY = "foir-pwa-banner-dismissed-v1";

/** True when FOIR is running as an installed Home Screen / standalone PWA. */
export function isStandalonePwa(): boolean {
  if (typeof window === "undefined") return false;
  const displayStandalone =
    typeof window.matchMedia === "function" &&
    (window.matchMedia("(display-mode: standalone)").matches ||
      window.matchMedia("(display-mode: window-controls-overlay)").matches ||
      window.matchMedia("(display-mode: fullscreen)").matches);
  const iosStandalone = Boolean(
    (window.navigator as Navigator & { standalone?: boolean }).standalone,
  );
  return displayStandalone || iosStandalone;
}

/** Detect OS, browser family, and in-app webviews for tailored install guidance. */
export function detectPwaPlatform(): PwaPlatformInfo {
  if (typeof window === "undefined" || typeof navigator === "undefined") {
    return {
      os: "desktop",
      browser: "other",
      isMobile: false,
      isInAppBrowser: false,
      isStandalone: false,
    };
  }

  const ua = navigator.userAgent || "";
  const platform = navigator.platform || "";
  const maxTouchPoints = navigator.maxTouchPoints || 0;

  const isIos =
    /iPhone|iPad|iPod/i.test(ua) ||
    (platform === "MacIntel" && maxTouchPoints > 1);
  const isAndroid = !isIos && /Android/i.test(ua);
  const os: PwaOs = isIos ? "ios" : isAndroid ? "android" : "desktop";

  // Common social / messaging in-app webviews where PWA install is blocked.
  const knownInApp =
    /FBAN|FBAV|FB_IAB|Instagram|Line\/|MicroMessenger|WhatsApp|Snapchat|Twitter|LinkedInApp|Slack|Discord|TikTok|BytedanceWebview|GSA\//i.test(
      ua,
    );

  let browser: PwaBrowser = "other";
  let isInAppBrowser = false;

  if (isIos) {
    if (knownInApp) {
      browser = "ios-inapp";
      isInAppBrowser = true;
    } else if (/CriOS/i.test(ua)) {
      browser = "ios-chrome";
    } else if (/FxiOS/i.test(ua)) {
      browser = "ios-firefox";
    } else if (/EdgiOS/i.test(ua)) {
      browser = "ios-edge";
    } else if (/Safari/i.test(ua) && !/OPiOS|DuckDuckGo/i.test(ua)) {
      browser = "safari";
    } else {
      // WKWebView / Messages / Mail / other embedded iOS webview
      browser = "ios-inapp";
      isInAppBrowser = true;
    }
  } else if (isAndroid) {
    // Android WebView includes `; wv)` in the UA string.
    const isAndroidWebView = /;\s*wv\)/i.test(ua);
    if (knownInApp || isAndroidWebView) {
      browser = "android-inapp";
      isInAppBrowser = true;
    } else if (/SamsungBrowser/i.test(ua)) {
      browser = "android-samsung";
    } else if (/Firefox/i.test(ua)) {
      browser = "android-firefox";
    } else if (/Chrome|CriOS|EdgA/i.test(ua)) {
      browser = "android-chrome";
    } else {
      browser = "other";
    }
  } else {
    if (/Chrome|Chromium|Edg\//i.test(ua) && !/OPR\//i.test(ua)) {
      browser = "desktop-chromium";
    } else if (/Safari/i.test(ua) && !/Chrome|Chromium/i.test(ua)) {
      browser = "desktop-safari";
    } else {
      browser = "other";
    }
  }

  const coarseOrNarrow =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(max-width: 820px), (pointer: coarse)").matches;

  return {
    os,
    browser,
    isMobile: os !== "desktop" || coarseOrNarrow,
    isInAppBrowser,
    isStandalone: isStandalonePwa(),
  };
}

/* ------------------------------------------------------------------ */
/* Reactive PWA install state                                          */
/* ------------------------------------------------------------------ */

function readDismissedState(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(DISMISS_STORAGE_KEY) === "1";
  } catch {
    return false;
  }
}

export const pwaInstalled = signal<boolean>(isStandalonePwa());
export const deferredInstallPrompt = signal<BeforeInstallPromptEvent | null>(null);
export const canNativeInstall = computed<boolean>(
  () => !pwaInstalled.value && deferredInstallPrompt.value !== null,
);
export const installBannerDismissed = signal<boolean>(readDismissedState());
export const installModalOpen = signal<boolean>(false);

let installListenerAttached = false;

/**
 * Listen for Chromium's `beforeinstallprompt`, `appinstalled`, and
 * `display-mode: standalone` changes. Call early on boot (both `/` and `/pair`)
 * so we never miss an early `beforeinstallprompt` event.
 */
export function initPwaInstallListener(): void {
  if (typeof window === "undefined" || installListenerAttached) return;
  installListenerAttached = true;

  pwaInstalled.value = isStandalonePwa();

  window.addEventListener("beforeinstallprompt", (event: Event) => {
    event.preventDefault();
    deferredInstallPrompt.value = event as BeforeInstallPromptEvent;
  });

  window.addEventListener("appinstalled", () => {
    deferredInstallPrompt.value = null;
    pwaInstalled.value = true;
    installModalOpen.value = false;
  });

  if (typeof window.matchMedia === "function") {
    const mq = window.matchMedia("(display-mode: standalone)");
    const syncStandalone = () => {
      if (isStandalonePwa()) {
        pwaInstalled.value = true;
        deferredInstallPrompt.value = null;
      }
    };
    if (typeof mq.addEventListener === "function") {
      mq.addEventListener("change", syncStandalone);
    }
  }
}

/** Trigger the browser's native install dialog when available. */
export async function triggerNativeInstall(): Promise<
  "accepted" | "dismissed" | "unavailable"
> {
  const promptEvent = deferredInstallPrompt.value;
  if (!promptEvent) return "unavailable";

  // A BeforeInstallPromptEvent can only be invoked once.
  deferredInstallPrompt.value = null;

  try {
    await promptEvent.prompt();
    const choice = await promptEvent.userChoice;
    if (choice.outcome === "accepted") {
      pwaInstalled.value = true;
      installModalOpen.value = false;
      return "accepted";
    }
    return "dismissed";
  } catch {
    return "unavailable";
  }
}

export function dismissInstallBanner(): void {
  installBannerDismissed.value = true;
  if (typeof window !== "undefined") {
    try {
      window.localStorage.setItem(DISMISS_STORAGE_KEY, "1");
    } catch {
      // Ignore storage errors (private browsing, etc.).
    }
  }
}

export function openInstallModal(): void {
  installModalOpen.value = true;
}

export function closeInstallModal(): void {
  installModalOpen.value = false;
}

/* ------------------------------------------------------------------ */
/* Service worker & status-bar clock                                   */
/* ------------------------------------------------------------------ */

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
