"""arq worker: runs report jobs and streams their progress into Redis.

arq app.worker.WorkerSettings
"""

import asyncio
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

from arq import cron
from arq.connections import RedisSettings
from arq.worker import func
from redis.asyncio import Redis
from redis.exceptions import WatchError

from app.access import KEY, AccessStore, count_held
from app.account_delete import resume_deletions
from app.admin_reports import IPS, OWNERS
from app.admin_tasks import run_admin_task
from app.archive import ReportArchive, archive_safely
from app.articles import write_article
from app.backup import nightly_backup
from app.battlecards import make_cards
from app.billing import BillingStore, maintain_usage
from app.briefing import SHARED as BRIEFING
from app.briefing import mark_private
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
from app.schemas import ProgressEvent, Report
from app.store import PREFIX, Store, ViewersChanged, start_release_beat
from app.visitors import DAILY_HOUR, daily_summary
from app.watches import email_changes, run_due_watches, slack_report, slack_webhook, watch_finished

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
    store: Store = ctx["store"]
    if not await store.start_job(job_id):
        return None
    try:
        return await _run_report(ctx, job_id, company, input_slug, website, competitors, usual)
    except (Exception, asyncio.CancelledError) as exc:
        log.exception("Job %s interrupted", job_id)
        if not await _recover_saved(ctx, job_id):
            await store.finish_job(
                job_id,
                "failed",
                {"kind": "internal", "message": "The report could not be completed. Please try again."},
            )
            await _watch_failed(store, ctx["settings"], job_id, input_slug)
        if isinstance(exc, asyncio.CancelledError):
            raise
        return (await store.get_job(job_id) or {}).get("slug")


async def _watch_failed(store: Store, settings: Settings, job_id: str, slug: str) -> None:
    """Each watch waiting on a run that failed is retried sooner than its usual interval (app/watches.py)."""
    job = await store.get_job(job_id) or {}
    watchers = await store.job_watchers(job_id)
    if job.get("watch") and job.get("owner") and job["owner"] not in watchers:
        watchers[job["owner"]] = slug
    access = AccessStore(store.redis, settings)
    for account, watched in watchers.items():
        await watch_finished(access, account, watched, ok=False)


async def reconcile_jobs(ctx: dict[str, Any]) -> None:
    """Recover interrupted submissions and worker exits. Keep receipts until settlement."""
    store: Store = ctx["store"]
    redis = store.redis
    async for key in redis.scan_iter(match=f"{PREFIX}inflight:*"):
        job_id = await redis.get(key)
        if not job_id:
            continue
        job = await store.get_job(job_id)
        if not job:
            continue
        started = datetime.fromisoformat(job.get("started_at", job["created_at"]))
        if (datetime.now(UTC) - started).total_seconds() < 120:
            continue
        if await redis.exists(f"arq:in-progress:{job_id}"):
            continue
        if await redis.exists(f"arq:job:{job_id}") and not await redis.exists(f"arq:result:{job_id}"):
            continue
        if await _recover_saved(ctx, job_id):
            continue
        await store.finish_job(
            job_id,
            "failed",
            {"kind": "internal", "message": "The worker was interrupted. Please retry."},
            queued_only=job["status"] == "queued",
        )


async def _recover_saved(ctx: dict[str, Any], job_id: str) -> bool:
    """Resume the idempotent delivery of a version published before an interruption."""
    store: Store = ctx["store"]
    job = await store.get_job(job_id)
    if not job or job["status"] in ("done", "failed"):
        return True
    if not job.get("saved_slug"):
        return False
    report = await store.get_report(job["saved_slug"])
    if not report or report.generated_at.isoformat() != job["saved_at"]:
        return False
    archive: ReportArchive | None = ctx.get("archive")
    version = await archive.version_id(report) if archive else None
    await _finalize(store, job_id, report, version)
    return True


