/**
 * Shared link-source button (BorrowBox live availability + optional one-click
 * Borrow/Reserve, indyreads, Libby, Kindle Store) rendered on recommendation
 * cards, search hits, EPUB grab rows, and the Book Detail modal.
 */

import { useState } from "preact/hooks";

import apiClient from "../api/client";
import type {
  AcsmFulfillResult,
  BorrowBoxLoanActionResult,
  SourceOption,
} from "../api/types";
import { readerSettings, showToast } from "../state/app";

export interface SourceLinkButtonProps {
  source: SourceOption;
}

function errorText(err: unknown, fallback: string): string {
  if (err instanceof Error && err.message) return err.message;
  if (typeof err === "string" && err.trim()) return err;
  return fallback;
}

export function SourceLinkButton({ source }: SourceLinkButtonProps) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<BorrowBoxLoanActionResult | null>(null);
  const [fulfillBusy, setFulfillBusy] = useState(false);
  const [fulfilled, setFulfilled] = useState<AcsmFulfillResult | null>(null);

  const isBorrowBox = source.source_id === "borrowbox";
  const isAvailable =
    isBorrowBox && source.label.toLowerCase().includes("available");
  const isOnLoan = isBorrowBox && !isAvailable && Boolean(source.file_id);
  const isLocalLibrary = isBorrowBox || source.source_id === "indyreads";
  const canActDirectly =
    isBorrowBox &&
    Boolean(source.file_id) &&
    Boolean(readerSettings.value?.borrowbox_account_configured);

  const classes = ["btn", "btn-secondary", "btn-sm"];
  if (isAvailable || result?.action === "loan") {
    classes.push("source-link-available");
  } else if (isLocalLibrary) {
    classes.push("source-link-library");
  }

  async function handleBorrowOrReserve(): Promise<void> {
    if (busy || !source.file_id) return;
    setBusy(true);
    try {
      const res = isAvailable
        ? await apiClient.borrowbox.borrow(source.file_id)
        : await apiClient.borrowbox.reserve(source.file_id);
      setResult(res);
      showToast(
        res.message ||
          (isAvailable ? "Borrowed on BorrowBox!" : "Reserved on BorrowBox!"),
      );
    } catch (err) {
      showToast(
        errorText(
          err,
          isAvailable
            ? "Could not borrow this title on BorrowBox."
            : "Could not reserve this title on BorrowBox.",
        ),
        true,
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleFulfillLoan(): Promise<void> {
    if (fulfillBusy || !result?.loan_id) return;
    setFulfillBusy(true);
    try {
      const res = await apiClient.borrowbox.fulfill(result.loan_id, {
        saveToLibrary: true,
        shelf: "currently-reading",
      });
      setFulfilled(res);
      showToast(res.message || `Fulfilled "${res.title}"!`);
    } catch (err) {
      showToast(errorText(err, "Could not fulfill BorrowBox eBook."), true);
    } finally {
      setFulfillBusy(false);
    }
  }

  const linkEl = (
    <a
      class={classes.join(" ")}
      href={source.url}
      target="_blank"
      rel="noopener noreferrer"
      title={source.details || undefined}
      data-source-id={source.source_id}
    >
      {isAvailable ? "✓ " : null}
      {source.label} ↗
    </a>
  );

  if (!canActDirectly) {
    return linkEl;
  }

  const isEbook = source.format === "ebook";

  return (
    <span class="source-borrowbox-group" data-product-id={source.file_id}>
      {linkEl}
      {result ? (
        <>
          <span
            class="btn btn-secondary btn-sm source-borrowbox-done"
            title={result.message || undefined}
          >
            {result.action === "loan"
              ? result.due_label
                ? `✓ Borrowed · due ${result.due_label}`
                : "✓ Borrowed"
              : "✓ Reserved"}
          </span>
          {result.action === "loan" && result.loan_id && isEbook ? (
            <>
              {readerSettings.value?.acsm_authorized ? (
                fulfilled ? (
                  <a
                    class="btn btn-primary btn-sm"
                    href={fulfilled.download_url}
                    download={fulfilled.filename}
                  >
                    ↓ Download {fulfilled.format.toUpperCase()}
                  </a>
                ) : (
                  <button
                    type="button"
                    class="btn btn-primary btn-sm"
                    disabled={fulfillBusy}
                    title="Fulfill this BorrowBox loan directly into an EPUB/PDF using your ACSM activation"
                    onClick={() => void handleFulfillLoan()}
                  >
                    {fulfillBusy ? "Fulfilling…" : "Fulfill eBook"}
                  </button>
                )
              ) : null}
              <a
                class="btn btn-secondary btn-sm source-link-library"
                href={apiClient.borrowbox.acsmUrl(result.loan_id)}
                download
                title="Download unmodified Adobe Digital Editions (.acsm) license ticket"
              >
                ↓ .acsm
              </a>
            </>
          ) : null}
        </>
      ) : (
        <button
          type="button"
          class={
            isAvailable
              ? "btn btn-primary btn-sm source-borrowbox-act"
              : "btn btn-secondary btn-sm source-borrowbox-act"
          }
          disabled={busy}
          title={
            isAvailable
              ? "Borrow this title directly on your BorrowBox library card"
              : isOnLoan
                ? "Place a hold / reservation on your BorrowBox library card"
                : undefined
          }
          onClick={() => void handleBorrowOrReserve()}
        >
          {busy
            ? isAvailable
              ? "Borrowing…"
              : "Reserving…"
            : isAvailable
              ? "Borrow"
              : "Reserve"}
        </button>
      )}
    </span>
  );
}

export default SourceLinkButton;
