"""The eval harness (evals/): replayed search, measurements, and catching a regression. The
live runs need the model; this runs the same code with the fake one."""

import json
import re
from pathlib import Path

import pytest

from app.pipeline.services import Services
from app.pipeline.state import ClaimCheck, ClaimFix, ClaimVerdict, GapReview, ResearchPlan, Revision
from app.schemas import ReportDraft
from evals.cases import Case, export, load
from evals.measure import UNSCORED_SECTIONS
from evals.replay import Page, ReplaySearch
from evals.run import (
    JUDGE_BATCH,
    JudgeVerdict,
    JudgeVerdicts,
    RecallCheck,
    RecallFact,
    Result,
    claims_of,
    classifier,
    confusion,
    evaluate,
    f_score,
    markdown,
    metrics,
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


async def test_a_run_records_every_claim_with_its_lineage_and_verdicts() -> None:
    claim_re = re.compile(r"\[C(\d+)\][^\n]*\n([^\n]*)")

    def check(user: str) -> ClaimCheck:  # the first check rejects the risk; its correction passes
        return ClaimCheck(
            verdicts=[
                ClaimVerdict(claim=int(n), supported="Export controls: d" not in text, problem="overstated", note="n")
                for n, text in claim_re.findall(user)
            ]
        )

    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            ClaimCheck: check,
            Revision: lambda user: Revision(
                fixes=[
                    ClaimFix(claim=int(n), action="rewrite", text="Rules limit sales.", source_ids=[1])
                    for n in re.findall(r"\[C(\d+)\]", user)
                ]
            ),
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[
                    JudgeVerdict(claim=int(n), supported="Rules limit" not in text, problem="partly", note="x")
                    for n, text in re.findall(r"\[C(\d+)\] ([^\n]*)", user)
                ]
            ),
        }
    )

    def services_for(case: Case) -> Services:
        base = fake_services(llm)
        return Services(llm=llm, search=case.replay_search(), embeddings=base.embeddings)

    [result] = await evaluate([CASE], make_settings(fact_check=True), services_for)
    records = result.claim_records
    final = [r for r in records if r["kind"] == "final"]
    drafts = [r for r in records if r["kind"] == "draft"]
    assert final and drafts and all(r["case"] == "nvidia" for r in records)
    risk = next(r for r in final if r["section"] == "Risk")
    assert risk["claim"] == "Export controls: Rules limit sales." and risk["origin"] == "corrected"
    assert risk["original"] == "Export controls: d" and risk["stage1"] is False and risk["recheck"] is True
    assert risk["judge"] == {"supported": False, "problem": "partly", "note": "x"}
    assert risk["sources"] == ["own_site"] and risk["empty_passages"] == 0  # S1 is nvidia.com, its own site
    kept = next(r for r in final if r["section"] == "Key finding")
    assert kept["origin"] == "as_written" and kept["stage1"] is True and kept["judge"]["supported"] is True
    first = next(r for r in drafts if r["claim"] == "Export controls: d")
    assert first["outcome"] == "corrected" and first["final_backed"] is False and first["section"] == "Risk"
    assert {r["section"] for r in drafts} >= {"Key finding", "Strength", "Recommendation", "Risk"}
    assert result.empty_passages == 0


