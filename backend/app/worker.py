"""arq worker: runs report jobs and streams their progress into Redis.

arq app.worker.WorkerSettings
"""

import asyncio
import logging
import time
from datetime import UTC, datetime
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from arq.worker import func
from redis.asyncio import Redis

from app.access import AccessStore
from app.admin_reports import record_ip, record_owner
from app.admin_tasks import run_admin_task
from app.archive import ReportArchive, archive_safely
from app.articles import write_article
from app.backup import nightly_backup
from app.battlecards import make_cards
from app.billing import BillingStore
from app.briefing import SHARED as BRIEFING
from app.briefing import mark_like, mark_private
from app.config import Settings, get_settings
from app.error_tracking import init_error_tracking
from app.mailer import ResendMailer
from app.monitoring import judge_report
from app.news_images import fetch_news_images
from app.news_meta import prepare_news
from app.pipeline.errors import PipelineError, redact
from app.pipeline.evidence import RedisEvidenceCache
from app.pipeline.graph import run_analysis
from app.pipeline.scoring import RedisScoreCache
from app.pipeline.services import OpenAILLM, Services, build_services
from app.report_email import email_report, wants_email
from app.rival_prefetch import RIVALS_QUEUE, queue_rival_reports, wants_rivals
from app.schemas import ProgressEvent
from app.store import PREFIX, Store
from app.watches import email_changes, run_due_watches, slack_report, slack_webhook

log = logging.getLogger("compete.worker")
NEWS_IMAGES_SECONDS = 20
NEWS_META_SECONDS = 30


