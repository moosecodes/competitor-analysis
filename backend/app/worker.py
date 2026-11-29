"""arq worker: runs report jobs and streams their progress into Redis.

arq app.worker.WorkerSettings
"""

import logging
from typing import Any, ClassVar

from arq.connections import RedisSettings
from redis.asyncio import Redis

from app.access import AccessStore
from app.config import Settings, get_settings
from app.pipeline.graph import InvalidCompanyError, PipelineError, run_analysis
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

    async def on_event(event: ProgressEvent) -> None:
        await store.add_event(job_id, "progress", event)

    try:
        report = await run_analysis(company, settings, services, on_event=on_event)
    except InvalidCompanyError as exc:
        await store.finish_job(job_id, "failed", {"message": str(exc), "kind": "invalid_company"}, error=str(exc))
        return None
    except PipelineError as exc:
        await store.finish_job(job_id, "failed", {"message": str(exc), "kind": "pipeline"}, error=str(exc))
        return None
    except Exception:
        log.exception("Job %s for %r failed", job_id, company)
        message = "Something went wrong while generating this report. Please try again later."
        await store.finish_job(job_id, "failed", {"message": message, "kind": "internal"}, error=message)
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
