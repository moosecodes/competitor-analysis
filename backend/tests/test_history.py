"""Each account's own report history (app/history_api.py), and how versions get into it."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import fakeredis
import httpx
import pytest
from fastapi import FastAPI

from app.access import AccessStore
from app.api import create_app
from app.archive import ReportArchive
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import Report, ReportDraft
from app.store import Store
from app.worker import catch_up_archive, generate_report
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_api import FakeQueue


def at(day: int) -> datetime:
    return datetime(2026, 11, day, 9, tzinfo=UTC)


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "reports.sqlite3"


@pytest.fixture
def store(path: Path) -> Store:
    settings = make_settings(**ACCOUNTS, archive_path=str(path))
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)


@pytest.fixture
async def app(store: Store) -> AsyncIterator[FastAPI]:
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


def access_of(store: Store) -> AccessStore:
    return AccessStore(store.redis, store.settings)


@asynccontextmanager
async def as_person(app: FastAPI, store: Store, sub: str, ip: str) -> AsyncIterator[httpx.AsyncClient]:
    """A client signed in as a Google account."""
    async with client(app, ip=ip) as c:
        person = await access_of(store).save_person(sub, f"{sub}@acme.example", sub.title())
        c.cookies.set("compete_visitor", await access_of(store).identity_cookie(person))
        yield c


async def archived(path: Path, report: Report, **links: str | None) -> int:
    archive = ReportArchive(path)
    await archive.add(report, links.get("requested_as"), links.get("replaces_slug"))
    version = await archive.version_id(report)
    assert version is not None
    return version


# ------------------------------------------------------------------ getting into a history


async def test_a_finished_run_goes_into_the_history_of_whoever_asked(store: Store, path: Path) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm), "archive": ReportArchive(path)}
    job_id, _ = await store.claim_job("Nvidia", "nvidia", owner="google:jane")
    await store.add_job_viewer(job_id, "google:sam")  # asked while it ran
    await generate_report(ctx, job_id, "Nvidia", "nvidia")
    version = await ReportArchive(path).version_id(await store.get_report("nvidia"))  # type: ignore[arg-type]
    assert version is not None
    assert await access_of(store).versions_of("google:jane") == {version}
    assert await access_of(store).versions_of("google:sam") == {version}
    assert await access_of(store).versions_of("google:max") == set()


async def test_opening_a_cached_report_puts_that_version_in_your_history(
    app: FastAPI, store: Store, path: Path
) -> None:
    report = sample_report("NVIDIA")
    await store.save_report(report)
    version = await archived(path, report)
    async with as_person(app, store, "sam", "192.0.2.20") as sam:
        assert (await sam.post("/api/reports", json={"website": "nvidia.com"})).json()["status"] == "ready"
    assert await access_of(store).versions_of("google:sam") == {version}


async def test_existing_libraries_are_caught_up_on_start(store: Store, path: Path) -> None:
    report = sample_report("NVIDIA")
    await store.save_report(report)
    await access_of(store).grant("google:jane", "nvidia")  # from before histories existed
    await catch_up_archive({"store": store, "settings": store.settings, "archive": ReportArchive(path)})
    version = await ReportArchive(path).version_id(report)
    assert version is not None
    assert await access_of(store).versions_of("google:jane") == {version}


async def test_catching_up_on_start_never_copies_a_teams_reports_into_yours(store: Store, path: Path) -> None:
    from app.billing import BillingStore

    access = access_of(store)
    report = sample_report("NVIDIA")
    await store.save_report(report)
    await access.grant("google:owner", "nvidia")  # the team owner's report
    await access.grant("google:sam", "other")  # sam's own library: something else
    await store.redis.set("compete:access:account:google:sam:team", "google:owner")
    await store.redis.sadd("compete:access:team:google:owner:members", "google:sam")
    await BillingStore(access).set_plan("google:owner", plan="team", source="admin", status="active")
    assert "nvidia" in await access.library("google:sam")  # shared while on the team
    await catch_up_archive({"store": store, "settings": store.settings, "archive": ReportArchive(path)})
    raw = await store.redis.zrange("compete:access:account:google:sam:versions", 0, -1)
    assert raw == []  # nothing of the owner's in sam's own history, to keep after leaving


# ------------------------------------------------------------------ seeing only your own


async def test_you_see_only_your_own_versions(app: FastAPI, store: Store, path: Path) -> None:
    old = await archived(path, sample_report("NVIDIA", generated_at=at(2)))
    new = await archived(path, sample_report("NVIDIA", generated_at=at(20)))
    await access_of(store).add_versions("google:jane", {new: at(20).timestamp()})

    async with as_person(app, store, "jane", "192.0.2.10") as jane:
        companies = (await jane.get("/api/history/companies")).json()
        assert [(c["company"], c["versions"], c["latest_id"]) for c in companies] == [("NVIDIA", 1, new)]
        history = (await jane.get("/api/history/companies/nvidia")).json()
        assert [v["id"] for v in history["versions"]] == [new]
        assert (await jane.get(f"/api/history/reports/{new}")).status_code == 200
        assert (await jane.get(f"/api/history/reports/{new}/pdf")).content.startswith(b"%PDF-")
        # The older version was never hers: the same 404 as one that doesn't exist.
        for url in (f"/api/history/reports/{old}", f"/api/history/reports/{old}/pdf", "/api/history/reports/999"):
            response = await jane.get(url)
            assert response.status_code == 404, url
            assert response.json()["detail"] == "There's no report version here that you can open."

    async with as_person(app, store, "sam", "192.0.2.11") as sam:
        assert (await sam.get("/api/history/companies")).json() == []
        assert (await sam.get("/api/history/companies/nvidia")).status_code == 404
        assert (await sam.get(f"/api/history/reports/{new}")).status_code == 404


async def test_your_history_doesnt_reveal_later_versions_made_by_others(app: FastAPI, store: Store, path: Path) -> None:
    hers = await archived(path, sample_report("Spotify Technology S.A.", generated_at=at(1)))
    await archived(path, sample_report("Spotify", generated_at=at(9)), replaces_slug="spotify-technology-s-a")
    await access_of(store).add_versions("google:jane", {hers: at(1).timestamp()})
    async with as_person(app, store, "jane", "192.0.2.10") as jane:
        (company,) = (await jane.get("/api/history/companies")).json()
        assert (company["key"], company["company"], company["versions"]) == (
            "spotify-technology-s-a",
            "Spotify Technology S.A.",
            1,
        )
        history = (await jane.get("/api/history/companies/spotify")).json()  # even by the newer name
        assert [v["id"] for v in history["versions"]] == [hers]
        assert history["key"] == "spotify-technology-s-a"


async def test_the_admin_sees_every_version(app: FastAPI, store: Store, path: Path) -> None:
    first = await archived(path, sample_report("NVIDIA", generated_at=at(2)))
    second = await archived(path, sample_report("NVIDIA", generated_at=at(20)))
    await access_of(store).add_versions("google:1001", {first: at(2).timestamp()})
    async with client(app, ip="192.0.2.30") as jane:
        await as_jane(app, jane)
        assert [c["versions"] for c in (await jane.get("/api/history/companies")).json()] == [1]
    async with client(app, ip="192.0.2.31") as admin:
        await as_admin(app, admin)
        history = (await admin.get("/api/history/companies/nvidia")).json()
        assert [v["id"] for v in history["versions"]] == [first, second]


async def test_history_needs_an_account(app: FastAPI) -> None:
    async with client(app) as anyone:
        for url in ("/api/history/companies", "/api/history/companies/nvidia", "/api/history/reports/1"):
            assert (await anyone.get(url)).status_code == 401, url


async def test_without_an_archive_history_isnt_available() -> None:
    settings = make_settings(**ACCOUNTS)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application), client(application) as c:
        await as_jane(application, c)
        response = await c.get("/api/history/companies")
    assert response.status_code == 404 and "isn't available" in response.json()["detail"]
