"""Signals, stage 3: 👍/👎, the signals evals and their export, the admin's metrics, a report's
"What changed since", and Critical signals bringing watches forward (app/signals/, evals/signals.py)."""

# ruff: noqa: F811  (the `app` fixture comes from test_billing, and tests take it by name)

import json
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from app.access import KEY
from app.archive import ReportArchive
from app.signals import jobs
from app.signals.store import Event, SignalStore
from evals.signals import Expected, SignalCase, evaluate, load, run_rules
from tests.fakes import make_settings, sample_report
from tests.test_billing import access_of, app, own_reports, person, stripe_api  # noqa: F401
from tests.test_signals import nvidia_report, pro
from tests.test_signals_alerts import FakeAccess, FakeLLM, event


@pytest.fixture
def store(tmp_path: Path) -> SignalStore:
    return SignalStore(tmp_path / "signals.sqlite3")


# ------------------------------------------------------------------ the signals evals
def test_the_seed_cases_pass_the_rules() -> None:
    cases = load()
    assert len(cases) >= 10 and any(not c.expected for c in cases)  # including "nothing to raise"
    import asyncio

    totals, results = asyncio.run(evaluate(cases))
    assert totals["precision"] == 1.0 and totals["recall"] == 1.0 and totals["score_agreement"] == 1.0
    assert all(not r.problems for r in results)


def test_a_case_counts_what_was_missed_raised_wrongly_or_misscored() -> None:
    case = SignalCase(
        name="x",
        source="jobs",
        before={"total": 100, "teams": {}},
        after={"total": 150, "teams": {}},
        expected=[Expected(kind="jobs.total", min_score=5, max_score=5), Expected(kind="jobs.new_team")],
    )
    result, _ = run_rules(case)
    assert (result.raised, result.expected, result.matched, result.scored_right) == (1, 2, 1, 0)
    assert result.problems == ["jobs.total scored 4, expected 5-5", "missed jobs.new_team"]


async def test_triage_in_the_evals_is_judged_for_grounding() -> None:
    from app.signals.triage import Verdict, Verdicts
    from evals.signals import JudgeNote, JudgeNotes

    case = SignalCase(
        name="x",
        source="jobs",
        before={"total": 100, "teams": {}},
        after={"total": 150, "teams": {}},
        expected=[Expected(kind="jobs.total", min_score=3, max_score=5)],
        context="Company: Tesla",
    )

    def answer(user: str) -> Any:
        if "Note:" in user:  # the judge
            return JudgeNotes(notes=[JudgeNote(note=1, grounded=False)])
        return Verdicts(verdicts=[Verdict(signal=1, score=4, category="hiring", why="Tesla is hiring hard.")])

    totals, results = await evaluate([case], FakeLLM(answer))
    assert totals["whys"] == 1 and totals["grounding"] == 0.0
    assert results[0].problems == ["ungrounded why: 'Tesla is hiring hard.'"]


# ------------------------------------------------------------------ feedback, metrics, export
async def test_feedback_on_your_tracked_companies_signals(app: FastAPI) -> None:
    await pro(app)
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        await jane.put("/api/tracked", json={"report": "nvidia", "company": "NVIDIA"})
        store = SignalStore(app.state.settings.signals_db)
        [mine] = await store.add_signals("nvidia", [event("a", 4)])
        await store.add_company("tsmc", "TSMC", None, [])
        [theirs] = await store.add_signals("tsmc", [event("b", 4)])
        assert (await jane.put(f"/api/signals/{mine}/feedback", json={"useful": False})).status_code == 204
        assert (await jane.put(f"/api/signals/{theirs}/feedback", json={"useful": True})).status_code == 404
        assert (await jane.put("/api/signals/999/feedback", json={"useful": True})).status_code == 404
        [shown] = (await jane.get("/api/signals")).json()["signals"]
        assert shown["feedback"] is False
        await jane.put(f"/api/signals/{mine}/feedback", json={"useful": None})  # taken back
        assert (await jane.get("/api/signals")).json()["signals"][0]["feedback"] is None


async def test_the_admin_sees_signals_metrics(app: FastAPI) -> None:
    from tests.test_access import as_admin, client

    store = SignalStore(app.state.settings.signals_db)
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:jane", "tesla")
    a, b = await store.add_signals("tesla", [event("a", 5), event("b", 2, source="news")])
    await store.set_triage(a, 5, "leadership", None, "gpt-test", dropped=True)
    await store.set_feedback("google:jane", a, True)
    await store.set_feedback("google:jane", b, False)
    async with client(app) as admin:
        await as_admin(app, admin)
        m = (await admin.get("/api/admin/signals/metrics")).json()
    assert (m["tracked"], m["signals"], m["high"], m["triaged"], m["why_dropped"]) == (1, 2, 1, 1, 1)
    assert {s["source"]: (s["useful"], s["not_useful"]) for s in m["by_source"]} == {"filings": (1, 0), "news": (0, 1)}
    assert m["per_day"][-1][1:] == [2, 1] and m["evals"] == []
    async with person(app) as jane:
        assert (await jane.get("/api/admin/signals/metrics")).status_code == 403


