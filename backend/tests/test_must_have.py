"""Must-have facts (evals/must_have.py): the lists, their checks against the cases, the judge's
verdicts, and the measure in a replayed run."""

import json
from pathlib import Path

import pytest

from app.pipeline.services import Services
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ReportDraft
from evals import must_have
from evals.cases import Case
from evals.must_have import FactVerdict, MustHaveCheck, MustHaveFact, MustHaveList
from evals.run import JudgeVerdict, JudgeVerdicts, RecallCheck, evaluate, markdown, metrics
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sufficient, valid_plan
from tests.test_evals import CASE, PAGES

URLS = [p["url"] for p in PAGES]
FACTS = [
    "NVIDIA's share of the GPU market is 80%.",
    "AMD prices the MI300 below NVIDIA's equivalent.",
    "Intel sells Gaudi accelerators against NVIDIA.",
    "NVIDIA publishes its results on its investor page.",
    "Intel competes with NVIDIA on price and market share.",
]


def a_list(n: int = 5, case: str = "nvidia") -> MustHaveList:
    return MustHaveList(case=case, facts=[MustHaveFact(fact=f, source=URLS[i % 3]) for i, f in enumerate(FACTS[:n])])


def write(folder: Path, found: MustHaveList, name: str | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name or found.case}.json"
    path.write_text(found.model_dump_json(indent=2))
    return path


def cases_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "cases"
    folder.mkdir()
    (folder / "nvidia.json").write_text(CASE.model_dump_json())
    return folder


def test_a_list_needs_enough_distinct_facts_each_from_a_saved_page(tmp_path: Path) -> None:
    folder = tmp_path / "must_have"
    write(folder, a_list())
    assert must_have.for_case("nvidia", folder) is not None
    assert must_have.problems(a_list(), CASE) == []
    # a short list is a draft: kept, reported, not measured
    write(folder, a_list(3))
    assert must_have.for_case("nvidia", folder) is None
    assert "a draft" in must_have.problems(a_list(3), CASE)[0]
    assert must_have.for_case("nobody", folder) is None
    # a fact from a page the case doesn't have: the replayed research couldn't find it
    stray = a_list()
    stray.facts[0].source = "https://elsewhere.example/page"
    assert "isn't one of the case's saved pages" in must_have.problems(stray, CASE)[0]
    assert "no eval case" in must_have.problems(a_list(), None)[0]
    with pytest.raises(ValueError, match="listed twice"):
        MustHaveList(case="nvidia", facts=[MustHaveFact(fact=FACTS[0], source=URLS[0])] * 2)
    with pytest.raises(ValueError):
        MustHaveFact(fact="short", source=URLS[0])


def test_check_reads_every_list_against_its_case(tmp_path: Path) -> None:
    folder, cases = tmp_path / "must_have", cases_dir(tmp_path)
    write(folder, a_list())
    assert must_have.check(folder, cases) == []
    write(folder, a_list(case="someone-else"), name="misnamed")
    (folder / "broken.json").write_text("{not json")
    found = must_have.check(folder, cases)
    assert any(p.startswith("broken.json") for p in found)
    assert any("misnamed.json: names case someone-else" in p for p in found)
    assert any("someone-else: there's no eval case" in p for p in found)


def test_every_list_in_the_repo_matches_its_case() -> None:
    assert [p for p in must_have.check() if "a draft" not in p] == []


async def test_the_judge_marks_each_fact_stated_contradicted_or_missing() -> None:
    asked: list[str] = []

    def judge(user: str) -> MustHaveCheck:
        asked.append(user)
        if len(asked) > 1:  # the retry: only the fact left out, and still no verdict
            assert "[F5] " in user and "[F1] " not in user
            return MustHaveCheck(verdicts=[FactVerdict(fact=9, status="stated")])
        assert "[F1] " in user and "[F5] " in user and "The report:\nthe text" in user
        return MustHaveCheck(
            verdicts=[
                FactVerdict(fact=1, status="stated", quote="80% of GPUs"),
                FactVerdict(fact=2, status="contradicted", quote="AMD charges more"),
                FactVerdict(fact=3, status="missing"),
                FactVerdict(fact=4, status="stated"),
            ]  # no verdict for fact 5: counted missing
        )

    measured = await must_have.measure(fake_services(FakeLLM({MustHaveCheck: judge})), "NVIDIA", "the text", a_list())
    assert (measured.share, measured.facts, measured.stated, measured.contradicted) == (0.4, 5, 2, 1)
    assert measured.missing == [FACTS[1], FACTS[2], FACTS[4]]
    # every fact's verdict is kept, with the judge's quote and reason, to check the judge later
    assert [v["status"] for v in measured.verdicts] == ["stated", "contradicted", "missing", "stated", "missing"]
    assert measured.verdicts[0]["quote"] == "80% of GPUs"
    assert measured.verdicts[4]["reason"] == "no verdict given"
    # the judge's own gaps, apart from the report's: asked once more, then counted
    assert len(asked) == 2 and measured.unjudged == 1 and measured.unknown == [9]


