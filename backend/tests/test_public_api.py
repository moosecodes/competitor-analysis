"""The public API (/api/v1) and API keys."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import fakeredis
import httpx
import pytest
from fastapi import FastAPI

import app.apikeys as apikeys
from app.api import create_app
from app.billing import BillingStore
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_access import ACCOUNTS, as_admin, as_sam, client, fake_google, start_google
from tests.test_api import FakeQueue


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    """Google sign-in set up, as on the live site."""
    settings = make_settings(**ACCOUNTS)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


async def make_pro(app: FastAPI, account: str) -> None:
    """API access is part of Pro (app/billing.py)."""
    await BillingStore(app.state.access).set_plan(account, plan="pro", source="admin", status="active")


@asynccontextmanager
async def jane(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    """A visitor signed in with Google (sub 1001), on the Pro plan."""
    await make_pro(app, "google:1001")
    fake_google(monkeypatch)
    async with client(app, ip="192.0.2.50") as c:
        params = await start_google(c)
        await c.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        yield c


def bearer(secret: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret}"}


async def test_requests_without_a_valid_key_are_refused(app: FastAPI) -> None:
    async with client(app) as anon:
        missing = await anon.get("/api/v1/reports")
        assert missing.status_code == 401 and missing.headers["WWW-Authenticate"].startswith("Bearer")
        assert "Authorization: Bearer" in missing.json()["detail"]
        wrong = await anon.get("/api/v1/reports", headers=bearer("cmp_live_nope"))
        assert wrong.status_code == 401 and "isn't valid" in wrong.json()["detail"]


async def test_a_google_user_manages_their_own_keys(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    async with jane(app, monkeypatch) as c, client(app, ip="192.0.2.60") as sam:
        made = await c.post("/api/keys", json={"name": "  Dashboard  "})
        assert made.status_code == 201
        key = made.json()
        assert key["secret"].startswith("cmp_live_") and key["name"] == "Dashboard"
        assert key["account"] == "google:1001" and key["created_by"] == "self"

        listed = (await c.get("/api/keys")).json()
        assert [k["id"] for k in listed] == [key["id"]]
        assert "secret" not in listed[0] and listed[0]["hint"] == key["secret"][:13] + "…"

        # Keys are part of Pro: Sam, on the free plan, can't make one.
        await as_sam(app, sam)
        refused = await sam.post("/api/keys", json={"name": "x"})
        assert refused.status_code == 403 and "Pro plan" in refused.json()["detail"]

        # At most five; revoking one makes room, and the revoked key stops working.
        for i in range(4):
            assert (await c.post("/api/keys", json={"name": f"k{i}"})).status_code == 201
        assert (await c.post("/api/keys", json={"name": "six"})).status_code == 409
        assert (await c.get("/api/v1/reports", headers=bearer(key["secret"]))).status_code == 200
        assert (await c.delete(f"/api/keys/{key['id']}")).status_code == 204
        assert (await c.get("/api/v1/reports", headers=bearer(key["secret"]))).status_code == 401


async def test_a_key_sees_what_its_account_sees(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    store: Store = app.state.store
    access = app.state.access
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    await access.add_report("google:1001", "nvidia", sample_report().generated_at)
    await store.save_report(sample_report("Stripe"), "stripe")
    await store.save_report(sample_report("Spotify"), "spotify", featured=True)

    async with jane(app, monkeypatch) as c, client(app, ip="198.51.100.1") as api:
        secret = (await c.post("/api/keys", json={"name": "script"})).json()["secret"]
        auth = bearer(secret)

        assert [r["slug"] for r in (await api.get("/api/v1/reports", headers=auth)).json()["reports"]] == ["nvidia"]
        report = await api.get("/api/v1/reports/nvidia", headers=auth)
        assert report.status_code == 200 and report.json()["company"] == "NVIDIA"
        assert (await api.get("/api/v1/reports/spotify", headers=auth)).status_code == 200  # a public sample
        assert (await api.get("/api/v1/reports/stripe", headers=auth)).status_code == 404  # someone else's

        # Usage is counted on the key.
        key = (await c.get("/api/keys")).json()[0]
        assert key["requests"] == 4 and key["last_ip"] == "198.51.100.1"


async def test_starting_a_report_and_following_its_job(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    async with jane(app, monkeypatch) as c:
        auth = bearer((await c.post("/api/keys", json={"name": "script"})).json()["secret"])

        cached = await c.post("/api/v1/reports", json={"website": "nvidia.com"}, headers=auth)
        assert cached.status_code == 200
        assert cached.json() == {"status": "ready", "slug": "nvidia", "report_url": "/api/v1/reports/nvidia"}
        assert (await c.get("/api/v1/reports/nvidia", headers=auth)).status_code == 200  # now theirs

        queued = await c.post("/api/v1/reports", json={"website": "stripe.com"}, headers=auth)
        assert queued.status_code == 202
        job_id = queued.json()["job_id"]
        assert queued.json()["job_url"] == f"/api/v1/jobs/{job_id}"
        assert app.state.queue.jobs[-1] == (job_id, "stripe.com", "site:stripe.com", "stripe.com")

        job = (await c.get(f"/api/v1/jobs/{job_id}", headers=auth)).json()
        assert (job["status"], job["company"], job["error"]) == ("queued", "stripe.com", None)

        await store.finish_job(
            job_id,
            "failed",
            {
                "message": "Out of credits.",
                "kind": "service",
                "hint": "Top up.",
                "step": "research",
                "service": "Tavily",
            },
            error="Out of credits.",
        )
        failed = (await c.get(f"/api/v1/jobs/{job_id}", headers=auth)).json()
        assert failed["status"] == "failed"
        assert failed["error"] == {
            "message": "Out of credits.",
            "kind": "service",
            "hint": "Top up.",
            "detail": None,
            "step": "research",
            "service": "Tavily",
        }
        key = (await c.get("/api/keys")).json()[0]
        # 5 requests (2 POSTs, 1 report, 2 job reads), each counted once; 1 queued report
        assert key["reports_started"] == 1 and key["requests"] == 5

        # Concurrent requests are all counted: nothing overwritten from a stale copy.
        import asyncio

        await asyncio.gather(*(c.get("/api/v1/reports", headers=auth) for _ in range(10)))
        assert (await c.get("/api/keys")).json()[0]["requests"] == 15

    # Another account's key can't see the job.
    async with client(app, ip="192.0.2.99") as admin:
        await as_admin(app, admin)
        await make_pro(app, "google:2002")
        other = (await admin.post("/api/admin/keys", json={"name": "Sam's key", "account": "google:2002"})).json()
        assert (await admin.get(f"/api/v1/jobs/{job_id}", headers=bearer(other["secret"]))).status_code == 404


async def test_the_admin_issues_lists_and_revokes_any_key(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    async with client(app) as admin, jane(app, monkeypatch) as c:
        await as_admin(app, admin)
        for nobody in ("nobody", "admin", "guest"):  # only accounts: there's no admin or guest account now
            assert (await admin.post("/api/admin/keys", json={"name": "x", "account": nobody})).status_code == 422
        issued = (await admin.post("/api/admin/keys", json={"name": "For Jane", "account": "google:1001"})).json()
        assert issued["created_by"] == "admin"
        own = (await c.post("/api/keys", json={"name": "Jane's own"})).json()

        assert {k["id"] for k in (await admin.get("/api/admin/keys")).json()} == {issued["id"], own["id"]}
        assert {k["name"] for k in (await c.get("/api/keys")).json()} == {"For Jane", "Jane's own"}  # hers either way
        assert (await c.get("/api/admin/keys")).status_code == 403

        assert (await admin.delete(f"/api/admin/keys/{own['id']}")).status_code == 204
        assert (await c.get("/api/v1/reports", headers=bearer(own["secret"]))).status_code == 401


async def test_keys_are_rate_limited(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(apikeys, "REQUESTS_PER_MINUTE", 2)
    async with client(app) as admin:
        await as_admin(app, admin)
        await make_pro(app, "google:2002")
        auth = bearer(
            (await admin.post("/api/admin/keys", json={"name": "k", "account": "google:2002"})).json()["secret"]
        )
        assert [(await admin.get("/api/v1/reports", headers=auth)).status_code for _ in range(3)] == [200, 200, 429]


async def test_the_openapi_description_is_public(app: FastAPI) -> None:
    async with client(app) as anon:
        spec = (await anon.get("/api/v1/openapi.json")).json()
    assert spec["info"]["title"] == "Compete API"
    assert set(spec["paths"]) == {"/api/v1/reports", "/api/v1/reports/{slug}", "/api/v1/jobs/{job_id}"}
    assert "HTTPBearer" in spec["components"]["securitySchemes"]
    assert spec["servers"] == [{"url": "https://compete.example"}]
    # The quota refusal is part of the contract, with the fields it actually carries.
    quota = spec["paths"]["/api/v1/reports"]["post"]["responses"]["402"]
    schema = spec["components"]["schemas"][quota["content"]["application/json"]["schema"]["$ref"].split("/")[-1]]
    assert set(schema["properties"]) == {"detail", "plan"}


async def test_a_quota_refusal_matches_the_declared_402(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.schemas import QuotaExceeded

    async with jane(app, monkeypatch) as c:
        auth = bearer((await c.post("/api/keys", json={"name": "script"})).json()["secret"])
        from datetime import UTC, datetime

        month = f"compete:access:usage:google:1001:{datetime.now(UTC):%Y-%m}"
        await app.state.access.redis.set(month, 10_000_000)  # this month's credits used up
        refused = await c.post("/api/v1/reports", json={"website": "stripe.com"}, headers=auth)
    assert refused.status_code == 402
    assert QuotaExceeded.model_validate(refused.json()).plan == "pro"
