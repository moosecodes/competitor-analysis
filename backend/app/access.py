"""Who is signed in, what they may open, and a log of what they do.

Visitors sign in with Google (app/google_auth.py) or an email address and password
(app/accounts.py), and anyone may sign up. Signing in sets one signed, HttpOnly cookie
(COOKIE) naming the account. It's re-checked on every request, so deleting the account, or
resetting an email account's password, signs it out.

An account whose email address (verified by Google, or confirmed for an email account) is in
ADMIN_EMAILS is the admin: it sees every report and the admin panel.

With neither Google nor email accounts set up (local development), the app is open: there's
nobody to sign in, and nothing is logged.

Keys (prefixed `compete:access:`; none expire, so Redis's volatile-lru never evicts them):
  secret                      HMAC key for the sign-in cookie, created on first use
  people                      Hash: Google account id (sub) -> Person JSON
  email_people                Hash: email account id -> EmailAccount JSON (with the password hash)
  email_index                 Hash: sha256(lowercased address) -> email account id
  email_code:{purpose}:{h}    Hash: digest, attempts: a confirmation or reset code in flight
                              (expires; h is the address's HMAC, so keys don't name it)
  email_wait:{h}              Set while another email to that address must wait (expires)
  email_sends:{h}             Emails sent to that address this hour (expires)
  email_ip:{ip}               Emails asked for from that client this hour (expires)
  login_fail:{h}              Wrong passwords for that address in the current window (expires)
  login_fail_ip:{ip}          Wrong passwords from that client in the current window (expires)
  account:{key}               Hash: first_seen, last_seen, sign_ins, visits, views, for one account:
                              "google:<sub>" or "email:<id>"
  account:{key}:reports       Sorted set: slugs of reports this account generated, by when
  account:{key}:library       Sorted set: slugs of reports this account may open (the ones it
                              generated, plus cached ones it asked for), by when
  account:{key}:versions      Sorted set: archive ids (app/archive.py) of the report versions this
                              account had, by generation time: its own report history
  account:{key}:ips           Sorted set: the IP addresses the account used, by when last seen
                              (the newest IPS_KEPT), for the admin's Users view (app/admin_users.py)
  account:{key}:ip_hits       Hash: IP address -> events logged from it
  oauth:{state}               A Google sign-in in progress (expires after 10 minutes)
  log                         List of AccessEvent JSON, newest first, capped at LOG_LIMIT
  plan_requests               Plan requests from the pricing page (app/plans.py)
  team:… · account:{key}:team Teams and their members (app/teams.py)
  seen:{who}:{ip}:{what}      Throttle for repeated visit / report-view events (expires)
"""

import hashlib
import hmac
import logging
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings

# redis-py types hash commands as `T | Awaitable[T]`; with redis.asyncio they are always
# awaitable, hence the `type: ignore[misc]`s (as in app/store.py).

KEY = "compete:access:"
# Its values start "visitor:" (from when it sat beside an access-code cookie); kept, so
# people already signed in stay signed in.
COOKIE = "compete_visitor"
LOG_LIMIT = 5000
VISIT_EVERY_SECONDS = 30 * 60  # one "visit" per person and IP per half hour, not per page load
VIEW_EVERY_SECONDS = 10 * 60  # likewise for viewing the same report
IPS_KEPT = 50  # per account, the most recently used
SIGN_IN = "Sign in to continue."
NOT_ADMIN = "This needs an admin account."
# Reachable without signing in: the deploy health check, the header chip, the sign-in state,
# signing up and in. The Google routes are browser navigations, so they redirect rather
# than answer with JSON.
OPEN_PATHS = {
    "/api/health",
    "/api/meta",
    "/api/errors",  # the site's error reports, tunnelled to Sentry (app/error_tracking.py)
    "/api/access",
    "/api/access/logout",
    "/api/access/google",
    "/api/access/google/callback",
    "/api/access/account/register",
    "/api/access/account/confirm",
    "/api/access/account/confirm/resend",
    "/api/access/account/login",
    "/api/access/account/reset",
    "/api/access/account/reset/finish",
    "/api/plan-requests",  # the pricing page is public (app/plans.py rate-limits it)
    "/api/billing/webhook",  # Stripe calls it; it checks Stripe's signature (app/stripe_billing.py)
    "/api/seo/sitemap.xml",  # for search engines (app/seo.py)
    "/api/quality",  # the public /quality page's figures (app/quality.py)
    "/api/signals/demo",  # the featured companies' signals, on the landing page (app/signals/api.py)
}
# Readable without signing in too, but only for GET: the report list, a single report and its
# PDF. The routes themselves show a visitor who isn't signed in the featured (sample) reports only.
# Also company icons (app/favicons.py), news thumbnails (app/news_images.py) and facts
# (app/company_facts.py), shared links (app/shares.py) and report pages (app/seo.py).
PREVIEW_PATH = re.compile(
    r"^/api/reports(/[^/]+(/pdf|/report\.xlsx|/article|/article/image)?)?$|^/api/favicon/[^/]+$|^/api/news-image$|^/api/company-facts/[^/]+$|^/api/shared/[^/]+(/pdf)?$|^/api/seo/report-page/r/[^/]+$"
)

