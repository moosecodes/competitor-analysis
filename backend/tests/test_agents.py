"""Pipeline v2: one researcher agent per company, in parallel (app/pipeline/agents.py)."""

import asyncio
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from app.pipeline.agents import Researcher, brief, merge, team
from app.pipeline.graph import PipelineError, run_analysis
from app.pipeline.services import SearchHit, ServiceFailure
from app.pipeline.state import ResearchPlan
from app.schemas import ProgressEvent, ReportDraft
from tests.fakes import FakeLLM, FakeSearch, fake_services, make_settings, sample_draft, scripted_researcher, valid_plan


def v2(**overrides: Any):  # type: ignore[no-untyped-def]
    return make_settings(pipeline="v2", **overrides)


def llm_for(researcher=scripted_researcher) -> FakeLLM:  # type: ignore[no-untyped-def]
    return FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]}, researcher=researcher)


def keeps_searching(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
    """A researcher that never finishes on its own: three new searches every turn."""
    if "WebSearch" not in tools:
        return scripted_researcher(company, 99, tools)
    return [{"name": "WebSearch", "args": {"query": f"{company} topic {turn}-{i}"}} for i in range(3)]


async def test_one_researcher_per_company_runs_and_the_report_is_written() -> None:
    llm = llm_for()
    search = FakeSearch()
    events: list[ProgressEvent] = []

    report = await run_analysis("nvidia", v2(), fake_services(llm, search), on_event=events.append)

    # The target and both rivals each had a researcher, which searched for itself.
    assert sorted({company for company, _ in llm.turns}) == ["AMD", "Intel", "NVIDIA"]
    assert sorted(search.queries) == sorted(
        f"{c} {t}" for c in ("NVIDIA", "AMD", "Intel") for t in ("market share", "pricing")
    )
    assert report.stats.queries[:2] == ["NVIDIA market share", "NVIDIA pricing"]  # target first
    assert report.stats.research_rounds == 1
    # No separate review step: each researcher checks its own gaps.
    steps = [(e.step, e.status) for e in events if e.status != "progress"]
    assert steps == [
        ("plan", "started"),
        ("plan", "completed"),
        ("research", "started"),
        ("research", "completed"),
        ("score", "started"),
        ("score", "completed"),
        ("draft", "started"),
        ("draft", "completed"),
    ]
    started = next(e for e in events if e.step == "research" and e.status == "started")
    assert started.data["agents"] == ["NVIDIA", "AMD", "Intel"]
    assert started.message == "3 researchers working in parallel"
    searched = [e for e in events if e.step == "research" and e.status == "progress" and "results" in e.data]
    assert {e.data["agent"] for e in searched} == {"NVIDIA", "AMD", "Intel"}
    assert sorted(int(e.data["completed"]) for e in searched) == list(range(1, 7))  # type: ignore[call-overload]
    finished = [e for e in events if e.data.get("finished")]
    assert {e.data["agent"] for e in finished} == {"NVIDIA", "AMD", "Intel"}

    # The writer got each researcher's pointers to its best passages (in the shared numbering),
    # not its facts: it reads and cites the passages themselves.
    (_, draft_prompt) = next(c for c in llm.calls if c[0] is ReportDraft)
    assert "Researcher notes" in draft_prompt
    assert "## NVIDIA (the target)\nNVIDIA competes on performance.\nMost useful passages: S1, S2" in draft_prompt
    assert "## AMD (competitor)" in draft_prompt
    assert "AMD leads its segment" not in draft_prompt


async def test_source_numbers_dont_depend_on_who_finishes_first() -> None:
    class SlowFor(FakeSearch):
        def __init__(self, slow: str) -> None:
            super().__init__()
            self.slow = slow

        async def search(self, query: str) -> list[SearchHit]:
            if query.startswith(self.slow):
                await asyncio.sleep(0.05)
            return await super().search(query)

    numbered = []
    for slow in ("NVIDIA", "Intel"):
        report = await run_analysis("nvidia", v2(), fake_services(llm_for(), SlowFor(slow)))
        numbered.append([(s.id, s.url) for s in report.sources])
    assert numbered[0] == numbered[1]


async def test_a_researcher_stops_at_its_budget_and_is_made_to_finish() -> None:
    llm = llm_for(keeps_searching)
    search = FakeSearch()

    await run_analysis("nvidia", v2(target_searches=4, rival_searches=2), fake_services(llm, search))

    per_company = {c: sum(q.startswith(c) for q in search.queries) for c in ("NVIDIA", "AMD", "Intel")}
    assert per_company == {"NVIDIA": 4, "AMD": 2, "Intel": 2}
    # Once out of budget, Finish is the only tool offered.
    nvidia_turns = [tools for company, tools in llm.turns if company == "NVIDIA"]
    assert nvidia_turns[-1] == ["Finish"] and nvidia_turns[0] == ["WebSearch", "ReadSite", "Finish"]


async def test_the_report_wide_ceiling_holds() -> None:
    search = FakeSearch()
    await run_analysis("nvidia", v2(max_searches=5), fake_services(llm_for(keeps_searching), search))
    assert len(search.queries) == 5


async def test_the_turn_limit_ends_with_finish() -> None:
    llm = llm_for(keeps_searching)
    search = FakeSearch()
    await run_analysis("nvidia", v2(researcher_turns=2, target_searches=10), fake_services(llm, search))
    nvidia_turns = [tools for company, tools in llm.turns if company == "NVIDIA"]
    assert nvidia_turns == [["WebSearch", "ReadSite", "Finish"], ["Finish"]]
    assert sum(q.startswith("NVIDIA") for q in search.queries) == 3


async def test_repeated_searches_and_site_reads() -> None:
    def researcher(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
        if company != "AMD" or turn > 0:
            return scripted_researcher(company, 99, tools)
        return [
            {"name": "WebSearch", "args": {"query": "AMD pricing"}},
            {"name": "WebSearch", "args": {"query": "amd pricing"}},  # the same search: not run again
            {"name": "ReadSite", "args": {"domain": "https://www.AMD.com/", "topic": "pricing plans"}},
            {"name": "WebSearch", "args": {}},  # bad arguments: told so, nothing spent
        ]

    search = FakeSearch()
    report = await run_analysis("nvidia", v2(), fake_services(llm_for(researcher), search))
    assert search.queries == ["AMD pricing"]
    assert search.sites == ["amd.com pricing plans"]
    assert report.stats.queries == ["AMD pricing", "site:amd.com pricing plans"]


async def test_one_researcher_failing_doesnt_stop_the_report() -> None:
    def researcher(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
        if company == "Intel":
            raise ServiceFailure("OpenAI", "unavailable", "down")
        return scripted_researcher(company, turn, tools)

    events: list[ProgressEvent] = []
    report = await run_analysis("nvidia", v2(), fake_services(llm_for(researcher)), on_event=events.append)

    assert report.company == "NVIDIA"
    stopped = next(e for e in events if e.data.get("agent") == "Intel" and e.data.get("finished"))
    assert stopped.data["failed"] is True and "stopped early" in stopped.message


class Stalls(FakeLLM):
    """One company's model call never comes back after its first turn, as in a stalled OpenAI request."""

    def __init__(self, stalled: set[str]) -> None:
        super().__init__({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]})
        self.stalled = stalled

    async def tool_turn(self, messages, tools, *, only=None):  # type: ignore[no-untyped-def]
        company = str(messages[1].content).split("Your company: ", 1)[1].split(" (", 1)[0]
        if company in self.stalled and any(isinstance(m, AIMessage) for m in messages):
            await asyncio.sleep(3600)
        return await super().tool_turn(messages, tools, only=only)


async def test_a_stalled_researcher_is_cut_short_and_the_report_is_written_from_the_rest() -> None:
    llm = Stalls({"Intel"})
    events: list[ProgressEvent] = []
    report = await asyncio.wait_for(
        run_analysis("nvidia", v2(research_seconds=0.2), fake_services(llm), on_event=events.append), 10
    )

    assert report.stats.cut_short == ["Intel"]
    cut = next(e for e in events if e.data.get("agent") == "Intel" and e.data.get("finished"))
    assert cut.data["cut_short"] is True and "out of time" in cut.message
    assert cut.data["searches"] == 2  # its first turn's searches were done, and their pages are kept
    writer = next(u for s, u in llm.calls if s is ReportDraft)
    assert "Intel (competitor)\nIts research was cut short" in writer
    others = [e for e in events if e.data.get("finished") and e.data.get("agent") != "Intel"]
    assert others and not any(e.data["cut_short"] for e in others)


async def test_every_researcher_stalling_stops_the_run_as_a_timeout() -> None:
    llm = Stalls({"NVIDIA", "AMD", "Intel"})
    with pytest.raises(PipelineError, match="research took longer than 0 s") as caught:
        await asyncio.wait_for(run_analysis("nvidia", v2(research_seconds=0.2), fake_services(llm)), 10)
    assert caught.value.step == "research" and caught.value.kind == "timeout"


def test_openai_calls_have_a_timeout_and_two_retries() -> None:
    from app.pipeline.services import OpenAILLM

    chat = OpenAILLM(make_settings(openai_api_key="sk-test", llm_timeout_seconds=45))._chat
    assert chat.request_timeout == 45 and chat.max_retries == 2


async def test_every_researcher_failing_stops_the_run_with_the_reason() -> None:
    def researcher(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
        raise ServiceFailure("OpenAI", "quota", "Out of credits")

    with pytest.raises(PipelineError) as caught:
        await run_analysis("nvidia", v2(), fake_services(llm_for(researcher)))
    assert caught.value.step == "research"
    assert caught.value.service == "OpenAI"


async def test_every_search_failing_stops_the_run() -> None:
    class Down(FakeSearch):
        async def search(self, query: str) -> list[SearchHit]:
            self.queries.append(query)
            raise ServiceFailure("Tavily", "quota", "Out of credits")

    with pytest.raises(PipelineError, match="All 6 web searches failed"):
        await run_analysis("nvidia", v2(), fake_services(llm_for(), Down()))


def test_the_team_and_their_briefs() -> None:
    plan = ResearchPlan(
        is_valid_company=True,
        canonical_name="NVIDIA",
        sector="Semiconductors",
        competitors=["AMD", "Intel", "nvidia", "AMD", "Qualcomm", "Broadcom", "Google"],
        queries=["NVIDIA market share", "NVIDIA vs AMD", "Intel Gaudi pricing", "NVIDIA supply chain"],
    )
    researchers = team(plan, make_settings(max_rivals=4))
    # The target first; the target isn't its own rival; duplicates go; at most max_rivals rivals.
    assert [(r.name, r.is_target, r.budget) for r in researchers] == [
        ("NVIDIA", True, 6),
        ("AMD", False, 4),
        ("Intel", False, 4),
        ("Qualcomm", False, 4),
        ("Broadcom", False, 4),
    ]
    # The planner's searches go to the researcher they're about.
    nvidia, amd, intel = researchers[0], researchers[1], researchers[2]
    assert "- NVIDIA market share\n- NVIDIA supply chain" in brief(nvidia, plan, "nvidia.com")
    assert "Its website: nvidia.com" in brief(nvidia, plan, "nvidia.com")
    assert "- NVIDIA vs AMD" in brief(amd, plan, None) and "market share" not in brief(amd, plan, None)
    assert "- Intel Gaudi pricing" in brief(intel, plan, None)


def test_findings_citing_results_that_dont_exist_are_left_out() -> None:
    from app.pipeline.agents import Fact, Finish

    a = Researcher("NVIDIA", True, 6)
    a.hits = [
        ("q", SearchHit("One", "https://x.example/1", "text")),
        ("q", SearchHit("Two", "https://x.example/2", "t")),
    ]
    a.findings = Finish(
        summary="Leads.",
        facts=[
            Fact(text="Real", results=[2]),
            Fact(text="Made up", results=[7]),
            Fact(text="Half real", results=[1, 9]),
        ],
        gaps=["pricing"],
    )
    b = Researcher("AMD", False, 4)
    b.hits = [("q", SearchHit("Two again", "https://x.example/2", "t"))]  # a page the target's researcher found too

    merged = merge([a, b])
    assert [s.url for s in merged.sources] == ["https://x.example/1", "https://x.example/2"]
    # The sources its facts cite, in the order cited; results that don't exist are dropped.
    assert merged.key_sources == [[2, 1], []]
    assert "Most useful passages: S2, S1" in merged.notes
    assert "Real" not in merged.notes and "Made up" not in merged.notes
    assert "Not found: pricing" in merged.notes
    assert "## AMD" not in merged.notes  # no findings


async def test_the_writer_gets_each_researchers_best_passages_first() -> None:
    from app.pipeline.graph import RunContext, _retrieve
    from app.pipeline.state import Chunk

    chunks = [Chunk(source_id=i // 2 + 1, query="q", text=f"passage {i}") for i in range(40)]  # sources 1..20
    ctx = RunContext(make_settings(retrieval_k=2), fake_services(llm_for()), None)
    plan = valid_plan()

    picked = await _retrieve(ctx, plan, chunks, 8, first=[[5, 6, 7], [12], [19, 20]])
    # Half the passages: each researcher's best sources in turn (a source's first passage).
    assert [c.source_id for c in picked[:4]] == [5, 12, 19, 6]
    assert len(picked) == 8 and len({id(c) for c in picked}) == 8


def test_researcher_agents_and_the_fact_check_are_the_default() -> None:
    from app.config import Settings

    settings = Settings(_env_file=None, openai_api_key="k", tavily_api_key="k")  # type: ignore[call-arg]
    assert settings.pipeline == "v2" and settings.fact_check
    assert settings.fact_check_reasoning_effort is None  # the faster checker
    assert (settings.target_searches, settings.rival_searches, settings.max_rivals, settings.max_searches) == (
        6,
        4,
        4,
        24,
    )


async def test_reports_record_which_pipeline_wrote_them() -> None:
    report = await run_analysis("nvidia", v2(), fake_services(llm_for()))
    assert report.stats.pipeline == "v2"


# ------------------------------------------------------------------ structured sources


class FakeData:
    """The structured sources (app/pipeline/datasources.py), without the network."""

    def __init__(self) -> None:
        self.enabled = ["filings", "github"]
        self.asked: list[str] = []

    async def filings(self, company: str) -> list[SearchHit]:
        from app.pipeline.datasources import SourceUnavailable

        self.asked.append(f"filings {company}")
        if company == "Intel":
            raise SourceUnavailable("No SEC filer called 'Intel'.")
        return [
            SearchHit(
                title=f"{company}: financials",
                url=f"https://www.sec.gov/{company}",
                content="Revenue $1B.",
                provider="SEC EDGAR",
                rows=(("Revenue", "FY2025 $1.00B"),),
            )
        ]

    async def github(self, org: str) -> list[SearchHit]:
        self.asked.append(f"github {org}")
        return [SearchHit(title=org, url=f"https://github.com/{org}", content="10 stars.")]


async def test_researchers_look_up_structured_sources_on_their_own_budget() -> None:
    seen_tools: set[str] = set()

    def researcher(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
        seen_tools.update(tools)
        if turn > 0:
            return scripted_researcher(company, 99, tools)
        calls = [{"name": "CompanyFilings", "args": {"company": company}}]
        if company == "NVIDIA":
            calls += [
                {"name": "CompanyFilings", "args": {"company": "NVIDIA"}},  # the same lookup: not run again
                {"name": "GitHubActivity", "args": {"org": "nvidia"}},
                {"name": "GitHubActivity", "args": {"org": "nvidia-2"}},  # over its budget of 2
            ]
        return calls

    data = FakeData()
    services = fake_services(llm_for(researcher))
    services.data = data
    events: list[ProgressEvent] = []
    report = await run_analysis("nvidia", v2(data_lookups=2), services, on_event=events.append)

    assert {"CompanyFilings", "GitHubActivity"} <= seen_tools and "RecentNews" not in seen_tools  # only those on
    assert sorted(data.asked) == ["filings AMD", "filings Intel", "filings NVIDIA", "github nvidia"]
    urls = [s.url for s in report.sources]
    assert "https://www.sec.gov/NVIDIA" in urls and "https://github.com/nvidia" in urls  # cited like any page
    assert not any(q.startswith(("SEC filings", "GitHub")) for q in report.stats.queries)  # not web searches
    # structured data keeps its provider and figures, for "By the Numbers" and the badge, and stays
    # in the report (numbered after the cited sources) even when no claim cites it
    sec = [s for s in report.sources if s.url.startswith("https://www.sec.gov/")]
    assert {s.url for s in sec} == {"https://www.sec.gov/NVIDIA", "https://www.sec.gov/AMD"}
    nvidia = next(s for s in sec if s.url.endswith("NVIDIA"))
    assert nvidia.data is not None and nvidia.data.provider == "SEC EDGAR" and nvidia.data.company == "NVIDIA"
    assert [(r.label, r.value) for r in nvidia.data.rows] == [("Revenue", "FY2025 $1.00B")]
    assert [s.id for s in report.sources] == list(range(1, len(report.sources) + 1))
    github = next(s for s in report.sources if s.url == "https://github.com/nvidia")
    assert github.data is None  # a hit with no provider is an ordinary source
    lookups = [e for e in events if e.data.get("lookup")]
    assert "SEC filings: Intel: nothing found" in [e.message for e in lookups]  # told, not stopped


async def test_no_structured_tools_without_the_service() -> None:
    seen: set[str] = set()

    def researcher(company: str, turn: int, tools: list[str]) -> list[dict[str, Any]]:
        seen.update(tools)
        return scripted_researcher(company, turn, tools)

    await run_analysis("nvidia", v2(), fake_services(llm_for(researcher)))
    assert seen == {"WebSearch", "ReadSite", "Finish"}
