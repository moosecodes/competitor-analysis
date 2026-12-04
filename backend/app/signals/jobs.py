"""The signals worker's jobs (app/signals/worker.py).

schedule_checks   hourly cron: queues check_company for each tracked company with a source due
check_company     discovery once, then each due source: snapshot, compare, store what changed
prune_signals     nightly cron: old snapshots, and companies no one tracks any more
"""

import logging
from datetime import UTC, datetime
from typing import Any

from app.pipeline.datasources import SourceUnavailable
from app.signals import SIGNALS_QUEUE
from app.signals.probes import CADENCE, RETRY, Snapshotter, discover
from app.signals.rules import diff
from app.signals.store import SignalStore

log = logging.getLogger("compete.signals")

PER_HOUR = 50  # companies checked an hour, at most (the rest are next)


async def schedule_checks(ctx: dict[str, Any]) -> int:
    store: SignalStore = ctx["signals"]
    now = datetime.now(UTC)
    keys = await store.due_companies(now, PER_HOUR)
    hour = now.strftime("%Y%m%d%H")
    for key in keys:
        await ctx["redis"].enqueue_job("check_company", key, _queue_name=SIGNALS_QUEUE, _job_id=f"signals-{key}-{hour}")
    return len(keys)


async def check_company(ctx: dict[str, Any], key: str) -> int:
    """Returns how many new signals it stored."""
    store: SignalStore = ctx["signals"]
    snapshots: Snapshotter = ctx["snapshotter"]
    company = await store.company(key)
    if company is None or not await store.is_tracked(key):
        return 0
    if company.discovered_at is None:
        probes = await discover(snapshots.data, company.name, company.website, company.probes)
        company = await store.set_discovered(key, probes) or company
    now = datetime.now(UTC)
    added = 0
    for source in await store.due_sources(key, now):
        error = None
        for probe in [p for p in company.probes if p.source == source]:
            try:
                after = await snapshots.take(probe)
            except SourceUnavailable as exc:
                error = str(exc)[:300]
                continue
            except Exception as exc:  # one source's surprise never stops the others
                log.exception("Signals: %s for %s failed", probe.key, key)
                error = f"{type(exc).__name__}: {str(exc)[:200]}"
                continue
            before = await store.last_snapshot(key, probe.key)
            if before is not None:  # the first snapshot is the baseline
                added += await store.add_signals(key, diff(probe, before, after))
            await store.save_snapshot(key, probe.key, after)
        await store.mark_checked(key, source, now + (RETRY if error else CADENCE.get(source, RETRY)), error)
    if added:
        log.info("Signals: %s new for %s", added, key)
    return added


async def prune_signals(ctx: dict[str, Any]) -> dict[str, int]:
    store: SignalStore = ctx["signals"]
    pruned = await store.prune()
    log.info("Signals pruned: %s", pruned)
    return pruned
