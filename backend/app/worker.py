"""arq worker: runs report jobs and streams their progress into Redis.

arq app.worker.WorkerSettings
"""

import asyncio
import logging
from typing import Any, ClassVar

from arq.connections import RedisSettings
from redis.asyncio import Redis

from app.access import AccessStore
from app.config import Settings, get_settings
from app.pipeline.errors import PipelineError, redact
from app.pipeline.graph import run_analysis
from app.pipeline.services import Services, build_services
from app.schemas import ProgressEvent
from app.store import Store

log = logging.getLogger("compete.worker")


async def generate_report(ctx: dict[str, Any], job_id: str, company: str, input_slug: str) -> str | None:
    """Run the pipeline for one job. Never raises: failures are recorded on the job for the UI."""
    store: Store = ctx["store"]
    settings: Settings = ctx["settings"]
    services: Services = ctx["services"]

    await store.set_job(job_id, "running")

    step = "plan"  # the step running now, for a timeout's message

    async def on_event(event: ProgressEvent) -> None:
        nonlocal step
        if event.status == "started":
            step = event.step
        await store.add_event(job_id, "progress", event)

    async def fail(error: PipelineError) -> None:
        payload = error.payload()
        await store.finish_job(job_id, "failed", payload, error=error.message)

    # Stop a little before arq's own timeout, which would cancel the job without a word.
    limit = settings.job_timeout_seconds - min(15, settings.job_timeout_seconds / 10)
    try:
        async with asyncio.timeout(limit):
            report = await run_analysis(company, settings, services, on_event=on_event)
    except PipelineError as exc:
        log.warning("Job %s for %r failed in %s: %s (%s)", job_id, company, exc.step, exc.message, exc.detail)
        await fail(exc)
        return None
    except TimeoutError:
        log.warning("Job %s for %r timed out during %s", job_id, company, step)
        await fail(
            PipelineError(
                f"The report took longer than {_duration(limit)} and was stopped.",
                hint="The search or AI service is probably slow right now. Try again in a few minutes.",
                detail=f"Stopped during the {step} step after {limit:.0f} s.",
                step=step,
                kind="timeout",
            )
        )
        return None
    except Exception as exc:
        log.exception("Job %s for %r failed", job_id, company)
        await fail(
            PipelineError(
                "Something unexpected went wrong while generating this report.",
                hint="Try again. If it keeps failing, the details below will help find the cause.",
                detail=f"{type(exc).__name__}: {redact(str(exc)) or 'no message'}",
                step=step,
                kind="internal",
            )
        )
        return None

    await store.save_report(report, input_slug=input_slug)
    access = AccessStore(store.redis, settings)
    owner = (await store.get_job(job_id) or {}).get("owner")
    if owner:
        await access.add_report(owner, report.slug, report.generated_at)
    for viewer in await store.job_viewers(job_id):  # others who asked while it ran
        await access.grant(viewer, report.slug)
    await store.finish_job(job_id, "done", {"slug": report.slug}, slug=report.slug)
    log.info(
        "Job %s: %s in %.1fs, %d sources, %d/%d tokens",
        job_id,
        report.slug,
        report.stats.duration_seconds,
        len(report.sources),
        report.stats.input_tokens,
        report.stats.output_tokens,
    )
    return report.slug


def _duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes and rest else f"{minutes} min" if minutes else f"{rest} s"


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    ctx["settings"] = settings
    ctx["services"] = build_services(settings)
    ctx["redis"] = Redis.from_url(settings.redis_url, decode_responses=True)
    ctx["store"] = Store(ctx["redis"], settings)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["redis"].aclose()


_settings = get_settings()


class WorkerSettings:
    functions: ClassVar = [generate_report]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = _settings.max_concurrent_jobs
    job_timeout = _settings.job_timeout_seconds
    max_tries = 1  # a retry would spend the API budget again; the user can resubmit
    keep_result = 3600
    # The API's /api/health reports the worker down if this key expires.
    health_check_interval = 10
