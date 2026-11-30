"""Access codes, sessions, the admin panel API and the activity log."""

import base64
import hashlib
import json
import time
from collections.abc import AsyncIterator

import fakeredis
import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request

import app.access as access_module
import app.google_auth as google_auth
from app.access import AccessStore
from app.api import create_app
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_api import FakeQueue

ADMIN, SHARED = "admin-secret", "shared-secret"
CHROME = "Mozilla/5.0 (Macintosh) Chrome/140"


# Needs a session (unlike the report list, which shows the samples to anyone): 401 when
# signed out, 404 (no such job) when signed in.
GATED = "/api/jobs/none"


@pytest.fixture
def store() -> Store:
    settings = make_settings(access_code=SHARED, admin_code=ADMIN, access_attempts_per_15_min=3)
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)


@pytest.fixture
async def app(store: Store) -> AsyncIterator[FastAPI]:
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


def client(app: FastAPI, ip: str = "203.0.113.7") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(ip, 40000))
    # https, so the client sends back the Secure cookie.
    return httpx.AsyncClient(transport=transport, base_url="https://test", headers={"User-Agent": CHROME})


async def login(c: httpx.AsyncClient, code: str) -> httpx.Response:
    return await c.post("/api/access", json={"code": code})


async def new_code(c: httpx.AsyncClient, comment: str, code: str | None = None) -> dict[str, object]:
    response = await c.post("/api/admin/codes", json={"comment": comment, "code": code})
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


# ---------------------------------------------------------------- the gate
async def test_open_when_no_codes_are_configured() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        assert (await c.get("/api/access")).json() == {
            "required": False,
            "granted": True,
            "role": None,
            "google": False,
            "email": False,
            "report_emails": False,
            "identity": None,
        }
        assert (await c.get(GATED)).status_code != 401
        assert (await c.get("/api/admin/codes")).status_code == 401  # no admin without ADMIN_CODE


async def test_locked_app_refuses_everything_but_health_meta_access_and_samples(app: FastAPI) -> None:
    async with client(app) as c:
        for method, path in [
            ("POST", "/api/reports"),
            ("GET", "/api/reports/nvidia/extra"),
            ("GET", "/api/jobs/abc"),
            ("GET", "/api/jobs/abc/events"),
            ("GET", "/api/docs"),
            ("GET", "/api/openapi.json"),
        ]:
            response = await c.request(method, path, json={"company": "NVIDIA"} if method == "POST" else None)
            assert response.status_code == 401, path
        assert (await c.get("/api/meta")).status_code == 200
        assert (await c.get("/api/health")).status_code == 503  # open, just no worker in tests
        assert (await c.get("/api/access")).json() == {
            "required": True,
            "granted": False,
            "role": None,
            "google": False,
            "email": False,
            "report_emails": False,
            "identity": None,
        }
        for method, path in [("GET", "/api/admin/codes"), ("POST", "/api/admin/codes"), ("GET", "/api/admin/log")]:
            assert (await c.request(method, path, json={})).status_code == 401, path


async def test_shared_code_unlocks_as_visitor_with_a_signed_httponly_cookie(app: FastAPI) -> None:
    async with client(app) as c:
        response = await login(c, f"  {SHARED} ")
        assert response.status_code == 200
        assert response.json() == {"role": "visitor"}
        cookie = response.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=lax", "max-age=2592000", "path=/"):
            assert attribute in cookie
        assert SHARED not in cookie
        assert (await c.get("/api/access")).json()["role"] == "visitor"
        assert (await c.get(GATED)).status_code != 401
        assert (await c.get("/api/admin/codes")).status_code == 403


async def test_forged_or_tampered_cookies_are_refused(app: FastAPI) -> None:
    async with client(app) as c:
        await login(c, SHARED)
        real = c.cookies["compete_access"]
        who, _, sig = real.rpartition(".")
        for forged in ["forged", f"admin:{who.split(':')[1]}.{sig}", f"{who}.{'0' * len(sig)}", f"code:abc.{sig}"]:
            c.cookies.clear()
            c.cookies.set("compete_access", forged, domain="test")
            assert (await c.get(GATED)).status_code == 401, forged
            assert (await c.get("/api/admin/codes")).status_code == 401, forged


