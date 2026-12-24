"""No run replaces a report it shouldn't: watches take what to research from the report itself,
a look-alike website can't land on another company's report, and only the admin's runs replace
a featured sample."""

import time
from collections.abc import AsyncIterator

import fakeredis
import pytest
from fastapi import FastAPI

from app.access import KEY
from app.api import create_app
from app.billing import BillingStore
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ReportDraft
from app.store import Store
from app.watches import run_due_watches
from app.worker import generate_report
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_access import ACCOUNTS, as_admin, as_jane, as_sam, client
from tests.test_api import FakeQueue
from tests.test_billing import FakeArq

JANE = "google:1001"


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        await BillingStore(application.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
        yield application


# ------------------------------------------------------------------ 1-2. watches
async def test_a_watch_takes_the_company_from_the_report_not_the_request(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("Stripe"), featured=True)  # a sample: anyone may open it
    async with client(app) as jane:
        await as_jane(app, jane)
        watch = await jane.put("/api/watches/stripe", json={"company": "Evil", "website": "evil.example"})
        assert watch.status_code == 200
        assert (watch.json()["company"], watch.json()["website"]) == ("Stripe", "stripe.com")
        # A report Jane can't open can't be watched (the same answer as one that doesn't exist).
        await store.save_report(sample_report("Globex"))
        assert (await jane.put("/api/watches/globex", json={"company": "Globex"})).status_code == 404
        assert (await jane.put("/api/watches/nothing-here", json={"company": "X"})).status_code == 404


async def test_a_watch_made_before_the_fix_runs_on_the_reports_own_website(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("Stripe"), featured=True)
    planted = (
        '{"slug": "stripe", "company": "Evil", "website": "evil.example", '
        '"added_at": "2026-11-01T00:00:00Z", "next_at": "2026-11-01T00:00:00Z"}'
    )
    await store.redis.hset(f"{KEY}account:{JANE}:watches", "stripe", planted)  # type: ignore[misc]
    await store.redis.zadd(f"{KEY}watches:due", {f"{JANE}|stripe": time.time() - 1})
    arq = FakeArq()
    assert await run_due_watches({"store": store, "settings": store.settings, "queue": arq}) == 1
    (_, _, company, slug, website, competitors) = arq.jobs[0]
    assert (company, slug, website, competitors) == ("Stripe", "site:stripe.com", "stripe.com", None)


async def test_watching_a_report_on_chosen_rivals_keeps_them(app: FastAPI) -> None:
    store: Store = app.state.store
    chosen = sample_report("NVIDIA")
    chosen.slug, chosen.chosen_competitors = "nvidia-vs-amd", ["AMD"]
    await store.save_report(chosen, input_slug="nvidia-com--vs--amd")
    await app.state.access.grant(JANE, "nvidia-vs-amd")
    async with client(app) as jane:
        await as_jane(app, jane)
        watch = (await jane.put("/api/watches/nvidia-vs-amd")).json()  # no body needed any more
        assert watch["competitors"] == ["AMD"]
    await store.redis.zadd(f"{KEY}watches:due", {f"{JANE}|nvidia-vs-amd": time.time() - 1})
    arq = FakeArq()
    assert await run_due_watches({"store": store, "settings": store.settings, "queue": arq}) == 1
    (_, _, _, slug, website, competitors) = arq.jobs[0]
    assert (slug, website, competitors) == ('site:nvidia.com--vs--["amd"]', "nvidia.com", ["AMD"])


# ------------------------------------------------------------------ 3. a look-alike website
async def test_a_report_on_another_website_doesnt_overwrite_one_with_the_same_name() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    real = sample_report("NVIDIA")  # nvidia.com
    await store.save_report(real, input_slug="nvidia-com")
    lookalike = sample_report("NVIDIA", website="nvidia-deals.example")

    await store.save_report(lookalike, input_slug="nvidia-deals-example")

    assert lookalike.slug == "nvidia-nvidia-deals-example"
    kept = await store.get_report("nvidia")
    assert kept is not None and kept.website == "nvidia.com"
    assert await store.resolve("nvidia-com") == "nvidia"
    assert await store.resolve("nvidia-deals-example") == "nvidia-nvidia-deals-example"
    # The same website again replaces its own report, as before.
    again = sample_report("NVIDIA")
    await store.save_report(again, input_slug="nvidia-com")
    assert again.slug == "nvidia"


# ------------------------------------------------------------------ 4. featured samples
def pipeline() -> FakeLLM:
    return FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})


async def test_only_the_admins_runs_replace_a_featured_sample() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    sample = sample_report("NVIDIA", website=None)
    sample.headline = "The sample the admin chose"
    await store.save_report(sample, input_slug="nvidia", featured=True)
    ctx = {"store": store, "settings": store.settings, "services": fake_services(pipeline())}

    # Someone else's run (a refresh, or a watch): a dated copy for them, the sample untouched.
    job_id, _ = await store.claim_job("NVIDIA", "nvidia", "google:1001")
    slug = await generate_report(ctx, job_id, "NVIDIA", "nvidia")
    assert slug is not None and slug.startswith("nvidia-20")
    kept = await store.get_report("nvidia")
    assert kept is not None and kept.headline == "The sample the admin chose"
    assert await store.is_featured("nvidia") and not await store.is_featured(slug)
    assert await store.resolve("nvidia") == "nvidia"  # asking for it still opens the sample

    # The admin's run replaces it, staying featured.
    ctx["services"] = fake_services(pipeline())
    job_id, _ = await store.claim_job("NVIDIA", "nvidia")
    await store.set_job(job_id, "queued", admin="1")
    assert await generate_report(ctx, job_id, "NVIDIA", "nvidia") == "nvidia"
    replaced = await store.get_report("nvidia")
    assert replaced is not None and replaced.headline != "The sample the admin chose"
    assert await store.is_featured("nvidia")


async def test_runs_the_admin_starts_are_marked_and_others_arent(app: FastAPI) -> None:
    store: Store = app.state.store
    async with client(app) as admin:
        await as_admin(app, admin)
        job = (await admin.post("/api/reports", json={"website": "admin-run.com"})).json()["job_id"]
        assert (await store.get_job(job))["admin"] == "1"  # type: ignore[index]
    async with client(app, ip="198.51.100.4") as sam:
        await as_sam(app, sam)
        job = (await sam.post("/api/reports", json={"website": "sam-run.com"})).json()["job_id"]
        assert "admin" not in (await store.get_job(job) or {})
