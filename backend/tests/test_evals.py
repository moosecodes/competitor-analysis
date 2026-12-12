"""The eval harness (evals/): replayed search, measurements, and catching a regression. The
live runs need the model; this runs the same code with the fake one."""

import re
from pathlib import Path

import pytest

from app.pipeline.services import Services
from app.pipeline.state import ClaimCheck, ClaimFix, ClaimVerdict, GapReview, ResearchPlan, Revision
from app.schemas import ReportDraft
from evals.cases import Case, export, load
from evals.replay import Page, ReplaySearch
from evals.run import (
    JUDGE_BATCH,
    JudgeVerdict,
    JudgeVerdicts,
    RecallCheck,
    RecallFact,
    claims_of,
    evaluate,
    markdown,
    problems_of,
    verdict,
)
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sufficient, valid_plan

PAGES = [
    {
        "title": "NVIDIA investor page",
        "url": "https://nvidia.com/investors",
        "text": "NVIDIA market share in GPUs is 80%.",
    },
    {"title": "AMD news", "url": "https://amd.com/news", "text": "AMD pricing for the MI300 undercuts NVIDIA."},
    {"title": "Intel blog", "url": "https://intel.com/blog", "text": "Intel Gaudi pricing and market share."},
]
CASE = Case(name="nvidia", company="NVIDIA", website="nvidia.com", sector="Semiconductors", pages=PAGES)


async def test_replayed_search_ranks_the_saved_pages() -> None:
    search = ReplaySearch([Page(p["title"], p["url"], p["text"]) for p in PAGES])
    hits = await search.search("AMD pricing")
    assert hits[0].url == "https://amd.com/news"
    assert await search.search("nothing in common zzz") == []
    own = await search.site("nvidia.com")
    assert [h.url for h in own] == ["https://nvidia.com/investors"]
    # No pages from that site were saved: the ones that name the company instead.
    assert [h.url for h in await search.site("amd.example")] == ["https://amd.com/news"]
    # The case's own website with none of its pages saved: a minimal home page for the planner.
    bare = Case(name="x", company="Anthropic", website="anthropic.com", sector="AI", pages=PAGES).replay_search()
    [home] = await bare.site("anthropic.com")
    assert home.url == "https://anthropic.com/" and "Anthropic. AI." in home.content


async def test_a_run_is_measured_and_judged() -> None:
    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[JudgeVerdict(claim=i, supported=i != 1) for i in range(1, user.count("[C") + 1)]
            ),
        }
    )

    def services_for(case: Case) -> Services:
        base = fake_services(llm)
        return Services(llm=llm, search=case.replay_search(), embeddings=base.embeddings)

    [result] = await evaluate([CASE], make_settings(), services_for)
    assert result.ok and result.error is None
    assert result.rivals == 2 and result.uncited == 0 and result.bad_citations == 0
    assert result.judged > 1 and result.precision is not None and result.precision < 1  # claim 1 judged unsupported
    passed, problems = verdict([result], {"precision": 1.0, "backed_as_written": None})
    assert not passed and "precision fell" in problems[0]
    assert verdict([result], {"precision": result.precision})[0]
    assert "| nvidia | 2 |" in markdown([result], [])


async def test_the_evals_judge_every_claim_in_batches_and_measure_recall() -> None:
    def judge(user: str) -> JudgeVerdicts:
        n = len(re.findall(r"^\[C\d+\]", user, flags=re.M))
        assert n <= JUDGE_BATCH
        return JudgeVerdicts(verdicts=[JudgeVerdict(claim=i, supported=True) for i in range(1, n + 1)])

    def recall(user: str) -> RecallCheck:
        assert "Evidence pages:" in user and "The report:" in user
        return RecallCheck(
            facts=[
                RecallFact(fact="NVIDIA has 80% share", in_report=True),
                RecallFact(fact="AMD undercuts on price", in_report=True),
                RecallFact(fact="Intel Gaudi pricing", in_report=False),
                RecallFact(fact="Something else", in_report=False),
            ]
        )

    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            JudgeVerdicts: judge,
            RecallCheck: recall,
        }
    )

    def services_for(case: Case) -> Services:
        base = fake_services(llm)
        return Services(llm=llm, search=case.replay_search(), embeddings=base.embeddings)

    [result] = await evaluate([CASE], make_settings(), services_for)
    assert result.judged == result.claims  # all of them, not a sample
    assert result.recall == 0.5 and result.recall_facts == 4
    assert "50% (4)" in markdown([result], [])
    passed, problems = verdict([result], {"recall": 0.9})
    assert not passed and "recall fell" in problems[0]


