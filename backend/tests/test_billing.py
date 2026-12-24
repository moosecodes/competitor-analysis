"""Plans and monthly limits (app/billing.py), Stripe (app/stripe_billing.py), deleting an
account (app/account_delete.py), watches (app/watches.py) and backups (app/backup.py)."""

import gzip
import hashlib
import hmac
import json
import sqlite3
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import fakeredis
import httpx
import pytest
from fastapi import FastAPI

from app.access import KEY, AccessStore, EmailAccount
from app.api import create_app
from app.archive import ReportArchive
from app.backup import back_up, export_redis, restore_redis
from app.billing import BillingStore
from app.mailer import Attachment
from app.schemas import slugify
from app.store import Store
from app.stripe_billing import StripeClient, verify_signature
from app.watches import change_message, email_changes, run_due_watches
from app.worker import generate_report
from tests.fakes import FakeLLM, fake_services, make_settings, sample_report
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_api import FakeQueue

WEBHOOK_SECRET = "whsec_test_placeholder"
STRIPE = {
    "stripe_secret_key": "sk_test_placeholder",
    "stripe_webhook_secret": WEBHOOK_SECRET,
}


class FakeStripe:
    """Stripe's API, as far as we call it: records the requests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict[str, list[str]]]] = []
        self.subscription_status = "active"
        self.down = False
        self.no_prices = False  # no price has Pro's lookup keys

    def __call__(self, request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode()) if request.content else {}
        self.calls.append((request.method, request.url.path, form))
        if self.down:
            return httpx.Response(503, json={"error": {"message": "down"}})
        if request.method == "GET" and request.url.path.startswith("/v1/subscriptions/"):
            return httpx.Response(
                200,
                json={
                    "id": request.url.path.rsplit("/", 1)[-1],
                    "customer": "cus_jane",
                    "status": self.subscription_status,
                },
            )
        if request.url.path == "/v1/prices":  # by lookup key: Pro's current prices
            ids = {
                "compete_pro_monthly": "price_pro_month",
                "compete_pro_annual": "price_pro_year",
                "compete_team_monthly": "price_team_month",
                "compete_executive_monthly": "price_executive_month",
                "compete_executive_annual": "price_executive_year",
                "compete_team_annual": "price_team_year",
            }
            key = request.url.params.get("lookup_keys[]", "")
            found = [{"id": ids[key], "lookup_key": key}] if key in ids and not self.no_prices else []
            return httpx.Response(200, json={"data": found})
        if request.url.path == "/v1/checkout/sessions":
            return httpx.Response(200, json={"url": "https://checkout.stripe.com/c/pay/cs_test"})
        if request.url.path == "/v1/billing_portal/sessions":
            return httpx.Response(200, json={"url": "https://billing.stripe.com/p/session/test"})
        return httpx.Response(200, json={"id": request.url.path.rsplit("/", 1)[-1], "status": "canceled"})


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, to: str, subject: str, text: str, html: str, attachments: Sequence[Attachment] = ()) -> None:
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "attachments": list(attachments)})


class FakeArq:
    def __init__(self) -> None:
        self.jobs: list[tuple[Any, ...]] = []

    async def enqueue_job(self, name: str, *args: Any, **kwargs: Any) -> None:
        self.jobs.append((name, *args))


@pytest.fixture
def stripe_api() -> FakeStripe:
    return FakeStripe()


@pytest.fixture
async def app(stripe_api: FakeStripe, tmp_path: Path) -> AsyncIterator[FastAPI]:
    settings = make_settings(
        **ACCOUNTS,  # with public_url="https://compete.example"
        starter_credits_total=200,
        reports_per_ip_per_hour=100,
        reports_per_day=100,
        archive_path=str(tmp_path / "archive.sqlite3"),
        **STRIPE,
    )
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    http = httpx.AsyncClient(transport=httpx.MockTransport(stripe_api))
    application = create_app(settings=settings, store=store, queue=FakeQueue(), stripe=StripeClient(settings, http))
    async with application.router.lifespan_context(application):
        yield application
    await http.aclose()


def access_of(app: FastAPI) -> AccessStore:
    return app.state.access  # type: ignore[no-any-return]


@asynccontextmanager
async def person(app: FastAPI, sub: str = "jane", ip: str = "192.0.2.10") -> AsyncIterator[httpx.AsyncClient]:
    """Signed in as a Google account (google:<sub>)."""
    async with client(app, ip=ip) as c:
        me = await access_of(app).save_person(sub, f"{sub}@acme.example", sub.title())
        c.cookies.set("compete_visitor", await access_of(app).identity_cookie(me))
        yield c


def signed(event: dict[str, Any], secret: str = WEBHOOK_SECRET, at: int | None = None) -> tuple[bytes, dict[str, str]]:
    body = json.dumps(event).encode()
    t = at or int(time.time())
    sig = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return body, {"stripe-signature": f"t={t},v1={sig}", "content-type": "application/json"}


async def post_event(app: FastAPI, event: dict[str, Any], **kw: Any) -> httpx.Response:
    body, headers = signed(event, **kw)
    async with client(app) as stripe:  # no access code: Stripe calls it
        return await stripe.post("/api/billing/webhook", content=body, headers=headers)


def subscription_event(
    kind: str, status: str, created: int, *, account: str = "google:jane", sub: str = "sub_1", event: str = ""
) -> dict[str, Any]:
    return {
        "id": event or f"evt_{kind}_{status}_{created}",
        "type": kind,
        "created": created,
        "data": {
            "object": {
                "id": sub,
                "customer": "cus_jane",
                "status": status,
                "metadata": {"account": account},
                "items": {
                    "data": [
                        {
                            "price": {"id": "price_pro_month", "lookup_key": "compete_pro_monthly"},
                            "current_period_end": created + 2_592_000,
                        }
                    ]
                },
            }
        },
    }


# ------------------------------------------------------------------ report limits


async def test_starter_accounts_get_their_free_reports_then_a_clear_no(app: FastAPI) -> None:
    await app.state.store.save_report(sample_report("NVIDIA"))
    async with person(app) as jane:
        for company in ("stripe.com", "spotify.com"):
            assert (await jane.post("/api/reports", json={"website": company})).status_code == 202
        refused = await jane.post("/api/reports", json={"website": "adyen.com"})
        assert refused.status_code == 402
        assert refused.json()["plan"] == "starter" and "Upgrade to Pro" in refused.json()["detail"]
        # A report someone already made costs one too (it's then hers): none left, so no.
        cached = await jane.post("/api/reports", json={"website": "nvidia.com"})
        assert cached.status_code == 402 and "Upgrade to Pro" in cached.json()["detail"]
        account = (await jane.get("/api/account")).json()
        assert (account["plan"]["plan"], account["usage"]["used"], account["usage"]["limit"]) == ("starter", 200, 200)
        assert account["usage"]["period"] == "total"
        assert account["api"] is False and account["billing_enabled"] is True


async def test_adding_a_report_already_made_uses_one_once(app: FastAPI) -> None:
    """Asking for a cached report makes it yours, for one report from the allowance; asking
    again, or for a featured sample, costs nothing."""
    store = app.state.store
    await store.save_report(sample_report("NVIDIA"))
    await store.save_report(sample_report("AMD"), featured=True)
    async with person(app) as jane:
        used = lambda: jane.get("/api/account")  # noqa: E731
        assert (await jane.get("/api/reports/nvidia")).status_code == 404  # not hers yet
        assert (await jane.post("/api/reports", json={"website": "nvidia.com"})).json() == {
            "status": "ready",
            "slug": "nvidia",
        }
        assert (await used()).json()["usage"]["used"] == 100  # a report's credits
        assert (await jane.get("/api/reports/nvidia")).status_code == 200  # now it is
        for _ in range(4):  # hers already: free
            assert (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["status"] == "ready"
        assert (await jane.post("/api/reports", json={"website": "amd.com"})).json()["status"] == "ready"  # a sample
        assert (await used()).json()["usage"]["used"] == 100


async def test_starters_free_reports_are_for_life_not_a_month(app: FastAPI) -> None:
    redis = access_of(app).redis
    async with person(app) as jane:
        for company in ("stripe.com", "spotify.com"):
            assert (await jane.post("/api/reports", json={"website": company})).status_code == 202
        # Counted for good: no monthly key, and the count never expires, so a new month doesn't reset it.
        assert await redis.get(f"{KEY}usage:google:jane:total") == "200"  # two reports' credits
        assert await redis.ttl(f"{KEY}usage:google:jane:total") == -1
        assert await redis.keys(f"{KEY}usage:google:jane:20*") == []

        # Upgrading: Pro's monthly allowance, counted separately.
        billing = BillingStore(access_of(app))
        await billing.set_plan("google:jane", plan="pro", source="admin", status="active")
        assert (await jane.post("/api/reports", json={"website": "adyen.com"})).status_code == 202
        account = (await jane.get("/api/account")).json()
        assert (account["usage"]["used"], account["usage"]["limit"], account["usage"]["period"]) == (100, 3000, "month")

        # Back on Starter: the free reports are still used up.
        await billing.set_plan("google:jane", plan="starter", source=None, status=None)
        assert (await jane.post("/api/reports", json={"website": "klarna.com"})).status_code == 402


async def test_a_failed_run_gives_the_report_back(app: FastAPI) -> None:
    store: Store = app.state.store
    async with person(app) as jane:
        job_id = (await jane.post("/api/reports", json={"website": "stripe.com"})).json()["job_id"]
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 100

    class Broken(FakeLLM):
        async def structured(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("boom")

    ctx = {"store": store, "settings": store.settings, "services": fake_services(Broken({}))}
    await generate_report(ctx, job_id, "Stripe", "stripe")
    async with person(app) as jane:
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 0


async def test_joining_a_running_report_costs_what_opening_it_finished_would(app: FastAPI) -> None:
    """Joining a run already going and opening the finished report are charged alike: a
    report's credits, once; refunded if the run fails; free for one you can open already."""
    store: Store = app.state.store
    async with person(app, "sam", "192.0.2.20") as sam:  # starts it
        job_id = (await sam.post("/api/reports", json={"website": "stripe.com"})).json()["job_id"]
    async with person(app) as jane:
        joined = (await jane.post("/api/reports", json={"website": "stripe.com"})).json()
        assert joined["status"] == "queued" and joined["job_id"] == job_id  # the same run
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 100  # like a finished one
        again = await jane.post("/api/reports", json={"website": "stripe.com"})
        assert again.json()["job_id"] == job_id
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 100  # asking again: once

    class Broken(FakeLLM):
        async def structured(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("boom")

    ctx = {"store": store, "settings": store.settings, "services": fake_services(Broken({}))}
    await generate_report(ctx, job_id, "Stripe", "site:stripe.com")
    async with person(app) as jane:
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 0  # the run failed: refunded

    # Joining a refresh of a report you have already: free, as opening it would be.
    old = sample_report("NVIDIA", generated_at=datetime(2026, 1, 1, tzinfo=UTC))  # old enough to refresh
    await store.save_report(old, "site:nvidia.com")
    await access_of(app).grant("google:jane", "nvidia")
    await store.claim_job("NVIDIA", "site:nvidia.com", "google:sam")
    async with person(app) as jane:
        assert (await jane.post("/api/reports", json={"website": "nvidia.com", "refresh": True})).status_code == 202
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 0


async def test_the_admin_has_their_own_accounts_plan(app: FastAPI) -> None:
    async with client(app, ip="192.0.2.10") as admin:
        await as_admin(app, admin)
        for i in range(2):
            assert (await admin.post("/api/reports", json={"website": f"admin{i}.com"})).status_code == 202
        refused = await admin.post("/api/reports", json={"website": "onemore.com"})
        assert refused.status_code == 402 and refused.json()["plan"] == "starter"


async def test_the_admin_can_give_an_account_a_plan(app: FastAPI) -> None:
    async with client(app) as admin:
        await as_admin(app, admin)
        assert (await admin.put("/api/admin/accounts/google:jane/plan", json={"plan": "team"})).status_code == 204
        assert (await admin.put("/api/admin/accounts/guest/plan", json={"plan": "pro"})).status_code == 422
        assert (await admin.put("/api/admin/accounts/admin/plan", json={"plan": "pro"})).status_code == 422
    async with person(app) as jane:
        account = (await jane.get("/api/account")).json()
        assert (account["plan"]["plan"], account["usage"]["limit"], account["api"]) == ("team", 15000, True)
        assert (await jane.put("/api/admin/accounts/google:jane/plan", json={"plan": "enterprise"})).status_code == 403
    async with client(app) as admin:
        await as_admin(app, admin)
        await admin.put("/api/admin/accounts/google:jane/plan", json={"plan": "starter"})
    async with person(app) as jane:
        assert (await jane.get("/api/account")).json()["plan"]["plan"] == "starter"


async def test_the_admins_plan_wins_over_stripes_and_survives_its_events(app: FastAPI) -> None:
    now = int(time.time())
    await post_event(app, subscription_event("customer.subscription.created", "active", now))
    async with person(app) as jane:
        assert (await jane.get("/api/account")).json()["plan"]["source"] == "stripe"
    async with client(app) as admin:
        await as_admin(app, admin)
        assert (await admin.put("/api/admin/accounts/google:jane/plan", json={"plan": "enterprise"})).status_code == 204
    # A renewal from Stripe doesn't undo it.
    await post_event(app, subscription_event("customer.subscription.updated", "active", now + 10))
    async with person(app) as jane:
        plan = (await jane.get("/api/account")).json()["plan"]
        # Still billed by Stripe, so it can still be managed (and is cancelled if the account is deleted).
        assert (plan["plan"], plan["source"], plan["subscribed"]) == ("enterprise", "admin", True)
    async with client(app) as admin:
        await as_admin(app, admin)
        await admin.put("/api/admin/accounts/google:jane/plan", json={"plan": "starter"})
    async with person(app) as jane:  # back to what Stripe says
        plan = (await jane.get("/api/account")).json()["plan"]
        assert (plan["plan"], plan["source"]) == ("pro", "stripe")


async def test_api_keys_need_pro(app: FastAPI) -> None:
    async with client(app) as admin:
        await as_admin(app, admin)
        secret = (await admin.post("/api/admin/keys", json={"name": "k", "account": "google:jane"})).json()["secret"]
    async with client(app) as script:
        refused = await script.get("/api/v1/reports", headers={"Authorization": f"Bearer {secret}"})
        assert refused.status_code == 403 and "Pro" in refused.json()["detail"]
    await BillingStore(access_of(app)).set_plan("google:jane", plan="pro", source="admin", status="active")
    async with client(app) as script:
        assert (await script.get("/api/v1/reports", headers={"Authorization": f"Bearer {secret}"})).status_code == 200


# ------------------------------------------------------------------ Stripe


@pytest.mark.parametrize(
    ("change", "valid"),
    [("none", True), ("secret", False), ("body", False), ("old", False), ("missing", False)],
)
def test_webhook_signatures(change: str, valid: bool) -> None:
    body, headers = signed(
        {"id": "evt"},
        secret="other" if change == "secret" else WEBHOOK_SECRET,
        at=int(time.time()) - 3600 if change == "old" else None,
    )
    header = "" if change == "missing" else headers["stripe-signature"]
    assert verify_signature(body + (b" " if change == "body" else b""), header, WEBHOOK_SECRET) is valid


async def test_checkout_opens_stripe_with_the_right_price(app: FastAPI, stripe_api: FakeStripe) -> None:
    async with person(app) as jane:
        response = await jane.post("/api/billing/checkout", json={"billing": "annual"})
        assert response.json() == {"url": "https://checkout.stripe.com/c/pay/cs_test"}
    method, path, form = stripe_api.calls[-1]
    assert (method, path) == ("POST", "/v1/checkout/sessions")
    assert form["line_items[0][price]"] == ["price_pro_year"]  # by its lookup key, never from the browser
    looked_up = [c for c in stripe_api.calls if c[1] == "/v1/prices"]
    assert len(looked_up) == 1
    assert form["client_reference_id"] == ["google:jane"]
    assert form["subscription_data[metadata][account]"] == ["google:jane"]
    assert form["customer_email"] == ["jane@acme.example"]
    assert form["success_url"] == ["https://compete.example/account?checkout=success"]


async def test_team_checkout_uses_teams_price_and_says_so(app: FastAPI, stripe_api: FakeStripe) -> None:
    async with person(app) as jane:
        response = await jane.post("/api/billing/checkout", json={"plan": "team", "billing": "annual"})
        assert response.status_code == 200
        assert (await jane.post("/api/billing/checkout", json={"plan": "enterprise"})).status_code == 422  # by hand
    _, _, form = [c for c in stripe_api.calls if c[1] == "/v1/checkout/sessions"][-1]
    assert form["line_items[0][price]"] == ["price_team_year"]  # Team's price, by its lookup key
    assert form["metadata[plan]"] == ["team"]
    assert form["cancel_url"] == ["https://compete.example/pricing?plan=team&billing=annual"]


async def test_a_completed_team_checkout_makes_a_team_and_its_price_keeps_it(app: FastAPI) -> None:
    event = {
        "id": "evt_team_checkout",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "mode": "subscription",
                "client_reference_id": "google:jane",
                "customer": "cus_jane",
                "subscription": "sub_1",
                "metadata": {"account": "google:jane", "plan": "team"},
            }
        },
    }
    assert (await post_event(app, event)).json()["result"] == "subscribed google:jane to team"
    async with person(app) as jane:
        account = (await jane.get("/api/account")).json()
        assert (account["plan"]["plan"], account["usage"]["limit"]) == ("team", 15000)
    # the subscription's own events follow its price: Team's keeps Team
    later = subscription_event("customer.subscription.updated", "active", int(time.time()))
    later["data"]["object"]["items"]["data"][0]["price"] = {
        "id": "price_team_month",
        "lookup_key": "compete_team_monthly",
    }
    await post_event(app, later)
    assert (await BillingStore(access_of(app)).state("google:jane")).plan == "team"


