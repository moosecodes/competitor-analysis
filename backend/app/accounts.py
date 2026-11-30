"""Accounts with an email address and password, offered after the access code (next to
Google sign-in and guest; see app/access.py).

  POST /api/access/account/register        {name, email, password} -> 202 {token, ...}
      Emails a 6-digit code to confirm the address. Nothing is saved as an account yet:
      the name and password hash wait, with the code, under the returned token.
  POST /api/access/account/confirm         {token, code} -> 204 + visitor cookie
      Makes the account and signs in. Needs both the token (only the browser that
      registered has it) and the code (only the inbox has it).
  POST /api/access/account/confirm/resend  {token} -> 202: a new code for that sign-up
  POST /api/access/account/login           {email, password} -> 204 + visitor cookie
  POST /api/access/account/reset           {email} -> 202: emails a reset code (if there's an account)
  POST /api/access/account/reset/finish    {email, code, password} -> 204 + visitor cookie
      Sets the new password and signs out every other browser.

Signing up (register, confirm, resend) needs the access-code session. Logging in and
resetting a password don't: they only work for an account that already exists, and without
a code session they also set a "member" session (app/access.py), so an existing account is
its own way in.

Security (and why it's built this way):
- Passwords: Argon2id; new ones checked for length and against known breaches
  (app/passwords.py). A reset bumps the account's session version, which is in the
  visitor cookie, so every browser signed in with the old password is signed out.
- Confirmation is bound to the registering browser. If confirming only took the emailed
  code, someone could register your address with their password while your own sign-up
  was pending, and you'd confirm their account by typing the latest code you received.
- No account discovery: registering an address that already has an account answers the
  same (a token and 202), and that address gets an "you already have an account" email
  instead of a code; a reset for an unknown address answers 202 and sends nothing; a
  wrong address and a wrong password give the same 401, after the same Argon2 work. Emails
  are sent after the response, so their timing can't tell the cases apart either.
- Codes come from `secrets`, live CODE_SECONDS, are stored only as an HMAC keyed with the
  server secret, allow MAX_ATTEMPTS guesses and work once, even when raced.
- Limits: a minute between emails to an address, SENDS_PER_ADDRESS_PER_HOUR per address
  and SENDS_PER_IP_PER_HOUR per client; LOGIN_FAILS_PER_ADDRESS wrong passwords per
  address and LOGIN_FAILS_PER_IP per client in LOGIN_WINDOW_SECONDS, then 429. They're
  counted by address whether or not it has an account, so they reveal nothing either.
"""

import hmac
import logging
import re
import secrets
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator
from redis.exceptions import WatchError

from app.access import (
    COOKIE,
    KEY,
    VISITOR_COOKIE,
    AccessStore,
    EmailAccount,
    Identity,
    _digest,
    client_of,
    session_of,
    set_cookie,
)
from app.config import Settings
from app.mailer import Mailer, MailError
from app.passwords import BreachChecker, hash_password, needs_rehash, problem_with, verify_password

log = logging.getLogger("compete.accounts")

CODE_SECONDS = 15 * 60
MAX_ATTEMPTS = 5
RESEND_WAIT_SECONDS = 60
SENDS_PER_ADDRESS_PER_HOUR = 5
SENDS_PER_IP_PER_HOUR = 10
LOGIN_WINDOW_SECONDS = 15 * 60
LOGIN_FAILS_PER_ADDRESS = 10
LOGIN_FAILS_PER_IP = 30

_LABEL = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
# One address, no spaces, control characters or brackets: enough to catch typos; the
# emailed code proves the rest.
EMAIL_PATTERN = re.compile(rf"^[^@\s\x00-\x1f\x7f<>()\[\],;:\"\\]{{1,64}}@{_LABEL}(?:\.{_LABEL})+$")
CODE_PATTERN = re.compile(r"^\d{6}$")

WRONG_CODE = "That code isn't right, or it has expired. Check the latest email, or ask for a new code."
USED_UP = "Too many wrong codes. Ask for a new one."
WRONG_LOGIN = "That email and password don't match. Check them, or reset your password."

router = APIRouter(prefix="/api/access/account")


# ------------------------------------------------------------------ request bodies
def _email(value: str) -> str:
    value = value.strip().lower()
    if not EMAIL_PATTERN.match(value):
        raise ValueError("Enter an email address, like jane@example.com.")
    return value


