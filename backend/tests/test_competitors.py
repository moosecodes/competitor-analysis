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
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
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
    assert report.slug == report_slug("NVIDIA", ["Qualcomm"]) and report.chosen_competitors == ["Qualcomm"]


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
    assert body.input_slug == 'site:nvidia.com--vs--["amd","intel"]'
    assert ReportRequest(website="nvidia.com", competitors=[]).input_slug == "site:nvidia.com"
    # The report's address: the company's with a short code for the choice, in any order, and as
    # short however many rivals (a long one broke tracking: its slug was too long to send).
    assert report_slug("NVIDIA", ["AMD", "Intel"]) == report_slug("NVIDIA", ["Intel", "AMD"]) == "nvidia-8c5j"
    assert report_slug("NVIDIA", ["AMD"]) != report_slug("NVIDIA", ["AMD", "Intel"])
    eight = [f"The {n} Semiconductor Manufacturing Corporation of America" for n in range(8)]
    assert len(report_slug("Berkshire Hathaway Inc.", eight)) == len("berkshire-hathaway-inc-") + 4
    assert report_slug("NVIDIA", []) == report_slug("NVIDIA") == "nvidia"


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
        assert queue.jobs[-1][2:] == ('site:nvidia.com--vs--["amd","intel"]', "nvidia.com")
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


async def test_regenerating_a_comparison_takes_its_place(app: FastAPI) -> None:
    """The chooser asked for "AMD (amd.com)"; the report keeps the name it found, "Advanced Micro
    Devices", which is what Regenerate sends: it names the report it replaces, and the new one
    (at an address of the current kind) takes its place, the old link leading to it."""
    store: Store = app.state.store
    queue: FakeQueue = app.state.queue
    old = sample_report("NVIDIA")
    old.slug, old.chosen_competitors = "nvidia-vs-advanced-micro-devices", ["Advanced Micro Devices"]
    await store.save_report(old, input_slug="nvidia-com--vs--amd-amd-com")
    regenerate = {"website": "nvidia.com", "competitors": ["Advanced Micro Devices"], "refresh": True}
    await BillingStore(app.state.access).set_plan("google:9000", plan="enterprise", source="admin", status="active")
    async with client(app) as c:
        await as_admin(app, c)
        # someone else's rivals, or another company's report: not a regeneration of it
        for wrong in ({"competitors": ["Intel"]}, {"website": "amd.com"}):
            assert (await c.post("/api/reports", json=regenerate | wrong | {"replaces": old.slug})).status_code == 202
        assert [job[2] for job in queue.jobs] == [
            'site:nvidia.com--vs--["intel"]',
            'site:amd.com--vs--["advanced micro devices"]',
        ]
        started = await c.post("/api/reports", json=regenerate | {"replaces": old.slug})
        assert started.status_code == 202 and queue.jobs[-1][2] == old.slug

    new = sample_report("NVIDIA")
    new.slug = report_slug("NVIDIA", ["Advanced Micro Devices"])
    new.chosen_competitors = ["Advanced Micro Devices"]
    await store.save_report(new, input_slug=queue.jobs[-1][2])  # as the worker does
    assert await store.get_report_json(old.slug) is None
    assert await store.resolve(old.slug) == await store.resolve("nvidia-com--vs--amd-amd-com") == new.slug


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
    assert report.slug == report_slug("NVIDIA", ["Advanced Micro Devices", "Intel"])


# ------------------------------------------------------------------ choosing them before the report
from app.competitors import CandidateIn, DiscoveryIn  # noqa: E402
from app.pipeline.services import SearchHit  # noqa: E402
from tests.fakes import FakeSearch  # noqa: E402

FOUND = DiscoveryIn(
    is_valid_company=True,
    canonical_name="NVIDIA Corporation",
    sector="Semiconductors",
    competitors=[
        CandidateIn(name=name, website=site, why=f"{name} sells chips too.")
        for name, site in [
            ("AMD", "amd.com"),
            ("Intel", "intel.com"),
            ("Qualcomm", "qualcomm.com"),
            ("Broadcom", "broadcom.com"),
            ("Arm", "arm.com"),
            ("Advanced Micro Devices, Inc.", "amd.com"),  # a duplicate of AMD: dropped
            ("NVIDIA", "nvidia.com"),  # the company itself: dropped
            ("Cerebras", "not a website"),  # a bad website: kept, without one
        ]
    ],
)


