"""Deterministic stand-ins for the LLM and web search, so tests never touch the network."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from langchain_core.embeddings import DeterministicFakeEmbedding
from pydantic import BaseModel

from app.config import Settings
from app.pipeline.services import SearchHit, Services, T, Usage
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import (
    DIMENSIONS,
    CitedPoint,
    CompanyProfile,
    DimensionScore,
    Recommendation,
    Report,
    ReportDraft,
    Risk,
    Swot,
)


def make_settings(**overrides: Any) -> Settings:
    # The fact-check is off unless a test turns it on (tests/test_verify.py), so the other
    # pipeline tests keep their exact LLM calls and events.
    values: dict[str, Any] = {"openai_api_key": "test", "tavily_api_key": "test", "fact_check": False, **overrides}
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def valid_plan() -> ResearchPlan:
    return ResearchPlan(
        is_valid_company=True,
        canonical_name="NVIDIA",
        sector="Semiconductors",
        competitors=["AMD", "Intel"],
        queries=["NVIDIA market share", "NVIDIA pricing", "nvidia market share", "NVIDIA vs AMD"],
    )


def profile(name: str, is_target: bool, cite: list[int]) -> CompanyProfile:
    return CompanyProfile(
        name=name,
        is_target=is_target,
        tagline="Competes on performance",
        description="A chip company.",
        strengths=[CitedPoint(text="Strong", source_ids=cite)],
        weaknesses=[CitedPoint(text="Weak", source_ids=[])],
        scores=[DimensionScore(dimension=d, score=7, rationale="ok") for d in DIMENSIONS],
    )


def sample_draft(cite: list[int]) -> ReportDraft:
    point = CitedPoint(text="Finding", source_ids=cite)
    return ReportDraft(
        headline="Dominant but challenged",
        executive_summary="Summary.",
        sector_overview="Overview.",
        key_findings=[point],
        # Target deliberately not first, to check the pipeline reorders it.
        companies=[profile("AMD", False, [cite[-1]]), profile("NVIDIA", True, cite), profile("Intel", False, [])],
        swot=Swot(strengths=[point], weaknesses=[], opportunities=[], threats=[]),
        risks=[Risk(title="Export controls", description="d", severity="high", source_ids=cite)],
        recommendations=[
            Recommendation(title="Act", rationale="r", priority="high", horizon="0-6 months", source_ids=cite)
        ],
        conclusion="Done.",
    )


class FakeLLM:
    model_name = "fake-model"

    def __init__(self, responses: dict[type[BaseModel], Callable[[str], BaseModel] | list[BaseModel]]) -> None:
        self.responses = responses
        self.calls: list[tuple[type[BaseModel], str]] = []

    async def structured(self, schema: type[T], system: str, user: str) -> tuple[T, Usage]:
        self.calls.append((schema, user))
        response = self.responses[schema]
        value = response.pop(0) if isinstance(response, list) else response(user)
        assert isinstance(value, schema)
        return value, Usage(input_tokens=100, output_tokens=10)

    def count(self, schema: type[BaseModel]) -> int:
        return sum(1 for s, _ in self.calls if s is schema)


class FakeSearch:
    def __init__(self, fail_on: set[str] | None = None, site_pages: list[SearchHit] | None = None) -> None:
        self.queries: list[str] = []
        self.fail_on = fail_on or set()
        self.sites: list[str] = []
        self.site_pages = site_pages

    async def site(self, domain: str) -> list[SearchHit]:
        """The website's own pages: by default its home and about pages, plus one elsewhere."""
        self.sites.append(domain)
        if self.site_pages is not None:
            return self.site_pages
        return [
            SearchHit(title="NVIDIA", url=f"https://www.{domain}/", content="NVIDIA, the AI computing company."),
            SearchHit(title="About", url=f"https://investor.{domain}/about", content="About NVIDIA Corporation."),
            SearchHit(title="Elsewhere", url="https://news.example.com/nvidia", content="Not their own site."),
        ]

    async def search(self, query: str) -> list[SearchHit]:
        self.queries.append(query)
        if query in self.fail_on:
            raise RuntimeError("boom")
        slug = query.lower().replace(" ", "-")
        return [
            SearchHit(
                title=f"{query} result", url=f"https://www.example.com/{slug}", content=f"Evidence about {query}."
            ),
            # Same URL for every query: must be stored as one source.
            SearchHit(title="Shared", url="https://shared.example.org/a", content=f"Shared note on {query}."),
            SearchHit(title="Empty", url="https://empty.example.org", content="  "),
        ]


def fake_services(llm: FakeLLM, search: FakeSearch | None = None) -> Services:
    return Services(llm=llm, search=search or FakeSearch(), embeddings=DeterministicFakeEmbedding(size=32))


def sufficient() -> GapReview:
    return GapReview(sufficient=True, missing_topics=[], follow_up_queries=[])


def sample_report(
    company: str = "NVIDIA",
    generated_at: datetime | None = None,
    model: str = "gpt-6-luna",
    website: str | None = "",
) -> Report:
    """`website`: "" for the company's name + ".com" ("nvidia.com"), None for none (an older report)."""
    from datetime import UTC

    from app.schemas import RunStats, Source, slugify

    return Report(
        **sample_draft([1]).model_dump(),
        slug=slugify(company),
        company=company,
        website=slugify(company).replace("-", "") + ".com" if website == "" else website,
        sector="Semiconductors",
        generated_at=generated_at or datetime.now(UTC),
        sources=[Source(id=1, title="t", url="https://example.com", domain="example.com")],
        stats=RunStats(
            model=model, research_rounds=1, queries=["q"], duration_seconds=1.0, input_tokens=1, output_tokens=1
        ),
    )
