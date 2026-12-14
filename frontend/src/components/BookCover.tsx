/**
 * Reusable book cover with a graceful cloth-jacket fallback.
 *
 * Mirrors the legacy cover markup in `app/static/app.js`:
 * - Dust Jacket (swipe) covers use `.dj-cover-frame` + `buildJacketCoverHtml`,
 *   falling back to `buildClothJacketHtml` either when there is no URL or when
 *   the image errors / decodes as a broken 1×1 pixel.
 * - Recommendation cards use `.cover-wrap`, shelf cards `.shelf-thumb`, and
 *   the book detail sheet `.bd-cover-wrap`; those keep their legacy text
 *   fallback unless `fallback="cloth"` is requested.
 *
 * `clothThemeFor(title)` is shared with the swipe view, so a given title always
 * gets the same cloth colour everywhere in the app.
 */

import type { CSSProperties, TargetedMouseEvent } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";

import { clothThemeFor } from "../lib/format";

export type BookCoverVariant = "card" | "jacket" | "shelf" | "hero";
export type BookCoverFallback = "cloth" | "text";

export interface BookCoverProps {
  title: string;
  author?: string | null;
  coverUrl?: string | null;
  /** Which legacy wrapper class to render. Defaults to `"card"`. */
  variant?: BookCoverVariant;
  /**
   * What to paint when there is no cover (or the image fails). Defaults to
   * `"cloth"` for the dust-jacket variant and `"text"` everywhere else.
   */
  fallback?: BookCoverFallback;
  /** Extra classes merged onto the wrapper (e.g. `shelf-thumb-clickable`). */
  className?: string;
  alt?: string;
  titleAttr?: string;
  loading?: "lazy" | "eager";
  style?: CSSProperties;
  onClick?: (event: TargetedMouseEvent<HTMLDivElement>) => void;
}

const VARIANT_CLASS: Record<BookCoverVariant, string> = {
  card: "cover-wrap",
  jacket: "dj-cover-frame",
  shelf: "shelf-thumb",
  hero: "bd-cover-wrap",
};

const DEFAULT_FALLBACK: Record<BookCoverVariant, BookCoverFallback> = {
  card: "text",
  jacket: "cloth",
  shelf: "text",
  hero: "text",
};

function nonEmpty(value: string | null | undefined): string {
  return typeof value === "string" ? value.trim() : "";
}

/**
 * Route external `http://` / `https://` cover URLs through FOIR's local disk
 * cache proxy (`/api/cover-cache?url=...`) while leaving relative `/api/...`,
 * `/static/...`, and inline URLs untouched.
 */
export function cachedCoverUrl(url: string | null | undefined): string {
  const trimmed = nonEmpty(url);
  if (!trimmed) return "";
  if (/^https?:\/\//i.test(trimmed)) {
    return `/api/cover-cache?url=${encodeURIComponent(trimmed)}`;
  }
  return trimmed;
}

/**
 * Defensive display cleanup for messy imported author names (e.g. Calibre /
 * EPUB / Goodreads exports):
 * - Strips bracketed duplicates like `Kate Meader [Meader, Kate]` → `Kate Meader`
 * - Cleans repeated reversed-name pairs like `Saman, Julie, Saman, J.` → `Julie Saman`
 * - Drops duplicate semicolon/comma-repeated author entries and `(Author)` tags
 */
