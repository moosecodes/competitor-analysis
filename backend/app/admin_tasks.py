"""Server tasks: the admin panel's buttons for the operations in docs/DEVELOPMENT.md that would
otherwise be run on the droplet as `docker exec compete-worker-1 python -m …`.

  GET  /api/admin/tasks              what can be run, and the recent runs
  POST /api/admin/tasks              run one {task, params}
  GET  /api/admin/tasks/{id}         one run: status, progress (0-100), its log, its result
  GET  /api/admin/tasks/{id}/download   an export's files, as a zip

Admin only (AccessGate refuses /api/admin/* to anyone else). Only the tasks in TASKS can run:
each is a function here, run by the worker (`run_admin_task`, an arq job), never a shell
command, and its parameters are checked. One run of each task at a time: another is refused,
except for the tasks in QUEUEABLE (adding reports to the evals, one report page at a time),
whose later runs wait their turn and start when the one before finishes. A run's record
(`task:{id}`, kept a week) holds its progress and log, which the panel polls.

Evals run from here keep their results (`evals:results`, the last 50) for the Performance
screen (app/admin_metrics.py).
"""

import asyncio
import base64
import io
import json
import logging
import time
import uuid
import zipfile
from collections.abc import Awaitable, Callable
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import locks
from app.access import ADMIN_ONLY
from app.admin_evals import CASES_DIR, all_cases, current_baseline, set_excluded
from app.pipeline.services import Services
from app.store import PREFIX

log = logging.getLogger("compete.admin_tasks")

TASK_TTL = 7 * 86400
RESULTS_KEPT = 50

Effect = Literal["read-only", "writes", "costs money"]
Group = Literal["evals", "data", "backups"]  # the heading it's under on Admin → Server tasks
QUEUEABLE = {"evals_add"}  # a second run waits for the first instead of being refused


class TaskInfo(BaseModel):
    id: str
    title: str
    description: str
    command: str  # what it's the same as, run on the droplet
    effect: Effect
    group: Group
    cost: str | None = None  # e.g. "about $0.35 a case in OpenAI credit"
    params: Literal["report_ids", "note"] | None = None  # what the panel asks for first
    choose_cases: bool = False  # the panel offers a choice of eval cases (a development set)


