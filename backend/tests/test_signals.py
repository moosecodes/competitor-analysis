"""Signals (app/signals/): discovery, snapshots, the rules, the store, the jobs and the API."""

# ruff: noqa: F811  (the `app` fixture comes from test_billing, and tests take it by name)

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.billing import BillingStore
from app.pipeline.datasources import DataSources, SourceUnavailable
from app.schemas import DataRow, Source, SourceData
from app.signals import SIGNALS_QUEUE, jobs
from app.signals.probes import Snapshotter, company_key, probe_from_url, probes_from_report
from app.signals.rules import diff
from app.signals.store import Event, Probe, SignalStore
from tests.fakes import make_settings, sample_report
from tests.test_billing import FakeArq, access_of, app, own_reports, person, stripe_api  # noqa: F401


def data_source(n: int, url: str, title: str, company: str, provider: str) -> Source:
    return Source(
        id=n,
        title=title,
        url=url,
        domain=url.split("/")[2],
        data=SourceData(provider=provider, company=company, rows=[DataRow(label="x", value="1")]),
    )


def nvidia_report() -> Any:
    report = sample_report("NVIDIA")
    report.sources += [
        data_source(
            2, "https://www.sec.gov/Archives/edgar/data/1045810/0001/x.htm", "NVIDIA CORP: financials", "NVIDIA", "SEC"
        ),
        data_source(3, "https://boards.greenhouse.io/nvidia", "NVIDIA: open roles", "NVIDIA", "Job board"),
        data_source(4, "https://apps.apple.com/us/app/geforce-now/id1234567", "GeForce NOW: ratings", "NVIDIA", "App"),
        data_source(5, "https://github.com/NVIDIA", "NVIDIA on GitHub", "NVIDIA", "GitHub"),
        data_source(
            6, "https://web.archive.org/web/20261101000000/https://www.nvidia.com/pricing/", "p", "NVIDIA", "Archive"
        ),
        data_source(7, "https://openalex.org/I1304085615", "NVIDIA: research", "NVIDIA", "OpenAlex"),
        data_source(8, "https://boards.greenhouse.io/amd", "AMD: open roles", "AMD", "Job board"),  # a rival's
    ]
    return report


# ------------------------------------------------------------------ discovery
def test_a_reports_own_sources_name_its_probes() -> None:
    probes = {p.key: p.label for p in probes_from_report(nvidia_report(), "NVIDIA")}
    assert probes == {
        "filings:1045810": "SEC: NVIDIA CORP (CIK 1045810)",
        "jobs:greenhouse:nvidia": "Greenhouse job board: nvidia",
        "apps:1234567": "App Store: GeForce NOW",
        "github:NVIDIA": "GitHub: NVIDIA",
        "pricing:nvidia.com/pricing": "Pricing page: nvidia.com/pricing",
        "research:I1304085615": "OpenAlex: NVIDIA",
        "news:NVIDIA": "News: NVIDIA",
    }
    rival = [p.key for p in probes_from_report(nvidia_report(), "AMD")]
    assert rival == ["jobs:greenhouse:amd", "news:AMD"]  # only the rival's own sources
    assert probe_from_url("https://example.com/careers") is None
    assert probe_from_url("https://boards.greenhouse.io/../etc") is None  # only a board's name


def test_company_keys() -> None:
    assert company_key("Tesla, Inc.") == company_key("TESLA INC") == "tesla"
    assert company_key("Johnson Controls International plc") == "johnson-controls-international"


# ------------------------------------------------------------------ the rules
def probe(source: str) -> Probe:
    return Probe(source=source, arg="x", label="x")


def filing(accession: str, form: str, date: str, items: list[str] | None = None) -> dict[str, Any]:
    return {"accession": accession, "form": form, "date": date, "items": items or [], "url": f"https://sec/{accession}"}