ARTICLE_START = re.compile(r"^/api/reports/[^/]+/article$")

# What each event adds to on its account's stats.
ACCOUNT_COUNTERS: dict[str, str] = {
    "google": "sign_ins",
    "email": "sign_ins",
    "visit": "visits",
    "view_report": "views",
}

Role = Literal["visitor", "admin"]
AccountKind = Literal["google", "email"]
# "login" and "guest" are only in older log entries (from access codes and guests).
EventKind = Literal["login", "google", "email", "guest", "visit", "view_report", "generate", "logout", "failed"]


class AccessEvent(BaseModel):
    at: datetime
    event: EventKind
    who: str | None = None  # the account ("google:<sub>" or "email:<id>"); None if not signed in
    label: str  # who it was when it happened: their name, or "Not signed in"
    ip: str
    user_agent: str = ""
    detail: str = ""  # report slug or company name
    person: str = ""  # the account's name
    email: str = ""  # Google or email account's address


class Person(BaseModel):
    """A Google account that signed in."""

    sub: str
    email: str
    name: str
    first_seen: datetime
    last_seen: datetime


class EmailAccount(BaseModel):
    """An account registered with an email address and password (app/accounts.py)."""

    id: str
    email: str  # lowercased
    name: str
    password_hash: str  # Argon2id (app/passwords.py); never leaves the server
    verified: bool = False  # the address was confirmed with an emailed code
    # In the visitor cookie; bumped when the password is reset, which signs out every
    # browser that was signed in with the old one.
    session_version: int = 1
    first_seen: datetime
    last_seen: datetime


@dataclass(frozen=True)
class Identity:
    """A signed-in account."""

    kind: AccountKind
    name: str
    email: str
    sub: str  # Google's account id, or the email account's id

    @property
    def account(self) -> str:
        return f"{self.kind}:{self.sub}"


@dataclass(frozen=True)
class Session:
    role: Role
    identity: Identity

    @property
    def who(self) -> str:
        """The account: "google:<sub>" or "email:<id>"."""
        return self.identity.account

    @property
    def label(self) -> str:
        return self.identity.name


class OwnedReport(BaseModel):
    slug: str
    generated_at: datetime
    company: str | None = None  # None once the report has expired from the cache


class Account(BaseModel):
    """One Google or email account."""

    key: str
    kind: AccountKind
    name: str
    email: str = ""
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    sign_ins: int = 0
    visits: int = 0
    views: int = 0
    reports: list[OwnedReport] = []  # newest first
    plan: str | None = None  # app/billing.py; filled in by the admin route
    plan_source: str | None = None  # "stripe" (paid by card) or "admin" (set by hand)
    plan_subscribed: bool = False  # a live Stripe subscription, even if the admin set the plan


def anonymous(request: Request) -> bool:
    """Not signed in where it's needed: a visitor reading the sample (featured) reports."""
    access: AccessStore = request.app.state.access
    return access.required and session_of(request) is None


