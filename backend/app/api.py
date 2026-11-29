"""HTTP API. The pipeline never runs here: requests are answered from the cache or queued for the worker."""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal, Protocol

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.access import (
    VIEW_EVERY_SECONDS,
    AccessGate,
    AccessStore,
    account_key,
    anonymous,
    identity_of,
    session_of,
    viewer_of,
)
from app.access import router as access_router
from app.config import Settings, get_settings
from app.google_auth import router as google_router
from app.plans import router as plans_router
from app.schemas import ReportSummary, slugify
from app.store import Store

SSE_BLOCK_MS = 15_000  # keep-alive comment at least this often
SSE_MAX_SECONDS = 15 * 60  # a stream never outlives a job by much


class JobQueue(Protocol):
    async def enqueue(self, job_id: str, company: str, input_slug: str) -> None: ...


class ArqQueue:
    def __init__(self, pool: Any) -> None:
        self.pool = pool

    async def enqueue(self, job_id: str, company: str, input_slug: str) -> None:
        await self.pool.enqueue_job("generate_report", job_id, company, input_slug, _job_id=job_id)


class ReportRequest(BaseModel):
    company: str = Field(min_length=1, max_length=80)
    refresh: bool = False

    @field_validator("company")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = " ".join(value.split())
        if not slugify(value):
            raise ValueError("Enter a company name.")
        return value


class ReportResponse(BaseModel):
    status: Literal["ready", "queued"]
    slug: str | None = None
    job_id: str | None = None


class ReportList(BaseModel):
    featured: list[ReportSummary]
    recent: list[ReportSummary]


class FeaturedRequest(BaseModel):
    featured: bool


