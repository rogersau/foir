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

export function PairApp() {
  const [code, setCode] = useState(initialCode);
  const [deviceName, setDeviceName] = useState("");
  const [pairing, setPairing] = useState(false);
  const [banner, setBanner] = useState<PairBanner | null>(null);
  const codeInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    codeInputRef.current?.focus();
  }, []);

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
              placeholder="e.g. Sarah's iPhone"
              maxlength={80}
              value={deviceName}
              onInput={(event) => setDeviceName(event.currentTarget.value)}
            />
          </div>

          <button type="submit" id="pair-submit" class="btn btn-primary btn-lg" disabled={pairing}>
            {pairing ? "Pairing…" : "Pair Device"}
          </button>
        </form>

        <div class="pair-tip">
          <strong>Phone tip:</strong> On iPhone or Android, add this page to your{" "}
          <strong>Home Screen</strong> first, then open the FOIR icon and enter the code once
          so your Home Screen app stays paired for a full year.
        </div>
      </section>
    </main>
  );
}

export default PairApp;
