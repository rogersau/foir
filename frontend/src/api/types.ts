/**
 * FOIR API domain types.
 *
 * The generated OpenAPI types in `./schema` are the source of truth for the
 * wire format. This module re-exports them and adds the smaller, friendlier
 * interfaces the UI actually renders, verified against `app/main.py`,
 * `app/models.py`, and the service layer.
 */

import type { components, paths } from "./schema";

export type { components, paths };
export type SchemaComponents = components;
export type SchemaPaths = paths;
export type Schemas = components["schemas"];
export type ApiSchemas = components["schemas"];
export type ApiPaths = paths;

/* ------------------------------------------------------------------ */
/* Shared primitives                                                    */
/* ------------------------------------------------------------------ */

export type Shelf = "read" | "to-read" | "currently-reading" | "dnf" | "dismissed";
export type VisibleShelf =
  | "all"
  | "to-read"
  | "read"
  | "currently-reading"
  | "dnf"
  | "downloaded"
  | "shared"
  | "watchlist"
  | "buddy";
export type ValidShelf = VisibleShelf;
export type ValidTab = "swipe" | "discover" | "shelves" | "profile" | "settings";
export type BookFormat = "" | "kindle" | "physical" | "audiobook" | "library";
export type DnfType = "" | "soft" | "hard";
export type ThemePreference = "light" | "dark" | "device";
export type ResolvedTheme = "light" | "dark";
export type AdminPasswordSource = "db" | "env" | "none";

export type DiscoverMode = "mood" | "search";

export interface Route {
  tab: ValidTab;
  shelf: ValidShelf | null;
  discoverMode?: DiscoverMode | null;
}

export interface TropeGroup {
  label: string;
  items: string[];
}

export type TropeCounts = Record<string, number>;

export interface BookTagCount {
  tag: string;
  count: number;
}

/* ------------------------------------------------------------------ */
/* Books & library                                                      */
/* ------------------------------------------------------------------ */

/**
 * A library book as returned by `/api/books` and `/api/books/{id}`.
 * Mirrors `BookOut` in `app/models.py` plus a few convenience fields the
 * SQLite row mapper exposes (e.g. `has_word_stats`).
 */
export interface Book {
  id: number;
  title: string;
  author: string;
  isbn: string;
  asin: string;
  shelf: Shelf;
  rating: number | null;
  spice_rating: number | null;
  tears_rating: number | null;
  would_reread: boolean;
  progress_pct: number;
  date_started: string;
  date_read: string;
  reread_count: number;
  read_dates: string[];
  dnf_type: DnfType | string;
  dnf_reason: string;
  book_format: BookFormat | string;
  custom_tags: string[];
  cover_url: string;
  original_cover_url: string;
  description: string;
  published_year: number | null;
  page_count: number | null;
  genres: string[];
  tropes: string[];
  notes: string;
  source_origin: string;
  series_name: string;
  series_position: number | null;
  series_id: number | null;
  series_total: number | null;
  has_epub: boolean;
  epub_filename: string;
  epub_saved_at: string;
  epub_quality_status?: EpubQualityStatus | "";
  epub_quality_score?: number | null;
  epub_quality_issues?: string[];
  epub_quality_repairable?: boolean;
  has_word_stats?: boolean;
  created_at: string;
  updated_at: string;
}

export type EpubQualityStatus = "ok" | "warning" | "poor";

export interface EpubQualitySample {
  before: string;
  after: string;
  kind: string;
}

export interface EpubQualityReport {
  status: EpubQualityStatus;
  score: number;
  total_words: number;
  paragraph_count: number;
  paragraph_pairs: number;
  mid_sentence_breaks: number;
  mid_sentence_break_rate: number;
  broken_hyphens: number;
  stray_page_numbers: number;
  running_headers: number;
  mojibake_count: number;
  wall_of_text_count: number;
  br_wall_chapters: number;
  double_space_rate: number;
  image_only: boolean;
  repairable: boolean;
  issues: string[];
  samples: EpubQualitySample[];
  checked_at: string;
}

export interface BookEpubQualityResponse {
  has_epub: boolean;
  report: EpubQualityReport | null;
}

export interface EpubRepairResponse {
  repaired: boolean;
  merged_paragraphs: number;
  rejoined_hyphens: number;
  removed_page_numbers: number;
  collapsed_double_spaces: number;
  files_modified: number;
  reason: string;
  before: EpubQualityReport | null;
  after: EpubQualityReport | null;
  book: Book | null;
}

export interface EpubQualityScanItem {
  book_id: number;
  title: string;
  author: string;
  epub_filename: string;
  status: EpubQualityStatus;
  score: number;
  repairable: boolean;
  issues: string[];
}

export interface EpubQualityScanResponse {
  total_epubs: number;
  scanned: number;
  cached: number;
  ok_count: number;
  warning_count: number;
  poor_count: number;
  flagged: EpubQualityScanItem[];
}

/** Payload accepted by `POST /api/books`. Only `title` is required. */
export interface BookCreate {
  title: string;
  author?: string;
  isbn?: string;
  asin?: string;
  shelf?: Shelf;
  rating?: number | null;
  spice_rating?: number | null;
  tears_rating?: number | null;
  would_reread?: boolean;
  progress_pct?: number;
  date_started?: string;
  date_read?: string;
  reread_count?: number;
  read_dates?: string[];
  dnf_type?: DnfType;
  dnf_reason?: string;
  book_format?: BookFormat;
  custom_tags?: string[];
  cover_url?: string;
  description?: string;
  published_year?: number | null;
  page_count?: number | null;
  genres?: string[];
  tropes?: string[];
  notes?: string;
  source_origin?: string;
  series_name?: string;
  series_position?: number | null;
  series_id?: number | null;
  series_total?: number | null;
}

/** Payload accepted by `PATCH /api/books/{id}` (all fields optional). */
export interface BookUpdate {
  title?: string | null;
  author?: string | null;
  shelf?: Shelf | null;
  rating?: number | null;
  spice_rating?: number | null;
  tears_rating?: number | null;
  would_reread?: boolean | null;
  progress_pct?: number | null;
  date_started?: string | null;
  date_read?: string | null;
  reread_count?: number | null;
  read_dates?: string[] | null;
  dnf_type?: DnfType | null;
  dnf_reason?: string | null;
  book_format?: BookFormat | null;
  custom_tags?: string[] | null;
  notes?: string | null;
  tropes?: string[] | null;
  genres?: string[] | null;
  series_name?: string | null;
  series_position?: number | null;
  series_id?: number | null;
  series_total?: number | null;
}

