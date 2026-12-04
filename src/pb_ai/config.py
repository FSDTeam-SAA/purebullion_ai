"""Service settings. The only config entry point — read env vars here, nowhere else."""

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"

    # Inbound auth (NestJS → this service)
    service_token: SecretStr = SecretStr("")

    # Backend data APIs (this service → NestJS /api/v1/internal/ai)
    backend_api_base_url: str = "http://localhost:5000/api/v1/internal/ai"
    backend_api_token: SecretStr = SecretStr("")
    backend_api_timeout_s: float = 10.0
    backend_api_max_retries: int = 2

    # LLM + embeddings
    llm_provider: Literal["openai", "fake"] = "openai"
    openai_api_key: SecretStr = SecretStr("")
    openai_base_url: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_model_content: str = "gpt-4o-mini"
    llm_temperature: float = 0.2
    llm_timeout_s: float = 60.0
    embedding_model: str = "text-embedding-3-small"
    # Must match the vector column in the Alembic migration.
    embedding_dimensions: int = 1536

    # Storage
    database_url: str = "postgresql+asyncpg://purebullion:purebullion@localhost:5432/purebullion"
    redis_url: str = "redis://localhost:6379/0"

    # Tiers — values are not final (AGENTS.md §10/§12). A tier missing from
    # tier_limits has no assistant access.
    tier_limits_json: dict[str, int] = Field(default_factory=dict)
    tier_models_json: dict[str, str] = Field(default_factory=dict)
    rate_limit_window_s: int = 86_400

    # Assistant
    assistant_max_tool_rounds: int = 6
    assistant_history_messages: int = 20
    assistant_max_message_chars: int = 4_000

    # Backend data cache TTLs (seconds)
    cache_ttl_quote_s: int = 15
    cache_ttl_overview_s: int = 30
    cache_ttl_history_s: int = 3_600
    cache_ttl_profile_s: int = 21_600
    cache_ttl_earnings_s: int = 3_600
    cache_ttl_news_s: int = 120
    cache_ttl_signals_s: int = 30

    # Knowledge base
    rag_chunk_chars: int = 2_000
    rag_chunk_overlap_chars: int = 200

    # Content generation (drafts only — never auto-published)
    briefing_schedule_enabled: bool = False
    market_timezone: str = "America/New_York"

    @field_validator("database_url")
    @classmethod
    def use_asyncpg_driver(cls, value: str) -> str:
        scheme, separator, address = value.partition("://")
        if separator and scheme in {"postgres", "postgresql"}:
            return f"postgresql+asyncpg://{address}"
        return value

    def tier_limit(self, tier: str) -> int | None:
        return self.tier_limits_json.get(tier.lower())

    def model_for_tier(self, tier: str) -> str:
        return self.tier_models_json.get(tier.lower(), self.llm_model)


@lru_cache
def get_settings() -> Settings:
    return Settings()
