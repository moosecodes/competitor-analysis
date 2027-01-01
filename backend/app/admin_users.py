"""The admin's Users view: GET /api/admin/users, one row per account with what's known about it.

Who they are (name, email, Google or email sign-in, admin or not), their plan and team, what
they've done (sign-ins, visits, report views, reports generated, this period's usage against
the plan's allowance), what they've set up (watches, tracked companies, API keys), and where
from: every IP address seen, with how many events came from it and when, and the browser last
used.

IPs come from two places, merged: the account's own record (app/access.py, account:{key}:ips,
the newest IPS_KEPT, kept for good) and the activity log (its newest LOG_LIMIT entries), so
accounts from before the record existed still show theirs.
"""

import logging
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from app.access import ADMIN_ONLY, KEY, LOG_LIMIT, AccessStore, AccountKind
from app.apikeys import keys_of
from app.billing import BillingStore
from app.teams import owner_of
from app.watches import list_watches

log = logging.getLogger("compete.admin")

router = APIRouter(prefix="/api/admin", dependencies=ADMIN_ONLY)


class SeenIp(BaseModel):
    ip: str
    events: int  # events logged from it
    first_seen: datetime | None  # the earliest in the activity log, when it still has one
    last_seen: datetime


class UserRow(BaseModel):
    key: str
    kind: AccountKind
    name: str
    email: str
    admin: bool
    plan: str
    plan_source: str | None  # "stripe", "admin" or "team"
    subscribed: bool  # a live Stripe subscription
    team: Literal["owner", "member"] | None
    first_seen: datetime | None
    last_seen: datetime | None
    sign_ins: int
    visits: int
    views: int
    reports: int  # generated, ever
    used: int  # credits spent this period (Starter: ever)
    limit: int | None  # the credits for that period; None = no limit
    period: Literal["month", "total"]
    watches: int
    tracked: int  # companies tracked for signals
    api_keys: int
    user_agent: str  # the browser last used
    ips: list[SeenIp]  # most recently seen first


async def _tracked_counts(request: Request) -> dict[str, int]:
    """Every account's tracked companies, in one query rather than one an account."""
    if not request.app.state.settings.signals_db:
        return {}
    from app.signals.api import _store

    try:
        return await _store(request).tracked_counts()
    except Exception:  # the signals file unreadable: the rest of the rows still matter
        log.exception("Couldn't count the tracked companies")
        return {}


class UserPage(BaseModel):
    total: int  # accounts matching the search and plan
    users: list[UserRow]  # this page of them, most recently seen first