async def test_a_run_is_measured_and_judged() -> None:
    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            ClaimCheck: lambda user: ClaimCheck(
                verdicts=[ClaimVerdict(claim=i, supported=True, note="") for i in range(1, user.count("[C") + 1)]
            ),
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[
                    JudgeVerdict(claim=i, supported=i != 1, problem=None if i != 1 else "overstated", note="x")
                    for i in range(1, user.count("[C") + 1)
                ]
            ),
            RecallCheck: lambda user: RecallCheck(facts=[RecallFact(fact="a fact", in_report=True)]),
        }
    )

    def services_for(case: Case) -> Services:
        base = fake_services(llm)
        return Services(llm=llm, search=case.replay_search(), embeddings=base.embeddings)

    [result] = await evaluate([CASE], make_settings(fact_check=True), services_for)
    assert result.ok and result.error is None and result.judge_failures == []
    # where precision is lost: the rejected claim, with the judge's reason, and by section
    assert result.rejected and result.rejected[0]["problem"] == "overstated"
    # every section is judged; judged precision counts all but the unscored ones (recommendations)
    scored = {w: t for w, t in result.by_section.items() if w not in UNSCORED_SECTIONS}
    assert sum(n for n, _ in scored.values()) == result.judged
    assert result.precision == round(sum(k for _, k in scored.values()) / result.judged, 3)
    # the fact-checker graded against the judge on every claim as first written
    assert sum(result.checker.values()) > 0
    # the checker passed everything, so the claim the judge rejected is a miss (a false negative)
    assert result.checker["fn"] >= 1 and result.checker["tp"] == result.checker["fp"] == 0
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
    # all of them, not a sample: every claim judged, every scored one counted
    assert sum(n for n, _ in result.by_section.values()) == result.claims
    assert result.judged == result.claims - result.by_section["Recommendation"][0]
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


def test_f_scores_and_the_checker_as_a_classifier() -> None:
    assert f_score(0.8, 0.2) == 0.32
    assert f_score(0.8, 0.2, 0.5) == 0.5  # F0.5 leans to precision
    assert f_score(None, 0.5) is None and f_score(0, 0) is None
    # (checker found it backed, judge found it supported); positive = not supported
    counts = confusion([(False, False), (False, True), (True, False), (True, True), (True, True)])
    assert counts == {"tp": 1, "fp": 1, "fn": 1, "tn": 2}
    c = classifier(counts)
    assert c is not None and c["accuracy"] == 0.6 and c["precision"] == 0.5 and c["recall"] == 0.5 and c["f1"] == 0.5
    assert classifier({}) is None


def test_a_runs_metrics_add_up_over_its_cases() -> None:
    def case(
        name: str, precision: float, recall: float, sections: dict[str, list[int]], checker: dict[str, int]
    ) -> Result:
        return Result(
            name,
            True,
            2,
            10,
            0,
            0,
            0.9,
            0,
            0,
            precision,
            10,
            1.0,
            100,
            recall=recall,
            by_section=sections,
            checker=checker,
            rejected=[{"where": "SWOT", "problem": "partly", "note": "", "claim": "c"}],
        )

    m = metrics(
        [
            case("a", 0.8, 0.2, {"SWOT": [4, 3], "Risk": [2, 2]}, {"tp": 1, "fp": 0, "fn": 1, "tn": 8}),
            case("b", 0.6, 0.4, {"SWOT": [6, 3]}, {"tp": 2, "fp": 1, "fn": 0, "tn": 7}),
        ]
    )
    assert m["precision"] == 0.7 and m["recall"] == 0.3 and m["f1"] == 0.42
    assert m["by_section"]["SWOT"] == {"judged": 10, "precision": 0.6} and list(m["by_section"]) == ["SWOT", "Risk"]
    assert m["checker"]["tp"] == 3 and m["checker"]["accuracy"] == 0.9 and m["checker"]["recall"] == 0.75
    assert m["judge_problems"] == {"partly": 2}


