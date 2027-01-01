"""Signing in, the admin, the admin panel API and the activity log."""

import base64
import hashlib
import json
import re
import time
from collections.abc import AsyncIterator

import fakeredis
import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request
from starlette.types import Receive, Scope, Send

import app.access as access_module
import app.google_auth as google_auth
from app.access import KEY, AccessGate, AccessStore, forget_access_codes
from app.api import create_app
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_api import FakeQueue

CHROME = "Mozilla/5.0 (Macintosh) Chrome/140"
GOOGLE_ID = "client-123.apps.googleusercontent.com"
ADMIN_EMAIL = "boss@acme.example"
ACCOUNTS = {
    "google_client_id": GOOGLE_ID,
    "google_client_secret": "google-secret",
    "public_url": "https://compete.example",
    "admin_emails": f"someone@else.example, {ADMIN_EMAIL.upper()}",
}

# Needs an account (unlike the report list, which shows the samples to anyone): 401 when
# signed out, 404 (no such job) when signed in.
GATED = "/api/jobs/none"


@pytest.fixture
def store() -> Store:
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))


@pytest.fixture
async def app(store: Store) -> AsyncIterator[FastAPI]:
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


def client(app: FastAPI, ip: str = "203.0.113.7") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(ip, 40000))
    # https, so the client sends back the Secure cookie.
    return httpx.AsyncClient(transport=transport, base_url="https://test", headers={"User-Agent": CHROME})


async def sign_in(app: FastAPI, c: httpx.AsyncClient, sub: str, email: str, name: str) -> None:
    """Signed in as a Google account, without going through Google (see fake_google for that)."""
    access: AccessStore = app.state.access
    cookie = await access.identity_cookie(await access.save_person(sub, email, name))
    c.cookies.set("compete_visitor", cookie, domain="test.local")  # as the server sets it, so logging out clears it


async def as_admin(app: FastAPI, c: httpx.AsyncClient) -> None:
    await sign_in(app, c, "9000", ADMIN_EMAIL, "The Boss")


async def as_jane(app: FastAPI, c: httpx.AsyncClient) -> None:
    await sign_in(app, c, "1001", "jane@acme.example", "Jane Doe")


async def as_sam(app: FastAPI, c: httpx.AsyncClient) -> None:
    await sign_in(app, c, "1002", "sam@globex.example", "Sam")


# ---------------------------------------------------------------- the gate
async def test_open_when_no_accounts_are_set_up() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(admin_emails=ADMIN_EMAIL))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        assert (await c.get("/api/access")).json() == {
            "required": False,
            "granted": True,
            "role": None,
            "google": False,
            "email": False,
            "logins": True,
            "report_emails": False,
            "identity": None,
        }
        assert (await c.get(GATED)).status_code != 401
        assert (await c.get("/api/admin/log")).status_code == 401  # no admin without an account


async def test_the_app_needs_an_account_but_not_for_health_meta_signing_in_and_samples(app: FastAPI) -> None:
    async with client(app) as c:
        for method, path in [
            ("POST", "/api/reports"),
            ("GET", "/api/reports/nvidia/extra"),
            ("GET", "/api/jobs/abc"),
            ("GET", "/api/jobs/abc/events"),
            ("GET", "/api/account"),
            ("GET", "/api/docs"),
            ("GET", "/api/openapi.json"),
        ]:
            response = await c.request(method, path, json={"website": "nvidia.com"} if method == "POST" else None)
            assert response.status_code == 401, path
            assert response.json() == {"detail": "Sign in to continue."}
        assert (await c.get("/api/meta")).status_code == 200
        assert (await c.get("/api/health")).status_code == 503  # open, just no worker in tests
        assert (await c.get("/api/access")).json() == {
            "required": True,
            "granted": False,
            "role": None,
            "google": True,
            "email": False,
            "logins": True,
            "report_emails": False,
            "identity": None,
        }
        # Signing up and in are open to anyone (email accounts aren't set up here: 404, not 401).
        for path in ["/api/access/account/register", "/api/access/account/confirm", "/api/access/account/login"]:
            assert (await c.post(path, json={})).status_code in (404, 422), path
        for method, path in [("GET", "/api/admin/accounts"), ("GET", "/api/admin/log")]:
            assert (await c.request(method, path)).status_code == 401, path