async def test_exported_cases_carry_what_was_raised_and_the_feedback(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    await store.save_snapshot("tesla", "jobs:greenhouse:tesla", {"total": 100, "teams": {}})
    time.sleep(0.01)
    await store.save_snapshot("tesla", "jobs:greenhouse:tesla", {"total": 150, "teams": {}})
    good = Event(source="jobs", kind="jobs.total", subject="1", title="Open roles up 50%", score=4, category="hiring")
    noise = Event(source="jobs", kind="jobs.team", subject="2", title="Sales up", score=2, category="hiring")
    _, b = await store.add_signals("tesla", [good, noise])
    await store.set_feedback("google:jane", b, False)
    [pair] = await store.snapshot_pairs()
    assert pair["before"] == {"total": 100, "teams": {}} and pair["after"]["total"] == 150
    assert sorted((r["kind"], r["feedback"]) for r in pair["raised"]) == [("jobs.team", False), ("jobs.total", None)]


async def test_the_export_task_writes_draft_cases(app: FastAPI) -> None:
    from tests.test_admin_tasks import run as run_task

    store = SignalStore(app.state.settings.signals_db)
    await store.add_company("tesla", "Tesla", None, [])
    await store.save_snapshot("tesla", "jobs:x", {"total": 100, "teams": {}})
    await store.save_snapshot("tesla", "jobs:x", {"total": 150, "teams": {}})
    [noise] = await store.add_signals(
        "tesla", [Event(source="jobs", kind="jobs.total", subject="1", title="t", score=4, category="hiring")]
    )
    await store.set_feedback("google:jane", noise, False)
    done = await run_task(app, "signals_export")
    assert done["status"] == "done", done["log"]
    [name] = done["result"]["files"]
    case = json.loads((Path(app.state.settings.archive_path).parent / "eval-cases" / name).read_text())
    assert case["source"] == "jobs" and case["expected"] == []  # a 👎: not to be raised
    assert SignalCase.model_validate(case).after == {"total": 150, "teams": {}}


async def test_the_signals_evals_task_keeps_its_results(app: FastAPI) -> None:
    from tests.test_access import as_admin, client
    from tests.test_admin_tasks import run as run_task

    done = await run_task(app, "signals_evals")
    assert done["status"] == "done" and done["result"]["precision"] == 1.0
    async with client(app) as admin:
        await as_admin(app, admin)
        m = (await admin.get("/api/admin/signals/metrics")).json()
    assert m["evals"][0]["cases"] == len(load()) and m["evals"][0]["recall"] == 1.0


# ------------------------------------------------------------------ what changed since
async def test_a_regenerated_report_shows_what_changed_since_its_last_version(app: FastAPI) -> None:
    await pro(app)
    earlier = sample_report("NVIDIA", generated_at=datetime.now(UTC) - timedelta(days=10))
    await ReportArchive(app.state.settings.archive_path).add(earlier)
    store = SignalStore(app.state.settings.signals_db)
    await store.add_company("nvidia", "NVIDIA", "nvidia.com", [])
    await store.add_company("amd", "AMD", None, [])
    await store.add_signals("nvidia", [event("a", 4, "Filed an 8-K")])
    await store.add_signals("amd", [event("b", 3, "AMD hiring")])
    current = nvidia_report()  # the regenerated version: made just after those signals were found
    current.generated_at = datetime.now(UTC) + timedelta(seconds=1)
    await app.state.store.save_report(current)
    await access_of(app).grant("google:jane", "nvidia")
    async with person(app) as jane:
        got = (await jane.get("/api/reports/nvidia/changes")).json()
    assert got["since"].startswith(earlier.generated_at.date().isoformat())
    assert [s["title"] for s in got["signals"]] == ["Filed an 8-K", "AMD hiring"]  # its rivals' too, the gravest first


async def test_a_first_version_has_nothing_since(app: FastAPI) -> None:
    await pro(app)
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        assert (await jane.get("/api/reports/nvidia/changes")).json() == {"since": None, "signals": []}


# ------------------------------------------------------------------ Critical signals and watches
async def test_a_critical_signal_brings_the_trackers_watch_forward(store: SignalStore, access: FakeAccess) -> None:
    from app.watches import DUE, Watch

    now = datetime.now(UTC)
    watch = Watch(slug="tesla-inc", company="Tesla, Inc.", added_at=now, next_at=now + timedelta(days=25))
    await access.redis.hset(f"{KEY}account:google:jane:watches", "tesla-inc", watch.model_dump_json())
    await access.redis.zadd(DUE, {"google:jane|tesla-inc": (now + timedelta(days=25)).timestamp()})
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:jane", "tesla")
    [minor] = await store.add_signals("tesla", [event("a", 4)])
    assert await jobs.bring_watches_forward(store, access, "tesla", [minor]) == 0  # a 4: no
    [critical] = await store.add_signals("tesla", [event("b", 5)])
    assert await jobs.bring_watches_forward(store, access, "tesla", [critical]) == 1
    due = await access.redis.zscore(DUE, "google:jane|tesla-inc")
    assert due is not None and due <= time.time() + 1  # due now: the next hourly run takes it
    assert await jobs.bring_watches_forward(store, access, "tesla", [critical]) == 0  # once per signal


@pytest.fixture
def access() -> FakeAccess:
    import fakeredis

    return FakeAccess(fakeredis.FakeAsyncRedis(decode_responses=True))


def test_settings_used_here() -> None:
    assert make_settings().signals_db is None  # no archive, no signals file: signals are off
