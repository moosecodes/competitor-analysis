"""Reports on competitors the user chose: exactly those are researched and profiled, under a
slug of their own, without touching the company's usual report."""

from collections.abc import AsyncIterator

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.billing import BillingStore
from app.pipeline.graph import report_slug, run_analysis
from app.pipeline.state import ResearchPlan
from app.reports import ReportRequest
from app.schemas import ReportDraft
from app.store import Store
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, valid_plan
from tests.test_access import ACCOUNTS, as_jane, client
from tests.test_api import FakeQueue


async def test_the_report_compares_exactly_the_chosen_rivals() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]})  # the planner says AMD, Intel

    report = await run_analysis(
        "nvidia", make_settings(pipeline="v2"), fake_services(llm), website="nvidia.com", competitors=["Qualcomm"]
    )

    (_, planner_prompt) = next(c for c in llm.calls if c[0] is ResearchPlan)
    assert "The user chose the competitors to compare against: Qualcomm" in planner_prompt
    assert sorted({company for company, _ in llm.turns}) == ["NVIDIA", "Qualcomm"]  # one researcher each, no others
    (_, draft_prompt) = next(c for c in llm.calls if c[0] is ReportDraft)
    assert "profile the\ntarget and exactly these competitors" in draft_prompt and "Qualcomm" in draft_prompt
    # The writer profiled two rivals anyway; only as many as were chosen are kept.
    assert sum(not c.is_target for c in report.companies) == 1
    assert report.slug == "nvidia-vs-qualcomm" and report.chosen_competitors == ["Qualcomm"]


async def test_without_a_choice_nothing_changes() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]})
    report = await run_analysis("nvidia", make_settings(pipeline="v2"), fake_services(llm))
    assert report.slug == "nvidia" and report.chosen_competitors is None
    assert "The user chose" not in next(u for s, u in llm.calls if s is ResearchPlan)


def test_the_request() -> None:
    body = ReportRequest(website="nvidia.com", competitors=["  Intel ", "AMD", "amd", ""])
    assert body.competitors == ["Intel", "AMD"]  # tidied, each once
    # The same rivals in any order are the same request; none is the company's usual one.
    assert body.input_slug == ReportRequest(website="nvidia.com", competitors=["AMD", "Intel"]).input_slug
    assert body.input_slug == "nvidia-com--vs--amd-intel"
    assert ReportRequest(website="nvidia.com", competitors=[]).input_slug == "nvidia-com"
    assert report_slug("NVIDIA", ["AMD", "Intel"]) == "nvidia-vs-amd-intel"


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


async def test_starting_one_and_the_free_plans_limit(app: FastAPI) -> None:
    queue: FakeQueue = app.state.queue
    async with client(app) as c:
        await as_jane(app, c)
        too_many = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": ["AMD", "Intel", "Arm"]})
        assert too_many.status_code == 422
        assert "at most 2 competitors" in too_many.json()["detail"] and "Upgrade to Pro" in too_many.json()["detail"]
        assert queue.jobs == []

        started = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": ["AMD", "Intel"]})
        assert started.status_code == 202
        assert queue.jobs[-1][2:] == ("nvidia-com--vs--amd-intel", "nvidia.com")
        assert queue.competitors[-1] == ["AMD", "Intel"]

        await BillingStore(app.state.access).set_plan("google:1001", plan="pro", source="admin", status="active")
        four = await c.post("/api/reports", json={"website": "x.com", "competitors": ["A", "B", "C", "D"]})
        assert four.status_code == 202


async def test_it_doesnt_take_the_place_of_the_usual_report(app: FastAPI) -> None:
    store: Store = app.state.store
    usual = sample_report("NVIDIA")
    await store.save_report(usual, input_slug="nvidia-com")
    chosen = sample_report("NVIDIA")
    chosen.slug, chosen.chosen_competitors = "nvidia-vs-amd", ["AMD"]
    await store.save_report(chosen, input_slug="nvidia-com--vs--amd")

    assert await store.resolve("nvidia-com") == "nvidia"  # the website still leads to the usual one
    assert await store.resolve("nvidia-com--vs--amd") == "nvidia-vs-amd"
    async with client(app) as c:
        await as_jane(app, c)
        again = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": ["amd"]})
        assert again.json() == {"status": "ready", "slug": "nvidia-vs-amd"}


def test_a_choice_can_be_a_name_a_website_or_both() -> None:
    from app.pipeline.graph import split_choice

    assert split_choice("AMD") == ("AMD", None)
    assert split_choice("amd.com") == (None, "amd.com")
    assert split_choice("Advanced Micro Devices (https://www.AMD.com/en)") == ("Advanced Micro Devices", "amd.com")
    assert split_choice("AMD (not a site)") == ("AMD", None)


async def test_rivals_carry_their_websites_from_the_plan_never_the_writer() -> None:
    plan = valid_plan()  # AMD and Intel
    plan.competitor_websites = ["amd.com", "not a website"]
    draft = sample_draft([1, 2])
    for company in draft.companies:
        company.website = "made-up.example"  # the writer's guess is ignored
    llm = FakeLLM({ResearchPlan: [plan], ReportDraft: [draft]})

    report = await run_analysis("nvidia", make_settings(pipeline="v2"), fake_services(llm), website="nvidia.com")

    sites = {c.name: c.website for c in report.companies}
    assert sites == {"NVIDIA": "nvidia.com", "AMD": "amd.com", "Intel": None}
    briefs = [b for b in llm.briefs if "Your company: AMD" in b]
    assert briefs and "Its website: amd.com" in briefs[0]


async def test_chosen_rivals_given_by_website_are_named_by_the_planner() -> None:
    plan = valid_plan()
    plan.competitors, plan.competitor_websites = ["Advanced Micro Devices", "Intel"], ["", "intel.com"]
    llm = FakeLLM({ResearchPlan: [plan], ReportDraft: [sample_draft([1, 2])]})

    report = await run_analysis(
        "nvidia",
        make_settings(pipeline="v2"),
        fake_services(llm),
        website="nvidia.com",
        competitors=["amd.com", "Intel"],
    )

    assert report.chosen_competitors == ["Advanced Micro Devices", "Intel"]
    assert report.slug == "nvidia-vs-advanced-micro-devices-intel"