export interface BookFilters {
  shelf?: VisibleShelf | Shelf | string;
  search?: string;
  sort?: string;
  tag?: string;
  book_format?: BookFormat | string;
}

export interface WordStatEntry {
  label: string;
  count: number;
  category: "character" | "place" | "motif" | "word";
  members: string[];
  /** Per-word counts for the words merged into this group; absent on older stats. */
  member_counts?: Record<string, number>;
}

export interface WordStats {
  total_words: number;
  unique_words: number;
  words: WordStatEntry[];
  summary: string;
  llm_refined: boolean;
  provider: string;
  updated_at: string;
}

export type WordStatsStatus = "ready" | "refining" | "no_epub";

export interface WordStatsResponse {
  has_epub: boolean;
  status: WordStatsStatus;
  stats: WordStats | null;
}

export interface Clipping {
  id: number;
  book_title: string;
  book_author: string;
  quote: string;
  metadata_line: string;
  created_at: string;
}

export interface ClippingResponse {
  clipping: Clipping | null;
  total: number;
}

/* ------------------------------------------------------------------ */
/* Shared library                                                       */
/* ------------------------------------------------------------------ */

export interface SharedEpub {
  id: number;
  rel_path: string;
  filename: string;
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  description: string;
  published_year: number | null;
  page_count: number | null;
  genres: string[];
  tropes: string[];
  series_name: string;
  series_position: number | null;
  series_id: number | null;
  series_total: number | null;
  series_banner_url?: string;
  size_bytes: number;
  in_my_library: boolean;
  my_book_id: number | null;
  my_shelf: string;
  created_at: string;
  updated_at: string;
}

export interface SharedEpubAddInput {
  shelf?: Shelf;
}

/* ------------------------------------------------------------------ */
/* Series                                                               */
/* ------------------------------------------------------------------ */

export interface SeriesCatalogBook {
  position: number | null;
  title: string;
  author: string;
  release_date: string;
  published_year: number | null;
  page_count: number | null;
  cover_url: string;
  description?: string;
  users_count?: number;
}

export interface SeriesMissingBook {
  title: string;
  author: string;
  position: number | null;
  release_date?: string;
  published_year?: number | null;
  page_count?: number | null;
  cover_url: string;
  description?: string;
  in_library: boolean;
  upcoming: boolean;
  shelf?: Shelf | string;
  book_id?: number;
}

export interface SeriesNextBook {
  title: string;
  author: string;
  position: number | null;
  cover_url: string;
  description?: string;
  in_library: boolean;
  upcoming: boolean;
  shelf?: Shelf | string;
  book_id?: number;
}

export interface SeriesOverviewItem {
  series_name: string;
  series_slug: string;
  banner_url: string;
  series_id: number | null;
  series_total: number | null;
  author: string;
  owned_count: number;
  read_count: number;
  tbr_count: number;
  reading_count: number;
  books: Book[];
  all_owned_ids: number[];
  missing_books: SeriesMissingBook[];
  next_book: SeriesNextBook | null;
  has_catalog: boolean;
  is_monitored?: boolean;
  monitored_series_id?: number | null;
}

export interface SeriesCatalogResponse {
  series_name: string;
  series_id: number | null;
  total_books: number;
  books: SeriesCatalogBook[];
  missing_books: SeriesMissingBook[];
  next_book: SeriesNextBook | null;
}

export interface SeriesArtResponse {
  series_name: string;
  slug: string;
  banner_url: string;
  mime_type: string;
}

export interface SeriesArtBatchFailure {
  series_name: string;
  error: string;
}

export interface SeriesArtBatchResponse {
  generated: number;
  series: string[];
  failed: SeriesArtBatchFailure[];
  remaining: number;
}

/* ------------------------------------------------------------------ */
/* Recommendations & swipe                                              */
/* ------------------------------------------------------------------ */

export type DiscoveryDial = "comfort" | "balanced" | "hidden_gems";

export interface RecommendationRequest {
  tropes?: string[];
  similar_books?: string[];
  similar_authors?: string[];
  mood_prompt?: string;
  spice_level?: string;
  length_pref?: string;
  avoid_warnings?: string[];
  avoid_tropes?: string[];
  standalone_only?: boolean;
  completed_series_only?: boolean;
  new_releases_only?: boolean;
  use_taste_profile?: boolean;
  discovery_dial?: DiscoveryDial;
  count?: number;
  exclude_titles?: string[];
}

export interface Recommendation {
  title: string;
  author: string;
  isbn: string;
  published_year: number | null;
  page_count: number | null;
  cover_url: string;
  description: string;
  reason: string;
  matched_tropes: string[];
  genres: string[];
  verified: boolean;
  sources: SourceOption[];
  enriching: boolean;
  friend_loved_count?: number;
  friend_loved_label?: string;
}

export interface RecommendationResponse {
  provider_used: string;
  recommendations: Recommendation[];
  warning: string;
  recommendation_id: number | null;
}

export type RecommendationJobStatus =
  | "queued"
  | "running"
  | "enriching"
  | "completed"
  | "failed"
  | "cancelled";

/** The job's stored request includes every defaulted field plus any extras. */
export type RecommendationJobRequest = RecommendationRequest & Record<string, unknown>;

export interface RecommendationJob {
  id: string;
  status: RecommendationJobStatus;
  stage: string;
  stage_message: string;
  request: RecommendationJobRequest;
  provider_used: string;
  warning: string;
  recommendations: Recommendation[];
  enriched_count: number;
  total_count: number;
  recommendation_id: number | null;
  error: string;
  created_at: string;
  updated_at: string;
}

export interface RecommendationJobEnvelope {
  job: RecommendationJob | null;
}

export interface RecommendationHistoryItem {
  id: number;
  request: RecommendationRequest;
  response: RecommendationResponse;
  created_at: string;
}

export type RecommendationFeedbackAction =
  | "to-read"
  | "currently-reading"
  | "read"
  | "dismissed"
  | "dnf"
  | "grab"
  | "rating";

export interface RecommendationFeedbackInput {
  recommendation_id?: number | null;
  title: string;
  author?: string;
  action: RecommendationFeedbackAction;
  rating?: number | null;
  book?: Partial<Book> | Partial<Recommendation> | Record<string, unknown>;
}