def viewer_of(request: Request) -> str | None:
    """Whose reports this request may see: an account key, or None for every report (the
    admin, or an open app)."""
    access: AccessStore = request.app.state.access
    session = session_of(request)
    if not access.required or session is None or session.role == "admin":
        return None
    return session.who


VERSIONS_HELD = f"{KEY}versions_held"  # archive id -> how many accounts have it in their history


async def count_held(redis: Any, ids: list[str], by: int = 1) -> None:
    """Versions newly in (by 1) or gone from (by -1) an account's history."""
    if ids:
        pipe = redis.pipeline()
        for i in ids:
            pipe.hincrby(VERSIONS_HELD, i, by)
        await pipe.execute()


def account_of(request: Request) -> str | None:
    """The account a request acts for ("google:<sub>" or "email:<id>"); None if not signed in."""
    session = session_of(request)
    return session.who if session else None


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def client_of(request: Request) -> tuple[str, str]:
    ip = request.client.host if request.client else "unknown"
    return ip, request.headers.get("user-agent", "")[:300]


def session_of(request: Request) -> Session | None:
    """Who is signed in, as AccessGate resolved it for this request."""
    return getattr(request.state, "session", None)


def require_admin(request: Request) -> None:
    """The admin routes' own check, behind AccessGate's: if the gate were ever removed, or missed
    a path, they'd still refuse everyone else. Without the gate nobody is signed in, so it's 401."""
    session = session_of(request)
    if session is None:
        raise HTTPException(401, SIGN_IN)
    if session.role != "admin":
        raise HTTPException(403, NOT_ADMIN)


# For every /api/admin route or router: dependencies=ADMIN_ONLY (tests/test_access.py checks).
ADMIN_ONLY: list[Any] = [Depends(require_admin)]


