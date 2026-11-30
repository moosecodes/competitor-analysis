"""Who may use the app, and a log of what they do.

Codes and roles:
  ADMIN_CODE   (env)    role "admin": the whole app plus the admin panel
  ACCESS_CODE  (env)    role "visitor": a shared code
  stored codes          role "visitor": one per person, created in the admin panel with a comment

Entering a code sets a signed, HttpOnly session cookie naming who entered it. The session
is re-checked on every request, so deleting a code (or changing an env code) signs its
holders out. With neither env code set the app is open and nothing is logged.

Signing up needs a code, but logging in doesn't: an existing Google or email account that
logs in without a code session gets a "member" session instead ("member:google:<sub>" or
"member:email:<id>:<session_version>"), valid while the account exists (and, for email,
until its password changes). Deleting the account ends it.

After the code, a visitor says who they are: they sign in with Google (app/google_auth.py),
with an email and password (app/accounts.py), or continue as a guest. That choice is a second
signed cookie (VISITOR_COOKIE), separate from the code session, and names them in the
activity log and on their code's card.

Keys (prefixed `compete:access:`; none expire, so Redis's volatile-lru never evicts them):
  secret                      HMAC key for session cookies, created on first use
  codes                       Hash: code id -> AccessCode JSON
  index                       Hash: sha256(code) -> code id
  usage:{id}                  Hash: last_used_at, logins, visits
  usage:{id}:ips              Hash: IP -> sign-ins + visits from it
  usage:{id}:seen             Hash: IP -> when it was last used from there
  usage:{id}:people           Hash: Google email -> PersonUse JSON (who signed in with that code)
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
                              "google:<sub>", "email:<id>", "guest" (everyone who chose guest
                              is one account) or "admin"
  account:{key}:reports       Sorted set: slugs of reports this account generated, by when
  account:{key}:library       Sorted set: slugs of reports this account may open (the ones it
                              generated, plus cached ones it asked for), by when
  account:{key}:versions      Sorted set: archive ids (app/archive.py) of the report versions this
                              account had, by generation time: its own report history
  oauth:{state}               A Google sign-in in progress (expires after 10 minutes)
  log                         List of AccessEvent JSON, newest first, capped at LOG_LIMIT
  plan_requests               Plan requests from the pricing page (app/plans.py)
  fail:{ip}                   Wrong codes from a client in the current 15 minutes (expires)
  seen:{who}:{ip}:{what}      Throttle for repeated visit / report-view events (expires)
"""

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from redis.asyncio import Redis
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import Settings

# redis-py types hash commands as `T | Awaitable[T]`; with redis.asyncio they are always
# awaitable, hence the `type: ignore[misc]`s (as in app/store.py).

KEY = "compete:access:"
COOKIE = "compete_access"
VISITOR_COOKIE = "compete_visitor"  # "google:<sub>" or "guest", signed
LOG_LIMIT = 5000
FAIL_WINDOW_SECONDS = 15 * 60
VISIT_EVERY_SECONDS = 30 * 60  # one "visit" per person and IP per half hour, not per page load
VIEW_EVERY_SECONDS = 10 * 60  # likewise for viewing the same report
# Reachable without a code: the deploy health check, the header chip and the lock screen itself.
# The Google routes check the session themselves: they are browser navigations, so they
# redirect rather than answer with JSON.
OPEN_PATHS = {
    "/api/health",
    "/api/meta",
    "/api/access",
    "/api/access/logout",
    "/api/access/google",
    "/api/access/google/callback",
    # Logging in to an existing account (and resetting its password) needs no code; signing
    # up does (app/accounts.py checks).
    "/api/access/account/login",
    "/api/access/account/reset",
    "/api/access/account/reset/finish",
    "/api/plan-requests",  # the pricing page is public (app/plans.py rate-limits it)
    "/api/billing/webhook",  # Stripe calls it; it checks Stripe's signature (app/stripe_billing.py)
}
# Readable without a code too, but only for GET: the report list, a single report and its
# PDF. The routes themselves show a visitor without a session the featured (sample) reports only.
PREVIEW_PATH = re.compile(r"^/api/reports(/[^/]+(/pdf)?)?$")