export interface RecommendationFeedbackResponse {
  id?: number;
  ok?: boolean;
  [key: string]: unknown;
}

export interface TbrPickRequest {
  tropes?: string[];
  mood_prompt?: string;
  spice_level?: string;
  length_pref?: string;
  avoid_warnings?: string[];
  mode?: "mood" | "random";
  count?: number;
}

export type SwipeDecision = "yes" | "no" | "super" | "hide";
export type SwipeMode = "discover" | "tbr" | "friends";
export type SwipeEventDecision = "yes" | "no" | "super" | "hide" | "skip-read";

export interface SwipeVote {
  title: string;
  author?: string;
  decision: SwipeDecision;
  tropes?: string[];
  vibe?: string;
  spice_level?: string;
}

export interface SwipeVoteRecordInput {
  title: string;
  author?: string;
  decision: SwipeEventDecision;
  tropes?: string[];
  vibe?: string;
  spice_level?: string;
}

export interface SwipeVoteRecordResponse {
  ok: boolean;
  id: number;
  decision: string;
}

export interface SwipeCard {
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  quote: string;
  blurb: string;
  tropes: string[];
  vibe: string;
  spice_level: string;
  published_year: number | null;
  page_count: number | null;
  verified: boolean;
  comp_hook?: string;
  why_for_you?: string;
  opening_line?: string;
  red_flag?: string;
  series_name?: string;
  series_position?: number | null;
  series_total?: number | null;
  series_status?: string;
  community_rating?: number | null;
  book_id?: number | null;
  has_epub?: boolean;
  friend_loved_count?: number;
  friend_loved_label?: string;
}

export interface FriendFavorite {
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  description: string;
  published_year: number | null;
  page_count: number | null;
  genres: string[];
  tropes: string[];
  series_name: string;
  series_position: number | null;
  series_total: number | null;
  friend_count: number;
  avg_rating: number;
  friend_label: string;
  has_epub: boolean;
  in_my_library: boolean;
  my_book_id: number | null;
  my_shelf: string;
}

export interface SwipeDeckRequest {
  votes?: SwipeVote[];
  pinned_tropes?: string[];
  vetoed_tropes?: string[];
  exclude_titles?: string[];
  mode?: SwipeMode;
  discovery_dial?: DiscoveryDial;
  seed_book_id?: number | null;
  exclude_tbr?: boolean;
  count?: number;
}

export interface SwipeSynthesizeRequest {
  votes: SwipeVote[];
  pinned_tropes?: string[];
  vetoed_tropes?: string[];
}

export interface SwipeDeckResponse {
  provider_used: string;
  cards: SwipeCard[];
  warning: string;
  mode?: SwipeMode;
  seed_book_title?: string;
}

export interface SwipeSuperFetchInput {
  book_id?: number | null;
  title: string;
  author?: string;
  isbn?: string;
  cover_url?: string;
  description?: string;
  published_year?: number | null;
  page_count?: number | null;
  tropes?: string[];
  series_name?: string;
  series_position?: number | null;
  series_total?: number | null;
}

export type SwipeSuperFetchStatus =
  | "already_owned"
  | "linked_shared"
  | "fetched"
  | "quota_reached"
  | "not_found";

export interface SwipeSuperFetchResponse {
  status: SwipeSuperFetchStatus;
  book: Book;
  has_epub: boolean;
  source_name: string;
  filename: string;
  used_quota: boolean;
  daily_limit: number;
  remaining_today: number | null;
  message: string;
}

export interface SwipeSynthesizeResponse {
  provider_used: string;
  suggested_name: string;
  vibe_summary: string;
  tropes: string[];
  avoid_tropes: string[];
  avoid_warnings: string[];
  mood_prompt: string;
  spice_level: string;
  length_pref: string;
  similar_books: string[];
  similar_authors: string[];
  standalone_only: boolean;
  completed_series_only: boolean;
}

export interface SavedMood {
  id: number;
  name: string;
  tropes: string[];
  similar_books: string[];
  similar_authors: string[];
  mood_prompt: string;
  spice_level: string;
  length_pref: string;
  avoid_warnings: string[];
  avoid_tropes: string[];
  standalone_only: boolean;
  completed_series_only: boolean;
  created_at: string;
}

export interface SavedMoodInput {
  name: string;
  tropes?: string[];
  similar_books?: string[];
  similar_authors?: string[];
  mood_prompt?: string;
  spice_level?: string;
  length_pref?: string;
  avoid_warnings?: string[];
  avoid_tropes?: string[];
  standalone_only?: boolean;
  completed_series_only?: boolean;
}

/* ------------------------------------------------------------------ */
/* Catalog search & sources                                             */
/* ------------------------------------------------------------------ */

export interface CatalogSearchHit {
  title: string;
  author: string;
  isbn: string;
  release_date?: string;
  published_year: number | null;
  page_count: number | null;
  cover_url: string;
  description: string;
  genres: string[];
  library_book_id?: number;
  library_shelf?: Shelf;
  has_epub?: boolean;
  in_watchlist?: boolean;
  watchlist_id?: number | null;
  watchlist_status?: WatchlistItemStatus | null;
}

/**
 * A catalog hit enriched in the browser with download/link sources.
 * Mirrors the objects used by `renderDirectSearchCardHtml`.
 */
export interface DirectSearchBook extends CatalogSearchHit {
  sources: SourceOption[];
  enriching: boolean;
}

export interface SourceOption {
  source_id: string;
  source_name: string;
  kind: "link" | "epub";
  label: string;
  url: string;
  file_id: string;
  format: string;
  can_send_to_kindle: boolean;
  details: string;
}

export interface SourceInfo {
  source_id: string;
  display_name: string;
  description: string;
  supports_epub_download: boolean;
  configured: boolean;
}

export interface ZlibCliStatus {
  enabled: boolean;
  binary: string;
  version: string;
  logged_in: boolean;
  quota_known: boolean;
  daily_remaining: number | null;
  daily_allowed: number | null;
  detail: string;
}

export interface LibgenMirrorStatus {
  url: string;
  host: string;
  status: "healthy" | "ready" | "cooling_down";
  retry_in_seconds: number;
  last_error: string;
}

