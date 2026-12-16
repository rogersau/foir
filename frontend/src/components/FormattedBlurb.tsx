/**
 * Safe inline Markdown renderer for book blurbs & jacket copy.
 *
 * Book descriptions from Open Library, Hardcover, and Goodreads frequently
 * contain inline Markdown (`**bold**`, `*italic*`, `__bold__`, `_italic_`).
 * This renders those spans as real `<strong>` / `<em>` VNodes without
 * `dangerouslySetInnerHTML`, and strips dangling markers left by truncation.
 */

import { Fragment, type ComponentChildren } from "preact";

const INLINE_MD_RE =
  /(\*\*\*([^\s*](?:[^*]*?[^\s*])?)\*\*\*|___([^\s_](?:[^_]*?[^\s_])?)___|\*\*([^\s*](?:[^*]*?[^\s*])?)\*\*|__([^\s_](?:[^_]*?[^\s_])?)__|\*([^\s*](?:[^*]*?[^\s*])?)\*|(?<![A-Za-z0-9])_([^\s_](?:[^_]*?[^\s_])?)_(?![A-Za-z0-9]))/g;

function normalizeDanglingMarkers(text: string): string {
  // Strip markdown heading prefixes like "### " at line start
  let out = text.replace(/(^|\n)\s*#{1,6}\s+/g, "$1");
  // Remove stray unmatched ** or __ left over from truncated catalog blurbs
  const boldStars = (out.match(/\*\*/g) || []).length;
  if (boldStars % 2 === 1) {
    const idx = out.lastIndexOf("**");
    if (idx !== -1) out = out.slice(0, idx) + out.slice(idx + 2);
  }
  const boldUnderscores = (out.match(/__/g) || []).length;
  if (boldUnderscores % 2 === 1) {
    const idx = out.lastIndexOf("__");
    if (idx !== -1) out = out.slice(0, idx) + out.slice(idx + 2);
  }
  return out;
}

/** Strip inline Markdown markers into clean plain text (for teasers, hooks, etc.). */
export function stripInlineMarkdown(raw: string | null | undefined): string {
  if (!raw) return "";
  let out = normalizeDanglingMarkers(String(raw));
  out = out.replace(
    INLINE_MD_RE,
    (_m, _all, bi1, bi2, b1, b2, i1, i2) => bi1 ?? bi2 ?? b1 ?? b2 ?? i1 ?? i2 ?? "",
  );
  // Strip any stray lone ** left after nested markers
  out = out.replace(/\*\*/g, "").replace(/__/g, "");
  return out.trim();
}

function renderInlineLine(line: string, keyPrefix: string): ComponentChildren[] {
  const nodes: ComponentChildren[] = [];
  INLINE_MD_RE.lastIndex = 0;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let part = 0;

  while ((match = INLINE_MD_RE.exec(line)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(line.slice(lastIndex, match.index));
    }
    const [, , bi1, bi2, b1, b2, i1, i2] = match;
    const key = `${keyPrefix}-${part++}`;
    if (bi1 ?? bi2) {
      nodes.push(
        <strong key={key}>
          <em>{bi1 ?? bi2}</em>
        </strong>,
      );
    } else if (b1 ?? b2) {
      nodes.push(<strong key={key}>{b1 ?? b2}</strong>);
    } else if (i1 ?? i2) {
      nodes.push(<em key={key}>{i1 ?? i2}</em>);
    }
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < line.length) {
    nodes.push(line.slice(lastIndex));
  }
  return nodes;
}

export function FormattedBlurb({ text }: { text: string }) {
  const cleaned = normalizeDanglingMarkers(text || "");
  if (!cleaned) return null;

  const lines = cleaned.split(/\n+/);
  return (
    <Fragment>
      {lines.map((line, idx) => (
        <Fragment key={idx}>
          {idx > 0 ? (
            <Fragment>
              <br />
              <br />
            </Fragment>
          ) : null}
          {renderInlineLine(line, `l${idx}`)}
        </Fragment>
      ))}
    </Fragment>
  );
}

export default FormattedBlurb;