class AccessStore:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings
        self._secret: bytes | None = None

    @property
    def required(self) -> bool:
        """Accounts are set up, so the app needs one."""
        return self.settings.google_enabled or self.settings.email_enabled

    async def logins_open(self) -> bool:
        """Whether people may sign in and sign up (Admin → Overview turns it off and on). Off,
        only the admin addresses may sign in; anyone already signed in stays signed in."""
        return not await self.redis.exists(LOGINS_CLOSED)

    async def set_logins_open(self, open_: bool) -> None:
        if open_:
            await self.redis.delete(LOGINS_CLOSED)
        else:
            await self.redis.set(LOGINS_CLOSED, datetime.now(UTC).isoformat())

    async def may_sign_in(self, email: str) -> bool:
        """Whether this address may sign in now: anyone while sign-ins are open, else the admin."""
        return email.lower() in self.settings.admin_addresses or await self.logins_open()

    def role_of(self, identity: Identity) -> Role:
        return "admin" if identity.email.lower() in self.settings.admin_addresses else "visitor"

    def session_for(self, identity: Identity) -> Session:
        return Session(self.role_of(identity), identity)

    # ------------------------------------------------------------- the cookie
    async def _key(self) -> bytes:
        if self._secret is None:
            await self.redis.set(f"{KEY}secret", secrets.token_hex(32), nx=True)
            self._secret = str(await self.redis.get(f"{KEY}secret")).encode()
        return self._secret

    async def _sign(self, value: str) -> str:
        return f"{value}.{hmac.new(await self._key(), value.encode(), hashlib.sha256).hexdigest()}"

    async def _verified(self, cookie: str | None) -> str | None:
        if not cookie or "." not in cookie:
            return None
        value, _, sig = cookie.rpartition(".")
        expected = hmac.new(await self._key(), value.encode(), hashlib.sha256).hexdigest()
        return value if hmac.compare_digest(sig, expected) else None

    async def keyed_digest(self, value: str) -> str:
        """HMAC-SHA256 with the server secret: a fingerprint only this server can make."""
        return hmac.new(await self._key(), value.encode(), hashlib.sha256).hexdigest()

    async def identity_cookie(self, identity: Identity, session_version: int = 1) -> str:
        if identity.kind == "email":
            return await self._sign(f"visitor:email:{identity.sub}:{session_version}")
        return await self._sign(f"visitor:google:{identity.sub}")

    async def identity_from_cookie(self, value: str | None) -> Identity | None:
        verified = await self._verified(value)
        if verified and verified.startswith("visitor:google:"):
            raw = await self.redis.hget(f"{KEY}people", verified.removeprefix("visitor:google:"))  # type: ignore[misc]
            if raw:
                person = Person.model_validate_json(raw)
                return Identity("google", name=person.name, email=person.email, sub=person.sub)
        if verified and verified.startswith("visitor:email:"):
            account_id, _, version = verified.removeprefix("visitor:email:").partition(":")
            account = await self.email_account(account_id)
            # Only a confirmed account, and only since its password last changed.
            if account and account.verified and version == str(account.session_version):
                return Identity("email", name=account.name, email=account.email, sub=account.id)
        return None

    async def address_of(self, account: str) -> tuple[str, str] | None:
        """(email, name) for a Google or confirmed email account; None if unknown."""
        kind, _, ident = account.partition(":")
        if kind == "google" and ident:
            raw = await self.redis.hget(f"{KEY}people", ident)  # type: ignore[misc]
            if raw:
                person = Person.model_validate_json(raw)
                return person.email, person.name
        if kind == "email" and ident:
            registered = await self.email_account(ident)
            if registered and registered.verified:
                return registered.email, registered.name
        return None

    async def email_account(self, account_id: str) -> EmailAccount | None:
        raw = await self.redis.hget(f"{KEY}email_people", account_id)  # type: ignore[misc]
        return EmailAccount.model_validate_json(raw) if raw else None

    async def save_person(self, sub: str, email: str, name: str) -> Identity:
        now = datetime.now(UTC)
        raw = await self.redis.hget(f"{KEY}people", sub)  # type: ignore[misc]
        first_seen = Person.model_validate_json(raw).first_seen if raw else now
        person = Person(sub=sub, email=email, name=name or email, first_seen=first_seen, last_seen=now)
        await self.redis.hset(f"{KEY}people", sub, person.model_dump_json())  # type: ignore[misc]
        return Identity("google", name=person.name, email=person.email, sub=sub)

    # ------------------------------------------------------------- activity log
    async def record(self, event: EventKind, request: Request, session: Session | None, detail: str = "") -> None:
        """Logs an event, by `session` (None: someone not signed in, e.g. a wrong password)."""
        ip, agent = client_of(request)
        identity = session.identity if session else None
        entry = AccessEvent(
            at=datetime.now(UTC),
            event=event,
            who=session.who if session else None,
            label=session.label if session else "Not signed in",
            ip=ip,
            user_agent=agent,
            detail=detail[:200],
            person=identity.name if identity else "",
            email=identity.email if identity else "",
        )
        pipe = self.redis.pipeline()
        pipe.lpush(f"{KEY}log", entry.model_dump_json())
        if session:
            stats = f"{KEY}account:{session.who}"
            pipe.hsetnx(stats, "first_seen", entry.at.isoformat())
            pipe.hset(stats, "last_seen", entry.at.isoformat())
            counter = ACCOUNT_COUNTERS.get(event)
            if counter:
                pipe.hincrby(stats, counter, 1)
            # where it was used from: the activity log keeps only its newest entries, this lasts
            pipe.hset(stats, "user_agent", agent)
            ips = f"{stats}:ips"
            pipe.zadd(ips, {ip: entry.at.timestamp()})
            pipe.zremrangebyrank(ips, 0, -(IPS_KEPT + 1))
            pipe.hincrby(f"{stats}:ip_hits", ip, 1)
        pipe.ltrim(f"{KEY}log", 0, LOG_LIMIT - 1)
        await pipe.execute()

    async def track(
        self,
        event: EventKind,
        request: Request,
        session: Session | None,
        detail: str = "",
        once_per_seconds: int | None = None,
    ) -> None:
        """Logs what a signed-in account does. The admin's own use, and an open app, aren't tracked."""
        if session is None or session.role == "admin":
            return
        if once_per_seconds:
            ip, _ = client_of(request)
            seen = f"{KEY}seen:{session.who}:{ip}:{event}:{detail}"
            if not await self.redis.set(seen, "1", ex=once_per_seconds, nx=True):
                return
        await self.record(event, request, session, detail)

    # ------------------------------------------------------------- accounts
    async def add_report(self, account: str, slug: str, at: datetime) -> None:
        """Credits a finished report to the account that asked for it (called by the worker)."""
        pipe = self.redis.pipeline()
        pipe.zadd(f"{KEY}account:{account}:reports", {slug: at.timestamp()})
        pipe.zadd(f"{KEY}account:{account}:library", {slug: at.timestamp()})
        pipe.hsetnx(f"{KEY}account:{account}", "first_seen", at.isoformat())
        pipe.hset(f"{KEY}account:{account}", "last_seen", at.isoformat())
        await pipe.execute()

    async def grant(self, account: str, slug: str) -> None:
        """Lets an account open a report (one it asked for that was already cached)."""
        await self.redis.zadd(f"{KEY}account:{account}:library", {slug: datetime.now(UTC).timestamp()})

    async def add_versions(self, account: str, versions: dict[int, float]) -> None:
        """Records report versions (archive id -> generation time) in an account's history, and
        counts each one new to it in VERSIONS_HELD (how many histories have a version)."""
        if not versions:
            return
        pipe = self.redis.pipeline()
        ids = [str(i) for i in versions]
        for i in ids:
            pipe.zadd(f"{KEY}account:{account}:versions", {i: versions[int(i)]}, nx=True)
        added = await pipe.execute()
        await count_held(self.redis, [i for i, new in zip(ids, added, strict=True) if new])

    async def circle(self, account: str) -> list[str]:
        """The accounts whose reports this one shares: its team's, while the team's plan lasts
        (app/teams.py), or just itself."""
        from app.billing import BillingStore  # billing builds on this module

        owner: str | None = await self.redis.get(f"{KEY}account:{account}:team")
        if owner is None and await self.redis.exists(f"{KEY}team:{account}"):
            owner = account
        if owner is None or (await BillingStore(self).own_state(owner)).plan not in ("team", "enterprise"):
            return [account]
        members: set[str] = await self.redis.smembers(f"{KEY}team:{owner}:members")  # type: ignore[misc]
        return [owner, *sorted(members)]

    async def versions_of(self, account: str) -> set[int]:
        """The archive ids of the report versions an account (and its team) had."""
        ids: set[int] = set()
        for who in await self.circle(account):
            ids |= {int(i) for i in await self.redis.zrange(f"{KEY}account:{who}:versions", 0, -1)}
        return ids

    async def library(self, account: str, limit: int | None = None) -> list[str]:
        """Slugs of the reports an account (and its team) may open, newest first; with `limit`,
        only the newest `limit` (each member's newest `limit` are read, not their whole library:
        the newest overall are among them)."""
        newest: dict[str, float] = {}
        stop = -1 if limit is None else max(0, limit - 1)
        pipe = self.redis.pipeline()
        circle = await self.circle(account)
        for who in circle:
            pipe.zrevrange(f"{KEY}account:{who}:library", 0, stop, withscores=True)
        for entries in await pipe.execute():
            for slug, at in entries:
                newest[slug] = max(at, newest.get(slug, 0.0))
        ordered = sorted(newest, key=lambda s: newest[s], reverse=True)
        return ordered if limit is None else ordered[:limit]

    async def can_open(self, account: str, *slugs: str) -> bool:
        """Whether the account (or its team) may open any of these reports: granted it, or granted
        an old name of it (libraries predate renames). Checked against those few names in each
        library, in one round trip, never by reading and resolving a whole library; a teammate's
        grant is read, not copied into the viewer's own library."""
        from app.store import Store

        names = sorted(await Store(self.redis, self.settings).names_of(slugs))
        pipe = self.redis.pipeline()
        for who in await self.circle(account):
            for name in names:
                pipe.zscore(f"{KEY}account:{who}:library", name)
        return any(score is not None for score in await pipe.execute())

    async def _account(self, key: str, kind: AccountKind, name: str, email: str = "") -> Account:
        stats: dict[str, str] = await self.redis.hgetall(f"{KEY}account:{key}")  # type: ignore[misc]
        owned = await self.redis.zrevrange(f"{KEY}account:{key}:reports", 0, -1, withscores=True)
        return Account(
            key=key,
            kind=kind,
            name=name,
            email=email,
            first_seen=stats.get("first_seen"),
            last_seen=stats.get("last_seen"),
            sign_ins=int(stats.get("sign_ins", 0)),
            visits=int(stats.get("visits", 0)),
            views=int(stats.get("views", 0)),
            reports=[OwnedReport(slug=slug, generated_at=datetime.fromtimestamp(ts, UTC)) for slug, ts in owned],
        )

    async def list_accounts(self) -> list[Account]:
        """Every Google and email account, most recently seen first."""
        accounts: list[Account] = []
        for raw in await self.redis.hvals(f"{KEY}people"):  # type: ignore[misc]
            person = Person.model_validate_json(raw)
            account = await self._account(f"google:{person.sub}", "google", person.name, person.email)
            # Accounts from before per-account stats existed still show when they signed in.
            account.first_seen = min(filter(None, [account.first_seen, person.first_seen]))
            account.last_seen = max(filter(None, [account.last_seen, person.last_seen]))
            account.sign_ins = max(account.sign_ins, 1)
            accounts.append(account)
        for raw in await self.redis.hvals(f"{KEY}email_people"):  # type: ignore[misc]
            registered = EmailAccount.model_validate_json(raw)
            if not registered.verified:
                continue  # never confirmed: not an account yet
            account = await self._account(f"email:{registered.id}", "email", registered.name, registered.email)
            account.first_seen = account.first_seen or registered.first_seen
            account.last_seen = account.last_seen or registered.last_seen
            accounts.append(account)
        epoch = datetime.fromtimestamp(0, UTC)
        return sorted(accounts, key=lambda a: a.last_seen or epoch, reverse=True)

    async def events(self, limit: int) -> list[AccessEvent]:
        raw = await self.redis.lrange(f"{KEY}log", 0, limit - 1)  # type: ignore[misc]
        return [AccessEvent.model_validate_json(r) for r in raw]


