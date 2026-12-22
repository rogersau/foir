/**
 * FOIR Admin Library Health & Auto-Repair Dashboard.
 *
 * Covers five operational diagnostics with one-click repairs:
 * 1. Broken covers (missing URL, missing local file, disallowed host)
 * 2. Duplicate ISBNs (including ISBN-10 <-> ISBN-13 equivalence) & safe merge
 * 3. Series gaps (Hardcover cached + internal numeric gaps) & TBR/Watchlist fix
 * 4. EPUB formatting score trends (SVG trendline + distribution + batch repair)
 * 5. Non-English EPUB audit & one-click English re-grab for removed titles
 */

import { Fragment } from "preact";
import { useCallback, useEffect, useMemo, useState } from "preact/hooks";

import { apiClient } from "../api/client";
import type {
  ActiveNonEnglishEpub,
  AdminLibraryHealthReport,
  AdminUser,
  BrokenCoverItem,
  DuplicateIsbnGroup,
  FormattingFlaggedItem,
  FormattingTrendPoint,
  RemovedNonEnglishTitle,
  SeriesGapGroup,
  SeriesGapMissingBook,
} from "../api/types";

type HealthTab =
  | "overview"
  | "covers"
  | "duplicates"
  | "series"
  | "formatting"
  | "non_english";

interface LibraryHealthPanelProps {
  users: AdminUser[] | null;
  onToast: (msg: string, isError?: boolean) => void;
}

function errorMessage(err: unknown): string {
  if (err instanceof Error && err.message) return err.message;
  return String(err);
}

/** Pure helper computing normalized SVG coordinates for formatting score trend points. */
export function buildTrendChartGeometry(
  points: readonly FormattingTrendPoint[],
  width = 520,
  height = 148,
): {
  polyline: string;
  areaPath: string;
  dots: Array<{ x: number; y: number; point: FormattingTrendPoint }>;
} {
  if (!points.length) {
    return { polyline: "", areaPath: "", dots: [] };
  }
  const padX = 28;
  const padY = 16;
  const plotW = Math.max(10, width - padX * 2);
  const plotH = Math.max(10, height - padY * 2);

  const dots = points.map((point, idx) => {
    const x =
      points.length === 1
        ? padX + plotW / 2
        : padX + (idx / (points.length - 1)) * plotW;
    const clampedScore = Math.max(0, Math.min(100, point.avg_score));
    const y = padY + ((100 - clampedScore) / 100) * plotH;
    return { x: Math.round(x * 10) / 10, y: Math.round(y * 10) / 10, point };
  });

  const polyline = dots.map((d) => `${d.x},${d.y}`).join(" ");
  const bottomY = padY + plotH;
  const areaPath =
    dots.length === 1
      ? `M ${dots[0].x - 18} ${bottomY} L ${dots[0].x - 18} ${dots[0].y} L ${dots[0].x + 18} ${dots[0].y} L ${dots[0].x + 18} ${bottomY} Z`
      : `M ${dots[0].x} ${bottomY} ` +
        dots.map((d) => `L ${d.x} ${d.y}`).join(" ") +
        ` L ${dots[dots.length - 1].x} ${bottomY} Z`;

  return { polyline, areaPath, dots };
}

