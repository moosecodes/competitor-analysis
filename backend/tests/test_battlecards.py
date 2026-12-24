"""Battlecards (app/battlecards.py): one page per rival, cited, fact-checked, Pro and up."""

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.archive import ReportArchive
from app.billing import BillingStore
from app.pipeline.state import ClaimCheck, GapReview, ResearchPlan
from app.report_pdf import report_html
from app.schemas import BattlecardDraft, CitedPoint, Objection, ReportDraft
from app.store import Store
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sufficient, valid_plan
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_api import FakeQueue
from tests.test_ask import PASSAGES, checker
from tests.test_free_tier import JANE, full_report


def card() -> BattlecardDraft:
    return BattlecardDraft(
        summary="NVIDIA wins on software; AMD on price.",
        why_we_win=[CitedPoint(text="CUDA lock-in", source_ids=[1]), CitedPoint(text="Made up", source_ids=[1])],
        why_they_win=[CitedPoint(text="Cheaper MI300", source_ids=[2]), CitedPoint(text="No source", source_ids=[])],
        pricing=[CitedPoint(text="MI300 undercuts H100", source_ids=[2, 999])],
        objections=[Objection(objection="AMD is cheaper", response="Total cost favours CUDA", source_ids=[1])],
        landmines=[CitedPoint(text="Ask how their models run on ROCm", source_ids=[2])],
        recent_moves=[],
    )


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    path = tmp_path / "reports.sqlite3"
    settings = make_settings(**ACCOUNTS, archive_path=str(path), fact_check=True)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    llm = FakeLLM({BattlecardDraft: lambda _: card(), ClaimCheck: checker({"Made up"})})
    application = create_app(settings=settings, store=store, queue=FakeQueue(), services=fake_services(llm))
    application.state.test_llm = llm
    async with application.router.lifespan_context(application):
        report = full_report()  # NVIDIA and AMD, Intel, Qualcomm, Broadcom
        report._passages = list(PASSAGES)
        await store.save_report(report)
        await ReportArchive(path).add(report)
        await application.state.access.grant(JANE, "nvidia")
        yield application


async def test_a_pro_account_gets_a_cited_fact_checked_card_made_once(app: FastAPI) -> None:
    await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
    async with client(app) as jane:
        await as_jane(app, jane)
        got = await jane.get("/api/reports/nvidia/battlecards/amd")
        assert got.status_code == 200
        body = got.json()
        assert (body["company"], body["rival"]) == ("NVIDIA", "AMD")
        assert [p["text"] for p in body["why_we_win"]] == ["CUDA lock-in"]  # "Made up" failed the check
        assert [p["text"] for p in body["why_they_win"]] == ["Cheaper MI300"]  # "No source" cited nothing
        assert body["pricing"][0]["source_ids"] == [2]  # the citation to nothing is gone
        assert body["removed"] == 1 and body["checked"] >= 4
        assert sorted(s["id"] for s in body["sources"]) == [1, 2]
        again = await jane.get("/api/reports/nvidia/battlecards/amd")
        assert again.json() == body
        llm: FakeLLM = app.state.test_llm
        assert llm.count(BattlecardDraft) == 1  # kept, not made again
        pdf = await jane.get("/api/reports/nvidia/battlecards/amd/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        assert "nvidia-vs-amd-battlecard.pdf" in pdf.headers["content-disposition"]


async def test_who_gets_one(app: FastAPI) -> None:
    async with client(app) as jane:
        await as_jane(app, jane)  # Starter
        refused = await jane.get("/api/reports/nvidia/battlecards/amd")
        assert refused.status_code == 403 and "Pro" in refused.json()["detail"]
    async with client(app) as admin:
        await as_admin(app, admin)
        assert (await admin.get("/api/reports/nvidia/battlecards/amd")).status_code == 200
        assert (await admin.get("/api/reports/nvidia/battlecards/globex")).status_code == 404  # not a rival here
        assert (await admin.get("/api/reports/nothing/battlecards/amd")).status_code == 404


# ------------------------------------------------------------------ made ahead, and in the PDF


def _run_ctx(store: Store, llm: FakeLLM, queue: Any) -> dict[str, Any]:
    return {"store": store, "settings": store.settings, "services": fake_services(llm), "queue": queue}


def _run_llm() -> FakeLLM:
    return FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([1])],
            BattlecardDraft: lambda _: card(),
        }
    )


