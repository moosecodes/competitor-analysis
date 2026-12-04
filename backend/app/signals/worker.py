"""The signals worker: `arq app.signals.worker.SignalsWorkerSettings`, in its own container
(`signals-worker`, deploy/compose.production.yaml), on its own queue, one job at a time. The
report worker never runs a check, so checks can't hold up a report, and a check that hangs
can't either.
"""

from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from arq.worker import func

from app.config import get_settings
from app.pipeline.datasources import DataSources
from app.signals import SIGNALS_QUEUE
from app.signals.jobs import check_company, prune_signals, schedule_checks
from app.signals.probes import Snapshotter
from app.signals.store import SignalStore


async def startup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    ctx["settings"] = settings
    if not settings.signals_db:
        raise RuntimeError("Signals need SIGNALS_PATH or ARCHIVE_PATH (where their SQLite file goes).")
    ctx["signals"] = SignalStore(settings.signals_db)
    ctx["snapshotter"] = Snapshotter(DataSources(settings))


_settings = get_settings()


class SignalsWorkerSettings:
    queue_name = SIGNALS_QUEUE
    functions: ClassVar = [func(check_company, timeout=600, max_tries=1)]
    cron_jobs: ClassVar = [
        cron(schedule_checks, minute=37, run_at_startup=True),  # hourly; and on start, so a deploy catches up
        cron(prune_signals, hour=4, minute=41, run_at_startup=False),  # 04:41 UTC
    ]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = 1
    job_timeout = 600
    max_tries = 1
    keep_result = 3600
