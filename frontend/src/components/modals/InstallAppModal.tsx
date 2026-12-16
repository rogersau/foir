/**
 * "Install FOIR as an App" walkthrough modal.
 *
 * Shows tailored OS/browser install steps (with 1-tap native install when
 * Chromium's `beforeinstallprompt` is available) plus an iOS Home Screen
 * pairing-code generator so an already-signed-in Safari reader can move to
 * the Home Screen app without asking an admin for a fresh code.
 */

import { useEffect, useState } from "preact/hooks";

import apiClient from "../../api/client";
import type { PairCodeResponse } from "../../api/types";
import {
  closeInstallModal,
  detectPwaPlatform,
  installModalOpen,
  triggerNativeInstall,
} from "../../lib/pwa";
import { showToast } from "../../state/app";
import { PwaInstallSteps } from "../PwaInstallSteps";

export function InstallAppModal() {
  const open = installModalOpen.value;
  const platform = detectPwaPlatform();

  const [installing, setInstalling] = useState(false);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [codeBusy, setCodeBusy] = useState(false);
  const [selfCode, setSelfCode] = useState<PairCodeResponse | null>(null);
  const [codeError, setCodeError] = useState("");
  const [copied, setCopied] = useState(false);

  // Close on Escape
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeInstallModal();
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open]);

  // Check whether device auth is active so iOS users know if they'll need a code
  useEffect(() => {
    if (!open || platform.os !== "ios") return;
    let cancelled = false;
    apiClient.auth
      .status()
      .then((status) => {
        if (!cancelled) setAuthEnabled(Boolean(status.auth_enabled));
      })
      .catch(() => {
        // Non-critical — omit the transfer-code block if status fails.
      });
    return () => {
      cancelled = true;
    };
  }, [open, platform.os]);

  if (!open) return null;

  const handleNativeInstall = async () => {
    setInstalling(true);
    const outcome = await triggerNativeInstall();
    setInstalling(false);
    if (outcome === "accepted") {
      showToast("FOIR is installing to your Home Screen!");
    }
  };

  const handleGenerateCode = async () => {
    setCodeBusy(true);
    setCodeError("");
    try {
      const created = await apiClient.auth.createSelfPairCode("Home Screen app");
      setSelfCode(created);
      setCopied(false);
    } catch (err) {
      setCodeError(
        err instanceof Error && err.message
          ? err.message
          : "Couldn't generate a pairing code right now.",
      );
    } finally {
      setCodeBusy(false);
    }
  };

  const handleCopyCode = async () => {
    if (!selfCode?.code || !navigator.clipboard?.writeText) return;
    try {
      await navigator.clipboard.writeText(selfCode.code);
      setCopied(true);
      showToast("Pairing code copied!");
      window.setTimeout(() => setCopied(false), 2500);
    } catch {
      // User can still copy directly from the displayed code.
    }
  };

  return (
    <div
      class="modal pwa-install-modal"
      id="pwa-install-modal"
      role="dialog"
      aria-modal="true"
      aria-labelledby="pwa-install-modal-title"
    >
      <div class="modal-backdrop" onClick={closeInstallModal} />
      <div class="card modal-card pwa-modal-card stack">
        <div class="pwa-modal-head">
          <div class="pwa-modal-title-row">
            <img
              class="pwa-modal-icon"
              src="/static/icon-192.png"
              alt=""
              width={40}
              height={40}
            />
            <div>
              <p class="eyebrow" style={{ margin: 0 }}>
                Home Screen App
              </p>
              <h3 id="pwa-install-modal-title" style={{ margin: "0.1rem 0 0" }}>
                Install FOIR on This Device
              </h3>
            </div>
          </div>
          <button
            type="button"
            class="icon-btn"
            aria-label="Close install guide"
            onClick={closeInstallModal}
          >
            ×
          </button>
        </div>

        <PwaInstallSteps
          context="app"
          onNativeInstall={handleNativeInstall}
          nativeInstalling={installing}
        />

        {platform.os === "ios" && authEnabled ? (
          <div class="pwa-ios-transfer stack" role="note">
            <div class="pwa-ios-transfer-head">
              <strong>One quick thing for iPhone &amp; iPad</strong>
              <p class="muted small" style={{ margin: "0.2rem 0 0" }}>
                Apple keeps Safari and Home Screen apps in separate logins, so the new
                FOIR icon will ask for a pairing code the first time you open it. Tap
                below to grab a fresh one-time code for yourself before adding to Home
                Screen.
              </p>
            </div>

            {selfCode ? (
              <div class="pwa-self-code-box">
                <code class="pwa-self-code">{selfCode.code}</code>
                <button
                  type="button"
                  class="btn btn-primary btn-sm"
                  onClick={() => void handleCopyCode()}
                >
                  {copied ? "✓ Copied" : "Copy code"}
                </button>
              </div>
            ) : (
              <div>
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  disabled={codeBusy}
                  onClick={() => void handleGenerateCode()}
                >
                  {codeBusy ? "Generating code…" : "Get my Home Screen pairing code"}
                </button>
              </div>
            )}

            {selfCode ? (
              <p class="small muted" style={{ margin: 0 }}>
                Single-use · valid for 15 minutes. Open the new Home Screen icon and
                paste this code to stay signed in for a year.
              </p>
            ) : null}

            {codeError ? (
              <p class="small" style={{ margin: 0, color: "var(--oc-spice, #9b3d28)" }}>
                {codeError}
              </p>
            ) : null}
          </div>
        ) : null}

        <div class="pwa-modal-footer">
          <button
            type="button"
            class="btn btn-ghost btn-sm"
            onClick={closeInstallModal}
          >
            Done
          </button>
        </div>
      </div>
    </div>
  );
}

export default InstallAppModal;