def test_new_filings_are_signals_scored_by_what_they_are() -> None:
    before = {"filings": [filing("a1", "10-Q", "2026-11-01")]}
    after = {
        "filings": [
            filing("a3", "8-K", "2026-12-02", ["5.02"]),
            filing("a2", "10-K", "2026-11-20"),
            filing("a4", "8-K", "2026-11-25", []),  # exhibits only: nothing to say
            filing("a1", "10-Q", "2026-11-01"),
            filing("a0", "8-K", "2026-10-01", ["8.01"]),  # older than the list was: not new
        ]
    }
    events = diff(probe("filings"), before, after)
    assert [(e.kind, e.score, e.category) for e in events] == [("8-K", 4, "leadership"), ("10-K", 3, "financial")]
    assert events[0].title == "Filed an 8-K: directors or officers changed"
    assert events[0].occurred_at == "2026-12-02" and events[0].evidence_url == "https://sec/a3"
    worst = diff(probe("filings"), before, {"filings": [filing("a5", "8-K", "2026-12-03", ["8.01", "4.02"])]})
    assert worst[0].score == 5  # the gravest item wins


def test_hiring_moves_over_thresholds_only() -> None:
    before = {"total": 100, "teams": {"Engineering": 40, "Sales": 20, "Legal": 6}, "page": "https://jobs"}
    small = {"total": 114, "teams": {"Engineering": 44, "Sales": 20, "Legal": 6}}
    assert diff(probe("jobs"), before, small) == []  # 14%: noise
    after = {"total": 150, "teams": {"Engineering": 70, "Sales": 20, "Research": 4}, "page": "https://jobs"}
    events = {e.kind: e for e in diff(probe("jobs"), before, after)}
    assert events["jobs.total"].title == "Open roles up 50%: 100 → 150" and events["jobs.total"].score == 4
    assert events["jobs.team"].title == "Engineering roles up 75%: 40 → 70"
    assert events["jobs.new_team"].title == "Hiring in a new team: Research (4 roles)"
    assert events["jobs.team_gone"].title == "No more open roles in Legal (was 6)"


def test_app_versions_and_falling_reviews() -> None:
    before = {"name": "Notion", "version": "4.1", "recent": 4.4, "rating": 4.8, "ratings": 9000, "url": "u"}
    after = {**before, "version": "4.2", "notes": "Faster sync.", "released": "2026-12-01", "recent": 3.8}
    events = {e.kind: e for e in diff(probe("apps"), before, after)}
    assert (
        events["app.version"].title == "Notion released version 4.2" and events["app.version"].detail == "Faster sync."
    )
    assert events["app.reviews"].title == "Notion's recent reviews fell from 4.4 to 3.8 stars"
    assert diff(probe("apps"), before, {**before, "recent": 4.0}) == []  # less than half a star


def test_github_new_repositories_and_star_jumps() -> None:
    before = {"top": {"org/a": 10_000}, "new": {"org/b": {"created": "2026-11-20", "url": "u"}}}
    after = {
        "top": {"org/a": 13_000},
        "new": {"org/b": {"created": "2026-11-20", "url": "u"}, "org/c": {"created": "2026-12-01", "url": "uc"}},
    }
    events = diff(probe("github"), before, after)
    assert [e.title for e in events] == ["New public repository: org/c", "org/a jumped to 13,000 stars (from 10,000)"]


def test_news_stories_once_each() -> None:
    before = {"articles": [{"url": "https://a/1", "title": "Tesla opens a plant", "date": "2026-12-01"}]}
    after = {
        "articles": [
            {"url": "https://b/2", "title": "Tesla opens a plant!", "date": "2026-12-01"},  # the same story
            {"url": "https://c/3", "title": "Tesla's CFO to step down", "date": "2026-12-02", "outlet": "c"},
            {"url": "https://d/4", "title": "Tesla's CFO to step down", "date": "2026-12-02"},
        ]
    }
    assert [e.title for e in diff(probe("news"), before, after)] == ["Tesla's CFO to step down"]


