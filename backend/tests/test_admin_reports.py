"""Admin → All reports (app/admin_reports.py): every archived version, with who created it."""

from pathlib import Path
from typing import Any

import fakeredis
from fastapi import FastAPI

from app.access import KEY, AccessStore
from app.account_delete import delete_account_data
from app.admin_reports import OWNERS
from app.archive import ArchiveReader, ReportArchive
from app.store import Store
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
