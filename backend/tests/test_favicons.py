"""Company icons for the report cards (app/favicons.py): fetched once, cached, open to visitors."""

from collections.abc import AsyncIterator

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.favicons import FETCHES_PER_IP_PER_HOUR
from app.store import Store
from tests.fakes import make_settings
from tests.test_access import ACCOUNTS, client
from tests.test_api import FakeQueue

PNG = b"\x89PNG\r\n\x1a\nicon"


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    asked: list[str] = []

    async def fetcher(website: str) -> tuple[str, bytes] | None:
        asked.append(website)
        return ("image/png", PNG) if website != "noicon.com" else None

    application.state.favicon_fetcher = fetcher
    application.state.favicons_asked = asked
    async with application.router.lifespan_context(application):
        yield application


async def test_served_to_anyone_and_fetched_once(app: FastAPI) -> None:
    async with client(app) as c:  # not signed in: the sample reports' cards show icons too
        for _ in range(2):
            icon = await c.get("/api/favicon/www.NVIDIA.com")
            assert icon.status_code == 200 and icon.content == PNG
            assert icon.headers["content-type"] == "image/png" and "max-age" in icon.headers["cache-control"]
        assert (await c.get("/api/favicon/noicon.com")).status_code == 404  # the page shows initials
        assert (await c.get("/api/favicon/noicon.com")).status_code == 404
        assert (await c.get("/api/favicon/127.0.0.1")).status_code == 404  # not a website: nothing fetched
    assert app.state.favicons_asked == ["nvidia.com", "noicon.com"]


async def test_new_lookups_are_limited_per_client(app: FastAPI) -> None:
    async with client(app) as c:
        for i in range(FETCHES_PER_IP_PER_HOUR):
            assert (await c.get(f"/api/favicon/site{i}.com")).status_code == 200
        assert (await c.get("/api/favicon/onemore.com")).status_code == 429
        assert (await c.get("/api/favicon/site0.com")).status_code == 200  # cached ones still come back
