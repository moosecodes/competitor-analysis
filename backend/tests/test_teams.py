"""Teams (app/teams.py): the Team and Enterprise plans for several people, sharing one plan,
one allowance and one library of reports."""

from collections.abc import AsyncIterator
from dataclasses import replace
from typing import Any

import fakeredis
import pytest
from fastapi import FastAPI

from app import billing
from app.access import AccessStore
from app.api import create_app
from app.billing import BillingStore
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_access import ACCOUNTS
from tests.test_api import FakeQueue
from tests.test_billing import FakeMailer, person

EMAIL = {"resend_api_key": "re_test_placeholder", "email_from": "Compete <hi@compete.example>"}


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    settings = make_settings(
        **ACCOUNTS, **EMAIL, team_credits_per_month=300, team_seats=3, reports_per_ip_per_hour=100, reports_per_day=100
    )
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=store.settings, store=store, queue=FakeQueue(), mailer=FakeMailer())
    async with application.router.lifespan_context(application):
        yield application


def access_of(app: FastAPI) -> AccessStore:
    return app.state.access  # type: ignore[no-any-return]


async def team_plan(app: FastAPI, account: str = "google:owner", plan: str = "team") -> None:
    await BillingStore(access_of(app)).set_plan(account, plan=plan, source="admin", status="active")


async def make_team(app: FastAPI, *invitees: str) -> None:
    """google:owner's team ("Acme"), with each invitee (a sub: <sub>@acme.example) joined."""
    await team_plan(app)
    async with person(app, "owner") as owner:
        assert (await owner.post("/api/team", json={"name": "Acme"})).status_code == 201
        for sub in invitees:
            assert (await owner.post("/api/team/invites", json={"email": f"{sub}@acme.example"})).status_code == 201
    for sub in invitees:
        async with person(app, sub) as member:
            assert (await member.post("/api/team/accept")).status_code == 200


async def test_only_team_and_enterprise_plans_make_teams(app: FastAPI) -> None:
    async with person(app, "owner") as owner:
        assert (await owner.post("/api/team", json={"name": "Acme"})).status_code == 403  # Starter
        assert (await owner.get("/api/team")).json()["can_create"] is False
    await team_plan(app, plan="pro")
    async with person(app, "owner") as owner:
        assert (await owner.post("/api/team", json={"name": "Acme"})).status_code == 403
    await team_plan(app, plan="enterprise")
    async with person(app, "owner") as owner:
        assert (await owner.get("/api/team")).json()["can_create"] is True
        made = (await owner.post("/api/team", json={"name": "  Acme   Inc "})).json()["team"]
        assert (made["name"], made["role"], made["active"], made["seats"]) == ("Acme Inc", "owner", True, 100)
        assert [m["email"] for m in made["members"]] == ["owner@acme.example"]


async def test_inviting_and_joining(app: FastAPI) -> None:
    await team_plan(app)
    async with person(app, "owner") as owner:
        await owner.post("/api/team", json={"name": "Acme"})
        sent = await owner.post("/api/team/invites", json={"email": "Sam@Acme.example"})
        assert sent.json()["team"]["invites"] == ["sam@acme.example"]
        assert (await owner.post("/api/team/invites", json={"email": "owner@acme.example"})).status_code == 409
    mail = app.state.mailer.sent[-1]
    assert mail["to"] == "sam@acme.example" and "invited you to join Acme" in mail["text"]

    async with person(app, "pat") as pat:  # not the address invited
        assert (await pat.get("/api/team")).json()["invitation"] is None
        assert (await pat.post("/api/team/accept")).status_code == 404
    async with person(app, "sam") as sam:
        assert (await sam.get("/api/team")).json()["invitation"] == {"team": "Acme", "owner_name": "Owner"}
        joined = (await sam.post("/api/team/accept")).json()["team"]
        assert joined["role"] == "member" and joined["invites"] == []
        assert [m["email"] for m in joined["members"]] == ["owner@acme.example", "sam@acme.example"]
        plan = (await sam.get("/api/account")).json()
        assert (plan["plan"]["plan"], plan["plan"]["source"], plan["api"], plan["watches"]) == (
            "team",
            "team",
            True,
            25,
        )


