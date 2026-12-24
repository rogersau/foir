/**
 * Typed FOIR API client.
 *
 * Every endpoint used by the legacy `app.js`, `admin.js`, and `pair.html`
 * flows has a typed helper here, plus a few server-only endpoints the
 * Preact rewrite is expected to use (word stats, artwork, training export).
 *
 * Notes:
 * - JSON request bodies are serialised automatically.
 * - `FormData` bodies are passed through untouched so the browser can set
 *   the multipart boundary (never overwrite `Content-Type`).
 * - Blob/download endpoints return the raw `Response` (`books.downloadEpub`,
 *   `sources.fetchEpub`, `admin.exportTrainingData`).
 */

import type {
  AcsmAuthorizeInput,
  AcsmFulfillResult,
  AcsmLinkAccountInput,
  AcsmLoanActionResult,
  AcsmLoansResponse,
  AcsmStatus,
  AddReleaseToTbrResponse,
  AdminAuthResponse,
  AdminChangeRequest,
  AdminCoverRepairResponse,
  AdminDuplicateMergeResponse,
  AdminFormattingRepairResponse,
  AdminLibraryHealthReport,
  AdminNonEnglishRegrabResponse,
  AdminSeriesGapRepairResponse,
  AdminSettings,
  AdminStatus,
  AdminUser,
  AdminUserCreate,
  AdminUserUpdate,
  AuthDevicesResponse,
  AuthStatusResponse,
  Book,
  BookCreate,
  BookEpubQualityResponse,
  BookFilters,
  BookTagCount,
  BookUpdate,
  BorrowBoxLoanActionResult,
  BorrowBoxLoansResponse,
  BorrowBoxStatus,
  BuddyRead,
  BuddyReadCreateInput,
  BuddyReadNote,
  BuddyReadNoteCreateInput,
  BuddyReadUpdateInput,
  CatalogSearchHit,
  ChangeRequest,
  ChangeRequestCreateInput,
  ChangeRequestDiff,
  ChangeRequestFollowUpInput,
  ChangeRequestGitActionResponse,
  ChangeRequestStatus,
  Clipping,
  ClippingResponse,
  DeletedResponse,
  DetectSeriesResult,
  EnrichResult,
  EpubQualityScanResponse,
  EpubRepairResponse,
  FetchEpubParams,
  FriendFavorite,
  GenerateCoverInput,
  GenerateCoverResponse,
  HardcoverStatus,
  HealthResponse,
  HouseholdOverlaps,
  ImportResult,
  KindleSendResult,
  KindleUploadResult,
  LibgenStatus,
  MarkSeenResponse,
  MonitoredSeries,
  MonitoredSeriesCreate,
  MonitoredSeriesUpdate,
  OkResponse,
  PairCodeCreateInput,
  PairCodeResponse,
  PairRedeemInput,
  PairResponse,
  ProfileSummaryResponse,
  ReaderHighlight,
  ReaderHighlightCreate,
  ReaderHighlightUpdate,
  ReaderPackage,
  ReaderSettings,
  ReadingProgress,
  ReadingProgressUpdate,
  Recommendation,
  RecommendationFeedbackInput,
  RecommendationFeedbackResponse,
  RecommendationHistoryItem,
  RecommendationJob,
  RecommendationJobEnvelope,
  RecommendationRequest,
  RecommendationResponse,
  ReleaseAlert,
  ReleaseCheckResponse,
  ReleaseRadarResponse,
  RemovedNonEnglishTitle,
  RevertCoverResponse,
  SavedMood,
  SavedMoodInput,
  SendToKindleRequest,
  SendToKindleResponse,
  SeriesArtBatchResponse,
  SeriesArtResponse,
  SeriesCatalogResponse,
  SeriesOverviewItem,
  SettingsUpdate,
  SharedEpub,
  Shelf,
  SourceInfo,
  SourceOption,
  SwipeDeckRequest,
  SwipeDeckResponse,
  SwipeSynthesizeRequest,
  SwipeSynthesizeResponse,
  SwipeSuperFetchInput,
  SwipeSuperFetchResponse,
  SwipeVoteRecordInput,
  SwipeVoteRecordResponse,
  TbrPickRequest,
  TasteProfilePreferences,
  TasteProfileResponse,
  TropeCounts,
  WatchlistAddSeriesResponse,
  WatchlistCheckResponse,
  WatchlistDownloadNowResponse,
  WatchlistItem,
  WatchlistItemCreate,
  WatchlistItemUpdate,
  WatchlistOverview,
  WatchlistSearchHit,
  WordStatsResponse,
  ZlibCliStatus,
} from "./types";

/* ------------------------------------------------------------------ */
/* Errors & low-level request helpers                                   */
/* ------------------------------------------------------------------ */

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly body: unknown;

  constructor(status: number, message: string, detail: unknown = null, body: unknown = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.body = body;
  }
}

export type QueryPrimitive = string | number | boolean | null | undefined;
export type QueryValue = QueryPrimitive | readonly QueryPrimitive[];

export interface ApiOptions extends Omit<RequestInit, "body"> {
  /** Plain objects are JSON-encoded; FormData/Blob/string bodies pass through. */
  body?: unknown;
  /** Disable the legacy 401 -> `/pair` redirect (e.g. for background polls). */
  redirectOnUnauthorized?: boolean;
}

function buildQuery(params: Record<string, QueryValue>): string {
  const search = new URLSearchParams();
  for (const [key, raw] of Object.entries(params)) {
    if (raw === undefined || raw === null || raw === "") continue;
    if (Array.isArray(raw)) {
      for (const value of raw) {
        if (value === undefined || value === null || value === "") continue;
        search.append(key, String(value));
      }
    } else {
      search.set(key, String(raw));
    }
  }
  const query = search.toString();
  return query ? `?${query}` : "";
}

function isRawBody(value: unknown): value is BodyInit {
  if (typeof value === "string") return true;
  if (typeof FormData !== "undefined" && value instanceof FormData) return true;
  if (typeof URLSearchParams !== "undefined" && value instanceof URLSearchParams) return true;
  if (typeof Blob !== "undefined" && value instanceof Blob) return true;
  if (typeof ArrayBuffer !== "undefined" && value instanceof ArrayBuffer) return true;
  if (typeof ArrayBuffer !== "undefined" && ArrayBuffer.isView(value)) return true;
  return false;
}

