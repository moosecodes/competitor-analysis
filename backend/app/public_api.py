"""The public API, version 1: /api/v1/…, authenticated with an API key (app/apikeys.py).

A key sees what its account sees in the app: its own reports, any it asked for, and the
public samples. Errors are JSON: {"detail": "…"}, and a
failed job carries the same explanation the app shows (message, hint, detail, step).
"""

import json
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field

from app.access import KEY, client_of
from app.apikeys import REQUESTS_PER_MINUTE, ApiKey, keys_of
from app.billing import BillingStore
from app.reports import NOT_AVAILABLE, ReportRequest, start_report
from app.schemas import QuotaExceeded, Report, ReportSummary
from app.store import Store

router = APIRouter(prefix="/api/v1", tags=["Compete API v1"])
bearer = HTTPBearer(auto_error=False, description="An API key: `Authorization: Bearer cmp_live_…`")


class Caller:
    def __init__(self, key: ApiKey, ip: str) -> None:
        self.key = key
        self.ip = ip
        self.viewer: str = key.account


def _unauthorized(message: str) -> HTTPException:
    return HTTPException(401, message, headers={"WWW-Authenticate": 'Bearer realm="compete"'})


async def caller(
    request: Request, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]
) -> Caller:
    if credentials is None:
        raise _unauthorized("Send your API key as `Authorization: Bearer cmp_live_…`.")
    keys = keys_of(request)
    key = await keys.authenticate(credentials.credentials.strip())
    if key is None or await request.app.state.access.redis.sismember(f"{KEY}deletions", key.account):
        raise _unauthorized("That API key isn't valid. It may have been revoked.")
    if not (await BillingStore(request.app.state.access).limits(key.account)).api:
        raise HTTPException(403, "API access is part of the Pro plan. Upgrade on the pricing page to use this key.")
    allowed, retry = await keys.within_rate(key)
    if not allowed:
        raise HTTPException(
            429, f"Over {REQUESTS_PER_MINUTE} requests a minute for this key.", headers={"Retry-After": str(retry)}
        )
    ip, _ = client_of(request)
    await keys.note_use(key, ip)
    return Caller(key, ip)


Authenticated = Annotated[Caller, Depends(caller)]


async def _may_open(request: Request, who: Caller, *slugs: str) -> bool:
    store: Store = request.app.state.store
    if who.viewer is None or any([await store.is_featured(s) for s in slugs]):
        return True
    return bool(await request.app.state.access.can_open(who.viewer, *slugs))


# ------------------------------------------------------------------ models
class ReportList(BaseModel):
    reports: list[ReportSummary] = Field(description="Newest first.")


class Started(BaseModel):
    status: Literal["ready", "queued"] = Field(
        description="`ready`: the report exists, fetch it from `report_url`. `queued`: a run started (or was "
        "already running); poll `job_url` until it's `done`."
    )
    slug: str | None = None
    report_url: str | None = None
    job_id: str | None = None
    job_url: str | None = None


class Failure(BaseModel):
    message: str = Field(description="What happened.")
    kind: str = Field(description="`service`, `timeout`, `invalid_company`, `pipeline`, `rate_limited` or `internal`.")
    hint: str | None = Field(None, description="What to do about it.")
    detail: str | None = Field(None, description="The technical cause, e.g. what a provider answered.")
    step: str | None = Field(None, description="The step that failed: plan, research, review, draft or verify.")
    service: str | None = None


class Job(BaseModel):
    id: str
    status: Literal["queued", "running", "done", "failed"]
    company: str
    created_at: datetime | None = None
    finished_at: datetime | None = None
    slug: str | None = Field(None, description="When `done`.")
    report_url: str | None = Field(None, description="When `done`.")
    error: Failure | None = Field(None, description="When `failed`.")


# ------------------------------------------------------------------ endpoints
@router.get("/reports", summary="List your reports")
async def list_reports(
    request: Request, who: Authenticated, limit: Annotated[int, Query(ge=1, le=100)] = 20
) -> ReportList:
    """The reports your account generated or asked for, newest first. Public sample reports
    aren't listed but can be fetched by slug."""
    store: Store = request.app.state.store
    if who.viewer is None:
        return ReportList(reports=await store.summaries(featured=False, limit=limit))
    slugs = await request.app.state.access.library(who.viewer)
    return ReportList(reports=await store.summaries_of(slugs, limit=limit))


