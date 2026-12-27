from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "development"
    port: int = 8000
    enable_eval_hooks: bool = True
    mock_providers: bool = False

    database_url: str = "sqlite+aiosqlite:///./tomato.db"
    redis_url: str = ""

    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"

    gemini_api_key: str = ""
    gemini_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"

    openai_api_key: str = ""
    openai_base_url: str = "https://api.openai.com/v1"

    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"

    default_request_timeout_s: float = 25.0
    circuit_breaker_failure_threshold: int = 3
    circuit_breaker_cooldown_s: int = 30
    semantic_cache_threshold: float = 0.90
    semantic_cache_ttl_s: int = 3600
    inr_per_usd: float = 85.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