TASKS: dict[str, TaskInfo] = {
    t.id: t
    for t in [
        TaskInfo(
            id="evals_run",
            title="Run the report evals",
            description="Runs the real pipeline, with the live model, on the eval cases (saved evidence, replayed "
            "search), then measures each report and compares with the baseline. Results appear on Performance. "
            "Run every case to confirm a change and set the baseline; run a few (a development set) to try an "
            "idea for less: it's compared with the baseline's figures for the same cases.",
            command="docker exec compete-worker-1 python -m evals.run --live [--cases a,b,c]",
            effect="costs money",
            group="evals",
            cost="About $0.35 a case in OpenAI credit, about $7 for every case; 4 cases at a time, "
            "about 10 minutes for 20.",
            params="note",
            choose_cases=True,
        ),
        TaskInfo(
            id="evals_add",
            title="Add to evals",
            description="Adds reports (by archive id) to the eval set on the server: saves each one's evidence as a "
            "case, then runs it once with the real structured sources to save their answers, so later "
            "runs replay them. A case for the same company is replaced. The next eval run includes them. Started "
            "while another is adding, it waits its turn.",
            command="docker exec compete-worker-1 python -m evals.cases export … && python -m evals.run --live "
            "--record-lookups",
            effect="costs money",
            group="evals",
            cost="About $0.35 a report in OpenAI credit (about one eval case); a minute or two each.",
            params="report_ids",
        ),
        TaskInfo(
            id="evals_export",
            title="Export eval cases",
            description="Saves reports (by archive id) as eval cases: their sources and passages. Only reports made "
            "since passages are kept can be exported. Download them to add to backend/evals/cases/ in the repo.",
            command='docker exec compete-worker-1 python -c "from evals.cases import export; …"',
            effect="writes",
            group="evals",
            params="report_ids",
        ),
        TaskInfo(
            id="evals_history",
            title="Export results history",
            description="Downloads every eval run the server keeps (with its release, note and models) and every "
            "report the live site made (its fact-check figures and the independent judge's precision), for the repo's "
            "results history: python -m evals.history merge, then render, rewrites docs/RESULTS.md's tables.",
            command="(no single command: evals/history.py summarize_run and production_rows)",
            effect="read-only",
            group="evals",
        ),
        TaskInfo(
            id="signals_evals",
            title="Run the signals evals",
            description="Replays the labelled signal cases (evals/signal_cases/) through the rules: precision, recall "
            "and score agreement. With the live model, cases with a context also go through triage, and an independent "
            'judge checks each "why it matters" against its evidence. Results appear on Performance.',
            command="docker exec compete-worker-1 python -m evals.signals --triage",
            effect="costs money",
            group="evals",
            cost="About a cent per case with a context, in OpenAI credit; under a minute.",
        ),
        TaskInfo(
            id="signals_export",
            title="Export signal cases",
            description="Saves the latest real snapshot pairs from tracked companies as draft signal eval cases, "
            "labelled with what they raised and the 👍/👎 those signals got (a 👎 is labelled as not to be raised). "
            "Download them, check the labels, and add them to backend/evals/signal_cases/.",
            command="(no single command: reads signals.sqlite3, app/signals/store.py snapshot_pairs)",
            effect="writes",
            group="data",
        ),
        TaskInfo(
            id="backup_now",
            title="Back up now",
            description="Uploads the archive and every lasting Redis key to the DigitalOcean Spaces bucket, as the "
            "nightly backup does.",
            command="docker exec compete-worker-1 python -m app.backup now",
            effect="writes",
            group="backups",
        ),
        TaskInfo(
            id="backup_list",
            title="List backups",
            description="Lists the backups in the Spaces bucket, newest last.",
            command="docker exec compete-worker-1 python -m app.backup list",
            effect="read-only",
            group="backups",
        ),
        TaskInfo(
            id="archive_summary",
            title="Archive summary",
            description="How many report versions the archive holds, by company, with their date ranges.",
            command="docker exec compete-worker-1 python -m app.archive summary",
            effect="read-only",
            group="data",
        ),
        TaskInfo(
            id="news_images",
            title="Prepare news for the front page",
            description="For the reports the site serves, whatever isn't ready yet for the front page and its ticker: "
            "each news article's thumbnail (and a large picture for each report's newest), its summary and its "
            "shortened headline, and whether the report stays off other customers' front pages (only Team or "
            "Enterprise accounts asked for it). Each new report does its own. Clear the PDF cache afterwards to add "
            "new thumbnails to PDFs.",
            command="(no single command: app/news_images.py, news_meta.py and briefing.py for each cached report)",
            effect="costs money",
            group="data",
            cost="Under a cent per report in OpenAI credit (shortening its headlines); a minute or two in all.",
        ),
        TaskInfo(
            id="rescore_reports",
            title="Re-score reports on shared scores",
            description="Gives every report the site serves the shared scores new reports use: each company scored "
            "once, on a fixed scale, from what the reports say about it, then compared with the others in each "
            "report, so a company has the same scores in every report it's in. Changes the scores and their "
            "reasons only, not the reports' text; their PDFs and battlecards are made again when next opened.",
            command="(no single command: app/pipeline/scoring.py rescore_reports over the cached reports)",
            effect="costs money",
            group="data",
            cost="About a cent per company in OpenAI credit; a few minutes.",
        ),
        TaskInfo(
            id="clear_pdf_cache",
            title="Clear the PDF cache",
            description="Deletes the cached report PDFs; each is made again the next time someone downloads it. "
            "Useful after changing the PDF's layout.",
            command="(no single command: deletes the compete:pdf:* keys in Redis)",
            effect="writes",
            group="data",
        ),
    ]
}


class TaskRun(BaseModel):
    id: str
    task: str
    title: str
    status: Literal["queued", "running", "done", "failed"]
    progress: int = 0
    message: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    finished_at: datetime | None = None
    log: list[str] = Field(default_factory=list)
    result: Any = None
    has_download: bool = False


class NewRun(BaseModel):
    task: str
    report_ids: list[int] = Field(default_factory=list, max_length=50)
    # an eval run's "what changed", kept with its results (evals/history.py, docs/RESULTS.md)
    note: str | None = Field(None, max_length=200)
    # Run the report evals on these cases only (a development set); none: every case
    cases: list[str] = Field(default_factory=list, max_length=100)


def _params(info: TaskInfo, body: NewRun) -> dict[str, Any]:
    """What a run keeps of what the panel sent: only what its task asks for."""
    params: dict[str, Any] = {}
    if body.report_ids:
        params["report_ids"] = body.report_ids
    if info.params == "note" and body.note and body.note.strip():
        params["note"] = body.note.strip()
    if info.choose_cases and body.cases:
        params["cases"] = sorted(set(body.cases))
    return params


