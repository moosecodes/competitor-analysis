import json
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import fakeredis
import httpx
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.store import Store
from tests.fakes import make_settings, sample_report


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[str, str, str]] = []

    async def enqueue(self, job_id: str, company: str, input_slug: str) -> None:
        self.jobs.append((job_id, company, input_slug))


@pytest.fixture
def store() -> Store:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    return Store(redis, make_settings(reports_per_ip_per_hour=2, reports_per_day=3))


@pytest.fixture
def queue() -> FakeQueue:
    return FakeQueue()


@pytest.fixture
async def app(store: Store, queue: FakeQueue) -> AsyncIterator[FastAPI]:
    application = create_app(settings=store.settings, store=store, queue=queue)
    async with application.router.lifespan_context(application):
        yield application


def client(app: FastAPI, ip: str = "203.0.113.7") -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app, client=(ip, 40000))
    # https, so the client sends back the Secure access cookie.
    return httpx.AsyncClient(transport=transport, base_url="https://test")


# ---------------------------------------------------------------- health
async def test_health_requires_a_live_worker(app: FastAPI, store: Store) -> None:
    async with client(app) as c:
        response = await c.get("/api/health")
        assert response.status_code == 503
        assert response.json() == {"status": "degraded", "redis": True, "worker": False}

        await store.redis.set("arq:queue:health-check", "ok", ex=11)
        response = await c.get("/api/health")
        assert response.status_code == 200
        assert response.json()["status"] == "ok"


async def test_meta_reports_version_and_model(store: Store, queue: FakeQueue) -> None:
    settings = make_settings(app_version="v0.1.1-c88f300", llm_model="gpt-4o-mini")
    application = create_app(settings=settings, store=store, queue=queue)
    async with application.router.lifespan_context(application), client(application) as c:
        response = await c.get("/api/meta")
    assert response.json() == {"version": "v0.1.1-c88f300", "model": "gpt-4o-mini"}


# --------------------------------------------------------------- reports
async def test_new_company_is_queued(app: FastAPI, store: Store, queue: FakeQueue) -> None:
    async with client(app) as c:
        response = await c.post("/api/reports", json={"company": "  NVIDIA  "})
    assert response.status_code == 202
    job_id = response.json()["job_id"]
    assert queue.jobs == [(job_id, "NVIDIA", "nvidia")]
    job = await store.get_job(job_id)
    assert job is not None and job["status"] == "queued"


async def test_double_submit_reuses_the_running_job(app: FastAPI, queue: FakeQueue) -> None:
    async with client(app) as c:
        first = (await c.post("/api/reports", json={"company": "NVIDIA"})).json()
        second = (await c.post("/api/reports", json={"company": "nvidia"})).json()
        third = (await c.post("/api/reports", json={"company": "Nvidia"})).json()
    assert first["job_id"] == second["job_id"] == third["job_id"]
    assert len(queue.jobs) == 1  # and only one report counted against the limit


async def test_cached_report_is_served_without_a_job(app: FastAPI, store: Store, queue: FakeQueue) -> None:
    await store.save_report(sample_report("NVIDIA"))
    async with client(app) as c:
        response = await c.post("/api/reports", json={"company": "nvidia"})
        assert response.status_code == 200
        assert response.json() == {"status": "ready", "slug": "nvidia"}

        report = await c.get("/api/reports/nvidia")
        assert report.status_code == 200
        assert report.json()["company"] == "NVIDIA"
        assert "max-age" in report.headers["cache-control"]
    assert queue.jobs == []


async def test_alias_finds_the_canonical_report(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), input_slug="nvidia-corporation")
    async with client(app) as c:
        response = await c.post("/api/reports", json={"company": "NVIDIA Corporation"})
    assert response.json() == {"status": "ready", "slug": "nvidia"}


async def test_refresh_only_regenerates_stale_reports(app: FastAPI, store: Store, queue: FakeQueue) -> None:
    await store.save_report(sample_report("NVIDIA"))
    await store.save_report(sample_report("AMD", generated_at=datetime.now(UTC) - timedelta(days=2)))
    async with client(app) as c:
        fresh = await c.post("/api/reports", json={"company": "NVIDIA", "refresh": True})
        stale = await c.post("/api/reports", json={"company": "AMD", "refresh": True})
    assert fresh.json()["status"] == "ready"
    assert stale.status_code == 202
    assert [job[1] for job in queue.jobs] == ["AMD"]


async def test_report_from_another_model_can_be_regenerated_at_once(
    app: FastAPI, store: Store, queue: FakeQueue
) -> None:
    await store.save_report(sample_report("Spotify", model="gpt-4o-mini"))  # generated just now
    async with client(app) as c:
        # A normal search still serves the cached report...
        assert (await c.post("/api/reports", json={"company": "Spotify"})).json()["status"] == "ready"
        # ...but an explicit refresh doesn't wait 24 hours when the model has changed.
        refreshed = await c.post("/api/reports", json={"company": "Spotify", "refresh": True})
    assert refreshed.status_code == 202
    assert [job[1] for job in queue.jobs] == ["Spotify"]