async def test_wrong_codes_are_refused_logged_and_cooled_down(app: FastAPI) -> None:
    async with client(app) as c:
        for _ in range(3):
            response = await login(c, "guess")
            assert response.status_code == 401
            assert response.json() == {"detail": "That code isn't right."}
            assert "set-cookie" not in response.headers
        refused = await login(c, SHARED)
        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "900"
    async with client(app, ip="198.51.100.9") as admin:
        assert (await login(admin, ADMIN)).json() == {"role": "admin"}
        log = (await admin.get("/api/admin/log")).json()
        failed = [e for e in log if e["event"] == "failed"]
        assert len(failed) == 3
        assert failed[0]["ip"] == "203.0.113.7"
        assert failed[0]["label"] == "Wrong code"
        assert "guess" not in str(log)  # wrong codes aren't stored (they might be near-misses)


async def test_changing_an_env_code_signs_its_holders_out(app: FastAPI, store: Store) -> None:
    async with client(app) as c:
        await login(c, SHARED)
        assert (await c.get(GATED)).status_code != 401
        app.state.access.settings = make_settings(access_code="new-shared", admin_code=ADMIN)
        assert (await c.get(GATED)).status_code == 401


async def test_logout_clears_the_session(app: FastAPI) -> None:
    async with client(app) as c:
        await login(c, SHARED)
        response = await c.post("/api/access/logout")
        assert response.status_code == 204
        assert (
            'compete_access=""' in response.headers["set-cookie"]
            or "max-age=0" in response.headers["set-cookie"].lower()
        )
        assert (await c.get(GATED)).status_code == 401
        assert (await c.get("/api/access")).json()["granted"] is False


# ---------------------------------------------------------------- admin panel
async def test_admin_creates_per_person_codes_that_unlock_the_app(app: FastAPI) -> None:
    async with client(app) as admin, client(app, ip="192.0.2.50") as recruiter:
        await login(admin, ADMIN)
        assert (await admin.get("/api/access")).json()["role"] == "admin"

        generated = await new_code(admin, "  Jane Doe,   recruiter at Acme ")
        assert generated["comment"] == "Jane Doe, recruiter at Acme"
        assert str(generated["code"]).count("-") == 2 and len(str(generated["code"])) == 14
        custom = await new_code(admin, "Sam, hiring manager at Globex", "Globex-2026")
        assert custom["code"] == "globex-2026"

        listed = (await admin.get("/api/admin/codes")).json()
        assert [c["comment"] for c in listed] == ["Sam, hiring manager at Globex", "Jane Doe, recruiter at Acme"]

        assert (await login(recruiter, "GLOBEX-2026")).json() == {"role": "visitor"}  # case doesn't matter
        assert (await recruiter.get(GATED)).status_code != 401
        assert (await recruiter.get("/api/admin/log")).status_code == 403

        sam = next(c for c in (await admin.get("/api/admin/codes")).json() if c["id"] == custom["id"])
        assert sam["logins"] == 1
        assert sam["last_used_at"] is not None


async def test_bad_or_taken_codes_are_refused(app: FastAPI) -> None:
    async with client(app) as admin:
        await login(admin, ADMIN)
        await new_code(admin, "First", "acme-1")
        assert (await admin.post("/api/admin/codes", json={"comment": "Dup", "code": "ACME-1"})).status_code == 409
        assert (await admin.post("/api/admin/codes", json={"comment": "Env", "code": SHARED})).status_code == 409
        for bad in ["abc", "has space", "émoji", "-leading"]:
            response = await admin.post("/api/admin/codes", json={"comment": "Bad", "code": bad})
            assert response.status_code == 422, bad
        assert (await admin.post("/api/admin/codes", json={"comment": "   "})).status_code == 422


