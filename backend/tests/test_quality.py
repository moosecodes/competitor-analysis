"""The public quality page's figures (app/quality.py), from the archive."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.archive import ReportArchive
from app.schemas import Verification
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_access import ACCOUNTS, client
from tests.test_api import FakeQueue


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    path = tmp_path / "reports.sqlite3"
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS, archive_path=str(path)))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        archive = ReportArchive(path)
        checked = sample_report("NVIDIA", generated_at=datetime(2026, 11, 30, tzinfo=UTC))
        checked.stats.verification = Verification(checked=40, supported=34, corrected=4, removed=2, unchecked=3)
        older = sample_report("Stripe", generated_at=datetime(2026, 10, 1, tzinfo=UTC))  # before the fact-check
        for report in (checked, older):
            await archive.add(report)
        yield application


async def test_the_figures_are_open_to_anyone_and_summed_over_the_archive(app: FastAPI) -> None:
    async with client(app) as visitor:  # not signed in
        got = await visitor.get("/api/quality")
    assert got.status_code == 200
    q = got.json()
    assert (q["reports"], q["archived_reports"], q["fact_checked_reports"]) == (2, 2, 1)
    assert q["claims_unchecked"] == 3  # stated apart: the page says how many got no verdict
    assert (q["claims_checked"], q["backed_as_written"], q["corrected"], q["removed"]) == (40, 34, 4, 2)
    assert (q["first_report"], q["last_report"]) == ("2026-10-01", "2026-11-30")
    assert q["source_domains"] == 1 and q["avg_rivals"] == 2.0
    assert [(m["month"], m["reports"], m["backed_as_written"]) for m in q["months"]] == [
        ("2026-10", 1, None),
        ("2026-11", 1, 0.85),
    ]


async def test_without_an_archive_it_says_so(tmp_path: Path) -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as visitor:
        assert (await visitor.get("/api/quality")).status_code == 503


async def test_the_figures_say_when_they_are_a_sample(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    import app.quality as quality

    monkeypatch.setattr(quality, "REPORTS_READ", 1)
    async with client(app) as visitor:
        q = (await visitor.get("/api/quality")).json()
    assert (q["reports"], q["archived_reports"]) == (1, 2)
