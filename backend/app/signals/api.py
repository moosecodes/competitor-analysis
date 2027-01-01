"""Tracking companies, and their signals (app/signals/).

  GET    /api/tracked                  the companies you (and your team) track, with what's checked
  PUT    /api/tracked  {report, company}   track one of a report's companies; Pro and up
  DELETE /api/tracked/{key}            stop tracking
  GET    /api/signals?company=&min_score=&before=&limit=   the feed, newest first
  GET|PUT /api/signals/settings        your digest (weekly, daily, off) and Slack threshold
  GET    /api/reports/{slug}/signals   recent signals for a report's companies that you track
  GET    /api/signals/demo             public: the featured companies' latest signals
  PUT    /api/signals/{id}/feedback    {useful}: 👍/👎 (labels for the signals evals)
  GET    /api/reports/{slug}/changes   what changed between the report's previous version and this one
  GET    /api/admin/signals/metrics    the admin's Performance numbers (app/admin_metrics.py)

A company is tracked from a report you can open, and only a company that report profiles:
its probes come from that report's own sources (app/signals/probes.py), never from the
request. A team's members share what they track, and the plan's limit counts them together
(like watches). Tracking queues a first check on the signals worker, which takes each
source's baseline; signals start from the next change.
"""

import asyncio
import logging
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.access import ADMIN_ONLY, AccessStore
from app.billing import BillingStore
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


PAID_ONLY = "Signals are part of the Pro plan and up."


async def _paid(request: Request) -> tuple[AccessStore, str, list[str]]:
    """Like _who, for what only a paid plan may see: Starter accounts get 403 (the admin always
    may). Untracking and a report's "What Changed Since" stay open to everyone."""
    from app.access import session_of

    access, account, circle = await _who(request)
    session = session_of(request)
    if not (session and session.role == "admin") and (await BillingStore(access).limits(account)).tracked == 0:
        raise HTTPException(403, PAID_ONLY)
    return access, account, circle


async def _tracked(store: SignalStore, circle: list[str], only: str | None = None) -> list[Tracked]:
    """What the circle tracks (or just `only` of it): three queries however many companies."""
    since = await store.tracked_by(circle)
    keys = [only] if only is not None else list(since)
    companies = await store.companies(k for k in keys if k in since)
    checks = await store.checks_of(c.key for c in companies)
    return [
        Tracked(
            key=company.key,
            name=company.name,
            website=company.website,
            probes=company.probes,
            checks=checks.get(company.key, []),
            since=since[company.key],
        )
        for company in companies
    ]


@router.get("/tracked", responses={403: {}})
async def list_tracked(request: Request) -> list[Tracked]:
    _, _, circle = await _paid(request)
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
    profile = next((c for c in report.companies if c.name.casefold() == body.company.casefold()), None)
    if not profile:
        matches = [c for c in report.companies if company_key(c.name) == company_key(body.company)]
        profile = matches[0] if len(matches) == 1 else None
    if profile is None:
        raise HTTPException(404, f"{report.company}'s report doesn't profile {body.company!r}.")
    store = _store(request)
    website = report.website if profile.is_target else profile.website
    key = await store.resolve_key(company_key(profile.name), website)
    tracked = await store.tracked_by(circle)
    who = "Your team is" if len(circle) > 1 else "You're"
    full = f"{who} tracking {limits.tracked} companies, the most your plan allows."
    if key not in tracked and len(tracked) >= limits.tracked:
        raise HTTPException(409, full)
    added = await store.add_company(
        company_key(profile.name),
        profile.name,
        website or None,
        probes_from_report(report, profile.name),
        report_slug=report.slug,
    )
    key = added.key
    # The limit is checked again where the place is taken: two requests can't both take the last one.
    if not await store.subscribe_within(account, key, circle, limits.tracked):
        raise HTTPException(409, full)
    await _queue_check(request, key)
    return (await _tracked(store, circle, only=key))[0]


@router.delete("/tracked/{key}", status_code=204, responses={404: {}})
async def untrack(key: str, request: Request) -> None:
    _, _, circle = await _who(request)
    store = _store(request)
    removed = False
    for who in circle:  # a team's members share what they track: any of them may stop it
        removed = await store.unsubscribe(who, key) or removed
    if not removed:
        raise HTTPException(404, "You aren't tracking that company.")


