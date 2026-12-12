"""Deterministic stand-ins for the LLM and web search, so tests never touch the network."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from langchain_core.embeddings import DeterministicFakeEmbedding
from langchain_core.messages import AIMessage, BaseMessage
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
    # The fact-check is off (and has no second model) and the pipeline is v1 unless a test says otherwise
    # (tests/test_verify.py, tests/test_agents.py), so the other pipeline tests keep their
    # exact LLM calls and events.
    values: dict[str, Any] = {
        "openai_api_key": "test",
        "tavily_api_key": "test",
        "fact_check": False,
        "pipeline": "v1",
        "second_check_model": "",  # one fact-check model unless a test says otherwise (tests/test_verify.py)
        **overrides,
    }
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


Researcher = Callable[[str, int, list[str]], list[dict[str, Any]]]


def scripted_researcher(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
    """A researcher that runs two searches, then finishes citing both results' pages."""
    if turn == 0 and "WebSearch" in tools:
        return [
            {"name": "WebSearch", "args": {"query": f"{company} market share"}},
            {"name": "WebSearch", "args": {"query": f"{company} pricing"}},
        ]
    return [
        {
            "name": "Finish",
            "args": {
                "summary": f"{company} competes on performance.",
                "facts": [{"text": f"{company} leads its segment.", "results": [1, 2]}],
                "gaps": [],
            },
        }
    ]


def _even_scores(user: str) -> BaseModel:
    from app.pipeline.scoring import CompanyScores

    return CompanyScores(scores=[DimensionScore(dimension=d, score=6, rationale="Shared.") for d in DIMENSIONS])


def _no_changes(user: str) -> BaseModel:
    from app.pipeline.scoring import Calibration

    return Calibration(companies=[])


def _prose_backed(user: str) -> BaseModel:
    import re

    from app.pipeline.state import ProseCheck, ProseVerdict

    parts = sorted({int(n) for n in re.findall(r"^\[P(\d+)\]", user, flags=re.M)})
    return ProseCheck(verdicts=[ProseVerdict(part=n, supported=True) for n in parts])


# The shared-scoring calls (app/pipeline/scoring.py), unless a test gives its own: every company
# scored 6, and the side-by-side check changes nothing. The prose check finds every part backed.
def _defaults() -> dict[type[BaseModel], Callable[[str], BaseModel]]:
    from app.pipeline.scoring import Calibration, CompanyScores
    from app.pipeline.state import ProseCheck

    return {CompanyScores: _even_scores, Calibration: _no_changes, ProseCheck: _prose_backed}


_DEFAULTS = _defaults()


class FakeLLM:
    model_name = "fake-model"

    def __init__(
        self,
        responses: dict[type[BaseModel], Callable[[str], BaseModel] | list[BaseModel]],
        researcher: Researcher = scripted_researcher,
    ) -> None:
        self.responses = responses
        self.calls: list[tuple[type[BaseModel], str]] = []
        self.researcher = researcher
        self.efforts: list[tuple[type[BaseModel], str | None]] = []
        self.turns: list[tuple[str, list[str]]] = []  # (company, tools offered), one per researcher turn
        self.briefs: list[str] = []  # each researcher's first message

    async def tool_turn(
        self, messages: list[BaseMessage], tools: list[type[BaseModel]], *, only: type[BaseModel] | None = None
    ) -> tuple[AIMessage, Usage]:
        brief = str(messages[1].content)
        company = brief.split("Your company: ", 1)[1].split(" (", 1)[0]
        turn = sum(1 for m in messages if isinstance(m, AIMessage))
        if turn == 0:
            self.briefs.append(brief)
        names = [t.__name__ for t in ([only] if only else tools)]
        self.turns.append((company, names))
        calls = self.researcher(company, turn, names)
        message = AIMessage(
            content="",
            tool_calls=[
                {"name": c["name"], "args": c["args"], "id": f"{company}-{turn}-{i}"} for i, c in enumerate(calls)
            ],
        )
        return message, Usage(input_tokens=50, output_tokens=5)

    async def structured(
        self, schema: type[T], system: str, user: str, *, reasoning_effort: str | None = None
    ) -> tuple[T, Usage]:
        self.calls.append((schema, user))
        self.efforts.append((schema, reasoning_effort))
        response = self.responses.get(schema) or _DEFAULTS.get(schema)
        assert response is not None, f"no fake response for {schema.__name__}"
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

    async def site(self, domain: str, topic: str | None = None) -> list[SearchHit]:
        """The website's own pages: by default its home and about pages, plus one elsewhere."""
        self.sites.append(domain if topic is None else f"{domain} {topic}")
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