async def test_prices_are_found_by_lookup_key_and_remembered(app: FastAPI, stripe_api: FakeStripe) -> None:
    async with person(app) as jane:
        for _ in range(2):
            await jane.post("/api/billing/checkout", json={"billing": "monthly"})
    assert sum(path == "/v1/prices" for _, path, _ in stripe_api.calls) == 1  # cached
    assert [f["line_items[0][price]"] for _, p, f in stripe_api.calls if p == "/v1/checkout/sessions"] == [
        ["price_pro_month"],
        ["price_pro_month"],
    ]


async def test_no_price_with_the_lookup_key_is_a_clear_failure(app: FastAPI, stripe_api: FakeStripe) -> None:
    stripe_api.no_prices = True
    async with person(app) as jane:
        response = await jane.post("/api/billing/checkout", json={"billing": "annual"})
    assert response.status_code == 502 and "Couldn't open checkout" in response.json()["detail"]
    assert not any(path == "/v1/checkout/sessions" for _, path, _ in stripe_api.calls)


def test_pro_is_a_price_with_one_of_pros_lookup_keys() -> None:
    from app.stripe_billing import _plan_of

    def subscription(lookup_key: str | None) -> dict[str, Any]:
        return {"items": {"data": [{"price": {"id": "price_x", "lookup_key": lookup_key}}]}}

    settings = make_settings(**STRIPE)
    assert _plan_of(subscription("compete_pro_monthly"), settings) == "pro"
    assert _plan_of(subscription("compete_pro_annual"), settings) == "pro"
    assert _plan_of(subscription(None), settings) == "starter"  # an old price, its key moved to the new one
    assert _plan_of(subscription("something_else"), settings) == "starter"
    assert _plan_of(subscription("compete_team_monthly"), settings) == "team"
    assert _plan_of(subscription("compete_team_annual"), settings) == "team"
    assert _plan_of(subscription("compete_executive_monthly"), settings) == "executive"
    assert _plan_of(subscription("compete_executive_annual"), settings) == "executive"
    assert settings.billing_enabled  # the two secrets are all it needs


