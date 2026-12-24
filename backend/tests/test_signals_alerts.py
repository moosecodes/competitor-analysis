"""Signals, stage 2: triage (why it matters), Slack alerts, the digest, alert settings, and the
store's migration of a stage 1 file (app/signals/)."""

# ruff: noqa: F811  (the `app` fixture comes from test_billing, and tests take it by name)

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI

from app.access import KEY
from app.mailer import MailError
from app.signals import alerts, jobs
from app.signals.store import AlertPrefs, Event, Probe, SignalStore
from app.signals.triage import Verdict, Verdicts, context_of, grounded, triage
from tests.fakes import make_settings, sample_report
from tests.test_billing import access_of, app, person, stripe_api  # noqa: F401
from tests.test_signals import FakeSnapshots, nvidia_report, pro

MONDAY = datetime(2026, 12, 7, 8, 3, tzinfo=UTC)
TUESDAY = MONDAY + timedelta(days=1)


@pytest.fixture
def store(tmp_path: Path) -> SignalStore:
    return SignalStore(tmp_path / "signals.sqlite3")


def event(subject: str, score: int, title: str = "", source: str = "filings", detail: str = "") -> Event:
    return Event(
        source=source,
        kind="8-K",
        subject=subject,
        title=title or f"Story {subject}",
        detail=detail,
        evidence_url=f"https://www.sec.gov/{subject}",
        score=score,
        category="leadership",
        occurred_at="2026-12-02",
    )


class FakeLLM:
    model_name = "gpt-test"

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.prompts: list[str] = []

    async def structured(self, schema: type, system: str, user: str, **_: Any) -> tuple[Any, None]:
        self.prompts.append(user)
        if isinstance(self.answer, Exception):
            raise self.answer
        return (self.answer(user) if callable(self.answer) else self.answer), None


# ------------------------------------------------------------------ the migration
def test_a_stage_one_file_gains_the_new_columns(tmp_path: Path) -> None:
    path = tmp_path / "signals.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE companies (key TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT, "
        "probes TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, discovered_at TEXT);"
        "INSERT INTO companies VALUES ('tesla', 'Tesla', NULL, '[]', '2026-12-01T00:00:00+00:00', NULL);"
    )
    db.commit()
    db.close()
    store = SignalStore(path)
    import asyncio

    company = asyncio.run(store.company("tesla"))
    assert company is not None and company.report_slug is None  # the old row still reads
    columns = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(signals)")}
    assert {"rule_score", "why", "triaged_at", "model", "also"} <= columns