async def test_regenerated_report_at_a_new_slug_replaces_the_old_one(app: FastAPI, store: Store) -> None:
    old = sample_report("Spotify Technology S.A.", model="gpt-4o-mini")
    await store.save_report(old, featured=True)
    # The new model names it "Spotify": the regeneration request was for the old slug.
    await store.save_report(sample_report("Spotify"), input_slug="spotify-technology-s-a")

    assert await store.get_report_json("spotify-technology-s-a") is None  # old report gone
    assert await store.resolve("spotify-technology-s-a") == "spotify"
    assert await store.redis.ttl("compete:report:v1:spotify") == -1  # featured status carried over
    assert await store.redis.ttl("compete:alias:spotify-technology-s-a") == -1
    async with client(app) as c:
        listed = (await c.get("/api/reports")).json()
        old_url = await c.get("/api/reports/spotify-technology-s-a")
    assert [r["slug"] for r in listed["featured"]] == ["spotify"]
    assert listed["recent"] == []
    assert old_url.status_code == 200 and old_url.json()["slug"] == "spotify"  # old links still work


async def test_unknown_report_is_404(app: FastAPI) -> None:
    async with client(app) as c:
        assert (await c.get("/api/reports/nope")).status_code == 404


@pytest.mark.parametrize("company", ["", "   ", "!!!", "x" * 81])
async def test_invalid_input_is_rejected(app: FastAPI, company: str) -> None:
    async with client(app) as c:
        assert (await c.post("/api/reports", json={"company": company})).status_code == 422


async def test_list_separates_featured_and_recent(app: FastAPI, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), featured=True)
    await store.save_report(sample_report("AMD"))
    async with client(app) as c:
        body = (await c.get("/api/reports")).json()
    assert [r["slug"] for r in body["featured"]] == ["nvidia"]
    assert [r["slug"] for r in body["recent"]] == ["amd"]
    assert body["featured"][0]["competitors"] == ["AMD"]
    assert await store.redis.ttl("compete:report:v1:nvidia") == -1  # featured never expires
    assert await store.redis.ttl("compete:report:v1:amd") > 0

    featured, recent = body["featured"][0], body["recent"][0]
    assert featured["featured"] is True and featured["expires_at"] is None
    assert recent["featured"] is False and recent["model"] == "gpt-6-luna"
    remaining = datetime.fromisoformat(recent["expires_at"]) - datetime.now(UTC)
    assert timedelta(days=6, hours=23) < remaining <= timedelta(days=7)  # REPORT_TTL_HOURS default


# ------------------------------------------------------------ rate limits
async def test_per_client_limit_refuses_and_refunds(app: FastAPI, store: Store, queue: FakeQueue) -> None:
    async with client(app, ip="198.51.100.1") as c:
        assert (await c.post("/api/reports", json={"company": "A one"})).status_code == 202
        assert (await c.post("/api/reports", json={"company": "B two"})).status_code == 202
        refused = await c.post("/api/reports", json={"company": "C three"})
    assert refused.status_code == 429
    assert "per hour" in refused.json()["detail"]
    assert 0 < int(refused.headers["retry-after"]) <= 3600
    assert len(queue.jobs) == 2
    # The refused attempt was refunded and doesn't block a later retry of the same company.
    assert await store.redis.get("compete:inflight:c-three") is None

    async with client(app, ip="198.51.100.2") as other:
        assert (await other.post("/api/reports", json={"company": "C three"})).status_code == 202


async def test_daily_budget_applies_across_clients(app: FastAPI, queue: FakeQueue) -> None:
    for i, ip in enumerate(["192.0.2.1", "192.0.2.2", "192.0.2.3"]):
        async with client(app, ip=ip) as c:
            assert (await c.post("/api/reports", json={"company": f"Company {i}"})).status_code == 202
    async with client(app, ip="192.0.2.4") as c:
        refused = await c.post("/api/reports", json={"company": "Company 4"})
    assert refused.status_code == 429
    assert "daily budget" in refused.json()["detail"]


# ------------------------------------------------------------------ SSE
def parse_sse(text: str) -> list[dict[str, str]]:
    events = []
    for block in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line and not line.startswith(":"))
        if "event" in fields:
            events.append(fields)
    return events