async def _finalize(store: Store, job_id: str, report: Report, version: int | None) -> tuple[str | None, set[str]]:
    job = await store.get_job(job_id) or {}
    owner = job.get("owner")
    viewers_set = await store.job_viewers(job_id)
    if owner:
        if not await _deliver(store, owner, True, report, version, job.get("ip", "")):
            owner = None
    elif version is not None and job.get("ip"):
        await store.redis.hset(IPS, str(version), job["ip"])  # type: ignore[misc]
    delivered = set()
    seen: set[str] = set()
    # Registration closes with the job: a viewer who joins while it's being finished makes the
    # finish fail (ViewersChanged) and is delivered to before it's tried again.
    while True:
        for viewer in viewers_set - seen:
            if viewer != owner and await _deliver(store, viewer, False, report, version, ""):
                delivered.add(viewer)
        seen |= viewers_set
        try:
            await store.finish_job(job_id, "done", {"slug": report.slug}, viewers=seen, slug=report.slug)
            return owner, delivered
        except ViewersChanged as late:
            viewers_set = seen | late.joined


async def _deliver(store: Store, account: str, owner: bool, report: Report, version: int | None, ip: str) -> bool:
    """Write one recipient's history and creator metadata atomically with the deletion check."""
    redis: Any = store.redis
    pending = f"{KEY}deletions"
    deleted = f"{KEY}deleted:{account}"
    key = f"{KEY}account:{account}"
    at = report.generated_at
    # The run, for usage by person (app/teams.py): one event a version made, under whoever paid
    # for it then, and never changed by a later refresh or a change of team.
    run_log = run = None
    if owner:
        payer = await BillingStore(AccessStore(store.redis, store.settings)).payer(account)
        run_log = f"{KEY}runs:{payer}:{at.astimezone(UTC):%Y-%m}"
        run = json.dumps({"actor": account, "payer": payer, "slug": report.slug, "version": version}, sort_keys=True)
    while True:
        try:
            async with redis.pipeline() as pipe:
                await pipe.watch(pending, deleted)
                if await pipe.sismember(pending, account) or await pipe.exists(deleted):
                    return False
                pipe.multi()
                pipe.zadd(f"{key}:library", {report.slug: at.timestamp()})
                if version is not None:
                    pipe.zadd(f"{key}:versions", {str(version): at.timestamp()})
                    if owner:
                        pipe.hset(OWNERS, str(version), account)
                        if ip:
                            pipe.hset(IPS, str(version), ip)
                if owner:
                    pipe.zadd(f"{key}:reports", {report.slug: at.timestamp()})
                    if run_log and run:
                        pipe.zadd(run_log, {run: at.timestamp()})  # the same version twice: one event
                    pipe.hsetnx(key, "first_seen", at.isoformat())
                    pipe.hset(key, "last_seen", at.isoformat())
                done = await pipe.execute()
                if version is not None and done[1]:  # new to this history: one more holds it
                    await count_held(store.redis, [str(version)])
                return True
        except WatchError:
            continue


