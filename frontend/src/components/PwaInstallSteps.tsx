/**
 * OS- and browser-aware PWA installation steps shared by the main reader app
 * (InstallAppModal + Preferences) and the `/pair` onboarding screen.
 */

import { useState } from "preact/hooks";

import {
  canNativeInstall,
  detectPwaPlatform,
  type PwaPlatformInfo,
} from "../lib/pwa";

export function ShareIcon() {
  return (
    <svg
      class="pwa-inline-icon"
      viewBox="0 0 24 24"
      width={15}
      height={15}
      fill="none"
      stroke="currentColor"
      stroke-width="1.9"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <path d="M12 3v12" />
      <path d="M7.5 7.5 12 3l4.5 4.5" />
      <path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7" />
    </svg>
  );
}

export function PlusSquareIcon() {
  return (
    <svg
      class="pwa-inline-icon"
      viewBox="0 0 24 24"
      width={15}
      height={15}
      fill="none"
      stroke="currentColor"
      stroke-width="1.9"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <rect x="3.5" y="3.5" width="17" height="17" rx="3.5" />
      <path d="M12 8v8M8 12h8" />
    </svg>
  );
}

export function MoreVertIcon() {
  return (
    <svg
      class="pwa-inline-icon"
      viewBox="0 0 24 24"
      width={15}
      height={15}
      fill="currentColor"
      aria-hidden="true"
    >
      <circle cx="12" cy="5.5" r="1.7" />
      <circle cx="12" cy="12" r="1.7" />
      <circle cx="12" cy="18.5" r="1.7" />
    </svg>
  );
}

export function InstallAppIcon() {
  return (
    <svg
      class="pwa-inline-icon"
      viewBox="0 0 24 24"
      width={16}
      height={16}
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
      stroke-linecap="round"
      stroke-linejoin="round"
      aria-hidden="true"
    >
      <rect x="6" y="2.5" width="12" height="19" rx="2.5" />
      <path d="M12 7.5v6M9.5 11l2.5 2.5L14.5 11" />
      <path d="M10.5 18h3" />
    </svg>
  );
}

export interface PwaInstallStepsProps {
  /** Where the steps are shown: main reader app or `/pair` onboarding. */
  context: "app" | "pair";
  /** Optional prefilled pairing code (shown in `/pair` step copy). */
  pairingCode?: string;
  /** Invoked when the user clicks the 1-tap native install button. */
  onNativeInstall?: () => Promise<void> | void;
  /** True while the native install dialog is open. */
  nativeInstalling?: boolean;
  /** Override platform detection (useful for previews/tests). */
  platformOverride?: PwaPlatformInfo;
}

