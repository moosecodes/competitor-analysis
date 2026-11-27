from functools import lru_cache

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime configuration, read from environment variables or a .env file."""

    model_config = SettingsConfigDict(
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    openai_api_key: SecretStr
    openai_base_url: str | None = None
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

    @field_validator("openai_base_url", "llm_temperature", mode="before")
    @classmethod
    def _blank_is_none(cls, value: object) -> object:
        return None if value == "" else value


@lru_cache
def get_settings() -> Settings:
    return Settings()