def test_pricing_changes_and_new_papers() -> None:
    before = {"prices": ["$10 per seat", "$20 per seat"], "stamp": "1"}
    after = {"prices": ["$12 per seat", "$20 per seat"], "stamp": "2", "seen": "2026-11-30", "url": "u"}
    [event] = diff(probe("pricing"), before, after)
    assert event.score == 4 and event.detail == "Now: $12 per seat. Gone: $10 per seat."
    assert diff(probe("pricing"), before, {**after, "prices": ["$20 per seat", "$10 per seat"]}) == []  # reordered
    papers = diff(probe("research"), {"papers": [{"id": "W1", "title": "A"}]}, {"papers": [{"id": "W2", "title": "B"}]})
    assert [(e.title, e.score) for e in papers] == [("Published a paper: B", 1)]


# ------------------------------------------------------------------ the store
@pytest.fixture
def store(tmp_path: Path) -> SignalStore:
    return SignalStore(tmp_path / "signals.sqlite3")


def event(subject: str, score: int = 3, day: str = "2026-12-01") -> Event:
    return Event(
        source="news",
        kind="news",
        subject=subject,
        title=f"Story {subject}",
        score=score,
        category="news",
        occurred_at=day,
    )


async def test_companies_are_shared_and_scheduled(store: SignalStore) -> None:
    news = Probe(source="news", arg="Tesla", label="News: Tesla")
    await store.add_company("tesla", "Tesla", "tesla.com", [news])
    jobs_probe = Probe(source="jobs", arg="greenhouse:tesla", label="Greenhouse job board: tesla")
    merged = await store.add_company("tesla", "Tesla", "tesla.com", [news, jobs_probe])
    assert [p.key for p in merged.probes] == ["news:Tesla", "jobs:greenhouse:tesla"]
    now = datetime.now(UTC) + timedelta(seconds=1)
    assert await store.due_companies(now, 10) == []  # no one tracks it yet
    await store.subscribe("google:jane", "tesla")
    await store.subscribe("google:bob", "tesla")
    assert await store.due_companies(now, 10) == ["tesla"]  # checked once, for both
    assert await store.due_sources("tesla", now) == ["jobs", "news"]
    await store.mark_checked("tesla", "news", now + timedelta(days=1))
    assert await store.due_sources("tesla", now) == ["jobs"]
    assert list(await store.tracked_by(["google:jane"])) == ["tesla"]
    assert await store.unsubscribe("google:jane", "tesla") and await store.is_tracked("tesla")


