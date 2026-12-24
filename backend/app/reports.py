"""Starting a report: shared by the app (/api/reports) and the public API (/api/v1/reports)."""

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import Request
from pydantic import BaseModel, Field, field_validator, model_validator

from app.billing import MAX_CHOSEN_RIVALS, BillingStore, quota_message
from app.competitors import usual_rivals
from app.config import Settings
from app.free_tier import is_free
from app.schemas import Report, site_key, slugify
from app.store import Store
from app.websites import INVALID as INVALID_WEBSITE
from app.websites import normalize_website

log = logging.getLogger("compete.reports")

# The same answer whether a report doesn't exist or belongs to someone else.
NOT_AVAILABLE = (
    "There's no report at this link that you can open. It may belong to another account, or it may have expired."
)


def request_identity(website: str | None, company: str | None, competitors: list[str] | None) -> str:
    """The one key a request is claimed and cached by, whoever makes it (a search, the API, a
    watch): so a watch's run and someone's search for the same company join one run."""
    base = site_key(website) if website else slugify(company or "")
    if not competitors:
        return base
    return f"{base}--vs--" + json.dumps(sorted(c.casefold() for c in competitors), separators=(",", ":"))


def _base(model: str) -> str:
    """A model's name without the reasoning effort Services.models() adds ("gpt-6 (medium)")."""
    return model.split(" (", 1)[0]


def same_writer(report: Report, settings: Settings) -> bool:
    """Whether the model that would write this report now is the one that wrote it: the
    writer's own model when one is set (stats.role_models["writer"]), else the default. A
    change of either one makes the report refreshable."""
    wrote = (report.stats.role_models or {}).get("writer") or report.stats.model
    would = settings.writer_model or settings.llm_model
    return _base(wrote) == _base(would)


