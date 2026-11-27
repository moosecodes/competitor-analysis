"""External dependencies of the pipeline, behind small interfaces so tests can swap in fakes."""

from dataclasses import dataclass
from typing import Any, Protocol, TypeVar
from urllib.parse import urlparse

from langchain_core.embeddings import Embeddings
from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

from app.config import Settings

T = TypeVar("T", bound=BaseModel)


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    content: str

    @property
    def domain(self) -> str:
        return urlparse(self.url).netloc.removeprefix("www.")


class LLM(Protocol):
    model_name: str

    async def structured(self, schema: type[T], system: str, user: str) -> tuple[T, Usage]: ...


class Search(Protocol):
    async def search(self, query: str) -> list[SearchHit]: ...


@dataclass
class Services:
    llm: LLM
    search: Search
    embeddings: Embeddings


class OpenAILLM:
    def __init__(self, settings: Settings) -> None:
        from langchain_openai import ChatOpenAI

        kwargs: dict[str, Any] = {
            "model": settings.llm_model,
            "api_key": settings.openai_api_key,
            "base_url": settings.openai_base_url,
            "max_retries": 3,
        }
        if settings.llm_temperature is not None:
            kwargs["temperature"] = settings.llm_temperature
        if settings.llm_reasoning_effort:
            kwargs["reasoning_effort"] = settings.llm_reasoning_effort
        self._chat = ChatOpenAI(**kwargs)
        self.model_name = settings.llm_model

    async def structured(self, schema: type[T], system: str, user: str) -> tuple[T, Usage]:
        runnable = self._chat.with_structured_output(schema, include_raw=True)
        result = await runnable.ainvoke([SystemMessage(system), HumanMessage(user)])
        if result["parsing_error"] is not None or result["parsed"] is None:
            raise ValueError(f"Model did not return a valid {schema.__name__}: {result['parsing_error']}")
        meta = getattr(result["raw"], "usage_metadata", None) or {}
        usage = Usage(meta.get("input_tokens", 0), meta.get("output_tokens", 0))
        return result["parsed"], usage


class TavilySearchClient:
    def __init__(self, settings: Settings) -> None:
        from langchain_tavily import TavilySearch

        self._tool = TavilySearch(
            tavily_api_key=settings.tavily_api_key.get_secret_value(),
            max_results=settings.search_results_per_query,
            search_depth="advanced",
            topic="general",
            include_answer=False,
        )

    async def search(self, query: str) -> list[SearchHit]:
        response = await self._tool.ainvoke({"query": query})
        if not isinstance(response, dict) or "error" in response:
            raise RuntimeError(
                f"Tavily search failed: {response.get('error') if isinstance(response, dict) else response}"
            )
        return [
            SearchHit(title=r.get("title") or r["url"], url=r["url"], content=r.get("content") or "")
            for r in response.get("results", [])
            if r.get("url")
        ]


def build_services(settings: Settings) -> Services:
    from langchain_openai import OpenAIEmbeddings

    return Services(
        llm=OpenAILLM(settings),
        search=TavilySearchClient(settings),
        embeddings=OpenAIEmbeddings(
            model=settings.embedding_model,
            openai_api_key=settings.openai_api_key,
            openai_api_base=settings.openai_base_url,
            # Search snippets are short; skipping the tiktoken length check also
            # avoids downloading tokenizer files at runtime in a read-only container.
            check_embedding_ctx_length=False,
        ),
    )
