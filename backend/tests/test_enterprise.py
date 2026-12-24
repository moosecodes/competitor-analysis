"""Enterprise and custom terms: limits set per account by the admin, up to 8 chosen rivals,
team admins, and a team's usage report."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import fakeredis
import pytest
from fastapi import FastAPI

from app.access import AccessStore
from app.api import create_app
from app.billing import BillingStore
from app.pipeline.graph import run_analysis
from app.pipeline.state import ResearchPlan
from app.schemas import ReportDraft
from app.store import Store
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, valid_plan
from tests.test_access import ACCOUNTS, as_admin, client
from tests.test_api import FakeQueue
from tests.test_billing import person


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    settings = make_settings(**ACCOUNTS, reports_per_ip_per_hour=100, reports_per_day=100)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


def access_of(app: FastAPI) -> AccessStore:
    return app.state.access  # type: ignore[no-any-return]


async def plan(app: FastAPI, account: str, name: str) -> None:
    await BillingStore(access_of(app)).set_plan(account, plan=name, source="admin", status="active")


async def team_of(app: FastAPI, owner_plan: str, *subs: str) -> None:
    """google:owner's team, on `owner_plan`, with each sub joined."""
    await plan(app, "google:owner", owner_plan)
    async with person(app, "owner") as owner:
        await owner.post("/api/team", json={"name": "Acme"})
        for sub in subs:
            await owner.post("/api/team/invites", json={"email": f"{sub}@acme.example"})
    for sub in subs:
        async with person(app, sub) as member:
            assert (await member.post("/api/team/accept")).status_code == 200


# ------------------------------------------------------------------ custom terms
async def test_the_admin_sets_custom_terms_and_the_team_gets_them(app: FastAPI) -> None:
    await team_of(app, "team", "sam")
    async with client(app) as admin:
        await as_admin(app, admin)
        terms = {"credits": 200, "seats": 2, "watches": 1, "rivals": 3}
        saved = await admin.put("/api/admin/accounts/google:owner/terms", json=terms)
        assert saved.status_code == 200 and saved.json() == terms
        assert (await admin.put("/api/admin/accounts/google:owner/terms", json={"rivals": 9})).status_code == 422
    async with person(app, "sam") as sam:  # a member: the owner's terms
        me = (await sam.get("/api/account")).json()
        assert (me["usage"]["limit"], me["watches"], me["rivals"]) == (200, 1, 3)
    async with person(app, "owner") as owner:
        full = await owner.post("/api/team/invites", json={"email": "pat@acme.example"})
        assert full.status_code == 409 and "allows 2 people" in full.json()["detail"]
        assert (await owner.get("/api/team")).json()["team"]["seats"] == 2
        assert (await owner.put("/api/admin/accounts/google:owner/terms", json={})).status_code == 403  # admin only

    async with client(app) as admin:
        await as_admin(app, admin)
        await admin.put("/api/admin/accounts/google:owner/terms", json={"credits": "unlimited"})
    async with person(app, "owner") as owner:
        me = (await owner.get("/api/account")).json()
        assert (me["usage"]["limit"], me["watches"], me["rivals"]) == (None, 25, 4)  # the rest back to Team's


# ------------------------------------------------------------------ more rivals
async def test_how_many_competitors_each_plan_may_choose(app: FastAPI) -> None:
    rivals = [f"Rival {i}" for i in range(1, 9)]
    async with person(app, "jane") as jane:
        assert (await jane.get("/api/account")).json()["rivals"] == 2  # Starter
    await plan(app, "google:jane", "pro")
    async with person(app, "jane") as jane:
        refused = await jane.post("/api/reports", json={"website": "a.com", "competitors": rivals[:5]})
        assert refused.status_code == 422 and "at most 4" in refused.json()["detail"]
    await plan(app, "google:jane", "enterprise")
    async with person(app, "jane") as jane:
        assert (await jane.get("/api/account")).json()["rivals"] == 8
        assert (await jane.post("/api/reports", json={"website": "b.com", "competitors": rivals})).status_code == 202
        too_many = await jane.post("/api/reports", json={"website": "c.com", "competitors": [*rivals, "Ninth"]})
        assert too_many.status_code == 422  # 8 is the most any report compares


async def test_a_report_on_more_rivals_researches_each_of_them() -> None:
    chosen = [f"Rival {i}" for i in range(1, 7)]
    llm = FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1, 2])]})
    report = await run_analysis(
        "nvidia", make_settings(pipeline="v2"), fake_services(llm), website="nvidia.com", competitors=chosen
    )
    assert sorted({company for company, _ in llm.turns}) == sorted(["NVIDIA", *chosen])  # 7 researchers, not 5
    assert report.chosen_competitors == chosen


