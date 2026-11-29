"""The permanent report archive (app/archive.py) and how the worker feeds it."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fakeredis
import pytest

from app.archive import ArchiveReader, ReportArchive, backup, summary
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ReportDraft
from app.store import Store
from app.worker import catch_up_archive, generate_report
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan


def rows(path: Path, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    with sqlite3.connect(path) as db:
        return db.execute(sql, args).fetchall()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "archive" / "reports.sqlite3"


@pytest.fixture
def store() -> Store:
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())


async def test_keeps_every_version_in_order(path: Path) -> None:
    archive = ReportArchive(path)
    older = sample_report("NVIDIA", generated_at=datetime(2026, 11, 1, 9, tzinfo=UTC))
    newer = sample_report("NVIDIA", generated_at=datetime(2026, 11, 28, 9, tzinfo=UTC), model="gpt-7")
    assert await archive.add(newer) is True
    assert await archive.add(older) is True
    assert await archive.add(newer) is False  # the same version again: kept once

    history = archive.history("NVIDIA")
    assert [r.generated_at for r in history] == [older.generated_at, newer.generated_at]
    assert history[1] == newer  # the full report, exactly
    assert archive.count() == 2
    assert rows(path, "SELECT model, rivals, sources FROM reports ORDER BY generated_at") == [
        ("gpt-6-luna", len(older.companies) - 1, len(older.sources)),
        ("gpt-7", len(newer.companies) - 1, len(newer.sources)),
    ]


async def test_scores_are_queryable_for_trends(path: Path) -> None:
    archive = ReportArchive(path)
    report = sample_report("NVIDIA")
    await archive.add(report)
    target = next(c for c in report.companies if c.is_target)
    stored = rows(
        path,
        "SELECT dimension, score FROM scores JOIN reports ON reports.id = report_id "
        "WHERE scores.company = ? AND is_target = 1 ORDER BY dimension",
        target.name,
    )
    assert stored == sorted((s.dimension, s.score) for s in target.scores)
    assert rows(path, "SELECT count(*) FROM scores")[0][0] == sum(len(c.scores) for c in report.companies)


async def test_the_worker_archives_each_finished_run_with_its_rename(store: Store, path: Path) -> None:
    # An earlier report was saved as "nvidia-corporation"; the new run names it "NVIDIA".
    await store.save_report(sample_report("NVIDIA Corporation"), input_slug="nvidia")
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm), "archive": ReportArchive(path)}
    job_id, _ = await store.claim_job("nvidia", "nvidia", owner="google:1001")
    assert await generate_report(ctx, job_id, "nvidia", "nvidia") == "nvidia"

    assert rows(path, "SELECT slug, company, requested_as, replaces_slug FROM reports") == [
        ("nvidia", "NVIDIA", "nvidia", "nvidia-corporation")
    ]
    # Nothing about who asked is kept.
    (report_json,) = rows(path, "SELECT report_json FROM reports")[0]
    assert "google:1001" not in report_json
    columns = {r[1] for r in rows(path, "PRAGMA table_info(reports)")}
    assert not columns & {"owner", "account", "email", "ip"}


async def test_an_archive_failure_never_touches_the_report(store: Store, tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("a file where the archive's folder should be")
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    ctx = {
        "store": store,
        "settings": store.settings,
        "services": fake_services(llm),
        "archive": ReportArchive(blocker / "reports.sqlite3"),
    }
    job_id, _ = await store.claim_job("Nvidia", "nvidia")
    assert await generate_report(ctx, job_id, "Nvidia", "nvidia") == "nvidia"
    assert (await store.get_job(job_id) or {})["status"] == "done"
    assert await store.get_report("nvidia") is not None


async def test_no_archive_configured_means_none_kept(store: Store) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm)}
    job_id, _ = await store.claim_job("Nvidia", "nvidia")
    assert await generate_report(ctx, job_id, "Nvidia", "nvidia") == "nvidia"


async def test_on_start_the_archive_catches_up_with_the_cache(store: Store, path: Path) -> None:
    await store.save_report(sample_report("NVIDIA"), featured=True)
    await store.save_report(sample_report("Stripe"))
    ctx: dict[str, Any] = {"store": store, "archive": ReportArchive(path)}
    await catch_up_archive(ctx)
    await catch_up_archive(ctx)  # a restart: nothing twice
    assert sorted(r[0] for r in rows(path, "SELECT slug FROM reports")) == ["nvidia", "stripe"]


async def test_summary_and_a_consistent_backup(path: Path, tmp_path: Path) -> None:
    archive = ReportArchive(path)
    await archive.add(sample_report("NVIDIA", generated_at=datetime(2026, 11, 1, tzinfo=UTC)))
    await archive.add(sample_report("NVIDIA"))
    await archive.add(sample_report("Stripe"))
    text = summary(path)
    assert text.startswith("3 archived reports, 2 companies")
    assert "2  NVIDIA" in text

    copy = tmp_path / "copy.sqlite3"
    backup(path, copy)
    assert ReportArchive(copy).count() == 3


# ------------------------------------------------------------------ reading it back (admin history)


def at(day: int) -> datetime:
    return datetime(2026, 11, day, 9, tzinfo=UTC)


def scored(company: str, day: int, score: int) -> Any:
    report = sample_report(company, generated_at=at(day))
    for c in report.companies:
        if c.is_target:
            for s in c.scores:
                s.score = score
    return report


async def test_companies_group_renamed_reports_together(path: Path) -> None:
    archive = ReportArchive(path)
    await archive.add(scored("Spotify Technology S.A.", 1, 5), requested_as="spotify")
    # Regenerated under a new name: linked to the old slug.
    renamed = scored("Spotify Technology S.A. (Spotify)", 5, 7)
    await archive.add(renamed, requested_as="spotify", replaces_slug="spotify-technology-s-a")
    await archive.add(scored("NVIDIA", 3, 9))

    companies = ArchiveReader(path).companies()
    assert [(c["company"], c["versions"], c["key"]) for c in companies] == [
        ("Spotify Technology S.A. (Spotify)", 2, "spotify-technology-s-a-spotify"),  # newest first
        ("NVIDIA", 1, "nvidia"),
    ]
    assert companies[0]["latest_average"] == 7.0


async def test_a_companys_history_is_in_order_with_its_scores(path: Path) -> None:
    archive = ReportArchive(path)
    await archive.add(scored("NVIDIA", 20, 8))
    await archive.add(scored("NVIDIA", 2, 6))  # archived later, but older
    await archive.add(scored("NVIDIA", 11, 7))
    reader = ArchiveReader(path)
    history = reader.history("nvidia")
    assert history is not None
    versions = history["versions"]
    assert isinstance(versions, list)
    assert [v["generated_at"][:10] for v in versions] == ["2026-11-02", "2026-11-11", "2026-11-20"]
    assert [v["average"] for v in versions] == [6.0, 7.0, 8.0]
    assert set(versions[0]["scores"].values()) == {6}
    assert versions[0]["rivals"] and all("name" in r for r in versions[0]["rivals"])
    assert reader.report(versions[1]["id"]) == scored("NVIDIA", 11, 7)


async def test_a_company_can_be_found_by_any_of_its_slugs(path: Path) -> None:
    archive = ReportArchive(path)
    await archive.add(scored("Spotify Technology S.A.", 1, 5))
    await archive.add(scored("Spotify", 5, 7), replaces_slug="spotify-technology-s-a")
    reader = ArchiveReader(path)
    for key in ("spotify", "spotify-technology-s-a"):
        history = reader.history(key)
        assert history is not None and len(history["versions"]) == 2  # type: ignore[arg-type]
    assert reader.history("nobody") is None
    assert reader.report(999) is None


# ------------------------------------------------------------------ the admin API


@pytest.fixture
async def admin_app(path: Path) -> Any:
    from app.api import create_app
    from tests.test_access import ADMIN, SHARED
    from tests.test_api import FakeQueue

    settings = make_settings(access_code=SHARED, admin_code=ADMIN, archive_path=str(path))
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


async def test_the_admin_can_browse_the_history(admin_app: Any, path: Path) -> None:
    from tests.test_access import ADMIN, client, login

    archive = ReportArchive(path)
    await archive.add(scored("NVIDIA", 2, 6))
    await archive.add(scored("NVIDIA", 9, 8))
    async with client(admin_app) as admin:
        await login(admin, ADMIN)
        companies = (await admin.get("/api/admin/archive/companies")).json()
        assert [(c["company"], c["versions"]) for c in companies] == [("NVIDIA", 2)]
        history = (await admin.get("/api/admin/archive/companies/nvidia")).json()
        assert [v["average"] for v in history["versions"]] == [6.0, 8.0]
        first = history["versions"][0]["id"]
        report = await admin.get(f"/api/admin/archive/reports/{first}")
        assert report.status_code == 200 and report.json()["generated_at"].startswith("2026-11-02")
        pdf = await admin.get(f"/api/admin/archive/reports/{first}/pdf")
        assert pdf.headers["content-type"] == "application/pdf" and pdf.content.startswith(b"%PDF-")
        assert pdf.headers["content-disposition"] == 'attachment; filename="nvidia-competitor-analysis-2026-11-02.pdf"'
        assert (await admin.get("/api/admin/archive/companies/nobody")).status_code == 404
        assert (await admin.get("/api/admin/archive/reports/999")).status_code == 404


async def test_only_the_admin_sees_the_history(admin_app: Any, path: Path) -> None:
    from tests.test_access import SHARED, client, login

    await ReportArchive(path).add(scored("NVIDIA", 2, 6))
    async with client(admin_app) as anyone:
        assert (await anyone.get("/api/admin/archive/companies")).status_code == 401
        await login(anyone, SHARED)
        for url in (
            "/api/admin/archive/companies",
            "/api/admin/archive/companies/nvidia",
            "/api/admin/archive/reports/1",
        ):
            assert (await anyone.get(url)).status_code == 403, url


async def test_without_an_archive_the_history_says_so(tmp_path: Path) -> None:
    from app.api import create_app
    from tests.test_access import ADMIN, SHARED, client, login
    from tests.test_api import FakeQueue

    settings = make_settings(access_code=SHARED, admin_code=ADMIN)
    application = create_app(
        settings=settings, store=Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings), queue=FakeQueue()
    )
    async with application.router.lifespan_context(application), client(application) as admin:
        await login(admin, ADMIN)
        response = await admin.get("/api/admin/archive/companies")
    assert response.status_code == 404 and "isn't set up" in response.json()["detail"]
