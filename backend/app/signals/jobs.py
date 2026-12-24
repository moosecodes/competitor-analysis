"""The signals worker's jobs (app/signals/worker.py).

schedule_checks   hourly cron: queues check_company for each tracked company with a source due
check_company     discovery once, then each due source: snapshot, compare, store what changed
prune_signals     nightly cron: old snapshots, and companies no one tracks any more
"""

import asyncio
import logging
import sqlite3
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.pipeline.datasources import SourceUnavailable
from app.schemas import Report
from app.signals import SIGNALS_QUEUE
from app.signals.alerts import alert_slack, send_digests
from app.signals.figures import enrich
from app.signals.probes import CADENCE, RETRY, Snapshotter, company_key, discover
from app.signals.rules import diff
from app.signals.store import SignalStore
from app.signals.stories import record
from app.signals.triage import context_of, triage

log = logging.getLogger("compete.signals")

PER_HOUR = 50  # companies checked an hour, at most (the rest are next)
TRIAGE_DAYS = timedelta(days=3)  # untriaged signals older than this keep the rules' scores
TRIAGE_ATTEMPTS = 3  # triage calls without a verdict for a signal before it's set aside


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
    added: list[int] = []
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
                events = diff(probe, before, after)
                if probe.source == "filings" and events:  # a new 10-Q or 10-K gets its figures
                    events = await enrich(snapshots.data, probe.arg, events)
                added += await record(store, ctx.get("embeddings"), key, events)
            await store.save_snapshot(key, probe.key, after)
        await store.mark_checked(key, source, now + (RETRY if error else CADENCE.get(source, RETRY)), error)
    if added:
        log.info("Signals: %s new for %s", len(added), key)
    await triage_company(ctx, company.key, company.name, company.report_slug)
    # Alerts after triage, and over the last few days' signals, not just the new ones: triage or
    # wider coverage can raise an earlier signal past a threshold (4 to 5), and a Slack message
    # that didn't go is tried again. Deliveries keep each signal to once per person and channel.
    candidates = sorted({*added, *await store.recent_ids(key, now - TRIAGE_DAYS)})
    if candidates and ctx.get("access") is not None:
        try:
            await alert_slack(store, ctx["access"], ctx["settings"], key, candidates)
        except Exception:  # an alert that fails never fails the check
            log.exception("Signals: Slack alerts for %s failed", key)
        try:
            await bring_watches_forward(store, ctx["access"], key, candidates)
        except Exception:
            log.exception("Signals: bringing watches on %s forward failed", key)
    return len(added)


async def bring_watches_forward(store: SignalStore, access: Any, key: str, ids: list[int]) -> int:
    """A Critical signal (5) makes the trackers' watches on that company due now: the report is
    re-researched at the next hourly run instead of at the end of the month (counted like any
    watch run, app/watches.py). Once per signal and account. Returns how many watches moved."""
    from app.watches import DUE, list_watches

    critical = [s.id for s in await store.signals(ids) if s.score >= 5]
    if not critical:
        return 0
    moved = 0
    for account in await store.subscribers(key):
        if not await store.claim(account, critical, "watch"):
            continue
        for watch in await list_watches(access, account):
            if await store.resolve_key(company_key(watch.company), watch.website) == key:
                await access.redis.zadd(DUE, {f"{account}|{watch.slug}": time.time()})
                moved += 1
                log.info("Signals: a Critical signal brought %s's watch on %s forward", account, watch.slug)
    return moved


async def triage_company(ctx: dict[str, Any], key: str, name: str, report_slug: str | None) -> int:
    """Why the company's untriaged signals matter (app/signals/triage.py): one model call, for
    the signals of the last few days that haven't had it. A failure leaves the rules' scores
    (and the next check tries again)."""
    llm = ctx.get("llm")
    store: SignalStore = ctx["signals"]
    if llm is None:
        return 0
    pending = await store.untriaged(key, datetime.now(UTC) - TRIAGE_DAYS)
    if not pending:
        return 0
    try:
        report = await report_for(ctx, report_slug, name)
        verdicts = await triage(llm, context_of(name, report), pending)
    except Exception:
        log.exception("Signals: triage for %s failed", key)
        return 0
    model = getattr(llm, "model_name", "")
    for s in pending:
        if (v := verdicts.get(s.id)) is not None:
            await store.set_triage(s.id, v.score, v.category, v.why, model, dropped=v.dropped)
    # No verdict for a signal: it stays pending for the next check, and after TRIAGE_ATTEMPTS
    # tries it's set aside (counted as exhausted), rather than marked triaged with nothing.
    missed = [s.id for s in pending if s.id not in verdicts]
    if spent := await store.triage_missed(missed, TRIAGE_ATTEMPTS):
        log.warning("Signals: triage gave %s no verdict %d times; left at the rules' scores", spent, TRIAGE_ATTEMPTS)
    return len(verdicts)


async def report_for(ctx: dict[str, Any], slug: str | None, name: str) -> Report | None:
    """The report a company was tracked from (cached, else its latest archived version)."""
    reports = ctx.get("store")
    if reports is not None and slug:
        resolved = await reports.resolve(slug)
        found: Report | None = await reports.get_report(resolved) if resolved else None
        if found:
            return found
    path = ctx["settings"].archive_path
    if path and slug and Path(path).exists():
        return await asyncio.to_thread(_latest_archived, Path(path), slug)
    return None


def _latest_archived(path: Path, slug: str) -> Report | None:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        row = db.execute(
            "SELECT report_json FROM reports WHERE slug = ? ORDER BY generated_at DESC LIMIT 1", (slug,)
        ).fetchone()
    finally:
        db.close()
    return Report.model_validate_json(row[0]) if row else None


async def send_digests_job(ctx: dict[str, Any]) -> int:
    """Daily cron, 08:00 UTC: the digests due today (weekly ones on Mondays)."""
    if ctx.get("access") is None:
        return 0
    sent = await send_digests(ctx["signals"], ctx["access"], ctx["settings"], ctx.get("mailer"))
    if sent:
        log.info("Signals: %s digests sent", sent)
    return sent


async def prune_signals(ctx: dict[str, Any]) -> dict[str, int]:
    store: SignalStore = ctx["signals"]
    pruned = await store.prune()
    log.info("Signals pruned: %s", pruned)
    return pruned
