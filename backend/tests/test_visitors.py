"""Visitors by IP, and the admin's Slack channel (app/visitors.py)."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from fastapi import FastAPI

import app.visitors as visitors_module
from app.api import create_app
from app.store import Store
from app.visitors import (
    VisitorStore,
    is_bot,
    new_visitor_message,
    page_of,
    report_message,
    summary_message,
)
from tests.fakes import make_settings
from tests.test_access import ACCOUNTS, as_admin, as_jane, client
from tests.test_api import FakeQueue

HOOK = "https://hooks.slack.com/services/T000/B000/xyz"
NOON = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Every message posted to Slack, without reaching it."""
    out: list[dict[str, Any]] = []

    async def fake_post(hook: str, message: dict[str, Any]) -> bool:
        assert hook == HOOK
        out.append(message)
        return True

    monkeypatch.setattr(visitors_module, "post_to_slack", fake_post)
    return out


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    settings = make_settings(**ACCOUNTS, archive_path=str(tmp_path / "archive.sqlite3"), slack_admin_webhook_url=HOOK)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    application = create_app(settings=settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


async def settle() -> None:
    """Lets the background Slack posts run."""
    for task in list(visitors_module._tasks):
        await task


# ------------------------------------------------------------------ counting
async def test_a_visit_is_the_first_page_load_in_half_an_hour(tmp_path: Path) -> None:
    store = VisitorStore(tmp_path / "v.sqlite3")
    first = await store.seen("203.0.113.7", "/", "Chrome", "", now=NOON)
    assert first.counted and first.new and first.visitor and first.visitor.visits == 1

    again = await store.seen("203.0.113.7", "/pricing", "Chrome", "", now=NOON + timedelta(minutes=10))
    assert not again.counted and not again.new and again.visitor
    assert again.visitor.visits == 1 and again.visitor.last_path == "/pricing"
    assert again.visitor.last_seen == NOON + timedelta(minutes=10)

    later = await store.seen(
        "203.0.113.7", "/r/nvidia", "Chrome", "Jane Doe", "google:1001", now=NOON + timedelta(minutes=45)
    )
    assert later.counted and later.visitor and later.visitor.visits == 2
    assert later.visitor.account == "Jane Doe"
    # an account, once seen from an IP, stays when the next load is signed out
    signed_out = await store.seen("203.0.113.7", "/", "Chrome", "", now=NOON + timedelta(hours=2))
    assert signed_out.visitor and signed_out.visitor.account == "Jane Doe"

    listed = await store.visitors()
    assert listed.total == 1 and listed.visits == 3

    # a deleted account's name goes; the visits stay
    assert await store.forget_account("google:1001") == 1
    [visitor] = (await store.visitors()).visitors
    assert visitor.account == "" and visitor.visits == 3


async def test_the_day_counts_visits_new_and_returning_visitors_and_reports(tmp_path: Path) -> None:
    store = VisitorStore(tmp_path / "v.sqlite3")
    await store.seen("198.51.100.1", "/", "Chrome", "", now=NOON - timedelta(days=1))  # seen the day before
    await store.seen("198.51.100.1", "/", "Chrome", "", now=NOON)
    await store.seen("198.51.100.1", "/", "Chrome", "", now=NOON + timedelta(hours=1))
    await store.seen("198.51.100.2", "/", "Chrome", "", now=NOON)
    await store.report_asked("NVIDIA", now=NOON)
    day = await store.day(NOON.date())
    assert (day["visits"], day["visitors"], day["new"], day["returning"]) == (3, 2, 1, 1)
    assert day["reports"] == ["NVIDIA"]
    assert day["top"][0]["ip"] == "198.51.100.1" and day["top"][0]["n"] == 2 and day["top"][0]["total"] == 3


async def test_visitors_not_seen_for_a_year_are_deleted(tmp_path: Path) -> None:
    store = VisitorStore(tmp_path / "v.sqlite3")
    await store.seen("198.51.100.1", "/", "Chrome", "", now=NOON - timedelta(days=400))
    await store.seen("198.51.100.2", "/", "Chrome", "", now=NOON)
    assert await store.prune(now=NOON) == 1
    assert [v.ip for v in (await store.visitors()).visitors] == ["198.51.100.2"]


def test_bots_and_pages() -> None:
    assert is_bot("Googlebot/2.1") and is_bot("curl/8.4") and is_bot("python-httpx/0.27") and is_bot("")
    assert not is_bot("Mozilla/5.0 (Macintosh) Chrome/140")
    assert page_of("https://compete.example/r/nvidia?next=%2Fsecret") == "/r/nvidia"
    assert page_of(None) == ""


# ------------------------------------------------------------------ the app
async def test_each_page_load_is_counted_and_a_new_visitor_announced(app: FastAPI, sent: list[dict[str, Any]]) -> None:
    async with client(app) as c:
        await c.get("/api/access", headers={"Referer": "https://test/pricing?x=1"})
        await c.get("/api/access")  # the same visit
    await settle()
    listed = await app.state.visitors.visitors()
    assert listed.total == 1 and listed.visitors[0].ip == "203.0.113.7" and listed.visitors[0].last_path == "/pricing"
    assert len(sent) == 1 and "New visitor 203.0.113.7" in sent[0]["text"]
    assert "https://compete.example/pricing" in sent[0]["text"]

    async with client(app, ip="198.51.100.9") as c:
        await c.get("/api/access", headers={"User-Agent": "Googlebot/2.1"})
    assert (await app.state.visitors.visitors()).total == 1  # bots aren't counted


async def test_only_the_admin_sees_the_visitors(app: FastAPI) -> None:
    async with client(app) as c:
        assert (await c.get("/api/admin/visitors")).status_code == 401
        await as_jane(app, c)
        await c.get("/api/access")  # Jane's page load is counted
        assert (await c.get("/api/admin/visitors")).status_code == 403
        await as_admin(app, c)
        await c.get("/api/access")  # the admin's isn't
        response = await c.get("/api/admin/visitors")
    assert response.status_code == 200
    [visitor] = response.json()["visitors"]
    assert visitor["account"] == "Jane Doe" and visitor["visits"] == 1


async def test_a_report_asked_for_is_announced(app: FastAPI, sent: list[dict[str, Any]]) -> None:
    async with client(app) as c:
        await as_jane(app, c)
        response = await c.post("/api/reports", json={"website": "nvidia.com", "competitors": ["AMD", "Intel"]})
    assert response.status_code == 202
    await settle()
    report = [m["text"] for m in sent if "report on" in m["text"]]
    assert report and "Jane Doe asked for a report on" in report[0] and "AMD, Intel" in report[0]


def test_messages_escape_what_they_quote() -> None:
    settings = make_settings(public_url="https://compete.example")
    text = report_message("<@here> & co", "evil.example", "<!channel>", [], False, settings)["text"]
    assert "<@here>" not in text and "<!channel>" not in text and "&lt;@here&gt; &amp; co" in text
    assert "chosen by the AI" in text
    summary = summary_message(
        NOON.date(), {"visits": 3, "visitors": 2, "new": 1, "returning": 1, "top": [], "reports": []}
    )
    assert "Visits: 3 from 2 visitors (1 new, 1 returning)" in summary["text"]


def test_the_admin_webhook_must_be_slacks() -> None:
    with pytest.raises(ValueError, match="Slack incoming webhook"):
        make_settings(slack_admin_webhook_url="https://evil.example/hook")
    assert make_settings(slack_admin_webhook_url="").slack_admin_webhook_url is None


def test_new_visitor_message_names_the_account() -> None:
    visitor = visitors_module.Visitor(
        ip="203.0.113.7",
        visits=1,
        first_seen=NOON,
        last_seen=NOON,
        last_visit_at=NOON,
        last_path="/",
        user_agent="Chrome",
        account="Jane Doe",
    )
    text = new_visitor_message(visitor, make_settings())["text"]
    assert "signed in as Jane Doe" in text and "Chrome" in text


async def test_a_fresh_nested_path_opens_on_first_use(tmp_path: Path) -> None:
    store = VisitorStore(tmp_path / "new" / "nested" / "visitors.sqlite3")
    assert (await store.visitors()).visitors == []
