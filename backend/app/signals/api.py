"""Tracking companies, and their signals (app/signals/).

  GET    /api/tracked                  the companies you (and your team) track, with what's checked
  PUT    /api/tracked  {report, company}   track one of a report's companies; Pro and up
  DELETE /api/tracked/{key}            stop tracking
  GET    /api/signals?company=&min_score=&before=&limit=   the feed, newest first
  GET|PUT /api/signals/settings        your digest (weekly, daily, off) and Slack threshold
  GET    /api/reports/{slug}/signals   recent signals for a report's companies that you track
  GET    /api/signals/demo             public: the featured companies' latest signals

A company is tracked from a report you can open, and only a company that report profiles:
its probes come from that report's own sources (app/signals/probes.py), never from the
request. A team's members share what they track, and the plan's limit counts them together
(like watches). Tracking queues a first check on the signals worker, which takes each
source's baseline; signals start from the next change.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.access import AccessStore
from app.billing import BillingStore
from app.pipeline.datasources import normalize_name
from app.reports import NOT_AVAILABLE
from app.schemas import slugify
from app.signals import SIGNALS_QUEUE
from app.signals.probes import company_key, probes_from_report
from app.signals.store import AlertPrefs, Check, Probe, Signal, SignalStore

log = logging.getLogger("compete.signals")

router = APIRouter(prefix="/api")


class Tracked(BaseModel):
    key: str
    name: str
    website: str | None
    probes: list[Probe]
    checks: list[Check]
    since: datetime


class TrackRequest(BaseModel):
    report: str = Field(max_length=200)  # the report's slug
    company: str = Field(max_length=200)  # one of its companies, by name


class Feed(BaseModel):
    signals: list[Signal]
    tracked: int


def _store(request: Request) -> SignalStore:
    path = request.app.state.settings.signals_db
    if not path:
        raise HTTPException(404, "Signals aren't set up here (SIGNALS_PATH or ARCHIVE_PATH).")
    cached: SignalStore | None = getattr(request.app.state, "signals", None)
    if cached is None or str(cached.path) != path:
        cached = request.app.state.signals = SignalStore(path)
    return cached


async def _who(request: Request) -> tuple[AccessStore, str, list[str]]:
    from app.watches import _watcher

    access, account = _watcher(request)
    return access, account, await access.circle(account)


async def _tracked(store: SignalStore, circle: list[str]) -> list[Tracked]:
    since = await store.tracked_by(circle)
    out = []
    for company in await store.companies(since):
        out.append(
            Tracked(
                key=company.key,
                name=company.name,
                website=company.website,
                probes=company.probes,
                checks=await store.checks(company.key),
                since=since[company.key],
            )
        )
    return out


@router.get("/tracked")
async def list_tracked(request: Request) -> list[Tracked]:
    _, _, circle = await _who(request)
    return await _tracked(_store(request), circle)


@router.put("/tracked", responses={403: {}, 404: {}, 409: {}})
async def track(body: TrackRequest, request: Request) -> Tracked:
    from app.watches import _openable_report

    access, account, circle = await _who(request)
    limits = await BillingStore(access).limits(account)
    if limits.tracked == 0:
        raise HTTPException(403, "Tracking companies for signals is part of the Pro plan.")
    report = await _openable_report(request, slugify(body.report))
    if report is None:
        raise HTTPException(404, NOT_AVAILABLE)
    profile = next((c for c in report.companies if normalize_name(c.name) == normalize_name(body.company)), None)
    if profile is None:
        raise HTTPException(404, f"{report.company}'s report doesn't profile {body.company!r}.")
    store = _store(request)
    key = company_key(profile.name)
    tracked = await store.tracked_by(circle)
    if key not in tracked and len(tracked) >= limits.tracked:
        who = "Your team is" if len(circle) > 1 else "You're"
        raise HTTPException(409, f"{who} tracking {limits.tracked} companies, the most your plan allows.")
    website = report.website if profile.is_target else profile.website
    await store.add_company(
        key, profile.name, website or None, probes_from_report(report, profile.name), report_slug=report.slug
    )
    await store.subscribe(account, key)
    await _queue_check(request, key)
    return next(t for t in await _tracked(store, circle) if t.key == key)


@router.delete("/tracked/{key}", status_code=204, responses={404: {}})
async def untrack(key: str, request: Request) -> None:
    _, _, circle = await _who(request)
    store = _store(request)
    removed = False
    for who in circle:  # a team's members share what they track: any of them may stop it
        removed = await store.unsubscribe(who, key) or removed
    if not removed:
        raise HTTPException(404, "You aren't tracking that company.")


@router.get("/signals")
async def feed(
    request: Request,
    company: Annotated[str | None, Query(max_length=80)] = None,
    min_score: Annotated[int, Query(ge=1, le=5)] = 2,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Feed:
    _, _, circle = await _who(request)
    store = _store(request)
    keys = list(await store.tracked_by(circle))
    shown = [k for k in keys if k == company] if company else keys
    return Feed(signals=await store.feed(shown, min_score=min_score, before=before, limit=limit), tracked=len(keys))


class AlertSettings(AlertPrefs):
    slack_connected: bool = False  # whether the account has a Slack webhook (set on the Account page)
    email: bool = False  # whether digests can be emailed here at all


@router.get("/signals/settings")
async def get_settings(request: Request) -> AlertSettings:
    from app.watches import slack_webhook

    access, account, _ = await _who(request)
    prefs, _ = await _store(request).prefs(account)
    return AlertSettings(
        **prefs.model_dump(),
        slack_connected=await slack_webhook(access, account) is not None,
        email=request.app.state.settings.email_enabled,
    )


@router.put("/signals/settings")
async def put_settings(body: AlertPrefs, request: Request) -> AlertSettings:
    _, account, _ = await _who(request)
    await _store(request).set_prefs(account, body)
    return await get_settings(request)


REPORT_DAYS = 30  # a report's Recent Signals: the last month
DEMO = "system:demo"  # the featured companies' subscription (the public demo feed)


@router.get("/reports/{slug}/signals", responses={404: {}})
async def report_signals(slug: str, request: Request) -> list[Signal]:
    """Recent signals (scored 3 and up, the last 30 days, at most 8) for the report's companies
    that you or your team track."""
    from app.watches import _openable_report

    _, _, circle = await _who(request)
    report = await _openable_report(request, slugify(slug))
    if report is None:
        raise HTTPException(404, NOT_AVAILABLE)
    store = _store(request)
    tracked = await store.tracked_by(circle)
    keys = [k for k in (company_key(c.name) for c in report.companies) if k in tracked]
    since = datetime.now(UTC) - timedelta(days=REPORT_DAYS)
    return await store.recent_signals(keys, since, min_score=3, limit=8)


class DemoSignal(BaseModel):
    """What the public demo feed shows of a signal: nothing about any account."""

    company: str
    source: str
    title: str
    why: str | None
    score: int
    occurred_at: str | None
    detected_at: datetime
    evidence_url: str | None


@router.get("/signals/demo")
async def demo_feed(request: Request) -> list[DemoSignal]:
    """Public (no account): the featured companies' latest signals, scored 3 and up."""
    path = request.app.state.settings.signals_db
    if not path:
        return []
    store = _store(request)
    keys = list(await store.tracked_by([DEMO]))
    return [DemoSignal.model_validate(s.model_dump()) for s in await store.feed(keys, min_score=3, limit=12)]


async def feature_demo(request: Request, slug: str, featured: bool) -> None:
    """Featuring a report tracks its subject for the demo feed; unfeaturing stops (an admin's
    choice, so never an error for the featuring itself)."""
    if not request.app.state.settings.signals_db:
        return
    try:
        report = await request.app.state.store.get_report(slug)
        if report is None:
            return
        store = _store(request)
        profile = next((c for c in report.companies if c.is_target), None)
        name = profile.name if profile else report.company
        key = company_key(name)
        if featured:
            await store.add_company(
                key, name, report.website, probes_from_report(report, name), report_slug=report.slug
            )
            await store.subscribe(DEMO, key)
            await _queue_check(request, key)
        else:
            await store.unsubscribe(DEMO, key)
    except Exception:
        log.exception("Signals: the demo feed's tracking of %s didn't change", slug)


async def _queue_check(request: Request, key: str) -> None:
    """The first check, now (on the signals worker's queue), rather than at the next hour."""
    queue: Any = request.app.state.queue
    try:
        await queue.enqueue_signals_check(key)
    except Exception:  # the hourly schedule picks it up anyway
        log.exception("Couldn't queue a signals check for %s", key)


__all__ = ["SIGNALS_QUEUE", "router"]