def _file(run_id: str) -> str:
    """A run's download, when it's made in memory (Export results history)."""
    return f"{PREFIX}task:{run_id}:file"


def _key(run_id: str) -> str:
    return f"{PREFIX}task:{run_id}"


def _lock(task: str) -> str:
    return f"{PREFIX}tasks:running:{task}"


def _waiting(task: str) -> str:
    return f"{PREFIX}tasks:waiting:{task}"


Enqueue = Callable[[str], Awaitable[None]]


LOCK_SECONDS = 3600  # renewed every RENEW_SECONDS while the run works, by the run that holds it
RENEW_SECONDS = 300


async def _start_next(redis: Any, task: str, enqueue: Enqueue) -> None:
    """Starts the next waiting run of a QUEUEABLE task, if none is running. Whoever takes the
    lock takes the next run off the list, so a run that joins the list just as another
    finishes is never left waiting: a request adds its run before trying the lock, and a
    dispatcher that finds the list empty releases the lock and then looks again."""
    while True:
        me = f"starting:{locks.token()}"
        if not await locks.acquire(redis, _lock(task), me, LOCK_SECONDS):
            return  # someone else holds it: they'll take the next run
        next_id = await redis.lpop(_waiting(task))
        run = await _load(redis, next_id) if next_id else None
        if run is None:
            await locks.release(redis, _lock(task), me)
            if not next_id and not await redis.llen(_waiting(task)):
                return
            continue  # expired meanwhile, or one arrived as the lock was let go: the next one
        await redis.set(_lock(task), run.id, ex=LOCK_SECONDS)  # held for this run now
        try:
            await enqueue(run.id)
            return
        except Exception:
            log.exception("Couldn't queue task %s", run.id)
            run.status, run.message = "failed", "Couldn't reach the worker's queue."
            run.finished_at = datetime.now(UTC)
            await _save(redis, run)
            await locks.release(redis, _lock(task), run.id)


async def _recover(redis: Any, enqueue: Enqueue) -> None:
    """Runs waiting with no dispatcher (one stopped between taking the lock and starting the
    next): started now, so the list never stays stuck until a new request arrives."""
    for task in QUEUEABLE:
        if await redis.llen(_waiting(task)) and not await redis.exists(_lock(task)):
            await _start_next(redis, task, enqueue)


async def _save(redis: Any, run: TaskRun) -> None:
    await redis.set(_key(run.id), run.model_dump_json(), ex=TASK_TTL)


async def _load(redis: Any, run_id: str) -> TaskRun | None:
    raw = await redis.get(_key(run_id))
    return TaskRun.model_validate_json(raw) if raw else None


# ------------------------------------------------------------------ the API
router = APIRouter(prefix="/api/admin/tasks", dependencies=ADMIN_ONLY)


class Tasks(BaseModel):
    tasks: list[TaskInfo]
    runs: list[TaskRun]


@router.get("")
async def list_tasks(request: Request) -> Tasks:
    redis = request.app.state.store.redis
    try:
        await _recover(redis, request.app.state.queue.enqueue_task)
    except Exception:
        log.exception("Couldn't recover the waiting task runs")
    ids: list[str] = await redis.lrange(f"{PREFIX}tasks:recent", 0, 19)
    runs = [r for r in [await _load(redis, i) for i in ids] if r is not None]
    for r in runs:
        r.log = r.log[-3:]  # the list shows a run's latest lines; its page shows them all
    return Tasks(tasks=list(TASKS.values()), runs=runs)


