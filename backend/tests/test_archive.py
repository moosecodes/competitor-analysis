"""The permanent report archive (app/archive.py) and how the worker feeds it."""

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fakeredis
import pytest

from app.archive import ReportArchive, backup, summary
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