def test_two_processes_upgrading_one_old_file_both_succeed(tmp_path: Path) -> None:
    """The API and the signals worker start together: each opens the old file before the other
    has added the columns. The upgrade runs under a write lock, so neither fails."""
    import threading

    path = tmp_path / "signals.sqlite3"
    db = sqlite3.connect(path)
    db.executescript(
        "CREATE TABLE companies (key TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT, "
        "probes TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL, discovered_at TEXT);"
    )
    db.commit()
    db.close()
    errors: list[BaseException] = []
    start = threading.Barrier(4)

    def open_it() -> None:
        try:
            start.wait()
            SignalStore(path)._connect().close()
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=open_it) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    columns = {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(companies)")}
    assert "report_slug" in columns


# ------------------------------------------------------------------ triage
def test_grounding_drops_what_the_evidence_doesnt_say() -> None:
    from app.signals.store import Signal

    s = Signal(
        id=1,
        company_key="tesla",
        company="Tesla",
        source="jobs",
        kind="jobs.total",
        subject="x",
        title="Open roles up 50%: 100 → 150",
        detail="",
        score=3,
        category="hiring",
        occurred_at="2026-12-02",
        detected_at=datetime.now(UTC),
    )
    context = "Company: Tesla\nIts rivals in the report: BYD, Rivian"
    assert grounded("Hiring up 50% at Tesla suggests a new push. It could pressure BYD.", s, context)
    assert not grounded("Margins fell 12% last year.", s, context)  # a figure from nowhere
    assert not grounded("This helps it against Lucid and Rivian.", s, context)  # a rival it didn't name
    assert grounded("The CFO and SEC may take note.", s, context)  # roles and terms, not names


async def test_triage_keeps_scores_within_a_step_and_drops_ungrounded_reasons(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    ids = await store.add_signals(
        "tesla", [event("a", 4, "Filed an 8-K: directors or officers changed"), event("b", 2, "A story")]
    )
    pending = await store.signals(ids)
    llm = FakeLLM(
        Verdicts(
            verdicts=[
                Verdict(signal=ids[0], score=1, category="leadership", why="A leadership change at Tesla matters."),
                Verdict(signal=ids[1], score=5, category="news", why="Revenue will double to $90B."),
            ]
        )
    )
    verdicts = await triage(llm, "Company: Tesla", pending)
    assert (verdicts[ids[0]].score, verdicts[ids[0]].why) == (
        3,
        "A leadership change at Tesla matters.",
    )  # 4 → 3, not 1
    assert (verdicts[ids[1]].score, verdicts[ids[1]].why) == (3, None)  # 2 → 3, not 5; its "why" made figures up


def test_triage_context_comes_from_the_report() -> None:
    context = context_of("NVIDIA", sample_report("NVIDIA"))
    assert context.startswith("Company: NVIDIA (Semiconductors)")
    assert "Strengths:" in context and "Its rivals in the report: AMD, Intel" in context
    assert "No report" in context_of("NVIDIA", None)


async def test_a_check_triages_new_signals_and_keeps_rule_scores_if_it_fails(
    store: SignalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_discovery(data: Any, name: str, website: str | None, probes: list[Probe]) -> list[Probe]:
        return probes

    monkeypatch.setattr(jobs, "discover", no_discovery)
    probe = Probe(source="jobs", arg="greenhouse:tesla", label="board")
    await store.add_company("tesla", "Tesla", None, [probe])
    await store.subscribe("google:jane", "tesla")
    snaps = FakeSnapshots({probe.key: {"total": 100, "teams": {}}})

    def verdict(user: str) -> Verdicts:
        signal = int(user.split("[")[1].split("]")[0])
        return Verdicts(verdicts=[Verdict(signal=signal, score=5, category="hiring", why="Tesla is hiring hard.")])

    llm = FakeLLM(verdict)
    ctx: dict[str, Any] = {"signals": store, "snapshotter": snaps, "llm": llm, "settings": make_settings()}
    await jobs.check_company(ctx, "tesla")  # the baseline
    snaps.answers[probe.key] = {"total": 150, "teams": {}}
    await store.mark_checked("tesla", "jobs", datetime.now(UTC) - timedelta(seconds=1))
    assert await jobs.check_company(ctx, "tesla") == 1
    [signal] = await store.feed(["tesla"])
    assert (signal.score, signal.rule_score, signal.why) == (5, 4, "Tesla is hiring hard.")  # +50%: 4, refined to 5

    # A failed triage leaves the rules' score, and the next check tries again.
    snaps.answers[probe.key] = {"total": 250, "teams": {}}
    llm.answer = RuntimeError("model down")
    await store.mark_checked("tesla", "jobs", datetime.now(UTC) - timedelta(seconds=1))
    await jobs.check_company(ctx, "tesla")
    newest = (await store.feed(["tesla"]))[0]
    assert (newest.score, newest.why) == (4, None) and newest.title.startswith("Open roles up 67%")
    assert len(await store.untriaged("tesla", datetime.now(UTC) - timedelta(days=1))) == 1
    llm.answer = verdict
    await jobs.triage_company(ctx, "tesla", "Tesla", None)
    assert await store.untriaged("tesla", datetime.now(UTC) - timedelta(days=1)) == []


async def test_trivia_is_never_sent_to_the_model(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    await store.add_signals("tesla", [event("a", 1)])
    llm = FakeLLM(Verdicts(verdicts=[]))
    assert (
        await jobs.triage_company({"signals": store, "llm": llm, "settings": make_settings()}, "tesla", "Tesla", None)
        == 0
    )
    assert llm.prompts == []


# ------------------------------------------------------------------ Slack
class FakeAccess:
    def __init__(self, redis: Any) -> None:
        from tests.fakes import make_settings

        self.redis = redis
        self.settings = make_settings()  # for plan lookups (app/billing.py)
        self.addresses: dict[str, tuple[str, str]] = {}

    async def address_of(self, account: str) -> tuple[str, str] | None:
        return self.addresses.get(account)

    async def circle(self, account: str) -> list[str]:
        return [account]


@pytest.fixture
def access() -> FakeAccess:
    import fakeredis

    return FakeAccess(fakeredis.FakeAsyncRedis(decode_responses=True))


async def test_slack_alerts_go_once_to_trackers_over_their_threshold(
    store: SignalStore, access: FakeAccess, monkeypatch: pytest.MonkeyPatch
) -> None:
    posted: list[tuple[str, dict[str, Any]]] = []

    async def post(hook: str, message: dict[str, Any]) -> bool:
        posted.append((hook, message))
        return True

    monkeypatch.setattr(alerts, "post_to_slack", post)
    hook = "https://hooks.slack.com/services/T/B/x"
    for who in ("google:jane", "google:bob", "google:kim"):
        await access.redis.hset(f"{KEY}account:{who}", "slack_webhook", hook + who[-3:])
    await store.add_company("tesla", "Tesla", None, [])
    for who in ("google:jane", "google:bob", "google:kim", "system:demo"):
        await store.subscribe(who, "tesla")
    await store.set_prefs("google:bob", AlertPrefs(slack_min_score=5))
    await store.set_prefs("google:kim", AlertPrefs(slack_min_score=0))  # off
    ids = await store.add_signals("tesla", [event("a", 4, "Filed an 8-K: <b>officers</b> & directors"), event("b", 2)])
    settings = make_settings(public_url="https://compete.example")

    assert await alerts.alert_slack(store, access, settings, "tesla", ids) == 1  # jane only: 4 ≥ 4; bob wants 5
    [(to, message)] = posted
    assert to.endswith("ane")
    text = message["blocks"][1]["text"]["text"]
    assert "&lt;b&gt;officers&lt;/b&gt; &amp; directors" in text and "Story b" not in text  # escaped; the 2 left out
    assert message["blocks"][2]["elements"][-1]["url"] == "https://compete.example/signals"
    assert await alerts.alert_slack(store, access, settings, "tesla", ids) == 0  # never twice


async def test_a_slack_message_that_didnt_go_is_tried_again_and_a_raised_score_alerts(
    store: SignalStore, access: FakeAccess, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = [False, True, True]
    posted: list[dict[str, Any]] = []

    async def post(hook: str, message: dict[str, Any]) -> bool:
        posted.append(message)
        return results.pop(0)

    monkeypatch.setattr(alerts, "post_to_slack", post)
    await access.redis.hset(f"{KEY}account:google:bob", "slack_webhook", "https://hooks.slack.com/services/T/B/bob")
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:bob", "tesla")
    await store.set_prefs("google:bob", AlertPrefs(slack_min_score=5))
    [first] = await store.add_signals("tesla", [event("a", 5)])
    settings = make_settings()
    assert await alerts.alert_slack(store, access, settings, "tesla", [first]) == 0  # Slack refused it
    assert await alerts.alert_slack(store, access, settings, "tesla", [first]) == 1  # the next check: it goes
    assert await alerts.alert_slack(store, access, settings, "tesla", [first]) == 0  # and only once

    # A signal found at 4 (under bob's 5) that triage later raises to 5 alerts then.
    [later] = await store.add_signals("tesla", [event("b", 4)])
    assert await alerts.alert_slack(store, access, settings, "tesla", [later]) == 0
    await store.set_triage(later, 5, None, "Raised.", "m")
    assert await alerts.alert_slack(store, access, settings, "tesla", [later]) == 1


async def test_a_check_alerts_on_recent_signals_not_only_new_ones(
    store: SignalStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[list[int]] = []

    async def capture(_store: Any, _access: Any, _settings: Any, _key: str, ids: list[int]) -> int:
        seen.append(ids)
        return 0

    monkeypatch.setattr(jobs, "alert_slack", capture)
    monkeypatch.setattr(jobs, "bring_watches_forward", lambda *a: asyncio_none())
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:jane", "tesla")
    await store.set_discovered("tesla", [])
    [earlier] = await store.add_signals("tesla", [event("a", 4)])
    ctx: dict[str, Any] = {"signals": store, "snapshotter": None, "settings": make_settings(), "access": object()}
    await jobs.check_company(ctx, "tesla")  # nothing new found, but a recent signal to look at again
    assert seen == [[earlier]]


async def asyncio_none() -> int:
    return 0


async def test_a_signal_triage_left_out_stays_pending_then_is_set_aside(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    [sid] = await store.add_signals("tesla", [event("a", 3)])
    llm = FakeLLM(Verdicts(verdicts=[]))  # answers, but about no signal
    ctx = {"signals": store, "llm": llm, "settings": make_settings()}
    since = datetime.now(UTC) - timedelta(days=1)
    for _ in range(jobs.TRIAGE_ATTEMPTS - 1):
        await jobs.triage_company(ctx, "tesla", "Tesla", None)
        assert [s.id for s in await store.untriaged("tesla", since)] == [sid]  # still pending
    await jobs.triage_company(ctx, "tesla", "Tesla", None)
    assert await store.untriaged("tesla", since) == []
    row = (
        sqlite3.connect(store.path)
        .execute("SELECT triage_exhausted, why, score FROM signals WHERE id = ?", (sid,))
        .fetchone()
    )
    assert row == (1, None, 3)  # set aside, apart from judged ones; the rules' score stands


# ------------------------------------------------------------------ the digest
class FakeMailer:
    def __init__(self, fail: bool = False) -> None:
        self.sent: list[dict[str, str]] = []
        self.fail = fail

    async def send(self, to: str, subject: str, text: str, html: str, attachments: Any = ()) -> None:
        if self.fail:
            raise MailError("down")
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html})


def email_settings() -> Any:
    return make_settings(
        resend_api_key="re_test_key", email_from="Compete <a@b.example>", public_url="https://c.example"
    )


async def test_the_weekly_digest_goes_on_mondays_with_whats_new(store: SignalStore, access: FakeAccess) -> None:
    access.addresses = {"google:jane": ("jane@acme.example", "Jane Doe"), "google:bob": ("bob@acme.example", "Bob")}
    await store.add_company("tesla", "Tesla", None, [])
    await store.add_company("byd", "BYD", None, [])
    await store.subscribe("google:jane", "tesla")
    await store.subscribe("google:jane", "byd")
    await store.subscribe("google:bob", "byd")
    await store.add_signals("tesla", [event("a", 5, "Filed an 8-K: <script>x</script>"), event("b", 2)])
    await store.add_signals("byd", [event("c", 3, "Hiring up")])
    mailer = FakeMailer()

    assert await alerts.send_digests(store, access, email_settings(), mailer, TUESDAY) == 0  # weekly: Mondays
    assert await alerts.send_digests(store, access, email_settings(), mailer, MONDAY) == 2
    jane = next(m for m in mailer.sent if m["to"] == "jane@acme.example")
    assert jane["subject"].startswith("Signals: Tesla, Filed an 8-K") and jane["subject"].endswith("and 1 more")
    assert "&lt;script&gt;" in jane["html"] and "<script>" not in jane["html"]  # escaped
    assert "Story b" not in jane["text"]  # under the digest's 3
    assert jane["text"].index("Tesla") < jane["text"].index("BYD")  # the gravest first
    assert "https://c.example/signals" in jane["text"]
    bob = next(m for m in mailer.sent if m["to"] == "bob@acme.example")
    assert "Tesla" not in bob["text"]  # he tracks BYD only

    mailer.sent.clear()
    assert (
        await alerts.send_digests(store, access, email_settings(), mailer, MONDAY + timedelta(days=7)) == 0
    )  # nothing new


async def test_a_digest_over_its_limit_says_how_many_more(store: SignalStore, access: FakeAccess) -> None:
    access.addresses = {"google:jane": ("jane@acme.example", "Jane")}
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:jane", "tesla")
    await store.add_signals("tesla", [event(f"s{n}", 3 + (n % 2)) for n in range(alerts.DIGEST_MAX + 4)])
    await store.set_prefs("google:jane", AlertPrefs(digest="daily"))
    mailer = FakeMailer()
    assert await alerts.send_digests(store, access, email_settings(), mailer, datetime.now(UTC)) == 1
    [mail] = mailer.sent
    assert f"These are the {alerts.DIGEST_MAX} most significant. 4 more changed" in mail["text"]
    assert "https://c.example/signals" in mail["text"]


async def test_daily_digests_settings_off_and_failures(store: SignalStore, access: FakeAccess) -> None:
    access.addresses = {"google:jane": ("jane@acme.example", "Jane")}
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:jane", "tesla")
    await store.add_signals("tesla", [event("a", 4)])
    await store.set_prefs("google:jane", AlertPrefs(digest="off"))
    assert await alerts.send_digests(store, access, email_settings(), FakeMailer(), MONDAY) == 0
    await store.set_prefs("google:jane", AlertPrefs(digest="daily"))
    soon = datetime.now(UTC) + timedelta(hours=1)  # within a daily digest's window of the signal
    failing = FakeMailer(fail=True)
    assert await alerts.send_digests(store, access, email_settings(), failing, soon) == 0
    working = FakeMailer()  # the failed one is sent the next time, not lost
    assert await alerts.send_digests(store, access, email_settings(), working, soon + timedelta(hours=1)) == 1
    assert await alerts.send_digests(store, access, email_settings(), None, soon) == 0  # no mailer: nothing


# ------------------------------------------------------------------ settings
async def test_alert_settings(app: FastAPI) -> None:
    await pro(app)
    async with person(app) as jane:
        got = (await jane.get("/api/signals/settings")).json()
        assert got == {"digest": "weekly", "slack_min_score": 4, "slack_connected": False, "email": False}
        changed = await jane.put("/api/signals/settings", json={"digest": "daily", "slack_min_score": 5})
        assert changed.json()["digest"] == "daily" and changed.json()["slack_min_score"] == 5
        assert (
            await jane.put("/api/signals/settings", json={"digest": "hourly", "slack_min_score": 4})
        ).status_code == 422
        assert (
            await jane.put("/api/signals/settings", json={"digest": "daily", "slack_min_score": 2})
        ).status_code == 422


async def test_tracking_remembers_the_report_for_triage(app: FastAPI) -> None:
    await pro(app)
    await app.state.store.save_report(nvidia_report())
    await access_of(app).grant("google:jane", "nvidia")
    async with person(app) as jane:
        await jane.put("/api/tracked", json={"report": "nvidia", "company": "AMD"})
    company = await SignalStore(app.state.settings.signals_db).company("amd")
    assert company is not None and company.report_slug == "nvidia"
    report = await jobs.report_for({"store": app.state.store, "settings": app.state.settings}, "nvidia", "AMD")
    assert report is not None and report.company == "NVIDIA"


# ------------------------------------------------------------------ news stories
class FixedEmbeddings:
    """Vectors by title: the same story points the same way."""

    def __init__(self, vectors: dict[str, list[float]]) -> None:
        self.vectors = vectors

    async def aembed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.vectors[t] for t in texts]


def article(n: int, title: str) -> Event:
    return Event(
        source="news",
        kind="news",
        subject=f"story{n}",
        title=title,
        detail=f"outlet{n}.example",
        evidence_url=f"https://outlet{n}.example/a",
        score=2,
        category="news",
        occurred_at="2026-12-02",
    )


async def test_the_same_story_from_several_outlets_is_one_signal(store: SignalStore) -> None:
    from app.signals.stories import record

    await store.add_company("tesla", "Tesla", None, [])
    vectors = {
        "Tesla's CFO steps down": [1.0, 0.0, 0.1],
        "Tesla finance chief to leave": [0.98, 0.05, 0.12],
        "CFO exit at Tesla": [0.97, 0.02, 0.15],
        "Tesla opens a plant in Texas": [0.0, 1.0, 0.0],
    }
    embeddings = FixedEmbeddings(vectors)
    first = await record(
        store, embeddings, "tesla", [article(1, "Tesla's CFO steps down"), article(2, "Tesla opens a plant in Texas")]
    )
    assert len(first) == 2
    again = await record(store, embeddings, "tesla", [article(3, "Tesla finance chief to leave")])
    assert again == []  # joined the story
    await record(store, embeddings, "tesla", [article(4, "CFO exit at Tesla")])
    story = next(s for s in await store.feed(["tesla"]) if s.title == "Tesla's CFO steps down")
    assert [a["outlet"] for a in story.also] == ["outlet3.example", "outlet4.example"]
    assert story.score == 3  # three outlets in all: one step up
    assert (
        len(await record(store, None, "tesla", [article(5, "Tesla's CFO steps down")])) == 1
    )  # no embeddings: stage 1


async def test_links_from_one_publisher_corroborate_once(store: SignalStore) -> None:
    from app.signals.stories import BUMP_AT, record

    await store.add_company("tesla", "Tesla", None, [])
    embeddings = FixedEmbeddings({"CFO leaves": [1.0, 0.0], "CFO departs": [0.99, 0.01], "CFO exits": [0.98, 0.0]})
    same = [
        article(1, "CFO leaves"),
        article(1, "CFO departs").model_copy(update={"evidence_url": "https://outlet1.example/b", "subject": "s2"}),
        article(1, "CFO exits").model_copy(update={"evidence_url": "https://www.outlet1.example/c", "subject": "s3"}),
    ]
    for event in same:
        await record(store, embeddings, "tesla", [event])
    story = next(s for s in await store.feed(["tesla"]))
    assert len(story.also) == 2  # every link kept as evidence
    assert story.score == 2 and BUMP_AT == 3  # but one publisher: no step up


async def test_vectors_from_another_embedding_model_are_not_compared(store: SignalStore) -> None:
    from app.signals.stories import cosine, record

    assert cosine([1.0, 0.0], [1.0, 0.0, 0.0]) == 0.0  # lengths differ: no match
    await store.add_company("tesla", "Tesla", None, [])
    old = FixedEmbeddings({"CFO leaves": [1.0, 0.0]})
    old.model = "old-model"  # type: ignore[attr-defined]
    new = FixedEmbeddings({"CFO departs": [1.0, 0.0]})
    new.model = "new-model"  # type: ignore[attr-defined]
    old.vectors["CFO leaves"] = [0.0, 1.0]  # the old model's space
    assert len(await record(store, old, "tesla", [article(1, "CFO leaves")])) == 1
    # the new model embeds the old story again: the same story then matches in its own space
    new.vectors["CFO leaves"] = [1.0, 0.0]
    assert await record(store, new, "tesla", [article(2, "CFO departs")]) == []  # joined it
    db = sqlite3.connect(store.path)
    assert db.execute("SELECT DISTINCT model FROM signal_vectors").fetchall() == [("new-model",)]


async def test_pruning_a_company_takes_its_signals_votes_with_it(store: SignalStore) -> None:
    await store.add_company("gone", "Gone", None, [])
    [signal_id] = await store.add_signals("gone", [article(1, "Old news")])
    await store.set_feedback("jane", signal_id, True)
    later = datetime.now(UTC) + timedelta(days=400)
    assert (await store.prune(later))["companies"] == 1
    db = sqlite3.connect(store.path)
    assert db.execute("SELECT count(*) FROM feedback").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM signals").fetchone()[0] == 0


# ------------------------------------------------------------------ SEC figures
def fact(start: str, end: str, val: float, form: str, filed: str) -> dict[str, Any]:
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed}


FACTS = {
    "facts": {
        "us-gaap": {
            "Revenues": {
                "units": {
                    "USD": [
                        fact("2025-07-01", "2025-09-30", 20.0e9, "10-Q", "2025-10-25"),
                        fact("2026-07-01", "2026-09-30", 26.0e9, "10-Q", "2026-10-24"),
                    ]
                }
            },
            "OperatingIncomeLoss": {
                "units": {
                    "USD": [
                        fact("2025-07-01", "2025-09-30", 1.0e9, "10-Q", "2025-10-25"),
                        fact("2026-07-01", "2026-09-30", -0.5e9, "10-Q", "2026-10-24"),
                    ]
                }
            },
        }
    }
}


def test_a_quarter_against_the_year_before() -> None:
    from app.signals.figures import describe, year_on_year

    figures = year_on_year(FACTS, "quarter")
    assert figures == [("Revenue", 26.0e9, 20.0e9), ("Operating income", -0.5e9, 1.0e9)]
    detail, notable = describe(figures, "quarter")
    assert detail == (
        "Revenue $26.00B, up 30% on the quarter a year before; operating income -$500.00M, a loss where it was $1.00B."
    )
    assert notable


async def test_new_reports_get_their_figures(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.pipeline.datasources import DataSources
    from app.signals.figures import enrich

    data = DataSources(make_settings())

    async def facts(url: str, **_: Any) -> Any:
        assert url.endswith("/companyfacts/CIK0001318605.json")
        return FACTS

    monkeypatch.setattr(data, "_json", facts)
    events = [
        Event(
            source="filings",
            kind="10-Q",
            subject="a",
            title="Filed its quarterly report (10-Q)",
            score=3,
            category="financial",
        ),
        Event(source="filings", kind="8-K", subject="b", title="Filed an 8-K", score=2, category="other"),
    ]
    out = await enrich(data, "1318605", events)
    assert out[0].score == 4 and out[0].detail.startswith("Revenue $26.00B, up 30%")
    assert out[1] == events[1]


# ------------------------------------------------------------------ new probes
def test_workday_sites_from_a_reports_pages() -> None:
    from app.signals.probes import probe_from_url, probes_from_report

    assert (
        probe_from_url("https://tesla.wd5.myworkdayjobs.com/en-US/Tesla_Careers").arg
        == "workday:tesla:wd5:Tesla_Careers"
    )
    assert probe_from_url("https://tesla.wd5.myworkdayjobs.com.evil.example/x") is None
    report = sample_report("Tesla")
    from app.schemas import Source

    report.sources += [
        Source(
            id=2, title="Careers", url="https://tesla.wd5.myworkdayjobs.com/Tesla_Careers", domain="myworkdayjobs.com"
        ),
        Source(id=3, title="Rival careers", url="https://byd.wd3.myworkdayjobs.com/BYD", domain="myworkdayjobs.com"),
    ]
    keys = [p.key for p in probes_from_report(report, "Tesla")]
    assert "jobs:workday:tesla:wd5:Tesla_Careers" in keys and not any("byd" in k for k in keys)  # only its own


async def test_the_workday_snapshot_counts_roles_by_job_family() -> None:
    import json as _json

    import httpx

    from app.pipeline.datasources import DataSources
    from app.signals.probes import Snapshotter

    def workday(request: httpx.Request) -> httpx.Response:
        assert (
            request.method == "POST"
            and str(request.url) == "https://tesla.wd5.myworkdayjobs.com/wday/cxs/tesla/Tesla_Careers/jobs"
        )
        body = {
            "total": 812,
            "facets": [{"facetParameter": "jobFamilyGroup", "values": [{"descriptor": "Engineering", "count": 300}]}],
        }
        return httpx.Response(200, content=_json.dumps(body).encode(), headers={"content-type": "application/json"})

    snaps = Snapshotter(DataSources(make_settings(), httpx.AsyncClient(transport=httpx.MockTransport(workday))))
    snap = await snaps.take(Probe(source="jobs", arg="workday:tesla:wd5:Tesla_Careers", label="Workday"))
    assert snap == {
        "page": "https://tesla.wd5.myworkdayjobs.com/Tesla_Careers",
        "total": 812,
        "teams": {"Engineering": 300},
        "locations": {},
    }


async def test_an_app_is_found_only_by_its_sellers_name(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.pipeline.datasources import DataSources
    from app.signals.probes import _app_by_seller

    data = DataSources(make_settings())

    async def search(url: str, **_: Any) -> Any:
        return {
            "results": [
                {"trackId": 1, "trackName": "Tesla Coil Sim", "sellerName": "Indie Dev"},
                {"trackId": 2, "trackName": "Tesla", "sellerName": "Tesla, Inc."},
            ]
        }

    monkeypatch.setattr(data, "_json", search)
    found = await _app_by_seller(data, "Tesla")
    assert found is not None and found.arg == "2"
    assert await _app_by_seller(data, "Rivian") is None


# ------------------------------------------------------------------ report section and demo feed
async def test_a_reports_recent_signals_are_its_tracked_companies(app: FastAPI) -> None:
    await pro(app)
    await app.state.store.save_report(nvidia_report())
    await access_of(app).grant("google:jane", "nvidia")
    async with person(app) as jane:
        await jane.put("/api/tracked", json={"report": "nvidia", "company": "AMD"})
        store = SignalStore(app.state.settings.signals_db)
        await store.add_company("nvidia", "NVIDIA", None, [])
        await store.add_signals("amd", [event("a", 4), event("b", 2)])
        await store.add_signals("nvidia", [event("c", 5)])  # in the report, but not tracked
        got = (await jane.get("/api/reports/nvidia/signals")).json()
        assert [s["title"] for s in got] == ["Story a"]  # tracked, and 3 and up
    async with person(app, "bob") as bob:  # on Starter: refused before anything about the report
        assert (await bob.get("/api/reports/nvidia/signals")).status_code == 403


async def test_featured_companies_feed_the_public_demo(app: FastAPI) -> None:
    from tests.test_access import as_admin, client

    await app.state.store.save_report(nvidia_report())
    async with client(app) as admin:
        await as_admin(app, admin)
        assert (await admin.put("/api/admin/reports/nvidia/featured", json={"featured": True})).status_code == 204
    store = SignalStore(app.state.settings.signals_db)
    assert await store.tracked_by(["system:demo"]) and app.state.queue.signal_checks == ["nvidia"]
    assert await store.subscribers("nvidia") == []  # a system account: never alerted
    await store.add_signals("nvidia", [event("a", 4, "Filed an 8-K"), event("b", 2)])
    async with client(app) as stranger:  # no account
        demo = (await stranger.get("/api/signals/demo")).json()
        assert [d["title"] for d in demo] == ["Filed an 8-K"]
        assert set(demo[0]) == {
            "company",
            "source",
            "title",
            "why",
            "score",
            "occurred_at",
            "detected_at",
            "evidence_url",
        }
    async with client(app) as admin:
        await as_admin(app, admin)
        await admin.put("/api/admin/reports/nvidia/featured", json={"featured": False})
    assert await store.tracked_by(["system:demo"]) == {}


# ------------------------------------------------------------------ the Monday brief
async def test_the_monday_brief_goes_to_executives_and_replaces_their_digest(
    store: SignalStore, access: FakeAccess
) -> None:
    from app.billing import BillingStore
    from app.brief import KEY, BriefDraft, BriefItem, send_briefs
    from tests.fakes import FakeLLM

    access.settings = email_settings()
    access.addresses = {"google:ceo": ("ceo@acme.example", "Ada"), "google:pro": ("pro@acme.example", "Pat")}
    billing = BillingStore(access)  # type: ignore[arg-type]
    await billing.set_plan("google:ceo", plan="executive", source="admin", status="active")
    await billing.set_plan("google:pro", plan="pro", source="admin", status="active")
    await access.redis.hset(
        "compete:access:account:google:ceo", mapping={"my_company_website": "acme.example", "my_company_name": "Acme"}
    )
    await store.add_company("tesla", "Tesla", None, [])
    for who in ("google:ceo", "google:pro"):
        await store.subscribe(who, "tesla")
    await store.add_signals("tesla", [event("a", 5, "Filed an 8-K: a merger"), event("b", 2, "An app update")])
    draft = BriefDraft(
        headline="Tesla's merger changes your market",
        items=[
            BriefItem(
                company="Tesla",
                what="Tesla filed for a merger.",
                why="It could reshape pricing.",
                action="Review your pricing.",
            ),
            BriefItem(
                company="Tesla", what="Tesla's revenue grew 97.3%.", why="Invented.", action="Ignore."
            ),  # not in the signals
        ],
        closing="A quiet week otherwise.",
    )
    llm = FakeLLM({BriefDraft: [draft]})
    mailer = FakeMailer()
    ctx = {"mailer": mailer, "settings": email_settings(), "signals": store, "access": access, "llm": llm}

    assert await send_briefs(ctx, MONDAY) == 1  # the executive only
    (sent,) = mailer.sent
    assert (
        sent["to"] == "ceo@acme.example" and sent["subject"] == "Your Monday brief: Tesla's merger changes your market"
    )
    assert "Review your pricing." in sent["text"] and "97.3" not in sent["text"]  # the invented figure went
    assert "https://c.example/brief" in sent["text"]
    prompt = llm.calls[0][1]
    assert (
        "Your company: Acme." in prompt and "Filed an 8-K: a merger" in prompt and "An app update" not in prompt
    )  # 3 and up
    assert await access.redis.get(f"{KEY}google:ceo:latest")

    assert await send_briefs(ctx, MONDAY) == 0  # once a week
    # the executive's weekly digest is the brief; the Pro account still gets its digest
    assert await alerts.send_digests(store, access, email_settings(), FakeMailer(), MONDAY) == 1


async def test_a_failed_brief_is_tried_again_the_same_week(store: SignalStore, access: FakeAccess) -> None:
    from app.billing import BillingStore
    from app.brief import BRIEF_TRIES, KEY, BriefDraft, BriefItem, send_briefs, week_of
    from tests.fakes import FakeLLM

    access.settings = email_settings()
    access.addresses = {"google:ceo": ("ceo@acme.example", "Ada")}
    await BillingStore(access).set_plan("google:ceo", plan="executive", source="admin", status="active")  # type: ignore[arg-type]
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:ceo", "tesla")
    await store.add_signals("tesla", [event("a", 5, "Filed an 8-K: a merger")])
    item = BriefItem(company="Tesla", what="Tesla filed for a merger.", why="Pricing.", action="Review it.")
    empty = BriefDraft(headline="Nothing", items=[], closing="")
    full = BriefDraft(headline="Tesla's merger", items=[item], closing="")
    llm = FakeLLM({BriefDraft: [empty, full, full]})
    mailer = FakeMailer(fail=True)
    ctx = {"mailer": mailer, "settings": email_settings(), "signals": store, "access": access, "llm": llm}
    assert await send_briefs(ctx, MONDAY) == 0  # an empty draft: not marked sent
    assert await send_briefs(ctx, MONDAY + timedelta(hours=1)) == 0  # the mail failed: not marked sent
    mailer.fail = False
    assert await send_briefs(ctx, MONDAY + timedelta(hours=2)) == 1  # the same week, it goes
    assert await send_briefs(ctx, MONDAY + timedelta(hours=3)) == 0  # and only once
    assert int(await access.redis.get(f"{KEY}google:ceo:{week_of(MONDAY)}:tries")) == BRIEF_TRIES
