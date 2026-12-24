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

    # App & Personalization (override via .env)
    app_name: str = "FOIR — Fuck Off I'm Reading"
    reader_name: str = ""
    gift_note: str = ""
    gift_note_from: str = ""
    admin_name: str = ""
    christmas_greeting_enabled: bool = True
    show_random_clipping: bool = True
    share_favorites_with_friends: bool = True
    share_name_on_favorites: bool = False
    data_dir: Path = Path("./data")
    books_dir: Path = Path("./books")
    host: str = "0.0.0.0"
    port: int = 8000

    # Recommendation LLM provider: auto | openai | anthropic | gemini | ollama | opencode | none
    llm_provider: str = "auto"

    # OpenAI / OpenAI-compatible (e.g., OpenCode Go, OpenRouter, Groq)
    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"
    openai_model: str = "gpt-4o-mini"
    openai_reasoning_effort: str = ""

    # OpenCode CLI (`opencode run --model ...`)
    opencode_cli_path: str = ""
    opencode_model: str = "opencode-go/deepseek-v4.1-flash#low"

    # Anthropic
    anthropic_api_key: str = ""
    anthropic_model: str = "claude-3-5-sonnet-latest"

    # Google Gemini
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-helium"

    # Ollama (local)
    ollama_base_url: str = "http://host.docker.internal:11434"
    ollama_model: str = "llama3.1"

    # Book metadata & discovery
    google_books_api_key: str = ""
    hardcover_api_key: str = ""

    # Book sources
    amazon_domain: str = "amazon.com"
    borrowbox_url: str = ""  # e.g. https://bluemountains.borrowbox.com
    borrowbox_username: str = ""  # optional library card barcode for loan sync
    borrowbox_pin: str = ""  # optional library PIN/password (masked)
    indyreads_enabled: bool = False  # NSW public libraries indyreads search link
    indyreads_url: str = "https://indyreads.libraries.nsw.gov.au"
    epub_language: str = "english"  # default download language ("english"; set "any" to allow all)
    epub_formatting_check: str = "prefer_clean"  # prefer_clean | strict | off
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
    zlib_cli_language: str = "english"  # --language filter (default "english"; set "any" to disable)

    # LibGen source modeled on obsfx/libgen-downloader (https://github.com/obsfx/libgen-downloader).
    # Fetches mirror lists from the project's remote config.v3.json (with built-in
    # fallbacks) and fails over across LibGen+ and LibGen SPA download mirrors.
    libgen_enabled: bool = True
    libgen_mirrors: str = ""  # optional comma-separated custom LibGen+ mirror URLs
    libgen_language: str = "english"  # language filter (default "english"; set "any" to disable)

    # Opt-in web-search fallback: search the public web for openly hosted
    # direct .epub links. Disabled by default.
    web_search_enabled: bool = False

    # Send-to-Kindle delivery (Nightmail API or SMTP)
    kindle_email: str = ""
    nightmail_api_key: str = ""
    nightmail_base_url: str = "https://nightmail.dev"
    nightmail_from_email: str = ""
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from_email: str = ""
    smtp_use_tls: bool = True

    # Remote access & device pairing auth (e.g. behind Cloudflare Tunnel)
    device_auth_enabled: bool = False
    device_session_days: int = 365
    pair_code_ttl_minutes: int = 15
    allow_localhost_bypass: bool = True
    public_url: str = ""

    # T3 Code in-app change requests (host-side bridge)
    t3_bridge_url: str = ""
    t3_bridge_token: str = ""
    t3_provider: str = ""
    t3_model: str = ""

    # Admin console (/admin) password & session TTL
    admin_password: str = ""
    admin_session_days: int = 30

    @property
    def db_path(self) -> Path:
        return self.data_dir / "foir.db"


settings = Settings()