function describeDetail(detail: unknown): string | null {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (Array.isArray(detail)) {
    const parts = detail
      .map((item) => {
        if (!item || typeof item !== "object") return "";
        const record = item as Record<string, unknown>;
        if (typeof record.msg === "string") {
          const loc = Array.isArray(record.loc) ? record.loc.join(".") : "";
          return loc ? `${loc}: ${record.msg}` : record.msg;
        }
        return "";
      })
      .filter(Boolean);
    if (parts.length) return parts.join("; ");
  }
  if (detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    if (typeof record.message === "string") return record.message;
    if (typeof record.msg === "string") return record.msg;
  }
  return null;
}

function shouldRedirectOn401(url: string): boolean {
  return !url.startsWith("/api/auth/") && !url.startsWith("/api/admin/");
}

/**
 * Fetch a URL without parsing the body. Throws `ApiError` on non-2xx and
 * applies the legacy 401 -> `/pair` redirect for app endpoints.
 */
export async function apiRaw(url: string, opts: ApiOptions = {}): Promise<Response> {
  const { body, redirectOnUnauthorized = true, headers, ...rest } = opts;
  const finalHeaders = new Headers(headers);

  let finalBody: BodyInit | undefined;
  if (body !== undefined && body !== null) {
    if (isRawBody(body)) {
      finalBody = body;
    } else {
      finalBody = JSON.stringify(body);
      if (!finalHeaders.has("Content-Type")) {
        finalHeaders.set("Content-Type", "application/json");
      }
    }
  }

  const response = await fetch(url, {
    ...rest,
    headers: finalHeaders,
    body: finalBody,
  });

  if (!response.ok) {
    const text = await response.text().catch(() => "");
    let parsed: unknown = null;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      parsed = text;
    }
    const detail =
      parsed && typeof parsed === "object" && "detail" in parsed
        ? (parsed as { detail: unknown }).detail
        : null;

    if (
      response.status === 401 &&
      redirectOnUnauthorized &&
      shouldRedirectOn401(url) &&
      typeof window !== "undefined"
    ) {
      window.location.assign("/pair");
    }

    throw new ApiError(
      response.status,
      describeDetail(detail) ?? `Request failed (${response.status})`,
      detail,
      parsed,
    );
  }

  return response;
}

/** Fetch and parse a JSON endpoint. Empty/204 bodies resolve to `{}`. */
export async function api<T>(url: string, opts: ApiOptions = {}): Promise<T> {
  const response = await apiRaw(url, opts);
  if (response.status === 204 || response.status === 205) {
    return undefined as T;
  }
  const text = await response.text();
  if (!text) return {} as T;
  try {
    return JSON.parse(text) as T;
  } catch {
    return {} as T;
  }
}

/** True for transient 502/503/504 responses (Cloudflare during redeploys). */
export function isGatewayBlip(err: unknown): boolean {
  if (err instanceof ApiError) {
    return err.status === 502 || err.status === 503 || err.status === 504;
  }
  if (err && typeof err === "object" && "message" in err) {
    return /\((502|503|504)\)/.test(String((err as { message: unknown }).message));
  }
  return false;
}

const GATEWAY_RETRY_DELAY_MS = 1500;

/** Retry a long AI request once when a gateway returns 502/503/504. */
export async function apiRetryGatewayBlip<T>(
  url: string,
  opts: ApiOptions = {},
  retries = 1,
): Promise<T> {
  try {
    return await api<T>(url, opts);
  } catch (err) {
    if (!isGatewayBlip(err) || retries <= 0) throw err;
    await new Promise<void>((resolve) => {
      setTimeout(resolve, GATEWAY_RETRY_DELAY_MS);
    });
    return apiRetryGatewayBlip<T>(url, opts, retries - 1);
  }
}

/* ------------------------------------------------------------------ */
/* Small helpers                                                        */
/* ------------------------------------------------------------------ */

function bookPath(bookId: number): string {
  return `/api/books/${encodeURIComponent(String(bookId))}`;
}

function appendFile(form: FormData, field: string, file: File | Blob, fallbackName: string): void {
  if (typeof File !== "undefined" && file instanceof File) {
    form.append(field, file, file.name);
  } else {
    form.append(field, file, fallbackName);
  }
}

export interface EpubUploadProgress {
  /** "uploading" while bytes are in flight; "processing" once sent, while the server works. */
  phase: "uploading" | "processing";
  loaded: number;
  total: number;
}

export interface EpubUploadOptions {
  onProgress?: (progress: EpubUploadProgress) => void;
  signal?: AbortSignal;
}

function xhrError(xhr: XMLHttpRequest): ApiError {
  const text = xhr.responseText || "";
  let parsed: unknown = null;
  try {
    parsed = text ? JSON.parse(text) : null;
  } catch {
    parsed = text;
  }
  const detail =
    parsed && typeof parsed === "object" && "detail" in parsed
      ? (parsed as { detail: unknown }).detail
      : null;
  if (
    xhr.status === 401 &&
    shouldRedirectOn401("/api/import/epubs") &&
    typeof window !== "undefined"
  ) {
    window.location.assign("/pair");
  }
  return new ApiError(
    xhr.status,
    describeDetail(detail) ?? `Request failed (${xhr.status})`,
    detail,
    parsed,
  );
}

/**
 * POST a form via XMLHttpRequest so upload progress is observable (fetch
 * cannot report it). Used for one-EPUB-at-a-time imports so a large batch
 * shows live progress and a single request never spans the whole batch.
 */
function uploadFormWithProgress<T>(
  url: string,
  form: FormData,
  options: EpubUploadOptions = {},
): Promise<T> {
  const { onProgress, signal } = options;
  return new Promise<T>((resolve, reject) => {
    if (signal?.aborted) {
      reject(new DOMException("Aborted", "AbortError"));
      return;
    }
    const xhr = new XMLHttpRequest();
    let settled = false;
    const cleanup = (): void => {
      signal?.removeEventListener("abort", onAbort);
    };
    const succeed = (value: T): void => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve(value);
    };
    const fail = (err: unknown): void => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(err);
    };
    const onAbort = (): void => {
      xhr.abort();
    };

    xhr.open("POST", url);
    xhr.upload.onprogress = (event) => {
      if (!onProgress) return;
      const total = event.total || 0;
      const loaded = event.loaded || 0;
      const phase = total > 0 && loaded >= total ? "processing" : "uploading";
      onProgress({ phase, loaded, total });
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) {
        const text = xhr.responseText || "";
        if (!text) {
          succeed({} as T);
          return;
        }
        try {
          succeed(JSON.parse(text) as T);
        } catch {
          succeed({} as T);
        }
      } else {
        fail(xhrError(xhr));
      }
    };
    xhr.onerror = () =>
      fail(new Error("Network error while uploading. Check your connection and try again."));
    xhr.onabort = () => fail(new DOMException("Aborted", "AbortError"));
    signal?.addEventListener("abort", onAbort, { once: true });
    xhr.send(form);
  });
}

