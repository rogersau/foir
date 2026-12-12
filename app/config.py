"""Application configuration loaded from environment variables and .env."""

from __future__ import annotations

from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # App & Personalization
    app_name: str = "FOIR — Fuck Off I'm Reading"
    reader_name: str = ""
    gift_note: str = ""
    gift_note_from: str = ""
    data_dir: Path = Path("./data")
    books_dir: Path = Path("./books")
    host: str = "0.0.0.0"
    port: int = 8000

    # Recommendation LLM provider: auto | openai | anthropic | gemini | ollama | none
    llm_provider: str = "auto"

    # OpenAI / OpenAI-compatible (e.g., OpenRouter, Groq)
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"

    # Anthropic
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"

    # Google Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"

    # Ollama (local)
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_model: str = "llama3.1"

    # Book metadata & discovery
    google_books_api_key: str = ""
    hardcover_api_key: str = ""

    # Book sources
    amazon_domain: str = "amazon.com"
    opds_url: str = ""
    opds_urls: str = ""  # additional comma-separated OPDS catalogs
    opds_username: str = ""
    opds_password: str = ""

    # Configured mirror (Z-Lib / Anna's Archive-style host YOU control or
    # have an account on). The mirror source only ever contacts hosts listed
    # here, using the credentials below. Leave empty to disable the source.
    # Multiple mirrors may be comma-separated in mirror_urls.
    mirror_url: str = ""
    mirror_urls: str = ""
    mirror_cookie: str = ""
    mirror_username: str = ""
    mirror_password: str = ""
    mirror_api_key: str = ""
    # Optional search-path template, e.g. "/search?q={query}" or "/s/{query}".
    # When empty, common search paths are probed in order.
    mirror_search_path: str = ""

    # Z-Library through the `zlib` CLI (https://github.com/heartleo/zlib).
    # The CLI holds the account session in ~/.config/zlib; FOIR only runs it.
    # Active whenever the binary is found and enabled here.
    zlib_cli_enabled: bool = True
    zlib_cli_path: str = ""  # explicit binary path; empty = `zlib` on PATH
    zlib_cli_language: str = ""  # optional --language filter, e.g. "english"

    # Opt-in web-search fallback: search the public web for openly hosted
    # direct .epub links. Disabled by default.
    web_search_enabled: bool = False

    # Send-to-Kindle SMTP
    kindle_email: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True

    @property
    def db_path(self) -> Path:
        return self.data_dir / "foir.db"


settings = Settings()
