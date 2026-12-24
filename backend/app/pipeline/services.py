"""External dependencies of the pipeline, behind small interfaces so tests can swap in fakes."""

import logging
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, TypeVar
from urllib.parse import urlparse

import httpx
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel

from app.config import Settings
from app.pipeline.errors import ServiceFailure

T = TypeVar("T", bound=BaseModel)

TOOL_RETRIES = 2  # asks again when a model answers in prose where it must call a tool


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass(frozen=True)
class SearchHit:
    title: str
    url: str
    content: str
    # A structured source's result (app/pipeline/datasources.py): who it's from, and its figures
    # as (label, value) rows, which the report shows as they are ("By the Numbers").
    provider: str | None = None
    rows: tuple[tuple[str, str], ...] = ()

    @property
    def domain(self) -> str:
        return urlparse(self.url).netloc.removeprefix("www.")


class LLM(Protocol):
    model_name: str

    async def structured(
        self, schema: type[T], system: str, user: str, *, reasoning_effort: str | None = None
    ) -> tuple[T, Usage]:
        """`reasoning_effort`: for this call only, instead of LLM_REASONING_EFFORT."""
        ...

    async def tool_turn(
        self, messages: list[BaseMessage], tools: list[type[BaseModel]], *, only: type[BaseModel] | None = None
    ) -> tuple[AIMessage, Usage]:
        """One turn of an agent: the model must call one or more of `tools` (each a pydantic
        model: its name is the tool's, its fields the arguments); with `only`, exactly that one."""
        ...


class Search(Protocol):
    async def search(self, query: str) -> list[SearchHit]: ...

    async def site(self, domain: str, topic: str | None = None) -> list[SearchHit]:
        """Pages from one website only: what the company says about itself (on `topic`, if given)."""
        ...


Role = Literal["writer", "fact_check", "second_check", "judge"]


class ClaimVerifier(Protocol):
    """A trained claim verifier (ml/, docs/VERIFIER.md): P(unsupported) for (claim, cited text)
    pairs, and the thresholds chosen for it on validation (VERIFIER_MODE)."""

    name: str
    skip_below: float  # cascade: under this, a claim skips the first LLM checker
    veto_above: float  # veto: at or over this, a claim the LLM checkers passed goes to the writer

    # Each claim with its cited sources' texts, one passage a source (as it was trained on: a
    # window never spans two sources); a single string is one passage.
    def unsupported(self, claims: list[tuple[str, list[str]]]) -> list[float]: ...


@dataclass
class Services:
    llm: LLM
    search: Search
    embeddings: Embeddings
    data: Any = None  # app.pipeline.datasources.DataSources, or None for none (tests' default)
    # A model of its own for a role (WRITER_MODEL, FACT_CHECK_MODEL, SECOND_CHECK_MODEL, JUDGE_MODEL); the rest use llm.
    roles: dict[str, LLM] = field(default_factory=dict)
    verifier: ClaimVerifier | None = None  # with VERIFIER_MODE cascade or veto

    async def aclose(self) -> None:
        """Closes what these services own (the search client's connections), at shutdown.
        Anything without an `aclose` (fakes, LangChain's clients) is left to the process."""
        for part in (self.search, self.data):
            close = getattr(part, "aclose", None)
            if close is not None:
                try:
                    await close()
                except Exception:
                    logging.getLogger("compete.services").warning("Couldn't close %r", part, exc_info=True)

    def llm_for(self, role: Role | None) -> LLM:
        return self.roles.get(role, self.llm) if role else self.llm

    def models(self) -> dict[str, str]:
        """Which model each role runs on, for the record: {"default": …, "judge": …}, with its
        reasoning effort where it differs from the default's ("gpt-6-luna (medium)")."""

        def name(llm: LLM) -> str:
            effort = getattr(llm, "effort", None)
            return llm.model_name + (f" ({effort})" if effort != getattr(self.llm, "effort", None) else "")

        out = {"default": self.llm.model_name, **{r: name(llm) for r, llm in self.roles.items()}}
        if self.verifier is not None:
            out["verifier"] = self.verifier.name
        return out


