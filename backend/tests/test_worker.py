import json
from typing import Any

import fakeredis
import pytest

from app.access import AccessStore
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ReportDraft
from app.store import Store
from app.worker import generate_report
from tests.fakes import FakeLLM, FakeSearch, fake_services, make_settings, sample_draft, sufficient, valid_plan


@pytest.fixture
def store() -> Store:
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())


def worker_ctx(store: Store, llm: FakeLLM, search: FakeSearch | None = None) -> dict[str, Any]:
    return {"store": store, "settings": store.settings, "services": fake_services(llm, search)}


async def events(store: Store, job_id: str) -> list[tuple[str, dict[str, Any]]]:
    return [(e.type, json.loads(e.data)) for e in await store.read_events(job_id, "0-0", block_ms=10)]


async def test_successful_job_saves_report_and_streams_progress(store: Store) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp")

    slug = await generate_report(worker_ctx(store, llm), job_id, "Nvidia Corp", "nvidia-corp")

    assert slug == "nvidia"
    report = await store.get_report("nvidia")
    assert report is not None and report.company == "NVIDIA"
    assert await store.resolve("nvidia-corp") == "nvidia"  # what the user typed now hits the cache
    job = await store.get_job(job_id)
    assert job is not None and job["status"] == "done" and job["slug"] == "nvidia"
    assert await store.redis.get("compete:inflight:nvidia-corp") is None

    stream = await events(store, job_id)
    assert stream[0] == ("progress", {**stream[0][1], "step": "plan", "status": "started"})
    assert stream[-1] == ("done", {"slug": "nvidia"})
    assert {s for t, e in stream if t == "progress" for s in [e["step"]]} == {"plan", "research", "review", "draft"}


async def test_invalid_company_fails_with_its_reason(store: Store) -> None:
    plan = ResearchPlan(
        is_valid_company=False, reason="Not a company.", canonical_name="", sector="", competitors=[], queries=[]
    )
    job_id, _ = await store.claim_job("asdf", "asdf")
    assert await generate_report(worker_ctx(store, FakeLLM({ResearchPlan: [plan]})), job_id, "asdf", "asdf") is None

    job = await store.get_job(job_id)
    assert job is not None and job["status"] == "failed"
    assert (await events(store, job_id))[-1] == ("failed", {"message": "Not a company.", "kind": "invalid_company"})


async def test_unexpected_errors_are_explained_without_secrets(store: Store) -> None:
    class Broken(FakeLLM):
        async def structured(self, *args: Any, **kwargs: Any) -> Any:
            raise RuntimeError("bad thing with key sk-abcdefghijklmnop")

    job_id, _ = await store.claim_job("NVIDIA", "nvidia")
    assert await generate_report(worker_ctx(store, Broken({})), job_id, "NVIDIA", "nvidia") is None

    kind, data = (await events(store, job_id))[-1]
    assert kind == "failed" and data["kind"] == "internal"
    assert data["step"] == "plan"
    assert data["detail"] == "RuntimeError: bad thing with key [redacted]"
    assert "sk-abc" not in json.dumps(data)
    assert await store.redis.get("compete:inflight:nvidia") is None  # the company can be retried


async def test_a_finished_report_is_credited_to_the_account_that_asked(store: Store) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1001")

    await generate_report(worker_ctx(store, llm), job_id, "Nvidia Corp", "nvidia-corp")

    access = AccessStore(store.redis, store.settings)
    await access.save_person("1001", "jane@acme.example", "Jane Doe")
    jane = next(a for a in await access.list_accounts() if a.key == "google:1001")
    assert [r.slug for r in jane.reports] == ["nvidia"]


async def test_everyone_who_waited_on_a_job_can_open_its_report(store: Store) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1002")
    await store.add_job_viewer(job_id, "google:1001")

    await generate_report(worker_ctx(store, llm), job_id, "Nvidia Corp", "nvidia-corp")

    access = AccessStore(store.redis, store.settings)
    assert await access.can_open("google:1002", "nvidia") and await access.can_open("google:1001", "nvidia")
    assert not await access.can_open("google:2002", "nvidia")


async def test_a_finished_report_goes_to_the_slack_of_whoever_asked(tmp_path: Any) -> None:
    from tests.test_billing import FakeArq

    store = Store(
        fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(archive_path=str(tmp_path / "a.sqlite3"))
    )
    from app.archive import ReportArchive

    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1001")
    await store.add_job_viewer(job_id, "google:1002")  # asked too, but has no Slack
    hook = "https://hooks.slack.com/services/T000/B000/XXXX"
    await store.redis.hset("compete:access:account:google:1001", "slack_webhook", hook)  # type: ignore[misc]
    queue = FakeArq()
    ctx = {**worker_ctx(store, llm), "queue": queue, "archive": ReportArchive(store.settings.archive_path or "")}

    await generate_report(ctx, job_id, "Nvidia Corp", "nvidia-corp")

    slack = [job for job in queue.jobs if job[0] == "slack_report"]
    assert len(slack) == 1 and slack[0][1] == "google:1001" and isinstance(slack[0][2], int)


async def test_job_claim_and_release_are_conditional(store: Store) -> None:
    import asyncio

    results = await asyncio.gather(*(store.claim_job("Acme", "acme") for _ in range(10)))
    assert len({job for job, _ in results}) == 1 and sum(created for _, created in results) == 1
    job = results[0][0]
    assert (await store.get_job(job))["status"] == "queued"
    await store.redis.set("compete:inflight:acme", "replacement")
    await store.finish_job(job, "failed", {"message": "late"})
    assert await store.redis.get("compete:inflight:acme") == "replacement"


async def test_save_failure_ends_the_stream_and_refunds(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock

    from app.billing import TOTAL, BillingStore
    from tests.fakes import sample_report

    job, _ = await store.claim_job("NVIDIA", "nvidia", "google:owner")
    billing = BillingStore(AccessStore(store.redis, store.settings))
    await billing.charge("google:owner", job=store.job_key(job))
    monkeypatch.setattr("app.worker.run_analysis", AsyncMock(return_value=sample_report()))
    monkeypatch.setattr(store, "save_report", AsyncMock(side_effect=OSError("disk offline")))
    assert await generate_report(worker_ctx(store, FakeLLM({})), job, "NVIDIA", "nvidia") is None
    assert (await events(store, job))[-1][0] == "failed"
    assert await billing.used("google:owner", TOTAL) == 0


async def test_interrupted_delivery_is_recoverable(store: Store) -> None:
    from app.access import KEY
    from app.worker import reconcile_jobs
    from tests.fakes import sample_report

    job, _ = await store.claim_job("NVIDIA", "nvidia", "google:owner")
    await store.start_job(job)
    await store.add_job_viewer(job, "google:viewer")
    await store.note_job(job, started_at="2020-01-01T00:00:00+00:00")
    await store.save_report(sample_report(), job_id=job, pending_privacy=True)
    await store.redis.set(f"{KEY}deleted:google:owner", "1")
    await reconcile_jobs({"store": store})
    assert (await store.get_job(job))["status"] == "done"
    assert not await store.redis.exists(f"{KEY}account:google:owner:library")
    assert await store.redis.zscore(f"{KEY}account:google:viewer:library", "nvidia")