/* ------------------------------------------------------------------ */
/* Endpoint groups                                                      */
/* ------------------------------------------------------------------ */

export const apiClient = {
  health(): Promise<HealthResponse> {
    return api<HealthResponse>("/api/health");
  },

  books: {
    list(filters: BookFilters = {}): Promise<Book[]> {
      return api<Book[]>(
        `/api/books${buildQuery({
          shelf: filters.shelf ?? "all",
          search: filters.search ?? "",
          sort: filters.sort ?? "recent",
          tag: filters.tag ?? "",
          book_format: filters.book_format ?? "",
        })}`,
      );
    },

    create(payload: BookCreate): Promise<Book> {
      return api<Book>("/api/books", { method: "POST", body: payload });
    },

    update(bookId: number, payload: BookUpdate): Promise<Book> {
      return api<Book>(bookPath(bookId), { method: "PATCH", body: payload });
    },

    remove(bookId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(bookPath(bookId), { method: "DELETE" });
    },

    tags(): Promise<BookTagCount[]> {
      return api<BookTagCount[]>("/api/books/tags");
    },

    clippings(bookId: number): Promise<Clipping[]> {
      return api<Clipping[]>(`${bookPath(bookId)}/clippings`);
    },

    /** Raw EPUB download (`/api/books/{id}/epub`). */
    downloadEpub(bookId: number): Promise<Response> {
      return apiRaw(`${bookPath(bookId)}/epub`);
    },

    removeEpub(bookId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(`${bookPath(bookId)}/epub`, { method: "DELETE" });
    },

    sendToKindle(bookId: number): Promise<SendToKindleResponse> {
      return api<SendToKindleResponse>(`${bookPath(bookId)}/send-to-kindle`, {
        method: "POST",
      });
    },

    wordStats(bookId: number): Promise<WordStatsResponse> {
      return api<WordStatsResponse>(`${bookPath(bookId)}/word-stats`);
    },

    refreshWordStats(bookId: number): Promise<WordStatsResponse> {
      return api<WordStatsResponse>(`${bookPath(bookId)}/word-stats/refresh`, {
        method: "POST",
      });
    },

    epubQuality(bookId: number, refresh = false): Promise<BookEpubQualityResponse> {
      return api<BookEpubQualityResponse>(
        `${bookPath(bookId)}/epub/quality${buildQuery({ refresh: refresh ? true : undefined })}`,
      );
    },

    repairEpub(bookId: number): Promise<EpubRepairResponse> {
      return api<EpubRepairResponse>(`${bookPath(bookId)}/epub/repair`, {
        method: "POST",
      });
    },

    scanEpubQuality(refresh = false): Promise<EpubQualityScanResponse> {
      return api<EpubQualityScanResponse>(
        `/api/books/epub-quality/scan${buildQuery({ refresh: refresh ? true : undefined })}`,
        { method: "POST" },
      );
    },

    enrich(limit = 20, retry = false): Promise<EnrichResult> {
      return api<EnrichResult>(
        `/api/books/enrich${buildQuery({ limit, retry: retry ? true : undefined })}`,
        { method: "POST" },
      );
    },

    enrichOne(bookId: number): Promise<Book> {
      return api<Book>(`${bookPath(bookId)}/enrich`, { method: "POST" });
    },

    detectSeries(limit = 25, retry = false): Promise<DetectSeriesResult> {
      return api<DetectSeriesResult>(
        `/api/books/detect-series${buildQuery({
          limit,
          retry: retry ? true : undefined,
        })}`,
        { method: "POST" },
      );
    },

    generateCover(bookId: number, payload: GenerateCoverInput = {}): Promise<GenerateCoverResponse> {
      return api<GenerateCoverResponse>(`${bookPath(bookId)}/generate-cover`, {
        method: "POST",
        body: payload,
      });
    },

    revertCover(bookId: number): Promise<RevertCoverResponse> {
      return api<RevertCoverResponse>(`${bookPath(bookId)}/revert-cover`, {
        method: "POST",
      });
    },
  },

  series: {
    list(shelf = "all"): Promise<SeriesOverviewItem[]> {
      return api<SeriesOverviewItem[]>(`/api/series${buildQuery({ shelf })}`);
    },

    catalog(name: string, seriesId?: number | null): Promise<SeriesCatalogResponse> {
      return api<SeriesCatalogResponse>(
        `/api/series/catalog${buildQuery({ name, series_id: seriesId ?? undefined })}`,
      );
    },

    generateArt(seriesName: string, promptHint = ""): Promise<SeriesArtResponse> {
      return api<SeriesArtResponse>("/api/series/generate-art", {
        method: "POST",
        body: { series_name: seriesName, prompt_hint: promptHint },
      });
    },

    generateArtBatch(limit = 8): Promise<SeriesArtBatchResponse> {
      return api<SeriesArtBatchResponse>(
        `/api/series/generate-art/batch${buildQuery({ limit })}`,
        { method: "POST" },
      );
    },
  },

  catalog: {
    search(query: string, limit = 8): Promise<CatalogSearchHit[]> {
      return api<CatalogSearchHit[]>(
        `/api/catalog/search${buildQuery({ q: query, limit })}`,
      );
    },
  },

  tropes: {
    counts(): Promise<TropeCounts> {
      return api<TropeCounts>("/api/tropes/counts");
    },
  },

  moods: {
    list(): Promise<SavedMood[]> {
      return api<SavedMood[]>("/api/moods");
    },

    create(payload: SavedMoodInput): Promise<SavedMood> {
      return api<SavedMood>("/api/moods", { method: "POST", body: payload });
    },

    remove(moodId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(`/api/moods/${encodeURIComponent(String(moodId))}`, {
        method: "DELETE",
      });
    },
  },

  recommendations: {
    run(payload: RecommendationRequest): Promise<RecommendationResponse> {
      return api<RecommendationResponse>("/api/recommendations", {
        method: "POST",
        body: payload,
      });
    },

    createJob(payload: RecommendationRequest): Promise<RecommendationJob> {
      return apiRetryGatewayBlip<RecommendationJob>("/api/recommendations/jobs", {
        method: "POST",
        body: payload,
      });
    },

    latestJob(): Promise<RecommendationJobEnvelope> {
      return api<RecommendationJobEnvelope>("/api/recommendations/jobs/latest");
    },

    getJob(jobId: string): Promise<RecommendationJob> {
      return api<RecommendationJob>(
        `/api/recommendations/jobs/${encodeURIComponent(jobId)}`,
      );
    },

    cancelJob(jobId: string): Promise<RecommendationJob> {
      return api<RecommendationJob>(
        `/api/recommendations/jobs/${encodeURIComponent(jobId)}/cancel`,
        { method: "POST" },
      );
    },

    feedback(payload: RecommendationFeedbackInput): Promise<RecommendationFeedbackResponse> {
      return api<RecommendationFeedbackResponse>("/api/recommendations/feedback", {
        method: "POST",
        body: payload,
      });
    },

    history(): Promise<RecommendationHistoryItem[]> {
      return api<RecommendationHistoryItem[]>("/api/recommendations/history");
    },

    tbrPick(payload: TbrPickRequest): Promise<RecommendationResponse> {
      return apiRetryGatewayBlip<RecommendationResponse>("/api/tbr/pick", {
        method: "POST",
        body: payload,
      });
    },

    /** Convenience alias for rendering a single history entry's books. */
    fromHistory(item: RecommendationHistoryItem): Recommendation[] {
      return item.response?.recommendations ?? [];
    },
  },

  swipe: {
    deck(payload: SwipeDeckRequest): Promise<SwipeDeckResponse> {
      return apiRetryGatewayBlip<SwipeDeckResponse>("/api/swipe/deck", {
        method: "POST",
        body: payload,
      });
    },

    synthesize(payload: SwipeSynthesizeRequest): Promise<SwipeSynthesizeResponse> {
      return apiRetryGatewayBlip<SwipeSynthesizeResponse>("/api/swipe/synthesize", {
        method: "POST",
        body: payload,
      });
    },

    vote(payload: SwipeVoteRecordInput): Promise<SwipeVoteRecordResponse> {
      return api<SwipeVoteRecordResponse>("/api/swipe/vote", {
        method: "POST",
        body: payload,
      });
    },

    superFetch(payload: SwipeSuperFetchInput): Promise<SwipeSuperFetchResponse> {
      return api<SwipeSuperFetchResponse>("/api/swipe/super-fetch", {
        method: "POST",
        body: payload,
      });
    },
  },

  friends: {
    favorites(
      options: { includeRead?: boolean; limit?: number } = {},
    ): Promise<FriendFavorite[]> {
      return api<FriendFavorite[]>(
        `/api/friends/favorites${buildQuery({
          include_read: options.includeRead,
          limit: options.limit,
        })}`,
      );
    },
  },

  profile: {
    get(year?: number | null): Promise<TasteProfileResponse> {
      return api<TasteProfileResponse>(
        `/api/profile${buildQuery({ year: year ?? undefined })}`,
      );
    },

    savePreferences(preferences: TasteProfilePreferences): Promise<TasteProfileResponse> {
      return api<TasteProfileResponse>("/api/profile/preferences", {
        method: "PUT",
        body: preferences,
      });
    },

    refreshSummary(): Promise<ProfileSummaryResponse> {
      return api<ProfileSummaryResponse>("/api/profile/summary", { method: "POST" });
    },
  },

  settings: {
    get(): Promise<ReaderSettings> {
      return api<ReaderSettings>("/api/settings");
    },

    update(payload: SettingsUpdate): Promise<ReaderSettings> {
      return api<ReaderSettings>("/api/settings", { method: "PUT", body: payload });
    },
  },

  clippings: {
    random(excludeId?: number | null): Promise<ClippingResponse> {
      return api<ClippingResponse>(
        `/api/clippings/random${buildQuery({ exclude_id: excludeId ?? undefined })}`,
      );
    },
  },

  sources: {
    list(): Promise<SourceInfo[]> {
      return api<SourceInfo[]>("/api/sources");
    },

    lookup(query: {
      title?: string;
      author?: string;
      isbn?: string;
      code?: string;
      sources?: string;
    }): Promise<SourceOption[]> {
      return api<SourceOption[]>(
        `/api/sources/lookup${buildQuery({
          title: query.title ?? "",
          author: query.author ?? "",
          isbn: query.isbn ?? "",
          code: query.code ?? "",
          sources: query.sources ?? undefined,
        })}`,
      );
    },

    zlibCliStatus(): Promise<ZlibCliStatus> {
      return api<ZlibCliStatus>("/api/sources/zlib-cli/status");
    },

    libgenStatus(): Promise<LibgenStatus> {
      return api<LibgenStatus>("/api/sources/libgen/status");
    },

    /**
     * Raw `/api/fetch-epub` response. Callers stream `response.blob()` and
     * read the `X-FOIR-*` headers (candidate, source, saved state).
     */
    fetchEpub(params: FetchEpubParams, exclude: readonly string[] = []): Promise<Response> {
      const { book_code_id, save, ...rest } = params;
      return apiRaw(
        `/api/fetch-epub${buildQuery({
          ...rest,
          id: book_code_id ?? undefined,
          save: save ?? true,
          exclude,
        })}`,
      );
    },
  },

  kindle: {
    send(payload: SendToKindleRequest): Promise<KindleSendResult> {
      return api<KindleSendResult>("/api/kindle/send", {
        method: "POST",
        body: payload,
      });
    },

    sendUpload(file: File | Blob, title = "", author = ""): Promise<KindleUploadResult> {
      const form = new FormData();
      appendFile(form, "file", file, "book.epub");
      if (title) form.append("title", title);
      if (author) form.append("author", author);
      return api<KindleUploadResult>("/api/kindle/send-upload", {
        method: "POST",
        body: form,
      });
    },
  },

  imports: {
    goodreads(file: File | Blob): Promise<ImportResult> {
      const form = new FormData();
      appendFile(form, "file", file, "goodreads.csv");
      return api<ImportResult>("/api/import/goodreads", { method: "POST", body: form });
    },

    amazon(file: File | Blob): Promise<ImportResult> {
      const form = new FormData();
      appendFile(form, "file", file, "amazon_export.csv");
      return api<ImportResult>("/api/import/amazon", { method: "POST", body: form });
    },

    storygraph(file: File | Blob): Promise<ImportResult> {
      const form = new FormData();
      appendFile(form, "file", file, "storygraph.csv");
      return api<ImportResult>("/api/import/storygraph", {
        method: "POST",
        body: form,
      });
    },

    clippings(file: File | Blob): Promise<ImportResult> {
      const form = new FormData();
      appendFile(form, "file", file, "My Clippings.txt");
      return api<ImportResult>("/api/import/clippings", {
        method: "POST",
        body: form,
      });
    },

    hardcover(): Promise<ImportResult> {
      return api<ImportResult>("/api/import/hardcover", { method: "POST" });
    },

    epubs(files: readonly (File | Blob)[], shelf = "to-read"): Promise<ImportResult> {
      const form = new FormData();
      files.forEach((file, index) => {
        appendFile(form, "files", file, `book-${index + 1}.epub`);
      });
      form.append("shelf", shelf);
      return api<ImportResult>("/api/import/epubs", { method: "POST", body: form });
    },

    /** Upload a single EPUB with progress/cancellation (see uploadFormWithProgress). */
    epub(
      file: File | Blob,
      shelf = "to-read",
      options: EpubUploadOptions = {},
    ): Promise<ImportResult> {
      const form = new FormData();
      appendFile(form, "files", file, "book.epub");
      form.append("shelf", shelf);
      return uploadFormWithProgress<ImportResult>("/api/import/epubs", form, options);
    },

    scanEpubs(shelf = "to-read"): Promise<ImportResult> {
      return api<ImportResult>(
        `/api/import/epubs/scan${buildQuery({ shelf })}`,
        { method: "POST" },
      );
    },

    quickList(text: string, shelf = "read"): Promise<ImportResult> {
      const form = new FormData();
      form.append("text", text);
      form.append("shelf", shelf);
      return api<ImportResult>("/api/import/quick-list", { method: "POST", body: form });
    },

    zlibHistory(shelf = "to-read", maxPages?: number): Promise<ImportResult> {
      return api<ImportResult>(
        `/api/import/zlib-history${buildQuery({
          shelf,
          max_pages: maxPages ?? undefined,
        })}`,
        { method: "POST" },
      );
    },

    borrowbox(options?: {
      activeShelf?: string;
      historyShelf?: string;
      includeActive?: boolean;
      includeHistory?: boolean;
    }): Promise<ImportResult> {
      return api<ImportResult>(
        `/api/import/borrowbox${buildQuery({
          active_shelf: options?.activeShelf ?? "currently-reading",
          history_shelf: options?.historyShelf ?? "read",
          include_active: options?.includeActive ?? true,
          include_history: options?.includeHistory ?? true,
        })}`,
        { method: "POST" },
      );
    },
  },

  borrowbox: {
    status(options?: { test?: boolean; url?: string }): Promise<BorrowBoxStatus> {
      return api<BorrowBoxStatus>(
        `/api/borrowbox/status${buildQuery({
          test: options?.test ? true : undefined,
          url: options?.url ?? undefined,
        })}`,
      );
    },

    loans(): Promise<BorrowBoxLoansResponse> {
      return api<BorrowBoxLoansResponse>("/api/borrowbox/loans");
    },

    borrow(productId: string): Promise<BorrowBoxLoanActionResult> {
      return api<BorrowBoxLoanActionResult>(
        `/api/borrowbox/products/${encodeURIComponent(productId)}/borrow`,
        { method: "POST" },
      );
    },

    reserve(productId: string): Promise<BorrowBoxLoanActionResult> {
      return api<BorrowBoxLoanActionResult>(
        `/api/borrowbox/products/${encodeURIComponent(productId)}/reserve`,
        { method: "POST" },
      );
    },

    acsmUrl(loanId: string): string {
      return `/api/borrowbox/loans/${encodeURIComponent(loanId)}/acsm`;
    },

    fulfill(
      loanId: string,
      options?: { saveToLibrary?: boolean; shelf?: string },
    ): Promise<AcsmFulfillResult> {
      return api<AcsmFulfillResult>(
        `/api/borrowbox/loans/${encodeURIComponent(loanId)}/fulfill${buildQuery({
          save_to_library:
            options?.saveToLibrary !== undefined ? options.saveToLibrary : undefined,
          shelf: options?.shelf ?? undefined,
        })}`,
        { method: "POST" },
      );
    },

    renew(loanId: string, endMs: number): Promise<BorrowBoxLoanActionResult> {
      return api<BorrowBoxLoanActionResult>(
        `/api/borrowbox/loans/${encodeURIComponent(loanId)}/renew`,
        {
          method: "POST",
          body: { end_ms: endMs },
        },
      );
    },

    returnLoan(loanId: string): Promise<BorrowBoxLoanActionResult> {
      return api<BorrowBoxLoanActionResult>(
        `/api/borrowbox/loans/${encodeURIComponent(loanId)}/return`,
        { method: "POST" },
      );
    },

    clearCredentials(): Promise<{ cleared: boolean }> {
      return api<{ cleared: boolean }>("/api/borrowbox/credentials", {
        method: "DELETE",
      });
    },
  },

  acsm: {
    status(): Promise<AcsmStatus> {
      return api<AcsmStatus>("/api/acsm/status");
    },

    authorize(payload: AcsmAuthorizeInput): Promise<AcsmStatus> {
      return api<AcsmStatus>("/api/acsm/authorize", {
        method: "POST",
        body: payload,
      });
    },

    linkAccount(payload: AcsmLinkAccountInput): Promise<AcsmStatus> {
      return api<AcsmStatus>("/api/acsm/link-account", {
        method: "POST",
        body: payload,
      });
    },

    importBackup(file: File, replace = false): Promise<AcsmStatus> {
      const form = new FormData();
      form.append("file", file);
      form.append("replace", replace ? "true" : "false");
      return api<AcsmStatus>("/api/acsm/import-backup", {
        method: "POST",
        body: form,
      });
    },

    exportBackupUrl(): string {
      return "/api/acsm/export-backup";
    },

    exportKeyUrl(): string {
      return "/api/acsm/export-key";
    },

    deauthorize(): Promise<AcsmStatus> {
      return api<AcsmStatus>("/api/acsm/authorization", {
        method: "DELETE",
      });
    },

    fulfill(
      file: File,
      options?: { shelf?: string; saveToLibrary?: boolean; notifyServer?: boolean },
    ): Promise<AcsmFulfillResult> {
      const form = new FormData();
      form.append("file", file);
      form.append("shelf", options?.shelf || "to-read");
      form.append("save_to_library", options?.saveToLibrary === false ? "false" : "true");
      form.append("notify_server", options?.notifyServer === false ? "false" : "true");
      return api<AcsmFulfillResult>("/api/acsm/fulfill", {
        method: "POST",
        body: form,
      });
    },

    downloadUrl(fileId: string): string {
      return `/api/acsm/downloads/${encodeURIComponent(fileId)}`;
    },

    loans(includeExpired = false): Promise<AcsmLoansResponse> {
      return api<AcsmLoansResponse>(
        `/api/acsm/loans${buildQuery({
          include_expired: includeExpired ? true : undefined,
        })}`,
      );
    },

    returnLoan(loanId: string): Promise<AcsmLoanActionResult> {
      return api<AcsmLoanActionResult>("/api/acsm/loans/return", {
        method: "POST",
        body: { loan_id: loanId },
      });
    },

    dismissLoan(loanId: string): Promise<AcsmLoanActionResult> {
      return api<AcsmLoanActionResult>(
        `/api/acsm/loans${buildQuery({ loan_id: loanId })}`,
        { method: "DELETE" },
      );
    },
  },

  releases: {
    list(includeDismissed = false): Promise<ReleaseRadarResponse> {
      return api<ReleaseRadarResponse>(
        `/api/releases${buildQuery({
          include_dismissed: includeDismissed ? true : undefined,
        })}`,
      );
    },

    check(): Promise<ReleaseCheckResponse> {
      return api<ReleaseCheckResponse>("/api/releases/check", { method: "POST" });
    },

    markSeen(): Promise<MarkSeenResponse> {
      return api<MarkSeenResponse>("/api/releases/mark-seen", { method: "POST" });
    },

    dismiss(alertId: number): Promise<ReleaseAlert> {
      return api<ReleaseAlert>(
        `/api/releases/${encodeURIComponent(String(alertId))}/dismiss`,
        { method: "POST" },
      );
    },

    addToTbr(alertId: number): Promise<AddReleaseToTbrResponse> {
      return api<AddReleaseToTbrResponse>(
        `/api/releases/${encodeURIComponent(String(alertId))}/add-tbr`,
        { method: "POST" },
      );
    },
  },

  watchlist: {
    get(): Promise<WatchlistOverview> {
      return api<WatchlistOverview>("/api/watchlist");
    },

    search(query: string, limit = 8): Promise<WatchlistSearchHit[]> {
      return api<WatchlistSearchHit[]>(
        `/api/watchlist/search${buildQuery({ q: query, limit })}`,
      );
    },

    addItem(payload: WatchlistItemCreate): Promise<WatchlistItem> {
      return api<WatchlistItem>("/api/watchlist/items", {
        method: "POST",
        body: payload,
      });
    },

    updateItem(itemId: number, payload: WatchlistItemUpdate): Promise<WatchlistItem> {
      return api<WatchlistItem>(
        `/api/watchlist/items/${encodeURIComponent(String(itemId))}`,
        { method: "PATCH", body: payload },
      );
    },

    removeItem(itemId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `/api/watchlist/items/${encodeURIComponent(String(itemId))}`,
        { method: "DELETE" },
      );
    },

    downloadNow(itemId: number): Promise<WatchlistDownloadNowResponse> {
      return api<WatchlistDownloadNowResponse>(
        `/api/watchlist/items/${encodeURIComponent(String(itemId))}/download`,
        { method: "POST" },
      );
    },

    addSeries(payload: MonitoredSeriesCreate): Promise<WatchlistAddSeriesResponse> {
      return api<WatchlistAddSeriesResponse>("/api/watchlist/series", {
        method: "POST",
        body: payload,
      });
    },

    updateSeries(
      seriesRowId: number,
      payload: MonitoredSeriesUpdate,
    ): Promise<MonitoredSeries> {
      return api<MonitoredSeries>(
        `/api/watchlist/series/${encodeURIComponent(String(seriesRowId))}`,
        { method: "PATCH", body: payload },
      );
    },

    removeSeries(seriesRowId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `/api/watchlist/series/${encodeURIComponent(String(seriesRowId))}`,
        { method: "DELETE" },
      );
    },

    checkNow(): Promise<WatchlistCheckResponse> {
      return api<WatchlistCheckResponse>("/api/watchlist/check", {
        method: "POST",
      });
    },
  },

  sharedEpubs: {
    list(search = ""): Promise<SharedEpub[]> {
      return api<SharedEpub[]>(`/api/shared-epubs${buildQuery({ search })}`);
    },

    add(sharedId: number, shelf: Shelf = "to-read"): Promise<Book> {
      return api<Book>(
        `/api/shared-epubs/${encodeURIComponent(String(sharedId))}/add`,
        { method: "POST", body: { shelf } },
      );
    },

    sendToKindle(sharedId: number): Promise<SendToKindleResponse> {
      return api<SendToKindleResponse>(
        `/api/shared-epubs/${encodeURIComponent(String(sharedId))}/send-to-kindle`,
        { method: "POST" },
      );
    },

    downloadUrl(sharedId: number): string {
      return `/api/shared-epubs/${encodeURIComponent(String(sharedId))}/download`;
    },
  },

  changeRequests: {
    status(): Promise<ChangeRequestStatus> {
      return api<ChangeRequestStatus>("/api/change-requests/status");
    },

    list(options: { refresh?: boolean; limit?: number } = {}): Promise<ChangeRequest[]> {
      return api<ChangeRequest[]>(
        `/api/change-requests${buildQuery({
          refresh: options.refresh ? true : undefined,
          limit: options.limit ?? 20,
        })}`,
      );
    },

    create(payload: ChangeRequestCreateInput): Promise<ChangeRequest> {
      return api<ChangeRequest>("/api/change-requests", {
        method: "POST",
        body: payload,
      });
    },

    refresh(requestId: number): Promise<ChangeRequest> {
      return api<ChangeRequest>(
        `/api/change-requests/${encodeURIComponent(String(requestId))}/refresh`,
        { method: "POST" },
      );
    },

    followUp(
      requestId: number,
      payload: ChangeRequestFollowUpInput,
    ): Promise<ChangeRequest> {
      return api<ChangeRequest>(
        `/api/change-requests/${encodeURIComponent(String(requestId))}/follow-up`,
        { method: "POST", body: payload },
      );
    },
  },

  auth: {
    status(): Promise<AuthStatusResponse> {
      return api<AuthStatusResponse>("/api/auth/status");
    },

    pair(payload: PairRedeemInput): Promise<PairResponse> {
      return api<PairResponse>("/api/auth/pair", {
        method: "POST",
        body: payload,
        redirectOnUnauthorized: false,
      });
    },

    logout(): Promise<OkResponse> {
      return api<OkResponse>("/api/auth/logout", {
        method: "POST",
        redirectOnUnauthorized: false,
      });
    },

    devices(): Promise<AuthDevicesResponse> {
      return api<AuthDevicesResponse>("/api/auth/devices");
    },

    createPairCode(payload: PairCodeCreateInput = {}): Promise<PairCodeResponse> {
      return api<PairCodeResponse>("/api/auth/pair-codes", {
        method: "POST",
        body: payload,
      });
    },

    createSelfPairCode(label = "Home Screen app"): Promise<PairCodeResponse> {
      return api<PairCodeResponse>("/api/auth/self-pair-code", {
        method: "POST",
        body: { label },
      });
    },

    deletePairCode(codeId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `/api/auth/pair-codes/${encodeURIComponent(String(codeId))}`,
        { method: "DELETE" },
      );
    },

    deleteDevice(deviceId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `/api/auth/devices/${encodeURIComponent(String(deviceId))}`,
        { method: "DELETE" },
      );
    },
  },

  admin: {
    status(): Promise<AdminStatus> {
      return api<AdminStatus>("/api/admin/status");
    },

    setup(password: string): Promise<AdminAuthResponse> {
      return api<AdminAuthResponse>("/api/admin/setup", {
        method: "POST",
        body: { password },
        redirectOnUnauthorized: false,
      });
    },

    login(password: string): Promise<AdminAuthResponse> {
      return api<AdminAuthResponse>("/api/admin/login", {
        method: "POST",
        body: { password },
        redirectOnUnauthorized: false,
      });
    },

    logout(): Promise<OkResponse> {
      return api<OkResponse>("/api/admin/logout", {
        method: "POST",
        redirectOnUnauthorized: false,
      });
    },

    changePassword(currentPassword: string, newPassword: string): Promise<OkResponse> {
      return api<OkResponse>("/api/admin/password", {
        method: "POST",
        body: { current_password: currentPassword, new_password: newPassword },
      });
    },

    getSettings(): Promise<AdminSettings> {
      return api<AdminSettings>("/api/admin/settings");
    },

    updateSettings(payload: SettingsUpdate): Promise<AdminSettings> {
      return api<AdminSettings>("/api/admin/settings", {
        method: "PUT",
        body: payload,
      });
    },

    /** Raw NDJSON training-data export. */
    exportTrainingData(): Promise<Response> {
      return apiRaw("/api/admin/export-training-data");
    },

    listChangeRequests(
      options: { refresh?: boolean; limit?: number } = {},
    ): Promise<AdminChangeRequest[]> {
      return api<AdminChangeRequest[]>(
        `/api/admin/change-requests${buildQuery({
          refresh: options.refresh ? true : undefined,
          limit: options.limit ?? 30,
        })}`,
      );
    },

    getChangeRequestDiff(requestId: number): Promise<ChangeRequestDiff> {
      return api<ChangeRequestDiff>(
        `/api/admin/change-requests/${encodeURIComponent(String(requestId))}/diff`,
      );
    },

    revertChangeRequest(requestId: number): Promise<ChangeRequestGitActionResponse> {
      return api<ChangeRequestGitActionResponse>(
        `/api/admin/change-requests/${encodeURIComponent(String(requestId))}/revert`,
        { method: "POST" },
      );
    },

    mergeChangeRequest(requestId: number): Promise<ChangeRequestGitActionResponse> {
      return api<ChangeRequestGitActionResponse>(
        `/api/admin/change-requests/${encodeURIComponent(String(requestId))}/merge`,
        { method: "POST" },
      );
    },

    approveChangeRequest(requestId: number): Promise<AdminChangeRequest> {
      return api<AdminChangeRequest>(
        `/api/admin/change-requests/${encodeURIComponent(String(requestId))}/approve`,
        { method: "POST" },
      );
    },

    declineChangeRequest(requestId: number, reason = ""): Promise<AdminChangeRequest> {
      return api<AdminChangeRequest>(
        `/api/admin/change-requests/${encodeURIComponent(String(requestId))}/decline`,
        { method: "POST", body: { reason } },
      );
    },

    listUsers(): Promise<AdminUser[]> {
      return api<AdminUser[]>("/api/admin/users");
    },

    createUser(payload: AdminUserCreate): Promise<AdminUser> {
      return api<AdminUser>("/api/admin/users", { method: "POST", body: payload });
    },

    updateUser(userId: number, payload: AdminUserUpdate): Promise<AdminUser> {
      return api<AdminUser>(
        `/api/admin/users/${encodeURIComponent(String(userId))}`,
        { method: "PATCH", body: payload },
      );
    },

    deleteUser(userId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `/api/admin/users/${encodeURIComponent(String(userId))}`,
        { method: "DELETE" },
      );
    },

    getLibraryHealth(
      options: { userId?: number | null; includeDismissed?: boolean } = {},
    ): Promise<AdminLibraryHealthReport> {
      return api<AdminLibraryHealthReport>(
        `/api/admin/library-health${buildQuery({
          user_id: options.userId ?? undefined,
          include_dismissed: options.includeDismissed ? true : undefined,
        })}`,
      );
    },

    scanLibraryHealth(
      payload: {
        user_id?: number | null;
        refresh_formatting?: boolean;
        scan_language?: boolean;
      } = {},
    ): Promise<AdminLibraryHealthReport> {
      return api<AdminLibraryHealthReport>("/api/admin/library-health/scan", {
        method: "POST",
        body: payload,
      });
    },

    repairCovers(
      payload: { user_id?: number | null; book_id?: number | null; limit?: number } = {},
    ): Promise<AdminCoverRepairResponse> {
      return api<AdminCoverRepairResponse>("/api/admin/library-health/repair/covers", {
        method: "POST",
        body: payload,
      });
    },

    mergeDuplicateIsbns(payload: {
      user_id: number;
      keep_book_id: number;
      merge_book_ids: number[];
    }): Promise<AdminDuplicateMergeResponse> {
      return api<AdminDuplicateMergeResponse>(
        "/api/admin/library-health/repair/duplicates",
        { method: "POST", body: payload },
      );
    },

    repairSeriesGap(payload: {
      user_id: number;
      series_name: string;
      title: string;
      author?: string;
      position?: number | null;
      series_id?: number | null;
      isbn?: string;
      cover_url?: string;
      action?: "tbr" | "watchlist";
    }): Promise<AdminSeriesGapRepairResponse> {
      return api<AdminSeriesGapRepairResponse>(
        "/api/admin/library-health/repair/series-gap",
        { method: "POST", body: payload },
      );
    },

    repairFormatting(
      payload: { user_id?: number | null; book_id?: number | null; limit?: number } = {},
    ): Promise<AdminFormattingRepairResponse> {
      return api<AdminFormattingRepairResponse>(
        "/api/admin/library-health/repair/formatting",
        { method: "POST", body: payload },
      );
    },

    recordNonEnglishTitle(payload: {
      user_id?: number;
      book_id?: number | null;
      title?: string;
      author?: string;
      isbn?: string;
      detected_language?: string;
      reason?: string;
      quarantine_epub?: boolean;
    }): Promise<RemovedNonEnglishTitle> {
      return api<RemovedNonEnglishTitle>("/api/admin/library-health/non-english", {
        method: "POST",
        body: payload,
      });
    },

    regrabNonEnglishTitle(itemId: number): Promise<AdminNonEnglishRegrabResponse> {
      return api<AdminNonEnglishRegrabResponse>(
        `/api/admin/library-health/non-english/${encodeURIComponent(String(itemId))}/regrab`,
        { method: "POST" },
      );
    },

    dismissNonEnglishTitle(itemId: number): Promise<RemovedNonEnglishTitle> {
      return api<RemovedNonEnglishTitle>(
        `/api/admin/library-health/non-english/${encodeURIComponent(String(itemId))}/dismiss`,
        { method: "POST" },
      );
    },
  },

  reader: {
    getPackage(bookId: number): Promise<ReaderPackage> {
      return api<ReaderPackage>(`${bookPath(bookId)}/reader/package`);
    },

    getProgress(bookId: number): Promise<ReadingProgress> {
      return api<ReadingProgress>(`${bookPath(bookId)}/reader/progress`);
    },

    saveProgress(bookId: number, payload: ReadingProgressUpdate): Promise<ReadingProgress> {
      return api<ReadingProgress>(`${bookPath(bookId)}/reader/progress`, {
        method: "PUT",
        body: payload,
      });
    },

    listAllHighlights(limit = 100): Promise<ReaderHighlight[]> {
      return api<ReaderHighlight[]>(`/api/highlights${buildQuery({ limit })}`);
    },

    listHighlights(bookId: number): Promise<ReaderHighlight[]> {
      return api<ReaderHighlight[]>(`${bookPath(bookId)}/highlights`);
    },

    createHighlight(
      bookId: number,
      payload: ReaderHighlightCreate,
    ): Promise<ReaderHighlight> {
      return api<ReaderHighlight>(`${bookPath(bookId)}/highlights`, {
        method: "POST",
        body: payload,
      });
    },

    updateHighlight(
      bookId: number,
      highlightId: number,
      payload: ReaderHighlightUpdate,
    ): Promise<ReaderHighlight> {
      return api<ReaderHighlight>(
        `${bookPath(bookId)}/highlights/${encodeURIComponent(String(highlightId))}`,
        { method: "PATCH", body: payload },
      );
    },

    deleteHighlight(bookId: number, highlightId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `${bookPath(bookId)}/highlights/${encodeURIComponent(String(highlightId))}`,
        { method: "DELETE" },
      );
    },
  },

  household: {
    overlaps(limit = 24): Promise<HouseholdOverlaps> {
      return api<HouseholdOverlaps>(`/api/household/overlaps${buildQuery({ limit })}`);
    },
  },

  buddyReads: {
    list(includeArchived = false): Promise<BuddyRead[]> {
      return api<BuddyRead[]>(
        `/api/buddy-reads${buildQuery({
          include_archived: includeArchived ? true : undefined,
        })}`,
      );
    },

    create(payload: BuddyReadCreateInput): Promise<BuddyRead> {
      return api<BuddyRead>("/api/buddy-reads", {
        method: "POST",
        body: payload,
      });
    },

    join(buddyReadId: number): Promise<BuddyRead> {
      return api<BuddyRead>(
        `/api/buddy-reads/${encodeURIComponent(String(buddyReadId))}/join`,
        { method: "POST" },
      );
    },

    update(buddyReadId: number, payload: BuddyReadUpdateInput): Promise<BuddyRead> {
      return api<BuddyRead>(
        `/api/buddy-reads/${encodeURIComponent(String(buddyReadId))}`,
        { method: "PATCH", body: payload },
      );
    },

    addNote(
      buddyReadId: number,
      payload: BuddyReadNoteCreateInput,
    ): Promise<BuddyReadNote> {
      return api<BuddyReadNote>(
        `/api/buddy-reads/${encodeURIComponent(String(buddyReadId))}/notes`,
        { method: "POST", body: payload },
      );
    },

    deleteNote(buddyReadId: number, noteId: number): Promise<DeletedResponse> {
      return api<DeletedResponse>(
        `/api/buddy-reads/${encodeURIComponent(String(buddyReadId))}/notes/${encodeURIComponent(String(noteId))}`,
        { method: "DELETE" },
      );
    },
  },

  hardcover: {
    status(): Promise<HardcoverStatus> {
      return api<HardcoverStatus>("/api/hardcover/status");
    },
  },
} as const;

export default apiClient;
