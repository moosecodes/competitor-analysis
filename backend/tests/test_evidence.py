"""Each company's research kept for reports on its rivals (app/pipeline/evidence.py)."""

from typing import Any

import fakeredis

from app.pipeline.evidence import RedisEvidenceCache
from app.pipeline.graph import run_analysis
from app.pipeline.state import ResearchPlan
from app.schemas import ProgressEvent, ReportDraft
from tests.fakes import (
    FakeLLM,
    FakeSearch,
    fake_services,
    make_settings,
    profile,
    sample_draft,
    scripted_researcher,
    valid_plan,
)


def settings():  # type: ignore[no-untyped-def]
    # Each rival's researcher runs its two searches and has none left; the target has two more.
    return make_settings(pipeline="v2", target_searches=4, rival_searches=2)


def amd_plan() -> ResearchPlan:
    return valid_plan().model_copy(
        update={"canonical_name": "AMD", "competitors": ["NVIDIA", "Intel", "Qualcomm"], "queries": []}
    )


def amd_draft() -> ReportDraft:
    draft = sample_draft([1, 2])
    draft.companies = [profile("AMD", True, [1, 2])] + [profile(n, False, []) for n in ("NVIDIA", "Intel", "Qualcomm")]
    return draft


def tops_up(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
    """Tries a search the earlier run already did, then a new one, then finishes."""
    if turn == 0 and "WebSearch" in tools:
        return [
            {"name": "WebSearch", "args": {"query": f"{company} pricing"}},
            {"name": "WebSearch", "args": {"query": f"{company} roadmap"}},
        ]
    return scripted_researcher(company, 99, tools)


async def test_a_rivals_report_starts_from_the_research_already_done() -> None:
    cache = RedisEvidenceCache(fakeredis.aioredis.FakeRedis(decode_responses=True), 24)
    first = FakeSearch()
    llm = FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]}, researcher=scripted_researcher)
    await run_analysis("nvidia", settings(), fake_services(llm, first), evidence=cache)
    assert len(first.queries) == 6
    seed = await cache.get("Advanced Micro Devices", "amd.com") or await cache.get("AMD", None)
    assert seed is not None and seed.queries == ["AMD market share", "AMD pricing"]
    assert seed.findings is not None and seed.findings.summary == "AMD competes on performance."

    # AMD's own report: NVIDIA and Intel were researched as much as a rival needs, so they're
    # reused as they are; AMD, the target now, searches only what's new; Qualcomm from nothing.
    search = FakeSearch()
    llm = FakeLLM({ResearchPlan: [amd_plan()], ReportDraft: [amd_draft()]}, researcher=tops_up)
    events: list[ProgressEvent] = []
    report = await run_analysis(
        "amd.com", settings(), fake_services(llm, search), on_event=events.append, evidence=cache, reuse_evidence=True
    )
    assert sorted(search.queries) == ["AMD roadmap", "Qualcomm pricing", "Qualcomm roadmap"]
    assert sorted({company for company, _ in llm.turns}) == ["AMD", "Qualcomm"]
    amd_brief = next(b for b in llm.briefs if b.startswith("Your company: AMD"))
    assert "Your search budget: 2 searches" in amd_brief
    assert "is already done: you start from it" in amd_brief and "- AMD pricing" in amd_brief
    reused = {e.data["agent"]: e.data["reused"] for e in events if e.data.get("reused") and not e.data.get("finished")}
    assert reused == {"AMD": 2, "NVIDIA": 2, "Intel": 2}
    started = next(e for e in events if e.step == "research" and e.status == "started")
    assert started.data["total"] == 4  # AMD's two and Qualcomm's two
    # Its sources include what the earlier research found
    assert "AMD market share" in report.stats.queries and "AMD roadmap" in report.stats.queries


async def test_an_ordinary_report_researches_afresh() -> None:
    cache = RedisEvidenceCache(fakeredis.aioredis.FakeRedis(decode_responses=True), 24)
    for _ in range(2):
        search = FakeSearch()
        llm = FakeLLM(
            {ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]}, researcher=scripted_researcher
        )
        await run_analysis("nvidia", settings(), fake_services(llm, search), evidence=cache)
        assert len(search.queries) == 6


def test_a_domain_miss_never_reuses_name_only_evidence() -> None:
    keys = RedisEvidenceCache.keys
    assert set(keys("Acme", "acme.org")).isdisjoint(keys("Acme", "acme.com") + keys("Acme", None))
    assert keys("Acme", "acme.org") == keys("Acme Inc.", "acme.org")
