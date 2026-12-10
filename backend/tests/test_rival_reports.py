"""Rivals' full reports: free on a paid plan for whoever created the report (app/rival_reports.py)."""

from datetime import UTC, datetime

from fastapi import FastAPI

from app.billing import BillingStore
from app.schemas import Report
from app.store import Store
from tests.fakes import sample_report
from tests.test_billing import access_of, app, person, stripe_api  # noqa: F401 (fixtures)


def nvidia() -> Report:
    """NVIDIA's report, its rivals AMD and Intel with their websites."""
    report = sample_report("NVIDIA")
    for company in report.companies:
        if not company.is_target:
            company.website = f"{company.name.lower()}.com"
    return report


async def made_by(app: FastAPI, account: str, report: Report) -> None:  # noqa: F811
    """As the worker does when the account's run finishes."""
    await app.state.store.save_report(report)
    await access_of(app).add_report(account, report.slug, datetime.now(UTC))


async def pro(app: FastAPI, account: str = "google:jane") -> None:  # noqa: F811
    await BillingStore(access_of(app)).set_plan(account, plan="pro", source="admin", status="active")


async def used(client) -> int:  # type: ignore[no-untyped-def]
    return int((await client.get("/api/account")).json()["usage"]["used"])


async def test_the_creator_on_a_paid_plan_gets_each_rivals_report_free(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    await made_by(app, "google:jane", nvidia())
    await store.save_report(sample_report("AMD"))  # AMD's own report exists; Intel's doesn't
    await pro(app)
    async with person(app) as jane:
        listing = (await jane.get("/api/reports/nvidia/rivals")).json()
        assert listing["free"] is True and listing["upgrade"] is False
        # not hers yet, so no link: she gets it with the button
        assert [(r["name"], r["website"], r["slug"]) for r in listing["rivals"]] == [
            ("AMD", "amd.com", None),
            ("Intel", "intel.com", None),
        ]

        opened = await jane.post("/api/reports", json={"website": "amd.com", "rival_of": "nvidia"})
        assert opened.json() == {"status": "ready", "slug": "amd"}
        started = await jane.post("/api/reports", json={"website": "intel.com", "rival_of": "nvidia"})
        assert started.status_code == 202 and started.json()["status"] == "queued"
        assert await used(jane) == 0  # both free
        assert (await jane.get("/api/reports/amd")).status_code == 200
        assert [r["slug"] for r in (await jane.get("/api/reports/nvidia/rivals")).json()["rivals"]] == ["amd", None]


async def test_only_the_reports_own_rivals_and_only_its_creator(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    await made_by(app, "google:jane", nvidia())
    await store.save_report(sample_report("AMD"))
    await pro(app)
    await pro(app, "google:sam")
    async with person(app) as jane:
        # not a rival in that report: charged as usual
        assert (await jane.post("/api/reports", json={"website": "arm.com", "rival_of": "nvidia"})).status_code == 202
        assert await used(jane) == 100
    async with person(app, "sam", ip="192.0.2.20") as sam:
        await access_of(app).grant("google:sam", "nvidia")  # he can open it, but didn't make it
        listing = (await sam.get("/api/reports/nvidia/rivals")).json()
        assert listing["free"] is False and listing["upgrade"] is False
        assert (await sam.post("/api/reports", json={"website": "amd.com", "rival_of": "nvidia"})).status_code == 200
        assert await used(sam) == 100  # adding AMD's report costs him one, as it always has
        assert (await sam.get("/api/reports/stripe/rivals")).status_code == 404


async def test_a_free_account_is_asked_to_upgrade(app: FastAPI) -> None:  # noqa: F811
    await made_by(app, "google:jane", nvidia())
    async with person(app) as jane:
        listing = (await jane.get("/api/reports/nvidia/rivals")).json()
        assert listing["free"] is False and listing["upgrade"] is True
        assert (await jane.post("/api/reports", json={"website": "amd.com", "rival_of": "nvidia"})).status_code == 202
        assert await used(jane) == 100  # charged as usual
