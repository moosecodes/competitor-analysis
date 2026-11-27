"""Who may use the app, and a log of what they do.

Codes and roles:
  ADMIN_CODE   (env)    role "admin": the whole app plus the admin panel
  ACCESS_CODE  (env)    role "visitor": a shared code
  stored codes          role "visitor": one per person, created in the admin panel with a comment

Entering a code sets a signed, HttpOnly session cookie naming who entered it. The session
is re-checked on every request, so deleting a code (or changing an env code) signs its
holders out. With neither env code set the app is open and nothing is logged.

Keys (prefixed `compete:access:`; none expire, so Redis's volatile-lru never evicts them):
  secret                      HMAC key for session cookies, created on first use
  codes                       Hash: code id -> AccessCode JSON
  index                       Hash: sha256(code) -> code id
  usage:{id}                  Hash: last_used_at, logins, visits
  usage:{id}:ips              Hash: IP -> sign-ins + visits from it
  usage:{id}:seen             Hash: IP -> when it was last used from there
  log                         List of AccessEvent JSON, newest first, capped at LOG_LIMIT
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
LOG_LIMIT = 5000
FAIL_WINDOW_SECONDS = 15 * 60
VISIT_EVERY_SECONDS = 30 * 60  # one "visit" per person and IP per half hour, not per page load
VIEW_EVERY_SECONDS = 10 * 60  # likewise for viewing the same report
# Reachable without a code: the deploy health check, the header chip and the lock screen itself.
OPEN_PATHS = {"/api/health", "/api/meta", "/api/access", "/api/access/logout"}

CODE_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i
CODE_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{3,63}$")

Role = Literal["visitor", "admin"]
EventKind = Literal["login", "visit", "view_report", "generate", "logout", "failed"]


class IpUse(BaseModel):
    ip: str
    count: int  # sign-ins + visits from this address
    last_seen: datetime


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


STORED_FIELDS = {"id", "code", "comment", "created_at"}


class AccessEvent(BaseModel):
    at: datetime
    event: EventKind
    who: str | None = None  # "admin:…", "shared:…" or "code:<id>"; None for a wrong code
    label: str  # the code's comment when it happened, "Shared code", "Admin" or "Wrong code"
    ip: str
    user_agent: str = ""
    detail: str = ""  # report slug or company name


@dataclass(frozen=True)
class Session:
    role: Role
    who: str
    label: str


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

    async def cookie_for(self, session: Session) -> str:
        sig = hmac.new(await self._key(), session.who.encode(), hashlib.sha256).hexdigest()
        return f"{session.who}.{sig}"

    async def session_from_cookie(self, value: str | None) -> Session | None:
        if not value or "." not in value:
            return None
        who, _, sig = value.rpartition(".")
        expected = hmac.new(await self._key(), who.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(sig, expected):
            return None
        kind, _, ident = who.partition(":")
        admin, shared = self._env()
        if kind == "admin" and admin and ident == _fingerprint(admin):
            return Session("admin", who, "Admin")
        if kind == "shared" and shared and ident == _fingerprint(shared):
            return Session("visitor", who, "Shared code")
        if kind == "code" and (code := await self.get_code(ident)):
            return Session("visitor", who, code.comment)
        return None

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
        pipe.delete(f"{KEY}usage:{code_id}", f"{KEY}usage:{code_id}:ips", f"{KEY}usage:{code_id}:seen")
        await pipe.execute()
        return True

    # ------------------------------------------------------------- activity log
    async def record(self, event: EventKind, request: Request, session: Session | None, detail: str = "") -> None:
        ip, agent = client_of(request)
        entry = AccessEvent(
            at=datetime.now(UTC),
            event=event,
            who=session.who if session else None,
            label=session.label if session else "Wrong code",
            ip=ip,
            user_agent=agent,
            detail=detail[:200],
        )
        pipe = self.redis.pipeline()
        pipe.lpush(f"{KEY}log", entry.model_dump_json())
        pipe.ltrim(f"{KEY}log", 0, LOG_LIMIT - 1)
        if session and session.who.startswith("code:"):
            usage = f"{KEY}usage:{session.who.removeprefix('code:')}"
            pipe.hset(usage, "last_used_at", entry.at.isoformat())
            pipe.hset(f"{usage}:seen", ip, entry.at.isoformat())
            if event in ("login", "visit"):
                pipe.hincrby(usage, "logins" if event == "login" else "visits", 1)
                pipe.hincrby(f"{usage}:ips", ip, 1)
        await pipe.execute()

    async def track(
        self,
        event: EventKind,
        request: Request,
        session: Session | None,
        detail: str = "",
        once_per_seconds: int | None = None,
    ) -> None:
        """Logs what a visitor does. The admin's own use, and an open app, aren't tracked."""
        if session is None or session.role == "admin":
            return
        if once_per_seconds:
            ip, _ = client_of(request)
            seen = f"{KEY}seen:{session.who}:{ip}:{event}:{detail}"
            if not await self.redis.set(seen, "1", ex=once_per_seconds, nx=True):
                return
        await self.record(event, request, session, detail)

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
            scope.setdefault("state", {})["session"] = session
            refusal: JSONResponse | None = None
            if path == "/api/admin" or path.startswith("/api/admin/"):
                if session is None or session.role != "admin":
                    refusal = JSONResponse(
                        {"detail": "This needs the admin code."}, status_code=403 if session else 401
                    )
            elif path not in OPEN_PATHS and access.required and session is None:
                refusal = JSONResponse({"detail": "Enter the access code to continue."}, status_code=401)
            if refusal is not None:
                await refusal(scope, receive, send)
                return
        await self.app(scope, receive, send)


# ----------------------------------------------------------------- routes
router = APIRouter()


def _access(request: Request) -> AccessStore:
    return request.app.state.access  # type: ignore[no-any-return]


class AccessState(BaseModel):
    required: bool
    granted: bool
    role: Role | None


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
    access, session = _access(request), session_of(request)
    # Called once per page load, so it doubles as the "visited the site" signal.
    await access.track("visit", request, session, once_per_seconds=VISIT_EVERY_SECONDS)
    state = AccessState(
        required=access.required,
        granted=session is not None or not access.required,
        role=session.role if session else None,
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
    response.set_cookie(
        COOKIE,
        await access.cookie_for(session),
        max_age=cfg.access_cookie_days * 86400,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )
    return response


@router.post("/api/access/logout", status_code=204)
async def logout(request: Request) -> Response:
    session = session_of(request)
    if session is not None:
        await _access(request).record("logout", request, session)
    response = Response(status_code=204)
    response.delete_cookie(COOKIE, path="/", secure=True, httponly=True, samesite="lax")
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


@router.get("/api/admin/log")
async def activity_log(request: Request, limit: Annotated[int, Query(ge=1, le=LOG_LIMIT)] = 500) -> list[AccessEvent]:
    return await _access(request).events(limit)