async def test_codes_and_guests_are_gone(app: FastAPI) -> None:
    access: AccessStore = app.state.access
    async with client(app) as c:
        assert (await c.post("/api/access", json={"code": "anything"})).status_code == 405
        assert (await c.post("/api/access/guest")).status_code == 401
        assert (await c.get("/api/admin/codes")).status_code == 401
        # A guest's cookie, or an access-code session from before, no longer signs anyone in.
        c.cookies.set("compete_visitor", await access._sign("visitor:guest"), domain="test.local")
        c.cookies.set("compete_access", await access._sign("shared:abc123"), domain="test.local")
        assert (await c.get(GATED)).status_code == 401
        assert (await c.get("/api/access")).json()["identity"] is None
        await as_jane(app, c)  # while an account's cookie does
        assert (await c.get(GATED)).status_code == 404


async def test_the_cookie_is_signed_and_tampering_signs_you_out(app: FastAPI) -> None:
    async with client(app) as c:
        await as_jane(app, c)
        assert (await c.get(GATED)).status_code == 404
        real = c.cookies["compete_visitor"]
        who, _, sig = real.rpartition(".")
        for forged in ["forged", f"visitor:google:9000.{sig}", f"{who}.{'0' * len(sig)}", f"{who}x.{sig}"]:
            c.cookies.clear()
            c.cookies.set("compete_visitor", forged, domain="test.local")
            assert (await c.get(GATED)).status_code == 401, forged
            assert (await c.get("/api/admin/log")).status_code == 401, forged


async def test_logout_clears_the_cookie(app: FastAPI) -> None:
    async with client(app) as c:
        await as_jane(app, c)
        response = await c.post("/api/access/logout")
        assert response.status_code == 204
        cookie = response.headers["set-cookie"].lower()
        assert cookie.startswith("compete_visitor=") and ('=""' in cookie or "max-age=0" in cookie)
        assert (await c.get(GATED)).status_code == 401
        assert (await c.get("/api/access")).json()["granted"] is False


# ---------------------------------------------------------------- the admin
async def test_the_admin_is_whoever_signs_in_with_an_admin_email(app: FastAPI) -> None:
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane:
        await as_admin(app, admin)
        await as_jane(app, jane)
        state = (await admin.get("/api/access")).json()
        assert (state["role"], state["identity"]["email"]) == ("admin", ADMIN_EMAIL)
        assert (await admin.get("/api/admin/accounts")).status_code == 200
        assert (await jane.get("/api/access")).json()["role"] == "visitor"
        assert (await jane.get("/api/admin/accounts")).status_code == 403
        assert (await jane.get("/api/admin/accounts")).json() == {"detail": "This needs an admin account."}

        # Taken off ADMIN_EMAILS: an ordinary account straight away.
        app.state.access.settings = make_settings(**{**ACCOUNTS, "admin_emails": None})
        assert (await admin.get("/api/access")).json()["role"] == "visitor"
        assert (await admin.get("/api/admin/accounts")).status_code == 403


async def _gate_that_lets_everyone_in(self: AccessGate, scope: Scope, receive: Receive, send: Send) -> None:
    """AccessGate, but it only works out who is signed in: the routes are on their own."""
    if scope["type"] == "http":
        request = Request(scope)
        access: AccessStore = request.app.state.access
        identity = await access.identity_from_cookie(request.cookies.get(access_module.COOKIE))
        scope.setdefault("state", {})["session"] = access.session_for(identity) if identity else None
    await self.app(scope, receive, send)


@pytest.mark.parametrize("gate", [True, False], ids=["gate", "routes alone"])
async def test_every_admin_route_refuses_everyone_but_the_admin(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch, gate: bool
) -> None:
    """Every route with "admin" in its path, so a new one is covered as soon as it exists. Each is
    refused twice over: by AccessGate, and by the route's own ADMIN_ONLY with the gate out of the way."""
    if not gate:
        monkeypatch.setattr(AccessGate, "__call__", _gate_that_lets_everyone_in)
    routes = [
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        if "admin" in path.lower()
        for method in methods
    ]
    assert ("GET", "/api/admin/users") in routes  # the list isn't empty, or missing the routers'
    async with client(app) as nobody, client(app, ip="192.0.2.50") as jane, client(app) as admin:
        await as_jane(app, jane)
        await as_admin(app, admin)
        for method, path in routes:
            url = re.sub(r"\{[^}]+\}", "1", path)
            assert (await nobody.request(method, url, json={})).status_code == 401, f"{method} {path}"
            assert (await jane.request(method, url, json={})).status_code == 403, f"{method} {path}"
        assert (await admin.get("/api/admin/accounts")).status_code == 200