async def test_executive_is_by_request_until_its_stripe_prices_are_switched_on(
    app: FastAPI, stripe_api: FakeStripe
) -> None:
    async with person(app) as jane:
        refused = await jane.post("/api/billing/checkout", json={"plan": "executive"})
        assert refused.status_code == 409 and "by request" in refused.json()["detail"]
        assert (await jane.get("/api/account")).json()["executive_checkout"] is False
        app.state.settings.stripe_executive = True
        assert (await jane.get("/api/account")).json()["executive_checkout"] is True
        # With Executive enabled the checkout uses its own price and confirmation URL.
        tried = await jane.post("/api/billing/checkout", json={"plan": "executive", "billing": "monthly"})
        assert tried.status_code == 200
    form = stripe_api.calls[-1][2]
    assert form["line_items[0][price]"] == ["price_executive_month"]
    assert form["success_url"] == ["https://compete.example/account?checkout=success&plan=executive"]


async def test_only_your_own_account_can_subscribe(app: FastAPI) -> None:
    async with client(app) as anyone:
        assert (await anyone.post("/api/billing/checkout", json={})).status_code == 401
    await BillingStore(access_of(app)).set_plan("google:jane", plan="pro", source="admin", status="active")
    async with person(app) as jane:
        assert (await jane.post("/api/billing/checkout", json={})).status_code == 409  # already paid


