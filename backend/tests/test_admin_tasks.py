"""The admin panel's server tasks (app/admin_tasks.py) and Performance metrics (app/admin_metrics.py)."""

import io
import zipfile
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from fastapi import FastAPI

from app import admin_tasks
from app.api import create_app
from app.archive import ReportArchive
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ReportDraft, Verification
from app.store import PREFIX, Store
from evals.run import JudgeVerdict, JudgeVerdicts
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_api import FakeQueue
from tests.test_evals import CASE


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    path = tmp_path / "archive" / "reports.sqlite3"
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS, archive_path=str(path)))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        report = sample_report("NVIDIA", generated_at=datetime.now(UTC))
        report.stats.verification = Verification(checked=10, supported=8, corrected=1, removed=1)
        report._passages = [(1, "NVIDIA leads the GPU market.")]
        await ReportArchive(path).add(report)
        yield application


def worker_ctx(app: FastAPI, llm: FakeLLM | None = None) -> dict[str, Any]:
    store: Store = app.state.store
    return {"store": store, "settings": store.settings, "services": fake_services(llm or FakeLLM({}))}


async def run(app: FastAPI, task: str, **body: Any) -> dict[str, Any]:
    """Starts a task as the admin, runs it the way the worker does, and returns its record."""
    llm = body.pop("_llm", None)  # the worker's model, for evals: not part of the request
    async with client(app) as admin:
        await as_admin(app, admin)
        started = await admin.post("/api/admin/tasks", json={"task": task, **body})
        assert started.status_code == 202, started.text
        run_id = started.json()["id"]
        await admin_tasks.run_admin_task(worker_ctx(app, llm), run_id)
        return (await admin.get(f"/api/admin/tasks/{run_id}")).json()  # type: ignore[no-any-return]


async def test_only_the_admin_sees_or_runs_tasks(app: FastAPI) -> None:
    async with client(app) as stranger:
        assert (await stranger.get("/api/admin/tasks")).status_code == 401
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/admin/tasks")).status_code == 403
        assert (await jane.post("/api/admin/tasks", json={"task": "backup_now"})).status_code == 403
        assert (await jane.get("/api/admin/metrics")).status_code == 403
    async with client(app) as admin:
        await as_admin(app, admin)
        listed = (await admin.get("/api/admin/tasks")).json()
        ids = {t["id"]: t for t in listed["tasks"]}
        assert set(ids) == {
            "evals_run",
            "evals_export",
            "backup_now",
            "backup_list",
            "archive_summary",
            "clear_pdf_cache",
        }
        assert ids["evals_run"]["effect"] == "costs money" and "docker exec" in ids["evals_run"]["command"]
        assert (await admin.post("/api/admin/tasks", json={"task": "rm -rf /"})).status_code == 422
        assert (await admin.post("/api/admin/tasks", json={"task": "evals_export"})).status_code == 422  # ids needed


async def test_one_run_of_a_task_at_a_time(app: FastAPI) -> None:
    async with client(app) as admin:
        await as_admin(app, admin)
        first = await admin.post("/api/admin/tasks", json={"task": "archive_summary"})
        assert first.status_code == 202 and app.state.queue.tasks == [first.json()["id"]]
        again = await admin.post("/api/admin/tasks", json={"task": "archive_summary"})
        assert again.status_code == 409 and "already running" in again.json()["detail"]
        await admin_tasks.run_admin_task(worker_ctx(app), first.json()["id"])  # finishes: free again
        assert (await admin.post("/api/admin/tasks", json={"task": "archive_summary"})).status_code == 202


async def test_tasks_run_with_progress_and_a_log(app: FastAPI) -> None:
    summary = await run(app, "archive_summary")
    assert summary["status"] == "done" and summary["progress"] == 100
    assert any("1 archived reports" in line for line in summary["log"])

    await app.state.store.redis.set(f"{PREFIX}pdf:v1:nvidia:1", "x")
    cleared = await run(app, "clear_pdf_cache")
    assert cleared["result"] == {"deleted": 1}

    failed = await run(app, "backup_now")  # backups aren't set up here
    assert failed["status"] == "failed" and "Backups aren't set up" in failed["message"]


async def test_exported_cases_download_as_a_zip(app: FastAPI) -> None:
    exported = await run(app, "evals_export", report_ids=[1, 99])
    assert exported["status"] == "done" and exported["has_download"]
    assert exported["result"]["files"] == ["nvidia.json"]
    assert any("Report 99:" in line for line in exported["log"])  # no such report: said so, carried on
    async with client(app) as admin:
        await as_admin(app, admin)
        got = await admin.get(f"/api/admin/tasks/{exported['id']}/download")
    assert got.headers["content-type"] == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(got.content)).namelist() == ["nvidia.json"]


async def test_an_eval_run_reports_progress_and_shows_on_performance(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import evals.cases

    monkeypatch.setattr(evals.cases, "load", lambda directory=None: [CASE] if directory is None else [])
    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[JudgeVerdict(claim=i, supported=True) for i in range(1, user.count("[C") + 1)]
            ),
        }
    )
    done = await run(app, "evals_run", _llm=llm)
    assert done["status"] == "done", done["log"]
    assert any("nvidia: plan" in line for line in done["log"]) and any("nvidia: ok" in line for line in done["log"])

    await app.state.store.redis.hincrby(
        f"{PREFIX}metrics:failures:{datetime.now(UTC):%Y-%m-%d}", "research|quota|Tavily", 2
    )
    async with client(app) as admin:
        await as_admin(app, admin)
        m = (await admin.get("/api/admin/metrics")).json()
    assert m["evals"][0]["results"][0]["case"] == "nvidia" and m["evals"][0]["passed"] is True
    assert m["failures"] == [{"step": "research", "kind": "quota", "service": "Tavily", "count": 2}]
    assert m["failures_per_day"][-1][1] == 2
    r = m["reports"]
    assert (r["total"], r["last_30_days"], r["fact_checked"], r["claims_checked"], r["removed"]) == (1, 1, 1, 10, 1)
    assert r["seconds"]["median"] == 1.0 and r["per_day"][-1][1] == 1