export interface LibgenStatus {
  enabled: boolean;
  config_source: string;
  upstream_version: string;
  language: string;
  custom_mirrors: string[];
  search_mirrors: LibgenMirrorStatus[];
  download_mirrors: LibgenMirrorStatus[];
  detail: string;
}

export interface BorrowBoxStatus {
  configured: boolean;
  account_configured: boolean;
  base_url: string;
  library_name: string;
  loan_periods: Record<string, number>;
  logged_in: boolean;
  active_loan_count: number | null;
  credits: Record<string, unknown>;
  detail: string;
}

export interface BorrowBoxLoan {
  loan_id: string;
  product_id: string;
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  media_kind: string;
  format: string;
  start_ms: number | null;
  end_ms: number | null;
  start_date: string;
  due_date: string;
  due_label: string;
  days_left: number | null;
  renewals_left: number | null;
  series_name: string;
  series_position: number | null;
  product_url: string;
}

export interface BorrowBoxLoansResponse {
  library_name: string;
  base_url: string;
  credits: Record<string, unknown>;
  loans: BorrowBoxLoan[];
  history_totals: Record<string, number>;
}

export interface BorrowBoxLoanActionResult {
  ok: boolean;
  action?: string;
  product_id?: string;
  loan_id: string;
  end_ms: number | null;
  due_date: string;
  due_label: string;
  renewals_left: number | null;
  product_url?: string;
  message: string;
}

export interface FetchEpubParams {
  title?: string;
  author?: string;
  code?: string;
  isbn?: string;
  book_code_id?: string;
  source?: string;
  save?: boolean;
  book_id?: number | null;
  series_name?: string;
  series_position?: number | null;
  series_id?: number | null;
  cover_url?: string;
  published_year?: number | null;
  page_count?: number | null;
}

/** Parsed result of a raw `/api/fetch-epub` blob response. */
export interface EpubGrabResult {
  blob: Blob;
  filename: string;
  candidate: string;
  sourceName: string;
  epubTitle: string;
  epubCreator: string;
  details: string;
  saved: boolean;
  savedBookId: string;
  savedFilename: string;
  saveError: string;
}

export interface SendToKindleRequest {
  title: string;
  author?: string;
  source_id: string;
  file_id?: string;
  url?: string;
  kindle_email?: string;
}

export interface KindleSendResult {
  status: string;
  to: string;
  filename: string;
  message: string;
  saved?: string;
  library_filename?: string;
}

export type KindleUploadResult = KindleSendResult;

/** Response from `POST /api/shared-epubs/{id}/send-to-kindle`. */
export interface SendToKindleResponse {
  status: string;
  to: string;
  filename: string;
  message: string;
}

/* ------------------------------------------------------------------ */
/* Imports                                                              */
/* ------------------------------------------------------------------ */

export interface ImportResult {
  source: string;
  imported: number;
  updated: number;
  skipped: number;
  total_seen: number;
  linked: number;
  sample_titles: string[];
  notes: string[];
}

/** `/api/import/epubs/scan` returns the shared ImportResult shape. */
export type EpubScanResult = ImportResult;
/** `/api/import/epubs` returns the shared ImportResult shape. */
export type EpubImportResult = ImportResult;

export interface EnrichResult {
  checked: number;
  enriched: number;
  remaining: number;
  total_needing_before: number;
}

export interface DetectSeriesResult {
  checked: number;
  matched: number;
  remaining: number;
  total_needing_before: number;
  llm_used: boolean;
  llm_provider?: string;
  [key: string]: unknown;
}

export interface HardcoverStatus {
  configured: boolean;
  ok: boolean;
  username?: string;
  name?: string;
  books_count?: number;
  error?: string;
}

/* ------------------------------------------------------------------ */
/* Taste profile                                                        */
/* ------------------------------------------------------------------ */

export interface TasteProfilePreferences {
  favorite_tropes: string[];
  avoid_tropes: string[];
  avoid_warnings: string[];
  favorite_authors: string[];
  preferred_spice: string;
  preferred_pacing: string;
  preferred_length: string;
  extra_notes: string;
}

export interface TasteProfileStats {
  total_books: number;
  read: number;
  to_read: number;
  currently_reading: number;
  dnf_or_dismissed: number;
  rated: number;
  avg_rating: number | null;
  total_pages_read: number;
  series_count: number;
  highlights_count?: number;
  books_highlighted?: number;
  in_app_reading_books?: number;
}

export interface TopAuthor {
  author: string;
  count: number;
  avg_rating: number | null;
  score: number;
}

export interface LovedBook {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  spice_rating: number | null;
  tears_rating: number | null;
  would_reread: boolean;
  notes: string;
  cover_url: string;
}

export interface DislikedBook {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  shelf: Shelf;
  dnf_type: DnfType | string;
  dnf_reason: string;
  notes: string;
}

export interface TopGenre {
  name: string;
  count: number;
}

export interface YearInReviewTopAuthor {
  author: string;
  count: number;
}

export interface HallOfFameBook {
  id: number;
  title: string;
  author: string;
  rating: number | null;
  spice_rating: number | null;
  cover_url: string;
  date_read: string;
}

export interface MonthlyCount {
  month: string;
  count: number;
}

export interface YearInReview {
  year: number;
  available_years: number[];
  books_read: number;
  pages_read: number;
  avg_rating: number | null;
  avg_spice: number | null;
  top_author: YearInReviewTopAuthor | null;
  hall_of_fame: HallOfFameBook[];
  monthly: MonthlyCount[];
}

export interface HighlightSignalItem {
  id: number;
  book_id: number;
  book_title: string;
  book_author: string;
  chapter_title: string;
  quote: string;
  note: string;
  color: HighlightColor | string;
  mood_tags: string[];
  created_at: string;
}

export interface HighlightSignalsSummary {
  total_highlights: number;
  books_highlighted: number;
  top_mood_tags: string[];
  resonance_themes: string[];
  recent_highlights: HighlightSignalItem[];
  prompt_lines: string[];
}

export interface TasteProfileResponse {
  preferences: TasteProfilePreferences;
  ai_summary: string;
  reader_name: string;
  stats: TasteProfileStats;
  year_in_review: YearInReview;
  top_authors: TopAuthor[];
  loved_books: LovedBook[];
  disliked_books: DislikedBook[];
  top_genres: TopGenre[];
  highlight_signals?: HighlightSignalsSummary;
}

/* ------------------------------------------------------------------ */
/* Settings                                                             */
/* ------------------------------------------------------------------ */