async def test_a_completed_checkout_makes_you_pro(app: FastAPI, stripe_api: FakeStripe) -> None:
    event = {
        "id": "evt_checkout",
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "mode": "subscription",
                "client_reference_id": "google:jane",
                "customer": "cus_jane",
                "subscription": "sub_1",
            }
        },
    }
    assert (await post_event(app, event)).status_code == 200
    async with person(app) as jane:
        account = (await jane.get("/api/account")).json()
        assert (account["plan"]["plan"], account["api"], account["usage"]["limit"]) == ("pro", True, 3000)
        portal = await jane.post("/api/billing/portal")
        assert portal.json() == {"url": "https://billing.stripe.com/p/session/test"}
    assert stripe_api.calls[-1][2]["customer"] == ["cus_jane"]


async def test_the_subscription_status_decides_the_plan(app: FastAPI) -> None:
    billing = BillingStore(access_of(app))
    now = int(time.time())
    await post_event(app, subscription_event("customer.subscription.updated", "active", now - 30))
    assert (await billing.state("google:jane")).plan == "pro"
    await post_event(app, subscription_event("customer.subscription.updated", "past_due", now - 20))
    assert (await billing.state("google:jane")).plan == "pro"  # Stripe is retrying the card
    await post_event(app, subscription_event("customer.subscription.deleted", "canceled", now - 10))
    state = await billing.state("google:jane")
    assert (state.plan, state.status) == ("starter", "canceled")
    # An older event arriving late changes nothing.
    await post_event(app, subscription_event("customer.subscription.updated", "active", now - 25, event="evt_late"))
    assert (await billing.state("google:jane")).plan == "starter"


async def test_webhooks_are_verified_and_handled_once(app: FastAPI) -> None:
    event = subscription_event("customer.subscription.updated", "active", int(time.time()))
    forged = await post_event(app, event, secret="whsec_attacker")
    assert forged.status_code == 400
    assert (await BillingStore(access_of(app)).state("google:jane")).plan == "starter"
    assert (await post_event(app, event)).json()["result"] == "active google:jane"
    assert (await post_event(app, event)).json()["result"] == "already handled"
    stranger = subscription_event("customer.subscription.updated", "active", int(time.time()), account="", event="e2")
    stranger["data"]["object"]["customer"] = "cus_unknown"
    assert (await post_event(app, stranger)).json()["result"] == "ignored: unknown customer"


async def test_billing_is_off_without_stripe_settings() -> None:
    settings = make_settings(**ACCOUNTS)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        await as_jane(application, c)
        assert (await c.post("/api/billing/checkout", json={})).status_code == 404
        assert (await c.get("/api/account")).json()["billing_enabled"] is False


# ------------------------------------------------------------------ deleting an account