async def test_signals_are_stored_once_and_fed_newest_first(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    assert len(await store.add_signals("tesla", [event("a", 3, "2026-12-01"), event("b", 1, "2026-12-03")])) == 2
    assert len(await store.add_signals("tesla", [event("a"), event("c", 4, "2026-12-02")])) == 1  # "a" again: ignored
    feed = await store.feed(["tesla"], min_score=2)
    assert [(s.subject, s.company) for s in feed] == [("c", "Tesla"), ("a", "Tesla")]  # by day; trivia hidden
    assert [s.subject for s in await store.feed(["tesla"])] == ["b", "c", "a"]
    assert [s.subject for s in await store.feed(["tesla"], before=feed[0].id)] == ["b", "a"]
    assert await store.feed([]) == []


async def test_snapshots_are_kept_only_when_they_change(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    assert await store.save_snapshot("tesla", "jobs:x", {"total": 1})
    assert not await store.save_snapshot("tesla", "jobs:x", {"total": 1})
    assert await store.save_snapshot("tesla", "jobs:x", {"total": 2})
    assert await store.last_snapshot("tesla", "jobs:x") == {"total": 2}


async def test_pruning_keeps_each_probes_last_snapshot(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [])
    await store.subscribe("google:jane", "tesla")
    for n in range(3):
        await store.save_snapshot("tesla", "jobs:x", {"total": n})
    later = datetime.now(UTC) + timedelta(days=400)
    assert (await store.prune(later))["snapshots"] == 2
    assert await store.last_snapshot("tesla", "jobs:x") == {"total": 2}
    await store.unsubscribe("google:jane", "tesla")
    assert (await store.prune(later))["companies"] == 1  # no one tracks it any more
    assert await store.company("tesla") is None


# ------------------------------------------------------------------ the jobs
class FakeSnapshots:
    """A Snapshotter whose sources answer from a dict (or fail)."""

    def __init__(self, answers: dict[str, Any]) -> None:
        self.answers = answers
        self.data = None
        self.taken: list[str] = []

    async def take(self, probe: Probe) -> dict[str, Any]:
        self.taken.append(probe.key)
        answer = self.answers[probe.key]
        if isinstance(answer, Exception):
            raise answer
        return answer  # type: ignore[no-any-return]


async def test_a_check_takes_a_baseline_then_finds_changes(store: SignalStore, monkeypatch: pytest.MonkeyPatch) -> None:
    async def no_discovery(data: Any, name: str, website: str | None, probes: list[Probe]) -> list[Probe]:
        return probes

    monkeypatch.setattr(jobs, "discover", no_discovery)
    jobs_probe = Probe(source="jobs", arg="greenhouse:tesla", label="board")
    news = Probe(source="news", arg="Tesla", label="News")
    await store.add_company("tesla", "Tesla", "tesla.com", [jobs_probe, news])
    await store.subscribe("google:jane", "tesla")
    snaps = FakeSnapshots({jobs_probe.key: {"total": 100, "teams": {}}, news.key: SourceUnavailable("No news.")})
    ctx = {"signals": store, "snapshotter": snaps}
    assert await jobs.check_company(ctx, "tesla") == 0  # the baseline
    checks = {c.source: c for c in await store.checks("tesla")}
    assert checks["news"].last_error == "No news."
    assert checks["news"].next_at - datetime.now(UTC) < timedelta(hours=7)  # tried again in 6 hours
    assert checks["jobs"].next_at - datetime.now(UTC) > timedelta(hours=23)  # a day on
    assert (await store.company("tesla")).discovered_at is not None  # type: ignore[union-attr]

    snaps.answers[jobs_probe.key] = {"total": 150, "teams": {}}
    await store.mark_checked("tesla", "jobs", datetime.now(UTC) - timedelta(seconds=1))  # due again
    assert await jobs.check_company(ctx, "tesla") == 1
    [signal] = await store.feed(["tesla"])
    assert signal.title == "Open roles up 50%: 100 → 150"


async def test_untracked_companies_arent_checked(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [Probe(source="news", arg="Tesla", label="News")])
    snaps = FakeSnapshots({})
    assert await jobs.check_company({"signals": store, "snapshotter": snaps}, "tesla") == 0
    assert snaps.taken == []


async def test_the_schedule_queues_due_companies_on_the_signals_queue(store: SignalStore) -> None:
    await store.add_company("tesla", "Tesla", None, [Probe(source="news", arg="Tesla", label="News")])
    await store.subscribe("google:jane", "tesla")

    class Pool:
        def __init__(self) -> None:
            self.queued: list[tuple[str, str, str]] = []

        async def enqueue_job(self, name: str, key: str, _queue_name: str, _job_id: str) -> None:
            self.queued.append((name, key, _queue_name))

    pool = Pool()
    assert await jobs.schedule_checks({"signals": store, "redis": pool}) == 1
    assert pool.queued == [("check_company", "tesla", SIGNALS_QUEUE)]


# ------------------------------------------------------------------ snapshots
def snapshotter(handler: Any) -> Snapshotter:
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return Snapshotter(DataSources(make_settings(), client))


def js(data: Any) -> httpx.Response:
    return httpx.Response(200, content=json.dumps(data).encode(), headers={"content-type": "application/json"})


async def test_the_sec_snapshot_lists_filings_with_their_items() -> None:
    def sec(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/submissions/CIK0001318605.json"
        return js(
            {
                "name": "Tesla, Inc.",
                "filings": {
                    "recent": {
                        "form": ["8-K", "4", "10-Q"],
                        "accessionNumber": ["0001-26-1", "0001-26-2", "0001-26-3"],
                        "filingDate": ["2026-12-02", "2026-12-01", "2026-10-23"],
                        "primaryDocument": ["a.htm", "b.xml", "c.htm"],
                        "items": ["5.02,9.01", "", ""],
                    }
                },
            }
        )

    snap = await snapshotter(sec).take(Probe(source="filings", arg="1318605", label="SEC"))
    assert snap["name"] == "Tesla, Inc."
    assert [(f["form"], f["items"]) for f in snap["filings"]] == [("8-K", ["5.02"]), ("10-Q", [])]  # no Form 4
    assert snap["filings"][0]["url"] == "https://www.sec.gov/Archives/edgar/data/1318605/0001261/a.htm"


async def test_the_app_store_snapshot_has_the_version_and_recent_reviews() -> None:
    def itunes(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/lookup":
            return js(
                {
                    "results": [
                        {
                            "trackName": "Notion",
                            "version": "4.2",
                            "currentVersionReleaseDate": "2026-12-01T08:00:00Z",
                            "releaseNotes": "Faster   sync.",
                            "averageUserRating": 4.81,
                            "userRatingCount": 9000,
                            "trackViewUrl": "https://apps.apple.com/us/app/notion/id1?uo=4",
                        }
                    ]
                }
            )
        return js({"feed": {"entry": [{"im:rating": {"label": "5"}}, {"im:rating": {"label": "2"}}]}})

    snap = await snapshotter(itunes).take(Probe(source="apps", arg="1", label="App"))
    assert snap == {
        "name": "Notion",
        "url": "https://apps.apple.com/us/app/notion/id1",
        "version": "4.2",
        "released": "2026-12-01",
        "notes": "Faster sync.",
        "rating": 4.81,
        "ratings": 9000,
        "recent": 3.5,
        "recent_count": 2,
    }


# ------------------------------------------------------------------ the API
async def pro(app: FastAPI, account: str = "google:jane") -> None:
    await BillingStore(access_of(app)).set_plan(account, plan="pro", source="admin", status="active")


async def test_tracking_is_a_pro_feature_from_a_report_you_can_open(app: FastAPI) -> None:
    await app.state.store.save_report(nvidia_report())
    await access_of(app).grant("google:jane", "nvidia")
    async with person(app) as jane:
        body = {"report": "nvidia", "company": "NVIDIA"}
        assert (await jane.put("/api/tracked", json=body)).status_code == 403  # Starter
        await pro(app)
        tracked = (await jane.put("/api/tracked", json=body)).json()
        assert tracked["key"] == "nvidia" and tracked["website"] == "nvidia.com"
        assert {p["source"] for p in tracked["probes"]} >= {"filings", "jobs", "apps", "github", "news"}
        assert app.state.queue.signal_checks == ["nvidia"]  # its first check, straight away
        rival = (await jane.put("/api/tracked", json={"report": "nvidia", "company": "amd"})).json()
        assert rival["name"] == "AMD" and [p["source"] for p in rival["probes"]] == ["jobs", "news"]
        missing = await jane.put("/api/tracked", json={"report": "nvidia", "company": "Qualcomm"})
        assert missing.status_code == 404 and "doesn't profile" in missing.json()["detail"]
        assert [t["key"] for t in (await jane.get("/api/tracked")).json()] == ["nvidia", "amd"]
    async with person(app, "bob") as bob:  # not his report
        await pro(app, "google:bob")
        assert (await bob.put("/api/tracked", json={"report": "nvidia", "company": "NVIDIA"})).status_code == 404
        assert (await bob.get("/api/tracked")).json() == []


async def test_the_plan_limits_tracked_companies(app: FastAPI) -> None:
    app.state.settings.pro_tracked = 1
    await pro(app)
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        assert (await jane.put("/api/tracked", json={"report": "nvidia", "company": "NVIDIA"})).status_code == 200
        full = await jane.put("/api/tracked", json={"report": "nvidia", "company": "AMD"})
        assert full.status_code == 409 and "tracking 1 companies" in full.json()["detail"]
        again = await jane.put("/api/tracked", json={"report": "nvidia", "company": "NVIDIA"})
        assert again.status_code == 200  # already tracked: fine
        assert (await jane.delete("/api/tracked/nvidia")).status_code == 204
        assert (await jane.delete("/api/tracked/nvidia")).status_code == 404


async def test_two_requests_for_the_last_place_take_one(app: FastAPI) -> None:
    import asyncio

    app.state.settings.pro_tracked = 1
    await pro(app)
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        got = await asyncio.gather(
            jane.put("/api/tracked", json={"report": "nvidia", "company": "NVIDIA"}),
            jane.put("/api/tracked", json={"report": "nvidia", "company": "AMD"}),
        )
        assert sorted(r.status_code for r in got) == [200, 409]
        assert len((await jane.get("/api/tracked")).json()) == 1


async def test_the_tracked_list_is_a_few_queries_however_long(app: FastAPI) -> None:
    store = SignalStore(app.state.settings.signals_db)
    for n in range(200):  # the Enterprise default
        await store.add_company(f"c{n}", f"C{n}", None, [probe("jobs")])
        await store.subscribe("google:jane", f"c{n}")
    from app.signals.api import _tracked

    calls = 0
    real = store._run

    async def counting(work: Any) -> Any:
        nonlocal calls
        calls += 1
        return await real(work)

    store._run = counting  # type: ignore[method-assign]
    listed = await _tracked(store, ["google:jane"])
    assert len(listed) == 200 and calls == 3  # tracked_by, companies, checks_of
    assert listed[0].checks and listed[0].checks[0].source == "jobs"


async def test_the_feed_shows_your_companies_signals(app: FastAPI) -> None:
    await pro(app)
    await own_reports(app, "google:jane", "NVIDIA")
    async with person(app) as jane:
        await jane.put("/api/tracked", json={"report": "nvidia", "company": "NVIDIA"})
        await jane.put("/api/tracked", json={"report": "nvidia", "company": "AMD"})
        store = SignalStore(app.state.settings.signals_db)
        await store.add_signals("nvidia", [event("a", 4, "2026-12-02"), event("b", 1, "2026-12-03")])
        await store.add_signals("amd", [event("c", 3, "2026-12-01")])
        await store.add_signals("someone-else", [event("d", 5)])
        feed = (await jane.get("/api/signals")).json()
        assert feed["tracked"] == 2 and [s["title"] for s in feed["signals"]] == ["Story a", "Story c"]
        only = (await jane.get("/api/signals", params={"company": "amd", "min_score": 1})).json()
        assert [s["company"] for s in only["signals"]] == ["AMD"]
    async with person(app, "bob") as bob:  # on Starter: signals are a paid feature
        refused = await bob.get("/api/signals")
        assert refused.status_code == 403 and "Pro plan" in refused.json()["detail"]
        for path in ("/api/tracked", "/api/signals/settings", "/api/reports/nvidia/signals"):
            assert (await bob.get(path)).status_code == 403, path


async def test_signals_need_somewhere_to_live(app: FastAPI) -> None:
    app.state.settings.archive_path = None
    await pro(app)
    async with person(app) as jane:
        assert (await jane.get("/api/signals")).status_code == 404


def test_fake_arq_is_still_importable() -> None:  # the shared fixtures this file borrows
    assert FakeArq is not None


async def test_same_name_different_websites_keep_separate_signals(store: SignalStore) -> None:
    from app.signals.probes import company_key

    assert company_key("東京") != company_key("上海")
    assert company_key("abc" * 40 + "a") != company_key("abc" * 40 + "b")
    first = await store.add_company("acme", "Acme", "acme.com", [], report_slug="original")
    second = await store.add_company("acme", "Acme", "acme.org", [], report_slug="second")
    assert first.key != second.key
    assert await store.resolve_key("acme", "acme.org") == second.key
    assert (await store.company(first.key)).report_slug == "original"
