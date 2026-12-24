"""The signals worker: `arq app.signals.worker.SignalsWorkerSettings`, in its own container
(`signals-worker`, deploy/compose.production.yaml), on its own queue, one job at a time. The
report worker never runs a check, so checks can't hold up a report, and a check that hangs
can't either.
"""

from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from arq.worker import func

from app.brief import send_briefs_job
from app.config import get_settings
from app.error_tracking import init_error_tracking
from app.pipeline.datasources import DataSources
from app.signals import SIGNALS_QUEUE
from app.signals.jobs import check_company, prune_signals, schedule_checks, send_digests_job
from app.signals.probes import Snapshotter
from app.signals.store import SignalStore


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    init_error_tracking(settings, "signals-worker")
    ctx["settings"] = settings
    if not settings.signals_db:
        raise RuntimeError("Signals need SIGNALS_PATH or ARCHIVE_PATH (where their SQLite file goes).")
    ctx["signals"] = SignalStore(settings.signals_db)
    ctx["snapshotter"] = Snapshotter(DataSources(settings))
    # stage 2: triage (the model), alerts (accounts' addresses and Slack webhooks, the mailer),
    # and the reports triage reads for context
    from redis.asyncio import Redis

    from app.access import AccessStore
    from app.mailer import ResendMailer
    from app.pipeline.services import build_services
    from app.store import Store

    services = build_services(settings)
    ctx["services"] = services  # closed at shutdown
    ctx["llm"], ctx["embeddings"] = services.llm, services.embeddings
    ctx["app_redis"] = Redis.from_url(settings.redis_url, decode_responses=True)
    ctx["store"] = Store(ctx["app_redis"], settings)
    ctx["access"] = AccessStore(ctx["app_redis"], settings)
    ctx["mailer"] = ResendMailer(settings) if settings.email_enabled else None
    from app.store import start_release_beat

    ctx["release_beat"] = start_release_beat(ctx["store"], SIGNALS_QUEUE, settings.app_version)


async def shutdown(ctx: dict[str, Any]) -> None:
    if beat := ctx.get("release_beat"):
        beat.cancel()
    if services := ctx.get("services"):
        await services.aclose()
    if ctx.get("app_redis") is not None:
        await ctx["app_redis"].aclose()


_settings = get_settings()


class SignalsWorkerSettings:
    queue_name = SIGNALS_QUEUE
    functions: ClassVar = [func(check_company, timeout=600, max_tries=1)]
    cron_jobs: ClassVar = [
        cron(schedule_checks, minute=37, run_at_startup=True),  # hourly; and on start, so a deploy catches up
        cron(prune_signals, hour=4, minute=41, run_at_startup=False),  # 04:41 UTC
        cron(send_digests_job, hour=8, minute=3, run_at_startup=False),  # 08:03 UTC; weekly ones on Mondays
        # Mondays from 07:00 UTC, hourly into Tuesday: a brief that failed is tried again that week (app/brief.py)
        cron(send_briefs_job, weekday={0, 1}, minute=0, run_at_startup=False),
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = 1
    job_timeout = 600
    max_tries = 1
    keep_result = 3600