@router.post("", status_code=202, responses={409: {}, 422: {}})
async def start_task(body: NewRun, request: Request) -> TaskRun:
    info = TASKS.get(body.task)
    if info is None:
        raise HTTPException(422, "There's no such task.")
    if info.params == "report_ids" and not body.report_ids:
        raise HTTPException(422, "Give at least one report id.")
    if info.choose_cases and body.cases:
        known = {c.name for c, _ in all_cases(request.app.state.settings.archive_path)}
        if unknown := sorted(set(body.cases) - known):
            raise HTTPException(422, f"There's no eval case {', '.join(unknown)}.")
    redis = request.app.state.store.redis
    lock = _lock(info.id)
    run = TaskRun(
        id=uuid.uuid4().hex[:12],
        task=info.id,
        title=info.title,
        status="queued",
        message="Waiting for the worker",
        params=_params(info, body),
        started_at=datetime.now(UTC),
    )
    if info.id in QUEUEABLE:
        ahead = await redis.llen(_waiting(info.id)) + (1 if await redis.exists(lock) else 0)
        if ahead:
            run.message = f"Waiting for {ahead} {'run' if ahead == 1 else 'runs'} of “{info.title}” to finish"
        await _save(redis, run)
        pipe = redis.pipeline()
        pipe.lpush(f"{PREFIX}tasks:recent", run.id)
        pipe.ltrim(f"{PREFIX}tasks:recent", 0, 49)
        pipe.rpush(_waiting(info.id), run.id)
        await pipe.execute()
        await _start_next(redis, info.id, request.app.state.queue.enqueue_task)
        return await _load(redis, run.id) or run
    if not await locks.acquire(redis, lock, run.id, LOCK_SECONDS):
        raise HTTPException(409, f"“{info.title}” is already running. Wait for it to finish.")
    await _save(redis, run)
    pipe = redis.pipeline()
    pipe.lpush(f"{PREFIX}tasks:recent", run.id)
    pipe.ltrim(f"{PREFIX}tasks:recent", 0, 49)
    await pipe.execute()
    try:
        await request.app.state.queue.enqueue_task(run.id)
    except Exception:
        log.exception("Couldn't queue task %s", run.id)
        # Recorded as failed, not left "queued" for a week with nothing to run it.
        run.status, run.message = "failed", "Couldn't reach the worker's queue."
        run.finished_at = datetime.now(UTC)
        await _save(redis, run)
        await locks.release(redis, lock, run.id)
        raise HTTPException(503, "Couldn't reach the worker's queue.") from None
    return run


@router.get("/{run_id}", responses={404: {}})
async def get_task(run_id: str, request: Request) -> TaskRun:
    run = await _load(request.app.state.store.redis, run_id)
    if run is None:
        raise HTTPException(404, "No such task run (runs are kept a week).")
    return run


@router.get("/{run_id}/download", response_class=Response, responses={404: {}})
async def download(run_id: str, request: Request) -> Response:
    run = await _load(request.app.state.store.redis, run_id)
    if run is not None and run.task == "evals_history" and run.has_download:
        made = await request.app.state.store.redis.get(_file(run.id))
        if not made:
            raise HTTPException(404, "This export has expired: run it again.")
        return Response(
            base64.b64decode(made),
            media_type="application/zip",
            headers={"Content-Disposition": f'attachment; filename="results-history-{run.id}.zip"'},
        )
    path = request.app.state.settings.archive_path
    if run is None or not run.has_download or not path:
        raise HTTPException(404, "Nothing to download for this run.")
    folder = Path(path).parent / CASES_DIR
    files = [folder / Path(str(f)).name for f in (run.result or {}).get("files", [])]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            if file.is_file() and file.parent == folder:
                archive.write(file, file.name)
    return Response(
        buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="eval-cases-{run.id}.zip"'},
    )


# ------------------------------------------------------------------ the worker's side
Progress = Callable[[int, str], Awaitable[None]]


async def run_admin_task(ctx: dict[str, Any], run_id: str) -> None:
    """arq job: runs one task, recording its progress and log. Never raises."""
    redis = ctx["store"].redis
    run = await _load(redis, run_id)
    if run is None:
        return
    lock = _lock(run.task)
    started = time.monotonic()

    async def progress(percent: int, message: str) -> None:
        run.progress = max(run.progress, min(100, percent))
        run.message = message
        run.log.append(f"{datetime.now(UTC):%H:%M:%S}  {message}")
        run.log = run.log[-300:]
        await _save(redis, run)

    async def keep_lock() -> None:
        # The worker's job timeout is an hour too, and time in the queue counted against the
        # lock: renewed while this run works, so it's never taken by the next run meanwhile.
        while True:
            await asyncio.sleep(RENEW_SECONDS)
            if not await locks.renew(redis, lock, run.id, LOCK_SECONDS):
                log.warning("Task %s lost its lock", run.id)
                return

    run.status = "running"
    await progress(1, "Started")
    renewing = asyncio.create_task(keep_lock())
    try:
        handler = HANDLERS[run.task]
        run.result = await handler(ctx, run, progress)
        run.status = "done"
        await progress(100, f"Done in {time.monotonic() - started:.0f} s")
    except Exception as exc:
        log.exception("Task %s (%s) failed", run.id, run.task)
        run.status = "failed"
        await progress(run.progress, f"Failed: {type(exc).__name__}: {str(exc)[:300]}")
    except BaseException:
        # Cancelled: the worker's time limit, or a shutdown. A terminal status all the same,
        # never "running" with a finished time.
        run.status = "failed"
        run.message = "Stopped: the worker's time limit was reached, or it shut down."
        run.log.append(f"{datetime.now(UTC):%H:%M:%S}  {run.message}")
        raise
    finally:
        renewing.cancel()
        run.finished_at = datetime.now(UTC)
        await _save(redis, run)
        await locks.release(redis, lock, run.id)  # only this run's: never the next one's
        if run.task in QUEUEABLE:  # the next one waiting, if any

            async def enqueue(next_id: str) -> None:
                await ctx["queue"].enqueue_job("run_admin_task", next_id, _job_id=f"task-{next_id}")

            try:
                await _start_next(redis, run.task, enqueue)
            except Exception:
                log.exception("Couldn't start the next %s run", run.task)


