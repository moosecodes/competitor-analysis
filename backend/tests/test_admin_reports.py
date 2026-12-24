"""Admin → All reports (app/admin_reports.py): every archived version, with who created it."""

from pathlib import Path
from typing import Any

import fakeredis
from fastapi import FastAPI

from app.access import KEY, AccessStore
from app.account_delete import delete_account_data
from app.admin_reports import IPS, OWNERS
from app.archive import ArchiveReader, ReportArchive
from app.store import PREFIX, Store
from app.worker import generate_report
from tests.fakes import make_settings
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_admin_tasks import app  # noqa: F401  (the fixture: one archived NVIDIA report, version 1)
from tests.test_report_email import FakeQueue, run_ctx


async def listing(app: FastAPI, **params: str) -> dict[str, Any]:  # noqa: F811
    async with client(app) as admin:
        await as_admin(app, admin)
        got = await admin.get("/api/admin/reports", params=params)
        assert got.status_code == 200, got.text
        return got.json()  # type: ignore[no-any-return]


async def test_only_the_admin_sees_every_report(app: FastAPI) -> None:  # noqa: F811
    async with client(app) as stranger:
        assert (await stranger.get("/api/admin/reports")).status_code == 401
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/admin/reports")).status_code == 403


async def test_each_version_says_who_created_it(app: FastAPI) -> None:  # noqa: F811
    page = await listing(app)
    assert (page["total"], page["archived"]) == (1, 1)
    row = page["reports"][0]
    assert (row["id"], row["slug"], row["company"]) == (1, "nvidia", "NVIDIA")
    assert row["created_by"] is None  # nobody's run (made before accounts, or by a deleted account)
    assert (row["checked"], row["backed"]) == (10, 8) and row["rivals"]

    # Jane's run: matched by slug and generation time from what she generated (older runs) ...
    async with client(app) as jane:
        await as_jane(app, jane)  # an account with a name and email
    access: AccessStore = app.state.access
    archived = ArchiveReader(app.state.settings.archive_path).report(1)
    assert archived is not None
    await access.add_report("google:1001", "nvidia", archived.generated_at)
    from pathlib import Path as _Path

    from app.admin_reports import backfill_owners

    # matched once, when the worker starts (app/worker.py build_indexes), not on every page view
    assert await backfill_owners(access.redis, _Path(app.state.settings.archive_path)) == 1
    row = (await listing(app))["reports"][0]
    assert row["created_by"] == {
        "key": "google:1001",
        "kind": "google",
        "name": "Jane Doe",
        "email": "jane@acme.example",
    }

    # ... and the filters: by who created it, and by company
    page = await listing(app, account="google:1001")
    assert page["total"] == 1 and page["creators"][0][0]["key"] == "google:1001" and page["creators"][0][1] == 1
    assert (await listing(app, account="email:nobody"))["total"] == 0
    assert (await listing(app, q="nvid"))["total"] == 1 and (await listing(app, q="stripe"))["total"] == 0

    # Deleting the account forgets who it was.
    await access.redis.hset(OWNERS, "1", "google:1001")
    await delete_account_data(access, "google:1001")
    assert await access.redis.hget(OWNERS, "1") is None
    assert (await listing(app))["reports"][0]["created_by"] is None


async def test_the_worker_records_who_made_each_version(tmp_path: Path) -> None:
    path = tmp_path / "reports.sqlite3"
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS, archive_path=str(path)))
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="email:e1")
    ctx = {**run_ctx(store, FakeQueue()), "archive": ReportArchive(path)}
    assert await generate_report(ctx, job_id, "Nvidia Corp", "nvidia-corp") == "nvidia"
    assert await store.redis.hget(OWNERS, "1") == "email:e1"
    assert await store.redis.exists(f"{KEY}account:email:e1:reports")


async def test_each_version_says_where_it_was_asked_for_from(tmp_path: Path) -> None:
    """The IP address the run was asked for from, kept with the version it made."""
    path = tmp_path / "reports.sqlite3"
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS, archive_path=str(path)))
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="email:e1")
    await store.note_job(job_id, ip="203.0.113.7")
    ctx = {**run_ctx(store, FakeQueue()), "archive": ReportArchive(path)}
    assert await generate_report(ctx, job_id, "Nvidia Corp", "nvidia-corp") == "nvidia"
    assert await store.redis.hget(IPS, "1") == "203.0.113.7"
    assert (await store.get_job(job_id) or {})["status"] == "done"  # noting the IP didn't change the status