async def test_deleting_an_account_removes_it_and_its_traces(app: FastAPI, stripe_api: FakeStripe) -> None:
    access, billing = access_of(app), BillingStore(access_of(app))
    now = datetime.now(UTC)
    account = EmailAccount(
        id="e1", email="sam@acme.example", name="Sam", password_hash="x", verified=True, first_seen=now, last_seen=now
    )
    await access.redis.hset(f"{KEY}email_people", "e1", account.model_dump_json())
    await access.redis.hset(f"{KEY}email_index", hashlib.sha256(b"sam@acme.example").hexdigest(), "e1")
    await access.grant("email:e1", "nvidia")
    await access.add_versions("email:e1", {1: 1.0})
    await billing.link_customer("email:e1", "cus_sam")
    await billing.set_plan("email:e1", plan="pro", source="stripe", status="active", subscription="sub_sam")
    await access.redis.lpush(f"{KEY}log", json.dumps({"event": "email", "email": "sam@acme.example", "person": "Sam"}))
    await access.redis.lpush(f"{KEY}log", json.dumps({"event": "visit", "email": "other@acme.example", "person": "O"}))
    await access.redis.lpush(f"{KEY}plan_requests", json.dumps({"email": "sam@acme.example", "account": "email:e1"}))

    async with client(app) as sam:
        me = await access.identity_from_cookie(await access.identity_cookie(await _identity(access, "e1"), 1))
        assert me is not None
        sam.cookies.set("compete_visitor", await access.identity_cookie(me, 1))
        assert (await sam.request("DELETE", "/api/account", json={"confirm": "yes"})).status_code == 400
        deleted = await sam.request("DELETE", "/api/account", json={"confirm": "Delete my account"})
        assert deleted.status_code == 204
        assert (await sam.get("/api/access")).json()["identity"] is None
    assert ("DELETE", "/v1/subscriptions/sub_sam") in [(m, p) for m, p, _ in stripe_api.calls]
    assert await access.redis.hget(f"{KEY}email_people", "e1") is None
    assert await access.library("email:e1") == [] and await access.versions_of("email:e1") == set()
    assert await access.redis.exists(f"{KEY}billing:email:e1", f"{KEY}stripe_customer:cus_sam") == 0
    log = [json.loads(x) for x in await access.redis.lrange(f"{KEY}log", 0, -1)]
    assert "sam@acme.example" not in json.dumps(log)  # scrubbed everywhere
    assert next(e for e in log if e["event"] == "email")["person"] == "Deleted account"
    assert next(e for e in log if e.get("person") == "O")["email"] == "other@acme.example"  # others untouched
    assert await access.redis.lrange(f"{KEY}plan_requests", 0, -1) == []


async def _identity(access: AccessStore, account_id: str) -> Any:
    from app.access import Identity

    found = await access.email_account(account_id)
    assert found
    return Identity("email", name=found.name, email=found.email, sub=found.id)


async def test_nothing_is_deleted_if_the_subscription_cant_be_cancelled(app: FastAPI, stripe_api: FakeStripe) -> None:
    billing = BillingStore(access_of(app))
    await billing.set_plan("google:jane", plan="pro", source="stripe", status="active", subscription="sub_j")
    stripe_api.down = True
    async with person(app) as jane:
        response = await jane.request("DELETE", "/api/account", json={"confirm": "delete my account"})
        assert response.status_code == 502 and "nothing was deleted" in response.json()["detail"]
    assert (await billing.state("google:jane")).plan == "pro"
    assert await access_of(app).redis.hget(f"{KEY}people", "jane") is not None


# ------------------------------------------------------------------ watches


async def own_reports(app: FastAPI, account: str, *companies: str) -> None:
    """Reports in the cache that `account` asked for (so it may open them)."""
    for company in companies:
        await app.state.store.save_report(sample_report(company))
        await access_of(app).grant(account, slugify(company))


async def test_watching_is_a_pro_feature(app: FastAPI) -> None:
    await own_reports(app, "google:jane", "NVIDIA", "C0", "C1", "C2", "C3", "One more")
    async with person(app) as jane:
        assert (await jane.put("/api/watches/nvidia", json={"company": "NVIDIA"})).status_code == 403
    await BillingStore(access_of(app)).set_plan("google:jane", plan="pro", source="admin", status="active")
    async with person(app) as jane:
        watch = (await jane.put("/api/watches/nvidia", json={"company": "NVIDIA"})).json()
        assert watch["slug"] == "nvidia"
        assert [w["company"] for w in (await jane.get("/api/watches")).json()] == ["NVIDIA"]
        for i in range(4):
            await jane.put(f"/api/watches/c{i}", json={"company": f"C{i}"})
        assert (await jane.put("/api/watches/one-more", json={"company": "One more"})).status_code == 409
        assert (await jane.delete("/api/watches/nvidia")).status_code == 204
        assert (await jane.delete("/api/watches/nvidia")).status_code == 404


async def test_due_watches_start_runs_and_lapsed_plans_drop_them(app: FastAPI) -> None:
    store: Store = app.state.store
    billing = BillingStore(access_of(app))
    await billing.set_plan("google:jane", plan="pro", source="admin", status="active")
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        await jane.put("/api/watches/nvidia", json={"company": "NVIDIA", "website": "https://www.nvidia.com/"})
    await store.redis.zadd(f"{KEY}watches:due", {"google:jane|nvidia": time.time() - 1})  # due now
    arq = FakeArq()
    ctx = {"store": store, "settings": store.settings, "queue": arq}
    assert await run_due_watches(ctx) == 1
    (name, job_id, company, slug, website, competitors) = arq.jobs[0]
    assert (name, company, slug, website, competitors) == (
        "generate_report",
        "NVIDIA",
        "site:nvidia.com",
        "nvidia.com",
        None,
    )  # what a search claims
    job = await store.get_job(job_id) or {}
    assert (job["owner"], job["watch"], job["charged"]) == ("google:jane", "1", datetime.now(UTC).strftime("%Y-%m"))
    next_due = await store.redis.zscore(f"{KEY}watches:due", "google:jane|nvidia")
    assert next_due and next_due <= time.time() + 86400  # started: due again in a day unless the run reports back
    assert await run_due_watches(ctx) == 0  # not due again yet

    await billing.set_plan("google:jane", plan="starter", source=None, status=None)
    await store.redis.zadd(f"{KEY}watches:due", {"google:jane|nvidia": time.time() - 1})
    assert await run_due_watches(ctx) == 0
    assert await store.redis.zscore(f"{KEY}watches:due", "google:jane|nvidia") is None  # dropped


