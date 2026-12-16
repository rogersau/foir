/**
 * FOIR Pair Device page.
 *
 * One-time pairing code entry (auto-formatted, optionally prefilled from
 * `?code=`), optional device name, OS-aware Home Screen PWA install guidance
 * (1-tap install on Android/Chromium, visual steps on iOS Safari & in-app
 * browsers), and a redirect back to the reader on success.
 */

import { useEffect, useRef, useState } from "preact/hooks";

import { apiClient } from "../api/client";
import { PwaInstallSteps, ShareIcon } from "../components/PwaInstallSteps";
import {
  canNativeInstall,
  detectPwaPlatform,
  pwaInstalled,
  triggerNativeInstall,
} from "../lib/pwa";

interface PairBanner {
  msg: string;
  error: boolean;
}

/** Uppercase, keep A-Z/0-9 only, then insert the 4-4 hyphen. */
function formatCode(value: string): string {
  const clean = value
    .toUpperCase()
    .replace(/[^A-Z0-9]/g, "")
    .slice(0, 8);
  return clean.length > 4 ? `${clean.slice(0, 4)}-${clean.slice(4)}` : clean;
}

function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return "Could not pair device.";
}

function initialCode(): string {
  if (typeof window === "undefined") return "";
  const params = new URLSearchParams(window.location.search);
  return formatCode(params.get("code") ?? "");
}

