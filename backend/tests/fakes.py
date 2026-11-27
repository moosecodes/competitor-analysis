"""Deterministic stand-ins for the LLM and web search, so tests never touch the network."""

from collections.abc import Callable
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
    ReportDraft,
    Risk,
    Swot,
)


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {"openai_api_key": "test", "tavily_api_key": "test", **overrides}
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
        companies=[profile("AMD", False, [cite[-1]]), profile("NVIDIA", True, cite)],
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
    def __init__(self, fail_on: set[str] | None = None) -> None:
        self.queries: list[str] = []
        self.fail_on = fail_on or set()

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