async def test_the_admin_has_an_account_of_their_own(app: FastAPI, store: Store) -> None:
    async with client(app) as admin:
        await as_admin(app, admin)
        account = (await admin.get("/api/account")).json()
        assert (account["account"], account["kind"], account["plan"]["plan"]) == ("google:9000", "google", "starter")
        job = (await admin.post("/api/reports", json={"website": "spotify.com"})).json()["job_id"]
        assert (await store.get_job(job) or {})["owner"] == "google:9000"


def test_admin_emails_must_be_addresses() -> None:
    assert make_settings(admin_emails=" A@B.example ,, c@d.example ").admin_addresses == {"a@b.example", "c@d.example"}
    assert make_settings(admin_emails="  ").admin_addresses == frozenset()
    for bad in ["nobody", "a@b.example; c@d.example", "a b@c.example"]:
        with pytest.raises(ValueError, match="ADMIN_EMAILS"):
            make_settings(admin_emails=bad)


# ---------------------------------------------------------------- activity log
async def test_log_tracks_what_each_account_does_with_ip_and_browser(
    app: FastAPI, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch)
    await store.save_report(sample_report("NVIDIA"), "nvidia", featured=True)  # featured: anyone may open it
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane:
        await as_admin(app, admin)
        params = await start_google(jane)
        await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        for _ in range(3):  # page loads and repeat views are throttled to one entry each
            await jane.get("/api/access")
            await jane.get("/api/reports/nvidia")
        await jane.post("/api/reports", json={"website": "stripe.com"})
        await jane.post("/api/access/logout")

        # The admin's own use isn't logged.
        await admin.get("/api/access")
        await admin.get("/api/reports/nvidia")

        log = (await admin.get("/api/admin/log")).json()
        assert [(e["event"], e["detail"]) for e in reversed(log)] == [
            ("google", ""),
            ("visit", ""),
            ("view_report", "nvidia"),
            ("generate", "stripe.com"),
            ("logout", ""),
        ]
        assert all(e["who"] == "google:1001" and e["label"] == "Jane Doe" for e in log)
        assert all(e["email"] == "jane@acme.example" for e in log)
        assert all(e["ip"] == "192.0.2.50" and e["user_agent"] == CHROME for e in log)


async def test_log_is_capped(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access_module, "LOG_LIMIT", 5)
    access = AccessStore(store.redis, store.settings)
    request = Request({"type": "http", "headers": [], "client": ("192.0.2.1", 1), "method": "GET", "path": "/"})
    for _ in range(8):
        await access.record("failed", request, None)
    events = await access.events(100)
    assert len(events) == 5
    assert events[0].label == "Not signed in"


async def test_older_log_entries_still_read(app: FastAPI) -> None:
    """Entries from access codes and guests stay in the log until they're pushed out."""
    redis = app.state.access.redis
    for event, label in [("login", "Jane, Acme"), ("guest", "Shared code")]:
        entry = {
            "at": "2026-11-01T09:00:00+00:00",
            "event": event,
            "who": "code:abc",
            "label": label,
            "ip": "192.0.2.1",
        }
        await redis.lpush(f"{KEY}log", json.dumps(entry))
    async with client(app) as admin:
        await as_admin(app, admin)
        assert [e["event"] for e in (await admin.get("/api/admin/log")).json()] == ["guest", "login"]


async def test_whats_left_of_the_access_codes_is_deleted(store: Store) -> None:
    redis = store.redis
    await redis.hset(f"{KEY}codes", "a1b2c3d4e5f6", json.dumps({"id": "a1b2c3d4e5f6", "comment": "Jane, Acme"}))
    await redis.hset(f"{KEY}index", "digest", "a1b2c3d4e5f6")
    await redis.hset(f"{KEY}usage:a1b2c3d4e5f6", "logins", 2)
    await redis.hset(f"{KEY}usage:a1b2c3d4e5f6:people", "jane@acme.example", "{}")
    await redis.hset(f"{KEY}usage:a1b2c3d4e5f6:ips", "192.0.2.1", 2)
    await redis.hset(f"{KEY}usage:a1b2c3d4e5f6:seen", "192.0.2.1", "2026-11-01")
    # Not the codes': a plan's monthly usage, and an account.
    await redis.set(f"{KEY}usage:google:1001:2026-11", 2)
    await redis.hset(f"{KEY}people", "1001", "{}")

    assert await forget_access_codes(redis) == 6
    assert sorted(await redis.keys(f"{KEY}*")) == [f"{KEY}people", f"{KEY}usage:google:1001:2026-11"]
    assert await forget_access_codes(redis) == 0