/** Settings visible to the reader (and the safe subset returned pre-auth). */
export interface ReaderSettings {
  effective_llm_provider: string;
  hardcover_configured: boolean;
  t3_configured: boolean;
  kindle_configured: boolean;
  borrowbox_configured?: boolean;
  borrowbox_account_configured?: boolean;
  acsm_authorized?: boolean;
  clippings_count: number;
  admin_name: string;
  reader_name: string;
  gift_note: string;
  gift_note_from: string;
  christmas_greeting_enabled: boolean;
  show_random_clipping: boolean;
  kindle_email: string;
  amazon_domain: string;
  borrowbox_url?: string;
  borrowbox_username?: string;
  borrowbox_pin?: string;
  borrowbox_pin_set?: boolean;
  indyreads_enabled?: boolean;
  indyreads_url?: string;
  smtp_from_email?: string;
  current_user?: UserSummary;
  share_favorites_with_friends?: boolean;
  share_name_on_favorites?: boolean;
  friend_count?: number;
}

/** Full admin settings payload from `/api/admin/settings`. */
export interface AdminSettings extends ReaderSettings {
  llm_provider: string;
  openai_api_key: string;
  openai_api_key_set: boolean;
  openai_base_url: string;
  openai_model: string;
  openai_reasoning_effort: string;
  anthropic_api_key: string;
  anthropic_api_key_set: boolean;
  anthropic_model: string;
  gemini_api_key: string;
  gemini_api_key_set: boolean;
  gemini_model: string;
  ollama_base_url: string;
  ollama_model: string;
  opencode_cli_path: string;
  opencode_model: string;
  hardcover_api_key: string;
  hardcover_api_key_set: boolean;
  epub_language: string;
  epub_formatting_check: string;
  opds_url: string;
  opds_urls: string;
  opds_username: string;
  opds_password: string;
  opds_password_set: boolean;
  mirror_url: string;
  mirror_urls: string;
  mirror_cookie: string;
  mirror_cookie_set: boolean;
  mirror_username: string;
  mirror_password: string;
  mirror_password_set: boolean;
  mirror_api_key: string;
  mirror_api_key_set: boolean;
  mirror_search_path: string;
  zlib_cli_enabled: boolean;
  zlib_cli_path: string;
  zlib_cli_language: string;
  libgen_enabled: boolean;
  libgen_mirrors: string;
  libgen_language: string;
  web_search_enabled: boolean;
  nightmail_api_key: string;
  nightmail_api_key_set: boolean;
  nightmail_base_url: string;
  nightmail_from_email: string;
  smtp_host: string;
  smtp_port: number | null;
  smtp_username: string;
  smtp_password: string;
  smtp_password_set: boolean;
  smtp_from_email: string;
  smtp_use_tls: boolean;
  t3_bridge_url: string;
  t3_bridge_token: string;
  t3_bridge_token_set: boolean;
  t3_provider: string;
  t3_model: string;
}

/** Every writable setting key, all optional (`AppSettingsUpdate`). */
export type SettingsUpdate = components["schemas"]["AppSettingsUpdate"] & {
  share_favorites_with_friends?: boolean | null;
  share_name_on_favorites?: boolean | null;
  borrowbox_url?: string | null;
  borrowbox_username?: string | null;
  borrowbox_pin?: string | null;
  indyreads_enabled?: boolean | null;
  indyreads_url?: string | null;
};

export interface AdminStatus {
  password_configured: boolean;
  password_source: AdminPasswordSource;
  authenticated: boolean;
}

export interface AdminAuthResponse {
  ok: boolean;
  authenticated: boolean;
  password_source: AdminPasswordSource;
}

/* ------------------------------------------------------------------ */
/* Auth, readers & devices                                              */
/* ------------------------------------------------------------------ */

export interface UserSummary {
  id: number;
  slug: string;
  display_name: string;
  is_primary: boolean;
  change_requests_require_approval: boolean;
  daily_auto_fetch_limit?: number;
  created_at?: string;
  updated_at?: string;
}

export interface AdminUser extends UserSummary {
  book_count: number;
  device_count: number;
  pending_wish_count: number;
  auto_fetches_today?: number;
  kindle_email_set: boolean;
  kindle_email: string;
  gift_note: string;
  gift_note_from: string;
}

export interface AdminUserCreate {
  display_name: string;
  slug?: string;
  gift_note?: string;
  gift_note_from?: string;
  change_requests_require_approval?: boolean;
  daily_auto_fetch_limit?: number;
}

export interface AdminUserUpdate {
  display_name?: string | null;
  gift_note?: string | null;
  gift_note_from?: string | null;
  change_requests_require_approval?: boolean | null;
  daily_auto_fetch_limit?: number | null;
}

export interface PairedDevice {
  id: number;
  name: string;
  user_id?: number;
  user_name?: string;
  user_agent: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
}

export interface PairCode {
  id: number;
  label: string;
  user_id?: number;
  user_name?: string;
  created_at: string;
  expires_at: string;
}

export interface PairCodeResponse extends PairCode {
  code: string;
  ttl_minutes: number;
  pair_url: string;
}

export interface PairCodeCreateInput {
  label?: string;
  ttl_minutes?: number | null;
  user_id?: number;
}

export interface PairRedeemInput {
  code: string;
  device_name?: string;
}

export interface AuthStatusResponse {
  auth_enabled: boolean;
  authenticated: boolean;
  via: string;
  device: PairedDevice | null;
  user?: UserSummary | null;
  session_days: number;
}

export interface AuthDevicesResponse {
  auth_enabled: boolean;
  session_days: number;
  public_url: string;
  current_device_id: number | null;
  devices: PairedDevice[];
  active_codes: PairCode[];
}

export interface PairResponse {
  ok: boolean;
  device: PairedDevice;
  user?: UserSummary | null;
  session_days: number;
}

/* ------------------------------------------------------------------ */
/* Releases                                                             */
/* ------------------------------------------------------------------ */

export interface ReleaseAlert {
  id: number;
  alert_type: "series_next" | "author_new";
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  release_date: string;
  published_year: number | null;
  series_name: string;
  series_position: number | null;
  trigger_label: string;
  status: "new" | "seen" | "dismissed" | "added";
  created_at: string;
  updated_at: string;
}

export interface ReleaseRadarResponse {
  unread_count: number;
  last_checked_at: string;
  alerts: ReleaseAlert[];
}