class OpenAILLM:
    def __init__(self, settings: Settings, model: str | None = None, effort: str | None = None) -> None:
        """`model`, `effort`: instead of LLM_MODEL and LLM_REASONING_EFFORT (a role's own:
        settings.role_models, settings.role_efforts); otherwise the same settings."""
        from langchain_openai import ChatOpenAI

        kwargs: dict[str, Any] = {
            "model": model or settings.llm_model,
            "api_key": settings.openai_api_key,
            "base_url": settings.openai_base_url,
            "max_retries": 2,
            "timeout": settings.llm_timeout_seconds,  # a stalled call fails and is retried
        }
        if settings.llm_temperature is not None:
            kwargs["temperature"] = settings.llm_temperature
        if effort or settings.llm_reasoning_effort:
            kwargs["reasoning_effort"] = effort or settings.llm_reasoning_effort
        self.effort = kwargs.get("reasoning_effort")
        self._chat = ChatOpenAI(**kwargs)
        self.model_name = model or settings.llm_model

    async def structured(
        self, schema: type[T], system: str, user: str, *, reasoning_effort: str | None = None
    ) -> tuple[T, Usage]:
        chat = self._chat
        if reasoning_effort and reasoning_effort != getattr(chat, "reasoning_effort", None):
            chat = chat.model_copy(update={"reasoning_effort": reasoning_effort})
        runnable = chat.with_structured_output(schema, include_raw=True)
        try:
            result = await runnable.ainvoke([SystemMessage(system), HumanMessage(user)])
        except Exception as exc:
            raise (openai_failure(exc) or exc) from exc
        if result["parsing_error"] is not None or result["parsed"] is None:
            problem = result["parsing_error"] or "empty response"
            raise ServiceFailure(
                "OpenAI", "bad_output", f"{self.model_name} didn't return a valid {schema.__name__}: {problem}"
            )
        meta = getattr(result["raw"], "usage_metadata", None) or {}
        usage = Usage(meta.get("input_tokens", 0), meta.get("output_tokens", 0))
        return result["parsed"], usage

    async def tool_turn(
        self, messages: list[BaseMessage], tools: list[type[BaseModel]], *, only: type[BaseModel] | None = None
    ) -> tuple[AIMessage, Usage]:
        runnable = self._chat.bind_tools(tools, tool_choice=only.__name__ if only else "required")
        usage = Usage()
        asked = messages
        # OpenAI enforces tool_choice; some OpenAI-compatible servers (Ollama) don't, and the model
        # may answer in prose instead. Then ask again, with its answer and a reminder.
        for attempt in range(TOOL_RETRIES + 1):
            try:
                message = await runnable.ainvoke(asked)
            except Exception as exc:
                raise (openai_failure(exc) or exc) from exc
            meta = message.usage_metadata if isinstance(message, AIMessage) else None
            if meta:
                usage.input_tokens += meta["input_tokens"]
                usage.output_tokens += meta["output_tokens"]
            if isinstance(message, AIMessage) and message.tool_calls:
                return message, usage
            if attempt < TOOL_RETRIES:
                which = f"the {only.__name__} tool" if only else "one of the tools"
                asked = [*messages, message, HumanMessage(f"Reply only by calling {which}.")]
        raise ServiceFailure("OpenAI", "bad_output", f"{self.model_name} didn't call a tool")


class TavilySearchClient:
    """Tavily's search API, called directly so a refusal keeps its status code and reason
    (the LangChain wrapper reduces them to "Error 432")."""

    URL = "https://api.tavily.com/search"

    def __init__(self, settings: Settings, client: httpx.AsyncClient | None = None) -> None:
        self._key = settings.tavily_api_key.get_secret_value()
        self._max_results = settings.search_results_per_query
        self._owned = client is None  # a client passed in belongs to whoever passed it
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=10.0))

    async def aclose(self) -> None:
        """Closes the HTTP client this made itself (not one it was given)."""
        if self._owned:
            await self._client.aclose()

    async def search(self, query: str) -> list[SearchHit]:
        return await self._post(
            {
                "query": query,
                "max_results": self._max_results,
                "search_depth": "advanced",
                "topic": "general",
                "include_answer": False,
            }
        )

    async def site(self, domain: str, topic: str | None = None) -> list[SearchHit]:
        return await self._post(
            {
                "query": f"{domain} {topic}" if topic else f"{domain} about the company",
                "max_results": 5,
                "search_depth": "advanced",
                "topic": "general",
                "include_answer": False,
                "include_domains": [domain],
            }
        )

    async def _post(self, body: dict[str, Any]) -> list[SearchHit]:
        try:
            response = await self._client.post(self.URL, json=body, headers={"Authorization": f"Bearer {self._key}"})
        except httpx.TimeoutException as exc:
            raise ServiceFailure("Tavily", "timeout", f"No answer within 30 s ({type(exc).__name__})") from exc
        except httpx.HTTPError as exc:
            raise ServiceFailure("Tavily", "unavailable", f"{type(exc).__name__}: {exc}") from exc
        if response.status_code != 200:
            raise tavily_failure(response.status_code, _tavily_reason(response))
        return parse_results(response)