def test_the_changes_email_says_what_moved_and_escapes_everything() -> None:
    old = {
        "generated_at": "2026-10-01T09:00:00",
        "average": 6.5,
        "headline": "Old <b>news</b>",
        "scores": {"Pricing power": 5, "Market position": 7},
        "rivals": [{"name": "AMD"}, {"name": "Intel"}],
    }
    new = {
        "generated_at": "2026-11-01T09:00:00",
        "average": 7.0,
        "headline": "New news",
        "scores": {"Pricing power": 6, "Market position": 7},
        "rivals": [{"name": "AMD"}, {"name": "Broadcom"}],
    }
    subject, text, html = change_message("NVIDIA\r\nBcc: x", old, new, "Jane", "https://compete.example/r/nvidia")
    assert "\n" not in subject and subject.startswith("What changed: NVIDIA")
    assert "Overall score: 6.5 on 2026-10-01 → 7.0 now." in text
    assert "Pricing power 5 → 6" in text and "Market position" not in text.split("Then:")[0]
    assert "Newly compared with: Broadcom." in text and "No longer compared with: Intel." in text
    assert "<b>news</b>" not in html and "&lt;b&gt;news&lt;/b&gt;" in html


def test_a_rival_named_differently_is_not_a_change() -> None:
    def email(old_rivals: list[str], new_rivals: list[str]) -> str:
        def version(day: int, names: list[str]) -> dict[str, object]:
            rivals = [{"name": n} for n in names]
            return {"generated_at": f"2026-11-{day:02}", "average": 7, "headline": "h", "rivals": rivals}

        return change_message("NVIDIA", version(1, old_rivals), version(20, new_rivals), "Jane", None)[1]

    # As the model wrote them a month apart (seen in a real NVIDIA watch).
    text = email(
        ["Advanced Micro Devices, Inc.", "Intel Corporation"], ["Advanced Micro Devices, Inc. (AMD)", "Intel Corp."]
    )
    assert "compared with" not in text
    assert "compared with" not in email(["AMD"], ["Advanced Micro Devices, Inc. (AMD)"])
    assert "compared with" not in email(["Alphabet Inc. (Google)"], ["Google"])
    assert "compared with" not in email(["Procter & Gamble Co."], ["Procter and Gamble"])
    # Different companies still count.
    text = email(["Advanced Micro Devices, Inc."], ["Broadcom Inc.", "Advanced Micro Devices"])
    assert "Newly compared with: Broadcom Inc." in text and "No longer compared with" not in text
    assert "No longer compared with: Intel." in email(["Intel", "Arm Holdings plc"], ["Arm"])


async def test_a_watch_emails_what_changed_with_the_pdf(app: FastAPI, tmp_path: Path) -> None:
    store: Store = app.state.store
    access = access_of(app)
    await access.save_person("jane", "jane@acme.example", "Jane")
    archive = ReportArchive(store.settings.archive_path or "")
    versions = {}
    for day in (1, 20):
        report = sample_report("NVIDIA", generated_at=datetime(2026, 11, day, tzinfo=UTC))
        await archive.add(report)
        versions[day] = await archive.version_id(report)
        await access.add_versions("google:jane", {versions[day]: report.generated_at.timestamp()})
    mailer = FakeMailer()
    ctx = {
        "store": store,
        "settings": store.settings.model_copy(update={"resend_api_key": "re_x", "email_from": "a@b.c"}),
        "mailer": mailer,
    }
    assert await email_changes(ctx, "google:jane", versions[20])
    (sent,) = mailer.sent
    assert sent["to"] == "jane@acme.example" and sent["subject"] == "What changed: NVIDIA"
    assert sent["attachments"][0].content.startswith(b"%PDF-")


# ------------------------------------------------------------------ backups


async def test_backups_keep_only_what_lasts_and_restore_exactly() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.hset(f"{KEY}people", "jane", '{"email": "jane@acme.example"}')
    await redis.zadd(f"{KEY}account:google:jane:library", {"nvidia": 1.5})
    await redis.sadd("compete:reports:featured", "nvidia")
    await redis.rpush(f"{KEY}log", "a", "b")
    await redis.set("compete:report:v1:stripe", "{}", ex=3600)  # the cache: not backed up
    data = await export_redis(redis)
    assert "compete:report:v1:stripe" not in data["keys"] and len(data["keys"]) == 4

    fresh = fakeredis.FakeAsyncRedis(decode_responses=True)
    assert await restore_redis(fresh, json.loads(json.dumps(data))) == 4
    assert await fresh.hget(f"{KEY}people", "jane") == '{"email": "jane@acme.example"}'
    assert await fresh.zscore(f"{KEY}account:google:jane:library", "nvidia") == 1.5
    assert await fresh.lrange(f"{KEY}log", 0, -1) == ["a", "b"]