async def test_a_retry_fills_in_what_the_judge_left_out_and_duplicates_are_noted() -> None:
    answers = iter(
        [
            MustHaveCheck(
                verdicts=[
                    FactVerdict(fact=1, status="stated"),
                    FactVerdict(fact=1, status="missing"),  # twice: the first is kept
                    *[FactVerdict(fact=n, status="missing") for n in (2, 3)],
                ]
            ),
            MustHaveCheck(verdicts=[FactVerdict(fact=n, status="stated") for n in (4, 5)]),
        ]
    )
    measured = await must_have.measure(
        fake_services(FakeLLM({MustHaveCheck: lambda _user: next(answers)})), "NVIDIA", "the text", a_list()
    )
    assert (measured.stated, measured.unjudged, measured.duplicates) == (3, 0, [1])


async def test_a_facts_reason_is_never_shown_to_the_judge() -> None:
    found = a_list()
    found.facts[0].why = "the reason it matters"
    seen: list[str] = []

    def judge(user: str) -> MustHaveCheck:
        seen.append(user)
        return MustHaveCheck(verdicts=[])

    await must_have.measure(fake_services(FakeLLM({MustHaveCheck: judge})), "NVIDIA", "the text", found)
    assert "the reason it matters" not in seen[0]


async def test_a_run_measures_a_case_with_a_list_and_skips_one_without(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "must_have"
    write(folder, a_list())
    monkeypatch.setattr(must_have, "FOLDER", folder)
    asked: list[str] = []

    def judge(user: str) -> JudgeVerdicts:
        n = user.count("\n[C") + user.startswith("[C")
        return JudgeVerdicts(verdicts=[JudgeVerdict(claim=i, supported=True) for i in range(1, n + 1)])

    def facts(user: str) -> MustHaveCheck:
        asked.append(user)
        return MustHaveCheck(
            verdicts=[FactVerdict(fact=n, status="stated" if n <= 3 else "missing") for n in range(1, 6)]
        )

    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan(), valid_plan()],
            GapReview: [sufficient(), sufficient()],
            ReportDraft: [sample_draft([1, 2]), sample_draft([1, 2])],
            JudgeVerdicts: judge,
            RecallCheck: lambda user: RecallCheck(facts=[]),
            MustHaveCheck: facts,
        }
    )

    def services_for(case: Case) -> Services:
        base = fake_services(llm)
        return Services(llm=llm, search=case.replay_search(), embeddings=base.embeddings)

    other = CASE.model_copy(update={"name": "nvidia-unlisted"})
    with_list, without = await evaluate([CASE, other], make_settings(), services_for)
    assert len(asked) == 1  # only the case with a list costs a judge call
    assert (with_list.must_have, with_list.must_have_facts, with_list.must_have_missed) == (0.6, 5, FACTS[3:])
    assert without.must_have is None and without.must_have_facts == 0
    m = metrics([with_list, without])
    assert (m["must_have"], m["must_have_cases"], m["must_have_facts"], m["must_have_contradicted"]) == (0.6, 1, 5, 0)
    assert "Must-have facts: 60% stated, over 1 cases with a list (5 facts, 0 contradicted)." in markdown(
        [with_list, without], []
    )
    assert "must_have" not in metrics([without])  # no list anywhere: nothing reported
    [record] = [r for r in with_list.claim_records if r.get("kind") == "case"]
    assert record["must_have"] == 0.6 and record["must_have_facts"] == 5
    # the verdicts and the text they were judged on are saved, so the facts can be judged again
    assert len(record["must_have_verdicts"]) == 5 and record["report_text"]


def test_add_writes_a_list_a_fact_at_a_time(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "must_have"
    answers = iter([FACTS[0], "1", FACTS[0], "1", "too short", "2", FACTS[1], "99", FACTS[1], "2", ""])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    must_have._add(CASE, folder)
    saved = json.loads((folder / "nvidia.json").read_text())
    # the repeat, the too-short fact and the bad page number were refused; the list kept the rest
    assert [f["fact"] for f in saved["facts"]] == [FACTS[0], FACTS[1]]
    assert [f["source"] for f in saved["facts"]] == [URLS[0], URLS[1]]