async def _run_report(
    ctx: dict[str, Any],
    job_id: str,
    company: str,
    input_slug: str,
    website: str | None = None,
    competitors: list[str] | None = None,
    usual: bool = False,
) -> str | None:
    """Run one job. The outer handler recovers interruptions during publication."""
    store: Store = ctx["store"]
    settings: Settings = ctx["settings"]
    services: Services = ctx["services"]

    started = time.monotonic()
    # A rival's report (asked for from another report's rival card: app/rival_reports.py) starts
    # from the research that report's run did (app/pipeline/evidence.py)
    rival_of = (await store.get_job(job_id) or {}).get("rival_of")

    step = "plan"  # the step running now, for a timeout's message

    async def on_event(event: ProgressEvent) -> None:
        nonlocal step
        if event.status == "started":
            step = event.step
        await store.add_event(job_id, "progress", event)

    async def fail(error: PipelineError) -> None:
        payload = error.payload()
        await store.finish_job(job_id, "failed", payload, error=error.message)
        await _watch_failed(store, settings, job_id, input_slug)
        try:
            day = f"{PREFIX}metrics:failures:{datetime.now(UTC):%Y-%m-%d}"
            await store.redis.hincrby(
                day, f"{error.step or 'unknown'}|{error.kind or 'unknown'}|{error.service or ''}", 1
            )  # type: ignore[misc]
            await store.redis.expire(day, 90 * 86400)
        except Exception:
            log.exception("Could not record failure metric")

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
    replaced = await store.save_report(
        report, input_slug=input_slug, replace_featured=started_by_admin, pending_privacy=True, job_id=job_id
    )
    # The permanent record (never expires or changes). A failure here is logged, not raised.
    version = await archive_safely(ctx.get("archive"), report, requested_as=input_slug, replaces_slug=replaced)
    access = AccessStore(store.redis, settings)
    job = await store.get_job(job_id) or {}
    owner, delivered = await _finalize(store, job_id, report, version)
    # In the Slack of everyone who asked for it (when they've set a webhook), saying who asked: as
    # soon as it's done, not after the battlecards below. A watch's run posts what changed through
    # email_changes instead.
    if version is not None and ctx.get("queue") is not None:
        watching = set(await store.job_watchers(job_id)) | ({owner} if job.get("watch") and owner else set())
        for account in sorted({str(a) for a in {owner, *delivered} if a} - watching):
            try:
                if await slack_webhook(access, account):
                    await ctx["queue"].enqueue_job("slack_report", account, version)
            except Exception:
                log.exception("Couldn't queue the Slack message for report %s", report.slug)
    # The follow-ups that must happen go on the queue now, before the optional work below: the
    # email, the quality check and a watch's changes email are jobs of their own, so a job that
    # runs out of time making pictures or battlecards never loses them. The email waits until
    # that work's own budget has passed, so its PDF still includes what was made.
    viewers = sorted(delivered)
    cards = await _wants_cards(settings, access, owner, viewers, started_by_admin)
    cards_left = (
        started + settings.job_timeout_seconds - 15 - time.monotonic() - NEWS_IMAGES_SECONDS - NEWS_META_SECONDS
    )
    enrich_for = NEWS_IMAGES_SECONDS + NEWS_META_SECONDS + (max(0.0, cards_left) if cards else 0)
    # Each watch waiting on this run (its own, or one that joined it) is told what changed
    # (email, and Slack when set up) instead of getting the plain report.
    watchers = await store.job_watchers(job_id)
    if job.get("watch") and owner and owner not in watchers:
        watchers[owner] = input_slug
    await _queue_email(ctx, report.slug, [a for a in [owner, *delivered] if a not in watchers], version, enrich_for)
    if version is not None and settings.monitor_quality and ctx.get("queue") is not None:
        try:  # quality monitoring (app/monitoring.py): its own job, so it never delays the report
            await ctx["queue"].enqueue_job("judge_report", version)
        except Exception:
            log.exception("Couldn't queue the quality check for report %s", report.slug)
    for watcher, watched in sorted(watchers.items()):
        if version is not None and ctx.get("queue") is not None:
            try:
                await ctx["queue"].enqueue_job("email_changes", watcher, version)
            except Exception:
                log.exception("Couldn't queue the changes email for report %s", report.slug)
        await watch_finished(access, watcher, watched, ok=True)

    # Optional enrichment, each part under its own time limit.
    # The news articles' thumbnails (app/news_images.py): after the report is shown as done, so
    # they never delay it. Until then, and for an article without one, the page shows the
    # outlet's icon.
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
        askers = {str(a) for a in {owner, *delivered} if a}
        if owner or started_by_admin or not access.required:
            await mark_private(store.redis, BillingStore(access), report.slug, askers, report=report)
        await store.redis.delete(BRIEFING)  # the front page shows the new report's news now
    except Exception:
        log.exception("Job %s: couldn't update the briefing for %s", job_id, report.slug)
    # The rivals' battlecards, made now so they open at once and the emailed PDF includes them.
    # The report is already shown as done; whatever isn't made in the job's time left is made
    # when it's opened.
    if cards:
        left = started + settings.job_timeout_seconds - 15 - time.monotonic()
        if left > 20:
            try:
                async with asyncio.timeout(left):
                    await make_cards(store, services, report)
            except TimeoutError:
                log.warning("Job %s: ran out of time making %s's battlecards", job_id, report.slug)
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


