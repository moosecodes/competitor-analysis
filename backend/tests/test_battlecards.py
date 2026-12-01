"""Battlecards (app/battlecards.py): one page per rival, cited, fact-checked, Pro and up."""

from collections.abc import AsyncIterator
from pathlib import Path

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.archive import ReportArchive
from app.billing import BillingStore
from app.pipeline.state import ClaimCheck
from app.schemas import BattlecardDraft, CitedPoint, Objection
from app.store import Store
from tests.fakes import FakeLLM, fake_services, make_settings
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
