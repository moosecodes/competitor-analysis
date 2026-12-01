"""Failures explain themselves: what happened, what to do, and what the provider said."""

import asyncio
import json
from typing import Any

import fakeredis
import httpx
import openai
import pytest

from app.pipeline.errors import PipelineError, ServiceFailure, redact
from app.pipeline.graph import run_analysis
from app.pipeline.services import SearchHit, TavilySearchClient, openai_failure
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ReportDraft
from app.store import Store
from app.worker import generate_report
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sufficient, valid_plan

QUOTA = "This request exceeds your plan's set usage limit. Please upgrade your plan or contact support@tavily.com"


class QuotaSearch:
    async def search(self, query: str) -> list[SearchHit]:
        raise ServiceFailure("Tavily", "quota", QUOTA, 432)


def tavily(status: int, body: object) -> TavilySearchClient:
    transport = httpx.MockTransport(lambda request: httpx.Response(status, json=body))
    return TavilySearchClient(make_settings(), client=httpx.AsyncClient(transport=transport))


# ------------------------------------------------------------- the search client
async def test_reading_a_website_searches_only_that_website() -> None:
    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        hit = {"title": "NVIDIA", "url": "https://www.nvidia.com/", "content": "The AI computing company."}
        return httpx.Response(200, json={"results": [hit]})

    client = TavilySearchClient(make_settings(), client=httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    hits = await client.site("nvidia.com")
    assert sent[0]["include_domains"] == ["nvidia.com"]
    assert [(h.domain, h.content) for h in hits] == [("nvidia.com", "The AI computing company.")]


async def test_only_web_pages_become_sources() -> None:
    results = [
        {"title": "Real", "url": "https://example.com/a", "content": "ok"},
        {"title": "Plain", "url": "HTTP://example.com/b", "content": "ok"},
        {"title": "Script", "url": "javascript:alert(1)", "content": "bad"},
        {"title": "Data", "url": "data:text/html,<b>x</b>", "content": "bad"},
        {"title": "No address", "content": "bad"},
    ]
    hits = await tavily(200, {"results": results}).search("anything")
    assert [h.title for h in hits] == ["Real", "Plain"]


async def test_tavily_out_of_credits_keeps_its_reason() -> None:
    with pytest.raises(ServiceFailure) as caught:
        await tavily(432, {"detail": {"error": QUOTA}}).search("NVIDIA")
    failure = caught.value
    assert (failure.service, failure.reason, failure.status) == ("Tavily", "quota", 432)
    assert failure.message == "The web search service (Tavily) has run out of credits for this billing period."
    assert failure.detail_line == f"Tavily answered HTTP 432: {QUOTA}"


@pytest.mark.parametrize(
    ("status", "reason"),
    [(401, "auth"), (429, "rate_limit"), (433, "quota"), (400, "bad_request"), (502, "unavailable")],
)
async def test_tavily_refusals_are_classified(status: int, reason: str) -> None:
    with pytest.raises(ServiceFailure) as caught:
        await tavily(status, {"detail": {"error": "nope"}}).search("NVIDIA")
    assert caught.value.reason == reason


async def test_tavily_results_are_parsed() -> None:
    body = {"results": [{"title": "T", "url": "https://www.example.com/a", "content": "C"}, {"title": "no url"}]}
    assert await tavily(200, body).search("NVIDIA") == [SearchHit("T", "https://www.example.com/a", "C")]


async def test_tavily_unreachable_is_unavailable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = TavilySearchClient(make_settings(), client=httpx.AsyncClient(transport=httpx.MockTransport(refuse)))
    with pytest.raises(ServiceFailure) as caught:
        await client.search("NVIDIA")
    assert caught.value.reason == "unavailable"


def test_openai_out_of_credits_is_told_apart_from_rate_limiting() -> None:
    response = httpx.Response(429, request=httpx.Request("POST", "https://api.openai.com/v1/responses"))
    quota = openai.RateLimitError(
        "quota", response=response, body={"code": "insufficient_quota", "message": "You exceeded your current quota."}
    )
    busy = openai.RateLimitError("slow down", response=response, body={"code": "rate_limit_exceeded"})
    failure = openai_failure(quota)
    assert failure is not None and (failure.service, failure.reason) == ("OpenAI", "quota")
    assert failure.detail == "You exceeded your current quota."
    assert (openai_failure(busy) or failure).reason == "rate_limit"
    assert openai_failure(ValueError("not openai")) is None


def test_secrets_are_redacted() -> None:
    assert redact("key sk-proj-abcdef123456 and tvly-dev-abc123xyz, Bearer abc.def") == (
        "key [redacted] and [redacted], [redacted]"
    )


# ------------------------------------------------------------- the pipeline
async def test_a_run_stops_and_says_why_when_every_search_fails() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()]})
    with pytest.raises(PipelineError) as caught:
        await run_analysis("NVIDIA", make_settings(), fake_services(llm, QuotaSearch()))  # type: ignore[arg-type]
    error = caught.value
    assert error.payload() == {
        "message": "All 3 web searches failed. The web search service (Tavily) has run out of credits for this "
        "billing period.",
        "kind": "service",
        "hint": "No new reports can run until the plan renews or is topped up. Cached reports still open.",
        "detail": f"Tavily answered HTTP 432: {QUOTA}",
        "step": "research",
        "service": "Tavily",
    }
    assert llm.count(GapReview) == 0 and llm.count(ReportDraft) == 0  # stopped straight away