def _code(value: str) -> str:
    value = re.sub(r"[\s-]", "", value)  # "123 456" and "123-456" are fine
    if not CODE_PATTERN.match(value):
        raise ValueError("The code is 6 digits.")
    return value


class Register(BaseModel):
    name: str = Field(max_length=200)
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)

    _email = field_validator("email")(_email)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Enter your name.")
        if len(value) > 80 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
            raise ValueError("Use at most 80 characters for your name.")
        return value


class Confirm(BaseModel):
    token: str = Field(min_length=20, max_length=100)
    code: str = Field(max_length=20)

    _code = field_validator("code")(_code)


class Resend(BaseModel):
    token: str = Field(min_length=20, max_length=100)


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=1024)

    _email = field_validator("email")(_email)


class ResetStart(BaseModel):
    email: str = Field(max_length=254)

    _email = field_validator("email")(_email)


class ResetFinish(ResetStart):
    code: str = Field(max_length=20)
    password: str = Field(max_length=1024)

    _code = field_validator("code")(_code)


class Started(BaseModel):
    expires_in_seconds: int = CODE_SECONDS
    resend_after_seconds: int = RESEND_WAIT_SECONDS


class Registered(Started):
    token: str


# ------------------------------------------------------------------ helpers
def _ready(request: Request, needs_code: bool = True) -> tuple[AccessStore, Mailer]:
    """The access store and mailer, once accounts are set up and (for signing up) the visitor
    has a code session. Logging in to an existing account, and resetting its password, don't
    need one."""
    settings: Settings = request.app.state.settings
    access: AccessStore = request.app.state.access
    mailer: Mailer | None = getattr(request.app.state, "mailer", None)
    if not settings.email_enabled or mailer is None:
        raise HTTPException(404, "Email accounts aren't set up.")
    if needs_code and access.required and session_of(request) is None:
        raise HTTPException(401, "Enter the access code to continue.")  # AccessGate already refuses this
    return access, mailer


def _too_many(message: str, seconds: int) -> HTTPException:
    return HTTPException(429, message, headers={"Retry-After": str(max(1, seconds))})


async def _count(access: AccessStore, key: str, window: int) -> int:
    pipe = access.redis.pipeline()
    pipe.incr(key)
    pipe.expire(key, window, nx=True)
    count, _ = await pipe.execute()
    return int(count)


async def _address(access: AccessStore, email: str) -> str:
    """The address's HMAC: names it in Redis keys without revealing it."""
    return await access.keyed_digest(f"email:{email}")


async def _may_email(access: AccessStore, request: Request, h: str) -> None:
    """Applies the sending limits (raising 429) and starts the wait before the next email.
    Called before anything depends on whether the address has an account."""
    ip, _ = client_of(request)
    wait_key = f"{KEY}email_wait:{h}"
    wait = int(await access.redis.ttl(wait_key))
    if wait > 0:
        raise _too_many(f"An email was just sent. You can ask for another in {wait} seconds.", wait)
    if await _count(access, f"{KEY}email_ip:{ip}", 3600) > SENDS_PER_IP_PER_HOUR:
        raise _too_many("Too many emails asked for from here. Try again in an hour.", 3600)
    if await _count(access, f"{KEY}email_sends:{h}", 3600) > SENDS_PER_ADDRESS_PER_HOUR:
        raise _too_many("Too many emails sent to this address. Try again in an hour.", 3600)
    if not await access.redis.set(wait_key, "1", ex=RESEND_WAIT_SECONDS, nx=True):  # two clicks at once
        raise _too_many("An email was just sent. You can ask for another in a minute.", RESEND_WAIT_SECONDS)


def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


async def _code_digest(access: AccessStore, scope: str, code: str) -> str:
    return await access.keyed_digest(f"code:{scope}:{code}")