# What each event adds to on its account's stats.
ACCOUNT_COUNTERS: dict[str, str] = {
    "google": "sign_ins",
    "email": "sign_ins",
    "guest": "sign_ins",
    "visit": "visits",
    "view_report": "views",
}

CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i
CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{3,63}$")

Role = Literal["visitor", "admin"]
AccountKind = Literal["google", "email", "guest", "admin"]
IdentityKind = Literal["google", "email", "guest"]
EventKind = Literal["login", "google", "email", "guest", "visit", "view_report", "generate", "logout", "failed"]


class IpUse(BaseModel):
    ip: str
    count: int  # sign-ins + visits from this address
    last_seen: datetime


class PersonUse(BaseModel):
    name: str
    email: str
    last_seen: datetime
    via: Literal["google", "email"] = "google"


class AccessCode(BaseModel):
    id: str
    code: str
    comment: str
    created_at: datetime
    # Usage, kept separately in Redis (usage:{id}*) and filled in on read:
    last_used_at: datetime | None = None
    logins: int = 0
    visits: int = 0  # page loads, at most one per IP per VISIT_EVERY_SECONDS
    ips: list[IpUse] = []
    people: list[PersonUse] = []  # Google and email accounts that used this code, most recent first
    guests: int = 0  # times someone with this code continued as a guest


STORED_FIELDS = {"id", "code", "comment", "created_at"}


class AccessEvent(BaseModel):
    at: datetime
    event: EventKind
    who: str | None = None  # "admin:…", "shared:…" or "code:<id>"; None for a wrong code
    label: str  # the code's comment when it happened, "Shared code", "Admin" or "Wrong code"
    ip: str
    user_agent: str = ""
    detail: str = ""  # report slug or company name
    person: str = ""  # Google name, email address or "Guest"; empty before they chose (or older entries)
    email: str = ""  # Google or email account's address


@dataclass(frozen=True)
class Session:
    role: Role
    who: str
    label: str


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
    kind: IdentityKind
    name: str = "Guest"
    email: str = ""
    sub: str = ""  # Google's account id, or the email account's id


GUEST = Identity("guest")


class OwnedReport(BaseModel):
    slug: str
    generated_at: datetime
    company: str | None = None  # None once the report has expired from the cache


class Account(BaseModel):
    """Someone who used the app: one Google or email account, everyone who stayed a guest, or the admin."""

    key: str
    kind: AccountKind
    name: str
    email: str = ""
    first_seen: datetime | None = None
    last_seen: datetime | None = None
    sign_ins: int = 0  # Google or email sign-ins, or times someone chose guest
    visits: int = 0
    views: int = 0
    reports: list[OwnedReport] = []  # newest first
    plan: str | None = None  # app/billing.py; filled in by the admin route
    plan_source: str | None = None  # "stripe" (paid by card) or "admin" (set by hand)


def anonymous(request: Request) -> bool:
    """No session where one is needed: a visitor reading the sample (featured) reports."""
    access: AccessStore = request.app.state.access
    return access.required and session_of(request) is None


def viewer_of(request: Request) -> str | None:
    """Whose reports this request may see: an account key, or None for every report (the
    admin, or an open app). A visitor who hasn't said who they are counts as a guest."""
    access: AccessStore = request.app.state.access
    session = session_of(request)
    if not access.required or session is None or session.role == "admin":
        return None
    return account_key(session, identity_of(request)) or "guest"


def account_key(session: Session | None, identity: Identity | None) -> str | None:
    """Which account an action belongs to. The admin is never asked who they are."""
    if identity is not None and identity.kind in ("google", "email") and identity.sub:
        return f"{identity.kind}:{identity.sub}"
    if identity is not None and identity.kind == "guest":
        return "guest"
    if session is not None and session.role == "admin":
        return "admin"
    return None


