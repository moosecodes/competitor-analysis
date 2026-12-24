"""VERIFIER_MODE (app/pipeline/verify.py): a trained verifier beside the LLM checkers, run here
as a fake with fixed scores, so the tests need no weights, no torch and no API keys."""

import pytest

from app.config import Settings
from app.pipeline.graph import RunContext
from app.pipeline.services import Services, load_verifier
from app.pipeline.state import ClaimCheck, Revision
from app.schemas import CitedPoint
from ml import thresholds
from tests.fakes import FakeLLM, fake_services, make_settings
from tests.test_verify import checker, claim_ids, draft_with, run


class FakeVerifier:
    """P(unsupported) by the claim's text (0.5 for any other), and what it was asked."""

    name = "fake verifier"
    skip_below = 0.2
    veto_above = 0.8

    def __init__(self, scores: dict[str, float], fail: bool = False) -> None:
        self.scores, self.fail = scores, fail
        self.asked: list[tuple[str, list[str]]] = []

    def unsupported(self, claims: list[tuple[str, list[str]]]) -> list[float]:
        if self.fail:
            raise RuntimeError("out of memory")
        self.asked += claims
        return [self.scores.get(claim, 0.5) for claim, _ in claims]


def context(llm: FakeLLM, verifier: FakeVerifier | None, mode: str, second: FakeLLM | None = None) -> RunContext:
    base = fake_services(llm)
    services = Services(
        llm=llm,
        search=base.search,
        embeddings=base.embeddings,
        roles={"second_check": second} if second else {},
        verifier=verifier,
    )
    settings = make_settings(
        fact_check=True,
        verifier_mode=mode,
        verifier_path="/models/verifier",
        second_check_model="stronger" if second else "",
    )
    return RunContext(settings, services, None)


def checked_claims(llm: FakeLLM) -> list[str]:
    """Every claim text the fake LLM checker was asked about."""
    return [text for schema, user in llm.calls if schema is ClaimCheck for _, text in claim_ids(user)]


def points(*texts: str):  # type: ignore[no-untyped-def]
    return draft_with(*(CitedPoint(text=t, source_ids=[1]) for t in texts))


async def test_cascade_skips_the_first_checker_for_confident_claims_only() -> None:
    first = FakeLLM({ClaimCheck: checker(), Revision: [Revision(fixes=[])]})
    second = FakeLLM({ClaimCheck: checker(unsupported={"Sure"})})
    verifier = FakeVerifier({"Sure": 0.05, "Unsure": 0.6})
    draft = points("Sure", "Unsure")

    result = await run(context(first, verifier, "cascade", second), draft)

    assert "Sure" not in checked_claims(first) and "Unsure" in checked_claims(first)
    assert {"Sure", "Unsure"} <= set(checked_claims(second))  # the second still checks the skipped claim
    assert result.verifier_skipped >= 1
    assert "Sure" not in [p.text for p in draft.key_findings]  # the second model's "no" stood
    # what the verifier read: the claim with its cited source's text, no headers
    _, passages = next(pair for pair in verifier.asked if pair[0] == "Sure")
    assert passages[0].startswith("NVIDIA holds about 80%")  # one passage a cited source


async def test_veto_sends_a_passed_claim_the_verifier_doubts_to_the_writer() -> None:
    llm = FakeLLM({ClaimCheck: checker(), Revision: [Revision(fixes=[])]})
    verifier = FakeVerifier({"Doubtful": 0.95, "Fine": 0.1})
    draft = points("Doubtful", "Fine")

    result = await run(context(llm, verifier, "veto"), draft)

    assert result.verifier_vetoed == 1
    assert [p.text for p in draft.key_findings] == ["Fine"]  # not corrected, so removed
    assert {"Doubtful", "Fine"} <= set(checked_claims(llm))  # the LLM checked everything first
    assert llm.count(Revision) == 1


async def test_llm_mode_never_asks_the_verifier() -> None:
    llm = FakeLLM({ClaimCheck: checker()})
    verifier = FakeVerifier({"A": 0.99})
    ctx = context(llm, verifier, "veto")
    ctx.settings = make_settings(fact_check=True)  # VERIFIER_MODE=llm, the default

    result = await run(ctx, points("A"))

    assert verifier.asked == [] and result.verifier_vetoed == 0 and result.verifier_skipped == 0


async def test_a_failing_verifier_leaves_the_llm_checks_as_they_are() -> None:
    llm = FakeLLM({ClaimCheck: checker()})
    result = await run(context(llm, FakeVerifier({}, fail=True), "cascade"), points("A", "B"))
    assert set(checked_claims(llm)) >= {"A", "B"} and result.verifier_skipped == 0


def test_the_mode_needs_a_model_and_the_ml_package() -> None:
    with pytest.raises(ValueError, match="needs VERIFIER_PATH"):
        Settings(openai_api_key="x", tavily_api_key="x", verifier_mode="cascade", verifier_path="")
    assert load_verifier(make_settings()) is None  # "llm": nothing loaded


def test_the_verifier_is_recorded_with_the_run_models() -> None:
    llm = FakeLLM({})
    services = Services(llm=llm, search=fake_services(llm).search, embeddings=None, verifier=FakeVerifier({}))  # type: ignore[arg-type]
    assert services.models()["verifier"] == "fake verifier"


def test_cascade_skips_only_where_it_misses_no_more_than_the_checker() -> None:
    p = [0.05, 0.1, 0.15, 0.3, 0.5, 0.9]
    y = [False, False, True, False, True, True]
    # skipping under 0.15 misses nothing; under 0.3 one of three (33%)
    assert thresholds.cascade_threshold(y, p, max_miss=0.0) == 0.15
    assert thresholds.cascade_threshold(y, p, max_miss=0.34) == 0.5
    assert thresholds.cascade_threshold([True], [0.1], max_miss=0.0) == 0.0  # nothing safe to skip
    assert thresholds.skipped_share(p, 0.15) == pytest.approx(2 / 6)


def test_veto_fires_only_where_it_is_right_often_enough() -> None:
    p = [0.95, 0.9, 0.85, 0.8, 0.7, 0.2]
    y = [True, True, False, True, False, False]
    assert thresholds.veto_threshold(y, p, min_precision=0.75, min_flags=2) == 0.8  # 3 of 4 right
    assert thresholds.veto_threshold(y, p, min_precision=0.99, min_flags=2) == 0.9  # the top 2 only
    assert thresholds.veto_threshold(y, p, min_precision=0.99, min_flags=5) == thresholds.NEVER
