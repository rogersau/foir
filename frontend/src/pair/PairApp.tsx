/**
 * FOIR Pair Device page.
 *
 * A Preact + TypeScript port of `app/static/pair.html`: one-time pairing code
 * entry (auto-formatted, optionally prefilled from `?code=`), optional device
 * name, and a redirect back to the reader on success.
 */

import { useEffect, useRef, useState } from "preact/hooks";

import { apiClient } from "../api/client";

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

function isStandalonePwa(): boolean {
  if (typeof window === "undefined") return false;
  const displayStandalone =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(display-mode: standalone)").matches;
  const iosStandalone = Boolean(
    (window.navigator as Navigator & { standalone?: boolean }).standalone,
  );
  return displayStandalone || iosStandalone;
}

function isMobileBrowser(): boolean {
  if (typeof window === "undefined") return false;
  const coarseOrNarrow =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(max-width: 820px), (pointer: coarse)").matches;
  const uaMobile = /iPhone|iPad|iPod|Android/i.test(window.navigator.userAgent || "");
  return coarseOrNarrow || uaMobile;
}

function ShareIcon() {
  return (
    <svg
      class="pair-share-icon"
      viewBox="0 0 24 24"
      width={15}
      height={15}
      fill="none"
      stroke="currentColor"
      stroke-width="1.8"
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

export function PairApp() {
  const [prefilledCode] = useState(initialCode);
  const [code, setCode] = useState(prefilledCode);
  const [deviceName, setDeviceName] = useState("");
  const [pairing, setPairing] = useState(false);
  const [copied, setCopied] = useState(false);
  const [banner, setBanner] = useState<PairBanner | null>(null);
  const codeInputRef = useRef<HTMLInputElement>(null);

  const standalone = isStandalonePwa();
  const showMobilePwaWarning = !standalone && isMobileBrowser();
  const hasPrefilledCode = Boolean(prefilledCode);

  useEffect(() => {
    // Avoid popping the mobile keyboard over the Home Screen tip when ?code= is prefilled.
    if (!showMobilePwaWarning || !hasPrefilledCode) {
      codeInputRef.current?.focus();
    }
  }, [showMobilePwaWarning, hasPrefilledCode]);

  const handleCopyCode = async () => {
    const value = code.trim();
    if (!value || typeof navigator === "undefined" || !navigator.clipboard?.writeText) {
      return;
    }
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      // Clipboard blocked — the user can still copy directly from the input.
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
          Enter the one-time pairing code to unlock FOIR on this device. You'll stay signed
          in automatically — no passwords to remember.
        </p>

        {showMobilePwaWarning ? (
          <div class="pair-tip pair-tip-warn" role="note">
            <div class="pair-tip-warn-head">
              <strong>Add to Home Screen before pairing</strong>
              {hasPrefilledCode && code.trim() ? (
                <button
                  type="button"
                  class="link-btn pair-copy-btn"
                  onClick={() => void handleCopyCode()}
                >
                  {copied ? "✓ Copied" : "Copy code"}
                </button>
              ) : null}
            </div>
            <p style={{ margin: "0.3rem 0 0" }}>
              {hasPrefilledCode ? (
                <>
                  This pairing code is <strong>single-use</strong>. On iPhone, tap Safari's{" "}
                  <span class="pair-share-pill">
                    <ShareIcon /> Share
                  </span>{" "}
                  button → <strong>Add to Home Screen</strong> <em>before</em> tapping{" "}
                  <strong>Pair Device</strong>, then open the FOIR icon and enter{" "}
                  <code class="pair-inline-code">{code.trim() || prefilledCode}</code> there —
                  otherwise it will only unlock Safari instead of your Home Screen app.
                </>
              ) : (
                <>
                  On iPhone, tap Safari's{" "}
                  <span class="pair-share-pill">
                    <ShareIcon /> Share
                  </span>{" "}
                  button → <strong>Add to Home Screen</strong> <em>before</em> tapping{" "}
                  <strong>Pair Device</strong>, then open the FOIR icon to enter your
                  single-use code so your Home Screen app stays paired instead of only Safari.
                </>
              )}
            </p>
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

        <form id="pair-form" class="stack" style={{ marginTop: "0.5rem" }} onSubmit={handleSubmit}>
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

          <button type="submit" id="pair-submit" class="btn btn-primary btn-lg" disabled={pairing}>
            {pairing ? "Pairing…" : "Pair Device"}
          </button>
        </form>

        {!showMobilePwaWarning ? (
          <div class="pair-tip">
            {standalone ? (
              <>
                <strong>Home Screen app ready:</strong> Enter your one-time code above and
                this app will stay paired automatically for a full year.
              </>
            ) : (
              <>
                <strong>Phone tip:</strong> On iPhone, tap Safari's{" "}
                <span class="pair-share-pill">
                  <ShareIcon /> Share
                </span>{" "}
                button → <strong>Add to Home Screen</strong> before tapping{" "}
                <strong>Pair Device</strong>, then open the FOIR icon and enter the single-use
                code there so your Home Screen app stays paired for a full year.
              </>
            )}
          </div>
        ) : null}
      </section>
    </main>
  );
}

export default PairApp;