@router.get(
    "/reports/{slug}",
    summary="Get a report",
    response_model=Report,
    responses={404: {"description": "No such report, or not yours (the same answer either way)."}},
)
async def get_report(slug: str, request: Request, who: Authenticated) -> Response:
    """The full report: summary, findings, scores for every company on six dimensions, SWOT,
    risks, recommendations, and every source cited."""
    store: Store = request.app.state.store
    resolved = await store.resolve(slug)
    raw = await store.get_report_json(resolved) if resolved else None
    if raw is None or not await _may_open(request, who, resolved or slug, slug):
        raise HTTPException(404, NOT_AVAILABLE)
    return Response(raw, media_type="application/json", headers={"Cache-Control": "private, no-store"})


@router.post(
    "/reports",
    summary="Start a report",
    response_model=Started,
    responses={
        200: {"description": "A report for this company already exists.", "model": Started},
        202: {"description": "A run was queued (or one already running was joined).", "model": Started},
        402: {"description": "The plan's credits for this period are used up.", "model": QuotaExceeded},
        429: {"description": "Too many new reports this hour or today; see `Retry-After`."},
    },
)
async def create_report(body: ReportRequest, request: Request, who: Authenticated) -> JSONResponse:
    """Research a company, named by its official website (`{"website": "nvidia.com"}`). If a
    current report exists it's returned straight away (and added to your reports); otherwise
    a run starts, taking about a minute. New runs count against the hourly and daily limits.
    A website that isn't a company's own site fails the run (`invalid_company`)."""
    started = await start_report(
        request, body, owner=who.key.account, viewer=who.viewer, rate_key=f"apikey:{who.key.id}"
    )
    if started.status == "invalid":
        return JSONResponse({"detail": started.reason}, status_code=422)
    if started.status == "quota":
        return JSONResponse({"detail": started.reason, "plan": started.plan}, status_code=402)
    if started.status == "rate_limited":
        return JSONResponse(
            {"detail": started.reason}, status_code=429, headers={"Retry-After": str(started.retry_after_seconds)}
        )
    if started.created:
        await keys_of(request).note_report(who.key)  # the request itself was counted when authenticated
    if started.status == "ready":
        assert started.slug
        return JSONResponse(
            Started(status="ready", slug=started.slug, report_url=f"/api/v1/reports/{started.slug}").model_dump(
                exclude_none=True
            )
        )
    assert started.job_id
    return JSONResponse(
        Started(status="queued", job_id=started.job_id, job_url=f"/api/v1/jobs/{started.job_id}").model_dump(
            exclude_none=True
        ),
        status_code=202,
    )


@router.get(
    "/jobs/{job_id}",
    summary="Check a run",
    responses={404: {"description": "No such job (they're kept for an hour), or not yours."}},
)
async def get_job(job_id: str, request: Request, who: Authenticated) -> Job:
    """A run's status. Poll every few seconds until it's `done` (then fetch `report_url`) or
    `failed` (then read `error`)."""
    store: Store = request.app.state.store
    job = await store.get_job(job_id)
    mine = job is not None and (
        who.viewer is None or job.get("owner") == who.key.account or who.key.account in await store.job_viewers(job_id)
    )
    if job is None or not mine:
        raise HTTPException(404, "Job not found or expired.")
    error: dict[str, Any] | None = None
    if job["status"] == "failed":
        error = (
            json.loads(job["failure"]) if job.get("failure") else {"message": job.get("error", ""), "kind": "pipeline"}
        )
    slug = job.get("slug") or None
    return Job(
        id=job_id,
        status=job["status"],
        company=job.get("company", ""),
        created_at=job.get("created_at") or None,
        finished_at=job.get("finished_at") or None,
        slug=slug,
        report_url=f"/api/v1/reports/{slug}" if slug and job["status"] == "done" else None,
        error=Failure(**error) if error else None,
    )


@router.get("/openapi.json", include_in_schema=False)
async def openapi(request: Request) -> dict[str, Any]:
    """The API's OpenAPI description, public, for code generators and API clients."""
    spec = get_openapi(
        title="Compete API",
        version="1.0.0",
        description="Retrieve and start AI competitor-analysis reports. See /docs/api for a guide.",
        routes=router.routes,
    )
    public_url = request.app.state.settings.public_url
    if public_url:
        spec["servers"] = [{"url": public_url.rstrip("/")}]
    return spec