@router.get("/users/page")
async def users_page(
    request: Request,
    q: str = Query("", max_length=200, description="Name, email or an IP it used contains"),
    plan: str = Query("", max_length=20, description="Only accounts on this plan"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> UserPage:
    """A page of accounts, most recently seen first: searched and filtered on the server, and
    only the page's accounts read in full (plan, usage, watches, IPs). Admin → Users reads this."""
    access: AccessStore = request.app.state.access
    accounts = sorted(
        await access.list_accounts(), key=lambda a: a.last_seen or datetime.min.replace(tzinfo=UTC), reverse=True
    )
    if q:
        needle = q.casefold()
        logged_ips: dict[str, set[str]] = {}
        for event in await access.events(LOG_LIMIT):
            if event.who:
                logged_ips.setdefault(event.who, set()).add(event.ip)
        kept: list[Any] = []
        if any(c.isdigit() or c == ":" for c in needle):  # an address, or part of one: their IP records too
            pipe = access.redis.pipeline()
            for a in accounts:
                pipe.zrange(f"{KEY}account:{a.key}:ips", 0, -1)
            kept = await pipe.execute()
        accounts = [
            a
            for n, a in enumerate(accounts)
            if needle in a.name.casefold()
            or needle in a.email.casefold()
            or any(needle in ip for ip in logged_ips.get(a.key, ()))
            or (kept and any(needle in ip for ip in kept[n]))
        ]
    if plan:
        billing = BillingStore(access)
        accounts = [a for a in accounts if (await billing.state(a.key)).plan == plan]
    page = accounts[offset : offset + limit]
    return UserPage(total=len(accounts), users=await _rows(request, page) if page else [])


@router.get("/users")
async def list_users(
    request: Request,
    q: str = Query("", max_length=200, description="Name or email contains"),
    limit: int | None = Query(None, ge=1, le=1000, description="At most this many (newest seen first); all without"),
    offset: int = Query(0, ge=0),
) -> list[UserRow]:
    """Every account, or with `q`, `limit` and `offset`, a page of them: filtered and cut on the
    server before each account's plan, usage and watches are read."""
    access: AccessStore = request.app.state.access
    accounts = await access.list_accounts()
    if q:
        needle = q.casefold()
        accounts = [a for a in accounts if needle in a.name.casefold() or needle in a.email.casefold()]
    if limit is not None:
        accounts = sorted(accounts, key=lambda a: a.last_seen or datetime.min.replace(tzinfo=UTC), reverse=True)
        accounts = accounts[offset : offset + limit]
    return await _rows(request, accounts)


async def _rows(request: Request, accounts: list[Any]) -> list[UserRow]:
    """The full row of each of these accounts."""
    access: AccessStore = request.app.state.access
    billing = BillingStore(access)
    keys = keys_of(request)
    admins = request.app.state.settings.admin_addresses

    # What the activity log knows, per account: each IP's events, first and last time, and
    # the browser of the newest entry (the log is newest first).
    from_log: dict[str, dict[str, SeenIp]] = {}
    agents: dict[str, str] = {}
    for event in await access.events(LOG_LIMIT):
        if not event.who:
            continue
        agents.setdefault(event.who, event.user_agent)
        seen = from_log.setdefault(event.who, {})
        if event.ip in seen:
            seen[event.ip].events += 1
            seen[event.ip].first_seen = event.at
        else:
            seen[event.ip] = SeenIp(ip=event.ip, events=1, first_seen=event.at, last_seen=event.at)

    tracked = await _tracked_counts(request)
    rows = []
    for account in accounts:
        stats_key = f"{KEY}account:{account.key}"
        kept = await access.redis.zrevrange(f"{stats_key}:ips", 0, -1, withscores=True)
        hits: dict[str, str] = await access.redis.hgetall(f"{stats_key}:ip_hits")  # type: ignore[misc]
        ips = dict(from_log.get(account.key, {}))
        for ip, at in kept:
            last = datetime.fromtimestamp(at, UTC)
            logged = ips.get(ip)
            count = int(hits.get(ip, 0))
            if logged:  # in both: the record counts everything since it began; the log may count more
                logged.events = max(logged.events, count)
                logged.last_seen = max(logged.last_seen, last)
            else:
                ips[ip] = SeenIp(ip=ip, events=count or 1, first_seen=None, last_seen=last)

        limits = await billing.limits(account.key)
        state = await billing.state(account.key)
        owner = await owner_of(access, account.key)
        agent = agents.get(account.key) or await access.redis.hget(stats_key, "user_agent") or ""  # type: ignore[misc]
        rows.append(
            UserRow(
                key=account.key,
                kind=account.kind,
                name=account.name,
                email=account.email,
                admin=account.email.lower() in admins,
                plan=state.plan,
                plan_source=state.source,
                subscribed=state.subscribed,
                team=None if owner is None else "owner" if owner == account.key else "member",
                first_seen=account.first_seen,
                last_seen=account.last_seen,
                sign_ins=account.sign_ins,
                visits=account.visits,
                views=account.views,
                reports=len(account.reports),
                used=await billing.used(account.key, limits.period),
                limit=limits.credits,
                period="total" if limits.lifetime else "month",
                watches=len(await list_watches(access, account.key)),
                tracked=tracked.get(account.key, 0),
                api_keys=await keys.count_for(account.key),
                user_agent=agent,
                ips=sorted(ips.values(), key=lambda s: s.last_seen, reverse=True),
            )
        )
    return rows
