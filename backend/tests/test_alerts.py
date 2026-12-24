"""Weekly watches and Slack alerts (app/watches.py)."""

# ruff: noqa: F811  (the `app` fixture comes from test_billing, and tests take it by name)

import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from app import watches
from app.access import KEY
from app.archive import ReportArchive
from app.billing import BillingStore
from app.store import Store
from app.watches import email_changes, post_to_slack, run_due_watches, slack_message, slack_report
from tests.fakes import sample_report
from tests.test_billing import FakeArq, FakeMailer, access_of, app, own_reports, person, stripe_api  # noqa: F401

HOOK = "https://hooks.slack.com/services/T000/B000/XXXXXXXXXXXXsecret"


async def pro(app: FastAPI) -> None:
    await BillingStore(access_of(app)).set_plan("google:jane", plan="pro", source="admin", status="active")


async def test_a_watch_can_run_weekly(app: FastAPI) -> None:
    await pro(app)
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        made = (await jane.put("/api/watches/nvidia", json={"frequency": "weekly"})).json()
        due = datetime.fromisoformat(made["next_at"]).timestamp() - time.time()
        assert made["frequency"] == "weekly" and 6 * 86400 < due < 8 * 86400
        back = (await jane.put("/api/watches/nvidia", json={"frequency": "monthly"})).json()
        assert back["frequency"] == "monthly"
        assert datetime.fromisoformat(back["next_at"]).timestamp() - time.time() > 25 * 86400
        await jane.put("/api/watches/nvidia", json={"frequency": "weekly"})
    store: Store = app.state.store
    await store.redis.zadd(f"{KEY}watches:due", {"google:jane|nvidia": time.time() - 1})
    assert await run_due_watches({"store": store, "settings": store.settings, "queue": FakeArq()}) == 1
    next_due = await store.redis.zscore(f"{KEY}watches:due", "google:jane|nvidia")
    assert next_due and next_due - time.time() <= 86400  # started: due again in a day unless it reports back
    from app.watches import watch_finished

    await watch_finished(app.state.access, "google:jane", "nvidia", ok=True)
    next_due = await store.redis.zscore(f"{KEY}watches:due", "google:jane|nvidia")
    assert next_due and 6 * 86400 < next_due - time.time() < 8 * 86400  # made: a week on, not a month


async def test_a_failed_watch_run_is_retried_soon_not_a_month_later(app: FastAPI) -> None:
    from app.watches import FAILURE_RETRIES, watch_finished

    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    await app.state.access.grant("google:jane", "nvidia")
    await BillingStore(app.state.access).set_plan("google:jane", plan="pro", source="admin", status="active")
    async with person(app) as jane:
        assert (await jane.put("/api/watches/nvidia")).status_code == 200
    due = lambda: store.redis.zscore(f"{KEY}watches:due", "google:jane|nvidia")  # noqa: E731
    waits = []
    for _ in range(FAILURE_RETRIES + 1):
        await watch_finished(app.state.access, "google:jane", "nvidia", ok=False)
        waits.append(await due() - time.time())
    assert waits[0] < 3700 and waits[1] < 4 * 3600 + 100 and waits[2] < 16 * 3600 + 100  # sooner each time
    assert waits[-1] > 25 * 86400  # then the usual month
    await watch_finished(app.state.access, "google:jane", "nvidia", ok=True)
    raw = await store.redis.hget(f"{KEY}account:google:jane:watches", "nvidia")
    assert raw and '"failures":0' in raw


async def test_connecting_slack(app: FastAPI) -> None:
    async with person(app) as jane:
        assert (await jane.put("/api/alerts/slack", json={"url": HOOK})).status_code == 403  # Starter
    await pro(app)
    async with person(app) as jane:
        for bad in ("https://example.com/hook", "http://hooks.slack.com/services/x", "https://hooks.slack.com.evil/x"):
            assert (await jane.put("/api/alerts/slack", json={"url": bad})).status_code == 422
        saved = await jane.put("/api/alerts/slack", json={"url": HOOK})
        assert saved.json() == {"connected": True, "hint": "…secret"}
        assert "XXXX" not in (await jane.get("/api/alerts/slack")).text  # never sent back in full
        assert (await jane.delete("/api/alerts/slack")).status_code == 204
        assert (await jane.get("/api/alerts/slack")).json() == {"connected": False, "hint": None}


def test_the_slack_message_says_what_changed_and_escapes_it() -> None:
    old = {"generated_at": "2026-11-01T09:00:00", "average": 6.5, "scores": {"Pricing": 5}, "rivals": [{"name": "AMD"}]}
    new = {
        "average": 7.0,
        "scores": {"Pricing": 7},
        "rivals": [{"name": "AMD"}, {"name": "<!channel> Intel"}],
        "headline": "Ahead & <b>gaining</b>",
    }
    message = slack_message("NVIDIA", old, new, "https://compete.example/r/nvidia")
    body = message["blocks"][1]["text"]["text"]
    assert message["text"] == "What changed: NVIDIA"
    assert "Pricing 5 → 7" in body and "Newly compared with: &lt;!channel&gt; Intel" in body
    assert "<b>" not in body and "Ahead &amp; &lt;b&gt;gaining" in body
    assert message["blocks"][2]["elements"][0]["url"] == "https://compete.example/r/nvidia"
    first = slack_message("NVIDIA", None, new, None)
    assert first["text"] == "New report: NVIDIA" and len(first["blocks"]) == 2


