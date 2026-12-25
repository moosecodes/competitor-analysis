"""Email-and-password accounts (app/accounts.py, app/passwords.py, app/mailer.py)."""

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator, Sequence

import fakeredis
import httpx
import pytest
from fastapi import FastAPI
from pydantic import ValidationError

from app.accounts import (
    LOGIN_FAILS_PER_ADDRESS,
    LOGIN_FAILS_PER_IP,
    MAX_ATTEMPTS,
    SENDS_PER_ADDRESS_PER_HOUR,
    SENDS_PER_IP_PER_HOUR,
)
from app.api import create_app
from app.mailer import Attachment, MailError, ResendMailer
from app.passwords import HibpChecker, hash_password, needs_rehash, problem_with, verify_password
from app.store import Store
from tests.fakes import make_settings
from tests.test_access import ADMIN_EMAIL, as_admin, client
from tests.test_api import FakeQueue

JANE = "jane@acme.example"
PASSWORD = "correct horse battery!"
OTHER_PASSWORD = "tangerine submarine 42?"
BREACHED = "password123456!"


class FakeMailer:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []
        self.fail = False

    async def send(self, to: str, subject: str, text: str, html: str, attachments: Sequence[Attachment] = ()) -> None:
        if self.fail:
            raise MailError("Resend answered 500")
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})

    def to(self, address: str) -> list[dict[str, str]]:
        return [m for m in self.sent if m["to"] == address]

    def code(self, address: str = JANE, nth: int = -1) -> str:
        message = [m for m in self.to(address) if re.search(r"\b\d{6}\b", m["text"])][nth]
        found = re.search(r"\b(\d{6})\b", message["text"])
        assert found
        return found.group(1)


class FakeBreaches:
    def __init__(self) -> None:
        self.down = False
        self.checked: list[str] = []

    async def times_seen(self, password: str) -> int | None:
        self.checked.append(password)
        if self.down:
            return None
        return 31_000 if password == BREACHED else 0


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture
def breaches() -> FakeBreaches:
    return FakeBreaches()


def email_settings(**overrides: object) -> dict[str, object]:
    return {
        "admin_emails": ADMIN_EMAIL,
        "resend_api_key": "re_test_placeholder",
        "email_from": "Compete <sign-in@compete.example>",
        **overrides,
    }


@pytest.fixture
async def app(mailer: FakeMailer, breaches: FakeBreaches) -> AsyncIterator[FastAPI]:
    settings = make_settings(**email_settings())
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue(), mailer=mailer, breach_checker=breaches)
    async with application.router.lifespan_context(application):
        yield application


def redis_of(app: FastAPI) -> fakeredis.FakeAsyncRedis:
    return app.state.store.redis  # type: ignore[no-any-return]


async def skip_wait(app: FastAPI) -> None:
    """As if a minute had passed since the last email."""
    redis = redis_of(app)
    for key in await redis.keys("compete:access:email_wait:*"):
        await redis.delete(key)


async def register(
    c: httpx.AsyncClient, email: str = JANE, password: str = PASSWORD, name: str = "Jane Doe"
) -> httpx.Response:
    return await c.post("/api/access/account/register", json={"name": name, "email": email, "password": password})


async def confirm(c: httpx.AsyncClient, token: str, code: str) -> httpx.Response:
    return await c.post("/api/access/account/confirm", json={"token": token, "code": code})


async def sign_in(c: httpx.AsyncClient, email: str = JANE, password: str = PASSWORD) -> httpx.Response:
    return await c.post("/api/access/account/login", json={"email": email, "password": password})


async def identity(c: httpx.AsyncClient) -> object:
    return (await c.get("/api/access")).json()["identity"]


async def make_account(app: FastAPI, mailer: FakeMailer, email: str = JANE, password: str = PASSWORD) -> None:
    async with client(app, ip="198.51.100.200") as c:
        token = (await register(c, email, password)).json()["token"]
        assert (await confirm(c, token, mailer.code(email))).status_code == 204
    await skip_wait(app)


def wrong(code: str) -> str:
    return f"{(int(code) + 1) % 1_000_000:06d}"


# ------------------------------------------------------------------ set-up


async def test_offered_only_when_configured(app: FastAPI) -> None:
    settings = make_settings()
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    plain = create_app(settings=settings, store=store, queue=FakeQueue())
    async with plain.router.lifespan_context(plain), client(plain) as c:
        assert (await c.get("/api/access")).json()["email"] is False
        assert (await register(c)).status_code == 404
        assert (await sign_in(c)).status_code == 404
    async with client(app) as c:
        assert (await c.get("/api/access")).json()["email"] is True


