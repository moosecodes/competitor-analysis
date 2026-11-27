from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: SecretStr
    # Always explicit: if left to the OpenAI SDK, a blank OPENAI_BASE_URL in the container's
    # environment (Docker env_file sets it to "") becomes a URL-less request.
    openai_base_url: str = OPENAI_DEFAULT_BASE_URL
    tavily_api_key: SecretStr

    llm_model: str = "gpt-4o-mini"
    llm_temperature: float | None = 0.0
    embedding_model: str = "text-embedding-3-small"

    # Research budget
    max_queries: int = 12
    max_followup_queries: int = 6
    max_research_rounds: int = 2
    search_results_per_query: int = 5
    search_concurrency: int = 4

    # Retrieval
    retrieval_k: int = 6
    max_context_chunks: int = 40

    # Service: cache, queue and abuse/cost limits
    redis_url: str = "redis://localhost:6379/0"
    report_ttl_hours: int = 24 * 7
    refresh_after_hours: int = 24  # a cached report can be regenerated once it is this old
    reports_per_ip_per_hour: int = 3
    reports_per_day: int = 30
    max_concurrent_jobs: int = 2
    job_timeout_seconds: int = 300

    @field_validator("llm_temperature", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("openai_base_url", mode="before")
    @classmethod
    def _blank_is_default(cls, value: object) -> object:
        return OPENAI_DEFAULT_BASE_URL if value is None or (isinstance(value, str) and not value.strip()) else value

    @field_validator("openai_api_key", "tavily_api_key")
    @classmethod
    def _required(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("is empty; set it in .env or the secrets file")
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()