export function cleanAuthorDisplay(raw: string | null | undefined): string {
  let text = nonEmpty(raw).replace(/\s+/g, " ");
  if (!text) return "";

  // Strip bracketed alternate/sort names when a primary name remains outside.
  const withoutBrackets = text.replace(/\s*\[[^\]]*\]/g, "").replace(/\s+/g, " ").trim();
  if (withoutBrackets) {
    text = withoutBrackets;
  }

  // Strip trailing "(Author)" / "(Goodreads Author)" markers.
  text = text.replace(/\s*\((?:goodreads\s+)?author\)/gi, "").trim();

  // Deduplicate semicolon-separated duplicates (e.g. "Maas, Sarah J.; Maas, Sarah J.").
  if (text.includes(";")) {
    const seen = new Set<string>();
    const unique: string[] = [];
    for (const part of text.split(";")) {
      const cleaned = part.trim();
      if (!cleaned) continue;
      const key = cleaned.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      unique.push(cleaned);
    }
    if (unique.length) text = unique.join(" & ");
  }

  // Handle comma-separated duplicates & repeated "Last, First, Last, F." forms.
  if (text.includes(",")) {
    const parts = text
      .split(",")
      .map((part) => part.trim())
      .filter(Boolean);

    // Pattern: "Saman, Julie, Saman, J." -> "Julie Saman"
    if (
      parts.length === 4 &&
      !parts[0].includes(" ") &&
      parts[0].toLowerCase() === parts[2].toLowerCase()
    ) {
      const first = parts[1].length >= parts[3].length ? parts[1] : parts[3];
      text = `${first} ${parts[0]}`.replace(/\s+/g, " ").trim();
    } else if (parts.length >= 2) {
      const seen = new Set<string>();
      const unique: string[] = [];
      for (const part of parts) {
        const key = part.toLowerCase();
        if (seen.has(key)) continue;
        seen.add(key);
        unique.push(part);
      }
      text = unique.join(", ");
    }
  }

  return text.replace(/[\s,;]+$/, "").trim();
}

export function BookCover({
  title,
  author,
  coverUrl,
  variant = "card",
  fallback,
  className,
  alt,
  titleAttr,
  loading = "lazy",
  style,
  onClick,
}: BookCoverProps) {
  const url = cachedCoverUrl(coverUrl);
  const mode = fallback ?? DEFAULT_FALLBACK[variant];

  /* Remember exactly which URL failed / loaded so a later, different cover retries. */
  const [brokenUrl, setBrokenUrl] = useState<string | null>(null);
  const [loadedUrl, setLoadedUrl] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const hasImage = Boolean(url) && brokenUrl !== url;
  const isLoaded = hasImage && loadedUrl === url;
  const isLoading = hasImage && !isLoaded;

  useEffect(() => {
    const img = imgRef.current;
    if (!img || !url || !hasImage || !img.complete) return;
    // Some servers answer with a 1×1 placeholder instead of a 404.
    if (img.naturalWidth <= 1) {
      setBrokenUrl(url);
    } else {
      setLoadedUrl(url);
    }
  }, [url, hasImage]);

  const wrapperClass = [
    VARIANT_CLASS[variant],
    isLoading ? "book-cover-loading" : "",
    className,
  ]
    .filter(Boolean)
    .join(" ");

  /* `.dj-cloth` and `.book-cover-shimmer` are absolutely positioned; some
     legacy wrappers (e.g. the book-detail cover) may not be positioned by CSS. */
  const wrapperStyle: CSSProperties | undefined =
    isLoading || (!hasImage && mode === "cloth")
      ? { position: "relative", ...style }
      : style;

  const displayAuthor = cleanAuthorDisplay(author);

  const cloth = (
    <div class={`dj-cloth ${clothThemeFor(title)}`}>
      <span class="dj-cloth-mark" aria-hidden="true">
        ✦
      </span>
      <span class="dj-cloth-title">{title || "Untitled"}</span>
      <span class="dj-cloth-author">{displayAuthor || "Unknown"}</span>
    </div>
  );

  const textFallback = <span>{title || "Untitled"}</span>;

  return (
    <div class={wrapperClass} style={wrapperStyle} title={titleAttr} onClick={onClick}>
      {hasImage ? (
        <>
          {isLoading ? <div class="book-cover-shimmer" aria-hidden="true" /> : null}
          <img
            ref={imgRef}
            class={isLoaded ? "book-cover-img is-loaded" : "book-cover-img"}
            src={url}
            alt={alt ?? title}
            loading={loading}
            data-fallback-cloth={mode === "cloth" ? "1" : undefined}
            onError={() => setBrokenUrl(url)}
            onLoad={(event) => {
              if (event.currentTarget.naturalWidth <= 1) {
                setBrokenUrl(url);
              } else {
                setLoadedUrl(url);
              }
            }}
          />
        </>
      ) : mode === "cloth" ? (
        cloth
      ) : (
        textFallback
      )}
    </div>
  );
}

export default BookCover;