async def test_a_report_request_notes_where_it_came_from(app: FastAPI) -> None:  # noqa: F811
    async with client(app) as admin:
        await as_admin(app, admin)
        started = await admin.post("/api/reports", json={"company": "Stripe", "website": "stripe.com"})
        assert started.status_code == 202, started.text
    job = await app.state.store.get_job(started.json()["job_id"])
    assert job and job["ip"] == "203.0.113.7"  # the test client's address (tests/test_access.py)


async def test_the_list_and_a_versions_own_row_show_its_creator_and_ip(app: FastAPI) -> None:  # noqa: F811
    redis = app.state.store.redis
    await redis.hset(IPS, "1", "198.51.100.4")
    assert (await listing(app))["reports"][0]["created_ip"] == "198.51.100.4"
    async with client(app) as admin:
        await as_admin(app, admin)
        row = (await admin.get("/api/admin/reports/1")).json()
        assert (row["id"], row["company"], row["created_ip"]) == (1, "NVIDIA", "198.51.100.4")
        assert (await admin.get("/api/admin/reports/99")).status_code == 404
    # Deleting the account that made it forgets where it came from too.
    await redis.hset(OWNERS, "1", "google:1001")
    await delete_account_data(app.state.access, "google:1001")
    assert await redis.hget(IPS, "1") is None


async def test_deleting_a_version_removes_it_from_the_archive_and_the_site(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    report = ArchiveReader(app.state.settings.archive_path).report(1)
    assert report is not None
    await store.save_report(report, featured=True)  # the version the site serves, as a public sample
    stamp = int(report.generated_at.timestamp())
    await store.redis.set(f"{PREFIX}pdf:v1:l6:nvidia:{stamp}:c1", "pdf")
    await store.redis.set(f"{PREFIX}battlecard:nvidia:{stamp}:AMD", "card")
    await store.redis.set(f"{PREFIX}battlecard:nvidia-labs:{stamp}:AMD", "another report's")
    await store.redis.zadd(f"{KEY}account:google:1001:versions", {"1": stamp})
    await store.redis.hset(OWNERS, "1", "google:1001")
    await store.redis.hset(IPS, "1", "198.51.100.4")

    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.delete("/api/admin/reports/1")).status_code == 403  # the admin only
    async with client(app) as admin:
        await as_admin(app, admin)
        gone = await admin.delete("/api/admin/reports/1")
        assert gone.status_code == 200, gone.text
        assert gone.json() == {"id": 1, "slug": "nvidia", "was_live": True}
        assert (await admin.delete("/api/admin/reports/1")).status_code == 404  # already gone

    assert ArchiveReader(app.state.settings.archive_path).report(1) is None
    assert await ReportArchive(app.state.settings.archive_path).passages(1) == []
    assert await store.get_report("nvidia") is None and not await store.is_featured("nvidia")
    assert not await store.redis.exists(
        f"{PREFIX}pdf:v1:l6:nvidia:{stamp}:c1", f"{PREFIX}battlecard:nvidia:{stamp}:AMD"
    )
    assert await store.redis.exists(f"{PREFIX}battlecard:nvidia-labs:{stamp}:AMD")  # a different report's stays
    assert await store.redis.zscore(f"{KEY}account:google:1001:versions", "1") is None
    assert await store.redis.hget(OWNERS, "1") is None and await store.redis.hget(IPS, "1") is None
    assert (await listing(app))["archived"] == 0


async def test_deleting_an_older_version_leaves_the_site_alone(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    report = ArchiveReader(app.state.settings.archive_path).report(1)
    assert report is not None
    newer = report.model_copy(update={"generated_at": report.generated_at.replace(year=report.generated_at.year + 1)})
    await store.save_report(newer)  # the site serves a newer version than the one deleted
    async with client(app) as admin:
        await as_admin(app, admin)
        gone = (await admin.delete("/api/admin/reports/1")).json()
    assert gone["was_live"] is False
    assert await store.get_report("nvidia") is not None