# ---------------------------------------------------------------- Google
def fake_google(monkeypatch: pytest.MonkeyPatch, **overrides: object) -> list[dict[str, str]]:
    """Replaces the token exchange: Google "returns" claims for whatever nonce was sent."""
    calls: list[dict[str, str]] = []

    async def exchange(settings: object, code: str, verifier: str, redirect_uri: str) -> dict[str, object]:
        calls.append({"code": code, "verifier": verifier, "redirect_uri": redirect_uri})
        return {
            "iss": "https://accounts.google.com",
            "aud": GOOGLE_ID,
            "exp": time.time() + 300,
            "sub": "1001",
            "email": "jane@acme.example",
            "email_verified": True,
            "name": "Jane Doe",
            "nonce": NONCE[0],
            **overrides,
        }

    monkeypatch.setattr(google_auth, "exchange_code", exchange)
    return calls


NONCE = [""]


async def start_google(c: httpx.AsyncClient, next_path: str = "/r/nvidia") -> dict[str, str]:
    response = await c.get("/api/access/google", params={"next": next_path})
    assert response.status_code == 302
    url = httpx.URL(response.headers["location"])
    assert url.host == "accounts.google.com"
    params = dict(url.params)
    NONCE[0] = params["nonce"]
    return params


async def test_google_is_offered_only_when_configured(app: FastAPI) -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    without = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with without.router.lifespan_context(without), client(without) as c:
        assert (await c.get("/api/access")).json()["google"] is False
        assert (await c.get("/api/access/google")).headers["location"] == "/login?google=error"
    async with client(app) as c:
        assert (await c.get("/api/access")).json()["google"] is True