@pytest.mark.parametrize(
    "overrides",
    [
        {"email_from": None},
        {"resend_api_key": None},
        {"email_from": "Compete <a@b.example>\r\nBcc: x@evil.example"},
        {"email_from": "no address"},
    ],
)
def test_settings_need_both_and_one_clean_sender(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make_settings(**email_settings(**overrides))


async def test_anyone_can_sign_up_without_being_signed_in(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        assert (await c.get("/api/access")).json()["granted"] is False
        started = await register(c)
        assert started.status_code == 202
        assert (await confirm(c, started.json()["token"], mailer.code())).status_code == 204
        assert (await c.get("/api/access")).json()["granted"] is True
        assert (await c.get("/api/account")).json()["account"].startswith("email:")


async def test_logging_in_and_resetting_get_nowhere_without_an_account(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        assert (await sign_in(c)).status_code == 400
        assert (await c.post("/api/access/account/reset", json={"email": JANE})).status_code == 202
        reset_finish = {"email": JANE, "code": "123456", "password": OTHER_PASSWORD}
        assert (await c.post("/api/access/account/reset/finish", json=reset_finish)).status_code == 400
        assert (await c.get("/api/access")).json()["granted"] is False
        assert (await c.get("/api/account")).status_code == 401
    assert mailer.sent == []


async def test_an_account_logs_in_from_any_browser(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app, ip="192.0.2.30") as c:
        assert (await sign_in(c)).status_code == 204
        state = (await c.get("/api/access")).json()
        assert state["granted"] is True and state["role"] == "visitor"
        assert state["identity"] == {"kind": "email", "name": "Jane Doe", "email": JANE}
        assert (await c.get("/api/account")).json()["plan"]["plan"] == "starter"
        await c.post("/api/access/logout")
        assert (await c.get("/api/access")).json()["granted"] is False


async def test_a_password_reset_signs_out_other_browsers(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app, ip="192.0.2.31") as laptop, client(app, ip="192.0.2.32") as phone:
        await sign_in(laptop)
        assert (await laptop.get("/api/access")).json()["granted"] is True
        assert (await reset(phone)).status_code == 202
        assert (await finish(phone, mailer.code())).status_code == 204
        assert (await phone.get("/api/access")).json()["identity"]["email"] == JANE
        # The laptop's way in named the old password: it's locked out now.
        assert (await laptop.get("/api/access")).json()["granted"] is False
        assert (await laptop.get("/api/account")).status_code == 401


async def test_deleting_the_account_signs_it_out(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app, ip="192.0.2.33") as c:
        await sign_in(c)
        gone = await c.request("DELETE", "/api/account", json={"confirm": "delete my account"})
        assert gone.status_code == 204
        assert (await c.get("/api/access")).json()["granted"] is False
        assert (await sign_in(c)).status_code == 400


# ------------------------------------------------------------------ registering


async def test_registering_confirms_the_address_then_signs_in(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane:
        await as_admin(app, admin)

        started = await register(jane, "  Jane@ACME.example ", name="  Jane   Doe ")
        assert started.status_code == 202
        body = started.json()
        assert set(body) == {"token", "expires_in_seconds", "resend_after_seconds"}
        assert len(body["token"]) >= 40
        (message,) = mailer.sent
        assert message["to"] == JANE and message["subject"] == "Confirm your email for Compete"
        code = mailer.code()
        assert code not in message["subject"] and f">{code}<" in message["html"]

        # Not an account until it's confirmed.
        assert (await sign_in(jane)).status_code == 400
        assert (await jane.get("/api/access")).json()["identity"] is None

        confirmed = await confirm(jane, body["token"], f"{code[:3]} {code[3:]}")
        assert confirmed.status_code == 204
        cookie = confirmed.headers["set-cookie"]
        assert "compete_visitor=" in cookie and "HttpOnly" in cookie and "Secure" in cookie
        assert "samesite=lax" in cookie.lower()
        assert await identity(jane) == {"kind": "email", "name": "Jane Doe", "email": JANE}

        accounts = (await admin.get("/api/admin/accounts")).json()
        account = next(a for a in accounts if a["kind"] == "email")
        assert (account["name"], account["email"]) == ("Jane Doe", JANE)
        assert "password_hash" not in json.dumps(accounts)
        log = (await admin.get("/api/admin/log")).json()
        assert next(e for e in log if e["event"] == "email")["email"] == JANE

    # The sign-up is used up, and the password is stored only as an Argon2id hash.
    redis = redis_of(app)
    assert await redis.keys("compete:access:email_code:confirm:*") == []
    (stored,) = await redis.hvals("compete:access:email_people")
    assert json.loads(stored)["password_hash"].startswith("$argon2id$")


async def test_signing_in_with_the_password(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        signed_in = await sign_in(c, "JANE@acme.example ", PASSWORD)
        assert signed_in.status_code == 204
        assert await identity(c) == {"kind": "email", "name": "Jane Doe", "email": JANE}
        # API keys are part of Pro (app/billing.py); she's on the free plan.
        refused = await c.post("/api/keys", json={"name": "Laptop"})
        assert refused.status_code == 403 and "Pro" in refused.json()["detail"]
        await c.post("/api/access/logout")
        assert await identity(c) is None


async def test_wrong_password_and_unknown_address_look_the_same(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        wrong_password = await sign_in(c, JANE, OTHER_PASSWORD)
        unknown = await sign_in(c, "nobody@acme.example", OTHER_PASSWORD)
    assert wrong_password.status_code == unknown.status_code == 400
    assert wrong_password.json() == unknown.json()
    assert "don't match" in wrong_password.json()["detail"]
    assert "set-cookie" not in wrong_password.headers or "compete_visitor" not in wrong_password.headers["set-cookie"]


@pytest.mark.parametrize(
    ("password", "problem"),
    [
        ("short", "at least 8"),
        ("jane", "at least 8"),
        ("x" * 129, "at most 128"),
        (JANE, "email address"),
        ("jane.doe.acme", None),
        ("tangerine submarine 42", "special character"),
        ("no_spaces_here", None),
        ("aaaaaaaaaaaaaaaa", "too easy"),
        (BREACHED, "data breach"),
    ],
)
async def test_weak_passwords_are_refused(app: FastAPI, mailer: FakeMailer, password: str, problem: str | None) -> None:
    async with client(app) as c:
        response = await register(c, password=password)
    if problem is None:  # long enough and not the address: fine
        assert response.status_code == 202
        return
    assert response.status_code == 422 and problem in response.json()["detail"]
    assert mailer.sent == []


async def test_the_breach_check_is_skipped_when_its_service_is_down(
    app: FastAPI, mailer: FakeMailer, breaches: FakeBreaches
) -> None:
    breaches.down = True
    async with client(app) as c:
        assert (await register(c, password=BREACHED)).status_code == 202


@pytest.mark.parametrize(
    "body",
    [
        {"name": "", "email": JANE, "password": PASSWORD},
        {"name": "Jane\x00Doe", "email": JANE, "password": PASSWORD},
        {"name": "x" * 81, "email": JANE, "password": PASSWORD},
        {"name": "Jane", "email": "jane", "password": PASSWORD},
        {"name": "Jane", "email": "a@b.example\r\nBcc: x@evil.example", "password": PASSWORD},
        {"name": "Jane", "email": "<jane@acme.example>", "password": PASSWORD},
        {"name": "Jane", "email": "jane@acme..example", "password": PASSWORD},
        {"name": "Jane", "email": JANE, "password": "x" * 1025},
    ],
)
async def test_bad_sign_ups_are_refused(app: FastAPI, mailer: FakeMailer, body: dict[str, str]) -> None:
    async with client(app) as c:
        assert (await c.post("/api/access/account/register", json=body)).status_code == 422
    assert mailer.sent == []


async def test_registering_a_taken_address_answers_the_same_and_changes_nothing(
    app: FastAPI, mailer: FakeMailer
) -> None:
    async with client(app) as c:
        new = await register(c, "new@acme.example")
    await make_account(app, mailer)
    mailer.sent.clear()
    async with client(app, ip="192.0.2.77") as c:
        taken = await register(c, JANE, OTHER_PASSWORD, name="Mallory")
        assert taken.status_code == new.status_code == 202
        assert set(taken.json()) == set(new.json())
        # Jane hears about it; no code is sent, so the sign-up can't be confirmed.
        (message,) = mailer.to(JANE)
        assert message["subject"] == "You already have a Compete account"
        assert not re.search(r"\b\d{6}\b", message["text"])
        for guess in ("000000", "123456"):
            assert (await confirm(c, taken.json()["token"], guess)).status_code == 400
        # Resending behaves like a real sign-up's: limits, and another notice, still no code.
        assert (
            await c.post("/api/access/account/confirm/resend", json={"token": taken.json()["token"]})
        ).status_code == 429
        await skip_wait(app)
        assert (
            await c.post("/api/access/account/confirm/resend", json={"token": taken.json()["token"]})
        ).status_code == 202
        assert [m["subject"] for m in mailer.to(JANE)] == ["You already have a Compete account"] * 2
    async with client(app, ip="192.0.2.78") as c:
        assert (await sign_in(c, JANE, PASSWORD)).status_code == 204  # her password still works
        assert (await sign_in(c, JANE, OTHER_PASSWORD)).status_code == 400
        assert await identity(c) == {"kind": "email", "name": "Jane Doe", "email": JANE}


async def test_someone_else_cannot_slip_their_password_into_your_sign_up(app: FastAPI, mailer: FakeMailer) -> None:
    """Mallory registers Jane's address while Jane's own sign-up is pending. Jane gets two
    codes; whichever she types in her browser, the account ends up with her password."""
    async with client(app, ip="192.0.2.1") as jane, client(app, ip="192.0.2.2") as mallory:
        jane_token = (await register(jane, JANE, PASSWORD)).json()["token"]
        jane_code = mailer.code()
        await skip_wait(app)
        mallory_token = (await register(mallory, JANE, OTHER_PASSWORD, name="Mallory")).json()["token"]
        mallory_code = mailer.code()  # landed in Jane's inbox

        # Jane types the latest code (Mallory's) in her own browser: it isn't hers.
        if mallory_code != jane_code:
            assert (await confirm(jane, jane_token, mallory_code)).status_code == 400
        # Mallory has her token but not the code (it's in Jane's inbox): guessing fails.
        assert (await confirm(mallory, mallory_token, wrong(mallory_code))).status_code == 400
        # Jane's own code, in her own browser, makes the account with her password.
        assert (await confirm(jane, jane_token, jane_code)).status_code == 204
        # Even if Mallory got hold of her code now, the address is taken.
        assert (await confirm(mallory, mallory_token, mallory_code)).status_code == 400

    async with client(app, ip="192.0.2.3") as c:
        assert (await sign_in(c, JANE, OTHER_PASSWORD)).status_code == 400
        assert (await sign_in(c, JANE, PASSWORD)).status_code == 204
        assert (await identity(c))["name"] == "Jane Doe"  # type: ignore[index]


async def test_a_confirmation_code_allows_five_guesses(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        token = (await register(c)).json()["token"]
        code = mailer.code()
        for _ in range(MAX_ATTEMPTS - 1):
            assert (await confirm(c, token, wrong(code))).json()["detail"].startswith("That code isn't right")
        assert "Too many wrong codes" in (await confirm(c, token, wrong(code))).json()["detail"]
        assert (await confirm(c, token, code)).status_code == 400  # even the right one, now


async def test_racing_the_right_code_makes_one_account(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        token = (await register(c)).json()["token"]
        results = await asyncio.gather(*(confirm(c, token, mailer.code()) for _ in range(5)))
    assert sorted(r.status_code for r in results) == [204, 400, 400, 400, 400]
    assert len(await redis_of(app).hkeys("compete:access:email_people")) == 1


async def test_resending_a_confirmation_code(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        token = (await register(c)).json()["token"]
        first = mailer.code()
        resend = {"token": token}
        too_soon = await c.post("/api/access/account/confirm/resend", json=resend)
        assert too_soon.status_code == 429 and 0 < int(too_soon.headers["retry-after"]) <= 60
        await skip_wait(app)
        assert (await c.post("/api/access/account/confirm/resend", json=resend)).status_code == 202
        second = mailer.code()
        if first != second:
            assert (await confirm(c, token, first)).status_code == 400
        assert (await confirm(c, token, second)).status_code == 204
        # A finished or unknown sign-up can't be resent.
        assert (await c.post("/api/access/account/confirm/resend", json=resend)).status_code == 400


async def test_sign_ups_expire(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        token = (await register(c)).json()["token"]
        (key,) = await redis_of(app).keys("compete:access:email_code:confirm:*")
        assert 890 <= await redis_of(app).ttl(key) <= 900
        await redis_of(app).delete(key)  # as Redis does when the 15 minutes are up
        assert (await confirm(c, token, mailer.code())).status_code == 400


# ------------------------------------------------------------------ signing in: limits


async def test_too_many_wrong_passwords_lock_the_address_for_a_while(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    for i in range(LOGIN_FAILS_PER_ADDRESS):
        async with client(app, ip=f"192.0.2.{i + 1}") as c:  # from many places: still counted
            assert (await sign_in(c, JANE, OTHER_PASSWORD)).status_code == 400
    async with client(app, ip="192.0.2.99") as c:
        locked = await sign_in(c, JANE, PASSWORD)  # even the right password, for now
        assert locked.status_code == 429 and int(locked.headers["retry-after"]) > 0
        # An address without an account locks the same way, so this reveals nothing.
        for _ in range(LOGIN_FAILS_PER_ADDRESS):
            await sign_in(c, "nobody@acme.example", OTHER_PASSWORD)
        assert (await sign_in(c, "nobody@acme.example", OTHER_PASSWORD)).json() == locked.json()


async def test_too_many_wrong_passwords_from_one_client(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        for i in range(LOGIN_FAILS_PER_IP):
            assert (await sign_in(c, f"person{i}@acme.example", OTHER_PASSWORD)).status_code == 400
        assert (await sign_in(c, "one-more@acme.example", OTHER_PASSWORD)).status_code == 429


async def test_signing_in_clears_the_wrong_password_count(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        for _ in range(LOGIN_FAILS_PER_ADDRESS - 1):
            await sign_in(c, JANE, OTHER_PASSWORD)
        assert (await sign_in(c)).status_code == 204
        assert await redis_of(app).keys("compete:access:login_fail:*") == []


async def test_an_old_hash_is_upgraded_at_sign_in(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    redis = redis_of(app)
    (account_id,) = await redis.hkeys("compete:access:email_people")
    record = json.loads(await redis.hget("compete:access:email_people", account_id))
    from argon2 import PasswordHasher

    record["password_hash"] = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(PASSWORD)
    await redis.hset("compete:access:email_people", account_id, json.dumps(record))
    async with client(app) as c:
        assert (await sign_in(c)).status_code == 204
    upgraded = json.loads(await redis.hget("compete:access:email_people", account_id))["password_hash"]
    assert upgraded.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    async with client(app, ip="192.0.2.9") as c:
        assert (await sign_in(c)).status_code == 204


async def test_a_half_made_account_doesnt_block_the_address(app: FastAPI, mailer: FakeMailer) -> None:
    # As if a crash had come between claiming the address and saving the account.
    await redis_of(app).hset("compete:access:email_index", hashlib.sha256(JANE.encode()).hexdigest(), "ghost")
    await make_account(app, mailer)
    async with client(app) as c:
        assert (await sign_in(c)).status_code == 204


# ------------------------------------------------------------------ password reset


async def reset(c: httpx.AsyncClient, email: str = JANE) -> httpx.Response:
    return await c.post("/api/access/account/reset", json={"email": email})


async def finish(c: httpx.AsyncClient, code: str, password: str = OTHER_PASSWORD, email: str = JANE) -> httpx.Response:
    return await c.post("/api/access/account/reset/finish", json={"email": email, "code": code, "password": password})


async def test_resetting_a_password(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app, ip="192.0.2.10") as laptop, client(app, ip="192.0.2.11") as phone:
        await sign_in(laptop)  # signed in elsewhere with the old password
        assert (await identity(laptop)) is not None

        assert (await reset(phone, "Jane@Acme.example")).status_code == 202
        message = mailer.to(JANE)[-1]
        assert message["subject"] == "Reset your Compete password"
        code = mailer.code()

        assert (await finish(phone, wrong(code))).status_code == 400
        weak = await finish(phone, code, "short")
        assert weak.status_code == 422  # checked before the code: no attempt used
        assert (await finish(phone, code, BREACHED)).status_code == 422
        assert (await finish(phone, code)).status_code == 204
        assert await identity(phone) == {"kind": "email", "name": "Jane Doe", "email": JANE}
        assert (await finish(phone, code)).status_code == 400  # used up

        # The old password is gone, and the other browser is signed out.
        assert await identity(laptop) is None
    async with client(app, ip="192.0.2.12") as c:
        assert (await sign_in(c, JANE, PASSWORD)).status_code == 400
        assert (await sign_in(c, JANE, OTHER_PASSWORD)).status_code == 204


async def test_reset_for_an_unknown_address_answers_the_same_and_sends_nothing(
    app: FastAPI, mailer: FakeMailer
) -> None:
    await make_account(app, mailer)
    mailer.sent.clear()
    async with client(app) as c:
        known, unknown = await reset(c, JANE), await reset(c, "nobody@acme.example")
        assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
        assert [m["to"] for m in mailer.sent] == [JANE]
        assert (await finish(c, "123456", email="nobody@acme.example")).json() == (
            await finish(c, wrong(mailer.code()))
        ).json()


async def test_a_reset_code_allows_five_guesses(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        await reset(c)
        code = mailer.code()
        for _ in range(MAX_ATTEMPTS):
            assert (await finish(c, wrong(code))).status_code == 400
        assert (await finish(c, code)).status_code == 400


async def test_a_reset_clears_a_lockout(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        for _ in range(LOGIN_FAILS_PER_ADDRESS):
            await sign_in(c, JANE, "not the password")
        assert (await sign_in(c, JANE, PASSWORD)).status_code == 429
        await reset(c)
        assert (await finish(c, mailer.code())).status_code == 204
    async with client(app, ip="192.0.2.30") as c:
        assert (await sign_in(c, JANE, OTHER_PASSWORD)).status_code == 204


# ------------------------------------------------------------------ email limits


async def test_hourly_cap_per_address(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    mailer.sent.clear()
    redis = redis_of(app)
    for key in await redis.keys("compete:access:email_sends:*"):  # the sign-up's email
        await redis.delete(key)
    for i in range(SENDS_PER_ADDRESS_PER_HOUR + 1):
        async with client(app, ip=f"192.0.2.{i + 1}") as c:
            await skip_wait(app)
            assert (await reset(c)).status_code == (202 if i < SENDS_PER_ADDRESS_PER_HOUR else 429)
    assert len(mailer.sent) == SENDS_PER_ADDRESS_PER_HOUR


async def test_hourly_cap_per_client(app: FastAPI, mailer: FakeMailer) -> None:
    async with client(app) as c:
        for i in range(SENDS_PER_IP_PER_HOUR):
            assert (await reset(c, f"person{i}@acme.example")).status_code == 202
        assert (await register(c, "one-more@acme.example")).status_code == 429


async def test_a_failed_email_doesnt_break_the_request(app: FastAPI, mailer: FakeMailer) -> None:
    mailer.fail = True
    async with client(app) as c:
        assert (await register(c)).status_code == 202  # sent after the response; logged if it fails
    assert mailer.sent == []


# ------------------------------------------------------------------ what's stored, and cookies


async def test_redis_holds_no_passwords_codes_or_addresses_in_keys(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        await reset(c)
        await skip_wait(app)
        await register(c, "pending@acme.example", OTHER_PASSWORD)
    codes = [mailer.code(), mailer.code("pending@acme.example")]
    redis = redis_of(app)
    for key in await redis.keys("compete:access:*"):
        assert "jane" not in key and "acme" not in key, key
        kind = await redis.type(key)
        value = (
            json.dumps(await redis.hgetall(key))
            if kind == "hash"
            else str(await redis.get(key))
            if kind == "string"
            else json.dumps(await redis.lrange(key, 0, -1))
            if kind == "list"
            else ""
        )
        for secret in (PASSWORD, OTHER_PASSWORD, *codes):
            assert secret not in value, key


async def test_forged_visitor_cookies_are_ignored(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)
    async with client(app) as c:
        await sign_in(c)
        real = c.cookies.get("compete_visitor")
        assert real
    value, _, signature = real.rpartition(".")
    account_id, _, version = value.removeprefix("visitor:email:").partition(":")
    assert version == "1"
    for forged in (
        f"{value}.{'0' * 64}",  # made-up signature
        f"visitor:email:{account_id}:2.{signature}",  # real signature, another version
        f"visitor:email:other:1.{signature}",  # real signature, another account
        value,  # no signature
    ):
        async with client(app) as c:
            c.cookies.set("compete_visitor", forged)
            assert await identity(c) is None, forged


# ------------------------------------------------------------------ passwords module


async def test_hashing_and_checking() -> None:
    stored = await hash_password("ﬁsh and chips please")  # "ﬁ" ligature
    assert stored.startswith("$argon2id$v=19$m=19456,t=2,p=1$")
    assert await verify_password(stored, "fish and chips please")  # NFKC: the same password
    assert not await verify_password(stored, "fish and chips pleas")
    assert not await verify_password(None, "anything")
    assert not await verify_password("not a hash", "anything")
    assert not needs_rehash(stored)
    assert needs_rehash("$argon2id$v=19$m=65536,t=3,p=4$c29tZXNhbHQ$RdescudvJCsgt3ub+b+dWRWJTmaaJObG")


def test_password_rules() -> None:
    assert problem_with(PASSWORD, JANE) is None
    assert problem_with("ab" * 3, JANE) == "Use at least 8 characters."
    assert problem_with("jane@acme.example", JANE) is not None
    assert problem_with("          ", JANE) is not None
    assert problem_with("abcdefgh12", JANE) == "Include at least 1 special character, like ! # or ?."
    assert problem_with("abcdefgh1!", JANE) is None
    assert problem_with("pässwort ünd straße é", JANE) is not None  # accented letters aren't special
    assert problem_with("pässwort-ünd", JANE) is None


async def test_hibp_sends_only_a_prefix_with_padding() -> None:
    seen: list[httpx.Request] = []
    digest = hashlib.sha1(BREACHED.encode()).hexdigest().upper()

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, text=f"0000000000000000000000000000000000A:0\r\n{digest[5:]}:31337\r\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        checker = HibpChecker(http)
        assert await checker.times_seen(BREACHED) == 31337
        assert await checker.times_seen(PASSWORD) == 0
    assert str(seen[0].url) == f"https://api.pwnedpasswords.com/range/{digest[:5]}"
    assert seen[0].headers["add-padding"] == "true"
    assert BREACHED not in str(seen[0].url) and digest[5:] not in str(seen[0].url)

    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(503))) as http:
        assert await HibpChecker(http).times_seen(BREACHED) is None


# ------------------------------------------------------------------ Resend


async def test_resend_mailer_sends_json() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "x"})

    settings = make_settings(**email_settings())
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await ResendMailer(settings, http).send(JANE, "Subject", "text", "<p>html</p>")
    (request,) = seen
    assert str(request.url) == "https://api.resend.com/emails"
    assert request.headers["authorization"] == "Bearer re_test_placeholder"
    assert json.loads(request.content) == {
        "from": "Compete <sign-in@compete.example>",
        "to": [JANE],
        "subject": "Subject",
        "text": "text",
        "html": "<p>html</p>",
    }


async def test_resend_mailer_raises_on_errors() -> None:
    settings = make_settings(**email_settings())
    refusing = httpx.MockTransport(lambda request: httpx.Response(403, json={"message": "domain not verified"}))
    async with httpx.AsyncClient(transport=refusing) as http:
        with pytest.raises(MailError):
            await ResendMailer(settings, http).send(JANE, "s", "t", "h")

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(down)) as http:
        with pytest.raises(MailError):
            await ResendMailer(settings, http).send(JANE, "s", "t", "h")


async def test_pausing_sign_ins_lets_only_the_admin_in(app: FastAPI, mailer: FakeMailer) -> None:
    await make_account(app, mailer)  # jane
    await make_account(app, mailer, ADMIN_EMAIL)
    async with client(app, ip="192.0.2.40") as admin:
        assert (await sign_in(admin, ADMIN_EMAIL)).status_code == 204
        assert (await admin.get("/api/admin/logins")).json() == {"open": True}
        assert (await admin.put("/api/admin/logins", json={"open": False})).json() == {"open": False}

    async with client(app, ip="192.0.2.41") as c:
        assert (await c.get("/api/access")).json()["logins"] is False  # the landing page shows the beta note
        refused = await sign_in(c)
        assert refused.status_code == 403 and "beta" in refused.json()["detail"]
        assert await identity(c) is None
        signup = await register(c, "new@acme.example")
        assert signup.status_code == 403 and "beta" in signup.json()["detail"]  # no code sent
        assert not any(m["to"] == "new@acme.example" for m in mailer.sent)
        assert (await sign_in(c, ADMIN_EMAIL)).status_code == 204  # the admin still gets in
        assert (await c.put("/api/admin/logins", json={"open": True})).json() == {"open": True}

    async with client(app, ip="192.0.2.42") as c:
        assert (await c.get("/api/access")).json()["logins"] is True
        assert (await sign_in(c)).status_code == 204
        assert (await c.put("/api/admin/logins", json={"open": False})).status_code == 403  # admin only