export interface ReleaseCheckResponse {
  new_alerts: number;
  total_active: number;
  unread_count: number;
  checked_series: number;
  checked_authors: number;
  last_checked_at: string;
  alerts: ReleaseAlert[];
}

export interface MarkSeenResponse {
  marked: number;
  unread_count: number;
}

export interface AddReleaseToTbrResponse {
  book: Book;
  alert: ReleaseAlert;
}

/* ------------------------------------------------------------------ */
/* Watch List & Monitored Series                                        */
/* ------------------------------------------------------------------ */

export type WatchlistItemStatus = "watching" | "paused" | "downloaded" | "dismissed";

export interface WatchlistItem {
  id: number;
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  release_date: string;
  published_year: number | null;
  series_name: string;
  series_position: number | null;
  series_id: number | null;
  monitored_series_id: number | null;
  notes: string;
  auto_download: boolean;
  status: WatchlistItemStatus;
  book_id: number | null;
  last_checked_at: string;
  last_check_note: string;
  downloaded_at: string;
  downloaded_source: string;
  is_released: boolean;
  timing_label: string;
  created_at: string;
  updated_at: string;
}

export interface WatchlistItemCreate {
  title: string;
  author?: string;
  isbn?: string;
  cover_url?: string;
  release_date?: string;
  published_year?: number | null;
  series_name?: string;
  series_position?: number | null;
  series_id?: number | null;
  notes?: string;
  auto_download?: boolean;
}

export interface WatchlistItemUpdate {
  title?: string | null;
  author?: string | null;
  isbn?: string | null;
  cover_url?: string | null;
  release_date?: string | null;
  published_year?: number | null;
  series_name?: string | null;
  series_position?: number | null;
  notes?: string | null;
  auto_download?: boolean | null;
  status?: "watching" | "paused" | null;
}

export interface MonitoredSeries {
  id: number;
  series_key: string;
  series_name: string;
  author: string;
  series_id: number | null;
  cover_url: string;
  banner_url: string;
  auto_download: boolean;
  include_novellas: boolean;
  paused: boolean;
  tracked_count: number;
  downloaded_count: number;
  last_checked_at: string;
  last_check_note: string;
  created_at: string;
  updated_at: string;
}

export interface MonitoredSeriesCreate {
  series_name: string;
  author?: string;
  series_id?: number | null;
  cover_url?: string;
  auto_download?: boolean;
  include_novellas?: boolean;
}

export interface MonitoredSeriesUpdate {
  auto_download?: boolean | null;
  include_novellas?: boolean | null;
  paused?: boolean | null;
}

export interface WatchlistOverview {
  items: WatchlistItem[];
  monitored_series: MonitoredSeries[];
  watching_count: number;
  downloaded_count: number;
  monitored_series_count: number;
  last_checked_at: string;
  auto_download_configured: boolean;
}

export interface WatchlistCheckResponse {
  checked_series: number;
  new_series_books: number;
  checked_books: number;
  downloaded: number;
  downloaded_titles: string[];
  last_checked_at: string;
  overview: WatchlistOverview;
}

export interface WatchlistAddSeriesResponse {
  series: MonitoredSeries;
  added_books: number;
  overview: WatchlistOverview;
}

export interface WatchlistDownloadNowResponse {
  downloaded: boolean;
  already_owned?: boolean;
  item: WatchlistItem;
  book_id?: number;
  source?: string;
  filename?: string;
  detail?: string;
}

export interface WatchlistSearchHit {
  title: string;
  author: string;
  isbn: string;
  release_date: string;
  published_year: number | null;
  page_count: number | null;
  cover_url: string;
  description: string;
  genres: string[];
  series_name: string;
  series_position: number | null;
  series_id: number | null;
  in_watchlist: boolean;
  watchlist_id: number | null;
  watchlist_status: WatchlistItemStatus | null;
  library_book_id: number | null;
  library_shelf: Shelf | null;
  has_epub: boolean;
  is_released: boolean;
  timing_label: string;
}

/* ------------------------------------------------------------------ */
/* Change requests (T3 Code)                                            */
/* ------------------------------------------------------------------ */

export type ChangeRequestState =
  | "idle"
  | "preparing"
  | "queued"
  | "starting"
  | "running"
  | "waiting"
  | "pending_approval"
  | "declined"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface ChangeRequest {
  id: number;
  title: string;
  description: string;
  page_context: string;
  requested_by: string;
  user_id?: number;
  user_name?: string;
  thread_id: string;
  thread_link: string;
  status: ChangeRequestState | string;
  last_reply: string;
  reader_summary?: string;
  git_state?: string;
  error: string;
  created_at: string;
  updated_at: string;
}

export interface AdminChangeRequest extends ChangeRequest {
  reader_summary: string;
  technical_details: string;
  git_branch: string;
  commit_sha: string;
  files_changed: string[];
  diff_stat: string;
  git_state: string;
  reverted_commit_sha: string;
}

export interface ChangeRequestDiff {
  request_id: number;
  git_branch: string;
  commit_sha: string;
  subject: string;
  files_changed: string[];
  diff_stat: string;
  diff: string;
  truncated: boolean;
  in_main: boolean;
}

export interface ChangeRequestGitActionResponse {
  ok: boolean;
  action: string;
  message: string;
  redeploying: boolean;
  request: AdminChangeRequest;
}

/** Response from `/api/change-requests/status` (T3 Code bridge health). */
export interface ChangeRequestStatus {
  configured: boolean;
  reachable: boolean;
  detail: string;
  requires_approval?: boolean;
  project?: string;
  provider?: string;
  model?: string;
  wishes_branch?: string;
}

/** Backwards-friendly alias for the bridge-health response. */
export type ChangeRequestStatusResponse = ChangeRequestStatus;

export interface ChangeRequestCreateInput {
  description: string;
  page_context?: string;
  requested_by?: string;
}

export interface ChangeRequestFollowUpInput {
  message: string;
}

export interface ChangeRequestDeclineInput {
  reason?: string;
}

/* ------------------------------------------------------------------ */
/* Artwork, system & misc                                               */
/* ------------------------------------------------------------------ */

export interface GenerateCoverResponse {
  book: Book;
  cover_url: string;
  patched_epubs: number;
}

export interface GenerateCoverInput {
  prompt_hint?: string;
  style_preset?: string;
  style_from_book_id?: number | null;
}

