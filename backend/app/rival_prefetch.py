"""Rivals' reports made ahead: when a paid account's (or the admin's) report is done, each of its
rivals' own reports is made in the background, so the rival card's Full report button
(app/rival_reports.py) usually opens one at once.

- Only rivals the report knows the website of, and only those without a report of their own from
  the last SCORE_TTL_HOURS (an older one is made again).
- Each run starts from the research the report's run just did (app/pipeline/evidence.py): the
  rivals it shares with the report, and the rival itself, aren't searched again, so it costs
  about a third of a report.
- Owned by nobody: it doesn't join anyone's reports or cost anyone anything. Whoever made the
  report gets it free with the button (as before); anyone else who asks for it pays as they would
  for any cached report, and someone who asks while it's being made joins the run.
- On the rivals queue (RIVALS_QUEUE), which the rivals worker serves, RIVAL_JOBS at a time
  (`arq app.worker.RivalsWorkerSettings`), so it never holds up anyone's own report. Nothing is
  made ahead when that worker isn't running.
- A run that was itself a rival's report (made ahead, or with the button) makes none ahead, so
  it never goes further than one step.
- Each run counts against the daily limit (REPORTS_PER_DAY); none are queued once it's spent.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from app.access import AccessStore
from app.billing import BillingStore
from app.config import Settings
from app.schemas import Report, slugify
from app.store import PREFIX, Store
from app.websites import normalize_website

log = logging.getLogger("compete.rivals")

RIVALS_QUEUE = "compete:rivals"


async def wants_rivals(
    settings: Settings, access: AccessStore, job: dict[str, str], owner: str | None, viewers: list[str]
) -> bool:
    """Whether this finished run's rivals get their reports made ahead."""
    if not settings.prefetch_rival_reports or job.get("rival_of"):
        return False  # switched off, or it's a rival's report itself
    if job.get("admin") == "1" or owner == "admin":
        return True
    if not access.required:
        return False  # an open app (local development): only when asked
    billing = BillingStore(access)
    for account in {owner, *viewers} - {None, "guest", "admin"}:
        if (await billing.state(str(account))).plan != "starter":
            return True
    return False


def _site(value: str | None) -> str | None:
    try:
        return normalize_website(value) if value else None
    except ValueError:
        return None


async def queue_rival_reports(store: Store, queue: Any, settings: Settings, report: Report) -> list[str]:
    """Queues each rival's report that's due on the rivals queue; returns their websites."""
    if not await store.worker_alive(RIVALS_QUEUE):
        log.info("No rivals worker: %s's rivals' reports aren't made ahead", report.slug)
        return []
    fresh = timedelta(hours=settings.score_ttl_hours)
    queued: list[str] = []
    for company in report.companies:
        site = _site(company.website)
        if company.is_target or site is None:
            continue
        input_slug = slugify(site)
        cached = await store.resolve(input_slug)
        own = await store.get_report(cached) if cached else None
        if own is not None and datetime.now(UTC) - own.generated_at < fresh:
            continue
        job_id, created = await store.claim_job(site, input_slug, None)
        if not created:
            continue  # being made already
        if not await store.count_daily():
            await store.finish_job(
                job_id, "failed", {"message": "The daily budget is used up.", "kind": "rate_limited"}
            )
            log.info("Daily limit reached: %s's rivals' reports aren't made ahead", report.slug)
            break
        await store.note_job(job_id, prefetch="1", rival_of=report.slug)
        # It may wait behind the other rivals' runs: claimed for as long as they could all take.
        await store.redis.expire(f"{PREFIX}inflight:{input_slug}", settings.job_timeout_seconds * 6)
        await queue.enqueue_job(
            "generate_report", job_id, site, input_slug, site, None, False, _job_id=job_id, _queue_name=RIVALS_QUEUE
        )
        queued.append(site)
    if queued:
        log.info("%s: making its rivals' reports ahead: %s", report.slug, ", ".join(queued))
    return queued