async def forget_access_codes(redis: Redis) -> int:
    """Deletes what's left of the access codes the app used to have: the codes, and who used each
    one, from where (names, email addresses and IPs). Run at startup; once they're gone it does
    nothing. Returns how many keys it deleted."""
    ids: list[str] = await redis.hkeys(f"{KEY}codes")  # type: ignore[misc]
    keys = [f"{KEY}codes", f"{KEY}index"]
    for code_id in ids:  # 12 hex digits: never an account ("google:…"), so never a plan's usage
        keys += [f"{KEY}usage:{code_id}{part}" for part in ("", ":ips", ":seen", ":people")]
    return int(await redis.delete(*keys))


class AccessGate:
    """Resolves who is signed in for every /api request; refuses the app without an account
    (when accounts are set up) and the admin routes without the admin.

    Plain ASGI rather than BaseHTTPMiddleware, which gets in the way of the SSE stream."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] == "http" and path.startswith("/api/"):
            request = Request(scope)
            access: AccessStore = request.app.state.access
            identity = await access.identity_from_cookie(request.cookies.get(COOKIE))
            session = access.session_for(identity) if identity else None
            scope.setdefault("state", {})["session"] = session
            refusal: JSONResponse | None = None
            if (
                session
                and not (path == "/api/account" and request.method == "DELETE")
                and await access.redis.sismember(f"{KEY}deletions", session.who)  # type: ignore[misc]
            ):
                refusal = JSONResponse({"detail": "Account deletion is in progress."}, status_code=409)
            elif path == "/api/admin" or path.startswith("/api/admin/"):
                if session is None:
                    refusal = JSONResponse({"detail": SIGN_IN}, status_code=401)
                elif session.role != "admin":
                    refusal = JSONResponse({"detail": NOT_ADMIN}, status_code=403)
            elif (
                path not in OPEN_PATHS
                and not path.startswith("/api/v1/")  # the public API: API keys, checked by app/public_api.py
                and not (scope.get("method") == "GET" and PREVIEW_PATH.match(path))
                # a sample's article, started by a visitor (app/articles.py lets only samples through)
                and not (scope.get("method") == "POST" and ARTICLE_START.match(path))
                and access.required
                and session is None
            ):
                refusal = JSONResponse({"detail": SIGN_IN}, status_code=401)
            if refusal is not None:
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ----------------------------------------------------------------- routes
router = APIRouter()


def _access(request: Request) -> AccessStore:
    return request.app.state.access  # type: ignore[no-any-return]


class VisitorIdentity(BaseModel):
    kind: AccountKind
    name: str
    email: str


LOGINS_CLOSED = f"{KEY}logins_closed"  # set: sign-ins and sign-ups are paused (the site is in beta)
BETA = "Compete is in beta, and signing in is paused for now. Thanks for your interest!"


class AccessState(BaseModel):
    required: bool  # accounts are set up, so the app needs one
    logins: bool = True  # people may sign in and sign up (False: paused, the site is in beta)
    granted: bool  # signed in, or nothing to sign in to
    role: Role | None
    google: bool  # Google sign-in is set up
    email: bool  # so are email-and-password accounts
    report_emails: bool  # finished reports are emailed as PDFs to the accounts that asked
    identity: VisitorIdentity | None


def set_cookie(response: Response, request: Request, value: str) -> None:
    response.set_cookie(
        COOKIE,
        value,
        max_age=request.app.state.settings.access_cookie_days * 86400,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


def clear_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")


@router.get("/api/access")
async def access_state(request: Request) -> JSONResponse:
    access, session = _access(request), session_of(request)
    settings: Settings = request.app.state.settings
    # Called once per page load, so it doubles as the "visited the site" signal.
    await access.track("visit", request, session, once_per_seconds=VISIT_EVERY_SECONDS)
    from app.visitors import page_load

    if not (session and session.role == "admin"):  # the admin's own use isn't counted
        await page_load(
            request, (session.label or session.identity.email) if session else "", session.who if session else ""
        )
    identity = session.identity if session else None
    state = AccessState(
        required=access.required,
        granted=session is not None or not access.required,
        role=session.role if session else None,
        google=settings.google_enabled,
        email=settings.email_enabled,
        logins=await access.logins_open(),
        report_emails=settings.email_enabled and settings.email_reports,
        identity=VisitorIdentity(kind=identity.kind, name=identity.name, email=identity.email) if identity else None,
    )
    return JSONResponse(state.model_dump(), headers={"Cache-Control": "no-store"})


@router.post("/api/access/logout", status_code=204)
async def logout(request: Request) -> Response:
    session = session_of(request)
    if session is not None:
        await _access(request).record("logout", request, session)
    response = Response(status_code=204)
    clear_cookie(response)
    return response


class Logins(BaseModel):
    open: bool


@router.get("/api/admin/logins", dependencies=ADMIN_ONLY)
async def get_logins(request: Request) -> Logins:
    """Admin only (the gate checks): whether people may sign in and sign up."""
    return Logins(open=await _access(request).logins_open())


@router.put("/api/admin/logins", dependencies=ADMIN_ONLY)
async def set_logins(body: Logins, request: Request) -> Logins:
    """Admin only: open or pause sign-ins and sign-ups (the admin can always sign in)."""
    access = _access(request)
    await access.set_logins_open(body.open)
    logging.getLogger("compete.access").info("Sign-ins %s by the admin", "opened" if body.open else "paused")
    return Logins(open=body.open)


@router.get("/api/admin/accounts", dependencies=ADMIN_ONLY)
async def list_accounts(request: Request) -> list[Account]:
    from app.billing import BillingStore  # app.billing imports this module

    store = request.app.state.store
    billing = BillingStore(_access(request))
    accounts = await _access(request).list_accounts()
    for account in accounts:
        state = await billing.state(account.key)
        account.plan, account.plan_source, account.plan_subscribed = state.plan, state.source, state.subscribed
        for owned in account.reports:
            report = await store.get_report(owned.slug)
            owned.company = report.company if report else None
    return accounts


@router.get("/api/admin/log", dependencies=ADMIN_ONLY)
async def activity_log(request: Request, limit: Annotated[int, Query(ge=1, le=LOG_LIMIT)] = 500) -> list[AccessEvent]:
    return await _access(request).events(limit)