async def test_anyone_can_sign_up_with_google(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_google(monkeypatch)
    async with client(app, ip="192.0.2.50") as jane:
        params = await start_google(jane)
        assert params["client_id"] == GOOGLE_ID
        assert params["redirect_uri"] == "https://compete.example/api/access/google/callback"
        assert params["code_challenge_method"] == "S256"
        assert params["scope"] == "openid email profile"

        response = await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.status_code == 302
        assert response.headers["location"] == "/r/nvidia"
        cookie = response.headers["set-cookie"].lower()
        for attribute in ("compete_visitor=", "httponly", "secure", "samesite=lax", "max-age=2592000", "path=/"):
            assert attribute in cookie
        # PKCE: the verifier sent to Google's token endpoint matches the challenge.
        digest = hashlib.sha256(calls[0]["verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == params["code_challenge"]
        assert calls[0]["redirect_uri"] == params["redirect_uri"]

        state = (await jane.get("/api/access")).json()
        assert (state["granted"], state["role"]) == (True, "visitor")
        assert state["identity"] == {"kind": "google", "name": "Jane Doe", "email": "jane@acme.example"}
        assert (await jane.get(GATED)).status_code == 404

        # The state is single-use.
        replay = await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert replay.headers["location"] == "/login?google=error"

    # Later, from another browser: the same account, back where they were going.
    async with client(app, ip="192.0.2.62") as later:
        params = await start_google(later, "/account")
        response = await later.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.headers["location"] == "/account"
        assert (await later.get("/api/account")).json()["account"] == "google:1001"
    assert await app.state.access.redis.hlen(f"{KEY}people") == 1


async def test_google_sign_in_refuses_bad_state_tokens_and_redirects(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client(app) as c:
        state = (await start_google(c, "//evil.example"))["state"]
        assert json.loads(await app.state.access.redis.get(f"{KEY}oauth:{state}"))["next"] == "/"

        await start_google(c)
        wrong = await c.get("/api/access/google/callback", params={"code": "abc", "state": "not-the-state"})
        assert wrong.headers["location"] == "/login?google=error"

        params = await start_google(c)
        cancelled = await c.get(
            "/api/access/google/callback", params={"error": "access_denied", "state": params["state"]}
        )
        assert cancelled.headers["location"] == "/login?google=cancelled"

        for bad in [{"aud": "someone-else"}, {"nonce": "other"}, {"email_verified": False}, {"exp": 1}]:
            fake_google(monkeypatch, **bad)
            params = await start_google(c)
            response = await c.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
            assert response.headers["location"] == "/login?google=error", bad
            assert (await c.get("/api/access")).json()["identity"] is None


async def test_an_admin_email_from_google_must_be_verified(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_google(monkeypatch, email=ADMIN_EMAIL, email_verified=False)
    async with client(app) as c:
        params = await start_google(c)
        await c.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert (await c.get("/api/admin/log")).status_code == 401
    fake_google(monkeypatch, email=ADMIN_EMAIL)
    async with client(app) as c:
        params = await start_google(c)
        await c.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert (await c.get("/api/admin/log")).status_code == 200


def test_google_needs_both_the_client_id_and_secret() -> None:
    with pytest.raises(ValueError, match="GOOGLE_CLIENT_ID"):
        make_settings(google_client_id=GOOGLE_ID)
    assert make_settings(google_client_id=" ", google_client_secret="").google_enabled is False


# ---------------------------------------------------------------- accounts
async def test_accounts_list_everyone_with_the_reports_they_generated(app: FastAPI, store: Store) -> None:
    access: AccessStore = app.state.access
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane, client(app, ip="192.0.2.60") as sam:
        await as_admin(app, admin)
        await as_sam(app, sam)
        await as_jane(app, jane)
        await jane.get("/api/access")  # a page load: a visit

        # Each new report's job remembers who asked for it; the job API doesn't show it.
        jane_job = (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["job_id"]
        sam_job = (await sam.post("/api/reports", json={"website": "stripe.com"})).json()["job_id"]
        assert (await store.get_job(jane_job) or {})["owner"] == "google:1001"
        assert (await store.get_job(sam_job) or {})["owner"] == "google:1002"
        assert "owner" not in (await jane.get(f"/api/jobs/{jane_job}")).json()

        # The worker credits finished reports (see test_worker); NVIDIA is still cached, Stripe expired.
        await store.save_report(sample_report("NVIDIA"), "nvidia")
        await access.add_report("google:1001", "nvidia", sample_report().generated_at)
        await access.add_report("google:1002", "stripe", sample_report().generated_at)
        await jane.get("/api/reports/nvidia")

        accounts = {a["key"]: a for a in (await admin.get("/api/admin/accounts")).json()}
        assert set(accounts) == {"google:9000", "google:1001", "google:1002"}
        jane_account = accounts["google:1001"]
        assert (jane_account["kind"], jane_account["email"], jane_account["views"]) == (
            "google",
            "jane@acme.example",
            1,
        )
        assert jane_account["visits"] >= 1
        assert [(r["slug"], r["company"]) for r in jane_account["reports"]] == [("nvidia", "NVIDIA")]
        assert [(r["slug"], r["company"]) for r in accounts["google:1002"]["reports"]] == [("stripe", None)]

        assert (await jane.get("/api/admin/accounts")).status_code == 403


async def test_accounts_include_google_sign_ins_from_before_accounts_had_stats(app: FastAPI) -> None:
    access: AccessStore = app.state.access
    await access.save_person("2002", "old@acme.example", "Old Timer")
    async with client(app) as admin:
        await as_admin(app, admin)
        accounts = (await admin.get("/api/admin/accounts")).json()
    old = next(a for a in accounts if a["email"] == "old@acme.example")
    assert (old["name"], old["sign_ins"], old["reports"]) == ("Old Timer", 1, [])
    assert old["first_seen"] and old["last_seen"]


# ---------------------------------------------------------------- private reports
async def test_without_signing_in_only_the_featured_reports_can_be_read(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), "nvidia", featured=True)
    await store.save_report(sample_report("Stripe"), "stripe")
    async with client(app) as c:
        listing = (await c.get("/api/reports")).json()
        assert ([r["slug"] for r in listing["featured"]], listing["recent"]) == (["nvidia"], [])
        sample = await c.get("/api/reports/nvidia")
        assert sample.status_code == 200
        assert sample.json()["company"] == "NVIDIA"
        # Anything else looks missing, and nothing can be started.
        assert (await c.get("/api/reports/stripe")).status_code == 404
        assert (await c.get("/api/reports/nothing")).status_code == 404
        assert (await c.post("/api/reports", json={"website": "stripe.com"})).status_code == 401


async def test_reports_are_private_to_the_account_that_asked_for_them(app: FastAPI, store: Store) -> None:
    access: AccessStore = app.state.access
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane, client(app, ip="192.0.2.60") as sam:
        await as_admin(app, admin)
        await as_jane(app, jane)
        await as_sam(app, sam)

        # Jane's report (the worker credits it), an older report nobody owns, and a featured one.
        await store.save_report(sample_report("NVIDIA"), "nvidia")
        await access.add_report("google:1001", "nvidia", sample_report().generated_at)
        await store.save_report(sample_report("Stripe"), "stripe")
        await store.save_report(sample_report("Spotify"), "spotify", featured=True)

        def slugs(listing: dict[str, list[dict[str, str]]], part: str) -> list[str]:
            return [r["slug"] for r in listing[part]]

        jane_list = (await jane.get("/api/reports")).json()
        assert (slugs(jane_list, "featured"), slugs(jane_list, "recent")) == (["spotify"], ["nvidia"])
        sam_list = (await sam.get("/api/reports")).json()
        assert (slugs(sam_list, "featured"), slugs(sam_list, "recent")) == (["spotify"], [])
        # the admin's list is the admin's own reports, like anyone's (everyone's: Admin → Report history)
        assert slugs((await admin.get("/api/reports")).json(), "recent") == []
        # a report of yours that's featured is still yours: listed under both
        await access.grant("google:1001", "spotify")
        jane_list = (await jane.get("/api/reports")).json()
        assert slugs(jane_list, "featured") == ["spotify"]
        assert sorted(slugs(jane_list, "recent")) == ["nvidia", "spotify"]

        # Someone else's report answers exactly like a missing one.
        assert (await sam.get("/api/reports/nvidia")).status_code == 404
        assert (await sam.get("/api/reports/stripe")).status_code == 404
        assert (await sam.get("/api/reports/spotify")).status_code == 200
        assert (await jane.get("/api/reports/nvidia")).status_code == 200
        assert (await admin.get("/api/reports/stripe")).status_code == 200

        # Asking for a company that's already cached makes it yours, without a new run.
        assert (await sam.post("/api/reports", json={"website": "nvidia.com"})).json() == {
            "status": "ready",
            "slug": "nvidia",
        }
        assert (await sam.get("/api/reports/nvidia")).status_code == 200
        assert slugs((await sam.get("/api/reports")).json(), "recent") == ["nvidia"]
        # ...and it isn't credited as generated by them.
        accounts = {a["key"]: a for a in (await admin.get("/api/admin/accounts")).json()}
        assert [r["slug"] for r in accounts["google:1001"]["reports"]] == ["nvidia"]
        assert accounts["google:1002"]["reports"] == []


async def test_joining_a_running_job_shares_its_report(app: FastAPI, store: Store) -> None:
    async with client(app, ip="192.0.2.60") as sam, client(app, ip="192.0.2.70") as jane:
        await as_sam(app, sam)
        await as_jane(app, jane)
        job = (await sam.post("/api/reports", json={"website": "acme.com"})).json()["job_id"]
        # Same company while it's running: Jane follows the same job, and gets the report too.
        assert (await jane.post("/api/reports", json={"website": "acme.com"})).json()["job_id"] == job
        await store.note_job(job, watch="1", admin="1")
        assert set((await jane.get(f"/api/jobs/{job}")).json()) == {"company", "status", "created_at"}
    assert (await store.get_job(job) or {})["owner"] == "google:1002"
    assert await store.job_viewers(job) == {"google:1001"}


async def test_admin_makes_a_report_a_public_sample(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    async with client(app) as admin, client(app, ip="192.0.2.80") as anon, client(app, ip="192.0.2.90") as jane:
        await as_admin(app, admin)
        await as_jane(app, jane)
        assert (await anon.get("/api/reports/nvidia")).status_code == 404
        # Only the admin may.
        assert (await anon.put("/api/admin/reports/nvidia/featured", json={"featured": True})).status_code == 401
        assert (await jane.put("/api/admin/reports/nvidia/featured", json={"featured": True})).status_code == 403
        assert (await admin.put("/api/admin/reports/nothing/featured", json={"featured": True})).status_code == 404

        assert (await admin.put("/api/admin/reports/nvidia/featured", json={"featured": True})).status_code == 204
        assert (await anon.get("/api/reports/nvidia")).status_code == 200
        assert [r["slug"] for r in (await anon.get("/api/reports")).json()["featured"]] == ["nvidia"]
        assert [await store.redis.ttl(k) for k in await store.redis.keys("compete:report:*nvidia")] == [-1]  # kept

        assert (await admin.put("/api/admin/reports/nvidia/featured", json={"featured": False})).status_code == 204
        assert (await anon.get("/api/reports/nvidia")).status_code == 404
        ttls = [await store.redis.ttl(k) for k in await store.redis.keys("compete:report:*nvidia")]
        assert len(ttls) == 1 and ttls[0] > 0  # expires again


# ---------------------------------------------------------------- plan requests
async def test_anyone_can_request_a_plan_and_the_admin_sees_it(app: FastAPI) -> None:
    async with client(app) as anon, client(app, ip="192.0.2.99") as admin, client(app, ip="192.0.2.98") as jane:
        await as_admin(app, admin)
        await as_jane(app, jane)
        sent = await anon.post(
            "/api/plan-requests",
            json={
                "plan": "pro",
                "billing": "annual",
                "email": " Jane@Acme.Example ",
                "company": "  Acme  ",
                "note": "",
            },
        )
        assert sent.status_code == 201
        assert sent.json()["email"] == "jane@acme.example" and sent.json()["account"] is None
        signed_in = await jane.post("/api/plan-requests", json={"plan": "team", "email": "jane@acme.example"})
        assert signed_in.json()["account"] == "google:1001"

        requests = (await admin.get("/api/admin/plan-requests")).json()
        assert [(r["plan"], r["billing"], r["company"], r["note"]) for r in requests] == [
            ("team", "monthly", None, None),
            ("pro", "annual", "Acme", None),
        ]
        assert (await anon.get("/api/admin/plan-requests")).status_code == 401


async def test_plan_requests_are_validated_and_rate_limited(app: FastAPI) -> None:
    async with client(app) as anon:
        assert (await anon.post("/api/plan-requests", json={"plan": "gold", "email": "a@b.co"})).status_code == 422
        bad_email = await anon.post("/api/plan-requests", json={"plan": "pro", "email": "nope"})
        assert bad_email.status_code == 422 and "valid email" in bad_email.text
        for _ in range(5):
            assert (await anon.post("/api/plan-requests", json={"plan": "pro", "email": "a@b.co"})).status_code == 201
        assert (await anon.post("/api/plan-requests", json={"plan": "pro", "email": "a@b.co"})).status_code == 429


async def test_the_admin_can_regenerate_a_fresh_report(app: FastAPI, store: Store) -> None:
    """Anyone else waits until a report is a day old (or another model wrote it)."""
    await store.save_report(sample_report("NVIDIA"))  # generated just now, by the current model
    body = {"website": "nvidia.com", "refresh": True}
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.post("/api/reports", json=body)).json()["status"] == "ready"
    async with client(app, "198.51.100.9") as admin:
        await as_admin(app, admin)
        assert (await admin.post("/api/reports", json=body)).status_code == 202
    assert [job[1] for job in app.state.queue.jobs] == ["nvidia.com"]


async def test_paused_sign_ins_turn_google_away_without_making_an_account(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch)
    access: AccessStore = app.state.access
    await access.set_logins_open(False)
    async with client(app, ip="192.0.2.51") as jane:
        params = await start_google(jane)
        response = await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.headers["location"] == "/login?google=closed"
        assert "compete_visitor=" not in response.headers.get("set-cookie", "")
        assert (await jane.get("/api/access")).json()["granted"] is False
    assert not await access.redis.hexists(f"{KEY}people", "1001")  # no account made
    fake_google(monkeypatch, email=ADMIN_EMAIL)
    async with client(app, ip="192.0.2.52") as boss:
        params = await start_google(boss)
        response = await boss.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.headers["location"] == "/r/nvidia"  # the admin gets in
