"""Shared scores: a company gets the same scores in every report it's in (app/pipeline/scoring.py)."""

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel

from app.pipeline.graph import run_analysis
from app.pipeline.scoring import (
    CalibratedCompany,
    Calibration,
    CompanyScores,
    Evidence,
    SharedScores,
    apply_scores,
    company_key,
    rescore_reports,
    score_companies,
)
from app.pipeline.state import ResearchPlan
from app.schemas import DIMENSIONS, DimensionScore, Report, ReportDraft
from tests.fakes import FakeLLM, FakeSearch, fake_services, make_settings, profile, sample_draft, sample_report


class MemoryCache:
    def __init__(self) -> None:
        self.kept: dict[str, SharedScores] = {}

    async def get(self, name: str) -> SharedScores | None:
        return self.kept.get(company_key(name))

    async def put(self, scores: SharedScores) -> None:
        self.kept[company_key(scores.name)] = scores


def flat(score: int, rationale: str = "r") -> list[DimensionScore]:
    return [DimensionScore(dimension=d, score=score, rationale=rationale) for d in DIMENSIONS]


def scorer(by_company: dict[str, int]):  # type: ignore[no-untyped-def]
    """A model that scores each company as given, and records what it was asked."""
    calls: list[tuple[str, str]] = []

    async def structured(schema: type[BaseModel], system: str, user: str) -> BaseModel:
        calls.append((schema.__name__, user))
        if schema is CompanyScores:
            name = user.split("Company: ", 1)[1].split("\n", 1)[0]
            return CompanyScores(scores=flat(by_company[name]))
        return Calibration(companies=[])

    return structured, calls


async def test_each_company_is_scored_on_its_own_evidence_then_compared_and_kept() -> None:
    structured, calls = scorer({"MLB": 6, "NBA": 7})
    cache = MemoryCache()
    evidence = [Evidence("MLB", summary="Baseball", passages=["MLB revenue $12B"]), Evidence("NBA", passages=["NBA"])]

    scores = await score_companies(structured, "Sports leagues", evidence, cache)

    assert {n: s[0].score for n, s in scores.items()} == {"MLB": 6, "NBA": 7}
    scored = [user for name, user in calls if name == "CompanyScores"]
    assert len(scored) == 2
    # one company's evidence only, and nothing about which report it's for
    mlb = next(u for u in scored if u.startswith("Company: MLB"))
    assert "MLB revenue $12B" in mlb and "NBA" not in mlb
    assert [name for name, _ in calls].count("Calibration") == 1
    assert set(cache.kept) == {"mlb", "nba"}


async def test_scores_another_report_made_are_fixed_and_not_scored_again() -> None:
    cache = MemoryCache()
    await cache.put(SharedScores(name="NFL", sector="Sports", scores=flat(9), scored_at=datetime.now(UTC)))
    structured, calls = scorer({"MLB": 6})

    scores = await score_companies(structured, "Sports", [Evidence("MLB"), Evidence("NFL")], cache)

    assert scores["NFL"][0].score == 9
    assert [u for n, u in calls if n == "CompanyScores"] and all("NFL" not in u.split("\n", 1)[0] for n, u in calls)
    calibration = next(u for n, u in calls if n == "Calibration")
    assert "## NFL (FIXED)" in calibration and "## MLB (to check)" in calibration


async def test_the_side_by_side_check_can_move_only_the_new_scores() -> None:
    cache = MemoryCache()
    await cache.put(SharedScores(name="NFL", sector="Sports", scores=flat(9), scored_at=datetime.now(UTC)))

    async def structured(schema: type[BaseModel], system: str, user: str) -> BaseModel:
        if schema is CompanyScores:
            return CompanyScores(scores=flat(9))
        # lowers MLB, and tries (and fails) to change the fixed NFL
        return Calibration(
            companies=[CalibratedCompany(name="MLB", scores=flat(6)), CalibratedCompany(name="NFL", scores=flat(2))]
        )

    scores = await score_companies(structured, "Sports", [Evidence("MLB"), Evidence("NFL")], cache)

    assert scores["MLB"][0].score == 6 and scores["NFL"][0].score == 9
    assert (await cache.get("MLB")).scores[0].score == 6  # type: ignore[union-attr]


async def test_missing_or_out_of_range_scores_are_filled_and_clamped() -> None:
    async def structured(schema: type[BaseModel], system: str, user: str) -> BaseModel:
        return CompanyScores(scores=[DimensionScore(dimension=DIMENSIONS[0], score=14, rationale="big")])

    scores = (await score_companies(structured, "X", [Evidence("Solo")], None))["Solo"]

    assert [s.dimension for s in scores] == list(DIMENSIONS)
    assert scores[0].score == 10 and scores[1].score == 5


def test_scores_are_matched_by_company_however_its_name_is_written() -> None:
    companies = [profile("NVIDIA Corporation", True, []), profile("Advanced Micro Devices", False, [])]
    matched = apply_scores(companies, {"Nvidia": flat(8)})
    assert matched == 1
    assert companies[0].scores[0].score == 8 and companies[1].scores[0].score == 7