class CodeTaken(Exception):
    pass


def generate_code() -> str:
    return "-".join("".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(3))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _fingerprint(value: str) -> str:
    """Identifies an env code in a cookie without revealing it; changes when the code does."""
    return _digest(value)[:12]


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def client_of(request: Request) -> tuple[str, str]:
    ip = request.client.host if request.client else "unknown"
    return ip, request.headers.get("user-agent", "")[:300]


def session_of(request: Request) -> Session | None:
    """The session AccessGate resolved for this request."""
    return getattr(request.state, "session", None)


def identity_of(request: Request) -> Identity | None:
    """Who the visitor said they are (Google, email or guest), as AccessGate resolved it."""
    return getattr(request.state, "identity", None)


class AccessStore:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings
        self._secret: bytes | None = None

    def _env(self) -> tuple[str | None, str | None]:
        admin, shared = self.settings.admin_code, self.settings.access_code
        return (
            admin.get_secret_value() if admin else None,
            shared.get_secret_value() if shared else None,
        )

    @property
    def required(self) -> bool:
        return any(self._env())

    # ------------------------------------------------------------- sessions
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

    async def cookie_for(self, session: Session) -> str:
        return await self._sign(session.who)

    async def session_from_cookie(self, value: str | None) -> Session | None:
        who = await self._verified(value)
        if who is None:
            return None
        kind, _, ident = who.partition(":")
        admin, shared = self._env()
        if kind == "admin" and admin and ident == _fingerprint(admin):
            return Session("admin", who, "Admin")
        if kind == "shared" and shared and ident == _fingerprint(shared):
            return Session("visitor", who, "Shared code")
        if kind == "code" and (code := await self.get_code(ident)):
            return Session("visitor", who, code.comment)
        if kind == "member" and await self._member_exists(ident):
            return Session("visitor", who, "Account login")
        return None

    async def _member_exists(self, ident: str) -> bool:
        kind, _, rest = ident.partition(":")
        if kind == "google" and rest:
            return bool(await self.redis.hexists(f"{KEY}people", rest))  # type: ignore[misc]
        if kind == "email" and rest:
            account_id, _, version = rest.partition(":")
            account = await self.email_account(account_id)
            return bool(account and account.verified and version == str(account.session_version))
        return False

    async def has_person(self, sub: str) -> bool:
        """A Google account that has signed in before (with a code)."""
        return bool(await self.redis.hexists(f"{KEY}people", sub))  # type: ignore[misc]

    def member_session(self, identity: "Identity", session_version: int = 1) -> Session:
        """The session for an existing account that logged in without a code."""
        if identity.kind == "email":
            return Session("visitor", f"member:email:{identity.sub}:{session_version}", "Account login")
        return Session("visitor", f"member:google:{identity.sub}", "Account login")

    async def unlock(self, entered: str) -> Session | None:
        entered = entered.strip()
        admin, shared = self._env()
        if admin and _same(entered, admin):
            return Session("admin", f"admin:{_fingerprint(admin)}", "Admin")
        if shared and _same(entered, shared):
            return Session("visitor", f"shared:{_fingerprint(shared)}", "Shared code")
        code_id = await self.redis.hget(f"{KEY}index", _digest(entered.lower()))  # type: ignore[misc]
        if code_id and (code := await self.get_code(code_id)):
            return Session("visitor", f"code:{code.id}", code.comment)
        return None

    # ------------------------------------------------------------- who they are
    # The "visitor:" prefix keeps these cookies from ever passing as a session cookie.
    async def identity_cookie(self, identity: Identity, session_version: int = 1) -> str:
        if identity.kind == "google":
            return await self._sign(f"visitor:google:{identity.sub}")
        if identity.kind == "email":
            return await self._sign(f"visitor:email:{identity.sub}:{session_version}")
        return await self._sign("visitor:guest")

    async def identity_from_cookie(self, value: str | None) -> Identity | None:
        verified = await self._verified(value)
        if verified == "visitor:guest":
            return GUEST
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
        """(email, name) for a Google or confirmed email account; None for guest, admin or unknown."""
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

    async def failures(self, ip: str) -> int:
        return int(await self.redis.get(f"{KEY}fail:{ip}") or 0)

    async def record_failure(self, ip: str) -> None:
        pipe = self.redis.pipeline()
        pipe.incr(f"{KEY}fail:{ip}")
        pipe.expire(f"{KEY}fail:{ip}", FAIL_WINDOW_SECONDS, nx=True)
        await pipe.execute()

    # ------------------------------------------------------------- codes
    async def get_code(self, code_id: str) -> AccessCode | None:
        raw = await self.redis.hget(f"{KEY}codes", code_id)  # type: ignore[misc]
        if raw is None:
            return None
        code = AccessCode.model_validate_json(raw)
        usage = await self.redis.hgetall(f"{KEY}usage:{code_id}")  # type: ignore[misc]
        if usage.get("last_used_at"):
            code.last_used_at = datetime.fromisoformat(usage["last_used_at"])
        code.logins = int(usage.get("logins", 0))
        code.visits = int(usage.get("visits", 0))
        counts = await self.redis.hgetall(f"{KEY}usage:{code_id}:ips")  # type: ignore[misc]
        seen = await self.redis.hgetall(f"{KEY}usage:{code_id}:seen")  # type: ignore[misc]
        code.ips = sorted(
            (
                IpUse(ip=ip, count=int(counts.get(ip, 0)), last_seen=datetime.fromisoformat(at))
                for ip, at in seen.items()
            ),
            key=lambda u: u.last_seen,
            reverse=True,
        )
        people = await self.redis.hvals(f"{KEY}usage:{code_id}:people")  # type: ignore[misc]
        code.people = sorted(
            (PersonUse.model_validate_json(p) for p in people), key=lambda p: p.last_seen, reverse=True
        )
        code.guests = int(usage.get("guests", 0))
        return code

    async def _save(self, code: AccessCode) -> None:
        await self.redis.hset(f"{KEY}codes", code.id, code.model_dump_json(include=STORED_FIELDS))  # type: ignore[misc]

    def _check_new_code(self, value: str) -> None:
        if not CODE_PATTERN.match(value):
            raise ValueError("A code is 4 to 64 lowercase letters, digits or dashes.")
        if any(env and _same(value, env.lower()) for env in self._env()):
            raise CodeTaken

    async def list_codes(self) -> list[AccessCode]:
        ids = await self.redis.hkeys(f"{KEY}codes")  # type: ignore[misc]
        codes = [c for i in ids if (c := await self.get_code(i))]
        return sorted(codes, key=lambda c: c.created_at, reverse=True)

    async def create_code(self, comment: str, code: str | None = None) -> AccessCode:
        value = (code or generate_code()).strip().lower()
        self._check_new_code(value)
        record = AccessCode(id=secrets.token_hex(6), code=value, comment=comment, created_at=datetime.now(UTC))
        if not await self.redis.hsetnx(f"{KEY}index", _digest(value), record.id):  # type: ignore[misc]
            raise CodeTaken
        await self._save(record)
        return record

    async def update_code(self, code_id: str, comment: str | None = None, code: str | None = None) -> AccessCode | None:
        """Changes the comment and/or the code. A new code replaces the old one (whose link stops
        working); people already signed in stay signed in, since sessions name the code's id."""
        record = await self.get_code(code_id)
        if record is None:
            return None
        if code is not None and (value := code.strip().lower()) != record.code:
            self._check_new_code(value)
            if not await self.redis.hsetnx(f"{KEY}index", _digest(value), code_id):  # type: ignore[misc]
                raise CodeTaken
            await self.redis.hdel(f"{KEY}index", _digest(record.code))  # type: ignore[misc]
            record.code = value
        if comment is not None:
            record.comment = comment
        await self._save(record)
        return await self.get_code(code_id)

    async def delete_code(self, code_id: str) -> bool:
        code = await self.get_code(code_id)
        if code is None:
            return False
        pipe = self.redis.pipeline()
        pipe.hdel(f"{KEY}codes", code_id)
        pipe.hdel(f"{KEY}index", _digest(code.code))
        pipe.delete(*(f"{KEY}usage:{code_id}{part}" for part in ("", ":ips", ":seen", ":people")))
        await pipe.execute()
        return True

    # ------------------------------------------------------------- activity log
    async def record(
        self,
        event: EventKind,
        request: Request,
        session: Session | None,
        detail: str = "",
        identity: Identity | None = None,
    ) -> None:
        """Logs an event. `identity` defaults to the one on the request (see identity_of)."""
        ip, agent = client_of(request)
        identity = identity or identity_of(request)
        entry = AccessEvent(
            at=datetime.now(UTC),
            event=event,
            who=session.who if session else None,
            label=session.label if session else "Wrong code",
            ip=ip,
            user_agent=agent,
            detail=detail[:200],
            person=identity.name if identity else "",
            email=identity.email if identity else "",
        )
        pipe = self.redis.pipeline()
        pipe.lpush(f"{KEY}log", entry.model_dump_json())
        account = account_key(session, identity) if session else None
        if account:
            stats = f"{KEY}account:{account}"
            pipe.hsetnx(stats, "first_seen", entry.at.isoformat())
            pipe.hset(stats, "last_seen", entry.at.isoformat())
            counter = ACCOUNT_COUNTERS.get(event)
            if counter:
                pipe.hincrby(stats, counter, 1)
        pipe.ltrim(f"{KEY}log", 0, LOG_LIMIT - 1)
        if session and session.who.startswith("code:"):
            usage = f"{KEY}usage:{session.who.removeprefix('code:')}"
            pipe.hset(usage, "last_used_at", entry.at.isoformat())
            pipe.hset(f"{usage}:seen", ip, entry.at.isoformat())
            if event in ("login", "visit"):
                pipe.hincrby(usage, "logins" if event == "login" else "visits", 1)
                pipe.hincrby(f"{usage}:ips", ip, 1)
            if identity and identity.kind in ("google", "email"):
                via: Literal["google", "email"] = "email" if identity.kind == "email" else "google"
                seen = PersonUse(name=identity.name, email=identity.email, last_seen=entry.at, via=via)
                pipe.hset(f"{usage}:people", identity.email, seen.model_dump_json())
            if event == "guest":
                pipe.hincrby(usage, "guests", 1)
        await pipe.execute()

    async def track(
        self,
        event: EventKind,
        request: Request,
        session: Session | None,
        detail: str = "",
        once_per_seconds: int | None = None,
        identity: Identity | None = None,
    ) -> None:
        """Logs what a visitor does. The admin's own use, and an open app, aren't tracked."""
        if session is None or session.role == "admin":
            return
        if once_per_seconds:
            ip, _ = client_of(request)
            seen = f"{KEY}seen:{session.who}:{ip}:{event}:{detail}"
            if not await self.redis.set(seen, "1", ex=once_per_seconds, nx=True):
                return
        await self.record(event, request, session, detail, identity)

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
        """Records report versions (archive id -> generation time) in an account's history."""
        if versions:
            await self.redis.zadd(f"{KEY}account:{account}:versions", {str(i): t for i, t in versions.items()})

    async def versions_of(self, account: str) -> set[int]:
        """The archive ids of the report versions an account had."""
        ids: list[str] = await self.redis.zrange(f"{KEY}account:{account}:versions", 0, -1)
        return {int(i) for i in ids}

    async def library(self, account: str) -> list[str]:
        """Slugs of the reports an account may open, newest first."""
        slugs: list[str] = await self.redis.zrevrange(f"{KEY}account:{account}:library", 0, -1)
        return slugs

    async def can_open(self, account: str, *slugs: str) -> bool:
        for slug in slugs:
            if await self.redis.zscore(f"{KEY}account:{account}:library", slug) is not None:
                return True
        return False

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
        """Every Google and email account that signed in, then Guest and the admin if they did
        anything; most recently seen first."""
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
        extra: list[tuple[AccountKind, str]] = [("guest", "Guest"), ("admin", "Admin")]
        for kind, name in extra:
            account = await self._account(kind, kind, name)
            if account.last_seen or account.reports:
                accounts.append(account)
        epoch = datetime.fromtimestamp(0, UTC)
        return sorted(accounts, key=lambda a: a.last_seen or epoch, reverse=True)

    async def events(self, limit: int) -> list[AccessEvent]:
        raw = await self.redis.lrange(f"{KEY}log", 0, limit - 1)  # type: ignore[misc]
        return [AccessEvent.model_validate_json(r) for r in raw]


