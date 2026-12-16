/**
 * Compact, dismissible E-Ink banner inviting browser visitors to install FOIR
 * as a Home Screen app.
 *
 * - Automatically hidden once FOIR runs in standalone PWA mode.
 * - On Android / Desktop Chromium when `beforeinstallprompt` is ready, offers
 *   a 1-tap "Install App" button.
 * - On iOS (or browsers without `beforeinstallprompt`), opens the tailored
 *   step-by-step InstallAppModal.
 */

import { useState } from "preact/hooks";

import {
  canNativeInstall,
  detectPwaPlatform,
  dismissInstallBanner,
  installBannerDismissed,
  openInstallModal,
  pwaInstalled,
  triggerNativeInstall,
} from "../lib/pwa";
import { showToast } from "../state/app";
import { InstallAppIcon } from "./PwaInstallSteps";

export function InstallAppBanner() {
  const [installing, setInstalling] = useState(false);

  const installed = pwaInstalled.value;
  const dismissed = installBannerDismissed.value;
  const nativeReady = canNativeInstall.value;
  const platform = detectPwaPlatform();

  // Only show on mobile browsers or when the browser explicitly supports 1-tap install.
  if (installed || dismissed || (!platform.isMobile && !nativeReady)) {
    return null;
  }

  const handleAction = async () => {
    if (nativeReady) {
      setInstalling(true);
      const outcome = await triggerNativeInstall();
      setInstalling(false);
      if (outcome === "accepted") {
        showToast("FOIR is installing to your Home Screen!");
      } else if (outcome === "unavailable") {
        openInstallModal();
      }
      return;
    }
    openInstallModal();
  };

  const title = platform.isInAppBrowser
    ? `Open in ${platform.os === "ios" ? "Safari" : "Chrome"} to install FOIR`
    : "Install FOIR on your Home Screen";

  const subtitle = nativeReady
    ? "One tap for a full-screen reading room."
    : platform.os === "ios"
      ? "Opens full-screen like a native iPhone app."
      : "Full-screen reading room, right from your Home Screen.";

  return (
    <aside
      class="pwa-install-banner"
      id="pwa-install-banner"
      aria-label="Install FOIR app"
    >
      <div class="pwa-banner-brand" aria-hidden="true">
        <img src="/static/icon-192.png" alt="" width={34} height={34} />
      </div>
      <div class="pwa-banner-copy">
        <strong class="pwa-banner-title">{title}</strong>
        <span class="pwa-banner-sub">{subtitle}</span>
      </div>
      <div class="pwa-banner-actions">
        <button
          type="button"
          class="btn btn-primary btn-sm"
          disabled={installing}
          onClick={() => void handleAction()}
        >
          <InstallAppIcon />
          <span>
            {installing
              ? "Installing…"
              : nativeReady
                ? "Install"
                : "How to install"}
          </span>
        </button>
        <button
          type="button"
          class="icon-btn pwa-banner-dismiss"
          title="Dismiss (always available in Preferences)"
          aria-label="Dismiss install banner"
          onClick={() => {
            dismissInstallBanner();
            showToast("You can install FOIR anytime from Preferences.");
          }}
        >
          ×
        </button>
      </div>
    </aside>
  );
}

export default InstallAppBanner;
