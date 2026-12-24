"""The admin panel's server tasks (app/admin_tasks.py) and Performance metrics (app/admin_metrics.py)."""

import io
import json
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
from evals.run import JudgeVerdict, JudgeVerdicts, RecallCheck
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_agents import FakeData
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


def worker_ctx(app: FastAPI, llm: FakeLLM | None = None, data: Any = None) -> dict[str, Any]:
    store: Store = app.state.store
    services = fake_services(llm or FakeLLM({}))
    services.data = data
    return {"store": store, "settings": store.settings, "services": services}


async def run(app: FastAPI, task: str, **body: Any) -> dict[str, Any]:
    """Starts a task as the admin, runs it the way the worker does, and returns its record."""
    llm = body.pop("_llm", None)  # the worker's model, for evals: not part of the request
    data = body.pop("_data", None)  # the worker's structured sources
    async with client(app) as admin:
        await as_admin(app, admin)
        started = await admin.post("/api/admin/tasks", json={"task": task, **body})
        assert started.status_code == 202, started.text
        run_id = started.json()["id"]
        await admin_tasks.run_admin_task(worker_ctx(app, llm, data), run_id)
        return (await admin.get(f"/api/admin/tasks/{run_id}")).json()  # type: ignore[no-any-return]


async def test_only_the_admin_sees_or_runs_tasks(app: FastAPI) -> None:
    async with client(app) as stranger:
        assert (await stranger.get("/api/admin/tasks")).status_code == 401
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/admin/tasks")).status_code == 403
        assert (await jane.post("/api/admin/tasks", json={"task": "backup_now"})).status_code == 403
        assert (await jane.get("/api/admin/metrics")).status_code == 403
        assert (await jane.get("/api/admin/evals/cases")).status_code == 403
        assert (await jane.delete("/api/admin/evals/baseline")).status_code == 403
    async with client(app) as admin:
        await as_admin(app, admin)
        listed = (await admin.get("/api/admin/tasks")).json()
        ids = {t["id"]: t for t in listed["tasks"]}
        assert set(ids) == {
            "evals_run",
            "evals_add",
            "signals_evals",
            "signals_export",
            "evals_export",
            "backup_now",
            "backup_list",
            "archive_summary",
            "clear_pdf_cache",
            "rescore_reports",
            "news_images",
            "evals_history",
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


async def test_news_thumbnails_are_fetched_for_the_reports_the_site_serves(app: FastAPI) -> None:
    from app.news_images import image_key
    from tests.test_news_images import with_news

    store: Store = app.state.store
    await store.save_report(with_news(sample_report("Acme"), ["https://news.example/1", "https://news.example/2"]))
    await store.save_report(sample_report("Plain"))  # no news: nothing to fetch
    async with client(app) as admin:
        await as_admin(app, admin)
        run_id = (await admin.post("/api/admin/tasks", json={"task": "news_images"})).json()["id"]

        async def fetch(url: str, large: bool) -> tuple[bytes | None, bytes | None]:
            return (b"JPEG", b"LARGE" if large else None) if url.endswith("1") else (None, None)

        await admin_tasks.run_admin_task({**worker_ctx(app), "news_image_fetch": fetch}, run_id)
        done = (await admin.get(f"/api/admin/tasks/{run_id}")).json()
    # Both reports were looked at (for privacy); Acme's two articles got their pictures and headlines
    # (the fake model can't shorten them, so the rule did).
    assert done["status"] == "done"
    assert done["result"] == {"reports": 2, "found": 1, "prepared": 2, "private": 0}
    assert any("Acme: 1 new thumbnails, 2 headlines" in line for line in done["log"])
    assert await store.redis.get(image_key("https://news.example/2")) == ""  # known to have none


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
            RecallCheck: lambda user: RecallCheck(facts=[]),
        }
    )

    class CountingVerifier:
        name = "counting"
        skip_below = 0.5
        veto_above = 0.9
        seen = 0

        def unsupported(self, claims: list[tuple[str, list[str]]]) -> list[float]:
            self.seen += len(claims)
            return [0.0] * len(claims)

    verifier = CountingVerifier()
    original_services = fake_services

    def with_verifier(*args: Any, **kwargs: Any) -> Any:
        services = original_services(*args, **kwargs)
        services.verifier = verifier
        return services

    monkeypatch.setattr("tests.test_admin_tasks.fake_services", with_verifier)
    app.state.settings.fact_check = True
    app.state.settings.verifier_mode = "cascade"
    done = await run(app, "evals_run", _llm=llm)
    assert done["status"] == "done", done["log"]
    assert verifier.seen > 0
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