async def test_live_monitoring_judges_a_sample() -> None:
    from evals.run import LIVE_JUDGED, judge
    from tests.fakes import sample_report

    report = sample_report("NVIDIA")
    seen: list[int] = []

    def ruling(user: str) -> JudgeVerdicts:
        n = len(re.findall(r"^\[C\d+\]", user, flags=re.M))
        seen.append(n)
        return JudgeVerdicts(verdicts=[JudgeVerdict(claim=i, supported=True) for i in range(1, n + 1)])

    llm = FakeLLM({JudgeVerdicts: ruling})
    _, judged = await judge(fake_services(llm), report, {}, limit=2)
    assert judged == min(2, len([c for c in claims_of(report) if c[1]])) and sum(seen) == judged
    assert LIVE_JUDGED == 15


async def test_an_archived_report_exports_as_a_case(tmp_path: Path) -> None:
    from app.archive import ReportArchive
    from tests.fakes import sample_report

    report = sample_report("NVIDIA")
    report._passages = [(1, "First passage."), (1, "Second passage.")]
    archive = ReportArchive(tmp_path / "a.sqlite3")
    await archive.add(report)
    version = await archive.version_id(report)
    assert version is not None

    out = export(tmp_path / "a.sqlite3", version, tmp_path / "cases")
    [case] = load(tmp_path / "cases")
    assert out.name == "nvidia.json" and (case.company, case.website) == ("NVIDIA", "nvidia.com")
    assert case.pages == [{"title": "t", "url": "https://example.com", "text": "First passage.\n\nSecond passage."}]


async def test_lookups_are_recorded_once_then_replayed() -> None:
    from app.pipeline.datasources import SourceUnavailable
    from app.pipeline.services import SearchHit
    from evals.lookups import NOT_SAVED, RecordingData, ReplayData, lookup_key, saved_pages

    class Real:
        enabled = ("filings", "news")
        calls = 0

        async def filings(self, company: str) -> list[SearchHit]:
            Real.calls += 1
            if company == "Private Co":
                raise SourceUnavailable("The SEC has no financial filings for Private Co.")
            return [SearchHit("Acme: financials from SEC filings", "https://www.sec.gov/acme", "Revenue $1B.")]

        async def news(self, company: str) -> list[SearchHit]:
            raise SourceUnavailable("api.gdeltproject.org is rate-limiting requests right now", passing=True)

    saved: dict = {}
    rec = RecordingData(Real(), saved)
    assert rec.enabled == ["filings", "news"]
    [hit] = await rec.filings("Acme Corporation")
    await rec.filings("ACME Corp")  # the same lookup: answered from what was saved
    assert Real.calls == 1
    with pytest.raises(SourceUnavailable):
        await rec.filings("Private Co")
    with pytest.raises(SourceUnavailable):
        await rec.news("Acme")
    # answers are saved, including "nothing there"; a rate limit is not
    assert set(saved) == {lookup_key("filings", "acme"), lookup_key("filings", "Private Co")}
    assert saved_pages(saved) == {"https://www.sec.gov/acme": "Revenue $1B."}

    replay = ReplayData(saved)
    assert (await replay.filings("Acme Inc."))[0] == hit
    with pytest.raises(SourceUnavailable, match="no financial filings"):
        await replay.filings("Private Co")
    with pytest.raises(SourceUnavailable, match=NOT_SAVED):
        await replay.news("Acme")
    assert replay.missed == [lookup_key("news", "Acme")]
    assert lookup_key("pricing_history", "https://www.Notion.so/pricing/") == lookup_key(
        "pricing_history", "notion.so/pricing"
    )


async def test_a_run_says_what_the_fact_check_didnt_find_backed() -> None:
    """Each case's result keeps the claims not backed as written, by kind of problem, with the
    checker's note: what to improve, beyond the backed-as-written figure."""

    def check(user: str) -> ClaimCheck:
        ids = [int(n) for n in re.findall(r"\[C(\d+)\]", user)]
        return ClaimCheck(
            verdicts=[
                ClaimVerdict(
                    claim=i,
                    supported=i != 1,
                    note="It says 80%, not 90%." if i == 1 else "",
                    problem="different_figure" if i == 1 else "none",
                )
                for i in ids
            ]
        )

    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            ClaimCheck: check,
            Revision: [Revision(fixes=[ClaimFix(claim=1, action="remove")])],
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[JudgeVerdict(claim=i, supported=True) for i in range(1, user.count("[C") + 1)]
            ),
        }
    )

    def services_for(case: Case) -> Services:
        return Services(llm=llm, search=case.replay_search(), embeddings=fake_services(llm).embeddings)

    [result] = await evaluate([CASE], make_settings(fact_check=True), services_for)
    assert result.problems == {"different_figure": 1}
    [flag] = result.flagged
    assert flag["problem"] == "different_figure" and flag["outcome"] == "removed"
    assert flag["note"] == "It says 80%, not 90%." and flag["claim"]
    assert problems_of([result, result]) == {"different_figure": 2}
    assert "different_figure 1" in markdown([result], [])
