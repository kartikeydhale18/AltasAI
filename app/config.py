from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration loaded from environment variables and optional .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_host: str = "127.0.0.1"
    app_port: int = 8787
    debug: bool = False

    tavily_api_key: str = ""

    database_url: str = "sqlite:///./data/agent_retrieval.db"

    http_timeout_seconds: float = Field(default=15.0, gt=0)
    http_max_response_bytes: int = Field(default=15_000_000, gt=0)
    http_max_redirects: int = Field(default=5, ge=0)

    cache_ttl_seconds: int = Field(default=3600, ge=0)
    cache_enabled: bool = True
    find_adaptive_search: bool = False
    wikipedia_fallback_enabled: bool = True
    wikipedia_min_interval_seconds: float = Field(default=4.5, ge=0)
    find_cache_capacity: int = Field(default=256, ge=1, le=4096)

    ranking_mode: Literal["bm25", "hybrid", "adaptive"] = "bm25"
    max_find_results: int = Field(default=10, ge=1, le=10)
    max_inspect_slices: int = Field(default=200, ge=1, le=200)

    user_agent: str = "FLAME/1.0 (research retrieval; contact: configure USER_AGENT with a team email)"

    # Initial /find ranking weights (normalized to sum to 1.0 by convention)
    weight_relevance: float = Field(default=0.50, ge=0.0, le=1.0)
    weight_trust: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_freshness: float = Field(default=0.20, ge=0.0, le=1.0)
    weight_role: float = Field(default=0.10, ge=0.0, le=1.0)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
