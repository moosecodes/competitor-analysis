"""HTTP API. The pipeline never runs here: requests are answered from the cache or queued for the worker."""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any, Literal, Protocol

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel

from app.access import (
    ADMIN_ONLY,
    VIEW_EVERY_SECONDS,
    AccessGate,
    AccessStore,
    account_of,
    anonymous,
    forget_access_codes,
    session_of,
    viewer_of,
)
from app.access import router as access_router
from app.account_delete import router as account_delete_router
from app.accounts import router as accounts_router
from app.admin_evals import router as admin_evals_router
from app.admin_metrics import router as admin_metrics_router
from app.admin_reports import router as admin_reports_router
from app.admin_tasks import router as admin_tasks_router
from app.admin_users import router as admin_users_router
from app.apikeys import router as keys_router
from app.archive import ArchiveReader
from app.archive_api import router as archive_router
from app.articles import router as articles_router
from app.ask import router as ask_router
from app.battlecards import router as battlecards_router
from app.billing import router as billing_router
from app.board_deck import router as board_deck_router
from app.brief import router as brief_router
from app.briefing import front_page_router
from app.briefing import router as briefing_router
from app.company_facts import router as facts_router
from app.competitors import router as competitors_router
from app.config import Settings, get_settings
from app.error_tracking import browser_config, init_error_tracking
from app.error_tracking import router as errors_router
from app.favicons import router as favicons_router
from app.free_tier import FREE_RIVALS, ProgressFilter, limit_report, trims_for
from app.google_auth import router as google_router
from app.history_api import router as history_router
from app.mailer import Mailer, ResendMailer
from app.news_images import router as news_images_router
from app.passwords import BreachChecker, HibpChecker
from app.plans import router as plans_router
from app.public_api import router as public_api_router
from app.quality import router as quality_router
from app.report_excel import router as report_excel_router
from app.report_files import pdf_filename, report_pdf_bytes
from app.reports import NOT_AVAILABLE, ReportRequest, start_report
from app.rival_reports import router as rival_reports_router
from app.schemas import QuotaExceeded, Report, ReportSummary
from app.seo import router as seo_router
from app.shares import router as shares_router
from app.signals.api import admin_router as signals_admin_router
from app.signals.api import router as signals_router
from app.store import Store
from app.stripe_billing import StripeClient
from app.stripe_billing import router as stripe_router
from app.teams import router as teams_router
from app.visitors import router as visitors_router
from app.visitors import store_of
from app.watches import alerts_router
from app.watches import router as watches_router
from app.your_company import router as your_company_router

log = logging.getLogger("compete.api")

SSE_BLOCK_MS = 15_000  # keep-alive comment at least this often
SSE_MAX_SECONDS = 15 * 60  # a stream never outlives a job by much


class JobQueue(Protocol):
    async def enqueue(
        self,
        job_id: str,
        company: str,
        input_slug: str,
        website: str | None = None,
        competitors: list[str] | None = None,
        usual: bool = False,
    ) -> None: ...

    async def enqueue_task(self, run_id: str) -> None: ...

    async def enqueue_article(self, slug: str, version: int | None = None) -> None: ...


class ArqQueue:
    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def enqueue(
        self,
        job_id: str,
        company: str,
        input_slug: str,
        website: str | None = None,
        competitors: list[str] | None = None,
        usual: bool = False,
    ) -> None:
        # `usual`: the competitors are the suggestion the person kept (app/competitors.py): the
        # company's usual report, researching exactly them
        await self.pool.enqueue_job(
            "generate_report", job_id, company, input_slug, website, competitors or None, usual, _job_id=job_id
        )

    async def enqueue_task(self, run_id: str) -> None:
        """An admin task (app/admin_tasks.py)."""
        await self.pool.enqueue_job("run_admin_task", run_id, _job_id=f"task-{run_id}")

    async def enqueue_article(self, slug: str, version: int | None = None) -> None:
        """A report's article (app/articles.py), for the version the reader is waiting on."""
        await self.pool.enqueue_job("write_article", slug, version)

    async def enqueue_signals_check(self, key: str) -> None:
        """A tracked company's check, on the signals worker's own queue (app/signals/worker.py)."""
        from app.signals import SIGNALS_QUEUE

        await self.pool.enqueue_job("check_company", key, _queue_name=SIGNALS_QUEUE, _job_id=f"signals-{key}-now")


class ReportResponse(BaseModel):
    status: Literal["ready", "queued"]
    slug: str | None = None
    job_id: str | None = None


class ReportList(BaseModel):
    featured: list[ReportSummary]
    recent: list[ReportSummary]