async def test_the_nightly_backup_uploads_both_files_and_prunes_old_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.backup as backup

    settings = make_settings(
        archive_path=str(tmp_path / "a.sqlite3"),
        backup_s3_endpoint="https://nyc3.digitaloceanspaces.com",
        backup_s3_region="nyc3",
        backup_s3_bucket="compete-backups",
        backup_s3_key_id="key",
        backup_s3_secret="secret",
    )
    await ReportArchive(settings.archive_path or "").add(sample_report("NVIDIA"))
    from app.visitors import VisitorStore

    await VisitorStore(settings.visitors_db or "").seen("203.0.113.7", "/", "Chrome", "")
    from app.signals.store import SignalStore

    await SignalStore(settings.signals_db or "").company("nvidia")  # creates the file and its tables
    uploaded: dict[str, bytes] = {}
    deleted: list[str] = []

    class FakeS3:
        def put_object(self, Bucket: str, Key: str, Body: Any, **extra: Any) -> None:
            assert Bucket == "compete-backups"
            assert extra == {}  # no ACL: a key limited to the bucket can't set one
            uploaded[Key] = Body if isinstance(Body, bytes) else Body.read()

        def get_paginator(self, _name: str) -> Any:
            class Pages:
                def paginate(self, **_: Any) -> list[dict[str, Any]]:
                    old = "backups/2026-01-01/redis.json.gz"
                    return [{"Contents": [{"Key": k} for k in [*uploaded, old]]}]

            return Pages()

        def delete_objects(self, Bucket: str, Delete: dict[str, Any]) -> None:
            deleted.extend(o["Key"] for o in Delete["Objects"])

    monkeypatch.setattr(backup, "_client", lambda _settings: FakeS3())
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.hset(f"{KEY}people", "jane", "{}")
    now = datetime(2026, 11, 29, tzinfo=UTC)
    written = await back_up(settings, redis, now)
    run = written[0].rsplit("/", 1)[0]
    assert run.startswith("backups/2026-11-29/000000-")  # a folder of its own: a retry never mixes in
    assert written == [
        f"{run}/archive.sqlite3.gz",
        f"{run}/signals.sqlite3.gz",
        f"{run}/visitors.sqlite3.gz",
        f"{run}/redis.json.gz",
        f"{run}/manifest.json",  # last
    ]
    for name in ("signals", "visitors"):
        copy = gzip.decompress(uploaded[f"{run}/{name}.sqlite3.gz"])
        assert copy.startswith(b"SQLite format 3")
    # each copied as it is: the signals file gets none of the archive's tables
    signals_copy = tmp_path / "signals-copy.sqlite3"
    signals_copy.write_bytes(gzip.decompress(uploaded[f"{run}/signals.sqlite3.gz"]))
    with sqlite3.connect(signals_copy) as db:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    assert "companies" in tables and "reports" not in tables
    assert gzip.decompress(uploaded[f"{run}/archive.sqlite3.gz"]).startswith(b"SQLite format 3")
    exported = json.loads(gzip.decompress(uploaded[f"{run}/redis.json.gz"]))
    assert exported["format"] == 1 and exported["keys"][f"{KEY}people"]["type"] == "hash"
    manifest = json.loads(uploaded[f"{run}/manifest.json"])
    import hashlib

    assert [f["key"] for f in manifest["files"]] == written[:-1]
    for f in manifest["files"]:
        assert f["sha256"] == hashlib.sha256(uploaded[f["key"]]).hexdigest() and f["bytes"] == len(uploaded[f["key"]])
    assert deleted == ["backups/2026-01-01/redis.json.gz"]  # older than 30 days
    assert now - timedelta(days=30) > datetime(2026, 1, 1, tzinfo=UTC)

    # A configured database that isn't there: the run raises, writes no manifest, prunes nothing.
    Path(settings.visitors_db or "").unlink()
    uploaded.clear()
    deleted.clear()
    with pytest.raises(backup.BackupIncomplete, match="visitors"):
        await back_up(settings, redis, now)
    assert uploaded and not any(k.endswith("manifest.json") for k in uploaded) and deleted == []


async def test_failed_pruning_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.backup as backup

    settings = make_settings(
        backup_s3_endpoint="https://nyc3.digitaloceanspaces.com",
        backup_s3_region="nyc3",
        backup_s3_bucket="compete-backups",
        backup_s3_key_id="key",
        backup_s3_secret="secret",
    )

    class FakeS3:
        def put_object(self, **_: Any) -> None:
            pass

        def get_paginator(self, _name: str) -> Any:
            class Pages:
                def paginate(self, **_: Any) -> list[dict[str, Any]]:
                    return [{"Contents": [{"Key": "backups/2026-01-01/redis.json.gz"}]}]

            return Pages()

        def delete_objects(self, **_: Any) -> dict[str, Any]:
            return {"Errors": [{"Key": "backups/2026-01-01/redis.json.gz", "Code": "AccessDenied"}]}

    monkeypatch.setattr(backup, "_client", lambda _settings: FakeS3())
    with pytest.raises(backup.BackupIncomplete, match="AccessDenied"):
        await back_up(settings, fakeredis.FakeAsyncRedis(decode_responses=True), datetime(2026, 11, 29, tzinfo=UTC))


async def test_a_restore_validates_the_whole_file_before_writing() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    await redis.set(f"{KEY}first", "kept")
    await redis.set(f"{KEY}second", "kept")
    bad = {
        "format": 1,
        "keys": {
            f"{KEY}first": {"type": "string", "value": "changed"},  # valid, but listed before the bad one
            f"{KEY}second": {"type": "stream", "value": []},
        },
    }
    with pytest.raises(ValueError, match="unknown type"):
        await restore_redis(redis, bad)
    assert await redis.get(f"{KEY}first") == "kept" and await redis.get(f"{KEY}second") == "kept"
    empty = {"format": 1, "keys": {f"{KEY}second": {"type": "hash", "value": {}}}}
    with pytest.raises(ValueError, match="empty hash"):
        await restore_redis(redis, empty)
    assert await redis.get(f"{KEY}second") == "kept"  # not deleted
    with pytest.raises(ValueError, match="format"):
        await restore_redis(redis, {"format": 2, "keys": {}})
    legacy = {f"{KEY}first": {"type": "string", "value": "old file"}}  # before the format wrapper
    assert await restore_redis(redis, legacy) == 1 and await redis.get(f"{KEY}first") == "old file"


async def test_usage_and_terms_counted_in_reports_become_credits_once(app: FastAPI) -> None:
    from app.billing import migrate_to_credits

    redis = access_of(app).redis
    await redis.set(f"{KEY}usage:google:jane:total", 2)  # Starter: two reports
    await redis.set(f"{KEY}usage:google:sam:2026-12", 7, ex=3600)
    await redis.hset(f"{KEY}billing:google:big", mapping={"terms_reports": "40", "plan": "enterprise"})
    await redis.hset(f"{KEY}billing:google:huge", mapping={"terms_reports": "unlimited"})
    assert await migrate_to_credits(redis) == 4
    assert await redis.get(f"{KEY}usage:google:jane:total") == "200"
    assert await redis.get(f"{KEY}usage:google:sam:2026-12") == "700"
    assert 0 < await redis.ttl(f"{KEY}usage:google:sam:2026-12") <= 3600  # still expires
    assert await redis.hget(f"{KEY}billing:google:big", "terms_credits") == "4000"
    assert await redis.hget(f"{KEY}billing:google:huge", "terms_credits") == "unlimited"
    assert await redis.hget(f"{KEY}billing:google:big", "terms_reports") is None
    assert await migrate_to_credits(redis) == 0  # never twice
    assert await redis.get(f"{KEY}usage:google:jane:total") == "200"