def test_a_development_run_is_compared_with_the_baseline_over_its_cases() -> None:
    from evals.run import baseline_for, pick, verdict

    baseline = {
        "precision": 0.8,
        "backed_as_written": 0.9,
        "recall": 0.2,
        "source": "repo",
        "results": [
            {"case": "a", "ok": True, "precision": 0.95, "backed_as_written": 0.9, "recall": 0.2},
            {"case": "b", "ok": True, "precision": 0.65, "backed_as_written": 0.9, "recall": 0.2},
        ],
    }
    assert baseline_for(baseline, ["a", "b"]) is baseline  # the whole set: the whole baseline
    assert baseline_for(baseline, ["b"]) == {
        "precision": 0.65,
        "backed_as_written": 0.9,
        "recall": 0.2,
        "source": "repo",
        "cases": 1,
        "of": 2,
    }
    assert baseline_for(baseline, ["a", "z"]) is baseline  # a case it lacks: the set changed
    by_case = {**baseline, "by_case": {"a": {"precision": 0.9}, "b": {"precision": 0.7}}}
    assert baseline_for(by_case, ["a"])["precision"] == 0.9  # type: ignore[index]  # the means win
    # 66% on the hard case alone is no regression against its own 65%, though it's 14 pts under the set's 80%
    hard = Result("b", True, 3, 10, 0, 0, 0.9, 1, 0, 0.66, 10, 1.0, 100)
    hard.recall = 0.2
    assert verdict([hard], baseline) == (True, [])
    worse = Result("b", True, 3, 10, 0, 0, 0.9, 1, 0, 0.5, 10, 1.0, 100)
    passed, problems = verdict([worse], baseline)
    assert not passed and problems == ["precision fell from 65% to 50% on these 1 cases"]

    cases = [CASE, CASE.model_copy(update={"name": "rittal"})]
    assert pick(cases, None) == cases
    assert [c.name for c in pick(cases, ["rittal"])] == ["rittal"]
    with pytest.raises(ValueError, match="no eval case nope"):
        pick(cases, ["nope"])


async def test_cases_run_at_once_up_to_the_limit_and_come_back_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    import asyncio

    import evals.run

    running = peak = 0

    async def fake_case(case: Case, settings: object, services: object, on_event: object = None) -> Result:
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.02 if case.name == "a" else 0.001)  # the first finishes last
        running -= 1
        return Result(case.name, True, 2, 10, 0, 0, 0.9, 0, 0, 0.8, 10, 1.0, 10)

    monkeypatch.setattr(evals.run, "run_case", fake_case)
    cases = [CASE.model_copy(update={"name": n}) for n in "abcde"]
    results = await evaluate(cases, make_settings(), lambda c: None, concurrency=2)
    assert [r.case for r in results] == list("abcde") and peak == 2
    await evaluate(cases, make_settings(eval_concurrency=1), lambda c: None)
    assert peak == 2  # one at a time never exceeds it


def test_a_judge_outage_is_counted_and_fails_the_comparison() -> None:
    ok = Result("a", True, 2, 10, 0, 0, 0.8, 1, 0, 0.9, 10, 1.0, 100, recall=0.5, recall_facts=8)
    out = Result("b", True, 2, 10, 0, 0, 0.8, 1, 0, 0.9, 10, 1.0, 100, judge_failures=["recall: TimeoutError: slow"])
    m = metrics([ok, out])
    assert (m["recall_expected"], m["recall_failed"]) == (2, 1)
    passed, problems = verdict([ok, out], {"precision": 0.9})
    assert not passed and "the judge failed (recall" in problems[0] and "isn't comparable" in problems[0]
    assert "Judge failures: recall measured on 1 of 2 cases" in markdown([ok, out], problems)


def test_only_a_complete_run_replaces_the_baseline(tmp_path: Path) -> None:
    from evals.run import update_baseline

    path = tmp_path / "baseline.json"
    path.write_text('{"precision": 0.9}\n')
    good = Result("a", True, 2, 10, 0, 0, 0.8, 1, 0, 0.8, 10, 1.0, 100)
    broken = Result("b", False, 0, 0, 0, 0, None, 0, 0, None, 0, 1.0, 0, "boom")
    unjudged = Result("c", True, 2, 10, 0, 0, 0.8, 1, 0, 0.8, 10, 1.0, 100, judge_failures=["recall: x"])
    for results in ([good, broken], [good, unjudged], []):
        refused = update_baseline(path, results, [])
        assert refused and "incomplete" in refused and path.read_text() == '{"precision": 0.9}\n'
    regression = ["precision fell from 90% to 80%"]
    refused = update_baseline(path, [good], regression)
    assert refused and "--accept-regression" in refused and path.read_text() == '{"precision": 0.9}\n'
    assert update_baseline(path, [good], regression, accept_regression=True) is None
    assert json.loads(path.read_text())["precision"] == 0.8
    assert not list(tmp_path.glob(".*.tmp"))  # written through a temporary file, moved into place