class AccessGate:
    """Resolves the session for every /api request; refuses the app without one (when locked)
    and the admin routes without an admin session.

    Plain ASGI rather than BaseHTTPMiddleware, which gets in the way of the SSE stream."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if scope["type"] == "http" and path.startswith("/api/"):
            request = Request(scope)
            access: AccessStore = request.app.state.access
            session = await access.session_from_cookie(request.cookies.get(COOKIE))
            state = scope.setdefault("state", {})
            state["session"] = session
            state["identity"] = await access.identity_from_cookie(request.cookies.get(VISITOR_COOKIE))
            refusal: JSONResponse | None = None
            if path == "/api/admin" or path.startswith("/api/admin/"):
                if session is None or session.role != "admin":
                    refusal = JSONResponse(
                        {"detail": "This needs the admin code."}, status_code=403 if session else 401
                    )
            elif (
                path not in OPEN_PATHS
                and not path.startswith("/api/v1/")  # the public API: API keys, checked by app/public_api.py
                and not (scope.get("method") == "GET" and PREVIEW_PATH.match(path))
                and access.required
                and session is None
            ):
                refusal = JSONResponse({"detail": "Enter the access code to continue."}, status_code=401)
            if refusal is not None:
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ----------------------------------------------------------------- routes
router = APIRouter()


def _access(request: Request) -> AccessStore:
    return request.app.state.access  # type: ignore[no-any-return]


class VisitorIdentity(BaseModel):
    kind: IdentityKind
    name: str
    email: str


class AccessState(BaseModel):
    required: bool
    granted: bool
    role: Role | None
    google: bool  # Google sign-in is set up, so visitors are asked who they are
    email: bool  # so are email-and-password accounts
    report_emails: bool  # finished reports are emailed as PDFs to signed-in (non-guest) accounts
    identity: VisitorIdentity | None


def set_cookie(response: Response, request: Request, name: str, value: str) -> None:
    response.set_cookie(
        name,
        value,
        max_age=request.app.state.settings.access_cookie_days * 86400,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


class UnlockRequest(BaseModel):
    code: str = Field(max_length=200)


def _clean_comment(value: str | None) -> str | None:
    if value is None:
        return None
    value = " ".join(value.split())
    if not value:
        raise ValueError("Add a comment, e.g. who the code is for.")
    return value


def _clean_code(value: str | None) -> str | None:
    """Blank means "generate one" (new code) or "keep it" (update)."""
    return (value.strip() or None) if value else None


class NewCode(BaseModel):
    comment: str = Field(min_length=1, max_length=200)
    code: str | None = Field(default=None, max_length=64)

    _comment = field_validator("comment")(_clean_comment)
    _code = field_validator("code")(_clean_code)


class CodeUpdate(BaseModel):
    comment: str | None = Field(default=None, max_length=200)
    code: str | None = Field(default=None, max_length=64)

    _comment = field_validator("comment")(_clean_comment)
    _code = field_validator("code")(_clean_code)


@router.get("/api/access")
async def access_state(request: Request) -> JSONResponse:
    access, session, identity = _access(request), session_of(request), identity_of(request)
    # Called once per page load, so it doubles as the "visited the site" signal.
    await access.track("visit", request, session, once_per_seconds=VISIT_EVERY_SECONDS)
    state = AccessState(
        required=access.required,
        granted=session is not None or not access.required,
        role=session.role if session else None,
        google=request.app.state.settings.google_enabled,
        email=request.app.state.settings.email_enabled,
        report_emails=request.app.state.settings.email_enabled and request.app.state.settings.email_reports,
        identity=VisitorIdentity(kind=identity.kind, name=identity.name, email=identity.email) if identity else None,
    )
    return JSONResponse(state.model_dump(), headers={"Cache-Control": "no-store"})


@router.post("/api/access", responses={401: {}, 429: {}})
async def unlock(body: UnlockRequest, request: Request) -> JSONResponse:
    access, cfg = _access(request), request.app.state.settings
    if not access.required:
        return JSONResponse({"role": None})
    ip, _ = client_of(request)
    if await access.failures(ip) >= cfg.access_attempts_per_15_min:
        return JSONResponse(
            {"detail": "Too many wrong codes. Try again in 15 minutes."},
            status_code=429,
            headers={"Retry-After": str(FAIL_WINDOW_SECONDS)},
        )
    session = await access.unlock(body.code)
    if session is None:
        await access.record_failure(ip)
        await access.record("failed", request, None)
        return JSONResponse({"detail": "That code isn't right."}, status_code=401)
    await access.record("login", request, session)
    response = JSONResponse({"role": session.role})
    set_cookie(response, request, COOKIE, await access.cookie_for(session))
    return response


@router.post("/api/access/guest", status_code=204)
async def continue_as_guest(request: Request) -> Response:
    """The visitor chose not to sign in (with Google or an email account)."""
    access = _access(request)
    await access.track("guest", request, session_of(request), identity=GUEST)
    response = Response(status_code=204)
    set_cookie(response, request, VISITOR_COOKIE, await access.identity_cookie(GUEST))
    return response


@router.post("/api/access/logout", status_code=204)
async def logout(request: Request) -> Response:
    session = session_of(request)
    if session is not None:
        await _access(request).record("logout", request, session)
    response = Response(status_code=204)
    for name in (COOKIE, VISITOR_COOKIE):
        response.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")
    return response


@router.get("/api/admin/codes")
async def list_codes(request: Request) -> list[AccessCode]:
    return await _access(request).list_codes()


@router.post("/api/admin/codes", status_code=201, responses={409: {}, 422: {}})
async def create_code(body: NewCode, request: Request) -> AccessCode:
    try:
        return await _access(request).create_code(body.comment, body.code)
    except CodeTaken:
        raise HTTPException(409, "That code is already in use.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None


@router.patch("/api/admin/codes/{code_id}", responses={404: {}, 409: {}, 422: {}})
async def update_code(code_id: str, body: CodeUpdate, request: Request) -> AccessCode:
    try:
        updated = await _access(request).update_code(code_id, body.comment, body.code)
    except CodeTaken:
        raise HTTPException(409, "That code is already in use.") from None
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    if updated is None:
        raise HTTPException(404, "No such code.")
    return updated


@router.delete("/api/admin/codes/{code_id}", status_code=204)
async def delete_code(code_id: str, request: Request) -> Response:
    if not await _access(request).delete_code(code_id):
        raise HTTPException(404, "No such code.")
    return Response(status_code=204)


@router.get("/api/admin/accounts")
async def list_accounts(request: Request) -> list[Account]:
    from app.billing import BillingStore  # app.billing imports this module

    store = request.app.state.store
    billing = BillingStore(_access(request))
    accounts = await _access(request).list_accounts()
    for account in accounts:
        state = await billing.state(account.key)
        account.plan, account.plan_source = state.plan, state.source
        for owned in account.reports:
            report = await store.get_report(owned.slug)
            owned.company = report.company if report else None
    return accounts


@router.get("/api/admin/log")
async def activity_log(request: Request, limit: Annotated[int, Query(ge=1, le=LOG_LIMIT)] = 500) -> list[AccessEvent]:
    return await _access(request).events(limit)
