"""Access codes, sessions, the admin panel API and the activity log."""

from collections.abc import AsyncIterator

import fakeredis
import httpx
import pytest
from fastapi import FastAPI
from starlette.requests import Request

import app.access as access_module
from app.access import AccessStore
from app.api import create_app
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_api import FakeQueue

ADMIN, SHARED = "admin-secret", "shared-secret"
CHROME = "Mozilla/5.0 (Macintosh) Chrome/140"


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
        assert (await c.get("/api/access")).json() == {"required": False, "granted": True, "role": None}
        assert (await c.get("/api/reports")).status_code == 200
        assert (await c.get("/api/admin/codes")).status_code == 401  # no admin without ADMIN_CODE


async def test_locked_app_refuses_everything_but_health_meta_and_access(app: FastAPI) -> None:
    async with client(app) as c:
        for method, path in [
            ("GET", "/api/reports"),
            ("GET", "/api/reports/nvidia"),
            ("POST", "/api/reports"),
            ("GET", "/api/jobs/abc"),
            ("GET", "/api/jobs/abc/events"),
            ("GET", "/api/docs"),
            ("GET", "/api/openapi.json"),
        ]:
            response = await c.request(method, path, json={"company": "NVIDIA"} if method == "POST" else None)
            assert response.status_code == 401, path
        assert (await c.get("/api/meta")).status_code == 200
        assert (await c.get("/api/health")).status_code == 503  # open, just no worker in tests
        assert (await c.get("/api/access")).json() == {"required": True, "granted": False, "role": None}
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
        assert (await c.get("/api/access")).json() == {"required": True, "granted": True, "role": "visitor"}
        assert (await c.get("/api/reports")).status_code == 200
        assert (await c.get("/api/admin/codes")).status_code == 403


async def test_forged_or_tampered_cookies_are_refused(app: FastAPI) -> None:
    async with client(app) as c:
        await login(c, SHARED)
        real = c.cookies["compete_access"]
        who, _, sig = real.rpartition(".")
        for forged in ["forged", f"admin:{who.split(':')[1]}.{sig}", f"{who}.{'0' * len(sig)}", f"code:abc.{sig}"]:
            c.cookies.clear()
            c.cookies.set("compete_access", forged, domain="test")
            assert (await c.get("/api/reports")).status_code == 401, forged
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
        assert (await c.get("/api/reports")).status_code == 200
        app.state.access.settings = make_settings(access_code="new-shared", admin_code=ADMIN)
        assert (await c.get("/api/reports")).status_code == 401


async def test_logout_clears_the_session(app: FastAPI) -> None:
    async with client(app) as c:
        await login(c, SHARED)
        response = await c.post("/api/access/logout")
        assert response.status_code == 204
        assert (
            'compete_access=""' in response.headers["set-cookie"]
            or "max-age=0" in response.headers["set-cookie"].lower()
        )
        assert (await c.get("/api/reports")).status_code == 401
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
        assert (await recruiter.get("/api/reports")).status_code == 200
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
        assert (await recruiter.get("/api/reports")).status_code == 200

        assert (await admin.delete(f"/api/admin/codes/{code['id']}")).status_code == 204
        assert (await admin.delete(f"/api/admin/codes/{code['id']}")).status_code == 404
        assert (await recruiter.get("/api/reports")).status_code == 401
        assert (await login(recruiter, str(code["code"]))).status_code == 401


# ---------------------------------------------------------------- activity log
async def test_log_tracks_what_each_visitor_does_with_ip_and_browser(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    async with client(app) as admin, client(app, ip="192.0.2.50") as jane:
        await login(admin, ADMIN)
        code = await new_code(admin, "Jane Doe, recruiter at Acme")

        await login(jane, str(code["code"]))
        for _ in range(3):  # page loads and repeat views are throttled to one entry each
            await jane.get("/api/access")
            await jane.get("/api/reports/nvidia")
        await jane.post("/api/reports", json={"company": "Stripe"})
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
            ("generate", "Stripe"),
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
        assert (await jane.get("/api/reports")).status_code == 200  # still signed in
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
