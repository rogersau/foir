"""Pydantic schemas for FOIR API."""

from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


ShelfType = Literal["read", "to-read", "currently-reading", "dnf", "dismissed"]


class BookCreate(BaseModel):
    title: str = Field(..., min_length=1)
    author: str = ""
    isbn: str = ""
    asin: str = ""
    shelf: ShelfType = "to-read"
    rating: int | None = Field(default=None, ge=1, le=5)
    date_read: str = ""
    cover_url: str = ""
    description: str = ""
    published_year: int | None = None
    page_count: int | None = None
    genres: list[str] = Field(default_factory=list)
    tropes: list[str] = Field(default_factory=list)
    notes: str = ""
    source_origin: str = "manual"


class BookUpdate(BaseModel):
    title: str | None = None
    author: str | None = None
    shelf: ShelfType | None = None
    rating: int | None = Field(default=None, ge=0, le=5)
    date_read: str | None = None
    notes: str | None = None
    tropes: list[str] | None = None
    genres: list[str] | None = None


class BookOut(BaseModel):
    id: int
    title: str
    author: str
    isbn: str
    asin: str
    shelf: ShelfType
    rating: int | None
    date_read: str
    cover_url: str
    description: str
    published_year: int | None
    page_count: int | None
    genres: list[str]
    tropes: list[str]
    notes: str
    source_origin: str
    created_at: str
    updated_at: str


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
    standalone_only: bool = False
    completed_series_only: bool = False
    new_releases_only: bool = False
    use_taste_profile: bool = True
    count: int = Field(default=6, ge=1, le=12)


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


class RecommendationResponse(BaseModel):
    provider_used: str
    recommendations: list[BookRecommendation]
    warning: str = ""


class ImportResult(BaseModel):
    source: str
    imported: int
    updated: int
    skipped: int
    total_seen: int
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
    llm_provider: str | None = None
    openai_api_key: str | None = None
    openai_base_url: str | None = None
    openai_model: str | None = None
    anthropic_api_key: str | None = None
    anthropic_model: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    ollama_base_url: str | None = None
    ollama_model: str | None = None
    hardcover_api_key: str | None = None
    amazon_domain: str | None = None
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
    web_search_enabled: bool | None = None
    kindle_email: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_from_email: str | None = None
    smtp_use_tls: bool | None = None
