"""
MarketForge AI — Centralised Configuration.

All settings load from environment variables or a .env file.
Every sub-config is a separate Settings class for clean namespacing.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# ── Path constants ────────────────────────────────────────────────────────────
ROOT_DIR    = Path(__file__).resolve().parent.parent.parent.parent  # marketforge-ai/
SRC_DIR     = ROOT_DIR / "src" / "marketforge"
DATA_DIR    = ROOT_DIR / "data"
OUTPUT_DIR  = ROOT_DIR / "outputs"
_ENV_FILE   = str(ROOT_DIR / ".env")

DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


class LLMSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="", env_file=_ENV_FILE, extra="ignore")

    gemini_api_key: str = Field(validation_alias="GEMINI_API_KEY", default="")
    fast_model:     str = "gemini-3.5-flash-lite"
    deep_model:     str = "gemini-3.8-flash"
    cost_cap_usd:   float = 2.00
    max_retries:    int = 3
    request_timeout_s: float = 60.0

    # Model calls made while a visitor waits (marketforge.llm.interactive).
    api_daily_budget_usd: float = Field(validation_alias="API_LLM_DAILY_BUDGET_USD", default=1.00)
    api_deadline_s: float = Field(validation_alias="API_LLM_DEADLINE_S", default=30.0)

    def model_for(self, tier: Literal["fast", "deep"]) -> str:
        """Return the configured model name for a tier."""
        return self.fast_model if tier == "fast" else self.deep_model


class SourceSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    adzuna_app_id:  str = ""
    adzuna_app_key: str = ""
    reed_api_key:   str = ""
    tavily_api_key: str = ""

    # ADZUNA_ENABLED=false stops all calls to Adzuna.
    adzuna_enabled: bool = True
    # BOARD_FINDER_ENABLED=false stops looking for company job boards and marking lost ones.
    board_finder_enabled: bool = True
    # The AI-assisted scraper (docs/plans/PLAN-004.md). In report-only mode it stores no jobs.
    ai_scraper_enabled: bool = False
    ai_scraper_report_only: bool = True
    ai_scraper_run_cap_usd: float = 0.50

    adzuna_daily_quota: int = 200
    reed_daily_quota:   int = 400
    tavily_daily_quota: int = 100

    request_timeout_s:   float = 25.0
    politeness_delay_s:  float = 3.0    # courtesy delay for scraped boards
    max_jobs_per_source: int   = 100


class PipelineSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    ml_prescreen_enabled:   bool  = True
    ml_prescreen_threshold: float = 0.28
    matchmaker_concurrency: int   = 15
    dedup_hash_ttl_days:    int   = 30    # Redis dedup cache TTL
    llm_cache_ttl_days:     int   = 14    # LLM result cache TTL
    snapshot_cache_ttl_s:   int   = 21600 # 6 hours
    # POSTINGS_METHOD: how published figures are counted (SPEC-004). Method 2 is not
    # built yet, so 2 only logs a warning at startup.
    postings_method: int = Field(default=1, ge=1, le=2)


class EmailSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="SMTP_", env_file=_ENV_FILE, extra="ignore")

    host:             str = "smtp.gmail.com"
    port:             int = 587
    user:             str = ""
    password:         str = ""
    recipient_email:  str = Field(default="", validation_alias="REPORT_RECIPIENT_EMAIL")


class ObservabilitySettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    langchain_tracing_v2: str  = Field(default="false", validation_alias="LANGCHAIN_TRACING_V2")
    langchain_api_key:    str  = Field(default="",      validation_alias="LANGCHAIN_API_KEY")
    langchain_project:    str  = Field(default="marketforge-ai", validation_alias="LANGCHAIN_PROJECT")
    mlflow_tracking_uri:  str  = Field(default="http://localhost:5001", validation_alias="MLFLOW_TRACKING_URI")


class ApiSettings(BaseSettings):
    """
    Limits and secrets of the public API. Names start with API_ unless given.

    Rates count requests per client address. The website renders on its server,
    so all its visitors can share one address: raise the market and jobs rates
    with that in mind.
    """
    model_config = SettingsConfigDict(env_prefix="API_", env_file=_ENV_FILE, extra="ignore")

    rate_health_per_minute:  int = Field(default=60,  ge=1)
    rate_market_per_minute:  int = Field(default=100, ge=1)
    rate_jobs_per_minute:    int = Field(default=60,  ge=1)
    rate_career_per_minute:  int = Field(default=5,   ge=1)
    rate_career_per_day:     int = Field(default=20,  ge=1)
    rate_cv_per_hour:        int = Field(default=3,   ge=1)
    rate_metrics_per_minute: int = Field(default=10,  ge=1)
    rate_other_per_minute:   int = Field(default=100, ge=1)
    rate_mcp_per_minute:     int = Field(default=300, ge=1)
    # MCP requests answered at once, over all callers. The database allows 15 connections
    # in all, so the website always keeps most of them.
    mcp_max_active:          int = Field(default=4, ge=1)

    # The market tools for Claude at /mcp (SPEC-008). false makes the address answer 404.
    mcp_enabled: bool = Field(default=True, validation_alias="MCP_ENABLED")

    # CV files are read in a separate process with these limits.
    cv_max_pages:       int   = Field(default=20,  ge=1)
    cv_parse_timeout_s: float = Field(default=15., gt=0)
    cv_parse_memory_mb: int   = Field(default=512, ge=128)

    db_statement_timeout_s: float = Field(default=5., gt=0)
    health_cache_s:         float = Field(default=10., ge=0)
    security_log_days:      int   = Field(default=30, ge=1)

    # /metrics answers 404 while this is empty.
    metrics_token: str = Field(default="", validation_alias="METRICS_TOKEN")
    # Any long random text. See marketforge.utils.ip_hash for what happens without it.
    ip_hash_key:   str = Field(default="", validation_alias="IP_HASH_KEY")


class MonitoringSettings(BaseSettings):
    """Telegram alerts (SPEC-006). Without both values nothing is sent."""

    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    telegram_bot_token: SecretStr = SecretStr("")
    telegram_chat_id: str = ""


class Settings(BaseSettings):
    """Master settings — composes all sub-configs."""
    model_config = SettingsConfigDict(env_file=_ENV_FILE, extra="ignore")

    llm:     LLMSettings     = Field(default_factory=LLMSettings)
    sources: SourceSettings  = Field(default_factory=SourceSettings)
    pipeline: PipelineSettings = Field(default_factory=PipelineSettings)
    email:   EmailSettings   = Field(default_factory=EmailSettings)
    api:     ApiSettings     = Field(default_factory=ApiSettings)
    obs:     ObservabilitySettings = Field(default_factory=ObservabilitySettings)
    monitoring: MonitoringSettings = Field(default_factory=MonitoringSettings)

    database_url:      str = Field(
        default=f"sqlite+aiosqlite:///{DATA_DIR / 'marketforge.db'}",
        validation_alias="DATABASE_URL",
    )
    database_url_sync: str = Field(
        default=f"sqlite:///{DATA_DIR / 'marketforge.db'}",
        validation_alias="DATABASE_URL_SYNC",
    )
    redis_url:     str  = Field(default="redis://localhost:6379/0", validation_alias="REDIS_URL")
    chroma_db_dir: str  = Field(default=str(DATA_DIR / "chroma_db"), validation_alias="CHROMA_DB_DIR")

    environment: Literal["development", "staging", "production"] = "development"
    log_level:   str = "INFO"
    log_format:  Literal["json", "console"] = "console"

    @field_validator("database_url", mode="before")
    @classmethod
    def normalise_async_url(cls, v: str) -> str:
        """Convert Railway's postgresql:// to postgresql+asyncpg:// for async SQLAlchemy."""
        if isinstance(v, str):
            v = v.replace("postgres://", "postgresql+asyncpg://", 1)
            if v.startswith("postgresql://"):
                v = v.replace("postgresql://", "postgresql+asyncpg://", 1)
        return v

    @field_validator("database_url_sync", mode="before")
    @classmethod
    def normalise_sync_url(cls, v: str) -> str:
        """Convert async URLs back to sync for non-async operations."""
        if isinstance(v, str):
            v = v.replace("postgres://", "postgresql+psycopg2://", 1)
            v = v.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
            if v.startswith("postgresql://"):
                v = "postgresql+psycopg2://" + v[len("postgresql://"):]
        return v

    @model_validator(mode="after")
    def derive_sync_url_from_async(self) -> "Settings":
        """
        If DATABASE_URL_SYNC was not explicitly provided and database_url is
        PostgreSQL, derive the sync URL automatically so both engines hit the
        same database on Railway (which only auto-sets DATABASE_URL).
        """
        sqlite_default = f"sqlite:///{DATA_DIR / 'marketforge.db'}"
        if (
            self.database_url_sync == sqlite_default
            and "postgresql" in self.database_url
        ):
            sync_url = (
                self.database_url
                .replace("postgresql+asyncpg://", "postgresql+psycopg2://")
                .replace("postgresql+psycopg://", "postgresql+psycopg2://")
            )
            self.database_url_sync = sync_url
        return self

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


# ── Singleton ──────────────────────────────────────────────────────────────────
settings = Settings()