async def _use_code(access: AccessStore, key: str, scope: str, code: str) -> dict[str, str]:
    """Checks a code stored at `key` and uses it up; returns the record. Raises 400 when it's
    wrong, used, expired or out of attempts. Each call counts as an attempt."""
    record: dict[str, str] = await access.redis.hgetall(key)  # type: ignore[misc]
    if not record.get("digest"):
        raise HTTPException(400, WRONG_CODE)
    pipe = access.redis.pipeline()
    pipe.hincrby(key, "attempts", 1)  # counted before checking, so parallel guesses all count
    pipe.ttl(key)
    attempts, ttl = await pipe.execute()
    if ttl < 0:  # it expired in between and hincrby made a new key without an expiry
        await access.redis.delete(key)
        raise HTTPException(400, WRONG_CODE)
    if int(attempts) > MAX_ATTEMPTS:
        await access.redis.delete(key)
        raise HTTPException(400, USED_UP)
    if not hmac.compare_digest(record["digest"], await _code_digest(access, scope, code)):
        if int(attempts) >= MAX_ATTEMPTS:
            await access.redis.delete(key)
            raise HTTPException(400, USED_UP)
        raise HTTPException(400, WRONG_CODE)
    # Single use: of two requests with the right code, only the one that deletes it goes on.
    if not await access.redis.delete(key):
        raise HTTPException(400, WRONG_CODE)
    return record


def _send_later(background: BackgroundTasks, mailer: Mailer, to: str, message: tuple[str, str, str]) -> None:
    """Sends after the response, so how long sending takes can't reveal which email it was."""

    async def send() -> None:
        try:
            await mailer.send(to, *message)
        except MailError as exc:
            log.warning("Couldn't send account email: %s", exc)
        except Exception:
            log.exception("Couldn't send account email")

    background.add_task(send)


async def _find(access: AccessStore, email: str) -> EmailAccount | None:
    account_id: str | None = await access.redis.hget(f"{KEY}email_index", _digest(email))  # type: ignore[misc]
    return await access.email_account(account_id) if account_id else None


async def _save(access: AccessStore, account: EmailAccount) -> None:
    await access.redis.hset(f"{KEY}email_people", account.id, account.model_dump_json())  # type: ignore[misc]


async def _rehash(access: AccessStore, account: EmailAccount, password: str) -> None:
    """Upgrades a hash made with older settings, unless the password changed meanwhile."""
    new_hash = await hash_password(password)
    async with access.redis.pipeline(transaction=True) as pipe:
        try:
            await pipe.watch(f"{KEY}email_people")
            current = await access.email_account(account.id)
            if current is None or current.password_hash != account.password_hash:
                return
            current.password_hash = new_hash
            pipe.multi()  # type: ignore[no-untyped-call]
            pipe.hset(f"{KEY}email_people", account.id, current.model_dump_json())
            await pipe.execute()
        except WatchError:
            pass  # changed meanwhile: the next sign-in tries again


async def _check_new_password(request: Request, password: str, email: str) -> None:
    problem = problem_with(password, email)
    if problem is None:
        checker: BreachChecker | None = getattr(request.app.state, "breach_checker", None)
        seen = await checker.times_seen(password) if checker else None
        if seen:
            problem = "This password has appeared in a data breach, so attackers try it first. Choose a different one."
    if problem:
        raise HTTPException(422, problem)


async def _signed_in(request: Request, access: AccessStore, account: EmailAccount) -> Response:
    identity = Identity("email", name=account.name, email=account.email, sub=account.id)
    session = session_of(request)
    response = Response(status_code=204)
    if session is None and access.required:  # logged in without a code: the account is the way in
        session = access.member_session(identity, account.session_version)
        set_cookie(response, request, COOKIE, await access.cookie_for(session))
    elif session is not None and session.who.startswith("member:email:"):
        # A member session names the password's version: a reset needs a new one.
        session = access.member_session(identity, account.session_version)
        set_cookie(response, request, COOKIE, await access.cookie_for(session))
    await access.track("email", request, session, identity=identity)
    set_cookie(response, request, VISITOR_COOKIE, await access.identity_cookie(identity, account.session_version))
    return response


# ------------------------------------------------------------------ emails
_STYLE = 'style="font-family:system-ui,sans-serif;font-size:16px;line-height:1.5;color:#1a1a1a"'
_CODE_STYLE = 'style="font-size:32px;font-weight:700;letter-spacing:6px;margin:8px 0 16px"'


