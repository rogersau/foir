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