class ReportRequest(BaseModel):
    website: str | None = Field(
        None,
        max_length=2000,
        description="The company's official website, e.g. nvidia.com (a full address works too). "
        "It identifies the company: names are ambiguous.",
    )
    company: str | None = Field(
        None,
        max_length=80,
        description="Only to regenerate (with refresh) a report made before reports were asked for by website.",
    )
    competitors: list[str] | None = Field(
        None,
        max_length=8,
        description='The competitors to compare against, by name (e.g. ["AMD", "Intel"]): the report '
        "profiles exactly these. As many as the plan allows: 2 on Starter, 4 on Pro and Team, 8 on Executive "
        "and Enterprise (or the agreement's). Leave it out to let "
        "the AI choose. A report on chosen competitors has a slug of its own and doesn't replace the "
        "company's usual report.",
    )
    replaces: str | None = Field(
        None,
        max_length=2000,
        description="With refresh and competitors: the slug of the report on those competitors this "
        "regenerates, so the new report takes its place and its link leads to the new one.",
    )
    rival_of: str | None = Field(
        None,
        max_length=200,
        description="The slug of a report this company is a competitor in. Free on a paid plan for whoever "
        "created that report (app/rival_reports.py); otherwise it changes nothing.",
    )
    refresh: bool = Field(
        False,
        description="Research again even though a report exists (allowed once it's a day old, made by an "
        "older model, or has no competitors). Otherwise a cached report is returned.",
    )

    @field_validator("website")
    @classmethod
    def _website(cls, value: str | None) -> str | None:
        return normalize_website(value) if value is not None else None

    @field_validator("competitors")
    @classmethod
    def _rivals(cls, value: list[str] | None) -> list[str] | None:
        if not value:
            return None
        names: dict[str, str] = {}
        for raw in value:
            name = " ".join(raw.split())
            if len(name) > 80:
                raise ValueError("A competitor's name can be at most 80 characters.")
            if any(ch.isalnum() for ch in name):
                names.setdefault(name.casefold(), name)  # each once, as first typed
        return list(names.values()) or None

    @field_validator("company")
    @classmethod
    def _clean(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = " ".join(value.split())
        if not slugify(value):
            raise ValueError(INVALID_WEBSITE)
        return value

    @model_validator(mode="after")
    def _named(self) -> "ReportRequest":
        if not self.website and not (self.company and self.refresh):
            raise ValueError(INVALID_WEBSITE)
        return self

    @property
    def label(self) -> str:
        """What the run is called until the planner names the company."""
        return self.website or self.company or ""

    @property
    def input_slug(self) -> str:
        """What the cache knows this request by. Chosen rivals make it a request of its own, the
        same whatever order they were typed in."""
        return request_identity(self.website, self.company, self.competitors)


@dataclass
class Started:
    status: Literal["ready", "queued", "rate_limited", "quota", "invalid"]
    slug: str | None = None
    job_id: str | None = None
    reason: str | None = None
    retry_after_seconds: int | None = None
    created: bool = False  # a new run was queued (not joined, not cached)
    plan: str | None = None  # with "quota": the plan whose monthly allowance is used up


async def _add_to_history(request: Request, account: str, report: Report | None) -> None:
    """The cached version an account just got goes into its report history too."""
    reader = getattr(request.app.state, "archive_reader", None)
    if reader is None or report is None:
        return
    try:
        version = await asyncio.to_thread(reader.version_id, report)
    except Exception:
        log.exception("Couldn't look up report %s in the archive", report.slug)
        return
    if version is not None:
        await request.app.state.access.add_versions(account, {version: report.generated_at.timestamp()})


async def _comparison(store: Store, body: ReportRequest) -> str | None:
    """The slug of the comparison `body.replaces` names, when it's on the same website and
    exactly the same rivals as `body` (so a regeneration can take its place); else None."""
    slug = await store.resolve(body.replaces or "")
    report = await store.get_report(slug) if slug else None
    if report is None or not report.chosen_competitors or report.website != body.website:
        return None
    names = sorted(c.casefold() for c in report.chosen_competitors)
    return slug if names == sorted(c.casefold() for c in body.competitors or []) else None


async def _is_rival(store: Store, rival_of: str, website: str | None) -> bool:
    from app.rival_reports import rival_websites

    slug = await store.resolve(rival_of)
    report = await store.get_report(slug) if slug else None
    return report is not None and website in rival_websites(report)


async def start_report(
    request: Request,
    body: ReportRequest,
    *,
    owner: str | None,
    viewer: str | None,
    rate_key: str,
    _retried: bool = False,
) -> Started:
    """Open a cached report or queue a new run.

    `owner` is credited with a new report; `viewer` (None: sees everything, e.g. the admin)
    gets access to a cached one, or to a running job's report when it finishes. `rate_key`
    is what the per-client hourly limit counts against (an IP, or an API key).
    """
    store: Store = request.app.state.store
    settings = request.app.state.settings
    input_slug, refresh = body.input_slug, body.refresh
    # A rival's report for whoever created the report it's a rival in: free on a paid plan.
    free = False
    if owner and body.rival_of and not body.competitors:
        from app.rival_reports import free_rival

        free = await free_rival(request, store, owner, body.rival_of, body.website)

    if body.competitors:
        # The plan (and any custom terms) says how many: 2 on Starter, 4 on Pro and Team, 8 on
        # Enterprise (app/billing.py). The admin and an open app: the most any report compares.
        if owner is not None:  # the admin too: new runs go on the admin's own account's plan
            most = (await BillingStore(request.app.state.access).limits(owner)).rivals
        else:
            most = MAX_CHOSEN_RIVALS
        if len(body.competitors) > most:
            starter = owner is not None and await is_free(owner, request.app.state.access)
            more = " Upgrade to Pro to compare against up to 4." if starter else ""
            return Started("invalid", reason=f"Choose at most {most} competitors.{more}")

    # Regenerating a comparison: what was asked for first may have named its rivals differently
    # (the chooser sends "AMD (amd.com)", the report keeps "Advanced Micro Devices"), so the new
    # run is told which report it replaces: the same website and rivals, or it's a new request.
    regenerates = await _comparison(store, body) if refresh and body.replaces and body.competitors else None
    if regenerates:
        input_slug = regenerates
    # The suggestion kept (app/competitors.py): the company's usual report, not a comparison of
    # its own, researching exactly the suggested rivals.
    usual = (
        await usual_rivals(request, body.website, body.competitors, most)
        if body.competitors and not regenerates
        else None
    )
    if usual:
        input_slug = site_key(body.website or "")

    cached_slug = (
        await store.resolve_site(body.website)
        if body.website and (usual or not body.competitors)
        else await store.resolve(input_slug)
    )
    if body.website and body.competitors and not cached_slug and not usual:
        # Read an old comparison only if the stored site and complete rival list agree.
        legacy = slugify(body.website) + "--vs--" + "-".join(sorted(slugify(c) for c in body.competitors))
        cached_slug = await _comparison(store, body.model_copy(update={"replaces": legacy}))
    if not body.website and not cached_slug:
        # A name alone only regenerates a report that exists; new reports need the website.
        return Started("invalid", reason=INVALID_WEBSITE)
    if cached_slug:
        report = await store.get_report(cached_slug)
        # Regenerating is allowed once a report is old, when a different model wrote it (the
        # default model, or the writer's own, WRITER_MODEL: whichever wrote the report's text), or
        # when it profiled no competitors (nothing to compare against); the admin may any time.
        from app.access import session_of

        session = session_of(request)
        fresh_enough = (
            not (session is not None and session.role == "admin")
            and report is not None
            and same_writer(report, settings)
            and any(not c.is_target for c in report.companies)
            and datetime.now(UTC) - report.generated_at < timedelta(hours=settings.refresh_after_hours)
        )
        if not refresh or fresh_enough:
            # Already researched: it joins this account's reports without a new run. Owning it
            # costs one report from the allowance, like making it would, unless the account (or
            # its team) can open it already, or it's a public sample; the admin, nothing.
            if viewer:
                access = request.app.state.access
                if (
                    owner
                    and not free
                    and not await access.can_open(viewer, cached_slug)
                    and not await store.is_featured(cached_slug)
                ):
                    billing = BillingStore(access)
                    allowed, _, limits = await billing.charge(owner, report=cached_slug)
                    if not allowed:
                        plan = (await billing.state(owner)).plan
                        return Started("quota", reason=quota_message(plan, limits, settings=settings), plan=plan)
                await access.grant(viewer, cached_slug)
                await _add_to_history(request, viewer, report)
            return Started("ready", slug=cached_slug)

    job_id, created = await store.claim_job(body.label, input_slug, owner)
    receipt = None
    if not created and viewer:
        # Joining a run already going costs what opening the finished report would: a report's
        # credits, unless the account (or its team) can open this company's report already,
        # it's a public sample or a free rival report. Refunded if the run fails.
        current = await store.resolve(input_slug)
        exempt = (
            owner is None
            or free
            or viewer in await store.job_viewers(job_id)  # joined already: once
            or (
                current is not None
                and (await store.is_featured(current) or await request.app.state.access.can_open(viewer, current))
            )
        )
        if not exempt and owner:
            billing = BillingStore(request.app.state.access)
            allowed, receipt, limits = await billing.charge_to_join(owner)
            if not allowed:
                plan = (await billing.state(owner)).plan
                return Started("quota", reason=quota_message(plan, limits, settings=settings), plan=plan)
    if not created and viewer and not await store.add_job_viewer(job_id, viewer, receipt):  # theirs when done
        if receipt:
            await BillingStore(request.app.state.access).refund_receipt(receipt)  # it ended: charged on the retry
        # It ended just now. Asked again, once: a finished report then opens like any other (the
        # same access and charge), and one that failed starts a new run.
        if not _retried:
            return await start_report(request, body, owner=owner, viewer=viewer, rate_key=rate_key, _retried=True)
        return Started("rate_limited", reason="That report just finished. Try again.", retry_after_seconds=2)
    if created:
        # Where it was asked for from, kept with the version it makes (Admin → All reports).
        await store.note_job(job_id, ip=request.client.host if request.client else "unknown")
        billing = BillingStore(request.app.state.access)
        per_hour = None
        if owner and not free:  # the account's allowance (app/billing.py); refunded if the run fails
            allowed, _, limits = await billing.charge(owner, job=store.job_key(job_id))
            if not allowed:
                plan = (await billing.state(owner)).plan
                reason = quota_message(plan, limits, settings=settings)
                await store.finish_job(job_id, "failed", {"message": reason, "kind": "quota"})
                return Started("quota", reason=reason, plan=plan)
            per_hour = limits.per_hour  # Team and Enterprise start more an hour
        limit = await store.check_and_count(rate_key, per_hour)
        if not limit.allowed:
            await store.finish_job(job_id, "failed", {"message": limit.reason, "kind": "rate_limited"})
            return Started("rate_limited", reason=limit.reason, retry_after_seconds=limit.retry_after_seconds)
        if viewer is None:  # the admin (or an open app): this run may replace a featured sample
            await store.set_job(job_id, "queued", admin="1")
        if body.rival_of and not body.competitors and await _is_rival(store, body.rival_of, body.website):
            # It starts from the research that report's run did (app/pipeline/evidence.py)
            await store.note_job(job_id, rival_of=body.rival_of)
        try:
            await request.app.state.queue.enqueue(
                job_id, body.label, input_slug, body.website, usual or body.competitors, usual=bool(usual)
            )
        except Exception:
            # An acknowledgement can be lost after Redis accepted the job.
            if not await store.reject_submission(job_id):
                return Started("queued", job_id=job_id, created=True)
            from fastapi import HTTPException

            raise HTTPException(503, "Could not queue the report. Please try again.") from None
        from app.access import session_of
        from app.visitors import report_asked

        session = session_of(request)
        who = (session.label or session.identity.email) if session else (owner or "Someone not signed in")
        await report_asked(
            request, body.label, body.website, who, list(body.competitors or []), bool(refresh or body.replaces)
        )
    return Started("queued", job_id=job_id, created=created)