def create_app(
    settings: Settings | None = None,
    store: Store | None = None,
    queue: JobQueue | None = None,
) -> FastAPI:
    """Build the app. Tests pass a store and queue; in production the lifespan connects to Redis."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if store is not None and queue is not None:
            app.state.settings, app.state.store, app.state.queue = settings or get_settings(), store, queue
            app.state.access = AccessStore(store.redis, app.state.settings)
            yield
            return

        from arq import create_pool
        from arq.connections import RedisSettings
        from redis.asyncio import Redis

        cfg = settings or get_settings()
        redis = Redis.from_url(cfg.redis_url, decode_responses=True)
        pool = await create_pool(RedisSettings.from_dsn(cfg.redis_url))
        app.state.settings, app.state.store, app.state.queue = cfg, Store(redis, cfg), ArqQueue(pool)
        app.state.access = AccessStore(redis, cfg)
        try:
            yield
        finally:
            await pool.aclose()
            await redis.aclose()

    app = FastAPI(title="Competitor Analysis", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)

    def get_store(request: Request) -> Store:
        return request.app.state.store  # type: ignore[no-any-return]

    app.add_middleware(AccessGate)
    app.include_router(access_router)
    app.include_router(google_router)
    app.include_router(plans_router)

    @app.get("/api/meta")
    async def meta(request: Request) -> JSONResponse:
        cfg: Settings = request.app.state.settings
        return JSONResponse(
            {"version": cfg.app_version, "model": cfg.llm_model},
            headers={"Cache-Control": "public, max-age=300"},
        )

    @app.get("/api/health")
    async def health(request: Request) -> JSONResponse:
        s = get_store(request)
        redis_ok = await s.ping()
        worker_ok = redis_ok and await s.worker_alive()
        ok = redis_ok and worker_ok
        return JSONResponse(
            {"status": "ok" if ok else "degraded", "redis": redis_ok, "worker": worker_ok},
            status_code=200 if ok else 503,
        )

    @app.get("/api/reports")
    async def list_reports(request: Request) -> ReportList:
        """Featured reports are public; otherwise each account sees only its own (the admin, all)."""
        s, viewer = get_store(request), viewer_of(request)
        featured = await s.summaries(featured=True, limit=12)
        featured_slugs = {r.slug for r in featured}
        if anonymous(request):
            return ReportList(featured=featured, recent=[])
        if viewer is None:
            mine = await s.summaries(featured=False, limit=12)
        else:
            mine = await s.summaries_of(await request.app.state.access.library(viewer), limit=12)
        recent = [r for r in mine if r.slug not in featured_slugs]
        return ReportList(featured=featured, recent=recent)

    @app.get("/api/reports/{slug}")
    async def get_report(slug: str, request: Request) -> Response:
        # Old URLs keep working: an alias resolves to the report that replaced them.
        s = get_store(request)
        resolved = await s.resolve(slug)
        raw = await s.get_report_json(resolved) if resolved else None
        if raw is None or not await _may_open(request, s, resolved or slug, slug):
            # The same answer whether it doesn't exist or belongs to someone else.
            raise HTTPException(404, "No report for this company yet.")
        await request.app.state.access.track(
            "view_report", request, session_of(request), detail=resolved, once_per_seconds=VIEW_EVERY_SECONDS
        )
        # no-store: who may open a report depends on who is signed in.
        return Response(raw, media_type="application/json", headers={"Cache-Control": "private, no-store"})

    @app.put("/api/admin/reports/{slug}/featured", status_code=204, responses={404: {}})
    async def set_featured(slug: str, body: FeaturedRequest, request: Request) -> Response:
        """Admin only (the gate checks): make a report a public sample, or stop."""
        if not await get_store(request).set_featured(slug, body.featured):
            raise HTTPException(404, "No report for this company yet.")
        return Response(status_code=204)

    @app.post("/api/reports", responses={202: {"model": ReportResponse}, 429: {}})
    async def create_report(body: ReportRequest, request: Request) -> JSONResponse:
        s, cfg, viewer = get_store(request), request.app.state.settings, viewer_of(request)
        input_slug = slugify(body.company)

        cached_slug = await s.resolve(input_slug)
        if cached_slug:
            report = await s.get_report(cached_slug)
            # Regenerating is allowed once a report is old, when a different model wrote it, or
            # when it profiled no competitors (nothing to compare against).
            fresh_enough = (
                report is not None
                and report.stats.model == cfg.llm_model
                and any(not c.is_target for c in report.companies)
                and datetime.now(UTC) - report.generated_at < timedelta(hours=cfg.refresh_after_hours)
            )
            if not body.refresh or fresh_enough:
                # Already researched: it joins this account's reports without a new run.
                if viewer:
                    await request.app.state.access.grant(viewer, cached_slug)
                return JSONResponse(ReportResponse(status="ready", slug=cached_slug).model_dump(exclude_none=True))

        owner = account_key(session_of(request), identity_of(request)) or viewer
        job_id, created = await s.claim_job(body.company, input_slug, owner)
        if not created and viewer:
            await s.add_job_viewer(job_id, viewer)  # it'll be theirs too when it's done
        if created:
            client_ip = request.client.host if request.client else "unknown"
            limit = await s.check_and_count(client_ip)
            if not limit.allowed:
                await s.finish_job(job_id, "failed", {"message": limit.reason, "kind": "rate_limited"})
                return JSONResponse(
                    {"detail": limit.reason},
                    status_code=429,
                    headers={"Retry-After": str(limit.retry_after_seconds)},
                )
            await request.app.state.queue.enqueue(job_id, body.company, input_slug)
            await request.app.state.access.track("generate", request, session_of(request), detail=body.company)

        return JSONResponse(
            ReportResponse(status="queued", job_id=job_id).model_dump(exclude_none=True), status_code=202
        )

    @app.get("/api/jobs/{job_id}")
    async def get_job(job_id: str, request: Request) -> dict[str, str]:
        job = await get_store(request).get_job(job_id)
        if job is None:
            raise HTTPException(404, "Job not found or expired.")
        return {k: v for k, v in job.items() if k not in ("input_slug", "owner")}

    @app.get("/api/jobs/{job_id}/events")
    async def job_events(
        job_id: str,
        request: Request,
        last_event_id: Annotated[str | None, Header()] = None,
    ) -> StreamingResponse:
        s = get_store(request)
        if await s.get_job(job_id) is None:
            raise HTTPException(404, "Job not found or expired.")

        async def stream() -> AsyncIterator[str]:
            after = last_event_id or "0-0"  # replay from the start, or resume after a reconnect
            deadline = time.monotonic() + SSE_MAX_SECONDS
            yield "retry: 3000\n\n"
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
                    yield _sse(event.type, event.data, event.id)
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


def _sse(event: str, data: str, event_id: str | None = None) -> str:
    head = f"id: {event_id}\n" if event_id else ""
    return f"{head}event: {event}\ndata: {data}\n\n"