async def test_deleting_a_code_signs_its_holder_out(app: FastAPI) -> None:
    async with client(app) as admin, client(app, ip="192.0.2.50") as recruiter:
        await login(admin, ADMIN)
        code = await new_code(admin, "Temp access")
        await login(recruiter, str(code["code"]))
        assert (await recruiter.get(GATED)).status_code != 401

        assert (await admin.delete(f"/api/admin/codes/{code['id']}")).status_code == 204
        assert (await admin.delete(f"/api/admin/codes/{code['id']}")).status_code == 404
        assert (await recruiter.get(GATED)).status_code == 401
        assert (await login(recruiter, str(code["code"]))).status_code == 401


# ---------------------------------------------------------------- activity log
async def test_log_tracks_what_each_visitor_does_with_ip_and_browser(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), "nvidia", featured=True)  # featured: anyone may open it
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane:
        await login(admin, ADMIN)
        code = await new_code(admin, "Jane Doe, recruiter at Acme")

        await login(jane, str(code["code"]))
        for _ in range(3):  # page loads and repeat views are throttled to one entry each
            await jane.get("/api/access")
            await jane.get("/api/reports/nvidia")
        await jane.post("/api/reports", json={"website": "stripe.com"})
        await jane.post("/api/access/logout")

        # The admin's own use isn't logged, apart from signing in.
        await admin.get("/api/access")
        await admin.get("/api/reports/nvidia")

        log = (await admin.get("/api/admin/log")).json()
        janes = [e for e in log if e["who"] == f"code:{code['id']}"]
        assert [(e["event"], e["detail"]) for e in reversed(janes)] == [
            ("login", ""),
            ("visit", ""),
            ("view_report", "nvidia"),
            ("generate", "stripe.com"),
            ("logout", ""),
        ]
        assert all(e["ip"] == "192.0.2.50" and e["user_agent"] == CHROME for e in janes)
        assert all(e["label"] == "Jane Doe, recruiter at Acme" for e in janes)
        assert [e["event"] for e in log if e["label"] == "Admin"] == ["login"]

        # Entries keep their label after the code is deleted.
        await admin.delete(f"/api/admin/codes/{code['id']}")
        assert len([e for e in (await admin.get("/api/admin/log")).json() if e["who"] == f"code:{code['id']}"]) == 5