export interface RevertCoverResponse {
  book: Book;
  cover_url: string;
}

export interface HealthResponse {
  status: string;
  app?: string;
  llm_provider?: string;
  hardcover_configured?: boolean;
  sources?: SourceInfo[];
  device_auth_enabled?: boolean;
}

/** Response from `POST /api/profile/summary`. */
export interface ProfileSummaryResponse {
  ai_summary: string;
}

/** Generic delete/revoke response used by several endpoints. */
export interface OkResponse {
  ok: boolean;
}

export interface DeletedResponse {
  deleted: boolean;
}

export interface AuthLogoutResponse {
  ok: boolean;
}

/* ------------------------------------------------------------------ */
/* Offline EPUB Reader & Highlights                                     */
/* ------------------------------------------------------------------ */

export type HighlightColor = "eucalyptus" | "amber" | "rose" | "ink";
export type ReaderTheme = "inherit" | "paper" | "sepia" | "night";

export interface ReadingProgress {
  book_id: number;
  chapter_index: number;
  chapter_href: string;
  chapter_title: string;
  scroll_ratio: number;
  percent: number;
  anchor: string;
  font_size: number;
  theme: ReaderTheme | string;
  reading_seconds: number;
  updated_at: string;
}

export interface ReadingProgressUpdate {
  chapter_index?: number;
  chapter_href?: string;
  chapter_title?: string;
  scroll_ratio?: number;
  percent?: number;
  anchor?: string;
  font_size?: number;
  theme?: ReaderTheme;
  add_reading_seconds?: number;
}

export interface ReaderHighlight {
  id: number;
  book_id: number;
  book_title: string;
  book_author: string;
  chapter_index: number;
  chapter_title: string;
  quote: string;
  note: string;
  color: HighlightColor | string;
  mood_tags: string[];
  anchor: string;
  created_at: string;
  updated_at: string;
}

export interface ReaderHighlightCreate {
  chapter_index: number;
  chapter_title?: string;
  quote: string;
  note?: string;
  color?: HighlightColor;
  mood_tags?: string[];
  anchor?: string;
}

export interface ReaderHighlightUpdate {
  note?: string;
  color?: HighlightColor;
  mood_tags?: string[];
}

export interface ReaderTocItem {
  index: number;
  href: string;
  title: string;
  word_count: number;
  est_minutes: number;
  start_pct: number;
}

export interface ReaderChapter {
  index: number;
  href: string;
  title: string;
  html: string;
  word_count: number;
  paragraph_count: number;
  est_minutes: number;
  start_pct: number;
  end_pct: number;
}

export interface ReaderPackage {
  book_id: number;
  title: string;
  author: string;
  cover_url: string;
  language: string;
  epub_filename: string;
  epub_saved_at: string;
  total_words: number;
  total_chapters: number;
  est_total_minutes: number;
  toc: ReaderTocItem[];
  chapters: ReaderChapter[];
  progress: ReadingProgress | null;
  highlights: ReaderHighlight[];
}

/* ------------------------------------------------------------------ */
/* Admin Library Health & Auto-Repair                                   */
/* ------------------------------------------------------------------ */

export interface AdminHealthSummary {
  health_score: number;
  total_books: number;
  total_epubs: number;
  broken_covers_count: number;
  duplicate_isbn_groups_count: number;
  series_gaps_count: number;
  series_with_gaps_count: number;
  avg_formatting_score: number | null;
  formatting_flagged_count: number;
  formatting_repairable_count: number;
  unscanned_epubs_count: number;
  pending_non_english_count: number;
  active_non_english_count: number;
}

export interface BrokenCoverItem {
  user_id: number;
  user_name: string;
  book_id: number;
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  issue_type: string;
  detail: string;
  has_epub: boolean;
}

export interface DuplicateIsbnBook {
  book_id: number;
  title: string;
  author: string;
  isbn: string;
  shelf: string;
  rating: number | null;
  has_epub: boolean;
  cover_url: string;
  notes_length: number;
}

export interface DuplicateIsbnGroup {
  user_id: number;
  user_name: string;
  isbn: string;
  suggested_keep_book_id: number;
  books: DuplicateIsbnBook[];
}

export interface SeriesGapMissingBook {
  title: string;
  position: number | null;
  isbn: string;
  cover_url: string;
  release_date: string;
  published_year: number | null;
  in_shared_library: boolean;
  on_watchlist: boolean;
}

export interface SeriesGapGroup {
  user_id: number;
  user_name: string;
  series_name: string;
  author: string;
  series_id: number | null;
  owned_count: number;
  total_books: number | null;
  missing_count: number;
  missing_books: SeriesGapMissingBook[];
}

export interface FormattingFlaggedItem {
  user_id: number;
  user_name: string;
  book_id: number;
  title: string;
  author: string;
  epub_filename: string;
  status: EpubQualityStatus;
  score: number;
  repairable: boolean;
  issues: string[];
  checked_at: string;
}

export interface FormattingTrendPoint {
  date: string;
  avg_score: number;
  min_score: number;
  max_score: number;
  sample_count: number;
  ok_count: number;
  warning_count: number;
  poor_count: number;
  repair_count: number;
}

export interface FormattingRecentRepair {
  user_id: number;
  book_id: number;
  book_title: string;
  event_type: string;
  before_score: number;
  after_score: number;
  delta: number;
  recorded_at: string;
}

export interface FormattingHealthOverview {
  total_epubs: number;
  scored_epubs: number;
  unscanned_epubs: number;
  avg_score: number | null;
  ok_count: number;
  warning_count: number;
  poor_count: number;
  repairable_count: number;
  flagged: FormattingFlaggedItem[];
  trends: FormattingTrendPoint[];
  recent_repairs: FormattingRecentRepair[];
}

export interface RemovedNonEnglishTitle {
  id: number;
  user_id: number;
  user_name: string;
  book_id: number | null;
  title: string;
  author: string;
  isbn: string;
  detected_language: string;
  original_filename: string;
  reason: string;
  status: "pending" | "regrabbed" | "dismissed";
  regrabbed_book_id: number | null;
  regrabbed_source: string;
  regrabbed_at: string;
  created_at: string;
  updated_at: string;
}

export interface ActiveNonEnglishEpub {
  user_id: number;
  user_name: string;
  book_id: number;
  title: string;
  author: string;
  isbn: string;
  epub_filename: string;
  detected_language: string;
  reason: string;
}

