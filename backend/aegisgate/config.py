"""Typed gateway configuration backed by environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the AegisGate control plane and proxy."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    env: str = Field(default="development", alias="AEGISGATE_ENV")
    database_url: str = Field(
        default="sqlite+aiosqlite:///./aegisgate.db",
        alias="AEGISGATE_DATABASE_URL",
    )
    admin_api_key: str = Field(
        default="ag_admin_dev_secret",
        alias="AEGISGATE_ADMIN_API_KEY",
    )
    require_admin_auth: bool = Field(default=False, alias="AEGISGATE_REQUIRE_ADMIN_AUTH")
    auto_seed: bool = Field(default=True, alias="AEGISGATE_AUTO_SEED")

    # Optional external LLM provider credentials
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    groq_api_key: str | None = Field(default=None, alias="GROQ_API_KEY")
    anthropic_api_key: str | None = Field(default=None, alias="ANTHROPIC_API_KEY")
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    ollama_base_url: str = Field(
        default="http://localhost:11434",
        alias="OLLAMA_BASE_URL",
    )

    # Cache & resilience defaults
    default_cache_ttl_seconds: int = Field(
        default=3600,
        alias="AEGISGATE_DEFAULT_CACHE_TTL_SECONDS",
    )
    default_semantic_threshold: float = Field(
        default=0.88,
        alias="AEGISGATE_DEFAULT_SEMANTIC_THRESHOLD",
    )
    circuit_failure_threshold: int = Field(
        default=3,
        alias="AEGISGATE_CIRCUIT_FAILURE_THRESHOLD",
    )
    circuit_recovery_seconds: int = Field(
        default=30,
        alias="AEGISGATE_CIRCUIT_RECOVERY_SECONDS",
    )
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:3000",
            "http://localhost:5173",
            "http://127.0.0.1:3000",
            "http://127.0.0.1:5173",
        ]
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached runtime settings."""
    return Settings()