async def generate_report(
    ctx: dict[str, Any],
    job_id: str,
    company: str,
    input_slug: str,
    website: str | None = None,
    competitors: list[str] | None = None,
    usual: bool = False,
) -> str | None:
    """Run the pipeline for one job. Never raises: failures are recorded on the job for the UI."""
    store: Store = ctx["store"]
    settings: Settings = ctx["settings"]
    services: Services = ctx["services"]

    started = time.monotonic()
    await store.set_job(job_id, "running")
    # A rival's report (asked for from another report's rival card, or made ahead: app/rival_prefetch.py)
    # starts from the research that report's run did (app/pipeline/evidence.py)
    rival_of = (await store.get_job(job_id) or {}).get("rival_of")

    step = "plan"  # the step running now, for a timeout's message

    async def on_event(event: ProgressEvent) -> None:
        nonlocal step
        if event.status == "started":
            step = event.step
        await store.add_event(job_id, "progress", event)

    async def fail(error: PipelineError) -> None:
        payload = error.payload()
        # Counted for the admin panel's Performance screen (app/admin_metrics.py), kept 90 days.
        day = f"{PREFIX}metrics:failures:{datetime.now(UTC):%Y-%m-%d}"
        await store.redis.hincrby(day, f"{error.step or 'unknown'}|{error.kind or 'unknown'}|{error.service or ''}", 1)  # type: ignore[misc]
        await store.redis.expire(day, 90 * 86400)
        await store.finish_job(job_id, "failed", payload, error=error.message)
        # A failed run gives its credits back (app/billing.py).
        job = await store.get_job(job_id) or {}
        billing = BillingStore(AccessStore(store.redis, settings))
        if job.get("owner") and job.get("charged"):
            await billing.refund(job["owner"], job["charged"])
        for field, month in job.items():  # those who joined a rival's report made ahead (app/reports.py)
            if field.startswith("charged:"):
                await billing.refund(field.removeprefix("charged:"), month)

    # Stop a little before arq's own timeout, which would cancel the job without a word.
    limit = settings.job_timeout_seconds - min(15, settings.job_timeout_seconds / 10)
    try:
        async with asyncio.timeout(limit):
            report = await run_analysis(
                company,
                settings,
                services,
                on_event=on_event,
                website=website,
                competitors=competitors,
                usual=usual,
                score_cache=RedisScoreCache(store.redis, settings.score_ttl_hours),
                evidence=RedisEvidenceCache(store.redis, settings.rival_evidence_hours),
                reuse_evidence=bool(rival_of),
            )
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

    # Only a run the admin started may replace a featured sample (app/store.py keeps a dated copy otherwise).
    started_by_admin = (await store.get_job(job_id) or {}).get("admin") == "1"
    replaced = await store.save_report(report, input_slug=input_slug, replace_featured=started_by_admin)
    # The permanent record (never expires or changes). A failure here is logged, not raised.
    version = await archive_safely(ctx.get("archive"), report, requested_as=input_slug, replaces_slug=replaced)
    access = AccessStore(store.redis, settings)
    job = await store.get_job(job_id) or {}
    owner = job.get("owner")
    if version is not None and job.get("ip"):  # where it was asked for from, for Admin → All reports
        await record_ip(store.redis, version, job["ip"])
    if version is not None:  # it's in the history of everyone who asked for this run
        for account in {owner, *await store.job_viewers(job_id)} - {None}:
            await access.add_versions(str(account), {version: report.generated_at.timestamp()})
    if owner:
        await access.add_report(owner, report.slug, report.generated_at)
        if version is not None:  # who made this version, for Admin → All reports (app/admin_reports.py)
            await record_owner(store.redis, version, str(owner))
    for viewer in await store.job_viewers(job_id):  # others who asked while it ran
        await access.grant(viewer, report.slug)
    await store.finish_job(job_id, "done", {"slug": report.slug}, slug=report.slug)
    # In the Slack of everyone who asked for it (when they've set a webhook), saying who asked: as
    # soon as it's done, not after the battlecards below. A watch's run posts what changed through
    # email_changes instead.
    if version is not None and ctx.get("queue") is not None:
        watching = owner if job.get("watch") else None
        for account in sorted({str(a) for a in {owner, *await store.job_viewers(job_id)} if a} - {watching}):
            try:
                if await slack_webhook(access, account):
                    await ctx["queue"].enqueue_job("slack_report", account, version)
            except Exception:
                log.exception("Couldn't queue the Slack message for report %s", report.slug)
    # Its rivals' own reports, made ahead in the background on the rivals queue (app/rival_prefetch.py)
    if ctx.get("queue") is not None:
        try:
            if await wants_rivals(settings, access, job, owner, [str(a) for a in await store.job_viewers(job_id)]):
                await queue_rival_reports(store, ctx["queue"], settings, report)
        except Exception:
            log.exception("Couldn't queue %s's rivals' reports", report.slug)
    # The news articles' thumbnails (app/news_images.py): after the report is shown as done, so
    # they never delay it, and before the email, so its PDF has them. Until then, and for an
    # article without one, the page shows the outlet's icon.
    try:
        async with asyncio.timeout(NEWS_IMAGES_SECONDS):
            await fetch_news_images(store.redis, report, ctx.get("news_image_fetch"))
    except Exception as exc:  # including the time limit: Admin → Server tasks fetches the rest
        log.warning("Job %s: news images for %s stopped: %s", job_id, report.slug, type(exc).__name__)
    # For the front page and its ticker (app/briefing.py): each article's summary and short
    # headline (one small model call), and whether this report stays off other customers' front
    # pages (when only Team or Enterprise accounts asked for it).
    try:
        async with asyncio.timeout(NEWS_META_SECONDS):
            await prepare_news(store.redis, report, services.llm, report._passages)
    except Exception as exc:
        log.warning("Job %s: news headlines for %s stopped: %s", job_id, report.slug, type(exc).__name__)
    try:
        askers = {str(a) for a in {owner, *await store.job_viewers(job_id)} if a}
        if job.get("prefetch") and not askers:
            # A rival's report made ahead, nobody's yet: as private as the report it was made for
            await mark_like(store.redis, report.slug, job.get("rival_of", ""))
        else:
            await mark_private(store.redis, BillingStore(access), report.slug, askers)
        await store.redis.delete(BRIEFING)  # the front page shows the new report's news now
    except Exception:
        log.exception("Job %s: couldn't update the briefing for %s", job_id, report.slug)
    # The rivals' battlecards, made now so they open at once and the emailed PDF includes them.
    # The report is already shown as done; whatever isn't made in the job's time left is made
    # when it's opened.
    viewers = [str(a) for a in await store.job_viewers(job_id)]
    if await _wants_cards(settings, access, owner, viewers, started_by_admin):
        left = started + settings.job_timeout_seconds - 15 - time.monotonic()
        if left > 20:
            try:
                async with asyncio.timeout(left):
                    await make_cards(store, services, report)
            except TimeoutError:
                log.warning("Job %s: ran out of time making %s's battlecards", job_id, report.slug)
    # A watch's run (app/watches.py) tells its owner what changed (email, and Slack when set up)
    # instead of sending the plain report.
    watcher = owner if (await store.get_job(job_id) or {}).get("watch") else None
    await _queue_email(ctx, report.slug, [a for a in [owner, *await store.job_viewers(job_id)] if a != watcher])
    if version is not None and settings.monitor_quality and ctx.get("queue") is not None:
        try:  # quality monitoring (app/monitoring.py): its own job, so it never delays the report
            await ctx["queue"].enqueue_job("judge_report", version)
        except Exception:
            log.exception("Couldn't queue the quality check for report %s", report.slug)
    if watcher and version is not None and ctx.get("queue") is not None:
        try:
            await ctx["queue"].enqueue_job("email_changes", watcher, version)
        except Exception:
            log.exception("Couldn't queue the changes email for report %s", report.slug)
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


async def _wants_cards(
    settings: Settings, access: AccessStore, owner: str | None, viewers: list[str], by_admin: bool
) -> bool:
    """Battlecards are made ahead for a report someone who may open them asked for: a Pro (or
    higher) account, the admin, or anyone in an open app (no accounts)."""
    if not settings.prepare_battlecards:
        return False
    if by_admin or owner == "admin" or not access.required:
        return True
    billing = BillingStore(access)
    for account in {owner, *viewers} - {None, "guest", "admin"}:
        if (await billing.state(str(account))).plan != "starter":
            return True
    return False