export function PairApp() {
  const [prefilledCode] = useState(initialCode);
  const [code, setCode] = useState(prefilledCode);
  const [deviceName, setDeviceName] = useState("");
  const [pairing, setPairing] = useState(false);
  const [installing, setInstalling] = useState(false);
  const [copied, setCopied] = useState(false);
  const [banner, setBanner] = useState<PairBanner | null>(null);
  const codeInputRef = useRef<HTMLInputElement>(null);

  const platform = detectPwaPlatform();
  const standalone = pwaInstalled.value;
  const nativeReady = canNativeInstall.value;
  const showInstallStep = !standalone && (platform.isMobile || nativeReady);
  const isIosPrePair = !standalone && platform.os === "ios";
  const hasPrefilledCode = Boolean(prefilledCode);
  const activeCode = code.trim() || prefilledCode;

  useEffect(() => {
    // Avoid popping the mobile keyboard over the Home Screen install guide
    // when ?code= is prefilled.
    if (!showInstallStep || !hasPrefilledCode) {
      codeInputRef.current?.focus();
    }
  }, [showInstallStep, hasPrefilledCode]);

  const handleCopyCode = async () => {
    const value = code.trim();
    if (!value || typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
      return;
    }
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2200);
    } catch {
      // Clipboard blocked — the user can still copy directly from the input.
    }
  };

  const handleNativeInstall = async () => {
    setInstalling(true);
    const outcome = await triggerNativeInstall();
    setInstalling(false);
    if (outcome === "accepted") {
      setBanner({
        msg: "FOIR is installing to your Home Screen! You can finish pairing right here.",
        error: false,
      });
    }
  };

  const handleSubmit = async (event: Event) => {
    event.preventDefault();
    const trimmed = code.trim();
    if (!trimmed) return;
    setPairing(true);
    setBanner(null);

    try {
      await apiClient.auth.pair({
        code: trimmed,
        device_name: deviceName.trim(),
      });
      setBanner({ msg: "Device paired! Opening FOIR…", error: false });
      window.location.replace("/");
    } catch (err) {
      setBanner({ msg: errorMessage(err), error: true });
      setPairing(false);
    }
  };

  return (
    <main class="pair-shell">
      <section class="card pair-card stack">
        <div class="pair-header">
          <div class="brand-mark" aria-hidden="true">
            <img src="/static/logo-mark.png?v=2" alt="" width={36} height={36} />
          </div>
          <div>
            <h1 style={{ margin: 0, fontSize: "1.5rem" }}>FOIR</h1>
            <p class="tagline" style={{ margin: 0 }}>
              Pair this device
            </p>
          </div>
        </div>

        <p class="muted small" style={{ margin: 0 }}>
          Enter your one-time pairing code to unlock FOIR on this device. You&apos;ll stay
          signed in automatically — no passwords to remember.
        </p>

        {showInstallStep ? (
          <div class="pair-step-card" role="note">
            <div class="pair-step-head">
              <div>
                <p class="pair-step-eyebrow">
                  {isIosPrePair ? "Step 1 of 2 · Do this first" : "Step 1 · Install App"}
                </p>
                <h2 class="pair-step-title">
                  {nativeReady
                    ? "Install FOIR to your Home Screen"
                    : isIosPrePair
                      ? "Add FOIR to your Home Screen first"
                      : "Add FOIR to your Home Screen"}
                </h2>
              </div>
            </div>

            {isIosPrePair && hasPrefilledCode && activeCode ? (
              <div class="pair-code-pill-row">
                <div>
                  <span class="small muted">Your code: </span>
                  <code class="pair-inline-code">{activeCode}</code>
                </div>
                <button
                  type="button"
                  class="btn btn-secondary btn-sm"
                  onClick={() => void handleCopyCode()}
                >
                  {copied ? "✓ Copied" : "Copy code"}
                </button>
              </div>
            ) : null}

            <PwaInstallSteps
              context="pair"
              pairingCode={activeCode}
              onNativeInstall={handleNativeInstall}
              nativeInstalling={installing}
            />

            {isIosPrePair ? (
              <p class="pwa-step-note" style={{ marginTop: "0.7rem" }}>
                <strong>Why first?</strong> Codes are single-use and iPhone keeps Safari
                and Home Screen apps separate. Copy your code, add FOIR to your Home
                Screen, then open the FOIR icon to pair it there.
              </p>
            ) : null}
          </div>
        ) : null}

        <div
          id="pair-banner"
          class={
            banner
              ? `banner ${banner.error ? "banner-error" : "banner-success"}`
              : "banner hidden"
          }
        >
          {banner?.msg}
        </div>

        <div class={showInstallStep ? "pair-step-divider" : undefined}>
          {showInstallStep ? (
            <p class="pair-step-eyebrow" style={{ marginBottom: "0.55rem" }}>
              {isIosPrePair
                ? "Step 2 of 2 · Enter code (inside the Home Screen app)"
                : "Step 2 · Pair this device"}
            </p>
          ) : null}

          <form
            id="pair-form"
            class="stack"
            style={{ marginTop: showInstallStep ? "0" : "0.5rem" }}
            onSubmit={handleSubmit}
          >
            <div class="field-group">
              <label class="field-label" for="pair-code">
                Pairing Code
              </label>
              <input
                type="text"
                id="pair-code"
                class="pair-code-input"
                placeholder="ABCD-1234"
                autocomplete="one-time-code"
                autocapitalize="characters"
                spellcheck={false}
                maxlength={12}
                required
                ref={codeInputRef}
                value={code}
                onInput={(event) => setCode(formatCode(event.currentTarget.value))}
              />
            </div>

            <div class="field-group">
              <label class="field-label" for="pair-device-name">
                Device Name <span class="muted">(optional)</span>
              </label>
              <input
                type="text"
                id="pair-device-name"
                placeholder="e.g. My iPhone"
                maxlength={80}
                value={deviceName}
                onInput={(event) => setDeviceName(event.currentTarget.value)}
              />
            </div>

            <button
              type="submit"
              id="pair-submit"
              class="btn btn-primary btn-lg"
              disabled={pairing}
            >
              {pairing ? "Pairing…" : "Pair Device"}
            </button>
          </form>
        </div>

        {!showInstallStep ? (
          <div class="pair-tip">
            {standalone ? (
              <>
                <strong>Home Screen app ready:</strong> Enter your one-time code above and
                this app will stay paired automatically for a full year.
              </>
            ) : (
              <>
                <strong>Phone tip:</strong> On iPhone, tap Safari&apos;s{" "}
                <span class="pwa-pill">
                  <ShareIcon /> Share
                </span>{" "}
                button → scroll down → <strong>Add to Home Screen</strong> before pairing,
                then open the FOIR icon and enter your code there. On Android, use Chrome&apos;s{" "}
                <strong>Install app</strong> option.
              </>
            )}
          </div>
        ) : null}
      </section>
    </main>
  );
}

export default PairApp;