def eval_llm() -> FakeLLM:
    return FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1, 2])],
            JudgeVerdicts: lambda user: JudgeVerdicts(
                verdicts=[JudgeVerdict(claim=i, supported=True) for i in range(1, user.count("[C") + 1)]
            ),
            RecallCheck: lambda user: RecallCheck(facts=[]),
        }
    )


async def test_adding_a_report_to_the_evals_saves_its_case_and_lookups(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import evals.run

    seen: dict[str, Any] = {}

    async def trial(case: Any, settings: Any, services: Any, on_event: Any = None) -> Any:
        seen["enabled"] = list(services.data.enabled)
        await services.data.filings("NVIDIA")  # what a researcher would ask: recorded into the case
        return evals.run.Result(case.name, True, 2, 10, 0, 0, 0.8, 1, 0, 1.0, 10, 1.0, 100)

    monkeypatch.setattr(evals.run, "run_case", trial)
    data = FakeData()
    data.enabled = ["filings", "news", "github"]
    added = await run(app, "evals_add", report_ids=[1, 99], _data=data)
    assert added["status"] == "done", added["log"]
    assert added["result"]["cases"] == ["nvidia"] and added["has_download"]
    assert seen["enabled"] == ["filings", "news", "github"]  # every source the server has on
    assert any("nvidia: 1 lookups saved; trial run ok" in line for line in added["log"])
    assert any("Report 99:" in line for line in added["log"])

    async with client(app) as admin:
        await as_admin(app, admin)
        cases = {c["name"]: c for c in (await admin.get("/api/admin/evals/cases")).json()}
        assert cases["nvidia"] == {
            "name": "nvidia",
            "company": "NVIDIA",
            "sector": cases["nvidia"]["sector"],
            "pages": 1,
            "lookups": 1,
            "report_id": 1,
            "where": "server",
            "website": cases["nvidia"]["website"],
            "min_rivals": 2,
            "in_repo": False,
            "excluded": False,
            "last": None,
        }
        assert cases["anthropic-pbc"]["where"] == "repo"  # the repo's cases are listed too
        repo = await admin.delete("/api/admin/evals/cases/anthropic-pbc")  # in the image: can't be deleted
        assert repo.status_code == 409 and "exclude it instead" in repo.json()["detail"]
        assert (await admin.post("/api/admin/evals/cases/anthropic-pbc/exclude")).status_code == 204
        assert {c["name"]: c for c in (await admin.get("/api/admin/evals/cases")).json()}["anthropic-pbc"]["excluded"]
        assert (await admin.post("/api/admin/evals/cases/anthropic-pbc/restore")).status_code == 204
        assert (await admin.delete("/api/admin/evals/cases/nothing")).status_code == 404
        assert (await admin.post("/api/admin/evals/cases/nvidia/revert")).status_code == 409  # added here: no edits
        # a case added here can be excluded like any other, then deleted for good
        assert (await admin.post("/api/admin/evals/cases/nvidia/exclude")).status_code == 204
        assert (await admin.delete("/api/admin/evals/cases/nvidia")).status_code == 204
        assert "nvidia" not in {c["name"] for c in (await admin.get("/api/admin/evals/cases")).json()}


async def test_an_edit_cannot_drop_the_only_source_of_a_must_have_fact(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import evals.cases
    from evals import must_have

    four = CASE.model_copy(
        update={"pages": [*CASE.pages, {"title": "Arm", "url": "https://arm.com/", "text": "Arm licenses chips."}]}
    )
    real_load = evals.cases.load
    monkeypatch.setattr(
        evals.cases, "load", lambda directory=None: [four] if directory is None else real_load(directory)
    )
    folder = tmp_path / "must_have"
    folder.mkdir()
    facts = [{"fact": f"Arm licenses its chip designs, detail {n}.", "source": "https://arm.com/"} for n in range(5)]
    (folder / "nvidia.json").write_text(json.dumps({"case": "nvidia", "facts": facts}))
    monkeypatch.setattr(must_have, "FOLDER", folder)
    async with client(app) as admin:
        await as_admin(app, admin)
        refused = await admin.patch("/api/admin/evals/cases/nvidia", json={"drop_pages": ["https://arm.com/"]})
        assert refused.status_code == 422 and "must-have" in refused.json()["detail"]
        assert (await admin.get("/api/admin/evals/cases/nvidia")).json()["pages"] == 4  # unchanged


async def test_a_server_case_replaces_the_repo_case_of_its_name(app: FastAPI, tmp_path: Path) -> None:
    from app.admin_evals import all_cases, server_cases_dir
    from evals.cases import load, save

    archive = app.state.settings.archive_path
    repo = load()[0]
    save(repo.model_copy(update={"sector": "Replaced"}), server_cases_dir(archive))  # type: ignore[arg-type]
    found = {c.name: (c.sector, where) for c, where in all_cases(archive)}
    assert found[repo.name] == ("Replaced", "server")
    assert len(found) == len(load())


async def test_the_eval_set_can_be_viewed_edited_excluded_and_restored(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import evals.cases
    from app.admin_evals import all_cases

    four = CASE.model_copy(
        update={"pages": [*CASE.pages, {"title": "Arm", "url": "https://arm.com/", "text": "Arm licenses chips."}]}
    )
    real_load = evals.cases.load
    monkeypatch.setattr(
        evals.cases, "load", lambda directory=None: [four] if directory is None else real_load(directory)
    )
    archive = app.state.settings.archive_path
    await app.state.store.redis.lpush(
        f"{PREFIX}evals:results",
        json.dumps({"at": "2026-12-13T10:00:00+00:00", "results": [{"case": "nvidia", "ok": True, "precision": 0.8}]}),
    )
    async with client(app) as admin:
        assert (await admin.get("/api/admin/evals/cases/nvidia")).status_code in (401, 403)
        await as_admin(app, admin)
        [row] = (await admin.get("/api/admin/evals/cases")).json()
        assert row["where"] == "repo" and row["in_repo"] and not row["excluded"]
        assert row["website"] == "nvidia.com" and row["last"]["precision"] == 0.8  # its latest run
        one = (await admin.get("/api/admin/evals/cases/nvidia")).json()
        assert one["page_list"][0]["url"] == "https://nvidia.com/investors"
        assert one["page_list"][0]["preview"].startswith("NVIDIA market share")
        assert (await admin.get("/api/admin/evals/cases/nope")).status_code == 404

        # edit a repo case: saved on the server, replacing the repo's
        edited = await admin.patch(
            "/api/admin/evals/cases/nvidia",
            json={"sector": "Chips", "website": "https://www.nvidia.com/", "drop_pages": ["https://arm.com/"]},
        )
        assert edited.status_code == 200, edited.text
        e = edited.json()
        assert e["sector"] == "Chips" and e["website"] == "nvidia.com" and e["where"] == "server"  # its host
        assert e["pages"] == 3 and e["in_repo"]
        too_few = await admin.patch("/api/admin/evals/cases/nvidia", json={"drop_pages": ["https://amd.com/news"]})
        assert too_few.status_code == 422 and "at least 3 pages" in too_few.json()["detail"]
        assert (await admin.patch("/api/admin/evals/cases/nvidia", json={"drop_pages": ["x"]})).status_code == 422
        assert (await admin.patch("/api/admin/evals/cases/nvidia", json={})).status_code == 422
        assert (await admin.patch("/api/admin/evals/cases/nvidia", json={"min_rivals": 0})).status_code == 422
        # normalized before it's validated: blank isn't a name, and a website is a host
        for bad in ({"company": "   "}, {"sector": " \t "}, {"website": "not a site"}):
            assert (await admin.patch("/api/admin/evals/cases/nvidia", json=bad)).status_code == 422, bad
        site = await admin.patch("/api/admin/evals/cases/nvidia", json={"website": "nvidia.com/about?x=1"})
        assert site.json()["website"] == "nvidia.com"

        # an edited repo case can't be deleted, only reverted to the repo's
        assert (await admin.delete("/api/admin/evals/cases/nvidia")).status_code == 409
        assert (await admin.post("/api/admin/evals/cases/nvidia/revert")).status_code == 204
        back = (await admin.get("/api/admin/evals/cases/nvidia")).json()
        assert back["where"] == "repo" and back["sector"] == "Semiconductors" and back["pages"] == 4
        assert (await admin.post("/api/admin/evals/cases/nvidia/revert")).status_code == 409  # nothing to revert

        # excluding a repo case leaves it out of runs, until it's included again
        assert (await admin.post("/api/admin/evals/cases/nvidia/exclude")).status_code == 204
        [row] = (await admin.get("/api/admin/evals/cases")).json()
        assert row["excluded"] is True
        assert all_cases(archive) == []  # the runs skip it
        refused = await admin.post("/api/admin/tasks", json={"task": "evals_run", "cases": ["nvidia"]})
        assert refused.status_code == 422
        assert (await admin.post("/api/admin/evals/cases/nvidia/restore")).status_code == 204
        assert [c.name for c, _ in all_cases(archive)] == ["nvidia"]


async def test_an_eval_run_can_become_the_baseline(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    import evals.cases

    monkeypatch.setattr(evals.cases, "load", lambda directory=None: [CASE] if directory is None else [])
    first = await run(app, "evals_run", _llm=eval_llm())
    assert first["result"]["baseline"]["source"] == "repo"
    async with client(app) as admin:
        await as_admin(app, admin)
        m = (await admin.get("/api/admin/metrics")).json()
        assert m["eval_baseline"]["source"] == "repo"
        at = m["evals"][0]["at"]
        assert (await admin.post("/api/admin/evals/baseline", json={"at": "never"})).status_code == 404
        accepted = await admin.post("/api/admin/evals/baseline", json={"at": at})
        assert accepted.status_code == 200, accepted.text
        m = (await admin.get("/api/admin/metrics")).json()
        assert m["eval_baseline"]["source"] == "server" and m["eval_baseline"]["run_at"] == at
        assert m["eval_baseline"]["precision"] == m["evals"][0]["results"][0]["precision"]

    second = await run(app, "evals_run", _llm=eval_llm())
    assert second["result"]["baseline"]["source"] == "server"  # later runs are compared with it

    async with client(app) as admin:
        await as_admin(app, admin)
        too_few = await admin.post("/api/admin/evals/baseline", json={"last": 3})
        assert too_few.status_code == 409 and "only 2 eval runs" in too_few.json()["detail"]
        assert (await admin.post("/api/admin/evals/baseline", json={})).status_code == 422
    await run(app, "evals_run", _llm=eval_llm())
    async with client(app) as admin:
        await as_admin(app, admin)
        averaged = await admin.post("/api/admin/evals/baseline", json={"last": 3})
        assert averaged.status_code == 200, averaged.text
        assert averaged.json()["runs"] == 3 and "mean of the 3 runs" in averaged.json()["note"]
        m = (await admin.get("/api/admin/metrics")).json()
        assert m["eval_baseline"]["runs"] == 3 and m["eval_baseline"]["run_at"] == m["evals"][0]["at"]
        assert m["eval_baseline"]["precision"] == m["evals"][0]["results"][0]["precision"]  # same each run here

    # runs on a different set of cases aren't averaged together
    redis = app.state.store.redis
    other = {"at": "2026-12-02T00:00:00+00:00", "passed": True, "problems": [], "baseline": {}}
    other["results"] = [{"case": "rittal", "ok": True, "precision": 0.9, "backed_as_written": 0.8}]
    await redis.lpush(f"{PREFIX}evals:results", json.dumps(other))
    async with client(app) as admin:
        await as_admin(app, admin)
        mixed = await admin.post("/api/admin/evals/baseline", json={"last": 3})
        assert mixed.status_code == 409 and "same cases" in mixed.json()["detail"]
        await redis.lpop(f"{PREFIX}evals:results")

    broken = {"at": "2026-12-01T00:00:00+00:00", "passed": False, "problems": [], "baseline": {}}
    broken["results"] = [{"case": "nvidia", "ok": False, "precision": 1.0, "backed_as_written": 1.0}]

    await redis.lpush(f"{PREFIX}evals:results", json.dumps(broken))
    async with client(app) as admin:
        await as_admin(app, admin)
        refused = await admin.post("/api/admin/evals/baseline", json={"at": broken["at"]})
        assert refused.status_code == 409 and "guarantee" in refused.json()["detail"]
        assert (await admin.delete("/api/admin/evals/baseline")).status_code == 204
        assert (await admin.get("/api/admin/metrics")).json()["eval_baseline"]["source"] == "repo"


class WorkerQueue:
    """arq's pool as the worker has it (ctx["queue"]): records the jobs queued."""

    def __init__(self) -> None:
        self.jobs: list[tuple[str, str]] = []

    async def enqueue_job(self, name: str, run_id: str, _job_id: str | None = None) -> None:
        self.jobs.append((name, run_id))


async def test_a_second_add_to_evals_waits_its_turn(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    import evals.run

    async def trial(case: Any, settings: Any, services: Any, on_event: Any = None) -> Any:
        return evals.run.Result(case.name, True, 2, 10, 0, 0, 0.8, 1, 0, 1.0, 10, 1.0, 100)

    monkeypatch.setattr(evals.run, "run_case", trial)
    redis = app.state.store.redis
    async with client(app) as admin:
        await as_admin(app, admin)
        first = (await admin.post("/api/admin/tasks", json={"task": "evals_add", "report_ids": [1]})).json()
        second = await admin.post("/api/admin/tasks", json={"task": "evals_add", "report_ids": [1]})
        third = await admin.post("/api/admin/tasks", json={"task": "evals_add", "report_ids": [1]})
        assert second.status_code == 202 and third.status_code == 202  # not refused
        assert second.json()["status"] == "queued"
        assert second.json()["message"] == "Waiting for 1 run of “Add to evals” to finish"
        assert third.json()["message"] == "Waiting for 2 runs of “Add to evals” to finish"
        assert app.state.queue.tasks == [first["id"]]  # only the first has started
        other = await admin.post("/api/admin/tasks", json={"task": "archive_summary"})
        assert other.status_code == 202  # other tasks aren't held up

        # When the first finishes, the worker starts the next, and then the one after.
        ctx = {**worker_ctx(app), "queue": WorkerQueue()}
        await admin_tasks.run_admin_task(ctx, first["id"])
        assert ctx["queue"].jobs == [("run_admin_task", second.json()["id"])]
        assert await redis.get(f"{PREFIX}tasks:running:evals_add") == second.json()["id"]
        await admin_tasks.run_admin_task(ctx, second.json()["id"])
        await admin_tasks.run_admin_task(ctx, third.json()["id"])
        assert [j[1] for j in ctx["queue"].jobs] == [second.json()["id"], third.json()["id"]]
        assert not await redis.exists(f"{PREFIX}tasks:running:evals_add")  # free again
        for run_id in (first["id"], second.json()["id"], third.json()["id"]):
            assert (await admin.get(f"/api/admin/tasks/{run_id}")).json()["status"] == "done"


async def test_a_run_left_waiting_is_started_by_whoever_takes_the_lock(app: FastAPI) -> None:
    # A run joined the line just as the one before it finished (and found no one waiting).
    redis = app.state.store.redis
    run = admin_tasks.TaskRun(
        id="late", task="evals_add", title="Add to evals", status="queued", started_at=datetime.now(UTC)
    )
    await admin_tasks._save(redis, run)
    await redis.rpush(f"{PREFIX}tasks:waiting:evals_add", "gone", "late")  # "gone" expired meanwhile
    started: list[str] = []

    async def enqueue(run_id: str) -> None:
        started.append(run_id)

    await admin_tasks._start_next(redis, "evals_add", enqueue)
    assert started == ["late"] and await redis.get(f"{PREFIX}tasks:running:evals_add") == "late"
    await admin_tasks._start_next(redis, "evals_add", enqueue)  # one is running: nothing more
    assert started == ["late"]


async def test_the_results_history_exports_runs_and_the_live_sites_reports(app: FastAPI) -> None:
    redis = app.state.store.redis
    record = {
        "at": "2026-12-05T22:06:29+00:00",
        "passed": True,
        "problems": [],
        "release": "v0.1.96",
        "note": "writer rule",
        "models": {"default": "gpt-6-luna", "judge": "gpt-6.2-sol"},
        "results": [
            {
                "case": "a",
                "ok": True,
                "claims": 40,
                "corrected": 2,
                "removed": 1,
                "backed_as_written": 0.95,
                "precision": 0.8,
                "seconds": 51.0,
                "tokens": 110000,
            }
        ],
    }
    await redis.lpush(f"{PREFIX}evals:results", json.dumps(record))
    # the archived NVIDIA report (the fixture's version 1), judged live by the stricter judge
    judged = {
        "version": 1,
        "slug": "nvidia",
        "company": "NVIDIA",
        "at": "2026-12-06T10:00:00Z",
        "judged": 15,
        "supported": 12,
        "precision": 0.8,
        "judge": "gpt-6.2-sol",
    }
    await redis.lpush(f"{PREFIX}judged:recent", json.dumps(judged))
    done = await run(app, "evals_history")
    assert done["status"] == "done" and done["has_download"]
    assert done["result"] == {"runs": 1, "reports": 1, "judged": 1, "claim_files": 0}
    async with client(app) as admin:
        await as_admin(app, admin)
        got = await admin.get(f"/api/admin/tasks/{done['id']}/download")
    assert got.status_code == 200 and "results-history" in got.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(got.content)) as z:
        runs = [json.loads(line) for line in z.read("runs.jsonl").decode().splitlines()]
        production = [json.loads(line) for line in z.read("production.jsonl").decode().splitlines()]
    assert runs[0]["release"] == "v0.1.96" and runs[0]["note"] == "writer rule" and runs[0]["precision"] == 0.8
    row = production[0]
    assert (row["slug"], row["checked"], row["backed_as_written"], row["judge_precision"], row["judge"]) == (
        "nvidia",
        10,
        8,
        0.8,
        "gpt-6.2-sol",
    )


async def test_an_eval_run_takes_a_note_of_what_changed(app: FastAPI) -> None:
    async with client(app) as admin:
        await as_admin(app, admin)
        started = await admin.post("/api/admin/tasks", json={"task": "evals_run", "note": "  writer rule  "})
        assert started.status_code == 202 and started.json()["params"] == {"note": "writer rule"}
        other = await admin.post("/api/admin/tasks", json={"task": "archive_summary", "note": "ignored"})
        assert other.json()["params"] == {}  # only the eval run keeps one
        too_long = await admin.post("/api/admin/tasks", json={"task": "backup_list", "note": "x" * 201})
        assert too_long.status_code == 422


async def test_a_development_run_on_a_few_cases_is_compared_on_those_cases(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import evals.cases

    other = CASE.model_copy(update={"name": "rittal", "company": "Rittal"})
    monkeypatch.setattr(evals.cases, "load", lambda directory=None: [CASE, other] if directory is None else [])
    redis = app.state.store.redis
    # a baseline whose cases differ a lot: a run on the hard one alone isn't a regression
    await redis.set(
        f"{PREFIX}evals:baseline",
        json.dumps(
            {
                "precision": 0.8,
                "backed_as_written": 0.8,
                "recall": None,
                "by_case": {
                    "nvidia": {"precision": 1.0, "backed_as_written": 1.0, "recall": None},
                    "rittal": {"precision": 0.6, "backed_as_written": 0.6, "recall": None},
                },
            }
        ),
    )
    done = await run(app, "evals_run", _llm=eval_llm(), cases=["nvidia"], note="dev idea")
    assert done["params"] == {"note": "dev idea", "cases": ["nvidia"]}
    record = done["result"]
    assert [r["case"] for r in record["results"]] == ["nvidia"]
    assert record["subset"] is True and record["set_size"] == 2
    assert record["baseline"] == {
        "precision": 1.0,
        "backed_as_written": 1.0,
        "recall": None,
        "source": "server",
        "cases": 1,
        "of": 2,
    }  # nvidia's own figures, not the set's 80%
    async with client(app) as admin:
        await as_admin(app, admin)
        unknown = await admin.post("/api/admin/tasks", json={"task": "evals_run", "cases": ["nope"]})
        assert unknown.status_code == 422 and "no eval case nope" in unknown.json()["detail"]
        # a development run can't be the baseline, nor counted among the last 3
        refused = await admin.post("/api/admin/evals/baseline", json={"at": record["at"]})
        assert refused.status_code == 404 and "development run" in refused.json()["detail"]
        too_few = await admin.post("/api/admin/evals/baseline", json={"last": 2})
        assert too_few.status_code == 409 and "only 0 eval runs on every case" in too_few.json()["detail"]
    other_task = await run(app, "archive_summary", cases=["nvidia"])
    assert "cases" not in other_task["params"]  # only the report evals take cases


async def test_model_quality_shows_the_benchmark_over_time_and_every_experiment(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import evals.cases

    monkeypatch.setattr(evals.cases, "load", lambda directory=None: [CASE] if directory is None else [])
    done = await run(app, "evals_run", _llm=eval_llm())
    async with client(app) as admin:
        assert (await admin.get("/api/admin/evals/history")).status_code in (401, 403)
        await as_admin(app, admin)
        h = (await admin.get("/api/admin/evals/history")).json()
    assert h["target"]["value"] == 0.9
    assert [e["id"] for e in h["experiments"]][:2] == [1, 2]
    assert any(g["release"] == "v0.1.95" and g["runs"] == 3 for g in h["releases"])  # the repo's history
    newest = h["runs"][-1]
    assert newest["at"] == done["result"]["at"] and newest["server"] is True  # and the server's, not yet merged
    assert newest["comparable"] is False  # 1 case: not a release's figures
    assert [r["at"] for r in h["runs"]] == sorted(r["at"] for r in h["runs"])


async def test_an_eval_runs_claims_go_in_their_own_file_and_the_history_export(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import evals.cases
    from evals import claims
    from evals.history import merge_zip

    monkeypatch.setattr(evals.cases, "load", lambda directory=None: [CASE] if directory is None else [])
    done = await run(app, "evals_run", _llm=eval_llm())
    record = done["result"]
    assert "claim_records" not in record["results"][0]  # not in Redis: in its own file
    folder = Path(app.state.settings.archive_path).parent / claims.SERVER_DIR
    [saved] = list(folder.glob("*.jsonl.gz"))
    rows = claims.load(saved)
    assert rows and "final" in {r["kind"] for r in rows} and rows[0]["run"] == record["at"]
    assert any("claims recorded" in line for line in done["log"])

    exported = await run(app, "evals_history")
    assert exported["result"]["claim_files"] == 1
    async with client(app) as admin:
        await as_admin(app, admin)
        data = (await admin.get(f"/api/admin/tasks/{exported['id']}/download")).content
    monkeypatch.setattr("evals.history.RUNS", tmp_path / "runs.jsonl")
    monkeypatch.setattr("evals.history.PRODUCTION", tmp_path / "production.jsonl")
    merge_zip(data, claims_dir=tmp_path / "claims")
    assert claims.load(tmp_path / "claims" / saved.name) == rows  # merged into the repo's history


async def test_rescoring_gives_every_report_the_same_scores_for_a_company(app: FastAPI) -> None:
    from app.pipeline.scoring import Calibration, CompanyScores
    from app.schemas import DIMENSIONS, DimensionScore

    store: Store = app.state.store
    nvidia, amd = sample_report("NVIDIA"), sample_report("AMD")
    amd.companies[0].name, amd.companies[1].name = "NVIDIA", "AMD"  # sample: AMD, NVIDIA, Intel
    for report, own in ((nvidia, "NVIDIA"), (amd, "AMD")):
        for company in report.companies:
            company.is_target = company.name == own
            company.website = company.name.lower() + ".com"
            company.scores = [
                DimensionScore(dimension=d, score=10 if company.is_target else 2, rationale="old") for d in DIMENSIONS
            ]
        await store.save_report(report)
    await store.redis.set(f"{PREFIX}pdf:v1:l1:{nvidia.slug}:1:c0", "old pdf")
    await store.redis.set(f"{PREFIX}battlecard:{amd.slug}:1:NVIDIA", "old card")
    sizes = {"NVIDIA": 9, "AMD": 6, "Intel": 4}

    def scores(user: str) -> CompanyScores:
        name = user.split("Company: ", 1)[1].split("\n", 1)[0]
        return CompanyScores(
            scores=[DimensionScore(dimension=d, score=sizes[name], rationale="new") for d in DIMENSIONS]
        )

    llm = FakeLLM({CompanyScores: scores, Calibration: lambda _: Calibration(companies=[])})
    done = await run(app, "rescore_reports", _llm=llm)

    assert done["status"] == "done", done["log"]
    assert done["result"] == {"reports": 2, "changed": 2, "companies_scored": 3}
    for slug in (nvidia.slug, amd.slug):
        report = await store.get_report(slug)
        assert report is not None
        assert {c.name: c.scores[0].score for c in report.companies} == sizes
        assert (await store.redis.ttl(store._report_key(slug))) > 0  # still expires when it did
    assert await store.redis.get(f"{PREFIX}pdf:v1:l1:{nvidia.slug}:1:c0") is None
    assert await store.redis.get(f"{PREFIX}battlecard:{amd.slug}:1:NVIDIA") is None


async def test_a_run_the_queue_refused_is_recorded_failed(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    async def refuse(_run_id: str) -> None:
        raise ConnectionError("no queue")

    monkeypatch.setattr(app.state.queue, "enqueue_task", refuse)
    async with client(app) as admin:
        await as_admin(app, admin)
        assert (await admin.post("/api/admin/tasks", json={"task": "backup_list"})).status_code == 503
        [latest] = (await admin.get("/api/admin/tasks")).json()["runs"][:1]
    assert latest["status"] == "failed" and latest["finished_at"]  # not "queued" for a week
    assert not await app.state.store.redis.exists(admin_tasks._lock("backup_list"))


async def test_a_cancelled_run_ends_failed_and_frees_only_its_own_lock(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    async def hangs(ctx: Any, run: Any, progress: Any) -> Any:
        await asyncio.sleep(3600)

    monkeypatch.setitem(admin_tasks.HANDLERS, "backup_list", hangs)
    async with client(app) as admin:
        await as_admin(app, admin)
        run_id = (await admin.post("/api/admin/tasks", json={"task": "backup_list"})).json()["id"]
        job = asyncio.ensure_future(admin_tasks.run_admin_task(worker_ctx(app), run_id))
        await asyncio.sleep(0.01)
        job.cancel()  # the worker's time limit
        with pytest.raises(asyncio.CancelledError):
            await job
        got = (await admin.get(f"/api/admin/tasks/{run_id}")).json()
    assert got["status"] == "failed" and "time limit" in got["message"]
    assert not await app.state.store.redis.exists(admin_tasks._lock("backup_list"))

    # A run whose lock expired and was taken by the next never deletes the next one's.
    redis = app.state.store.redis
    await redis.set(admin_tasks._lock("backup_list"), "the next run")

    async def quick(ctx: Any, run: Any, progress: Any) -> Any:
        return {}

    monkeypatch.setitem(admin_tasks.HANDLERS, "backup_list", quick)
    await admin_tasks.run_admin_task(worker_ctx(app), run_id)
    assert await redis.get(admin_tasks._lock("backup_list")) == "the next run"


async def test_a_waiting_run_with_no_dispatcher_is_started(app: FastAPI) -> None:
    redis = app.state.store.redis
    run = admin_tasks.TaskRun(
        id="stranded", task="evals_add", title="t", status="queued", message="", params={}, started_at=datetime.now(UTC)
    )
    await admin_tasks._save(redis, run)
    await redis.rpush(admin_tasks._waiting("evals_add"), "stranded")  # the dispatcher let go first
    async with client(app) as admin:
        await as_admin(app, admin)
        await admin.get("/api/admin/tasks")
    assert "stranded" in app.state.queue.tasks
    assert await redis.get(admin_tasks._lock("evals_add")) == "stranded"