async def test_two_reports_give_a_shared_rival_the_same_scores() -> None:
    """The MLB, NBA, NFL case: each report's own company used to come out on top."""
    cache = MemoryCache()
    sizes = {"NVIDIA": 9, "AMD": 7, "Intel": 5}

    def scores_by_company(user: str) -> BaseModel:
        return CompanyScores(scores=flat(sizes[user.split("Company: ", 1)[1].split("\n", 1)[0]]))

    def llm(plan: ResearchPlan) -> FakeLLM:
        # the writer scores its own company 10 and the rest 1; the shared scores replace that
        draft = sample_draft([1])
        for company in draft.companies:
            company.is_target = company.name == plan.canonical_name
            company.scores = flat(10 if company.is_target else 1)
        return FakeLLM(
            {
                ResearchPlan: [plan],
                ReportDraft: [draft],
                CompanyScores: scores_by_company,
                Calibration: lambda _: Calibration(companies=[]),
            }
        )

    nvidia_plan = ResearchPlan(
        is_valid_company=True, canonical_name="NVIDIA", sector="Chips", competitors=["AMD", "Intel"], queries=[]
    )
    amd_plan = ResearchPlan(
        is_valid_company=True, canonical_name="AMD", sector="Chips", competitors=["NVIDIA", "Intel"], queries=[]
    )
    settings = make_settings(pipeline="v2")
    first_llm, second_llm = llm(nvidia_plan), llm(amd_plan)
    first = await run_analysis("nvidia", settings, fake_services(first_llm, FakeSearch()), score_cache=cache)
    second = await run_analysis("amd", settings, fake_services(second_llm, FakeSearch()), score_cache=cache)

    def averages(report: Report) -> dict[str, float]:
        return {c.name: sum(s.score for s in c.scores) / len(c.scores) for c in report.companies}

    assert averages(first) == averages(second) == {"NVIDIA": 9, "AMD": 7, "Intel": 5}
    assert first_llm.count(CompanyScores) == 3
    assert second_llm.count(CompanyScores) == 0  # all three reused from the first report
    writer = next(user for schema, user in second_llm.calls if schema is ReportDraft)
    assert "Shared scores" in writer and "- Market position: 9" in writer


async def test_reports_already_made_are_rescored_consistently() -> None:
    old, newer = sample_report(), sample_report()
    newer.slug, newer.company, newer.website = "amd", "AMD", "amd.com"
    newer.generated_at = old.generated_at + timedelta(hours=1)
    for report, own in ((old, "NVIDIA"), (newer, "AMD")):
        for company in report.companies:
            company.is_target = company.name == own
            company.website = company.name.lower() + ".com"
            company.scores = flat(10 if company.name == own else 2)
    structured, calls = scorer({"NVIDIA": 8, "AMD": 6, "Intel": 4})
    saved: list[str] = []

    async def save(report: Report) -> None:
        saved.append(report.slug)

    changed, scored = await rescore_reports([newer, old], structured, MemoryCache(), save)

    assert (changed, scored) == (2, 3)
    assert saved == [old.slug, "amd"]  # oldest first
    for report in (old, newer):
        assert {c.name: c.scores[0].score for c in report.companies} == {"NVIDIA": 8, "AMD": 6, "Intel": 4}
    assert [n for n, _ in calls].count("CompanyScores") == 3  # each company once


async def test_a_score_from_thin_evidence_says_so_and_keeps_saying_so() -> None:
    from app.pipeline.scoring import CalibratedCompany, Calibration, CompanyScores, Evidence, complete, score_companies

    # a dimension the scorer couldn't score at all is a thin 5
    [first, *_] = complete([])
    assert first.score == 5 and first.thin

    def scored(user: str) -> CompanyScores:
        return CompanyScores(
            scores=[DimensionScore(dimension=d, score=6, rationale="r", thin=d == "Pricing power") for d in DIMENSIONS]
        )

    def calibrated(user: str) -> Calibration:
        assert "Pricing power: 6 [thin]" in user  # the calibrator sees which are thin
        # it returns the scores without the flag: the flag is kept anyway
        same = [DimensionScore(dimension=d, score=6, rationale="r") for d in DIMENSIONS]
        return Calibration(
            companies=[CalibratedCompany(name="A", scores=same), CalibratedCompany(name="B", scores=same)]
        )

    async def structured(schema, system, user):  # type: ignore[no-untyped-def]
        return scored(user) if schema is CompanyScores else calibrated(user)

    result = await score_companies(structured, "Robots", [Evidence(name="A"), Evidence(name="B")], None)
    assert [s.dimension for s in result["A"] if s.thin] == ["Pricing power"]


async def test_exact_match_wins_and_ambiguous_scores_are_rejected() -> None:
    import fakeredis

    from app.pipeline.scoring import RedisScoreCache, apply_scores, match_name

    profile = sample_report().companies[0]
    profile.name = "Acme Labs"
    for scores in ({"Acme": flat(1), "Acme Labs": flat(9)}, {"Acme Labs": flat(9), "Acme": flat(1)}):
        assert apply_scores([profile], scores) == 1 and profile.scores[0].score == 9
    assert match_name(["Acme Labs", "Acme Energy"], "Acme") is None
    cache = RedisScoreCache(fakeredis.FakeAsyncRedis(decode_responses=True), 1)
    await cache.put(
        SharedScores(name="Acme", website="acme.com", sector="Labs", scores=flat(8), scored_at=datetime.now(UTC))
    )
    assert await cache.get("Acme", "Labs", "acme.com")
    assert not await cache.get("Acme", "Shipping", "acme.com")
    assert not await cache.get("Acme", "Labs", "acme.org")