# ------------------------------------------------------------------ team admins
async def test_enterprise_owners_make_admins_who_manage_people(app: FastAPI) -> None:
    await team_of(app, "enterprise", "sam", "pat", "lee")
    async with person(app, "owner") as owner:
        made = await owner.put("/api/team/members/google:sam/role", json={"role": "admin"})
        assert made.status_code == 200
        assert [m["admin"] for m in made.json()["team"]["members"]] == [False, False, False, True]  # lee, pat, sam
        await owner.put("/api/team/members/google:lee/role", json={"role": "admin"})
    async with person(app, "sam") as sam:
        view = (await sam.get("/api/team")).json()["team"]
        assert view["can_manage"] and view["role"] == "member"
        assert (await sam.post("/api/team/invites", json={"email": "kim@acme.example"})).status_code == 201
        assert (await sam.delete("/api/team/members/google:pat")).status_code == 204  # a member
        assert (await sam.delete("/api/team/members/google:lee")).status_code == 403  # another admin
        assert (await sam.delete("/api/team/members/google:owner")).status_code == 404
        assert (await sam.put("/api/team/members/google:lee/role", json={"role": "member"})).status_code == 404


async def test_admins_are_an_enterprise_feature(app: FastAPI) -> None:
    await team_of(app, "team", "sam")
    async with person(app, "owner") as owner:
        refused = await owner.put("/api/team/members/google:sam/role", json={"role": "admin"})
        assert refused.status_code == 403 and "Enterprise" in refused.json()["detail"]
        assert (await owner.get("/api/team")).json()["team"]["admins_allowed"] is False


# ------------------------------------------------------------------ usage
async def test_the_usage_report_by_person_and_as_csv(app: FastAPI) -> None:
    store: Store = app.state.store
    await team_of(app, "team", "sam")
    risky = sample_report("=Evil Corp")  # a name a spreadsheet would run as a formula
    for report in (sample_report("NVIDIA"), sample_report("Stripe"), risky):
        await store.save_report(report)
    now = datetime.now(UTC)
    access = access_of(app)
    await access.add_report("google:owner", "nvidia", now)
    await access.add_report("google:sam", "stripe", now)
    await access.add_report("google:sam", risky.slug, now)
    await access.add_report("google:sam", "old", datetime(2020, 1, 1, tzinfo=UTC))  # another month

    async with person(app, "owner") as owner:
        usage = (await owner.get("/api/team/usage")).json()
        assert [(p["email"], p["reports"]) for p in usage["people"]] == [
            ("sam@acme.example", 2),
            ("owner@acme.example", 1),
        ]
        assert usage["limit"] == 15000
        exported = await owner.get("/api/team/usage.csv")
        assert exported.headers["content-type"].startswith("text/csv")
        rows = exported.text.strip().splitlines()
        assert rows[0] == "date (UTC),name,email,company,report"
        assert len(rows) == 4 and any("'=Evil Corp" in row for row in rows)
        assert (await owner.get("/api/team/usage?month=2020-01")).json()["people"][0]["reports"] == 1
        assert (await owner.get("/api/team/usage?month=January")).status_code == 422
    async with person(app, "sam") as sam:  # a member who isn't an admin
        assert (await sam.get("/api/team/usage")).status_code == 404


async def test_usage_counts_each_run_once_and_keeps_its_month(app: FastAPI) -> None:
    from app.worker import _deliver

    store: Store = app.state.store
    await team_of(app, "team", "sam")
    may = datetime(2026, 5, 20, tzinfo=UTC)
    report = sample_report("NVIDIA", generated_at=may)
    await store.save_report(report)
    for _ in range(2):  # delivered twice (a recovered job): one run
        assert await _deliver(store, "google:sam", True, report, 7, "")
    refreshed = sample_report("NVIDIA", generated_at=datetime(2026, 6, 3, tzinfo=UTC))
    assert await _deliver(store, "google:sam", True, refreshed, 8, "")  # next month's refresh
    access = access_of(app)
    await access.redis.srem("compete:access:team:google:owner:members", "google:sam")  # sam leaves
    async with person(app, "owner") as owner:
        may_usage = (await owner.get("/api/team/usage?month=2026-05")).json()
        june_usage = (await owner.get("/api/team/usage?month=2026-06")).json()
    sam_of = lambda usage: next(p["reports"] for p in usage["people"] if p["account"] == "google:sam")  # noqa: E731
    assert sam_of(may_usage) == 1  # the May run stays May's, counted once, after sam left
    assert sam_of(june_usage) == 1
