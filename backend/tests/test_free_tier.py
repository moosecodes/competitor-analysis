"""What a free (Starter) account sees of a report (app/free_tier.py): the target and two
competitors, no risks or recommendations, and placeholders saying what Pro adds."""

from collections.abc import AsyncIterator

import fakeredis
import pytest
from fastapi import FastAPI

from app.access import AccessStore
from app.api import create_app
from app.billing import BillingStore
from app.free_tier import limit_report
from app.report_email import email_report
from app.report_pdf import report_html
from app.schemas import CitedPoint, Report, Source
from app.store import Store
from tests.fakes import make_settings, profile, sample_report
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_api import FakeQueue
from tests.test_billing import FakeMailer
from tests.test_report_email import EMAIL_SETTINGS, ctx_for

JANE = "google:1001"


def full_report() -> Report:
    """NVIDIA and four rivals; each company's strength cites a source of its own."""
    report = sample_report("NVIDIA")
    names = ["AMD", "Intel", "Qualcomm", "Broadcom"]
    report.companies = [profile("NVIDIA", True, [1])] + [profile(n, False, [i + 2]) for i, n in enumerate(names)]
    report.key_findings = [CitedPoint(text="Leads", source_ids=[1, 3])]
    report.risks[0].source_ids = [6]  # a source only the risk cites
    report.sources = [Source(id=i, title=f"t{i}", url=f"https://x.example/{i}", domain="x") for i in range(1, 7)]
    return report


def test_the_free_copy() -> None:
    report = full_report()
    free = limit_report(report)

    assert [c.name for c in free.companies] == ["NVIDIA", "AMD", "Intel"]
    assert free.risks == [] and free.recommendations == []
    assert free.locked is not None
    assert (free.locked.rivals, free.locked.risks, free.locked.recommendations) == (2, 1, 1)
    # Sources only the hidden parts cite aren't listed; the rest are renumbered 1..n in reading order.
    assert [s.url for s in free.sources] == [f"https://x.example/{i}" for i in (1, 3, 2)]
    assert free.key_findings[0].source_ids == [1, 2]
    assert free.companies[1].strengths[0].source_ids == [3]  # AMD's, was 2
    # The report itself is untouched.
    assert len(report.companies) == 5 and report.locked is None and len(report.sources) == 6


def test_a_report_with_two_rivals_or_fewer_keeps_them_all() -> None:
    free = limit_report(sample_report("NVIDIA"))  # AMD and Intel
    assert len(free.companies) == 3
    assert free.locked is not None and free.locked.rivals == 0


def test_the_pdf_shows_upgrade_placeholders() -> None:
    url = "https://compete.example/r/nvidia"
    full, free = report_html(full_report(), url), report_html(limit_report(full_report()), url)
    assert "Upgrade to Pro" not in full and "Export controls" in full
    assert "Export controls" not in free and "Qualcomm" not in free
    assert "2 more competitors in the full report" in free
    assert "Risks are a Pro feature" in free and "The full report lists 1 risk," in free
    assert "Recommendations are a Pro feature" in free
    assert 'href="https://compete.example/pricing"' in free


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        await store.save_report(full_report())
        await application.state.access.grant(JANE, "nvidia")
        yield application


async def test_a_free_account_gets_the_free_copy_and_pro_the_whole_report(app: FastAPI) -> None:
    async with client(app) as c:
        await as_jane(app, c)
        free = (await c.get("/api/reports/nvidia")).json()
        assert len(free["companies"]) == 3 and free["risks"] == [] and free["recommendations"] == []
        assert free["locked"] == {"plan": "pro", "rivals": 2, "risks": 1, "recommendations": 1}
        cards = (await c.get("/api/reports")).json()["recent"]
        assert cards[0]["competitors"] == ["AMD", "Intel"]
        pdf = await c.get("/api/reports/nvidia/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")

        await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
        whole = (await c.get("/api/reports/nvidia")).json()
        assert len(whole["companies"]) == 5 and whole["locked"] is None and len(whole["risks"]) == 1
        assert len((await c.get("/api/reports")).json()["recent"][0]["competitors"]) == 4


async def test_the_admin_and_the_samples_are_whole(app: FastAPI) -> None:
    async with client(app) as c:
        await as_admin(app, c)
        assert (await c.get("/api/reports/nvidia")).json()["locked"] is None
    await app.state.store.set_featured("nvidia", True)
    async with client(app) as c:
        await as_jane(app, c)
        assert (await c.get("/api/reports/nvidia")).json()["locked"] is None
    async with client(app) as c:  # signed out: the sample, whole
        assert (await c.get("/api/reports/nvidia")).json()["locked"] is None


async def test_the_email_attaches_the_copy_each_account_may_see() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**EMAIL_SETTINGS))
    access = AccessStore(store.redis, store.settings)
    await access.save_person("1001", "jane@acme.example", "Jane Doe")  # free
    await access.save_person("1002", "sam@globex.example", "Sam")
    await BillingStore(access).set_plan("google:1002", plan="pro", source="admin", status="active")
    await store.save_report(full_report())
    mailer = FakeMailer()

    assert await email_report(ctx_for(store, mailer), "nvidia", [JANE, "google:1002"]) == 2
    pdfs = {m["to"]: m["attachments"][0].content for m in mailer.sent}
    assert pdfs["jane@acme.example"] != pdfs["sam@globex.example"]
    # Each is the same file that account's Save as PDF downloads (cached per copy).
    keys = sorted(await store.redis.keys("*pdf:*"))
    assert len(keys) == 2 and keys[1].endswith(":free")