def test_the_quota_message_says_what_it_needs() -> None:
    from app.billing import limits_for, quota_message

    settings = make_settings()
    starter = quota_message("starter", limits_for("starter", settings))
    assert "needs 100 credits" in starter and "200 free credits" in starter and "Upgrade to Pro" in starter
    custom = make_settings(pro_credits_per_month=5000)
    assert "Pro for 5,000 credits" in quota_message("starter", limits_for("starter", custom), settings=custom)
    article = quota_message("pro", limits_for("pro", settings), 10)
    assert article.startswith("This article needs 10 credits") and "3,000" in article and "reset on the 1st" in article


@pytest.mark.parametrize("checkout_first", [True, False])
async def test_executive_checkout_event_order_and_stale_customer(app: FastAPI, checkout_first: bool) -> None:
    billing = BillingStore(access_of(app))
    checkout = {
        "id": "checkout",
        "created": 2,
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "mode": "subscription",
                "client_reference_id": "google:jane",
                "subscription": "sub_1",
                "customer": "cus_jane",
                "metadata": {"plan": "executive"},
                "payment_status": "paid",
            }
        },
    }
    sub = subscription_event("customer.subscription.created", "active", 1)
    sub["data"]["object"]["items"]["data"][0]["price"]["lookup_key"] = (
        app.state.settings.stripe_lookup_executive_monthly
    )
    for event in [checkout, sub] if checkout_first else [sub, checkout]:
        await post_event(app, event)
        assert (await billing.state("google:jane")).plan == "executive"
    await post_event(app, subscription_event("customer.subscription.deleted", "canceled", 10))
    await post_event(app, checkout | {"id": "late"})
    sub["data"]["object"]["customer"] = "cus_other"
    await post_event(app, sub | {"id": "old"})
    assert (await billing.state("google:jane")).plan == "starter"
    assert await billing.customer_of("google:jane") == "cus_jane"
    assert await billing.account_of_customer("cus_other") is None


async def test_monthly_balance_survives_backup_and_restore(app: FastAPI) -> None:
    billing = BillingStore(access_of(app))
    await billing.set_plan("google:jane", plan="pro", source="admin", status="active")
    ok, period, _ = await billing.charge("google:jane")
    assert ok and period != "total"
    key = f"{KEY}usage:google:jane:{period}"
    redis = billing.redis
    assert await redis.ttl(key) == -1
    await redis.expire(key, 3600)
    data = await export_redis(redis)
    await redis.delete(key)
    await restore_redis(redis, data)
    assert await billing.used("google:jane") == 100
    assert 0 < await redis.ttl(key) <= 3600


async def test_first_read_and_first_grant_atomic(app: FastAPI) -> None:
    import asyncio

    billing = BillingStore(access_of(app))
    for params in ({"report": "acme"}, {"article": "acme:1"}):
        results = await asyncio.gather(*(billing.charge("google:jane", 10, **params) for _ in range(6)))
        assert sum(bool(period) for _, period, _ in results) == 1
    assert await billing.used("google:jane", "total") == 20


async def test_rejected_enqueue_releases_and_refunds(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from app.reports import ReportRequest

    body = {"website": "nvidia.com"}
    monkeypatch.setattr(app.state.queue, "enqueue", AsyncMock(side_effect=RuntimeError("down")))
    async with person(app) as jane:
        response = await jane.post("/api/reports", json=body)
        assert response.status_code == 503
    assert await BillingStore(access_of(app)).used("google:jane", "total") == 0
    assert await app.state.store.redis.get("compete:inflight:" + ReportRequest(**body).input_slug) is None


async def test_unpaid_subscription_cannot_be_activated_by_checkout(app: FastAPI, stripe_api: FakeStripe) -> None:
    stripe_api.subscription_status = "incomplete"
    event = {
        "id": "pending",
        "created": 3,
        "type": "checkout.session.completed",
        "data": {
            "object": {
                "mode": "subscription",
                "client_reference_id": "google:jane",
                "subscription": "sub_1",
                "customer": "cus_jane",
                "metadata": {"plan": "team"},
                "payment_status": "paid",
            }
        },
    }
    await post_event(app, event)
    assert (await BillingStore(access_of(app)).state("google:jane")).plan == "starter"


async def test_deletion_retry_cleans_signals_and_schedules(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.account_delete import resume_deletions
    from app.signals.store import SignalStore
    from app.watches import DUE

    settings = app.state.settings
    settings.signals_path = str(tmp_path / "data" / "signals.sqlite3")
    signals = SignalStore(settings.signals_db)
    account = "google:jane"
    redis = access_of(app).redis
    await signals.add_company("other", "Other", "other.com", [])
    await signals.subscribe(account, "other")
    await redis.set(f"compete:brief:{account}:latest", "body")
    await redis.set(f"{KEY}questions:{account}:2026-11", 4)
    await redis.zadd(DUE, {f"{account}|other": 1})
    from unittest.mock import AsyncMock

    async with person(app) as jane:
        with monkeypatch.context() as m:
            m.setattr(SignalStore, "forget_account", AsyncMock(side_effect=OSError("disk offline")))
            with pytest.raises(OSError):
                await jane.request("DELETE", "/api/account", json={"confirm": "delete my account"})
        assert await access_of(app).address_of(account)
        assert (await jane.get("/api/account")).status_code == 409
    await resume_deletions({"settings": settings, "redis": redis})
    assert not await signals.tracked_by([account])
    assert await access_of(app).address_of(account) is None
    assert not await redis.exists(f"compete:brief:{account}:latest", f"{KEY}questions:{account}:2026-11")
    assert not await redis.zcard(DUE)


async def test_interrupted_credit_migration_resumes_per_key(app: FastAPI) -> None:
    from app.billing import migrate_to_credits

    redis = access_of(app).redis
    first = f"{KEY}usage:google:jane:total"
    second = f"{KEY}usage:google:sam:total"
    await redis.set(first, "200")
    await redis.sadd(f"{KEY}credits:migrated:keys", first)
    await redis.set(second, "3")
    assert await migrate_to_credits(redis) == 1
    assert await redis.mget(first, second) == ["200", "300"]
    assert await migrate_to_credits(redis) == 0
