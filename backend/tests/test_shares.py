"""Public share links (app/shares.py): one report, readable by anyone with the link."""

from collections.abc import AsyncIterator
from pathlib import Path

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.archive import ReportArchive
from app.billing import BillingStore
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_access import ACCOUNTS, as_admin, as_jane, as_sam, client
from tests.test_api import FakeQueue
from tests.test_free_tier import JANE, full_report


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    path = tmp_path / "reports.sqlite3"
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS, archive_path=str(path)))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        report = full_report()  # NVIDIA and four rivals
        await store.save_report(report)
        await ReportArchive(path).add(report)
        await application.state.access.grant(JANE, "nvidia")
        yield application


async def test_anyone_with_the_link_can_read_it(app: FastAPI) -> None:
    async with client(app) as jane:
        await as_jane(app, jane)
        await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
        made = await jane.post("/api/reports/nvidia/share")
        assert made.status_code == 200
        token, url = made.json()["token"], made.json()["url"]
        assert url == f"/s/{token}" and len(token) >= 20
        assert (await jane.post("/api/reports/nvidia/share")).json()["token"] == token  # the same link again

    async with client(app, ip="198.51.100.9") as stranger:  # not signed in
        assert (await stranger.get("/api/reports/nvidia")).status_code == 404  # the report itself: no
        shared = await stranger.get(f"/api/shared/{token}")
        assert shared.status_code == 200 and shared.json()["company"] == "NVIDIA"
        assert len(shared.json()["companies"]) == 5 and shared.json()["locked"] is None  # a Pro account's: whole
        assert shared.headers["cache-control"] == "private, no-store"
        pdf = await stranger.get(f"/api/shared/{token}/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        assert (await stranger.get("/api/shared/not-a-real-token")).status_code == 404


async def test_it_outlives_the_cached_report(app: FastAPI) -> None:
    async with client(app) as jane:
        await as_jane(app, jane)
        token = (await jane.post("/api/reports/nvidia/share")).json()["token"]
    await app.state.store.redis.delete(*await app.state.store.redis.keys("*report:v*:nvidia"))  # expired
    async with client(app) as stranger:
        assert (await stranger.get(f"/api/shared/{token}")).status_code == 200  # from the archive


async def test_a_free_accounts_link_shows_the_free_copy(app: FastAPI) -> None:
    async with client(app) as jane:
        await as_jane(app, jane)  # Starter
        token = (await jane.post("/api/reports/nvidia/share")).json()["token"]
    async with client(app) as stranger:
        shared = (await stranger.get(f"/api/shared/{token}")).json()
        assert len(shared["companies"]) == 3 and shared["risks"] == [] and shared["locked"]["rivals"] == 2
    await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
    async with client(app) as stranger:  # upgraded: the whole report
        assert (await stranger.get(f"/api/shared/{token}")).json()["locked"] is None


async def test_only_people_who_can_open_it_can_share_it_and_only_they_can_stop(app: FastAPI) -> None:
    async with client(app) as sam:
        await as_sam(app, sam)  # never asked for NVIDIA
        assert (await sam.post("/api/reports/nvidia/share")).status_code == 404
    async with client(app) as stranger:
        assert (await stranger.post("/api/reports/nvidia/share")).status_code == 401

    async with client(app) as jane:
        await as_jane(app, jane)
        token = (await jane.post("/api/reports/nvidia/share")).json()["token"]
    async with client(app) as sam:
        await as_sam(app, sam)
        assert (await sam.delete(f"/api/shares/{token}")).status_code == 404  # not Sam's
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.delete(f"/api/shares/{token}")).status_code == 204
        assert (await jane.get(f"/api/shared/{token}")).status_code == 404
        fresh = (await jane.post("/api/reports/nvidia/share")).json()["token"]  # sharing again: a new link
        assert fresh != token


async def test_the_admin_can_share_and_stop_anyones(app: FastAPI) -> None:
    async with client(app) as jane:
        await as_jane(app, jane)
        token = (await jane.post("/api/reports/nvidia/share")).json()["token"]
    async with client(app) as admin:
        await as_admin(app, admin)
        mine = (await admin.post("/api/reports/nvidia/share")).json()["token"]
        assert (await admin.delete(f"/api/shares/{token}")).status_code == 204
    async with client(app) as stranger:
        assert (await stranger.get(f"/api/shared/{mine}")).json()["locked"] is None  # the admin's: whole


async def test_deleting_the_account_stops_its_links(app: FastAPI) -> None:
    async with client(app) as jane:
        await as_jane(app, jane)
        token = (await jane.post("/api/reports/nvidia/share")).json()["token"]
        gone = await jane.request("DELETE", "/api/account", json={"confirm": "delete my account"})
        assert gone.status_code == 204
    async with client(app) as stranger:
        assert (await stranger.get(f"/api/shared/{token}")).status_code == 404


async def test_a_sample_report_is_whole_whoever_shared_it(app: FastAPI) -> None:
    await app.state.store.save_report(sample_report("Stripe"), featured=True)
    async with client(app) as jane:
        await as_jane(app, jane)  # Starter, and never asked for Stripe: samples are open to all
        token = (await jane.post("/api/reports/stripe/share")).json()["token"]
    async with client(app) as stranger:
        assert (await stranger.get(f"/api/shared/{token}")).json()["locked"] is None


async def test_pinned_share_is_gone_after_version_deletion(app: FastAPI) -> None:
    archive = ReportArchive(app.state.settings.archive_path)
    version = await archive.version_id(await app.state.store.get_report("nvidia"))
    assert version is not None
    async with client(app) as jane:
        await as_jane(app, jane)
        token = (await jane.post("/api/reports/nvidia/share")).json()["token"]
        await archive.delete(version)
        assert (await jane.get(f"/api/shared/{token}")).status_code == 404
        other = sample_report("Another")
        await archive.add(other)
        assert await archive.version_id(other) != version
        assert (await jane.get(f"/api/shared/{token}")).status_code == 404


async def test_canonical_slug_honors_an_older_library_grant(app: FastAPI) -> None:
    renamed = sample_report("Nvidia Corp", website="nvidia.com")
    await app.state.store.save_report(renamed, input_slug="nvidia")
    async with client(app) as jane:
        await as_jane(app, jane)
        for slug in ("nvidia", renamed.slug):
            assert (await jane.get(f"/api/reports/{slug}")).status_code == 200
        assert (await jane.post(f"/api/reports/{renamed.slug}/share")).status_code == 200


async def test_two_first_requests_make_one_link_and_revoking_it_stops_sharing(app: FastAPI) -> None:
    import asyncio

    redis = app.state.store.redis
    async with client(app) as jane:
        await as_jane(app, jane)
        made = await asyncio.gather(*(jane.post("/api/reports/nvidia/share") for _ in range(5)))
        tokens = {m.json()["token"] for m in made}
        assert len(tokens) == 1  # one link, however many asked at once
        [token] = tokens
        records = [k async for k in redis.scan_iter(match="compete:access:share:*") if ":by:" not in k]
        assert len(records) == 1  # the losers' records were deleted
        assert (await jane.delete(f"/api/shares/{token}")).status_code == 204
        assert [k async for k in redis.scan_iter(match="compete:access:share:by:*")] == []  # the index too
        again = (await jane.post("/api/reports/nvidia/share")).json()["token"]
        assert again != token
    async with client(app, ip="198.51.100.9") as stranger:
        assert (await stranger.get(f"/api/shared/{token}")).status_code == 404  # stopped: no other copy left
        assert (await stranger.get(f"/api/shared/{again}")).status_code == 200