@router.get("/signals", responses={403: {}})
async def feed(
    request: Request,
    company: Annotated[str | None, Query(max_length=80)] = None,
    min_score: Annotated[int, Query(ge=1, le=5)] = 2,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> Feed:
    _, _, circle = await _paid(request)
    store = _store(request)
    keys = list(await store.tracked_by(circle))
    shown = [k for k in keys if k == company] if company else keys
    signals = await _with_feedback(
        store, circle, await store.feed(shown, min_score=min_score, before=before, limit=limit)
    )
    return Feed(signals=signals, tracked=len(keys))


async def _with_feedback(store: SignalStore, circle: list[str], signals: list[Signal]) -> list[Signal]:
    said = await store.feedback_of(circle, [s.id for s in signals])
    return [s.model_copy(update={"feedback": said.get(s.id)}) for s in signals]


class Feedback(BaseModel):
    useful: bool | None  # 👍 True, 👎 False, None to take it back


@router.put("/signals/{signal_id}/feedback", status_code=204, responses={404: {}})
async def give_feedback(signal_id: int, body: Feedback, request: Request) -> None:
    """👍/👎 on a signal of a company you (or your team) track: it becomes a label for the signals
    evals (Server tasks → Export signal cases) and shows on the admin's Performance screen."""
    _, account, circle = await _paid(request)
    store = _store(request)
    found = await store.signals([signal_id])
    if not found or found[0].company_key not in await store.tracked_by(circle):
        raise HTTPException(404, "There's no such signal among the companies you track.")
    await store.set_feedback(account, signal_id, body.useful)


class ChangesSince(BaseModel):
    since: datetime | None  # the version before this one
    signals: list[Signal]


@router.get("/reports/{slug}/changes", responses={404: {}})
async def changes_since(slug: str, request: Request) -> ChangesSince:
    """What changed at the report's companies between its previous version and this one (the
    signals found in between, scored 2 and up): a regenerated report's "What Changed Since"."""
    from app.watches import _openable_report

    await _who(request)
    report = await _openable_report(request, slugify(slug))
    if report is None:
        raise HTTPException(404, NOT_AVAILABLE)
    archive = request.app.state.settings.archive_path
    previous = (
        await asyncio.to_thread(_previous_version, archive, report.slug, report.generated_at) if archive else None
    )
    if previous is None:
        return ChangesSince(since=None, signals=[])
    store = _store(request)
    keys = [
        await store.resolve_key(company_key(c.name), report.website if c.is_target else c.website)
        for c in report.companies
    ]
    return ChangesSince(since=previous, signals=await _store(request).between(keys, previous, report.generated_at))


def _previous_version(archive: str, slug: str, before: datetime) -> datetime | None:
    if not Path(archive).exists():
        return None
    db = sqlite3.connect(f"file:{archive}?mode=ro", uri=True, timeout=30)
    try:
        row = db.execute(
            "SELECT generated_at FROM reports WHERE slug = ? AND generated_at < ? ORDER BY generated_at DESC LIMIT 1",
            (slug, before.isoformat()),
        ).fetchone()
    finally:
        db.close()
    return datetime.fromisoformat(row[0]) if row else None


class AlertSettings(AlertPrefs):
    slack_connected: bool = False  # whether the account has a Slack webhook (set on the Account page)
    email: bool = False  # whether digests can be emailed here at all


@router.get("/signals/settings", responses={403: {}})
async def get_settings(request: Request) -> AlertSettings:
    from app.watches import slack_webhook

    access, account, _ = await _paid(request)
    prefs, _ = await _store(request).prefs(account)
    return AlertSettings(
        **prefs.model_dump(),
        slack_connected=await slack_webhook(access, account) is not None,
        email=request.app.state.settings.email_enabled,
    )


@router.put("/signals/settings", responses={403: {}})
async def put_settings(body: AlertPrefs, request: Request) -> AlertSettings:
    _, account, _ = await _paid(request)
    await _store(request).set_prefs(account, body)
    return await get_settings(request)


REPORT_DAYS = 30  # a report's Recent Signals: the last month
DEMO = "system:demo"  # the featured companies' subscription (the public demo feed)


@router.get("/reports/{slug}/signals", responses={404: {}})
async def report_signals(slug: str, request: Request) -> list[Signal]:
    """Recent signals (scored 3 and up, the last 30 days, at most 8) for the report's companies
    that you or your team track."""
    from app.watches import _openable_report

    _, _, circle = await _paid(request)
    report = await _openable_report(request, slugify(slug))
    if report is None:
        raise HTTPException(404, NOT_AVAILABLE)
    store = _store(request)
    tracked = await store.tracked_by(circle)
    keys = [
        await store.resolve_key(company_key(c.name), report.website if c.is_target else c.website)
        for c in report.companies
    ]
    keys = [k for k in keys if k in tracked]
    since = datetime.now(UTC) - timedelta(days=REPORT_DAYS)
    return await _with_feedback(store, circle, await store.recent_signals(keys, since, min_score=3, limit=8))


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
        key = await store.resolve_key(company_key(name), report.website)
        if featured:
            added = await store.add_company(
                company_key(name), name, report.website, probes_from_report(report, name), report_slug=report.slug
            )
            key = added.key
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


admin_router = APIRouter(prefix="/api/admin/signals", dependencies=ADMIN_ONLY)


@admin_router.get("/metrics")
async def signals_metrics(request: Request) -> dict[str, Any]:
    """Admin (the gate checks): signals a day, how they score, triage and its grounding check,
    👍/👎 by source, failing checks, and the signals evals' latest runs."""
    import json

    from app.store import PREFIX

    path = request.app.state.settings.signals_db
    metrics: dict[str, Any] = await _store(request).metrics(datetime.now(UTC)) if path else {}
    raw = await request.app.state.store.redis.lrange(f"{PREFIX}signals:evals", 0, 9)
    metrics["evals"] = [json.loads(r) for r in raw]
    return metrics