async def _queue_email(ctx: dict[str, Any], slug: str, accounts: list[str | None]) -> None:
    """Queues the PDF email for the signed-in accounts that asked for this run (if any)."""
    settings: Settings = ctx["settings"]
    queue = ctx.get("queue")
    wanted = sorted({a for a in accounts if a and wants_email(a)})
    if queue is None or not wanted or not settings.email_enabled or not settings.email_reports:
        return
    try:
        await queue.enqueue_job("email_report", slug, wanted)
    except Exception:
        log.exception("Couldn't queue the email for report %s", slug)  # the report itself is fine


def _duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes and rest else f"{minutes} min" if minutes else f"{rest} s"


async def startup(ctx: dict[str, Any]) -> None:
    await _setup(ctx)
    await catch_up_archive(ctx)


async def _setup(ctx: dict[str, Any]) -> None:
    settings = get_settings()
    init_error_tracking(settings, "worker")
    ctx["queue"] = ctx.get("redis")  # arq's own pool, for queueing follow-up jobs; "redis" is ours below
    ctx["mailer"] = ResendMailer(settings) if settings.email_enabled else None
    ctx["settings"] = settings
    ctx["services"] = build_services(settings)
    # A report's article has a model of its own (ARTICLE_MODEL, app/articles.py)
    ctx["article_llm"] = OpenAILLM(settings, settings.article_model) if settings.article_model else None
    ctx["redis"] = Redis.from_url(settings.redis_url, decode_responses=True)
    ctx["store"] = Store(ctx["redis"], settings)
    ctx["archive"] = ReportArchive(settings.archive_path) if settings.archive_path else None


async def catch_up_archive(ctx: dict[str, Any]) -> None:
    """Archives whatever the cache holds that isn't archived yet (reports from before the
    archive existed, or made while it couldn't be written). Already archived: skipped."""
    archive: ReportArchive | None = ctx.get("archive")
    if archive is None:
        return
    try:
        cached = await ctx["store"].cached_reports()
        added = await archive.add_all(cached)
        log.info("Archive: %d new report versions from the cache", added)
        await _catch_up_histories(ctx, archive, cached)
    except Exception:
        log.exception("Couldn't catch up the report archive")


async def _catch_up_histories(ctx: dict[str, Any], archive: ReportArchive, cached: list[Any]) -> None:
    """Puts the cached version of every report in an account's library into that account's
    history (for reports from before account histories existed). Already there: no change."""
    store: Store = ctx["store"]
    access = AccessStore(store.redis, ctx["settings"])
    ids = await archive.version_ids(cached)
    by_slug = {r.slug: r for r in cached}
    async for key in store.redis.scan_iter(match="compete:access:account:*:library", count=200):
        account = key.removeprefix("compete:access:account:").removesuffix(":library")
        versions: dict[int, float] = {}
        for slug in await access.library(account):
            resolved = await store.resolve(slug)
            report = by_slug.get(resolved) if resolved else None
            if report and (i := ids.get((report.slug, report.generated_at.astimezone(UTC).isoformat()))):
                versions[i] = report.generated_at.timestamp()
        await access.add_versions(account, versions)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["redis"].aclose()


_settings = get_settings()


class WorkerSettings:
    functions: ClassVar = [
        generate_report,
        email_report,
        email_changes,
        slack_report,  # a finished report in the Slack of each account that asked (app/watches.py)
        # An admin task can take longer than a report (an eval run is a few reports): up to an hour.
        func(run_admin_task, timeout=3600, max_tries=1),
        judge_report,
        func(write_article, timeout=300, max_tries=1),  # a report's article (app/articles.py)
    ]
    cron_jobs: ClassVar = [
        cron(run_due_watches, minute=7, run_at_startup=False),  # hourly
        cron(nightly_backup, hour=3, minute=17, run_at_startup=False),  # 03:17 UTC
    ]
    on_startup = startup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = _settings.max_concurrent_jobs
    job_timeout = _settings.job_timeout_seconds
    max_tries = 1  # a retry would spend the API budget again; the user can resubmit
    keep_result = 3600
    # The API's /api/health reports the worker down if this key expires.
    health_check_interval = 10


class RivalsWorkerSettings:
    """Rivals' reports made ahead (app/rival_prefetch.py), on a queue of their own so they never
    hold up anyone's report: `arq app.worker.RivalsWorkerSettings`, in its own container. Its
    follow-up jobs (the email, Slack, the quality check) go on its own queue too, so it runs them."""

    queue_name = RIVALS_QUEUE
    functions: ClassVar = [generate_report, email_report, slack_report, judge_report]
    on_startup = _setup
    on_shutdown = shutdown
    redis_settings = RedisSettings.from_dsn(_settings.redis_url)
    max_jobs = _settings.rival_jobs
    job_timeout = _settings.job_timeout_seconds
    max_tries = 1
    keep_result = 3600
    health_check_interval = 10