def _code_email(code: str, purpose: Literal["confirm", "reset"]) -> tuple[str, str, str]:
    """No user input goes into an email: only the code (digits) and fixed text."""
    if purpose == "confirm":
        subject, lead = "Confirm your email for Compete", "Your Compete confirmation code is"
        tail = "Enter it to finish making your account. It works for 15 minutes."
        ignore = "If you didn't sign up, ignore this email: no account is made without the code."
    else:
        subject, lead = "Reset your Compete password", "Your Compete password reset code is"
        tail = "Enter it with your new password. It works for 15 minutes."
        ignore = "If you didn't ask to reset your password, ignore this email: your password stays the same."
    text = f"{lead} {code}\n\n{tail}\n{ignore}\n"
    html = f"<div {_STYLE}><p>{lead}</p><p {_CODE_STYLE}>{code}</p><p>{tail}</p><p>{ignore}</p></div>"
    return subject, text, html


def _already_registered_email() -> tuple[str, str, str]:
    subject = "You already have a Compete account"
    body = (
        "Someone tried to make a Compete account with this email address, but you already have one. "
        "Sign in with your password, or use “Forgot password?” to reset it. "
        "If it wasn't you, ignore this email: nothing has changed."
    )
    return subject, body + "\n", f"<div {_STYLE}><p>{body}</p></div>"


# ------------------------------------------------------------------ routes
@router.post("/register", status_code=202, responses={404: {}, 422: {}, 429: {}})
async def register(body: Register, request: Request, background: BackgroundTasks) -> Registered:
    """Starts a sign-up: emails a confirmation code. The same answer whether or not the
    address already has an account (if it does, that address is told so instead)."""
    access, mailer = _ready(request)
    await _check_new_password(request, body.password, body.email)
    h = await _address(access, body.email)
    await _may_email(access, request, h)
    password_hash = await hash_password(body.password)  # always: the same work either way

    token = secrets.token_urlsafe(32)
    existing = await _find(access, body.email)
    pending = {
        "email": body.email,
        "name": body.name,
        "password_hash": password_hash if existing is None else "",
        "h": h,
    }
    code = _new_code()
    key = f"{KEY}email_code:confirm:{await access.keyed_digest(token)}"
    # An existing account's sign-up gets a code that's never sent, so confirming it fails
    # like a wrong code, and resending it behaves the same, limits included.
    record = {**pending, "digest": await _code_digest(access, token, code), "attempts": 0}
    pipe = access.redis.pipeline()
    pipe.hset(key, mapping=record)
    pipe.expire(key, CODE_SECONDS)
    await pipe.execute()
    _send_later(
        background,
        mailer,
        body.email,
        _code_email(code, "confirm") if existing is None else _already_registered_email(),
    )
    return Registered(token=token)


@router.post("/confirm/resend", status_code=202, responses={400: {}, 404: {}, 429: {}})
async def resend_confirmation(body: Resend, request: Request, background: BackgroundTasks) -> Started:
    """A new confirmation code for a sign-up in progress (the old one stops working)."""
    access, mailer = _ready(request)
    key = f"{KEY}email_code:confirm:{await access.keyed_digest(body.token)}"
    record: dict[str, str] = await access.redis.hgetall(key)  # type: ignore[misc]
    if not record.get("h"):
        raise HTTPException(400, "This sign-up has expired. Start again.")
    await _may_email(access, request, record["h"])
    existing = await _find(access, record["email"])
    code = _new_code()
    pipe = access.redis.pipeline()
    pipe.hset(key, mapping={"digest": await _code_digest(access, body.token, code), "attempts": 0})
    pipe.expire(key, CODE_SECONDS)
    await pipe.execute()
    message = (
        _code_email(code, "confirm")
        if existing is None and record.get("password_hash")
        else _already_registered_email()
    )
    _send_later(background, mailer, record["email"], message)
    return Started()