async def test_a_pro_run_makes_every_card_before_the_email_and_its_pdf_has_them() -> None:
    from app.access import AccessStore
    from app.battlecards import cached_cards
    from app.report_files import pdf_key, report_pdf_bytes
    from app.worker import generate_report
    from tests.test_report_email import EMAIL_SETTINGS
    from tests.test_report_email import FakeQueue as Jobs

    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**EMAIL_SETTINGS))
    billing = BillingStore(AccessStore(store.redis, store.settings))
    await billing.set_plan("google:1001", plan="pro", source="admin", status="active")
    llm, queue = _run_llm(), Jobs()
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1001")
    assert await generate_report(_run_ctx(store, llm, queue), job_id, "Nvidia Corp", "nvidia-corp") == "nvidia"

    report = await store.get_report("nvidia")
    assert report is not None
    cards = await cached_cards(store, report)
    assert [c.rival for c in cards] == ["AMD", "Intel"]  # every rival, in the report's order
    assert queue.jobs == [("email_report", "nvidia", ["google:1001"])]  # queued once they were made
    assert llm.count(BattlecardDraft) == 2

    pdf = await report_pdf_bytes(store, report)
    assert pdf.startswith(b"%PDF") and await store.redis.exists(pdf_key(report, 2))
    html = report_html(report, None, cards)
    assert "<h2>Battlecards</h2>" in html and "NVIDIA vs AMD" in html and "NVIDIA vs Intel" in html
    assert html.index("NVIDIA vs AMD") < html.index("<h2>Sources</h2>")  # after the conclusion, before sources
    assert 'href="#src-1"' in html  # citations point at the report's own sources


async def test_a_starter_run_makes_no_cards_and_the_free_pdf_offers_them() -> None:
    from app.free_tier import limit_report
    from app.worker import generate_report
    from tests.test_report_email import EMAIL_SETTINGS
    from tests.test_report_email import FakeQueue as Jobs

    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**EMAIL_SETTINGS))
    llm = _run_llm()
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1001")  # Starter
    await generate_report(_run_ctx(store, llm, Jobs()), job_id, "Nvidia Corp", "nvidia-corp")
    assert llm.count(BattlecardDraft) == 0
    report = await store.get_report("nvidia")
    assert report is not None
    free = report_html(limit_report(report), "https://compete.example/r/nvidia", [])
    assert "Battlecards Are a Pro Feature" in free and " vs " not in free


async def test_a_card_being_made_elsewhere_is_waited_for_not_made_twice(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.battlecards as battlecards

    store: Store = app.state.store
    report = await store.get_report("nvidia")
    assert report is not None
    key = battlecards._key(report, "amd")
    await store.redis.set(f"{key}:making", "1")  # the worker is on it
    made = await battlecards.make_card(store.settings, app.state.ai_services, report, "AMD", None)
    llm: FakeLLM = app.state.test_llm
    before = llm.count(BattlecardDraft)

    async def worker_finishes(_seconds: float) -> None:
        await store.redis.set(key, made.model_dump_json())

    monkeypatch.setattr(battlecards.asyncio, "sleep", worker_finishes)
    await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
    async with client(app) as jane:
        await as_jane(app, jane)
        got = await jane.get("/api/reports/nvidia/battlecards/amd")
    assert got.status_code == 200 and got.json()["rival"] == "AMD"
    assert llm.count(BattlecardDraft) == before  # waited for the worker's card


async def test_waiters_take_the_lock_in_turn_and_never_release_anothers(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    import app.battlecards as battlecards

    store: Store = app.state.store
    report = await store.get_report("nvidia")
    assert report is not None
    key = battlecards._key(report, "amd")
    lock = f"{key}:making"
    made = await battlecards.make_card(store.settings, app.state.ai_services, report, "AMD", None)
    making = 0
    most = 0

    async def slow_make(*_args: object) -> object:
        nonlocal making, most
        making += 1
        most = max(most, making)
        await real_sleep(0.01)
        making -= 1
        return made

    real_sleep = asyncio.sleep
    monkeypatch.setattr(battlecards.asyncio, "sleep", lambda _s: real_sleep(0))
    monkeypatch.setattr(battlecards, "make_card", slow_make)
    await store.redis.set(lock, "the worker")  # someone else is making it, then fails
    waiters = [
        asyncio.ensure_future(battlecards.card_for(store, app.state.ai_services, report, "amd", "AMD", None))
        for _ in range(5)
    ]
    await real_sleep(0)
    await store.redis.delete(lock)  # the worker failed: no card, its lock gone
    cards = await asyncio.gather(*waiters)
    assert all(c.rival == "AMD" for c in cards)
    assert most == 1  # one maker at a time, and the rest found its card

    # A maker whose lock was taken over never deletes the new owner's.
    await store.redis.delete(key)

    async def taken_over(*_args: object) -> object:
        await store.redis.set(lock, "another maker")
        return made

    monkeypatch.setattr(battlecards, "make_card", taken_over)
    await battlecards.card_for(store, app.state.ai_services, report, "amd", "AMD", None)
    assert await store.redis.get(lock) == "another maker"