export function LibraryHealthPanel({ users, onToast }: LibraryHealthPanelProps) {
  const [report, setReport] = useState<AdminLibraryHealthReport | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [auditing, setAuditing] = useState<boolean>(false);
  const [error, setError] = useState<string>("");
  const [selectedUserId, setSelectedUserId] = useState<number | null>(null);
  const [activeTab, setActiveTab] = useState<HealthTab>("overview");

  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [keepSelection, setKeepSelection] = useState<Record<string, number>>({});

  /* Quick-add form for queuing a previously removed non-English title */
  const [newNeTitle, setNewNeTitle] = useState("");
  const [newNeAuthor, setNewNeAuthor] = useState("");
  const [newNeLang, setNewNeLang] = useState("de");

  const loadHealth = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await apiClient.admin.getLibraryHealth({
        userId: selectedUserId,
      });
      setReport(data);
    } catch (err) {
      setError(errorMessage(err));
    } finally {
      setLoading(false);
    }
  }, [selectedUserId]);

  useEffect(() => {
    void loadHealth();
  }, [loadHealth]);

  const handleRunAudit = async (refreshFormatting = false) => {
    if (auditing) return;
    setAuditing(true);
    setError("");
    try {
      const fresh = await apiClient.admin.scanLibraryHealth({
        user_id: selectedUserId,
        refresh_formatting: refreshFormatting,
        scan_language: true,
      });
      setReport(fresh);
      onToast(
        `Health audit complete — score ${fresh.summary.health_score}/100 (${fresh.summary.total_epubs} EPUBs checked).`,
      );
    } catch (err) {
      const msg = errorMessage(err);
      setError(msg);
      onToast(msg, true);
    } finally {
      setAuditing(false);
    }
  };

  /* -------------------- Repair Actions -------------------- */

  const handleRepairCover = async (item?: BrokenCoverItem) => {
    const key = item ? `cover-${item.user_id}-${item.book_id}` : "cover-all";
    setBusyKey(key);
    try {
      const res = await apiClient.admin.repairCovers(
        item
          ? { user_id: item.user_id, book_id: item.book_id, limit: 1 }
          : { user_id: selectedUserId, limit: 25 },
      );
      onToast(
        res.repaired > 0
          ? `Repaired ${res.repaired} of ${res.checked} broken cover${res.checked === 1 ? "" : "s"}.`
          : "No replacement cover found from EPUB or catalog.",
        res.repaired === 0,
      );
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleMergeDuplicate = async (group: DuplicateIsbnGroup) => {
    const gKey = `${group.user_id}-${group.isbn}`;
    const keepId = keepSelection[gKey] ?? group.suggested_keep_book_id;
    const mergeIds = group.books
      .map((b) => b.book_id)
      .filter((id) => id !== keepId);
    if (!mergeIds.length) return;
    setBusyKey(`dup-${gKey}`);
    try {
      const res = await apiClient.admin.mergeDuplicateIsbns({
        user_id: group.user_id,
        keep_book_id: keepId,
        merge_book_ids: mergeIds,
      });
      onToast(
        `Merged ${res.merged_count} duplicate record${res.merged_count === 1 ? "" : "s"} for ISBN ${group.isbn}.`,
      );
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRepairSeriesGap = async (
    group: SeriesGapGroup,
    missing: SeriesGapMissingBook,
    action: "tbr" | "watchlist",
  ) => {
    const key = `gap-${group.user_id}-${group.series_name}-${missing.title}-${action}`;
    setBusyKey(key);
    try {
      const res = await apiClient.admin.repairSeriesGap({
        user_id: group.user_id,
        series_name: group.series_name,
        title: missing.title,
        author: group.author,
        position: missing.position,
        series_id: group.series_id,
        isbn: missing.isbn,
        cover_url: missing.cover_url,
        action,
      });
      onToast(
        action === "watchlist"
          ? `Added "${res.title}" to Watch List for auto-download.`
          : res.linked_shared_epub
            ? `Added "${res.title}" to TBR and linked its Shared Library EPUB!`
            : `Added "${res.title}" to TBR.`,
      );
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRepairFormatting = async (item?: FormattingFlaggedItem) => {
    const key = item ? `fmt-${item.user_id}-${item.book_id}` : "fmt-all";
    setBusyKey(key);
    try {
      const res = await apiClient.admin.repairFormatting(
        item
          ? { user_id: item.user_id, book_id: item.book_id, limit: 1 }
          : { user_id: selectedUserId, limit: 25 },
      );
      if (res.repaired > 0) {
        const first = res.results[0];
        onToast(
          item && first
            ? `Repaired "${first.title}": ${first.before_score} → ${first.after_score}/100.`
            : `Auto-repaired ${res.repaired} of ${res.checked} EPUBs!`,
        );
      } else {
        onToast("No automated reflow changes could improve this file.", true);
      }
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleQuarantineActiveNonEnglish = async (item: ActiveNonEnglishEpub) => {
    const key = `quarantine-${item.user_id}-${item.book_id}`;
    setBusyKey(key);
    try {
      await apiClient.admin.recordNonEnglishTitle({
        user_id: item.user_id,
        book_id: item.book_id,
        title: item.title,
        author: item.author,
        isbn: item.isbn,
        detected_language: item.detected_language,
        reason: item.reason,
        quarantine_epub: true,
      });
      onToast(
        `Removed non-English EPUB for "${item.title}" and queued it for English re-grab.`,
      );
      await handleRunAudit(false);
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleRegrabEnglish = async (item: RemovedNonEnglishTitle) => {
    const key = `regrab-${item.id}`;
    setBusyKey(key);
    try {
      const res = await apiClient.admin.regrabNonEnglishTitle(item.id);
      onToast(res.message, !res.success);
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleDismissNonEnglish = async (item: RemovedNonEnglishTitle) => {
    const key = `dismiss-${item.id}`;
    setBusyKey(key);
    try {
      await apiClient.admin.dismissNonEnglishTitle(item.id);
      onToast(`Dismissed "${item.title}".`);
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const handleQueueNonEnglishTitle = async (event: Event) => {
    event.preventDefault();
    if (!newNeTitle.trim()) return;
    setBusyKey("queue-ne");
    try {
      await apiClient.admin.recordNonEnglishTitle({
        user_id: selectedUserId ?? (users?.[0]?.id || 1),
        title: newNeTitle.trim(),
        author: newNeAuthor.trim(),
        detected_language: newNeLang.trim() || "foreign",
        reason: "Removed non-English title queued for English re-grab.",
      });
      setNewNeTitle("");
      setNewNeAuthor("");
      onToast("Queued title for one-click English re-grab.");
      await loadHealth();
    } catch (err) {
      onToast(errorMessage(err), true);
    } finally {
      setBusyKey(null);
    }
  };

  const trendGeo = useMemo(
    () => buildTrendChartGeometry(report?.formatting.trends ?? []),
    [report?.formatting.trends],
  );

  const summary = report?.summary;
  const fmt = report?.formatting;

  const fmtTotalScored = Math.max(
    1,
    (fmt?.ok_count ?? 0) + (fmt?.warning_count ?? 0) + (fmt?.poor_count ?? 0),
  );

  return (
    <section
      id="admin-library-health-panel"
      class="card stack health-dashboard-card"
      style={{ marginBottom: "1.5rem" }}
    >
      <div class="row-between health-header-row">
        <div>
          <div class="eyebrow">Diagnostics · Auto-Repair</div>
          <h3>Library Health &amp; Auto-Repair</h3>
          <p class="muted small" style={{ margin: "0.25rem 0 0" }}>
            Broken covers, duplicate ISBNs, series gaps, EPUB formatting score trends, and
            one-click English re-grab for removed non-English titles.
          </p>
        </div>
        <div class="health-header-controls">
          {users && users.length > 1 ? (
            <select
              id="health-reader-filter"
              aria-label="Filter library health by reader"
              value={selectedUserId === null ? "" : String(selectedUserId)}
              onChange={(event) => {
                const v = Number(event.currentTarget.value);
                setSelectedUserId(Number.isFinite(v) && v > 0 ? v : null);
              }}
            >
              <option value="">All Readers</option>
              {users.map((u) => (
                <option key={u.id} value={String(u.id)}>
                  {u.display_name}
                </option>
              ))}
            </select>
          ) : null}

          <button
            type="button"
            id="health-run-audit-btn"
            class="btn btn-primary btn-sm"
            disabled={auditing || loading}
            onClick={() => void handleRunAudit(false)}
          >
            {auditing ? "Auditing…" : "↻ Run Health & Language Audit"}
          </button>
        </div>
      </div>

      {error ? <div class="banner banner-error">{error}</div> : null}

      {loading && !report ? (
        <p class="small muted">Inspecting library health across shelves…</p>
      ) : report && summary && fmt ? (
        <Fragment>
          {/* 6 KPI Summary Cards */}
          <div class="health-kpi-grid" id="health-kpi-grid">
            <button
              type="button"
              class={`health-kpi-tile${activeTab === "overview" ? " active" : ""}`}
              onClick={() => setActiveTab("overview")}
            >
              <span class="health-kpi-val">{summary.health_score}</span>
              <span class="health-kpi-lbl">Health Score / 100</span>
            </button>

            <button
              type="button"
              class={`health-kpi-tile${activeTab === "covers" ? " active" : ""}${summary.broken_covers_count > 0 ? " has-alert" : ""}`}
              onClick={() => setActiveTab("covers")}
            >
              <span class="health-kpi-val">{summary.broken_covers_count}</span>
              <span class="health-kpi-lbl">Broken Covers</span>
            </button>

            <button
              type="button"
              class={`health-kpi-tile${activeTab === "duplicates" ? " active" : ""}${summary.duplicate_isbn_groups_count > 0 ? " has-alert" : ""}`}
              onClick={() => setActiveTab("duplicates")}
            >
              <span class="health-kpi-val">{summary.duplicate_isbn_groups_count}</span>
              <span class="health-kpi-lbl">Duplicate ISBNs</span>
            </button>

            <button
              type="button"
              class={`health-kpi-tile${activeTab === "series" ? " active" : ""}${summary.series_gaps_count > 0 ? " has-alert" : ""}`}
              onClick={() => setActiveTab("series")}
            >
              <span class="health-kpi-val">{summary.series_gaps_count}</span>
              <span class="health-kpi-lbl">Series Gaps</span>
            </button>

            <button
              type="button"
              class={`health-kpi-tile${activeTab === "formatting" ? " active" : ""}${summary.formatting_flagged_count > 0 ? " has-alert" : ""}`}
              onClick={() => setActiveTab("formatting")}
            >
              <span class="health-kpi-val">
                {summary.avg_formatting_score !== null
                  ? `${summary.avg_formatting_score}`
                  : "—"}
              </span>
              <span class="health-kpi-lbl">Avg EPUB Score</span>
            </button>

            <button
              type="button"
              class={`health-kpi-tile${activeTab === "non_english" ? " active" : ""}${summary.pending_non_english_count + summary.active_non_english_count > 0 ? " has-alert" : ""}`}
              onClick={() => setActiveTab("non_english")}
            >
              <span class="health-kpi-val">
                {summary.pending_non_english_count + summary.active_non_english_count}
              </span>
              <span class="health-kpi-lbl">Non-English Queue</span>
            </button>
          </div>

          {/* Formatting Score Trends (always visible on Overview or Formatting tab) */}
          {activeTab === "overview" || activeTab === "formatting" ? (
            <div class="health-section" id="health-formatting-section">
              <div class="row-between">
                <div>
                  <div class="field-label">EPUB Formatting Score Trends</div>
                  <p class="small muted" style={{ margin: "0.2rem 0 0" }}>
                    {fmt.scored_epubs} of {fmt.total_epubs} EPUBs scored ·{" "}
                    <strong>{fmt.ok_count}</strong> clean ·{" "}
                    <strong>{fmt.warning_count}</strong> warnings ·{" "}
                    <strong>{fmt.poor_count}</strong> poor
                    {fmt.unscanned_epubs > 0 ? ` · ${fmt.unscanned_epubs} unscanned` : ""}
                  </p>
                </div>
                <div class="health-action-row">
                  {fmt.repairable_count > 0 ? (
                    <button
                      type="button"
                      id="health-repair-all-fmt-btn"
                      class="btn btn-primary btn-sm"
                      disabled={busyKey !== null}
                      onClick={() => void handleRepairFormatting()}
                    >
                      {busyKey === "fmt-all"
                        ? "Repairing…"
                        : `✦ Auto-Repair All (${fmt.repairable_count})`}
                    </button>
                  ) : null}
                  <button
                    type="button"
                    class="btn btn-secondary btn-sm"
                    disabled={auditing}
                    onClick={() => void handleRunAudit(true)}
                  >
                    Re-scan All EPUBs
                  </button>
                </div>
              </div>

              {/* Distribution Bar */}
              {fmt.scored_epubs > 0 ? (
                <div class="health-dist-bar" aria-label="EPUB formatting status distribution">
                  <div
                    class="health-dist-seg ok"
                    style={{ width: `${(fmt.ok_count / fmtTotalScored) * 100}%` }}
                    title={`Clean: ${fmt.ok_count}`}
                  />
                  <div
                    class="health-dist-seg warn"
                    style={{ width: `${(fmt.warning_count / fmtTotalScored) * 100}%` }}
                    title={`Warning: ${fmt.warning_count}`}
                  />
                  <div
                    class="health-dist-seg poor"
                    style={{ width: `${(fmt.poor_count / fmtTotalScored) * 100}%` }}
                    title={`Poor: ${fmt.poor_count}`}
                  />
                </div>
              ) : null}

              {/* SVG Trend Chart */}
              {fmt.trends.length > 0 ? (
                <div class="health-trend-wrap">
                  <svg
                    class="health-trend-svg"
                    viewBox="0 0 520 148"
                    role="img"
                    aria-label="EPUB formatting score trend chart"
                  >
                    {[25, 50, 75, 100].map((mark) => {
                      const y = 16 + ((100 - mark) / 100) * 116;
                      return (
                        <g key={mark}>
                          <line
                            x1="28"
                            y1={y}
                            x2="492"
                            y2={y}
                            class="health-trend-grid"
                          />
                          <text x="4" y={y + 3} class="health-trend-axis">
                            {mark}
                          </text>
                        </g>
                      );
                    })}
                    {trendGeo.areaPath ? (
                      <path d={trendGeo.areaPath} class="health-trend-area" />
                    ) : null}
                    {trendGeo.polyline ? (
                      <polyline
                        points={trendGeo.polyline}
                        class="health-trend-line"
                        fill="none"
                      />
                    ) : null}
                    {trendGeo.dots.map((d) => (
                      <circle
                        key={d.point.date}
                        cx={d.x}
                        cy={d.y}
                        r={d.point.repair_count > 0 ? 4.5 : 3.2}
                        class={
                          d.point.repair_count > 0
                            ? "health-trend-dot repaired"
                            : "health-trend-dot"
                        }
                      >
                        <title>
                          {`${d.point.date}: Avg ${d.point.avg_score}/100 (${d.point.sample_count} samples${d.point.repair_count > 0 ? `, ${d.point.repair_count} repaired` : ""})`}
                        </title>
                      </circle>
                    ))}
                  </svg>
                  <div class="health-trend-dates">
                    <span>{fmt.trends[0]?.date}</span>
                    <span>
                      Latest avg: <strong>{fmt.trends[fmt.trends.length - 1]?.avg_score}/100</strong>
                    </span>
                    <span>{fmt.trends[fmt.trends.length - 1]?.date}</span>
                  </div>
                </div>
              ) : (
                <p class="small muted">
                  Run a Health Audit once EPUBs are saved to start tracking formatting score
                  trends.
                </p>
              )}

              {fmt.recent_repairs.length > 0 ? (
                <div class="health-recent-repairs">
                  <div class="field-label" style={{ marginBottom: "0.35rem" }}>
                    Recent Auto-Repair Gains
                  </div>
                  <div class="health-repair-chips">
                    {fmt.recent_repairs.slice(0, 6).map((r, idx) => (
                      <span key={`${r.book_id}-${idx}`} class="health-repair-chip">
                        <strong>{r.book_title || `Book #${r.book_id}`}</strong>:{" "}
                        {r.before_score} → {r.after_score}
                        {r.delta > 0 ? ` (+${r.delta})` : ""}
                      </span>
                    ))}
                  </div>
                </div>
              ) : null}

              {fmt.flagged.length > 0 ? (
                <div class="health-list">
                  {fmt.flagged.slice(0, activeTab === "formatting" ? 50 : 6).map((item) => {
                    const bKey = `fmt-${item.user_id}-${item.book_id}`;
                    return (
                      <div class="source-tile health-row" key={bKey}>
                        <div class="health-row-main">
                          <div class="health-row-title">
                            <strong>{item.title}</strong>
                            <span class={`health-pill status-${item.status}`}>
                              {item.score}/100 · {item.status}
                            </span>
                            {item.user_name ? (
                              <span class="reader-badge">{item.user_name}</span>
                            ) : null}
                          </div>
                          <div class="small muted">
                            {item.issues.join(" · ") || "Formatting defects detected."}
                          </div>
                        </div>
                        <div class="health-row-actions">
                          {item.repairable ? (
                            <button
                              type="button"
                              class="btn btn-primary btn-sm"
                              disabled={busyKey !== null}
                              onClick={() => void handleRepairFormatting(item)}
                            >
                              {busyKey === bKey ? "Repairing…" : "✦ Auto-Repair"}
                            </button>
                          ) : (
                            <span class="small muted">Manual replace needed</span>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : null}
            </div>
          ) : null}

          {/* Broken Covers */}
          {activeTab === "overview" || activeTab === "covers" ? (
            <div class="health-section" id="health-covers-section">
              <div class="row-between">
                <div>
                  <div class="field-label">
                    Broken &amp; Missing Covers ({report.broken_covers.length})
                  </div>
                  <p class="small muted" style={{ margin: "0.2rem 0 0" }}>
                    Extracts embedded EPUB artwork first, then verifies clean catalog covers.
                  </p>
                </div>
                {report.broken_covers.length > 0 ? (
                  <button
                    type="button"
                    id="health-repair-all-covers-btn"
                    class="btn btn-primary btn-sm"
                    disabled={busyKey !== null}
                    onClick={() => void handleRepairCover()}
                  >
                    {busyKey === "cover-all"
                      ? "Fixing covers…"
                      : `✦ Auto-Fix Covers (${Math.min(25, report.broken_covers.length)})`}
                  </button>
                ) : null}
              </div>

              {report.broken_covers.length === 0 ? (
                <p class="small muted">✓ Every book has a valid cover reference.</p>
              ) : (
                <div class="health-list">
                  {report.broken_covers
                    .slice(0, activeTab === "covers" ? 60 : 6)
                    .map((item) => {
                      const bKey = `cover-${item.user_id}-${item.book_id}`;
                      return (
                        <div class="source-tile health-row" key={bKey}>
                          <div class="health-row-main">
                            <div class="health-row-title">
                              <strong>{item.title}</strong>
                              <span class="small muted">{item.author}</span>
                              <span class="health-pill status-warning">
                                {item.issue_type.replace(/_/g, " ")}
                              </span>
                              {item.has_epub ? (
                                <span class="reader-badge primary">EPUB available</span>
                              ) : null}
                            </div>
                            <div class="small muted">
                              {item.user_name} · {item.detail}
                            </div>
                          </div>
                          <div class="health-row-actions">
                            <button
                              type="button"
                              class="btn btn-secondary btn-sm"
                              disabled={busyKey !== null}
                              onClick={() => void handleRepairCover(item)}
                            >
                              {busyKey === bKey ? "Fixing…" : "Fix Cover"}
                            </button>
                          </div>
                        </div>
                      );
                    })}
                </div>
              )}
            </div>
          ) : null}

          {/* Duplicate ISBNs */}
          {activeTab === "overview" || activeTab === "duplicates" ? (
            <div class="health-section" id="health-duplicates-section">
              <div class="field-label">
                Duplicate ISBNs ({report.duplicate_isbns.length} group
                {report.duplicate_isbns.length === 1 ? "" : "s"})
              </div>
              {report.duplicate_isbns.length === 0 ? (
                <p class="small muted">✓ No duplicate ISBN records found.</p>
              ) : (
                <div class="health-list">
                  {report.duplicate_isbns.map((group) => {
                    const gKey = `${group.user_id}-${group.isbn}`;
                    const selectedKeep =
                      keepSelection[gKey] ?? group.suggested_keep_book_id;
                    return (
                      <div class="source-tile stack" key={gKey} style={{ gap: "0.55rem" }}>
                        <div class="row-between">
                          <div class="health-row-title">
                            <strong>ISBN {group.isbn}</strong>
                            <span class="reader-badge">{group.user_name}</span>
                            <span class="small muted">
                              {group.books.length} copies
                            </span>
                          </div>
                          <button
                            type="button"
                            class="btn btn-primary btn-sm"
                            disabled={busyKey !== null}
                            onClick={() => void handleMergeDuplicate(group)}
                          >
                            {busyKey === `dup-${gKey}`
                              ? "Merging…"
                              : "Merge Into Selected Keeper"}
                          </button>
                        </div>

                        <div class="health-dup-options">
                          {group.books.map((b) => (
                            <label key={b.book_id} class="health-dup-option">
                              <input
                                type="radio"
                                name={`keep-${gKey}`}
                                checked={selectedKeep === b.book_id}
                                onChange={() =>
                                  setKeepSelection((prev) => ({
                                    ...prev,
                                    [gKey]: b.book_id,
                                  }))
                                }
                              />
                              <span>
                                <strong>{b.title}</strong> ({b.shelf}
                                {b.rating ? `, ${b.rating}★` : ""}
                                {b.has_epub ? ", has EPUB" : ""}
                                {b.book_id === group.suggested_keep_book_id
                                  ? " · recommended keeper"
                                  : ""}
                                )
                              </span>
                            </label>
                          ))}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          ) : null}

          {/* Series Gaps */}
          {activeTab === "overview" || activeTab === "series" ? (
            <div class="health-section" id="health-series-section">
              <div class="field-label">
                Series Gaps ({report.series_gaps.length} series ·{" "}
                {summary.series_gaps_count} missing books)
              </div>
              {report.series_gaps.length === 0 ? (
                <p class="small muted">✓ No missing series installments detected.</p>
              ) : (
                <div class="health-list">
                  {report.series_gaps
                    .slice(0, activeTab === "series" ? 50 : 5)
                    .map((group) => (
                      <div
                        class="source-tile stack"
                        key={`${group.user_id}-${group.series_name}`}
                        style={{ gap: "0.5rem" }}
                      >
                        <div class="row-between">
                          <div class="health-row-title">
                            <strong>{group.series_name}</strong>
                            {group.author ? (
                              <span class="small muted">by {group.author}</span>
                            ) : null}
                            <span class="reader-badge">{group.user_name}</span>
                          </div>
                          <span class="small muted">
                            {group.owned_count} owned · {group.missing_count} missing
                          </span>
                        </div>

                        <div class="health-gap-books">
                          {group.missing_books.map((mb) => {
                            const tbrKey = `gap-${group.user_id}-${group.series_name}-${mb.title}-tbr`;
                            const wlKey = `gap-${group.user_id}-${group.series_name}-${mb.title}-watchlist`;
                            return (
                              <div class="health-gap-row" key={`${mb.position}-${mb.title}`}>
                                <span>
                                  {mb.position !== null ? `#${mb.position} ` : ""}
                                  <strong>{mb.title}</strong>
                                  {mb.in_shared_library ? (
                                    <span class="reader-badge primary" style={{ marginLeft: "0.4rem" }}>
                                      In Shared Library
                                    </span>
                                  ) : null}
                                  {mb.on_watchlist ? (
                                    <span class="reader-badge" style={{ marginLeft: "0.4rem" }}>
                                      Watching
                                    </span>
                                  ) : null}
                                </span>
                                <div class="health-row-actions">
                                  <button
                                    type="button"
                                    class="btn btn-secondary btn-sm"
                                    disabled={busyKey !== null}
                                    onClick={() =>
                                      void handleRepairSeriesGap(group, mb, "tbr")
                                    }
                                  >
                                    {busyKey === tbrKey ? "Adding…" : "+ TBR"}
                                  </button>
                                  {!mb.on_watchlist ? (
                                    <button
                                      type="button"
                                      class="btn btn-ghost btn-sm"
                                      disabled={busyKey !== null}
                                      onClick={() =>
                                        void handleRepairSeriesGap(group, mb, "watchlist")
                                      }
                                    >
                                      {busyKey === wlKey ? "…" : "+ Watch"}
                                    </button>
                                  ) : null}
                                </div>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    ))}
                </div>
              )}
            </div>
          ) : null}

          {/* Non-English Titles & One-Click English Re-grab */}
          {activeTab === "overview" || activeTab === "non_english" ? (
            <div class="health-section" id="health-non-english-section">
              <div class="row-between">
                <div>
                  <div class="field-label">
                    Non-English Titles &amp; One-Click English Re-grab
                  </div>
                  <p class="small muted" style={{ margin: "0.2rem 0 0" }}>
                    Quarantine non-English EPUBs and re-grab verified English editions in one
                    click.
                  </p>
                </div>
              </div>

              {report.active_non_english_epubs.length > 0 ? (
                <div class="health-list">
                  {report.active_non_english_epubs.map((item) => {
                    const qKey = `quarantine-${item.user_id}-${item.book_id}`;
                    return (
                      <div class="source-tile health-row" key={qKey}>
                        <div class="health-row-main">
                          <div class="health-row-title">
                            <strong>{item.title}</strong>
                            <span class="health-pill status-poor">
                              Detected: {item.detected_language}
                            </span>
                            <span class="reader-badge">{item.user_name}</span>
                          </div>
                          <div class="small muted">{item.reason}</div>
                        </div>
                        <div class="health-row-actions">
                          <button
                            type="button"
                            class="btn btn-primary btn-sm"
                            disabled={busyKey !== null}
                            onClick={() => void handleQuarantineActiveNonEnglish(item)}
                          >
                            {busyKey === qKey
                              ? "Removing…"
                              : "Remove Foreign & Queue Re-grab"}
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              ) : null}

              {report.non_english_titles.length === 0 ? (
                <p class="small muted">
                  No removed non-English titles currently queued. Run a Health &amp; Language
                  Audit or queue a title below.
                </p>
              ) : (
                <div class="health-list" id="health-non-english-list">
                  {report.non_english_titles.map((item) => {
                    const rKey = `regrab-${item.id}`;
                    const dKey = `dismiss-${item.id}`;
                    return (
                      <div class="source-tile health-row" key={item.id}>
                        <div class="health-row-main">
                          <div class="health-row-title">
                            <strong>{item.title}</strong>
                            {item.author ? (
                              <span class="small muted">by {item.author}</span>
                            ) : null}
                            <span
                              class={`health-pill ${
                                item.status === "regrabbed"
                                  ? "status-ok"
                                  : "status-warning"
                              }`}
                            >
                              {item.status === "regrabbed"
                                ? `✓ Re-grabbed (${item.regrabbed_source || "English"})`
                                : `Pending (${item.detected_language || "non-English"})`}
                            </span>
                            <span class="reader-badge">{item.user_name}</span>
                          </div>
                          <div class="small muted">
                            {item.reason || "Removed non-English edition."}
                          </div>
                        </div>
                        <div class="health-row-actions">
                          {item.status === "pending" ? (
                            <Fragment>
                              <button
                                type="button"
                                class="btn btn-primary btn-sm"
                                disabled={busyKey !== null}
                                onClick={() => void handleRegrabEnglish(item)}
                              >
                                {busyKey === rKey
                                  ? "Re-grabbing…"
                                  : "↻ Re-grab English EPUB"}
                              </button>
                              <button
                                type="button"
                                class="btn btn-ghost btn-sm"
                                disabled={busyKey !== null}
                                onClick={() => void handleDismissNonEnglish(item)}
                              >
                                {busyKey === dKey ? "…" : "Dismiss"}
                              </button>
                            </Fragment>
                          ) : null}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Quick-add removed non-English title */}
              <form
                class="health-ne-add-form"
                onSubmit={(event) => void handleQueueNonEnglishTitle(event)}
              >
                <input
                  type="text"
                  placeholder="Title removed for wrong language…"
                  value={newNeTitle}
                  onInput={(event) => setNewNeTitle(event.currentTarget.value)}
                />
                <input
                  type="text"
                  placeholder="Author (optional)"
                  value={newNeAuthor}
                  onInput={(event) => setNewNeAuthor(event.currentTarget.value)}
                />
                <input
                  type="text"
                  style={{ maxWidth: "110px" }}
                  placeholder="Lang (de/fr)"
                  value={newNeLang}
                  onInput={(event) => setNewNeLang(event.currentTarget.value)}
                />
                <button
                  type="submit"
                  class="btn btn-secondary btn-sm"
                  disabled={busyKey !== null || !newNeTitle.trim()}
                >
                  + Queue Re-grab
                </button>
              </form>
            </div>
          ) : null}
        </Fragment>
      ) : null}
    </section>
  );
}

export default LibraryHealthPanel;
