"""A model of its own for the writer, the fact-checker or the judge (WRITER_MODEL,
FACT_CHECK_MODEL, JUDGE_MODEL): each role's calls go to its model, the rest to LLM_MODEL."""

import pytest

from app.pipeline.graph import run_analysis
from app.pipeline.prompts import DRAFTER_SYSTEM
from app.pipeline.services import Services, build_services
from app.pipeline.state import ClaimCheck, ClaimFix, GapReview, ProseCheck, ResearchPlan, Revision
from app.schemas import ReportDraft
from evals.run import JudgeVerdict, JudgeVerdicts, judge
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_verify import checker, claim_ids


class Named(FakeLLM):
    def __init__(self, name: str, *args, **kwargs) -> None:  # type: ignore[no-untyped-def]
        super().__init__(*args, **kwargs)
        self.model_name = name


def test_only_roles_on_another_model_get_one() -> None:
    settings = make_settings(writer_model="", fact_check_model="gpt-5.5", judge_model="gpt-6-luna")
    assert settings.writer_model is None  # empty in the env file: the default
    assert settings.role_models() == {"fact_check": "gpt-5.5"}  # the judge's is LLM_MODEL already
    services = build_services(settings)
    assert services.llm_for("fact_check").model_name == "gpt-5.5"
    assert services.llm_for("writer") is services.llm and services.llm_for(None) is services.llm
    assert services.models() == {"default": "gpt-6-luna", "fact_check": "gpt-5.5"}


async def test_the_writer_and_the_checker_run_on_their_own_models() -> None:
    default = Named("default", {ResearchPlan: [valid_plan()], GapReview: [sufficient()]})
    writer = Named(
        "writer-model",
        {
            ReportDraft: [sample_draft([3, 1])],
            Revision: lambda user: Revision(fixes=[ClaimFix(claim=i, action="remove") for i, _ in claim_ids(user)]),
        },
    )
    checking = Named("checker-model", {ClaimCheck: checker(unsupported={"Strong"})})
    base = fake_services(default)
    services = Services(
        llm=default,
        search=base.search,
        embeddings=base.embeddings,
        roles={"writer": writer, "fact_check": checking},
    )

    report = await run_analysis("nvidia", make_settings(fact_check=True), services)

    assert {s for s, _ in default.calls} == {ResearchPlan, GapReview}  # the planner and the research review
    assert {s for s, _ in writer.calls} == {ReportDraft, Revision}  # the draft, and its corrections
    assert {s for s, _ in checking.calls} == {ClaimCheck, ProseCheck}  # the claims, then the uncited text
    assert report.stats.model == "default"
    assert report.stats.role_models == {"writer": "writer-model", "fact_check": "checker-model"}


async def test_the_judge_runs_on_its_own_model() -> None:
    default = FakeLLM({})
    judging = FakeLLM(
        {JudgeVerdicts: lambda user: JudgeVerdicts(verdicts=[JudgeVerdict(claim=1, supported=True)])},
    )
    base = fake_services(default)
    report = sample_report()
    pages = {s.url: "text" for s in report.sources}

    await judge(
        Services(llm=default, search=base.search, embeddings=base.embeddings, roles={"judge": judging}), report, pages
    )

    assert [s for s, _ in judging.calls] == [JudgeVerdicts] and not default.calls


def test_a_role_can_reason_harder_on_the_same_model() -> None:
    settings = make_settings(writer_reasoning_effort="medium", judge_reasoning_effort="", llm_reasoning_effort="low")
    assert settings.judge_reasoning_effort is None  # empty: the default
    assert settings.role_efforts() == {"writer": "medium"}
    services = build_services(settings)
    writer = services.llm_for("writer")
    assert writer is not services.llm and writer.model_name == "gpt-6-luna" and writer.effort == "medium"  # type: ignore[attr-defined]
    assert services.models() == {"default": "gpt-6-luna", "writer": "gpt-6-luna (medium)"}
    # Its own model and effort together; an effort equal to the default's needs no client of its own.
    both = build_services(
        make_settings(judge_model="gpt-6.2-sol", judge_reasoning_effort="low", llm_reasoning_effort="low")
    )
    assert both.models() == {"default": "gpt-6-luna", "judge": "gpt-6.2-sol"}


def test_a_role_effort_with_a_temperature_is_refused_at_startup() -> None:
    with pytest.raises(ValueError, match="WRITER_REASONING_EFFORT=high needs LLM_TEMPERATURE to be empty"):
        make_settings(llm_reasoning_effort="none", llm_temperature=0, writer_reasoning_effort="high")


def test_the_writer_is_told_to_back_every_fact_it_cites() -> None:
    """The fact-check's most common finding was a claim only partly backed: several facts, one cited."""
    assert "backed in full by the passages it cites" in DRAFTER_SYSTEM
    assert "no rankings" in DRAFTER_SYSTEM


def test_a_judge_on_a_checkers_model_is_noticed() -> None:
    assert make_settings(
        fact_check=True, judge_model="gpt-6.2-sol", second_check_model="gpt-6.2-sol"
    ).judge_shares_a_checker()
    assert make_settings(
        fact_check=True, judge_model="", second_check_model=""
    ).judge_shares_a_checker()  # all LLM_MODEL
    assert not make_settings(
        fact_check=True, judge_model="judge-x", second_check_model="gpt-6.2-sol"
    ).judge_shares_a_checker()