def discovering(app: FastAPI, found: DiscoveryIn = FOUND) -> FakeLLM:
    llm = FakeLLM({DiscoveryIn: [found] * 5})
    pages = [SearchHit(title="NVIDIA", url="https://www.nvidia.com/en-us/", content="NVIDIA designs GPUs.")]
    app.state.ai_services = fake_services(llm, FakeSearch(site_pages=pages))
    return llm


async def test_finds_the_competitors_to_choose_from_with_the_plans_limit(app: FastAPI) -> None:
    llm = discovering(app)
    async with client(app) as c:
        await as_jane(app, c)  # Starter: up to 2
        got = (await c.post("/api/competitors/discover", json={"website": "https://www.NVIDIA.com/"})).json()
        assert got["website"] == "nvidia.com" and got["company"] == "NVIDIA Corporation"
        assert [x["name"] for x in got["candidates"]] == ["AMD", "Intel", "Qualcomm", "Broadcom", "Arm", "Cerebras"]
        assert got["candidates"][-1]["website"] is None and got["candidates"][0]["why"] == "AMD sells chips too."
        assert got["max"] == 2 and got["suggested"] == ["AMD", "Intel"] and got["existing"] is None
        await BillingStore(app.state.access).set_plan("google:1001", plan="pro", source="admin", status="active")
        pro = (await c.post("/api/competitors/discover", json={"website": "nvidia.com"})).json()
        assert pro["max"] == 4 and pro["suggested"] == ["AMD", "Intel", "Qualcomm", "Broadcom"]
        await BillingStore(app.state.access).set_plan("google:1001", plan="enterprise", source="admin", status="active")
        big = (await c.post("/api/competitors/discover", json={"website": "nvidia.com"})).json()
        assert big["max"] == 8 and len(big["suggested"]) == 4  # 4 ticked; up to 8 may be chosen
    assert len([call for call in llm.calls if call[0] is DiscoveryIn]) == 1  # found once, then cached


async def test_suggests_the_rivals_of_the_report_the_site_serves(app: FastAPI) -> None:
    discovering(app)
    await app.state.store.save_report(sample_report("NVIDIA"), input_slug="nvidia-com")
    async with client(app) as c:
        await as_jane(app, c)
        await BillingStore(app.state.access).set_plan("google:1001", plan="pro", source="admin", status="active")
        got = (await c.post("/api/competitors/discover", json={"website": "nvidia.com"})).json()
    rivals = [x.name for x in sample_report("NVIDIA").companies if not x.is_target]
    assert got["existing"] == "nvidia" and got["suggested"] == rivals[:4]
    assert [x["name"] for x in got["candidates"]][: len(rivals)] == rivals  # first, then the rest found


async def test_refuses_what_isnt_a_company_website(app: FastAPI) -> None:
    discovering(app, FOUND.model_copy(update={"is_valid_company": False, "reason": "That's a news site."}))
    async with client(app) as c:
        await as_jane(app, c)
        assert (await c.post("/api/competitors/discover", json={"website": "not a website"})).status_code == 422
        refused = await c.post("/api/competitors/discover", json={"website": "nvidia.com"})
        assert refused.status_code == 422 and refused.json()["detail"] == "That's a news site."


async def test_keeping_the_suggestion_makes_the_companys_usual_report(app: FastAPI) -> None:
    queue: FakeQueue = app.state.queue
    discovering(app)
    async with client(app) as c:
        await as_jane(app, c)
        await BillingStore(app.state.access).set_plan("google:1001", plan="pro", source="admin", status="active")
        await c.post("/api/competitors/discover", json={"website": "nvidia.com"})
        kept = await c.post(
            "/api/reports",
            json={"website": "nvidia.com", "competitors": ["Broadcom", "amd", "Intel (intel.com)", "Qualcomm"]},
        )
        assert kept.status_code == 202
        assert queue.jobs[-1][2] == "site:nvidia.com" and queue.usual[-1] is True  # the usual report's address
        assert queue.competitors[-1] == [
            "AMD (amd.com)",
            "Intel (intel.com)",
            "Qualcomm (qualcomm.com)",
            "Broadcom (broadcom.com)",
        ]
        changed = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": ["AMD", "Arm"]})
        assert changed.status_code == 202
        assert (
            queue.jobs[-1][2] == 'site:nvidia.com--vs--["amd","arm"]' and queue.usual[-1] is False
        )  # a comparison of its own


