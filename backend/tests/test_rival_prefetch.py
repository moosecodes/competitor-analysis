"""Rivals' reports made ahead in the background (app/rival_prefetch.py)."""

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI

from app.briefing import PRIVATE
from app.pipeline.state import GapReview, ResearchPlan
from app.rival_prefetch import RIVALS_QUEUE
from app.schemas import ReportDraft
from app.store import Store
from app.worker import generate_report
from tests.fakes import FakeLLM, fake_services, sample_draft, sample_report, sufficient, valid_plan
from tests.test_billing import access_of, app, person, stripe_api  # noqa: F401 (fixtures)
from tests.test_rival_reports import pro


class Arq:
    """arq's pool, as the worker has it: records each job and the queue it went on."""

    def __init__(self) -> None:
        self.jobs: list[tuple[Any, ...]] = []

    async def enqueue_job(self, name: str, *args: Any, _queue_name: str = "arq:queue", **kwargs: Any) -> None:
        self.jobs.append((_queue_name, name, *args))

    def on(self, queue: str) -> list[tuple[Any, ...]]:
        return [j[1:] for j in self.jobs if j[0] == queue]


def plan() -> ResearchPlan:
    return valid_plan().model_copy(update={"competitor_websites": ["amd.com", "intel.com"]})


async def run(app: FastAPI, job_id: str, website: str = "nvidia.com") -> Arq:  # noqa: F811
    """The worker runs the job, with the rivals worker up."""
    store: Store = app.state.store
    await store.redis.set(f"{RIVALS_QUEUE}:health-check", "ok")
    arq = Arq()
    llm = FakeLLM({ResearchPlan: [plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1, 2])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm), "queue": arq}
    await generate_report(ctx, job_id, website, website.split(".")[0], website)
    return arq


async def test_a_paid_accounts_report_has_its_rivals_reports_made_ahead(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    await pro(app)
    # Intel has a recent report of its own: only AMD's is made
    await store.save_report(sample_report("Intel"))
    async with person(app) as jane:
        job_id = (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["job_id"]
    arq = await run(app, job_id)

    queued = arq.on(RIVALS_QUEUE)
    assert [(name, company, slug, website) for name, _, company, slug, website, *_ in queued] == [
        ("generate_report", "amd.com", "amd-com", "amd.com")
    ]
    rival_job = await store.get_job(queued[0][1]) or {}
    assert rival_job.get("prefetch") == "1" and rival_job.get("rival_of") == "nvidia"
    assert "owner" not in rival_job  # nobody's yet, and nobody paid for it

    async with person(app) as jane:
        listing = (await jane.get("/api/reports/nvidia/rivals")).json()
        assert [(r["name"], r["preparing"]) for r in listing["rivals"]] == [("AMD", True), ("Intel", False)]
        # Asking for it joins the run: free for whoever made the report
        joined = await jane.post("/api/reports", json={"website": "amd.com", "rival_of": "nvidia"})
        assert joined.json()["job_id"] == queued[0][1]
        assert (await jane.get("/api/account")).json()["usage"]["used"] == 100  # only NVIDIA's

    # Someone else joining it pays as for any report, and gets it back if the run fails
    await pro(app, "google:sam")
    async with person(app, "sam", ip="192.0.2.20") as sam:
        assert (await sam.post("/api/reports", json={"website": "amd.com"})).json()["job_id"] == queued[0][1]
        assert (await sam.get("/api/account")).json()["usage"]["used"] == 100

    # The rival's run makes none ahead itself (it starts from NVIDIA's run's research: test_evidence.py)
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1, 2])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm), "queue": Arq()}
    await generate_report(ctx, queued[0][1], "amd.com", "amd-com", "amd.com")
    assert ctx["queue"].on(RIVALS_QUEUE) == []
    assert await store.resolve("amd-com") is not None  # done, from the fake writer


async def test_a_free_accounts_report_doesnt(app: FastAPI) -> None:  # noqa: F811
    async with person(app) as jane:
        job_id = (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["job_id"]
    assert (await run(app, job_id)).on(RIVALS_QUEUE) == []


async def test_nothing_is_made_ahead_without_the_rivals_worker(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    await pro(app)
    async with person(app) as jane:
        job_id = (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["job_id"]
    await store.redis.delete(f"{RIVALS_QUEUE}:health-check")
    arq = Arq()
    llm = FakeLLM({ResearchPlan: [plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1, 2])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm), "queue": arq}
    await generate_report(ctx, job_id, "nvidia.com", "nvidia", "nvidia.com")
    assert arq.on(RIVALS_QUEUE) == []


async def test_an_old_rival_report_is_made_again(app: FastAPI) -> None:  # noqa: F811
    store: Store = app.state.store
    await pro(app)
    for name in ("AMD", "Intel"):
        old = sample_report(name)
        old.generated_at = datetime.now(UTC) - timedelta(days=8)
        await store.save_report(old)
    async with person(app) as jane:
        job_id = (await jane.post("/api/reports", json={"website": "nvidia.com"})).json()["job_id"]
    queued = (await run(app, job_id)).on(RIVALS_QUEUE)
    assert [j[3] for j in queued] == ["amd-com", "intel-com"]

    # Nobody asked for AMD's: it stays off the front page, as Jane's (Pro) NVIDIA report does
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1, 2])]})
    ctx = {"store": store, "settings": store.settings, "services": fake_services(llm), "queue": Arq()}
    slug = await generate_report(ctx, queued[0][1], "amd.com", "amd-com", "amd.com")
    assert await store.redis.sismember(PRIVATE, "nvidia")
    assert slug and await store.redis.sismember(PRIVATE, slug)