async def test_a_model_failure_names_its_step() -> None:
    class OutOfCredit(FakeLLM):
        async def structured(self, schema: Any, system: str, user: str, **_: Any) -> Any:
            if schema is ReportDraft:
                raise ServiceFailure("OpenAI", "quota", "You exceeded your current quota.", 429)
            return await super().structured(schema, system, user)

    llm = OutOfCredit({ResearchPlan: [valid_plan()], GapReview: [sufficient()]})
    with pytest.raises(PipelineError) as caught:
        await run_analysis("NVIDIA", make_settings(), fake_services(llm))
    assert (caught.value.kind, caught.value.step, caught.value.service) == ("service", "draft", "OpenAI")
    assert caught.value.message == "The AI model service (OpenAI) has run out of credits for this billing period."


# ------------------------------------------------------------- the worker
@pytest.fixture
def store() -> Store:
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())


async def last_event(store: Store, job_id: str) -> tuple[str, dict[str, Any]]:
    events = await store.read_events(job_id, "0-0", block_ms=10)
    return events[-1].type, json.loads(events[-1].data)


async def test_the_job_carries_the_full_explanation(store: Store) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()]})
    job_id, _ = await store.claim_job("NVIDIA", "nvidia")
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm, QuotaSearch())}  # type: ignore[arg-type]
    await generate_report(ctx, job_id, "NVIDIA", "nvidia")
    kind, data = await last_event(store, job_id)
    assert kind == "failed"
    assert data["kind"] == "service" and data["step"] == "research" and data["service"] == "Tavily"
    assert "HTTP 432" in data["detail"] and data["hint"]


async def test_a_slow_job_is_stopped_with_a_reason(monkeypatch: pytest.MonkeyPatch) -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(job_timeout_seconds=1))

    class Slow(FakeLLM):
        async def structured(self, schema: Any, system: str, user: str, **_: Any) -> Any:
            if schema is ReportDraft:
                await asyncio.sleep(5)
            return await super().structured(schema, system, user)

    llm = Slow({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    job_id, _ = await store.claim_job("NVIDIA", "nvidia")
    await generate_report(
        {"store": store, "settings": store.settings, "services": fake_services(llm)}, job_id, "NVIDIA", "nvidia"
    )
    kind, data = await last_event(store, job_id)
    assert kind == "failed" and data["kind"] == "timeout" and data["step"] == "draft"
    assert data["message"] == "The report took longer than 1 s and was stopped."