def parse_results(response: httpx.Response) -> list[SearchHit]:
    """The hits in a 200 answer. An answer that isn't a search result at all (not JSON, or no
    list of results) is the provider's failure, like an error status: a ServiceFailure, so the
    run says which service failed and the researcher carries on. A malformed row is skipped,
    keeping the well-formed rest."""
    try:
        body = response.json()
    except ValueError as exc:
        raise ServiceFailure("Tavily", "unavailable", f"Answered 200 with something that isn't JSON: {exc}") from exc
    results = body.get("results") if isinstance(body, dict) else None
    if results is None and isinstance(body, dict) and "results" not in body:
        results = []  # no results: an empty search
    if not isinstance(results, list):
        raise ServiceFailure(
            "Tavily", "unavailable", f"Answered 200 without a list of results ({type(results).__name__})"
        )
    hits = []
    for r in results:
        if not isinstance(r, dict):
            continue
        url, title, content = r.get("url"), r.get("title"), r.get("content")
        # Web pages only: a result's address is linked on the report, so nothing like javascript:.
        if not isinstance(url, str) or not url.lower().startswith(("https://", "http://")):
            continue
        hits.append(
            SearchHit(
                title=title if isinstance(title, str) and title else url,
                url=url,
                content=content if isinstance(content, str) else "",
            )
        )
    return hits


def _tavily_reason(response: httpx.Response) -> str:
    """Tavily explains refusals as {"detail": {"error": "..."}}; fall back to the raw body."""
    try:
        detail = response.json().get("detail")
    except ValueError:
        return response.text[:300] or response.reason_phrase
    if isinstance(detail, dict) and detail.get("error"):
        return str(detail["error"])
    return str(detail or response.reason_phrase)


def tavily_failure(status: int, reason: str) -> ServiceFailure:
    # 432: plan limit reached; 433: pay-as-you-go limit reached (https://docs.tavily.com).
    kind = {401: "auth", 403: "auth", 429: "rate_limit", 432: "quota", 433: "quota"}.get(status)
    if kind is None:
        kind = "unavailable" if status >= 500 else "bad_request"
    return ServiceFailure("Tavily", kind, reason, status)  # type: ignore[arg-type]


def openai_failure(exc: BaseException) -> ServiceFailure | None:
    """An OpenAI client error as a ServiceFailure; None for anything else."""
    import openai

    status = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    message = body.get("message") if isinstance(body, dict) else None
    detail = str(message or exc)
    if isinstance(exc, openai.RateLimitError):
        code = body.get("code") if isinstance(body, dict) else None
        return ServiceFailure("OpenAI", "quota" if code == "insufficient_quota" else "rate_limit", detail, status)
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return ServiceFailure("OpenAI", "auth", detail, status)
    if isinstance(exc, openai.APITimeoutError):
        return ServiceFailure("OpenAI", "timeout", detail)
    if isinstance(exc, openai.APIConnectionError | openai.InternalServerError):
        return ServiceFailure("OpenAI", "unavailable", detail, status)
    if isinstance(exc, openai.LengthFinishReasonError | openai.ContentFilterFinishReasonError):
        return ServiceFailure("OpenAI", "bad_output", detail)
    if isinstance(exc, openai.APIStatusError):
        return ServiceFailure("OpenAI", "unavailable" if (status or 0) >= 500 else "bad_request", detail, status)
    return None


def load_verifier(settings: Settings) -> ClaimVerifier | None:
    """The trained verifier VERIFIER_MODE asks for, or None ("llm"). It lives in ml/ with its own
    dependencies, which the app's image leaves out unless the verifier is on, so a missing one is
    a startup error that says what to install, never a silent fall back to the LLM alone."""
    if settings.verifier_mode == "llm" or not settings.verifier_path:
        return None
    try:
        from ml.serve import TrainedVerifier

        verifier: ClaimVerifier = TrainedVerifier.load(settings.verifier_path, mode=settings.verifier_mode)
    except ImportError as exc:
        raise RuntimeError(
            f"VERIFIER_MODE={settings.verifier_mode} needs the ml package and its dependencies "
            "(uv sync --group ml; in Docker, the image built with --build-arg WITH_ML=true, "
            "backend/Dockerfile, with the model mounted at VERIFIER_PATH)"
        ) from exc
    return verifier


def build_services(settings: Settings) -> Services:
    from langchain_openai import OpenAIEmbeddings

    from app.pipeline.datasources import DataSources

    data = DataSources(settings)
    if settings.judge_shares_a_checker():
        logging.getLogger("compete.quality").warning(
            "JUDGE_MODEL (%s) is a fact-checker's model too: judged precision isn't independent. "
            "Give JUDGE_MODEL a model no checker uses.",
            settings.judge_model or settings.llm_model,
        )
    return Services(
        verifier=load_verifier(settings),
        data=data if data.enabled else None,
        llm=OpenAILLM(settings),
        roles={
            role: OpenAILLM(settings, settings.role_models().get(role), settings.role_efforts().get(role))
            for role in sorted({*settings.role_models(), *settings.role_efforts()})
        },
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