async def _backup_now(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from app.backup import back_up

    settings = ctx["settings"]
    if not settings.backup_enabled:
        raise RuntimeError("Backups aren't set up (BACKUP_S3_* in compete.env).")
    await progress(20, "Copying the archive and exporting Redis")
    written = await back_up(settings, ctx["store"].redis)
    for key in written:
        await progress(90, f"Uploaded {key}")
    return {"files": written}


async def _backup_list(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from app.backup import PREFIX as BACKUPS
    from app.backup import _client

    settings = ctx["settings"]
    if not settings.backup_enabled:
        raise RuntimeError("Backups aren't set up (BACKUP_S3_* in compete.env).")
    await progress(30, "Listing the bucket")

    def listing() -> list[dict[str, Any]]:
        client = _client(settings)
        out = []
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=settings.backup_s3_bucket, Prefix=BACKUPS):
            out += [{"key": i["Key"], "bytes": i["Size"]} for i in page.get("Contents", [])]
        return out

    found = await asyncio.to_thread(listing)
    for item in found[-20:]:
        await progress(90, f"{item['key']}  {item['bytes']:,} bytes")
    return {"backups": found}


async def _archive_summary(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from app.archive import summary

    path = ctx["settings"].archive_path
    if not path:
        raise RuntimeError("There's no archive here (ARCHIVE_PATH).")
    text = await asyncio.to_thread(summary, Path(path))
    for line in text.splitlines()[:60]:
        await progress(80, line.strip())
    return {"summary": text}


async def _rescore_reports(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from pydantic import BaseModel

    from app.pipeline.scoring import RedisScoreCache, rescore_reports
    from app.schemas import Report

    store = ctx["store"]
    settings = ctx["settings"]
    llm = ctx["services"].llm
    reports = await store.cached_reports()
    await progress(5, f"{len(reports)} reports to re-score")
    done = 0

    async def structured(schema: type[BaseModel], system: str, user: str) -> BaseModel:
        value, _ = await llm.structured(schema, system, user)
        return value  # type: ignore[no-any-return]

    async def save(report: Report) -> None:
        await store.replace_report(report)

    async def step(message: str) -> None:
        nonlocal done
        done += 1
        await progress(5 + int(90 * done / max(1, len(reports))), message)

    changed, scored = await rescore_reports(
        reports, structured, RedisScoreCache(store.redis, settings.score_ttl_hours), save, step
    )
    await progress(97, f"{changed} reports changed; {scored} companies scored")
    return {"reports": len(reports), "changed": changed, "companies_scored": scored}


async def _clear_pdf_cache(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    redis = ctx["store"].redis
    keys = [k async for k in redis.scan_iter(match=f"{PREFIX}pdf:*", count=500)]
    if keys:
        await redis.delete(*keys)
    await progress(90, f"Deleted {len(keys)} cached PDFs")
    return {"deleted": len(keys)}


async def _news_images(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from app.access import AccessStore
    from app.admin_reports import OWNERS
    from app.billing import BillingStore
    from app.briefing import SHARED, mark_private
    from app.news_images import fetch_news_images, news_urls
    from app.news_meta import prepare_news

    store = ctx["store"]
    archive = ctx.get("archive")
    services = ctx.get("services")
    reports = await store.cached_reports()
    versions = await archive.version_ids(reports) if archive else {}
    owners = await store.redis.hgetall(OWNERS)
    found = prepared = private = 0
    for i, report in enumerate(reports, start=1):
        version = versions.get((report.slug, report.generated_at.astimezone(UTC).isoformat()))
        # who asked for it: the version's creator, and every account that has it in its history
        askers = {owners[str(version)]} if version is not None and str(version) in owners else set()
        await mark_private(store.redis, BillingStore(AccessStore(store.redis, ctx["settings"])), report.slug, askers)
        private += bool(await store.redis.sismember(f"{PREFIX}briefing:private", report.slug))
        if not news_urls(report):
            continue
        got = await fetch_news_images(store.redis, report, ctx.get("news_image_fetch"))
        passages = await archive.passages(version) if archive and version is not None else []
        made = await prepare_news(store.redis, report, services.llm if services else None, passages)
        found += got
        prepared += made
        await progress(5 + int(90 * i / len(reports)), f"{report.company}: {got} new thumbnails, {made} headlines")
    await store.redis.delete(SHARED)
    return {"reports": len(reports), "found": found, "prepared": prepared, "private": private}


async def _evals_export(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from evals.cases import export

    path = ctx["settings"].archive_path
    if not path:
        raise RuntimeError("There's no archive here (ARCHIVE_PATH).")
    ids = [int(i) for i in run.params.get("report_ids", [])]
    folder = Path(path).parent / CASES_DIR
    files = []
    for n, report_id in enumerate(ids, start=1):
        try:
            out = await asyncio.to_thread(export, Path(path), report_id, folder)
        except SystemExit as exc:  # export's own messages: no such report, or no passages
            await progress(int(n / len(ids) * 95), f"Report {report_id}: {exc}")
            continue
        files.append(out.name)
        await progress(int(n / len(ids) * 95), f"Report {report_id}: saved {out.name}")
    if not files:
        raise RuntimeError("Nothing exported: pick reports made since passages are kept.")
    run.has_download = True
    return {"files": files}


async def _evals_history(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from evals.claims import SERVER_DIR
    from evals.history import export_zip, production_rows, summarize_run

    redis = ctx["store"].redis
    records = [json.loads(r) for r in await redis.lrange(f"{PREFIX}evals:results", 0, -1)]
    runs = sorted((summarize_run(r) for r in records), key=lambda r: r["at"])
    await progress(30, f"{len(runs)} eval runs")
    judged = [json.loads(j) for j in await redis.lrange(f"{PREFIX}judged:recent", 0, -1)]
    path = ctx["settings"].archive_path
    production = await asyncio.to_thread(production_rows, path, judged) if path else []
    await progress(70, f"{len(production)} reports from the live site, {len(judged)} judged")
    folder = Path(path).parent / SERVER_DIR if path else None
    claims = {f.name: f.read_bytes() for f in sorted(folder.glob("*.jsonl.gz"))} if folder and folder.is_dir() else {}
    data = export_zip(runs, production, claims)
    await redis.set(_file(run.id), base64.b64encode(data).decode(), ex=TASK_TTL)
    run.has_download = True
    return {"runs": len(runs), "reports": len(production), "judged": len(judged), "claim_files": len(claims)}


async def _evals_add(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    """Exports each report as a server case, then runs it once on the real structured sources
    to save their answers into the case."""
    from evals.cases import Case, export, save
    from evals.lookups import RecordingData
    from evals.run import run_case

    path = ctx["settings"].archive_path
    if not path:
        raise RuntimeError("There's no archive here (ARCHIVE_PATH).")
    settings = ctx["settings"].model_copy(update={"archive_path": None})
    real: Services = ctx["services"]
    ids = [int(i) for i in run.params.get("report_ids", [])]
    folder = Path(path).parent / CASES_DIR
    added = []
    for n, report_id in enumerate(ids):
        base = n / len(ids) * 95
        try:
            out = await asyncio.to_thread(export, Path(path), report_id, folder)
        except SystemExit as exc:  # export's own messages: no such report, or no passages
            await progress(int(base + 95 / len(ids)), f"Report {report_id}: {exc}")
            continue
        case = Case.model_validate_json(out.read_text())
        await progress(int(base + 5 / len(ids)), f"Report {report_id}: saved {case.name}; recording its lookups")
        data = None
        if real.data is not None:
            data = RecordingData(real.data, case.lookups)
        services = replace(real, search=case.replay_search(), data=data)
        result = await run_case(case, settings, services)
        save(case, folder)
        set_excluded(path, case.name, False)  # added again: back in the runs
        added.append(case.name)
        status = "ok" if result.ok else f"a guarantee failed ({result.error or 'see the eval run'})"
        await progress(
            int((n + 1) / len(ids) * 95),
            f"{case.name}: {len(case.lookups)} lookups saved; trial run {status}",
        )
    if not added:
        raise RuntimeError("Nothing added: pick reports made since passages are kept.")
    run.has_download = True
    return {"files": [f"{name}.json" for name in added], "cases": added}


STEP_SHARE = {"plan": 0.1, "research": 0.5, "draft": 0.75, "verify": 0.95}  # how far through a case each step is


def _baseline_claims(archive_path: str | None, baseline: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The claims of the runs a baseline is from, when every one of them was recorded: the server's
    files, else the repo's history. Empty for a baseline from before claims were kept."""
    from evals.claims import CLAIMS, SERVER_DIR, find, load

    ats = (baseline or {}).get("run_ats") or []
    folders = [Path(archive_path).parent / SERVER_DIR] if archive_path else []
    out: list[dict[str, Any]] = []
    for at in ats:
        path = next((p for d in [*folders, CLAIMS] if (p := find(at, d))), None)
        if path is None:
            return []
        out += load(path)
    return out


async def _evals_run(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from evals.cases import Case
    from evals.measure import MEASURE
    from evals.run import baseline_for, evaluate, metrics, paired, pick, problems_of, replay_data, verdict

    settings = ctx["settings"].model_copy(update={"archive_path": None})  # nothing from an eval is archived
    every = [c for c, _ in all_cases(ctx["settings"].archive_path)]  # the repo's and the server's
    if not every:
        raise RuntimeError("There are no eval cases: export some first.")
    cases = pick(every, run.params.get("cases"))  # a development set, or every case
    subset = len(cases) < len(every)
    real: Services = ctx["services"]
    await progress(
        2, f"{len(cases)} {'of ' + str(len(every)) + ' ' if subset else ''}cases: {', '.join(c.name for c in cases)}"
    )
    await progress(2, "Models: " + ", ".join(f"{role} {model}" for role, model in real.models().items()))

    # The cases run EVAL_CONCURRENCY at a time; progress counts the finished ones, and each case's
    # steps show in the log. The results come back in the cases' order, whatever order they finish.
    concurrency = max(1, settings.eval_concurrency)
    await progress(2, f"{concurrency} cases at a time")
    semaphore = asyncio.Semaphore(concurrency)
    finished = 0

    def services_for(c: Case) -> Services:
        return replace(real, search=c.replay_search(), data=replay_data(c, real.data))

    async def one(case: Case) -> Any:
        nonlocal finished

        async def step(event: Any) -> None:
            if event.status == "started" and event.step in STEP_SHARE:
                await progress(int(finished / len(cases) * 95), f"{case.name}: {event.step}")

        async with semaphore:
            await progress(int(finished / len(cases) * 95), f"{case.name}: starting")
            [result] = await evaluate([case], settings, services_for, on_event=step, concurrency=1)
        finished += 1
        status = "ok" if result.ok else f"FAILED ({result.error or 'a guarantee'})"
        precision = f"{result.precision:.0%}" if result.precision is not None else "n/a"
        recall = f"{result.recall:.0%}" if result.recall is not None else "n/a"
        await progress(
            int(finished / len(cases) * 95), f"{case.name}: {status}, precision {precision}, recall {recall}"
        )
        return result

    results = list(await asyncio.gather(*(one(case) for case in cases)))

    kinds = problems_of(results)
    if kinds:
        await progress(96, "Not backed as written, by kind: " + ", ".join(f"{k} {n}" for k, n in kinds.items()))
    full_baseline = await current_baseline(ctx["store"].redis)
    baseline = baseline_for(full_baseline, [r.case for r in results])  # over the same cases
    baseline_claims = _baseline_claims(ctx["settings"].archive_path, full_baseline)
    passed, problems = verdict(results, full_baseline, baseline_claims)
    effects = paired(results, baseline_claims) if baseline_claims else []
    for problem in problems:
        await progress(97, problem)
    at = datetime.now(UTC).isoformat()
    # every claim with its lineage and verdicts: in its own file (evals/claims.py), not in Redis
    records = [claim for r in results for claim in r.claim_records]
    path = ctx["settings"].archive_path
    if path and records:
        from evals.claims import SERVER_DIR, save

        saved = await asyncio.to_thread(save, at, records, Path(path).parent / SERVER_DIR)
        await progress(98, f"{len(records)} claims recorded ({saved.name})")
    record = {
        "at": at,
        "passed": passed,
        "problems": problems,
        "results": [{k: v for k, v in asdict(r).items() if k != "claim_records"} for r in results],
        "not_backed": kinds,
        # F-scores, the fact-checker graded against the judge, precision by section, the judge's reasons
        "metrics": metrics(results),
        "models": real.models(),  # which model each role ran on: compare runs on the same models
        "release": ctx["settings"].app_version,  # the code it measured
        "measure": MEASURE,  # how judged precision was counted (evals/run.py): a new one starts a series
        "note": run.params.get("note"),  # what changed, in the admin's words
        # a development run on some of the cases: not a baseline, nor a release's figures in RESULTS
        **({"subset": True, "set_size": len(every)} if subset else {}),
        "baseline": {
            k: v
            for k, v in (baseline or {}).items()
            if k in ("precision", "backed_as_written", "recall", "source", "cases", "of")
        },
        # against the baseline's runs, case by case: each figure's difference and 95% interval
        "paired": [asdict(e) for e in effects],
    }
    redis = ctx["store"].redis
    pipe = redis.pipeline()
    pipe.lpush(f"{PREFIX}evals:results", json.dumps(record))
    pipe.ltrim(f"{PREFIX}evals:results", 0, RESULTS_KEPT - 1)
    await pipe.execute()
    return record


async def _signals_evals(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from evals.signals import evaluate, load, record

    cases = load()
    if not cases:
        raise RuntimeError("There are no signal cases in evals/signal_cases/.")
    await progress(5, f"{len(cases)} cases")
    services = ctx.get("services")
    llm = services.llm if services is not None else None
    judge = services.llm_for("judge") if services is not None else None  # JUDGE_MODEL, if set
    totals, results = await evaluate(cases, llm, judge)
    for r in results:
        await progress(90, f"{r.case}: " + ("ok" if not r.problems else "; ".join(r.problems)[:300]))
    saved = record(totals, results)
    redis = ctx["store"].redis
    pipe = redis.pipeline()
    pipe.lpush(f"{PREFIX}signals:evals", json.dumps(saved))
    pipe.ltrim(f"{PREFIX}signals:evals", 0, RESULTS_KEPT - 1)
    await pipe.execute()
    return totals


async def _signals_export(ctx: dict[str, Any], run: TaskRun, progress: Progress) -> Any:
    from app.signals.store import SignalStore

    settings = ctx["settings"]
    if not settings.signals_db or not settings.archive_path:
        raise RuntimeError("Signals aren't set up here.")
    pairs = await SignalStore(settings.signals_db).snapshot_pairs(limit=50)
    if not pairs:
        raise RuntimeError("No snapshot pairs yet: a tracked company needs two checks with a change between them.")
    folder = Path(settings.archive_path).parent / CASES_DIR
    folder.mkdir(parents=True, exist_ok=True)
    files = []
    for n, pair in enumerate(pairs, start=1):
        source = pair["probe"].split(":", 1)[0]
        expected = [
            {
                "kind": r["kind"],
                "title_has": None,
                "min_score": max(1, r["score"] - 1),
                "max_score": min(5, r["score"] + 1),
            }
            for r in pair["raised"]
            if r["feedback"] is not False  # a 👎: it shouldn't have been raised
        ]
        name = f"signals-{pair['company']}-{source}-{n}"
        case = {
            "name": name,
            "source": source,
            "before": pair["before"],
            "after": pair["after"],
            "expected": expected,
            "notes": "Draft from production: raised "
            + "; ".join(f"{r['title']} ({r['feedback']})" for r in pair["raised"]),
        }
        (folder / f"{name}.json").write_text(json.dumps(case, indent=2) + "\n")
        files.append(f"{name}.json")
    await progress(95, f"{len(files)} draft cases")
    run.has_download = True
    return {"files": files}


HANDLERS: dict[str, Callable[[dict[str, Any], TaskRun, Progress], Awaitable[Any]]] = {
    "evals_history": _evals_history,
    "news_images": _news_images,
    "signals_evals": _signals_evals,
    "signals_export": _signals_export,
    "evals_run": _evals_run,
    "evals_add": _evals_add,
    "evals_export": _evals_export,
    "backup_now": _backup_now,
    "backup_list": _backup_list,
    "archive_summary": _archive_summary,
    "clear_pdf_cache": _clear_pdf_cache,
    "rescore_reports": _rescore_reports,
}
