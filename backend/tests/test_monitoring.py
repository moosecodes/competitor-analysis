"""Live quality monitoring (app/monitoring.py): the judge checks each new report, and the results
show on Admin → Performance (app/admin_metrics.py)."""

from pathlib import Path

import fakeredis
import pytest
from fastapi import FastAPI

from app import monitoring
from app.archive import ReportArchive
from app.store import Store
from app.worker import generate_report
from evals.run import JudgeVerdict, JudgeVerdicts
from tests.fakes import FakeLLM, make_settings
from tests.test_access import as_admin, client
from tests.test_admin_tasks import app, worker_ctx  # noqa: F401  (the fixture: one archived report, with passages)
from tests.test_report_email import FakeQueue, run_ctx


def judge_says(*unsupported: int) -> FakeLLM:
    return FakeLLM(
        {
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[JudgeVerdict(claim=i, supported=i not in unsupported) for i in range(1, user.count("[C") + 1)]
            )
        }
    )


async def test_a_new_report_is_judged_and_shows_on_performance(app: FastAPI) -> None:  # noqa: F811
    llm = judge_says(1)
    judged = await monitoring.judge_report(worker_ctx(app, llm), 1)
    assert judged is not None and judged.slug == "nvidia" and judged.company == "NVIDIA"
    assert judged.judged >= 2 and judged.supported == judged.judged - 1
    assert "NVIDIA leads the GPU market." in llm.calls[-1][1]  # judged against the report's own passages

    async with client(app) as admin:
        await as_admin(app, admin)
        m = (await admin.get("/api/admin/metrics")).json()["monitoring"]
    assert (m["reports"], m["claims"]) == (1, judged.judged)
    assert m["precision"] == round(judged.supported / judged.judged, 3)
    assert len(m["per_day"]) == 30 and m["per_day"][-1][1:] == [m["precision"], 1] and m["per_day"][0][1] is None
    assert m["recent"][0]["version"] == 1


async def test_nothing_is_judged_when_it_is_off_or_cannot_be(app: FastAPI) -> None:  # noqa: F811
    ctx = worker_ctx(app, judge_says())
    assert await monitoring.judge_report(ctx, 99) is None  # no such version: no passages
    ctx["settings"] = ctx["settings"].model_copy(update={"monitor_quality": False})
    assert await monitoring.judge_report(ctx, 1) is None
    assert await monitoring.recent(app.state.store.redis) == []


@pytest.mark.parametrize("on", [True, False])
async def test_the_worker_queues_the_judge_after_each_archived_report(tmp_path: Path, on: bool) -> None:
    settings = make_settings(archive_path=str(tmp_path / "reports.sqlite3"), monitor_quality=on)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    queue = FakeQueue()
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp")
    ctx = {**run_ctx(store, queue), "archive": ReportArchive(tmp_path / "reports.sqlite3")}
    assert await generate_report(ctx, job_id, "Nvidia Corp", "nvidia-corp") == "nvidia"
    assert (("judge_report", 1) in queue.jobs) is on