async def test_events_stream_replays_and_ends_on_done(app: FastAPI, store: Store) -> None:
    job_id, _ = await store.claim_job("NVIDIA", "nvidia")
    await store.add_event(job_id, "progress", {"step": "plan", "status": "started", "message": "Identifying"})
    await store.add_event(job_id, "progress", {"step": "plan", "status": "completed", "message": "NVIDIA"})
    await store.finish_job(job_id, "done", {"slug": "nvidia"}, slug="nvidia")

    async with client(app) as c:
        response = await c.get(f"/api/jobs/{job_id}/events")
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    assert [e["event"] for e in events] == ["progress", "progress", "done"]
    assert json.loads(events[-1]["data"]) == {"slug": "nvidia"}

    # A reconnect with Last-Event-ID resumes after that event.
    async with client(app) as c:
        resumed = await c.get(f"/api/jobs/{job_id}/events", headers={"Last-Event-ID": events[0]["id"]})
    assert [e["event"] for e in parse_sse(resumed.text)] == ["progress", "done"]


async def test_events_for_unknown_job_is_404(app: FastAPI) -> None:
    async with client(app) as c:
        assert (await c.get("/api/jobs/nope/events")).status_code == 404
        assert (await c.get("/api/jobs/nope")).status_code == 404


async def test_job_status_hides_internal_fields(app: FastAPI, store: Store) -> None:
    job_id, _ = await store.claim_job("NVIDIA", "nvidia")
    async with client(app) as c:
        body = (await c.get(f"/api/jobs/{job_id}")).json()
    assert body["status"] == "queued" and body["company"] == "NVIDIA"
    assert "input_slug" not in body


# ---------------------------------------------------------------- access code
@pytest.fixture
async def locked_app(store: Store, queue: FakeQueue) -> AsyncIterator[FastAPI]:
    store.settings = make_settings(access_code="open-sesame", access_attempts_per_15_min=3)
    application = create_app(settings=store.settings, store=store, queue=queue)
    async with application.router.lifespan_context(application):
        yield application


async def test_open_app_needs_no_code(app: FastAPI) -> None:
    async with client(app) as c:
        assert (await c.get("/api/access")).json() == {"required": False, "granted": True}
        assert (await c.get("/api/reports")).status_code == 200


async def test_locked_app_refuses_everything_but_health_meta_and_access(locked_app: FastAPI) -> None:
    async with client(locked_app) as c:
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
            assert response.json() == {"detail": "Enter the access code to continue."}
        assert (await c.get("/api/meta")).status_code == 200
        assert (await c.get("/api/health")).status_code == 503  # open, just no worker in tests
        assert (await c.get("/api/access")).json() == {"required": True, "granted": False}


async def test_right_code_unlocks_with_an_httponly_cookie(locked_app: FastAPI, queue: FakeQueue) -> None:
    async with client(locked_app) as c:
        response = await c.post("/api/access", json={"code": "  open-sesame "})
        assert response.status_code == 204
        cookie = response.headers["set-cookie"].lower()
        for attribute in ("httponly", "secure", "samesite=lax", "max-age=2592000", "path=/"):
            assert attribute in cookie
        assert "open-sesame" not in cookie  # the cookie proves the code without containing it

        assert (await c.get("/api/access")).json() == {"required": True, "granted": True}
        assert (await c.get("/api/reports")).status_code == 200
        assert (await c.post("/api/reports", json={"company": "NVIDIA"})).status_code == 202
        assert len(queue.jobs) == 1


async def test_wrong_or_forged_codes_are_refused(locked_app: FastAPI) -> None:
    async with client(locked_app) as c:
        response = await c.post("/api/access", json={"code": "Open-Sesame?"})
        assert response.status_code == 401
        assert response.json() == {"detail": "That code isn't right."}
        assert "set-cookie" not in response.headers

        c.cookies.set("compete_access", "forged", domain="test")
        assert (await c.get("/api/reports")).status_code == 401


async def test_changing_the_code_invalidates_old_cookies(locked_app: FastAPI, store: Store) -> None:
    async with client(locked_app) as c:
        await c.post("/api/access", json={"code": "open-sesame"})
        assert (await c.get("/api/reports")).status_code == 200
        locked_app.state.settings = make_settings(access_code="somethingelse")
        assert (await c.get("/api/reports")).status_code == 401


async def test_too_many_wrong_codes_cool_down_per_client(locked_app: FastAPI) -> None:
    async with client(locked_app) as c:
        for _ in range(3):
            assert (await c.post("/api/access", json={"code": "guess"})).status_code == 401
        refused = await c.post("/api/access", json={"code": "open-sesame"})
        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "900"
    async with client(locked_app, ip="198.51.100.9") as other:
        assert (await other.post("/api/access", json={"code": "open-sesame"})).status_code == 204


def test_blank_access_code_means_open() -> None:
    assert make_settings(access_code="").access_code is None
    assert make_settings(access_code="   ").access_code is None
