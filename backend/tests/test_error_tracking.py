"""Error tracking (app/error_tracking.py): off without a DSN, nothing personal in what's sent, and
the browser tunnel forwards only our own project's envelopes."""

import json
from typing import Any

import fakeredis
import httpx
import pytest

from app.api import create_app
from app.error_tracking import before_breadcrumb, before_send, browser_config, ingest_url, init_error_tracking
from app.store import Store
from tests.fakes import make_settings
from tests.test_api import FakeQueue, client

DSN = "https://public123@o42.ingest.us.sentry.io/4711"


def test_off_without_a_dsn() -> None:
    settings = make_settings()
    assert init_error_tracking(settings, "api") is False
    assert browser_config(settings) is None


def test_browser_config_defaults_to_the_server_dsn() -> None:
    got = browser_config(make_settings(sentry_dsn=DSN, app_version="v0.1.124-abc"))
    assert got == {"dsn": DSN, "environment": "production", "release": "v0.1.124-abc", "traces_sample_rate": 0.0}
    other = "https://browser9@o42.ingest.us.sentry.io/99"
    assert browser_config(make_settings(sentry_dsn=DSN, sentry_browser_dsn=other))["dsn"] == other  # type: ignore[index]


def test_ingest_url() -> None:
    assert ingest_url(DSN) == "https://o42.ingest.us.sentry.io/api/4711/envelope/"
    assert ingest_url("not a dsn") is None


def test_events_keep_nothing_personal() -> None:
    event: Any = {
        "message": "Couldn't email jane.doe@example.com her report",
        "request": {
            "method": "GET",
            "url": "https://compete.example/api/access/account/confirm?code=SECRET",
            "headers": {"Cookie": "session=abc"},
            "data": {"password": "hunter2"},
        },
        "user": {"email": "jane.doe@example.com", "ip_address": "203.0.113.7"},
        "exception": {"values": [{"value": "no account for bob@corp.io"}]},
    }
    sent = before_send(event, {})
    assert sent is not None
    assert sent["request"] == {"method": "GET", "url": "https://compete.example/api/access/account/confirm"}
    assert "user" not in sent
    assert "example.com" not in json.dumps(sent) and "corp.io" not in json.dumps(sent)
    crumb = before_breadcrumb({"message": "signed in as a@b.co"}, {})
    assert crumb == {"message": "signed in as [email]"}


@pytest.fixture
def sentry_store() -> Store:
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(sentry_dsn=DSN))


def envelope(dsn: str) -> bytes:
    return json.dumps({"dsn": dsn, "event_id": "a" * 32}).encode() + b'\n{"type":"event"}\n{}'


async def test_tunnel_forwards_our_envelopes_only(sentry_store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    posted: list[str] = []
    real = httpx.AsyncClient

    def fake_client(**kwargs: Any) -> httpx.AsyncClient:
        def answer(request: httpx.Request) -> httpx.Response:
            posted.append(str(request.url))
            return httpx.Response(200)

        return real(transport=httpx.MockTransport(answer), **kwargs)

    application = create_app(settings=sentry_store.settings, store=sentry_store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        monkeypatch.setattr("app.error_tracking.httpx.AsyncClient", fake_client)  # the tunnel's, not the test's
        meta = (await c.get("/api/meta")).json()
        assert meta["sentry"]["dsn"] == DSN
        assert (await c.post("/api/errors", content=envelope(DSN))).status_code == 200
        assert posted == ["https://o42.ingest.us.sentry.io/api/4711/envelope/"]
        other = "https://someone@o1.ingest.sentry.io/1"
        assert (await c.post("/api/errors", content=envelope(other))).status_code == 400
        assert (await c.post("/api/errors", content=b"garbage")).status_code == 400
        assert len(posted) == 1


async def test_tunnel_is_off_without_a_dsn() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        assert (await c.post("/api/errors", content=envelope(DSN))).status_code == 404


async def test_tunnel_is_rate_limited(sentry_store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.error_tracking.PER_CLIENT_PER_HOUR", 2)
    application = create_app(settings=sentry_store.settings, store=sentry_store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        codes = [(await c.post("/api/errors", content=b"x")).status_code for _ in range(3)]
    assert codes == [400, 400, 429]


def test_the_tunnel_promises_no_more_than_the_proxy_lets_through() -> None:
    import re
    from pathlib import Path

    from app.error_tracking import ENVELOPE_LIMIT

    caddy = (Path(__file__).parents[2] / "deploy" / "Caddyfile").read_text()
    limit = re.search(r"handle /api/\*\s*\{\s*request_body\s*\{\s*max_size (\d+)KB", caddy)
    assert limit and int(limit.group(1)) * 1024 == ENVELOPE_LIMIT