export interface AdminLibraryHealthReport {
  generated_at: string;
  summary: AdminHealthSummary;
  broken_covers: BrokenCoverItem[];
  duplicate_isbns: DuplicateIsbnGroup[];
  series_gaps: SeriesGapGroup[];
  formatting: FormattingHealthOverview;
  non_english_titles: RemovedNonEnglishTitle[];
  active_non_english_epubs: ActiveNonEnglishEpub[];
}

export interface AdminCoverRepairResponse {
  checked: number;
  repaired: number;
  failed: number;
  results: Array<{
    user_id: number;
    book_id: number;
    title: string;
    repaired: boolean;
    cover_url: string;
    method: string;
  }>;
}

export interface AdminDuplicateMergeResponse {
  user_id: number;
  kept_book_id: number;
  merged_book_ids: number[];
  merged_count: number;
  book: Book | null;
}

export interface AdminSeriesGapRepairResponse {
  user_id: number;
  action: "tbr" | "watchlist";
  title: string;
  watchlist_item_id: number | null;
  book_id: number | null;
  linked_shared_epub: boolean;
}

export interface AdminFormattingRepairResponse {
  checked: number;
  repaired: number;
  results: Array<{
    user_id: number;
    book_id: number;
    title: string;
    repaired: boolean;
    before_score: number;
    after_score: number;
    merged_paragraphs: number;
    rejoined_hyphens: number;
    removed_page_numbers: number;
    reason: string;
  }>;
}

export interface AdminNonEnglishRegrabResponse {
  success: boolean;
  item: RemovedNonEnglishTitle;
  book_id: number | null;
  source_name: string;
  filename: string;
  formatting_score: number | null;
  message: string;
  tried: Array<Record<string, unknown>>;
}

/* ------------------------------------------------------------------ */
/* Household Buddy Reads & Profile Overlap Discovery                    */
/* ------------------------------------------------------------------ */

export interface OverlapMemberSummary {
  user_id: number;
  display_name: string;
  is_named: boolean;
  compatibility_pct: number;
  shared_tbr_count: number;
  shared_reading_count: number;
  mutual_favorites_count: number;
  shared_authors: string[];
  shared_tropes: string[];
}

export interface OverlapReaderRef {
  user_id: number;
  display_name: string;
  is_named: boolean;
  shelf: string;
  rating: number | null;
  progress_pct: number;
}

export interface OverlapBook {
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  series_name: string;
  series_position: number | null;
  my_book_id: number | null;
  my_shelf: string;
  my_progress_pct: number;
  my_rating: number | null;
  has_epub: boolean;
  active_buddy_read_id: number | null;
  matched_tropes: string[];
  other_readers: OverlapReaderRef[];
}

export interface HouseholdOverlaps {
  household_size: number;
  sharing_readers_count: number;
  members: OverlapMemberSummary[];
  shared_tbr: OverlapBook[];
  shared_reading: OverlapBook[];
  mutual_favorites: OverlapBook[];
  overlap_recommendations: OverlapBook[];
}

export interface BuddyReadMember {
  user_id: number;
  display_name: string;
  is_me: boolean;
  book_id: number | null;
  status: string;
  progress_pct: number;
  current_chapter: string;
  joined_at: string;
  updated_at: string;
}

export interface BuddyReadNote {
  id: number;
  buddy_read_id: number;
  user_id: number;
  display_name: string;
  is_mine: boolean;
  progress_pct: number;
  chapter_label: string;
  note: string;
  quote: string;
  spoiler_locked: boolean;
  created_at: string;
}

export interface BuddyRead {
  id: number;
  norm_key: string;
  title: string;
  author: string;
  isbn: string;
  cover_url: string;
  series_name: string;
  series_position: number | null;
  status: "active" | "completed" | "archived";
  target_date: string;
  created_by_user_id: number;
  joined: boolean;
  my_status: string;
  my_book_id: number | null;
  my_progress_pct: number;
  has_epub: boolean;
  viewer_has_epub: boolean;
  shared_epub_id: number | null;
  members: BuddyReadMember[];
  notes: BuddyReadNote[];
  created_at: string;
  updated_at: string;
}

export interface BuddyReadCreateInput {
  book_id?: number | null;
  title?: string;
  author?: string;
  isbn?: string;
  cover_url?: string;
  series_name?: string;
  series_position?: number | null;
  target_date?: string;
  invite_user_ids?: number[];
}

export interface BuddyReadUpdateInput {
  status?: "active" | "completed" | "archived";
  target_date?: string;
  progress_pct?: number;
  current_chapter?: string;
}

export interface BuddyReadNoteCreateInput {
  note: string;
  progress_pct?: number;
  chapter_label?: string;
  quote?: string;
}

/* ------------------------------------------------------------------ */
/* Adobe / ByteBooks ACSM Fulfillment (acsm-calibre-plugin)             */
/* ------------------------------------------------------------------ */

export interface AcsmStatus {
  authorized: boolean;
  account_type: string;
  username: string;
  account_uuid: string;
  is_anonymous: boolean;
  has_bytebooks_cert: boolean;
  has_adobe_cert: boolean;
  client_version: string;
  active_loan_count: number;
  detail: string;
}

export interface AcsmAuthorizeInput {
  mode: "account" | "anonymous";
  email?: string;
  password?: string;
  auth_method?: string;
  replace?: boolean;
}

export interface AcsmLinkAccountInput {
  email: string;
  password: string;
}

export interface AcsmFulfillResult {
  ok: boolean;
  title: string;
  author: string;
  format: "epub" | "pdf";
  filename: string;
  size_bytes: number;
  has_drm: boolean;
  returnable: boolean;
  loan_id: string;
  valid_until: string;
  download_id: string;
  download_url: string;
  saved_to_library: boolean;
  library_status: string;
  book_id: number | null;
  message: string;
}

export interface AcsmLoan {
  loan_id: string;
  book_name: string;
  valid_until: string;
  remaining_label: string;
  is_expired: boolean;
  is_mine: boolean;
  use_bytebooks: boolean;
  fulfilled_at: string;
  download_id: string;
  download_url: string;
  filename: string;
  format: string;
}

export interface AcsmLoansResponse {
  loans: AcsmLoan[];
}

export interface AcsmLoanActionResult {
  ok: boolean;
  loan_id: string;
  message: string;
}
