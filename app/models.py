"""Pydantic schemas for FOIR API."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


ShelfType = Literal["read", "to-read", "currently-reading", "dnf", "dismissed"]
DnfType = Literal["", "soft", "hard"]
BookFormatType = Literal["", "kindle", "physical", "audiobook", "library"]
DiscoveryDialType = Literal["comfort", "balanced", "hidden_gems"]
SwipeModeType = Literal["discover", "tbr", "friends"]
SwipeEventDecisionType = Literal["yes", "no", "super", "hide", "skip-read"]


class BookCreate(BaseModel):
    title: str = Field(..., min_length=1)
    author: str = ""
    isbn: str = ""
    asin: str = ""
    shelf: ShelfType = "to-read"
    rating: float | None = Field(default=None, ge=0.5, le=5.0)
    spice_rating: int | None = Field(default=None, ge=0, le=5)
    tears_rating: int | None = Field(default=None, ge=0, le=5)
    would_reread: bool = False
    progress_pct: int = Field(default=0, ge=0, le=100)
    date_started: str = ""
    date_read: str = ""
    reread_count: int = Field(default=0, ge=0)
    read_dates: list[str] = Field(default_factory=list)
    dnf_type: DnfType = ""
    dnf_reason: str = ""
    book_format: BookFormatType = ""
    custom_tags: list[str] = Field(default_factory=list)
    cover_url: str = ""
    description: str = ""
    published_year: int | None = None
    page_count: int | None = None
    genres: list[str] = Field(default_factory=list)
    tropes: list[str] = Field(default_factory=list)
    notes: str = ""
    source_origin: str = "manual"
    series_name: str = ""
    series_position: float | None = None
    series_id: int | None = None
    series_total: int | None = None


class BookUpdate(BaseModel):
    title: str | None = None
    author: str | None = None
    shelf: ShelfType | None = None
    rating: float | None = Field(default=None, ge=0.0, le=5.0)
    spice_rating: int | None = Field(default=None, ge=-1, le=5)
    tears_rating: int | None = Field(default=None, ge=-1, le=5)
    would_reread: bool | None = None
    progress_pct: int | None = Field(default=None, ge=0, le=100)
    date_started: str | None = None
    date_read: str | None = None
    reread_count: int | None = Field(default=None, ge=0)
    read_dates: list[str] | None = None
    dnf_type: DnfType | None = None
    dnf_reason: str | None = None
    book_format: BookFormatType | None = None
    custom_tags: list[str] | None = None
    notes: str | None = None
    tropes: list[str] | None = None
    genres: list[str] | None = None
    series_name: str | None = None
    series_position: float | None = None
    series_id: int | None = None
    series_total: int | None = None


class SeriesArtGenerateRequest(BaseModel):
    series_name: str = Field(..., min_length=1)
    prompt_hint: str = ""


class BookCoverGenerateRequest(BaseModel):
    prompt_hint: str = ""
    style_preset: str = ""
    style_from_book_id: int | None = None


class BookOut(BaseModel):
    id: int
    title: str
    author: str
    isbn: str
    asin: str
    shelf: ShelfType
    rating: float | None
    spice_rating: int | None = None
    tears_rating: int | None = None
    would_reread: bool = False
    progress_pct: int = 0
    date_started: str = ""
    date_read: str
    reread_count: int = 0
    read_dates: list[str] = Field(default_factory=list)
    dnf_type: str = ""
    dnf_reason: str = ""
    book_format: str = ""
    custom_tags: list[str] = Field(default_factory=list)
    cover_url: str
    original_cover_url: str = ""
    description: str
    published_year: int | None
    page_count: int | None
    genres: list[str]
    tropes: list[str]
    notes: str
    source_origin: str
    series_name: str = ""
    series_position: float | None = None
    series_id: int | None = None
    series_total: int | None = None
    has_epub: bool = False
    epub_filename: str = ""
    epub_saved_at: str = ""
    epub_quality_status: str = ""
    epub_quality_score: int | None = None
    epub_quality_issues: list[str] = Field(default_factory=list)
    epub_quality_repairable: bool = False
    created_at: str
    updated_at: str


class EpubQualitySampleOut(BaseModel):
    before: str = ""
    after: str = ""
    kind: str = "mid_sentence_break"


class EpubQualityReportOut(BaseModel):
    status: Literal["ok", "warning", "poor"] = "ok"
    score: int = 100
    total_words: int = 0
    paragraph_count: int = 0
    paragraph_pairs: int = 0
    mid_sentence_breaks: int = 0
    mid_sentence_break_rate: float = 0.0
    broken_hyphens: int = 0
    stray_page_numbers: int = 0
    running_headers: int = 0
    mojibake_count: int = 0
    wall_of_text_count: int = 0
    br_wall_chapters: int = 0
    double_space_rate: float = 0.0
    image_only: bool = False
    repairable: bool = False
    issues: list[str] = Field(default_factory=list)
    samples: list[EpubQualitySampleOut] = Field(default_factory=list)
    checked_at: str = ""


class BookEpubQualityResponse(BaseModel):
    has_epub: bool = False
    report: EpubQualityReportOut | None = None


class EpubRepairResponse(BaseModel):
    repaired: bool = False
    merged_paragraphs: int = 0
    rejoined_hyphens: int = 0
    removed_page_numbers: int = 0
    collapsed_double_spaces: int = 0
    files_modified: int = 0
    reason: str = ""
    before: EpubQualityReportOut | None = None
    after: EpubQualityReportOut | None = None
    book: BookOut | None = None


class EpubQualityScanItemOut(BaseModel):
    book_id: int
    title: str
    author: str = ""
    epub_filename: str = ""
    status: Literal["ok", "warning", "poor"]
    score: int
    repairable: bool = False
    issues: list[str] = Field(default_factory=list)


class EpubQualityScanResponse(BaseModel):
    total_epubs: int = 0
    scanned: int = 0
    cached: int = 0
    ok_count: int = 0
    warning_count: int = 0
    poor_count: int = 0
    flagged: list[EpubQualityScanItemOut] = Field(default_factory=list)


class SharedEpubOut(BaseModel):
    id: int
    rel_path: str
    filename: str = ""
    title: str = ""
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    description: str = ""
    published_year: int | None = None
    page_count: int | None = None
    genres: list[str] = Field(default_factory=list)
    tropes: list[str] = Field(default_factory=list)
    series_name: str = ""
    series_position: float | None = None
    series_id: int | None = None
    series_total: int | None = None
    series_banner_url: str = ""
    size_bytes: int = 0
    in_my_library: bool = False
    my_book_id: int | None = None
    my_shelf: str = ""
    created_at: str
    updated_at: str


class SharedEpubAddRequest(BaseModel):
    shelf: ShelfType = "to-read"


class ReleaseAlertOut(BaseModel):
    id: int
    alert_type: Literal["series_next", "author_new"]
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    release_date: str = ""
    published_year: int | None = None
    series_name: str = ""
    series_position: float | None = None
    trigger_label: str = ""
    status: Literal["new", "seen", "dismissed", "added"] = "new"
    created_at: str
    updated_at: str


class ReleaseRadarStatusOut(BaseModel):
    unread_count: int = 0
    last_checked_at: str = ""
    alerts: list[ReleaseAlertOut] = Field(default_factory=list)


WatchlistItemStatus = Literal["watching", "paused", "downloaded", "dismissed"]


class WatchlistItemCreate(BaseModel):
    title: str = Field(..., min_length=1)
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    release_date: str = ""
    published_year: int | None = None
    series_name: str = ""
    series_position: float | None = None
    series_id: int | None = None
    notes: str = ""
    auto_download: bool = True


class WatchlistItemUpdate(BaseModel):
    title: str | None = None
    author: str | None = None
    isbn: str | None = None
    cover_url: str | None = None
    release_date: str | None = None
    published_year: int | None = None
    series_name: str | None = None
    series_position: float | None = None
    notes: str | None = None
    auto_download: bool | None = None
    status: Literal["watching", "paused"] | None = None


class WatchlistItemOut(BaseModel):
    id: int
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    release_date: str = ""
    published_year: int | None = None
    series_name: str = ""
    series_position: float | None = None
    series_id: int | None = None
    monitored_series_id: int | None = None
    notes: str = ""
    auto_download: bool = True
    status: WatchlistItemStatus = "watching"
    book_id: int | None = None
    last_checked_at: str = ""
    last_check_note: str = ""
    downloaded_at: str = ""
    downloaded_source: str = ""
    is_released: bool = False
    timing_label: str = ""
    created_at: str
    updated_at: str


class MonitoredSeriesCreate(BaseModel):
    series_name: str = Field(..., min_length=1)
    author: str = ""
    series_id: int | None = None
    cover_url: str = ""
    auto_download: bool = True
    include_novellas: bool = False


class MonitoredSeriesUpdate(BaseModel):
    auto_download: bool | None = None
    include_novellas: bool | None = None
    paused: bool | None = None


class MonitoredSeriesOut(BaseModel):
    id: int
    series_key: str
    series_name: str
    author: str = ""
    series_id: int | None = None
    cover_url: str = ""
    banner_url: str = ""
    auto_download: bool = True
    include_novellas: bool = False
    paused: bool = False
    tracked_count: int = 0
    downloaded_count: int = 0
    last_checked_at: str = ""
    last_check_note: str = ""
    created_at: str
    updated_at: str


class WatchlistOverviewOut(BaseModel):
    items: list[WatchlistItemOut] = Field(default_factory=list)
    monitored_series: list[MonitoredSeriesOut] = Field(default_factory=list)
    watching_count: int = 0
    downloaded_count: int = 0
    monitored_series_count: int = 0
    last_checked_at: str = ""
    auto_download_configured: bool = False


class WatchlistCheckOut(BaseModel):
    checked_series: int = 0
    new_series_books: int = 0
    checked_books: int = 0
    downloaded: int = 0
    downloaded_titles: list[str] = Field(default_factory=list)
    last_checked_at: str = ""
    overview: WatchlistOverviewOut


class TasteProfilePreferences(BaseModel):
    favorite_tropes: list[str] = Field(default_factory=list)
    avoid_tropes: list[str] = Field(default_factory=list)
    avoid_warnings: list[str] = Field(default_factory=list)
    favorite_authors: list[str] = Field(default_factory=list)
    preferred_spice: str = "any"
    preferred_pacing: str = "any"
    preferred_length: str = "any"
    extra_notes: str = ""


class TasteProfileOut(BaseModel):
    preferences: TasteProfilePreferences
    ai_summary: str
    reader_name: str = ""
    stats: dict
    year_in_review: dict = Field(default_factory=dict)
    top_authors: list[dict]
    loved_books: list[dict]
    disliked_books: list[dict]
    top_genres: list[dict]
    highlight_signals: dict = Field(default_factory=dict)


class RecommendationRequest(BaseModel):
    tropes: list[str] = Field(default_factory=list)
    similar_books: list[str] = Field(default_factory=list)
    similar_authors: list[str] = Field(default_factory=list)
    mood_prompt: str = ""
    spice_level: str = "any"
    length_pref: str = "any"
    avoid_warnings: list[str] = Field(default_factory=list)
    avoid_tropes: list[str] = Field(default_factory=list)
    standalone_only: bool = False
    completed_series_only: bool = False
    new_releases_only: bool = False
    use_taste_profile: bool = True
    discovery_dial: DiscoveryDialType = "balanced"
    count: int = Field(default=6, ge=1, le=12)
    exclude_titles: list[str] = Field(default_factory=list)


class TbrPickRequest(BaseModel):
    tropes: list[str] = Field(default_factory=list)
    mood_prompt: str = ""
    spice_level: str = "any"
    length_pref: str = "any"
    avoid_warnings: list[str] = Field(default_factory=list)
    mode: Literal["mood", "random"] = "mood"
    count: int = Field(default=3, ge=1, le=6)


class SavedMoodCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=60)
    tropes: list[str] = Field(default_factory=list)
    similar_books: list[str] = Field(default_factory=list)
    similar_authors: list[str] = Field(default_factory=list)
    mood_prompt: str = ""
    spice_level: str = "any"
    length_pref: str = "any"
    avoid_warnings: list[str] = Field(default_factory=list)
    avoid_tropes: list[str] = Field(default_factory=list)
    standalone_only: bool = False
    completed_series_only: bool = False


class SavedMoodOut(SavedMoodCreate):
    id: int
    created_at: str


class SourceOption(BaseModel):
    source_id: str
    source_name: str
    kind: Literal["link", "epub"]
    label: str
    url: str = ""
    file_id: str = ""
    format: str = ""
    can_send_to_kindle: bool = False
    details: str = ""


class BookRecommendation(BaseModel):
    title: str
    author: str
    isbn: str = ""
    published_year: int | None = None
    page_count: int | None = None
    cover_url: str = ""
    description: str = ""
    reason: str = ""
    matched_tropes: list[str] = Field(default_factory=list)
    genres: list[str] = Field(default_factory=list)
    verified: bool = False
    sources: list[SourceOption] = Field(default_factory=list)
    enriching: bool = False
    friend_loved_count: int = 0
    friend_loved_label: str = ""


class RecommendationResponse(BaseModel):
    provider_used: str
    recommendations: list[BookRecommendation]
    warning: str = ""
    recommendation_id: int | None = None


RecommendationJobStatus = Literal[
    "queued", "running", "enriching", "completed", "failed", "cancelled"
]


class RecommendationJobOut(BaseModel):
    id: str
    status: RecommendationJobStatus
    stage: str = "queued"
    stage_message: str = ""
    request: dict = Field(default_factory=dict)
    provider_used: str = ""
    warning: str = ""
    recommendations: list[BookRecommendation] = Field(default_factory=list)
    enriched_count: int = 0
    total_count: int = 0
    recommendation_id: int | None = None
    error: str = ""
    created_at: str
    updated_at: str


class RecommendationFeedbackCreate(BaseModel):
    recommendation_id: int | None = None
    title: str = Field(..., min_length=1)
    author: str = ""
    action: Literal["to-read", "currently-reading", "read", "dismissed", "dnf", "grab", "rating"]
    rating: int | None = Field(default=None, ge=1, le=5)
    book: dict = Field(default_factory=dict)


class SwipeVote(BaseModel):
    title: str = Field(..., min_length=1)
    author: str = ""
    decision: Literal["yes", "no", "super", "hide"]
    tropes: list[str] = Field(default_factory=list)
    vibe: str = ""
    spice_level: str = ""


class SwipeVoteRecordRequest(BaseModel):
    title: str = Field(..., min_length=1)
    author: str = ""
    decision: SwipeEventDecisionType
    tropes: list[str] = Field(default_factory=list)
    vibe: str = ""
    spice_level: str = ""


class SwipeCard(BaseModel):
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    quote: str = ""
    blurb: str = ""
    tropes: list[str] = Field(default_factory=list)
    vibe: str = ""
    spice_level: str = "any"
    published_year: int | None = None
    page_count: int | None = None
    verified: bool = False
    comp_hook: str = ""
    why_for_you: str = ""
    opening_line: str = ""
    red_flag: str = ""
    series_name: str = ""
    series_position: float | None = None
    series_total: int | None = None
    series_status: str = ""
    community_rating: float | None = None
    book_id: int | None = None
    has_epub: bool = False
    friend_loved_count: int = 0
    friend_loved_label: str = ""


class FriendFavoriteOut(BaseModel):
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    description: str = ""
    published_year: int | None = None
    page_count: int | None = None
    genres: list[str] = Field(default_factory=list)
    tropes: list[str] = Field(default_factory=list)
    series_name: str = ""
    series_position: float | None = None
    series_total: int | None = None
    friend_count: int = 1
    avg_rating: float = 5.0
    friend_label: str = ""
    has_epub: bool = False
    in_my_library: bool = False
    my_book_id: int | None = None
    my_shelf: str = ""


class SwipeDeckRequest(BaseModel):
    votes: list[SwipeVote] = Field(default_factory=list)
    pinned_tropes: list[str] = Field(default_factory=list)
    vetoed_tropes: list[str] = Field(default_factory=list)
    exclude_titles: list[str] = Field(default_factory=list)
    mode: SwipeModeType = "discover"
    discovery_dial: DiscoveryDialType = "balanced"
    seed_book_id: int | None = None
    exclude_tbr: bool = True
    count: int = Field(default=6, ge=2, le=12)


class SwipeDeckResponse(BaseModel):
    provider_used: str
    cards: list[SwipeCard] = Field(default_factory=list)
    warning: str = ""
    mode: SwipeModeType = "discover"
    seed_book_title: str = ""


class SwipeSuperFetchRequest(BaseModel):
    book_id: int | None = None
    title: str = Field(..., min_length=1)
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    description: str = ""
    published_year: int | None = None
    page_count: int | None = None
    tropes: list[str] = Field(default_factory=list)
    series_name: str = ""
    series_position: float | None = None
    series_total: int | None = None


class SwipeSuperFetchOut(BaseModel):
    status: Literal[
        "already_owned", "linked_shared", "fetched", "quota_reached", "not_found"
    ]
    book: BookOut
    has_epub: bool = False
    source_name: str = ""
    filename: str = ""
    used_quota: bool = False
    daily_limit: int = 0
    remaining_today: int | None = None
    message: str = ""


class SwipeSynthesizeRequest(BaseModel):
    votes: list[SwipeVote] = Field(..., min_length=1)
    pinned_tropes: list[str] = Field(default_factory=list)
    vetoed_tropes: list[str] = Field(default_factory=list)


class SwipeMoodProfileOut(BaseModel):
    provider_used: str
    suggested_name: str
    vibe_summary: str
    tropes: list[str] = Field(default_factory=list)
    avoid_tropes: list[str] = Field(default_factory=list)
    avoid_warnings: list[str] = Field(default_factory=list)
    mood_prompt: str = ""
    spice_level: str = "any"
    length_pref: str = "any"
    similar_books: list[str] = Field(default_factory=list)
    similar_authors: list[str] = Field(default_factory=list)
    standalone_only: bool = False
    completed_series_only: bool = False


class ImportResult(BaseModel):
    source: str
    imported: int
    updated: int
    skipped: int
    total_seen: int
    linked: int = 0
    sample_titles: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class SendToKindleRequest(BaseModel):
    title: str
    author: str = ""
    source_id: str
    file_id: str = ""
    url: str = ""
    kindle_email: str = ""


class AppSettingsUpdate(BaseModel):
    reader_name: str | None = None
    gift_note: str | None = None
    gift_note_from: str | None = None
    christmas_greeting_enabled: bool | None = None
    show_random_clipping: bool | None = None
    share_favorites_with_friends: bool | None = None
    share_name_on_favorites: bool | None = None
    llm_provider: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None
    openai_reasoning_effort: str | None = None
    anthropic_api_key: str | None = None
    anthropic_model: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    opencode_cli_path: str | None = None
    opencode_model: str | None = None
    hardcover_api_key: str | None = None
    amazon_domain: str | None = None
    borrowbox_url: str | None = None
    borrowbox_username: str | None = None
    borrowbox_pin: str | None = None
    indyreads_enabled: bool | None = None
    indyreads_url: str | None = None
    epub_language: str | None = None
    epub_formatting_check: str | None = None
    opds_url: str | None = None
    opds_urls: str | None = None
    opds_username: str | None = None
    opds_password: str | None = None
    mirror_url: str | None = None
    mirror_urls: str | None = None
    mirror_cookie: str | None = None
    mirror_username: str | None = None
    mirror_password: str | None = None
    mirror_api_key: str | None = None
    mirror_search_path: str | None = None
    zlib_cli_enabled: bool | None = None
    zlib_cli_path: str | None = None
    zlib_cli_language: str | None = None
    libgen_enabled: bool | None = None
    libgen_mirrors: str | None = None
    libgen_language: str | None = None
    web_search_enabled: bool | None = None
    kindle_email: str | None = None
    nightmail_api_key: str | None = None
    nightmail_base_url: str | None = None
    nightmail_from_email: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_use_tls: bool | None = None
    t3_bridge_url: str | None = None
    t3_bridge_token: str | None = None
    t3_provider: str | None = None
    t3_model: str | None = None


class PairCodeCreateRequest(BaseModel):
    label: str = Field(default="", max_length=80)
    ttl_minutes: int | None = Field(default=None, ge=1, le=1440)
    user_id: int = Field(default=1, ge=1)


class SelfPairCodeCreateRequest(BaseModel):
    label: str = Field(default="Home Screen app", max_length=80)


class UserSummaryOut(BaseModel):
    id: int
    slug: str
    display_name: str
    is_primary: bool
    change_requests_require_approval: bool
    daily_auto_fetch_limit: int = 0
    created_at: str
    updated_at: str


class AdminUserOut(UserSummaryOut):
    book_count: int = 0
    device_count: int = 0
    pending_wish_count: int = 0
    auto_fetches_today: int = 0
    kindle_email_set: bool = False
    kindle_email: str = ""
    gift_note: str = ""
    gift_note_from: str = ""


class AdminUserCreate(BaseModel):
    display_name: str = Field(..., min_length=1, max_length=80)
    slug: str = Field(default="", max_length=40)
    gift_note: str = Field(default="", max_length=1000)
    gift_note_from: str = Field(default="", max_length=80)
    change_requests_require_approval: bool = True
    daily_auto_fetch_limit: int = Field(default=3, ge=0, le=100)


class AdminUserUpdate(BaseModel):
    display_name: str | None = Field(default=None, max_length=80)
    gift_note: str | None = Field(default=None, max_length=1000)
    gift_note_from: str | None = Field(default=None, max_length=80)
    change_requests_require_approval: bool | None = None
    daily_auto_fetch_limit: int | None = Field(default=None, ge=0, le=100)


class PairRedeemRequest(BaseModel):
    code: str = Field(..., min_length=4, max_length=32)
    device_name: str = Field(default="", max_length=80)


class ChangeRequestCreate(BaseModel):
    description: str = Field(..., min_length=3, max_length=6000)
    page_context: str = Field(default="", max_length=120)
    requested_by: str = Field(default="", max_length=80)


class ChangeRequestFollowUp(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)


class ChangeRequestOut(BaseModel):
    id: int
    user_id: int = 1
    user_name: str = ""
    title: str
    description: str
    page_context: str
    requested_by: str
    thread_id: str
    thread_link: str
    status: str
    last_reply: str
    reader_summary: str = ""
    git_state: str = ""
    error: str
    created_at: str
    updated_at: str


class ChangeRequestDecline(BaseModel):
    reason: str = Field(default="", max_length=600)


class AdminChangeRequestOut(ChangeRequestOut):
    technical_details: str = ""
    git_branch: str = ""
    commit_sha: str = ""
    files_changed: list[str] = Field(default_factory=list)
    diff_stat: str = ""
    reverted_commit_sha: str = ""


class ChangeRequestDiffOut(BaseModel):
    request_id: int
    git_branch: str = ""
    commit_sha: str = ""
    subject: str = ""
    files_changed: list[str] = Field(default_factory=list)
    diff_stat: str = ""
    diff: str = ""
    truncated: bool = False
    in_main: bool = False


class ChangeRequestGitActionOut(BaseModel):
    ok: bool = True
    action: str
    message: str = ""
    redeploying: bool = False
    request: AdminChangeRequestOut


class AdminPasswordRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class AdminSetupRequest(BaseModel):
    password: str = Field(..., min_length=6, max_length=256)


class AdminPasswordChangeRequest(BaseModel):
    current_password: str = Field(..., min_length=1, max_length=256)
    new_password: str = Field(..., min_length=6, max_length=256)


# ---------- Offline EPUB Reader & Highlights ----------

HighlightColorType = Literal["eucalyptus", "amber", "rose", "ink"]
ReaderThemeType = Literal["inherit", "paper", "sepia", "night"]


class ReadingProgressUpdate(BaseModel):
    chapter_index: int = Field(default=0, ge=0)
    chapter_href: str = ""
    chapter_title: str = ""
    scroll_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    percent: float = Field(default=0.0, ge=0.0, le=100.0)
    anchor: str = ""
    font_size: int | None = Field(default=None, ge=12, le=32)
    theme: ReaderThemeType | None = None
    add_reading_seconds: int = Field(default=0, ge=0, le=86400)


class ReadingProgressOut(BaseModel):
    book_id: int
    chapter_index: int = 0
    chapter_href: str = ""
    chapter_title: str = ""
    scroll_ratio: float = 0.0
    percent: float = 0.0
    anchor: str = ""
    font_size: int = 18
    theme: str = "inherit"
    reading_seconds: int = 0
    updated_at: str = ""


class ReaderHighlightCreate(BaseModel):
    chapter_index: int = Field(default=0, ge=0)
    chapter_title: str = ""
    quote: str = Field(..., min_length=1, max_length=4000)
    note: str = Field(default="", max_length=2000)
    color: HighlightColorType = "eucalyptus"
    mood_tags: list[str] = Field(default_factory=list)
    anchor: str = Field(default="", max_length=120)


class ReaderHighlightUpdate(BaseModel):
    note: str | None = Field(default=None, max_length=2000)
    color: HighlightColorType | None = None
    mood_tags: list[str] | None = None


class ReaderHighlightOut(BaseModel):
    id: int
    book_id: int
    book_title: str
    book_author: str = ""
    chapter_index: int = 0
    chapter_title: str = ""
    quote: str
    note: str = ""
    color: str = "eucalyptus"
    mood_tags: list[str] = Field(default_factory=list)
    anchor: str = ""
    created_at: str
    updated_at: str


class ReaderTocItemOut(BaseModel):
    index: int
    href: str
    title: str
    word_count: int = 0
    est_minutes: int = 1
    start_pct: float = 0.0


class ReaderChapterOut(BaseModel):
    index: int
    href: str
    title: str
    html: str
    word_count: int = 0
    paragraph_count: int = 0
    est_minutes: int = 1
    start_pct: float = 0.0
    end_pct: float = 0.0


class ReaderPackageOut(BaseModel):
    book_id: int
    title: str
    author: str = ""
    cover_url: str = ""
    language: str = ""
    epub_filename: str = ""
    epub_saved_at: str = ""
    total_words: int = 0
    total_chapters: int = 0
    est_total_minutes: int = 1
    toc: list[ReaderTocItemOut] = Field(default_factory=list)
    chapters: list[ReaderChapterOut] = Field(default_factory=list)
    progress: ReadingProgressOut | None = None
    highlights: list[ReaderHighlightOut] = Field(default_factory=list)


# ---------- Admin Library Health & Auto-Repair ----------


class AdminHealthSummaryOut(BaseModel):
    health_score: int = 100
    total_books: int = 0
    total_epubs: int = 0
    broken_covers_count: int = 0
    duplicate_isbn_groups_count: int = 0
    series_gaps_count: int = 0
    series_with_gaps_count: int = 0
    avg_formatting_score: float | None = None
    formatting_flagged_count: int = 0
    formatting_repairable_count: int = 0
    unscanned_epubs_count: int = 0
    pending_non_english_count: int = 0
    active_non_english_count: int = 0


class BrokenCoverItemOut(BaseModel):
    user_id: int
    user_name: str = ""
    book_id: int
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    issue_type: str
    detail: str = ""
    has_epub: bool = False


class DuplicateIsbnBookOut(BaseModel):
    book_id: int
    title: str
    author: str = ""
    isbn: str = ""
    shelf: str = ""
    rating: float | None = None
    has_epub: bool = False
    cover_url: str = ""
    notes_length: int = 0


class DuplicateIsbnGroupOut(BaseModel):
    user_id: int
    user_name: str = ""
    isbn: str
    suggested_keep_book_id: int
    books: list[DuplicateIsbnBookOut] = Field(default_factory=list)


class SeriesGapMissingBookOut(BaseModel):
    title: str
    position: float | None = None
    isbn: str = ""
    cover_url: str = ""
    release_date: str = ""
    published_year: int | None = None
    in_shared_library: bool = False
    on_watchlist: bool = False


class SeriesGapGroupOut(BaseModel):
    user_id: int
    user_name: str = ""
    series_name: str
    author: str = ""
    series_id: int | None = None
    owned_count: int = 0
    total_books: int | None = None
    missing_count: int = 0
    missing_books: list[SeriesGapMissingBookOut] = Field(default_factory=list)


class FormattingFlaggedItemOut(BaseModel):
    user_id: int
    user_name: str = ""
    book_id: int
    title: str
    author: str = ""
    epub_filename: str = ""
    status: Literal["ok", "warning", "poor"]
    score: int
    repairable: bool = False
    issues: list[str] = Field(default_factory=list)
    checked_at: str = ""


class FormattingTrendPointOut(BaseModel):
    date: str
    avg_score: float
    min_score: int
    max_score: int
    sample_count: int
    ok_count: int = 0
    warning_count: int = 0
    poor_count: int = 0
    repair_count: int = 0


class FormattingRecentRepairOut(BaseModel):
    user_id: int
    book_id: int
    book_title: str = ""
    event_type: str = "repair"
    before_score: int
    after_score: int
    delta: int
    recorded_at: str = ""


class FormattingHealthOverviewOut(BaseModel):
    total_epubs: int = 0
    scored_epubs: int = 0
    unscanned_epubs: int = 0
    avg_score: float | None = None
    ok_count: int = 0
    warning_count: int = 0
    poor_count: int = 0
    repairable_count: int = 0
    flagged: list[FormattingFlaggedItemOut] = Field(default_factory=list)
    trends: list[FormattingTrendPointOut] = Field(default_factory=list)
    recent_repairs: list[FormattingRecentRepairOut] = Field(default_factory=list)


class RemovedNonEnglishTitleOut(BaseModel):
    id: int
    user_id: int
    user_name: str = ""
    book_id: int | None = None
    title: str
    author: str = ""
    isbn: str = ""
    detected_language: str = ""
    original_filename: str = ""
    reason: str = ""
    status: Literal["pending", "regrabbed", "dismissed"] = "pending"
    regrabbed_book_id: int | None = None
    regrabbed_source: str = ""
    regrabbed_at: str = ""
    created_at: str
    updated_at: str


class ActiveNonEnglishEpubOut(BaseModel):
    user_id: int
    user_name: str = ""
    book_id: int
    title: str
    author: str = ""
    isbn: str = ""
    epub_filename: str = ""
    detected_language: str = ""
    reason: str = ""


class AdminLibraryHealthOut(BaseModel):
    generated_at: str
    summary: AdminHealthSummaryOut
    broken_covers: list[BrokenCoverItemOut] = Field(default_factory=list)
    duplicate_isbns: list[DuplicateIsbnGroupOut] = Field(default_factory=list)
    series_gaps: list[SeriesGapGroupOut] = Field(default_factory=list)
    formatting: FormattingHealthOverviewOut
    non_english_titles: list[RemovedNonEnglishTitleOut] = Field(default_factory=list)
    active_non_english_epubs: list[ActiveNonEnglishEpubOut] = Field(default_factory=list)


class AdminHealthScanRequest(BaseModel):
    user_id: int | None = None
    refresh_formatting: bool = False
    scan_language: bool = True


class AdminCoverRepairRequest(BaseModel):
    user_id: int | None = None
    book_id: int | None = None
    limit: int = Field(default=25, ge=1, le=100)


class AdminCoverRepairItemOut(BaseModel):
    user_id: int
    book_id: int
    title: str
    repaired: bool
    cover_url: str = ""
    method: str = ""


class AdminCoverRepairOut(BaseModel):
    checked: int = 0
    repaired: int = 0
    failed: int = 0
    results: list[AdminCoverRepairItemOut] = Field(default_factory=list)


class AdminDuplicateMergeRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    keep_book_id: int = Field(..., ge=1)
    merge_book_ids: list[int] = Field(..., min_length=1)


class AdminDuplicateMergeOut(BaseModel):
    user_id: int
    kept_book_id: int
    merged_book_ids: list[int] = Field(default_factory=list)
    merged_count: int = 0
    book: BookOut | None = None


class AdminSeriesGapRepairRequest(BaseModel):
    user_id: int = Field(..., ge=1)
    series_name: str = Field(..., min_length=1)
    title: str = Field(..., min_length=1)
    author: str = ""
    position: float | None = None
    series_id: int | None = None
    isbn: str = ""
    cover_url: str = ""
    action: Literal["tbr", "watchlist"] = "tbr"


class AdminSeriesGapRepairOut(BaseModel):
    user_id: int
    action: Literal["tbr", "watchlist"]
    title: str
    watchlist_item_id: int | None = None
    book_id: int | None = None
    linked_shared_epub: bool = False


class AdminFormattingRepairRequest(BaseModel):
    user_id: int | None = None
    book_id: int | None = None
    limit: int = Field(default=25, ge=1, le=100)


class AdminFormattingRepairItemOut(BaseModel):
    user_id: int
    book_id: int
    title: str
    repaired: bool
    before_score: int = 0
    after_score: int = 0
    merged_paragraphs: int = 0
    rejoined_hyphens: int = 0
    removed_page_numbers: int = 0
    reason: str = ""


class AdminFormattingRepairOut(BaseModel):
    checked: int = 0
    repaired: int = 0
    results: list[AdminFormattingRepairItemOut] = Field(default_factory=list)


class AdminNonEnglishRecordRequest(BaseModel):
    user_id: int = Field(default=1, ge=1)
    book_id: int | None = None
    title: str = Field(default="", max_length=300)
    author: str = Field(default="", max_length=200)
    isbn: str = Field(default="", max_length=40)
    detected_language: str = Field(default="", max_length=40)
    reason: str = Field(default="", max_length=400)
    quarantine_epub: bool = False


class AdminNonEnglishRegrabOut(BaseModel):
    success: bool = False
    item: RemovedNonEnglishTitleOut
    book_id: int | None = None
    source_name: str = ""
    filename: str = ""
    formatting_score: int | None = None
    message: str = ""
    tried: list[dict] = Field(default_factory=list)


# ---------- Household Buddy Reads & Profile Overlap Discovery ----------


class OverlapMemberSummaryOut(BaseModel):
    user_id: int
    display_name: str
    is_named: bool = False
    compatibility_pct: int = 0
    shared_tbr_count: int = 0
    shared_reading_count: int = 0
    mutual_favorites_count: int = 0
    shared_authors: list[str] = Field(default_factory=list)
    shared_tropes: list[str] = Field(default_factory=list)


class OverlapReaderRefOut(BaseModel):
    user_id: int
    display_name: str
    is_named: bool = False
    shelf: str = ""
    rating: float | None = None
    progress_pct: int = 0


class OverlapBookOut(BaseModel):
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    series_name: str = ""
    series_position: float | None = None
    my_book_id: int | None = None
    my_shelf: str = ""
    my_progress_pct: int = 0
    my_rating: float | None = None
    has_epub: bool = False
    active_buddy_read_id: int | None = None
    matched_tropes: list[str] = Field(default_factory=list)
    other_readers: list[OverlapReaderRefOut] = Field(default_factory=list)


class HouseholdOverlapsOut(BaseModel):
    household_size: int = 1
    sharing_readers_count: int = 0
    members: list[OverlapMemberSummaryOut] = Field(default_factory=list)
    shared_tbr: list[OverlapBookOut] = Field(default_factory=list)
    shared_reading: list[OverlapBookOut] = Field(default_factory=list)
    mutual_favorites: list[OverlapBookOut] = Field(default_factory=list)
    overlap_recommendations: list[OverlapBookOut] = Field(default_factory=list)


class BuddyReadCreate(BaseModel):
    book_id: int | None = None
    title: str = Field(default="", max_length=300)
    author: str = Field(default="", max_length=200)
    isbn: str = Field(default="", max_length=40)
    cover_url: str = ""
    series_name: str = ""
    series_position: float | None = None
    target_date: str = Field(default="", max_length=32)
    invite_user_ids: list[int] = Field(default_factory=list)


class BuddyReadUpdate(BaseModel):
    status: Literal["active", "completed", "archived"] | None = None
    target_date: str | None = Field(default=None, max_length=32)
    progress_pct: int | None = Field(default=None, ge=0, le=100)
    current_chapter: str | None = Field(default=None, max_length=200)


class BuddyReadNoteCreate(BaseModel):
    note: str = Field(..., min_length=1, max_length=2000)
    progress_pct: int | None = Field(default=None, ge=0, le=100)
    chapter_label: str = Field(default="", max_length=160)
    quote: str = Field(default="", max_length=1500)


class BuddyReadMemberOut(BaseModel):
    user_id: int
    display_name: str
    is_me: bool = False
    book_id: int | None = None
    status: str = "joined"
    progress_pct: int = 0
    current_chapter: str = ""
    joined_at: str = ""
    updated_at: str = ""


class BuddyReadNoteOut(BaseModel):
    id: int
    buddy_read_id: int
    user_id: int
    display_name: str
    is_mine: bool = False
    progress_pct: int = 0
    chapter_label: str = ""
    note: str
    quote: str = ""
    spoiler_locked: bool = False
    created_at: str


class BuddyReadOut(BaseModel):
    id: int
    norm_key: str = ""
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    series_name: str = ""
    series_position: float | None = None
    status: Literal["active", "completed", "archived"] = "active"
    target_date: str = ""
    created_by_user_id: int
    joined: bool = False
    my_status: str = ""
    my_book_id: int | None = None
    my_progress_pct: int = 0
    has_epub: bool = False
    viewer_has_epub: bool = False
    shared_epub_id: int | None = None
    members: list[BuddyReadMemberOut] = Field(default_factory=list)
    notes: list[BuddyReadNoteOut] = Field(default_factory=list)
    created_at: str
    updated_at: str


class BorrowBoxStatusOut(BaseModel):
    configured: bool = False
    account_configured: bool = False
    base_url: str = ""
    library_name: str = ""
    loan_periods: dict = Field(default_factory=dict)
    logged_in: bool = False
    active_loan_count: int | None = None
    credits: dict = Field(default_factory=dict)
    detail: str = ""


class BorrowBoxLoanOut(BaseModel):
    loan_id: str = ""
    product_id: str = ""
    title: str
    author: str = ""
    isbn: str = ""
    cover_url: str = ""
    media_kind: str = "ebook"
    format: str = ""
    start_ms: int | None = None
    end_ms: int | None = None
    start_date: str = ""
    due_date: str = ""
    due_label: str = ""
    days_left: int | None = None
    renewals_left: int | None = None
    series_name: str = ""
    series_position: float | None = None
    product_url: str = ""


class BorrowBoxLoansResponse(BaseModel):
    library_name: str = ""
    base_url: str = ""
    credits: dict = Field(default_factory=dict)
    loans: list[BorrowBoxLoanOut] = Field(default_factory=list)
    history_totals: dict[str, int] = Field(default_factory=dict)


class BorrowBoxRenewRequest(BaseModel):
    end_ms: int = Field(..., gt=0)


class BorrowBoxLoanActionOut(BaseModel):
    ok: bool = True
    action: str = ""
    product_id: str = ""
    loan_id: str = ""
    end_ms: int | None = None
    due_date: str = ""
    due_label: str = ""
    renewals_left: int | None = None
    product_url: str = ""
    message: str = ""


class AcsmStatusOut(BaseModel):
    authorized: bool = False
    account_type: str = ""
    username: str = ""
    account_uuid: str = ""
    is_anonymous: bool = False
    has_bytebooks_cert: bool = False
    has_adobe_cert: bool = False
    client_version: str = ""
    active_loan_count: int = 0
    detail: str = ""


class AcsmAuthorizeRequest(BaseModel):
    mode: Literal["account", "anonymous"] = "account"
    email: str = ""
    password: str = ""
    auth_method: str = "AdobeID"
    replace: bool = False


class AcsmLinkAccountRequest(BaseModel):
    email: str = Field(..., min_length=1)
    password: str = Field(..., min_length=1)


class AcsmFulfillOut(BaseModel):
    ok: bool = True
    title: str = ""
    author: str = ""
    format: Literal["epub", "pdf"] = "epub"
    filename: str = ""
    size_bytes: int = 0
    has_drm: bool = False
    returnable: bool = False
    loan_id: str = ""
    valid_until: str = ""
    download_id: str = ""
    download_url: str = ""
    saved_to_library: bool = False
    library_status: str = ""
    book_id: int | None = None
    message: str = ""


class AcsmLoanOut(BaseModel):
    loan_id: str
    book_name: str
    valid_until: str = ""
    remaining_label: str = ""
    is_expired: bool = False
    is_mine: bool = True
    use_bytebooks: bool = True
    fulfilled_at: str = ""
    download_id: str = ""
    download_url: str = ""
    filename: str = ""
    format: str = "epub"


class AcsmLoansResponse(BaseModel):
    loans: list[AcsmLoanOut] = Field(default_factory=list)


class AcsmLoanActionRequest(BaseModel):
    loan_id: str = Field(..., min_length=1)


class AcsmLoanActionOut(BaseModel):
    ok: bool = True
    loan_id: str = ""
    message: str = ""