async def test_members_share_their_reports(app: FastAPI) -> None:
    store: Store = app.state.store
    for company in ("NVIDIA", "Stripe", "Globex"):
        await store.save_report(sample_report(company))
    await access_of(app).grant("google:owner", "nvidia")
    await access_of(app).grant("google:sam", "stripe")
    await access_of(app).grant("google:pat", "globex")  # not on the team
    await make_team(app, "sam")

    async with person(app, "sam") as sam:
        assert (await sam.get("/api/reports/nvidia")).status_code == 200  # the owner's
        assert (await sam.get("/api/reports/globex")).status_code == 404
        recent = {r["slug"] for r in (await sam.get("/api/reports")).json()["recent"]}
        assert recent == {"nvidia", "stripe"}
    async with person(app, "owner") as owner:
        assert (await owner.get("/api/reports/stripe")).status_code == 200  # the member's
        # A team member's report is whole: they're on the team's plan, not Starter.
        assert (await owner.get("/api/reports/stripe")).json()["locked"] is None


async def test_one_allowance_for_the_whole_team(app: FastAPI) -> None:
    await make_team(app, "sam")  # 3 reports a month for the team
    async with person(app, "owner") as owner:
        for site in ("a.com", "b.com"):
            assert (await owner.post("/api/reports", json={"website": site})).status_code == 202
    async with person(app, "sam") as sam:
        assert (await sam.post("/api/reports", json={"website": "c.com"})).status_code == 202
        refused = await sam.post("/api/reports", json={"website": "d.com"})
        assert refused.status_code == 402 and refused.json()["plan"] == "team"
        usage = (await sam.get("/api/account")).json()["usage"]
        assert (usage["used"], usage["limit"]) == (300, 300)  # three reports' credits


async def test_seats_include_the_owner_and_invitations(app: FastAPI) -> None:
    await make_team(app, "sam")  # 3 seats: owner, sam, and one more
    async with person(app, "owner") as owner:
        assert (await owner.post("/api/team/invites", json={"email": "pat@acme.example"})).status_code == 201
        full = await owner.post("/api/team/invites", json={"email": "lee@acme.example"})
        assert full.status_code == 409 and "allows 3 people" in full.json()["detail"]
        assert (await owner.delete("/api/team/invites/pat@acme.example")).status_code == 204
        assert (await owner.post("/api/team/invites", json={"email": "lee@acme.example"})).status_code == 201