async def test_only_slack_is_ever_posted_to() -> None:
    assert await post_to_slack("https://example.com/collect", {"text": "x"}) is False


async def test_a_watch_run_posts_its_changes_to_slack(
    app: FastAPI, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store: Store = app.state.store
    access = access_of(app)
    await access.save_person("jane", "jane@acme.example", "Jane")
    await access.redis.hset(f"{KEY}account:google:jane", "slack_webhook", HOOK)  # type: ignore[misc]
    archive = ReportArchive(store.settings.archive_path or "")
    versions = {}
    for day in (1, 20):
        report = sample_report("NVIDIA", generated_at=datetime(2026, 11, day, tzinfo=UTC))
        await archive.add(report)
        versions[day] = await archive.version_id(report)
        await access.add_versions("google:jane", {versions[day]: report.generated_at.timestamp()})
    posted: list[tuple[str, dict[str, Any]]] = []

    async def capture(hook: str, message: dict[str, Any]) -> bool:
        posted.append((hook, message))
        return True

    monkeypatch.setattr(watches, "post_to_slack", capture)
    settings = store.settings.model_copy(update={"resend_api_key": "re_x", "email_from": "a@b.c"})
    ctx = {"store": store, "settings": settings, "mailer": FakeMailer()}
    assert await email_changes(ctx, "google:jane", versions[20])
    assert [(h, m["text"]) for h, m in posted] == [(HOOK, "What changed: NVIDIA")]
    assert posted[0][1]["blocks"][2]["elements"][0]["text"] == "Re-run monthly, set up by Jane"
    assert ctx["mailer"].sent  # and the email, as before


async def test_a_finished_report_says_who_asked_for_it_in_slack(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
    store: Store = app.state.store
    access = access_of(app)
    await access.save_person("jane", "jane@acme.example", "Jane Doe")
    await access.redis.hset(f"{KEY}account:google:jane", "slack_webhook", HOOK)  # type: ignore[misc]
    archive = ReportArchive(store.settings.archive_path or "")
    versions = {}
    for day in (1, 20):
        report = sample_report("NVIDIA", generated_at=datetime(2026, 11, day, tzinfo=UTC))
        await archive.add(report)
        versions[day] = await archive.version_id(report)
    posted: list[dict[str, Any]] = []

    async def capture(hook: str, message: dict[str, Any]) -> bool:
        posted.append(message)
        return True

    monkeypatch.setattr(watches, "post_to_slack", capture)
    ctx = {"store": store, "settings": store.settings}
    # her first version of it: a new report
    await access.add_versions("google:jane", {versions[1]: 1.0})
    assert await slack_report(ctx, "google:jane", versions[1])
    # then she regenerates it: what changed, and that she did it
    await access.add_versions("google:jane", {versions[20]: 2.0})
    assert await slack_report(ctx, "google:jane", versions[20])
    assert [m["text"] for m in posted] == ["New report: NVIDIA", "Regenerated: NVIDIA"]
    context = [next(b for b in m["blocks"] if b["type"] == "context")["elements"][0]["text"] for m in posted]
    assert context == ["Requested by Jane Doe", "Regenerated by Jane Doe"]
    assert "Overall score" in posted[1]["blocks"][1]["text"]["text"]
    # no webhook, or a version outside her history: nothing posted
    assert not await slack_report(ctx, "google:bob", versions[20])
    await access.redis.hdel(f"{KEY}account:google:jane", "slack_webhook")  # type: ignore[misc]
    assert not await slack_report(ctx, "google:jane", versions[20])
    assert len(posted) == 2


async def test_a_watch_joins_a_search_for_the_same_company_and_is_recorded(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"), "nvidia")
    await app.state.access.grant("google:jane", "nvidia")
    await BillingStore(app.state.access).set_plan("google:jane", plan="pro", source="admin", status="active")
    async with person(app) as jane:
        assert (await jane.put("/api/watches/nvidia")).status_code == 200
    job_id, created = await store.claim_job("NVIDIA", "site:nvidia.com", "google:sam")  # someone's search
    assert created
    await store.redis.zadd(f"{KEY}watches:due", {"google:jane|nvidia": time.time() - 1})
    queue = FakeArq()
    assert await run_due_watches({"store": store, "settings": store.settings, "queue": queue}) == 0  # joined
    assert queue.jobs == []  # no second run of the same research
    assert await store.job_watchers(job_id) == {"google:jane": "nvidia"}  # told what changed when it's done


async def test_a_viewer_who_joins_as_the_job_finishes_is_never_left_out(app: FastAPI) -> None:
    from app.store import ViewersChanged

    store: Store = app.state.store
    job_id, _ = await store.claim_job("NVIDIA", "site:nvidia.com", "google:sam")
    await store.start_job(job_id)
    assert await store.add_job_viewer(job_id, "google:jane")
    with pytest.raises(ViewersChanged):  # jane joined after the worker read the viewers
        await store.finish_job(job_id, "done", {"slug": "nvidia"}, viewers=set(), slug="nvidia")
    assert (await store.get_job(job_id) or {})["status"] == "running"  # not finished without her
    assert await store.finish_job(job_id, "done", {"slug": "nvidia"}, viewers={"google:jane"}, slug="nvidia")
    assert not await store.add_job_viewer(job_id, "google:kim")  # closed: kim opens the finished report