async def test_on_starter_keeping_the_two_suggested_still_researches_four(app: FastAPI) -> None:
    queue: FakeQueue = app.state.queue
    discovering(app)
    async with client(app) as c:
        await as_jane(app, c)
        await c.post("/api/competitors/discover", json={"website": "nvidia.com"})
        await c.post("/api/reports", json={"website": "nvidia.com", "competitors": ["AMD", "Intel"]})
    assert queue.usual[-1] is True and len(queue.competitors[-1] or []) == 4  # the shared report compares 4


async def test_keeping_the_current_reports_rivals_opens_it_for_one_report(app: FastAPI) -> None:
    """No new run: the current report, which becomes hers for one report; then it's free."""
    queue: FakeQueue = app.state.queue
    discovering(app)
    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"), input_slug="nvidia-com")
    rivals = [x.name for x in sample_report("NVIDIA").companies if not x.is_target]
    billing = BillingStore(app.state.access)
    async with client(app) as c:
        await as_jane(app, c)
        await billing.set_plan("google:1001", plan="pro", source="admin", status="active")
        choices = (await c.post("/api/competitors/discover", json={"website": "nvidia.com"})).json()
        assert choices["existing"] == "nvidia" and choices["owned"] is False
        opened = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": rivals[:4]})
        assert opened.json() == {"status": "ready", "slug": "nvidia"} and queue.jobs == []
        assert await billing.used("google:1001") == 100  # a report's credits
        assert (await c.post("/api/competitors/discover", json={"website": "nvidia.com"})).json()["owned"] is True
        await c.post("/api/reports", json={"website": "nvidia.com", "competitors": rivals[:4]})
    assert await billing.used("google:1001") == 100 and queue.jobs == []


async def test_the_usual_report_keeps_its_slug_with_the_suggested_rivals() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1])]})
    report = await run_analysis(
        "nvidia",
        make_settings(pipeline="v2"),
        fake_services(llm),
        website="nvidia.com",
        competitors=["Qualcomm"],
        usual=True,
    )
    assert report.slug == report_slug(report.company) and report.chosen_competitors is None


async def test_a_search_outage_answers_503_so_the_page_lets_the_ai_choose(app: FastAPI) -> None:
    from app.pipeline.errors import ServiceFailure

    class Down(FakeSearch):
        async def site(self, domain: str, topic: str | None = None) -> list[SearchHit]:
            raise ServiceFailure("Tavily", "quota", "Tavily HTTP 432: over the plan limit", status=432)

    app.state.ai_services = fake_services(FakeLLM({}), Down())
    async with client(app) as c:
        await as_jane(app, c)
        down = await c.post("/api/competitors/discover", json={"website": "nvidia.com"})
    assert down.status_code == 503 and "search service" in down.json()["detail"]


async def test_team_and_enterprise_start_more_reports_an_hour(app: FastAPI) -> None:
    """3 new reports an hour from one client on Pro (REPORTS_PER_IP_PER_HOUR), 10 on Team and Enterprise."""
    billing = BillingStore(app.state.access)
    assert app.state.settings.reports_per_ip_per_hour == 3 and app.state.settings.team_reports_per_hour == 10
    for plan, allowed in (("pro", 3), ("team", 10), ("enterprise", 10)):
        await app.state.store.redis.flushall()
        await billing.set_plan("google:1001", plan=plan, source="admin", status="active")
        async with client(app) as c:
            await as_jane(app, c)
            statuses = [
                (await c.post("/api/reports", json={"website": f"company{n}.com"})).status_code
                for n in range(allowed + 1)
            ]
        assert statuses == [202] * allowed + [429], plan


def test_site_and_rival_boundaries_survive_request_normalization() -> None:
    assert ReportRequest(website="foo.bar.com").input_slug != ReportRequest(website="foo-bar.com").input_slug
    assert (
        ReportRequest(website="a.com", competitors=["Bank", "Of America"]).input_slug
        != ReportRequest(website="a.com", competitors=["Bank of America"]).input_slug
    )
    assert report_slug("東京")


async def test_discovery_offers_the_admin_what_submission_accepts(app: FastAPI) -> None:
    """The admin's new runs go on the admin's own account's plan (tests/test_billing.py): the
    chooser offers that plan's number of rivals, so whatever is ticked can be submitted."""
    discovering(app)
    async with client(app) as c:
        await as_admin(app, c)
        got = (await c.post("/api/competitors/discover", json={"website": "nvidia.com"})).json()
        assert got["max"] == 2  # the admin account's Starter plan, as submission enforces
        names = [x["name"] for x in got["candidates"]]
        assert (
            await c.post("/api/reports", json={"website": "nvidia.com", "competitors": names[:2]})
        ).status_code == 202
        refused = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": names[:3]})
        assert refused.status_code == 422