class FeaturedRequest(BaseModel):
    featured: bool


async def recent_of(store: Store, access: AccessStore, account: str, limit: int) -> list[ReportSummary]:
    """An account's newest `limit` reports that are still served: its library read a page at a
    time (expired ones are skipped, so a page may need the next), never all of it at once."""
    page = limit * 2
    while True:
        slugs = await access.library(account, limit=page)
        found = await store.summaries_of(slugs, limit)
        if len(found) >= limit or len(slugs) < page:
            return found
        page *= 4


def create_app(
    settings: Settings | None = None,
    store: Store | None = None,
    queue: JobQueue | None = None,
    mailer: Mailer | None = None,
    breach_checker: BreachChecker | None = None,
    stripe: StripeClient | None = None,
    services: Any | None = None,
) -> FastAPI:
    """Build the app. Tests pass a store, queue, mailer and breach checker; in production the
    lifespan connects to Redis, email goes through Resend when it's set up, and new passwords
    are checked against Have I Been Pwned."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if store is not None and queue is not None:
            app.state.settings, app.state.store, app.state.queue = settings or get_settings(), store, queue
            app.state.access = AccessStore(store.redis, app.state.settings)
            app.state.mailer = mailer
            app.state.breach_checker = breach_checker
            app.state.stripe = stripe
            app.state.ai_services = services  # questions about reports (app/ask.py)
            app.state.archive_reader = (
                ArchiveReader(app.state.settings.archive_path) if app.state.settings.archive_path else None
            )
            app.state.visitors = store_of(app.state.settings)
            yield
            return

        from arq import create_pool
        from arq.connections import RedisSettings
        from redis.asyncio import Redis

        cfg = settings or get_settings()
        init_error_tracking(cfg, "api")
        redis = Redis.from_url(cfg.redis_url, decode_responses=True)
        pool = await create_pool(RedisSettings.from_dsn(cfg.redis_url))
        app.state.settings, app.state.store, app.state.queue = cfg, Store(redis, cfg), ArqQueue(pool)
        app.state.access = AccessStore(redis, cfg)
        if deleted := await forget_access_codes(redis):
            log.info("Deleted %d keys left from the access codes", deleted)
        from app.billing import migrate_to_credits

        if converted := await migrate_to_credits(redis):
            log.info("Converted %d usage and terms keys from reports to credits", converted)
        from app.briefing import recheck_privacy

        if await recheck_privacy(redis):
            log.info("The front page's privacy rule changed: every report's privacy is decided again")
        app.state.mailer = mailer or (ResendMailer(cfg) if cfg.email_enabled else None)
        app.state.breach_checker = breach_checker or HibpChecker()
        app.state.stripe = stripe or (StripeClient(cfg) if cfg.billing_enabled else None)
        app.state.archive_reader = ArchiveReader(cfg.archive_path) if cfg.archive_path else None
        app.state.visitors = store_of(cfg)  # visitors by IP (app/visitors.py)
        try:
            yield
        finally:
            # The services the API built on first use (app/ask.py), not ones it was given.
            if services is None and (built := getattr(app.state, "ai_services", None)) is not None:
                await built.aclose()
            await pool.aclose()
            await redis.aclose()

    app = FastAPI(title="Competitor Analysis", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)

    def get_store(request: Request) -> Store:
        return request.app.state.store  # type: ignore[no-any-return]

    app.add_middleware(AccessGate)
    app.include_router(access_router)
    app.include_router(errors_router)
    app.include_router(rival_reports_router)
    app.include_router(favicons_router)
    app.include_router(news_images_router)
    app.include_router(briefing_router)
    app.include_router(front_page_router)
    app.include_router(competitors_router)
    app.include_router(facts_router)
    app.include_router(shares_router)
    app.include_router(teams_router)
    app.include_router(seo_router)
    app.include_router(ask_router)
    app.include_router(quality_router)
    app.include_router(battlecards_router)
    app.include_router(admin_tasks_router)
    app.include_router(visitors_router)
    app.include_router(admin_metrics_router)
    app.include_router(admin_evals_router)
    app.include_router(signals_router)
    app.include_router(signals_admin_router)
    app.include_router(admin_reports_router)
    app.include_router(admin_users_router)
    app.include_router(articles_router)
    app.include_router(your_company_router)
    app.include_router(brief_router)
    app.include_router(board_deck_router)
    app.include_router(report_excel_router)
    app.include_router(google_router)
    app.include_router(accounts_router)
    app.include_router(archive_router)
    app.include_router(history_router)
    app.include_router(billing_router)
    app.include_router(stripe_router)
    app.include_router(account_delete_router)
    app.include_router(watches_router)
    app.include_router(alerts_router)
    app.include_router(plans_router)
    app.include_router(keys_router)
    app.include_router(public_api_router)

    @app.get("/api/meta")
    async def meta(request: Request) -> JSONResponse:
        cfg: Settings = request.app.state.settings
        return JSONResponse(
            {
                "version": cfg.app_version,
                "model": cfg.llm_model,
                "sentry": browser_config(cfg),
                # Google Analytics, for visitors who accept it (frontend/src/lib/analytics.ts)
                "analytics": {"measurement_id": cfg.ga_measurement_id} if cfg.ga_measurement_id else None,
            },
            headers={"Cache-Control": "public, max-age=300"},
        )

    @app.get("/api/health")
    async def health(request: Request) -> JSONResponse:
        s = get_store(request)
        redis_ok = await s.ping()
        release = request.app.state.settings.app_version
        # Ready only with a worker of this release: the previous release's can still be alive mid-deploy.
        worker_ok = redis_ok and await s.worker_alive(release=release)
        ok = redis_ok and worker_ok
        # The signals worker is reported, not required: reports work without it (its own release
        # is reported too, so a stale one is visible without failing the deploy).
        from app.signals import SIGNALS_QUEUE

        signals_ok = redis_ok and await s.worker_alive(SIGNALS_QUEUE)
        signals_current = signals_ok and await s.worker_alive(SIGNALS_QUEUE, release=release)
        return JSONResponse(
            {
                "status": "ok" if ok else "degraded",
                "release": release,
                "redis": redis_ok,
                "worker": worker_ok,
                "signals": signals_ok,
                "signals_release_current": signals_current,
            },
            status_code=200 if ok else 503,
        )

    @app.get("/api/reports")
    async def list_reports(request: Request) -> ReportList:
        """Featured reports are public. `recent` is the signed-in account's own reports (and its
        team's), featured ones included: the admin's too, not everyone's (that's Admin → Report
        history). An open app, with no accounts, lists every report that isn't featured."""
        s = get_store(request)
        featured = await s.summaries(featured=True, limit=12)
        if anonymous(request):
            return ReportList(featured=featured, recent=[])
        account = account_of(request)
        if request.app.state.access.required and account is not None:
            recent = await recent_of(s, request.app.state.access, account, 12)
        else:
            featured_slugs = {r.slug for r in featured}
            recent = [r for r in await s.summaries(featured=False, limit=12) if r.slug not in featured_slugs]
        if await trims_for(request, featured=False):  # a free account sees FREE_RIVALS of them (app/free_tier.py)
            recent = [r.model_copy(update={"competitors": r.competitors[:FREE_RIVALS]}) for r in recent]
        return ReportList(featured=featured, recent=recent)

    @app.get("/api/reports/{slug}")
    async def get_report(slug: str, request: Request) -> Response:
        # Old URLs keep working: an alias resolves to the report that replaced them.
        s = get_store(request)
        resolved = await s.resolve(slug)
        raw = await s.get_report_json(resolved) if resolved else None
        if raw is None or not await _may_open(request, s, resolved or slug, slug):
            # The same answer whether it doesn't exist or belongs to someone else.
            raise HTTPException(404, NOT_AVAILABLE)
        await request.app.state.access.track(
            "view_report", request, session_of(request), detail=resolved, once_per_seconds=VIEW_EVERY_SECONDS
        )
        if await trims_for(request, await s.is_featured(resolved or slug)):  # a free account (app/free_tier.py)
            raw = limit_report(Report.model_validate_json(raw)).model_dump_json()
        # no-store: who may open a report, and how much of it, depends on who is signed in.
        return Response(raw, media_type="application/json", headers={"Cache-Control": "private, no-store"})

    @app.get(
        "/api/reports/{slug}/pdf",
        response_class=Response,
        responses={200: {"content": {"application/pdf": {}}}, 404: {}},
    )
    async def get_report_pdf(slug: str, request: Request) -> Response:
        """The report as a PDF: the same file the email attaches. Who may download it is who
        may open the report."""
        s = get_store(request)
        resolved = await s.resolve(slug)
        raw = await s.get_report_json(resolved) if resolved else None
        if raw is None or not await _may_open(request, s, resolved or slug, slug):
            raise HTTPException(404, NOT_AVAILABLE)
        report = Report.model_validate_json(raw)
        if await trims_for(request, await s.is_featured(resolved or slug)):
            report = limit_report(report)
        pdf = await report_pdf_bytes(s, report)
        return Response(
            pdf,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'attachment; filename="{pdf_filename(report)}"',
                "Cache-Control": "private, no-store",  # who may download it depends on the cookie
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.put("/api/admin/reports/{slug}/featured", dependencies=ADMIN_ONLY, status_code=204, responses={404: {}})
    async def set_featured(slug: str, body: FeaturedRequest, request: Request) -> Response:
        """Admin only (the gate checks): make a report a public sample, or stop."""
        if not await get_store(request).set_featured(slug, body.featured):
            raise HTTPException(404, "There's no report with that slug.")
        from app.signals.api import feature_demo

        await feature_demo(request, slug, body.featured)  # the public demo feed tracks featured companies
        return Response(status_code=204)

    @app.post(
        "/api/reports", responses={202: {"model": ReportResponse}, 402: {"model": QuotaExceeded}, 422: {}, 429: {}}
    )
    async def create_report(body: ReportRequest, request: Request) -> JSONResponse:
        viewer = viewer_of(request)
        started = await start_report(
            request,
            body,
            owner=account_of(request),
            viewer=viewer,
            rate_key=request.client.host if request.client else "unknown",
        )
        if started.status == "rate_limited":
            return JSONResponse(
                {"detail": started.reason},
                status_code=429,
                headers={"Retry-After": str(started.retry_after_seconds)},
            )
        if started.status == "quota":  # this month's reports are used up (app/billing.py)
            return JSONResponse({"detail": started.reason, "plan": started.plan}, status_code=402)
        if started.status == "invalid":
            return JSONResponse({"detail": started.reason}, status_code=422)
        if started.status == "ready":
            return JSONResponse(ReportResponse(status="ready", slug=started.slug).model_dump(exclude_none=True))
        if started.created:
            await request.app.state.access.track("generate", request, session_of(request), detail=body.label)
        return JSONResponse(
            ReportResponse(status="queued", job_id=started.job_id).model_dump(exclude_none=True), status_code=202
        )

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request) -> dict[str, str]:
        store = get_store(request)
        job = await store.get_job(job_id)
        if job is None or not await _may_view_job(request, store, job_id, job):
            raise HTTPException(404, "Job not found or expired.")
        return {
            k: v for k, v in job.items() if k in ("status", "company", "slug", "created_at", "finished_at", "error")
        }

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(
        job_id: str,
        request: Request,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        s = get_store(request)
        job = await s.get_job(job_id)
        if job is None or not await _may_view_job(request, s, job_id, job):
            raise HTTPException(404, "Job not found or expired.")
        # A free account sees the target and FREE_RIVALS rivals' researchers (app/free_tier.py).
        progress = ProgressFilter() if await trims_for(request, featured=False) else None

        async def stream() -> AsyncIterator[str]:
            after = last_event_id or "0-0"  # replay from the start, or resume after a reconnect
            deadline = time.monotonic() + SSE_MAX_SECONDS
            yield "retry: 3000\n\n"
            if progress is not None and after != "0-0":  # resuming: learn the rivals from what came before
                for earlier in await s.read_events(job_id, "0-0", block_ms=1):
                    progress.learn(earlier.type, earlier.data)
                    if earlier.id == after:
                        break
            while time.monotonic() < deadline:
                if await request.is_disconnected():
                    return
                events = await s.read_events(job_id, after, block_ms=SSE_BLOCK_MS)
                if not events:
                    if await s.get_job(job_id) is None:
                        yield _sse("failed", json.dumps({"message": "Job expired.", "kind": "expired"}))
                        return
                    yield ": keep-alive\n\n"
                    continue
                for event in events:
                    after = event.id
                    data = progress.apply(event.type, event.data) if progress is not None else event.data
                    if data is not None:
                        yield _sse(event.type, data, event.id)
                    if event.type in ("done", "failed"):
                        return
                await asyncio.sleep(0)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    return app


async def _may_open(request: Request, store: Store, *slugs: str) -> bool:
    if any([await store.is_featured(slug) for slug in slugs]):
        return True
    if anonymous(request):
        return False
    viewer = viewer_of(request)
    if viewer is None:
        return True
    return bool(await request.app.state.access.can_open(viewer, *slugs))


async def _may_view_job(request: Request, store: Store, job_id: str, job: dict[str, str]) -> bool:
    """A signed-in account may follow jobs it started or joined; admins and open local apps may see all."""
    viewer = viewer_of(request)
    if viewer is None:
        return True
    return job.get("owner") == viewer or viewer in await store.job_viewers(job_id)


def _sse(event: str, data: str, event_id: str | None = None) -> str:
    head = f"id: {event_id}\n" if event_id else ""
    return f"{head}event: {event}\ndata: {data}\n\n"