async def test_log_is_capped(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(access_module, "LOG_LIMIT", 5)
    access = AccessStore(store.redis, store.settings)
    request = Request({"type": "http", "headers": [], "client": ("192.0.2.1", 1), "method": "GET", "path": "/"})
    for _ in range(8):
        await access.record("failed", request, None)
    assert len(await access.events(100)) == 5


def test_admin_code_must_differ_from_the_shared_code() -> None:
    with pytest.raises(ValueError, match="ADMIN_CODE must differ"):
        make_settings(access_code="same", admin_code="same")
    assert make_settings(access_code="", admin_code="  ").admin_code is None


# ---------------------------------------------------------------- editing and usage
async def test_admin_edits_a_codes_comment_and_code(app: FastAPI) -> None:
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane:
        await login(admin, ADMIN)
        code = await new_code(admin, "Jane", "jane-old")
        await login(jane, "jane-old")

        response = await admin.patch(f"/api/admin/codes/{code['id']}", json={"comment": " Jane Doe,  Acme "})
        assert response.status_code == 200
        assert response.json()["comment"] == "Jane Doe, Acme"
        assert response.json()["code"] == "jane-old"

        response = await admin.patch(f"/api/admin/codes/{code['id']}", json={"code": "Jane-New"})
        assert response.json()["code"] == "jane-new"
        assert (await jane.get(GATED)).status_code != 401  # still signed in
        async with client(app, ip="192.0.2.60") as other:
            assert (await login(other, "jane-old")).status_code == 401  # the old code/link is dead
            assert (await login(other, "jane-new")).json() == {"role": "visitor"}

        assert (await admin.patch(f"/api/admin/codes/{code['id']}", json={"comment": "  "})).status_code == 422
        assert (await admin.patch(f"/api/admin/codes/{code['id']}", json={"code": "no"})).status_code == 422
        await new_code(admin, "Sam", "sam-code")
        assert (await admin.patch(f"/api/admin/codes/{code['id']}", json={"code": "sam-code"})).status_code == 409
        assert (await admin.patch("/api/admin/codes/missing", json={"comment": "x"})).status_code == 404
        assert (await jane.patch(f"/api/admin/codes/{code['id']}", json={"comment": "x"})).status_code == 403


async def test_codes_show_how_often_and_where_they_were_used(app: FastAPI) -> None:
    async with client(app) as admin:
        await login(admin, ADMIN)
        code = await new_code(admin, "Jane", "jane-code")
        for ip, visits in [("192.0.2.50", 2), ("198.51.100.7", 1)]:
            async with client(app, ip=ip) as jane:
                await login(jane, "jane-code")
                for _ in range(visits):
                    await jane.get("/api/access")  # throttled: one visit per IP per half hour

        listed = next(c for c in (await admin.get("/api/admin/codes")).json() if c["id"] == code["id"])
        assert listed["logins"] == 2
        assert listed["visits"] == 2
        assert [(u["ip"], u["count"]) for u in listed["ips"]] == [("198.51.100.7", 2), ("192.0.2.50", 2)]

        await admin.delete(f"/api/admin/codes/{code['id']}")
        assert not await app.state.access.redis.keys("compete:access:usage:*")


# ---------------------------------------------------------------- Google or guest
GOOGLE_ID = "client-123.apps.googleusercontent.com"


@pytest.fixture
async def google_app() -> AsyncIterator[FastAPI]:
    settings = make_settings(
        access_code=SHARED,
        admin_code=ADMIN,
        google_client_id=GOOGLE_ID,
        google_client_secret="google-secret",
        public_url="https://compete.example",
    )
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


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


async def test_google_is_offered_only_when_configured(app: FastAPI, google_app: FastAPI) -> None:
    async with client(app) as c:
        await login(c, SHARED)
        assert (await c.get("/api/access")).json()["google"] is False
        assert (await c.get("/api/access/google")).headers["location"] == "/?google=error"
    async with client(google_app) as c:
        await login(c, SHARED)
        assert (await c.get("/api/access")).json()["google"] is True


async def test_signing_in_with_google_names_the_visitor(google_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_google(monkeypatch)
    async with client(google_app) as admin, client(google_app, ip="192.0.2.50") as jane:
        await login(admin, ADMIN)
        code = await new_code(admin, "Jane, Acme", "jane-code")
        await login(jane, "jane-code")

        params = await start_google(jane)
        assert params["client_id"] == GOOGLE_ID
        assert params["redirect_uri"] == "https://compete.example/api/access/google/callback"
        assert params["code_challenge_method"] == "S256"
        assert params["scope"] == "openid email profile"

        response = await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.status_code == 302
        assert response.headers["location"] == "/r/nvidia"
        # PKCE: the verifier sent to Google's token endpoint matches the challenge.
        digest = hashlib.sha256(calls[0]["verifier"].encode()).digest()
        assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == params["code_challenge"]
        assert calls[0]["redirect_uri"] == params["redirect_uri"]

        assert (await jane.get("/api/access")).json()["identity"] == {
            "kind": "google",
            "name": "Jane Doe",
            "email": "jane@acme.example",
        }

        listed = next(c for c in (await admin.get("/api/admin/codes")).json() if c["id"] == code["id"])
        assert [(p["name"], p["email"]) for p in listed["people"]] == [("Jane Doe", "jane@acme.example")]
        log = (await admin.get("/api/admin/log")).json()
        assert {e["event"] for e in log if e["email"] == "jane@acme.example"} >= {"google", "visit"}
        assert next(e for e in log if e["event"] == "google")["person"] == "Jane Doe"

        # The state is single-use.
        replay = await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert replay.headers["location"] == "/?google=error"


async def test_google_sign_in_refuses_bad_state_tokens_and_redirects(
    google_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with client(google_app) as c:
        await login(c, SHARED)

        assert (
            json.loads(
                await google_app.state.access.redis.get(
                    f"compete:access:oauth:{(await start_google(c, '//evil.example'))['state']}"
                )
            )["next"]
            == "/"
        )

        params = await start_google(c)
        wrong = await c.get("/api/access/google/callback", params={"code": "abc", "state": "not-the-state"})
        assert wrong.headers["location"] == "/?google=error"

        params = await start_google(c)
        cancelled = await c.get(
            "/api/access/google/callback", params={"error": "access_denied", "state": params["state"]}
        )
        assert cancelled.headers["location"] == "/?google=cancelled"

        for bad in [{"aud": "someone-else"}, {"nonce": "other"}, {"email_verified": False}, {"exp": 1}]:
            fake_google(monkeypatch, **bad)
            params = await start_google(c)
            response = await c.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
            assert response.headers["location"] == "/?google=error", bad
            assert (await c.get("/api/access")).json()["identity"] is None


async def test_continuing_as_guest_is_remembered_and_counted(google_app: FastAPI) -> None:
    async with client(google_app) as admin, client(google_app, ip="192.0.2.50") as visitor:
        await login(admin, ADMIN)
        code = await new_code(admin, "Sam", "sam-code")
        await login(visitor, "sam-code")
        assert (await visitor.post("/api/access/guest")).status_code == 204
        assert (await visitor.get("/api/access")).json()["identity"] == {"kind": "guest", "name": "Guest", "email": ""}

        listed = next(c for c in (await admin.get("/api/admin/codes")).json() if c["id"] == code["id"])
        assert listed["guests"] == 1
        assert listed["people"] == []
        assert next(e for e in (await admin.get("/api/admin/log")).json() if e["event"] == "guest")["person"] == "Guest"

        # Signing out forgets both the code and the choice.
        response = await visitor.post("/api/access/logout")
        assert response.headers.get_list("set-cookie")[1].startswith("compete_visitor=")
        await login(visitor, "sam-code")
        assert (await visitor.get("/api/access")).json()["identity"] is None


async def test_visitor_and_session_cookies_cannot_stand_in_for_each_other(google_app: FastAPI) -> None:
    async with client(google_app) as c:
        await login(c, SHARED)
        await c.post("/api/access/guest")
        session, visitor = c.cookies["compete_access"], c.cookies["compete_visitor"]
        c.cookies.clear()
        c.cookies.set("compete_access", visitor, domain="test")
        assert (await c.get(GATED)).status_code == 401
        c.cookies.clear()
        c.cookies.set("compete_access", session, domain="test")
        c.cookies.set("compete_visitor", session, domain="test")
        assert (await c.get("/api/access")).json()["identity"] is None


def test_google_needs_both_the_client_id_and_secret() -> None:
    with pytest.raises(ValueError, match="GOOGLE_CLIENT_ID"):
        make_settings(google_client_id=GOOGLE_ID)
    assert make_settings(google_client_id=" ", google_client_secret="").google_enabled is False


# ---------------------------------------------------------------- accounts
async def test_accounts_list_google_users_and_guest_with_the_reports_they_generated(
    google_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch)
    store: Store = google_app.state.store
    access: AccessStore = google_app.state.access
    async with (
        client(google_app) as admin,
        client(google_app, ip="192.0.2.50") as jane,
        client(google_app, ip="192.0.2.60") as guest,
    ):
        await login(admin, ADMIN)
        await new_code(admin, "Jane, Acme", "jane-code")
        await login(jane, "jane-code")
        params = await start_google(jane)
        await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        await jane.get("/api/access")  # a page load: a visit
        await login(guest, SHARED)
        await guest.post("/api/access/guest")

        # Each new report's job remembers who asked for it; the job API doesn't show it.
        jane_job = (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["job_id"]
        guest_job = (await guest.post("/api/reports", json={"website": "stripe.com"})).json()["job_id"]
        admin_job = (await admin.post("/api/reports", json={"website": "spotify.com"})).json()["job_id"]
        assert (await store.get_job(jane_job) or {})["owner"] == "google:1001"
        assert (await store.get_job(guest_job) or {})["owner"] == "guest"
        assert (await store.get_job(admin_job) or {})["owner"] == "admin"
        assert "owner" not in (await jane.get(f"/api/jobs/{jane_job}")).json()

        # The worker credits finished reports (see test_worker); NVIDIA is still cached, Stripe expired.
        await store.save_report(sample_report("NVIDIA"), "nvidia")
        await access.add_report("google:1001", "nvidia", sample_report().generated_at)
        await access.add_report("guest", "stripe", sample_report().generated_at)
        await jane.get("/api/reports/nvidia")

        accounts = (await admin.get("/api/admin/accounts")).json()
        assert [a["name"] for a in accounts if a["kind"] != "admin"] == ["Jane Doe", "Guest"]  # most recent first
        by_kind = {a["kind"]: a for a in accounts}
        jane_account = by_kind["google"]
        assert jane_account["email"] == "jane@acme.example"
        assert (jane_account["sign_ins"], jane_account["views"]) == (1, 1)
        assert jane_account["visits"] >= 1
        assert [(r["slug"], r["company"]) for r in jane_account["reports"]] == [("nvidia", "NVIDIA")]
        assert by_kind["guest"]["sign_ins"] == 1
        assert [(r["slug"], r["company"]) for r in by_kind["guest"]["reports"]] == [("stripe", None)]

        assert (await jane.get("/api/admin/accounts")).status_code == 403


async def test_accounts_include_google_sign_ins_from_before_accounts_existed(google_app: FastAPI) -> None:
    access: AccessStore = google_app.state.access
    await access.save_person("2002", "old@acme.example", "Old Timer")
    async with client(google_app) as admin:
        await login(admin, ADMIN)
        accounts = (await admin.get("/api/admin/accounts")).json()
    old = next(a for a in accounts if a["email"] == "old@acme.example")
    assert (old["name"], old["sign_ins"], old["reports"]) == ("Old Timer", 1, [])
    assert old["first_seen"] and old["last_seen"]


# ---------------------------------------------------------------- private reports
async def test_without_a_code_only_the_featured_reports_can_be_read(app: FastAPI, store: Store) -> None:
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


async def test_reports_are_private_to_the_account_that_asked_for_them(
    google_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch)
    store: Store = google_app.state.store
    access: AccessStore = google_app.state.access
    async with (
        client(google_app) as admin,
        client(google_app, ip="192.0.2.50") as jane,
        client(google_app, ip="192.0.2.60") as guest,
    ):
        await login(admin, ADMIN)
        await new_code(admin, "Jane", "jane-code")
        await login(jane, "jane-code")
        params = await start_google(jane)
        await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        await login(guest, SHARED)
        await guest.post("/api/access/guest")

        # Jane's report (the worker credits it), an older report nobody owns, and a featured one.
        await store.save_report(sample_report("NVIDIA"), "nvidia")
        await access.add_report("google:1001", "nvidia", sample_report().generated_at)
        await store.save_report(sample_report("Stripe"), "stripe")
        await store.save_report(sample_report("Spotify"), "spotify", featured=True)

        def slugs(listing: dict[str, list[dict[str, str]]], part: str) -> list[str]:
            return [r["slug"] for r in listing[part]]

        jane_list = (await jane.get("/api/reports")).json()
        assert (slugs(jane_list, "featured"), slugs(jane_list, "recent")) == (["spotify"], ["nvidia"])
        guest_list = (await guest.get("/api/reports")).json()
        assert (slugs(guest_list, "featured"), slugs(guest_list, "recent")) == (["spotify"], [])
        assert sorted(slugs((await admin.get("/api/reports")).json(), "recent")) == ["nvidia", "stripe"]

        # Someone else's report answers exactly like a missing one.
        assert (await guest.get("/api/reports/nvidia")).status_code == 404
        assert (await guest.get("/api/reports/stripe")).status_code == 404
        assert (await guest.get("/api/reports/spotify")).status_code == 200
        assert (await jane.get("/api/reports/nvidia")).status_code == 200
        assert (await admin.get("/api/reports/stripe")).status_code == 200

        # Asking for a company that's already cached makes it yours, without a new run.
        assert (await guest.post("/api/reports", json={"website": "nvidia.com"})).json() == {
            "status": "ready",
            "slug": "nvidia",
        }
        assert (await guest.get("/api/reports/nvidia")).status_code == 200
        assert slugs((await guest.get("/api/reports")).json(), "recent") == ["nvidia"]
        # ...and it isn't credited as generated by them.
        accounts = {a["key"]: a for a in (await admin.get("/api/admin/accounts")).json()}
        assert [r["slug"] for r in accounts["google:1001"]["reports"]] == ["nvidia"]
        assert accounts["guest"]["reports"] == []


async def test_joining_a_running_job_shares_its_report(google_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_google(monkeypatch)
    store: Store = google_app.state.store
    async with (
        client(google_app) as admin,
        client(google_app, ip="192.0.2.60") as guest,
        client(google_app, ip="192.0.2.70") as jane,
    ):
        await login(admin, ADMIN)
        await new_code(admin, "Jane", "jane-code")
        await login(guest, SHARED)
        await guest.post("/api/access/guest")
        job = (await guest.post("/api/reports", json={"website": "acme.com"})).json()["job_id"]

        await login(jane, "jane-code")
        params = await start_google(jane)
        await jane.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        # Same company while it's running: Jane follows the same job, and gets the report too.
        assert (await jane.post("/api/reports", json={"website": "acme.com"})).json()["job_id"] == job
    assert (await store.get_job(job) or {})["owner"] == "guest"
    assert await store.job_viewers(job) == {"google:1001"}


async def test_admin_makes_a_report_a_public_sample(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    async with client(app) as admin, client(app, ip="192.0.2.80") as anon, client(app, ip="192.0.2.90") as visitor:
        await login(admin, ADMIN)
        await login(visitor, SHARED)
        assert (await anon.get("/api/reports/nvidia")).status_code == 404
        # Only the admin may.
        assert (await anon.put("/api/admin/reports/nvidia/featured", json={"featured": True})).status_code == 401
        assert (await visitor.put("/api/admin/reports/nvidia/featured", json={"featured": True})).status_code == 403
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
    async with client(app) as anon, client(app, ip="192.0.2.99") as admin:
        await login(admin, ADMIN)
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

        requests = (await admin.get("/api/admin/plan-requests")).json()
        assert [(r["plan"], r["billing"], r["company"], r["note"]) for r in requests] == [
            ("pro", "annual", "Acme", None)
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


async def test_a_known_google_account_logs_in_without_the_code(
    google_app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_google(monkeypatch)
    async with client(google_app, ip="192.0.2.60") as stranger:
        # Never signed up (that needs a code): turned away, with nothing set.
        params = await start_google(stranger)
        response = await stranger.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.headers["location"] == "/login?google=unknown"
        assert (await stranger.get("/api/access")).json()["granted"] is False
        assert await google_app.state.access.redis.hget("compete:access:people", "1001") is None

    async with client(google_app, ip="192.0.2.61") as first:
        await login(first, SHARED)
        params = await start_google(first)
        await first.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})

    async with client(google_app, ip="192.0.2.62") as later:
        params = await start_google(later, "/account")
        response = await later.get("/api/access/google/callback", params={"code": "abc", "state": params["state"]})
        assert response.headers["location"] == "/account"
        state = (await later.get("/api/access")).json()
        assert state["granted"] is True and state["role"] == "visitor"
        assert state["identity"]["email"] == "jane@acme.example"
        assert (await later.get("/api/account")).status_code == 200