async def test_removing_and_leaving(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"))
    await access_of(app).grant("google:owner", "nvidia")
    await make_team(app, "sam", "pat")
    async with person(app, "sam") as sam:
        assert (await sam.delete("/api/team/members/google:pat")).status_code == 404  # only the owner
    async with person(app, "owner") as owner:
        assert (await owner.delete("/api/team/members/google:sam")).status_code == 204
    async with person(app, "sam") as sam:
        assert (await sam.get("/api/team")).json()["team"] is None
        assert (await sam.get("/api/account")).json()["plan"]["plan"] == "starter"
        assert (await sam.get("/api/reports/nvidia")).status_code == 404
    async with person(app, "pat") as pat:
        assert (await pat.post("/api/team/leave")).status_code == 204
        assert (await pat.post("/api/team/leave")).status_code == 404


async def test_a_lapsed_plan_shares_nothing(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"))
    await access_of(app).grant("google:owner", "nvidia")
    await make_team(app, "sam")
    await BillingStore(access_of(app)).set_plan("google:owner", plan="starter", source=None, status=None)
    async with person(app, "sam") as sam:
        assert (await sam.get("/api/account")).json()["plan"]["plan"] == "starter"
        assert (await sam.get("/api/reports/nvidia")).status_code == 404
        assert (await sam.get("/api/team")).json()["team"]["active"] is False
    async with person(app, "owner") as owner:
        assert (await owner.post("/api/team/invites", json={"email": "pat@acme.example"})).status_code == 403
    await team_plan(app)  # renewed: shared again
    async with person(app, "sam") as sam:
        assert (await sam.get("/api/reports/nvidia")).status_code == 200


async def test_an_owner_with_members_cant_join_another_team(app: FastAPI) -> None:
    await make_team(app, "sam")
    await team_plan(app, "google:other")
    async with person(app, "other") as other:
        await other.post("/api/team", json={"name": "Other"})
        await other.post("/api/team/invites", json={"email": "owner@acme.example"})
    async with person(app, "owner") as owner:
        refused = await owner.post("/api/team/accept")
        assert refused.status_code == 409 and "own a team with members" in refused.json()["detail"]


async def test_deleting_accounts(app: FastAPI) -> None:
    await make_team(app, "sam", "pat")
    async with person(app, "pat") as pat:
        assert (await pat.request("DELETE", "/api/account", json={"confirm": "delete my account"})).status_code == 204
    async with person(app, "owner") as owner:
        assert [m["email"] for m in (await owner.get("/api/team")).json()["team"]["members"]] == [
            "owner@acme.example",
            "sam@acme.example",
        ]
        assert (await owner.request("DELETE", "/api/account", json={"confirm": "delete my account"})).status_code == 204
    async with person(app, "sam") as sam:
        assert (await sam.get("/api/team")).json()["team"] is None
        assert (await sam.get("/api/account")).json()["plan"]["plan"] == "starter"


async def test_a_teams_watches_are_counted_together(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    store: Store = app.state.store
    await make_team(app, "sam")
    original = billing.limits_for

    def two_watches(plan: Any, settings: Any) -> billing.Limits:  # a team allows 25; 2 is easier to fill
        found = original(plan, settings)
        return replace(found, watches=2) if plan == "team" else found

    monkeypatch.setattr(billing, "limits_for", two_watches)
    for company in ("A", "B", "C"):
        await store.save_report(sample_report(company))
        await access_of(app).grant("google:owner", company.lower())
    async with person(app, "owner") as owner:
        assert (await owner.put("/api/watches/a")).status_code == 200
    async with person(app, "sam") as sam:
        assert (await sam.put("/api/watches/b")).status_code == 200
        full = await sam.put("/api/watches/c")
        assert full.status_code == 409 and "Your team is watching 2" in full.json()["detail"]


async def test_rejected_switch_and_stale_removal_preserve_membership(app: FastAPI) -> None:
    from app.teams import owner_of, remove_member

    await make_team(app, "pat")
    await team_plan(app, "google:other")
    async with person(app, "other") as other:
        assert (await other.post("/api/team", json={"name": "Other"})).status_code == 201
        assert (await other.post("/api/team/invites", json={"email": "pat@acme.example"})).status_code == 201
    await team_plan(app, "google:other", "pro")
    async with person(app, "pat") as pat:
        assert (await pat.post("/api/team/accept")).status_code == 409
    assert not await remove_member(access_of(app), "google:other", "google:pat")
    assert await owner_of(access_of(app), "google:pat") == "google:owner"


async def test_original_payer_refunded_once_after_member_leaves(app: FastAPI) -> None:
    import asyncio

    from app.teams import remove_member

    await make_team(app, "pat")
    store = app.state.store
    billing = BillingStore(access_of(app))
    job, _ = await store.claim_job("test", "test", "google:pat")
    await billing.charge("google:pat", job=store.job_key(job))
    assert await billing.used("google:owner") == 100
    await remove_member(access_of(app), "google:owner", "google:pat")
    await billing.charge("google:owner")
    finished = await asyncio.gather(*(store.finish_job(job, "failed", {"message": "failure"}) for _ in range(4)))
    assert sum(finished) == 1 and await billing.used("google:owner") == 100


async def test_two_teams_inviting_one_address_hold_one_place(app: FastAPI) -> None:
    await team_plan(app)
    await team_plan(app, "google:pat")
    async with person(app, "owner") as owner:
        await owner.post("/api/team", json={"name": "Acme"})
        await owner.post("/api/team/invites", json={"email": "sam@acme.example"})
    async with person(app, "pat") as pat:
        await pat.post("/api/team", json={"name": "Globex"})
        await pat.post("/api/team/invites", json={"email": "sam@acme.example"})  # the newer invitation
    redis = access_of(app).redis
    assert not await redis.hexists("compete:access:team:google:owner:invites", "sam@acme.example")  # place freed
    assert await redis.get("compete:access:team_invite:sam@acme.example") == "google:pat"
    async with person(app, "owner") as owner:
        team = (await owner.get("/api/team")).json()["team"]
        assert team["invites"] == []
        # cancelling isn't possible for an invitation that moved on, and never removes Globex's
        assert (await owner.delete("/api/team/invites/sam@acme.example")).status_code == 404
    assert await redis.get("compete:access:team_invite:sam@acme.example") == "google:pat"


async def test_two_invitations_for_the_last_seat_take_one(app: FastAPI) -> None:
    import asyncio

    await team_plan(app)  # 3 seats: the owner and two more
    async with person(app, "owner") as owner:
        await owner.post("/api/team", json={"name": "Acme"})
        await owner.post("/api/team/invites", json={"email": "sam@acme.example"})
        got = await asyncio.gather(
            owner.post("/api/team/invites", json={"email": "pat@acme.example"}),
            owner.post("/api/team/invites", json={"email": "kim@acme.example"}),
        )
        assert sorted(r.status_code for r in got) == [201, 409]
        assert len((await owner.get("/api/team")).json()["team"]["invites"]) == 2
