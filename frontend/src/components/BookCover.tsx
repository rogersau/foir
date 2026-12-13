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
  const url = nonEmpty(coverUrl);
  const mode = fallback ?? DEFAULT_FALLBACK[variant];

  /* Remember exactly which URL failed so a later, different cover retries. */
  const [brokenUrl, setBrokenUrl] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const hasImage = Boolean(url) && brokenUrl !== url;

  useEffect(() => {
    const img = imgRef.current;
    if (!img || !url || !hasImage || !img.complete) return;
    // Some servers answer with a 1×1 placeholder instead of a 404.
    if (img.naturalWidth <= 1) setBrokenUrl(url);
  }, [url, hasImage]);

  const wrapperClass = [VARIANT_CLASS[variant], className]
    .filter(Boolean)
    .join(" ");

  /* `.dj-cloth` is absolutely positioned; some legacy wrappers (e.g. the
     book-detail cover) are not positioned by CSS, so anchor it locally. */
  const wrapperStyle: CSSProperties | undefined =
    !hasImage && mode === "cloth"
      ? { position: "relative", ...style }
      : style;

  const cloth = (
    <div class={`dj-cloth ${clothThemeFor(title)}`}>
      <span class="dj-cloth-mark" aria-hidden="true">
        ✦
      </span>
      <span class="dj-cloth-title">{title || "Untitled"}</span>
      <span class="dj-cloth-author">{author || "Unknown"}</span>
    </div>
  );

  const textFallback = <span>{title || "Untitled"}</span>;

  return (
    <div class={wrapperClass} style={wrapperStyle} title={titleAttr} onClick={onClick}>
      {hasImage ? (
        <img
          ref={imgRef}
          src={url}
          alt={alt ?? title}
          loading={loading}
          data-fallback-cloth={mode === "cloth" ? "1" : undefined}
          onError={() => setBrokenUrl(url)}
          onLoad={(event) => {
            if (event.currentTarget.naturalWidth <= 1) setBrokenUrl(url);
          }}
        />
      ) : mode === "cloth" ? (
        cloth
      ) : (
        textFallback
      )}
    </div>
  );
}

export default BookCover;