async def _queue_email(
    ctx: dict[str, Any], slug: str, accounts: list[str | None], version: int | None = None, defer: float = 0
) -> None:
    """Queues the PDF email for the signed-in accounts that asked for this run (if any): for
    this run's `version`, so a refresh before it's sent never swaps in another. `defer`: run it
    after the optional enrichment (news pictures, battlecards), so its PDF includes them."""
    settings: Settings = ctx["settings"]
    queue = ctx.get("queue")
    wanted = sorted({a for a in accounts if a and wants_email(a)})
    if queue is None or not wanted or not settings.email_enabled or not settings.email_reports:
        return
    try:
        args: tuple[Any, ...] = (slug, wanted) if version is None else (slug, wanted, version)
        if defer > 0:
            await queue.enqueue_job("email_report", *args, _defer_by=timedelta(seconds=defer))
        else:
            await queue.enqueue_job("email_report", *args)
    except Exception:
        log.exception("Couldn't queue the email for report %s", slug)  # the report itself is fine


def _duration(seconds: float) -> str:
    minutes, rest = divmod(round(seconds), 60)
    return f"{minutes} min {rest} s" if minutes and rest else f"{minutes} min" if minutes else f"{rest} s"


async def startup(ctx: dict[str, Any]) -> None:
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
    ctx["release_beat"] = start_release_beat(ctx["store"], "arq:queue", settings.app_version)
    await catch_up_archive(ctx)
    await build_indexes(ctx)


INDEXES_BUILT = f"{KEY}indexes:v1"


async def build_indexes(ctx: dict[str, Any]) -> None:
    """Once: the indexes later writes keep up to date, for what was written before them: who
    created each version (OWNERS), how many histories hold each (VERSIONS_HELD), and the old
    names that lead to each report (Store.names_of). Then the admin's views and access checks
    read those instead of every account's lists."""
    from app.access import VERSIONS_HELD

    store: Store = ctx["store"]
    redis = store.redis
    if not await redis.set(INDEXES_BUILT, "building", nx=True, ex=3600):
        return  # built (or being built by another worker)
    try:
        await store.index_names()
        held: dict[str, int] = {}
        async for key in redis.scan_iter(match=f"{KEY}account:*:versions", count=500):
            for v in await redis.zrange(key, 0, -1):
                held[v] = held.get(v, 0) + 1
        pipe = redis.pipeline()
        pipe.delete(VERSIONS_HELD)
        if held:
            pipe.hset(VERSIONS_HELD, mapping={k: str(n) for k, n in held.items()})
        await pipe.execute()
        archive: ReportArchive | None = ctx.get("archive")
        if archive is not None:
            from app.admin_reports import backfill_owners

            await backfill_owners(redis, archive.path)
        await redis.set(INDEXES_BUILT, "1")  # for good
    except Exception:
        await redis.delete(INDEXES_BUILT)  # the next start tries again
        log.exception("Couldn't build the report indexes")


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
        # Only the account's own library: a teammate's reports are shared when read (the team's
        # circle), never copied into this person's history, which outlasts leaving the team.
        own: list[str] = await store.redis.zrange(key, 0, -1)
        for slug in own:
            resolved = await store.resolve(slug)
            report = by_slug.get(resolved) if resolved else None
            if report and (i := ids.get((report.slug, report.generated_at.astimezone(UTC).isoformat()))):
                versions[i] = report.generated_at.timestamp()
        await access.add_versions(account, versions)


async def shutdown(ctx: dict[str, Any]) -> None:
    if beat := ctx.get("release_beat"):
        beat.cancel()
    if services := ctx.get("services"):
        await services.aclose()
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
        cron(reconcile_jobs, minute=set(range(60)), run_at_startup=True),
        cron(resume_deletions, minute=set(range(0, 60, 5)), run_at_startup=True),
        cron(run_due_watches, minute=7, run_at_startup=False),  # hourly
        cron(maintain_usage, hour=2, minute=0, run_at_startup=True),
        cron(nightly_backup, hour=3, minute=17, run_at_startup=False),  # 03:17 UTC
        cron(daily_summary, hour=DAILY_HOUR, minute=5, run_at_startup=False),  # the admin's Slack (app/visitors.py)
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