@router.post("/confirm", status_code=204, responses={400: {}, 404: {}})
async def confirm(body: Confirm, request: Request) -> Response:
    """Finishes a sign-up: makes the account and signs in."""
    access, _ = _ready(request)
    key = f"{KEY}email_code:confirm:{await access.keyed_digest(body.token)}"
    record = await _use_code(access, key, body.token, body.code)
    if not record.get("password_hash"):
        raise HTTPException(400, WRONG_CODE)  # an existing account's sign-up: its code was never sent
    email = record["email"]
    account_id = secrets.token_hex(12)
    index, digest = f"{KEY}email_index", _digest(email)
    # hsetnx: if the address got an account meanwhile (another sign-up confirmed first), keep that one.
    if not await access.redis.hsetnx(index, digest, account_id):  # type: ignore[misc]
        if await _find(access, email) is not None:
            raise HTTPException(400, "This address already has an account. Sign in, or reset your password.")
        # The index names an account that was never saved (a crash between the two writes):
        # claim the address rather than leave it unusable.
        await access.redis.hset(index, digest, account_id)  # type: ignore[misc]
    now = datetime.now(UTC)
    account = EmailAccount(
        id=account_id,
        email=email,
        name=record["name"],
        password_hash=record["password_hash"],
        verified=True,
        first_seen=now,
        last_seen=now,
    )
    await _save(access, account)
    return await _signed_in(request, access, account)


@router.post("/login", status_code=204, responses={400: {}, 404: {}, 429: {}})
async def login(body: Login, request: Request) -> Response:
    access, _ = _ready(request, needs_code=False)
    ip, _ = client_of(request)
    h = await _address(access, body.email)
    address_fails, ip_fails = f"{KEY}login_fail:{h}", f"{KEY}login_fail_ip:{ip}"
    if int(await access.redis.get(address_fails) or 0) >= LOGIN_FAILS_PER_ADDRESS:
        wait = int(await access.redis.ttl(address_fails))
        raise _too_many(
            "Too many wrong passwords for this address. Try again in 15 minutes, or reset your password.",
            wait if wait > 0 else LOGIN_WINDOW_SECONDS,
        )
    if int(await access.redis.get(ip_fails) or 0) >= LOGIN_FAILS_PER_IP:
        wait = int(await access.redis.ttl(ip_fails))
        raise _too_many(
            "Too many wrong passwords from here. Try again in 15 minutes.", wait if wait > 0 else LOGIN_WINDOW_SECONDS
        )

    account = await _find(access, body.email)
    if not await verify_password(account.password_hash if account else None, body.password) or account is None:
        await _count(access, address_fails, LOGIN_WINDOW_SECONDS)
        await _count(access, ip_fails, LOGIN_WINDOW_SECONDS)
        await access.record("failed", request, session_of(request), detail="Wrong email or password")
        raise HTTPException(400, WRONG_LOGIN)  # not 401: in this app that means "enter the access code"

    await access.redis.delete(address_fails)
    if needs_rehash(account.password_hash):
        await _rehash(access, account, body.password)
    # Nothing else is written here: the record was read before the ~20 ms password check,
    # and saving it back could undo a password reset made meanwhile. (When the account was
    # last seen is kept with its stats, by track().)
    return await _signed_in(request, access, account)


@router.post("/reset", status_code=202, responses={404: {}, 429: {}})
async def start_reset(body: ResetStart, request: Request, background: BackgroundTasks) -> Started:
    """Emails a reset code if the address has an account. The same answer either way."""
    access, mailer = _ready(request, needs_code=False)
    h = await _address(access, body.email)
    await _may_email(access, request, h)
    if await _find(access, body.email) is not None:
        code = _new_code()
        key = f"{KEY}email_code:reset:{h}"
        pipe = access.redis.pipeline()
        pipe.delete(key)  # a new code replaces the last one, and its attempts start again
        pipe.hset(key, mapping={"digest": await _code_digest(access, h, code), "attempts": 0})
        pipe.expire(key, CODE_SECONDS)
        await pipe.execute()
        _send_later(background, mailer, body.email, _code_email(code, "reset"))
    return Started()


@router.post("/reset/finish", status_code=204, responses={400: {}, 404: {}, 422: {}})
async def finish_reset(body: ResetFinish, request: Request) -> Response:
    """Sets a new password with the emailed code, signs in, and signs out everywhere else."""
    access, _ = _ready(request, needs_code=False)
    await _check_new_password(request, body.password, body.email)  # before the code, so a typo costs no attempt
    h = await _address(access, body.email)
    await _use_code(access, f"{KEY}email_code:reset:{h}", h, body.code)
    account = await _find(access, body.email)
    if account is None:
        raise HTTPException(400, WRONG_CODE)
    account.password_hash = await hash_password(body.password)
    account.session_version += 1
    account.last_seen = datetime.now(UTC)
    await _save(access, account)
    await access.redis.delete(f"{KEY}login_fail:{h}")
    return await _signed_in(request, access, account)