export function PwaInstallSteps({
  context,
  pairingCode,
  onNativeInstall,
  nativeInstalling = false,
  platformOverride,
}: PwaInstallStepsProps) {
  const platform = platformOverride ?? detectPwaPlatform();
  const nativeReady = canNativeInstall.value;
  const [linkCopied, setLinkCopied] = useState(false);

  const handleCopyUrl = async () => {
    if (typeof window === "undefined" || !navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(window.location.href);
      setLinkCopied(true);
      window.setTimeout(() => setLinkCopied(false), 2200);
    } catch {
      // Ignore clipboard permission denials.
    }
  };

  // 1. One-tap native install (Android Chrome / Edge / Desktop Chromium)
  if (nativeReady) {
    return (
      <div class="pwa-install-native stack">
        <p class="pwa-step-lead">
          {context === "pair"
            ? "Add FOIR to your Home Screen with one tap for a full-screen reading room (no browser bars)."
            : "Install FOIR directly to your Home Screen for a full-screen, distraction-free reading room."}
        </p>
        <div class="pwa-native-actions">
          <button
            type="button"
            class="btn btn-primary"
            disabled={nativeInstalling}
            onClick={() => void onNativeInstall?.()}
          >
            <InstallAppIcon />
            <span>{nativeInstalling ? "Opening installer…" : "Install FOIR App"}</span>
          </button>
        </div>
        {context === "pair" ? (
          <p class="pwa-step-note">
            On Android, your session carries over automatically — you can install now or
            pair first and install right after.
          </p>
        ) : null}
      </div>
    );
  }

  // 2. In-app webviews (Messages, WhatsApp, Messenger, Instagram, etc.)
  if (platform.isInAppBrowser) {
    const targetBrowser = platform.os === "ios" ? "Safari" : "Chrome";
    return (
      <div class="pwa-steps-wrap stack">
        <div class="pwa-inapp-callout" role="note">
          <strong>Open in {targetBrowser} first</strong>
          <p>
            You&apos;re viewing this link inside another app&apos;s built-in browser, which
            hides the <strong>Add to Home Screen</strong> option.
          </p>
        </div>
        <ol class="pwa-step-list">
          <li>
            <span class="pwa-step-num" aria-hidden="true">1</span>
            <span>
              {platform.os === "ios" ? (
                <>
                  Tap the <strong>Safari</strong> compass icon (usually bottom-right) or{" "}
                  <span class="pwa-pill">⋯</span> → <strong>Open in Safari</strong>.
                </>
              ) : (
                <>
                  Tap <span class="pwa-pill"><MoreVertIcon /> Menu</span> in the top-right
                  corner → <strong>Open in {targetBrowser}</strong>.
                </>
              )}
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">2</span>
            <span>
              {platform.os === "ios" ? (
                <>
                  In Safari, tap{" "}
                  <span class="pwa-pill">
                    <ShareIcon /> Share
                  </span>{" "}
                  → <strong>scroll down</strong> → tap{" "}
                  <span class="pwa-pill">
                    <PlusSquareIcon /> Add to Home Screen
                  </span>
                  .
                </>
              ) : (
                <>
                  In {targetBrowser}, tap <strong>Install FOIR App</strong> or{" "}
                  <span class="pwa-pill"><MoreVertIcon /></span> →{" "}
                  <strong>Install app</strong>.
                </>
              )}
            </span>
          </li>
        </ol>
        <div class="pwa-copy-link-row">
          <button
            type="button"
            class="btn btn-secondary btn-sm"
            onClick={() => void handleCopyUrl()}
          >
            {linkCopied ? "✓ Link copied — paste in " + targetBrowser : "Copy page link"}
          </button>
        </div>
      </div>
    );
  }

  // 3. iPhone / iPad Safari
  if (platform.os === "ios" && platform.browser === "safari") {
    return (
      <div class="pwa-steps-wrap stack">
        <ol class="pwa-step-list">
          <li>
            <span class="pwa-step-num" aria-hidden="true">1</span>
            <span>
              Tap Safari&apos;s{" "}
              <span class="pwa-pill">
                <ShareIcon /> Share
              </span>{" "}
              button at the bottom of the screen{" "}
              <span class="pwa-step-hint">
                (on iPad it&apos;s top-right; if you see <span class="pwa-pill">⋯</span>,
                tap it first)
              </span>
              .
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">2</span>
            <span>
              <strong>Scroll down</strong> the Share menu and tap{" "}
              <span class="pwa-pill">
                <PlusSquareIcon /> Add to Home Screen
              </span>
              .
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">3</span>
            <span>
              {context === "pair" && pairingCode ? (
                <>
                  Tap <strong>Add</strong> in the top-right corner, then open the new{" "}
                  <strong>FOIR</strong> icon on your Home Screen and enter{" "}
                  <code class="pair-inline-code">{pairingCode}</code>.
                </>
              ) : context === "pair" ? (
                <>
                  Tap <strong>Add</strong> in the top-right corner, then open the new{" "}
                  <strong>FOIR</strong> icon on your Home Screen to enter your pairing code.
                </>
              ) : (
                <>
                  Tap <strong>Add</strong> in the top-right corner. FOIR will appear on
                  your Home Screen like a regular app.
                </>
              )}
            </span>
          </li>
        </ol>
      </div>
    );
  }

  // 4. iOS Chrome / Edge / Firefox
  if (platform.os === "ios") {
    return (
      <div class="pwa-steps-wrap stack">
        <ol class="pwa-step-list">
          <li>
            <span class="pwa-step-num" aria-hidden="true">1</span>
            <span>
              Tap the{" "}
              <span class="pwa-pill">
                <ShareIcon /> Share
              </span>{" "}
              button in the top-right address bar.
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">2</span>
            <span>
              <strong>Scroll down</strong> and tap{" "}
              <span class="pwa-pill">
                <PlusSquareIcon /> Add to Home Screen
              </span>{" "}
              → <strong>Add</strong>.
            </span>
          </li>
          {context === "pair" ? (
            <li>
              <span class="pwa-step-num" aria-hidden="true">3</span>
              <span>
                Open the new <strong>FOIR</strong> icon on your Home Screen
                {pairingCode ? (
                  <>
                    {" "}
                    and enter <code class="pair-inline-code">{pairingCode}</code>
                  </>
                ) : (
                  " to enter your pairing code"
                )}
                .
              </span>
            </li>
          ) : null}
        </ol>
        <p class="pwa-step-note">
          Don&apos;t see <em>Add to Home Screen</em>? Open this link in{" "}
          <strong>Safari</strong> instead.
        </p>
      </div>
    );
  }

  // 5. Android browsers (fallback when beforeinstallprompt hasn't fired)
  if (platform.os === "android") {
    return (
      <div class="pwa-steps-wrap stack">
        <ol class="pwa-step-list">
          <li>
            <span class="pwa-step-num" aria-hidden="true">1</span>
            <span>
              Tap the browser menu{" "}
              <span class="pwa-pill">
                <MoreVertIcon /> {platform.browser === "android-samsung" ? "≡" : ""}
              </span>{" "}
              in the {platform.browser === "android-samsung" ? "bottom-right" : "top-right"}{" "}
              corner.
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">2</span>
            <span>
              Tap <strong>Install app</strong> or <strong>Add to Home screen</strong>.
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">3</span>
            <span>
              Tap <strong>Install</strong> — FOIR will appear on your Home Screen like a
              native app.
            </span>
          </li>
        </ol>
      </div>
    );
  }

  // 6. Desktop browsers
  if (platform.browser === "desktop-safari") {
    return (
      <div class="pwa-steps-wrap stack">
        <ol class="pwa-step-list">
          <li>
            <span class="pwa-step-num" aria-hidden="true">1</span>
            <span>
              In Safari&apos;s menu bar, choose <strong>File → Add to Dock…</strong> (or
              click the{" "}
              <span class="pwa-pill">
                <ShareIcon /> Share
              </span>{" "}
              button → <strong>Add to Dock</strong>).
            </span>
          </li>
          <li>
            <span class="pwa-step-num" aria-hidden="true">2</span>
            <span>
              Click <strong>Add</strong> to keep FOIR in your Dock as a standalone reading
              window.
            </span>
          </li>
        </ol>
      </div>
    );
  }

  return (
    <div class="pwa-steps-wrap stack">
      <ol class="pwa-step-list">
        <li>
          <span class="pwa-step-num" aria-hidden="true">1</span>
          <span>
            Look for the <strong>Install</strong> icon on the right side of your
            browser&apos;s address bar, or open the browser menu{" "}
            <span class="pwa-pill">
              <MoreVertIcon />
            </span>{" "}
            → <strong>Save and share → Install page as app</strong>.
          </span>
        </li>
        <li>
          <span class="pwa-step-num" aria-hidden="true">2</span>
          <span>
            Confirm <strong>Install</strong> to open FOIR in its own clean window.
          </span>
        </li>
      </ol>
    </div>
  );
}

export default PwaInstallSteps;
