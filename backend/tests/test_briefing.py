"""The front page's briefing and ticker (app/briefing.py): stories from every report but Team and
Enterprise customers' own, the lead with a large picture, figures and short headlines in the
ticker, signals on paid plans only, and opening a story's report at no cost."""

# ruff: noqa: F811  (the `app` fixture comes from test_billing, and tests take it by name)

from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import FastAPI

from app.admin_reports import record_owner
from app.archive import ReportArchive
from app.billing import BillingStore
from app.briefing import CHECKED, PRIVATE, SHARED, figures, mark_private
from app.news_images import image_key
from app.news_meta import NewsMeta, meta_key
from app.schemas import DataRow, Report, Source, SourceData
from app.signals.store import SignalStore
from tests.fakes import sample_report
from tests.test_access import client
from tests.test_billing import access_of, app, person, stripe_api  # noqa: F401
from tests.test_signals import event, pro


def report_with_news(company: str, articles: list[tuple[str, str, str, str]], hours_ago: int = 0) -> Report:
    """A report about `company` with news articles (url, title, day, about-company) and SEC figures."""
    report = sample_report(company, generated_at=datetime.now(UTC) - timedelta(hours=hours_ago))
    for url, title, day, about in articles:
        report.sources.append(
            Source(
                id=len(report.sources) + 1,
                title=title,
                url=url,
                domain="news.example",
                data=SourceData(provider="News", company=about, rows=[DataRow(label=day, value="news.example")]),
            )
        )
    report.sources.append(
        Source(
            id=len(report.sources) + 1,
            title=f"{company}: financials",
            url=f"https://www.sec.gov/{company}",
            domain="sec.gov",
            data=SourceData(
                provider="SEC EDGAR",
                company=company,
                rows=[
                    DataRow(label="Revenue", value="FY2024 $391.04B · FY2025 $416.16B · FY2026 $478.83B"),
                    DataRow(label="Net income", value="FY2026 $112.01B"),  # one year only: no change shown
                ],
            ),
        )
    )
    return report


async def picture(app: FastAPI, url: str, large: bool = False) -> None:
    await app.state.store.redis.set(image_key(url, large=large), "image/jpeg|SlBFRw==")


async def setup(app: FastAPI) -> None:
    store = app.state.store
    acme = report_with_news(
        "Acme",
        [
            (
                "https://news.example/acme-opens-a-plant-2026",
                "Acme opens a plant in Ohio - Daily News",
                "2026-12-04",
                "Acme",
            ),
            ("https://news.example/acme-cuts-prices-2026", "Acme cuts prices", "2026-12-05", "Acme"),
            ("https://news.example/acme-hires-chief-2026", "Acme hires a new chief", "2026-12-03", "Acme"),
            ("https://news.example/rival-wins-deal-2026", "Rival wins a big deal", "2026-12-02", "Rival"),
            ("https://news.example/blog", "Blog | Acme", "2026-12-06", "Acme"),  # an index page: left out
        ],
    )
    secret = report_with_news(
        "Secret Co", [("https://news.example/secret-launch-2026", "Secret Co launches", "2026-12-06", "Secret Co")]
    )
    await store.save_report(acme)
    await store.save_report(secret)
    await store.redis.sadd(PRIVATE, "secret-co")  # only a Team customer asked for it
    await store.redis.sadd(CHECKED, "acme", "secret-co")  # the worker checked both when it saved them
    await picture(app, "https://news.example/acme-opens-a-plant-2026")
    await picture(app, "https://news.example/acme-opens-a-plant-2026", large=True)
    await picture(app, "https://news.example/acme-cuts-prices-2026")
    meta = NewsMeta(summary="Acme will build its second plant near Columbus.", short="Acme opens Ohio plant")
    await store.redis.set(meta_key("https://news.example/acme-opens-a-plant-2026"), meta.model_dump_json())


async def test_builds_the_front_page_from_every_report_but_private_ones(app: FastAPI) -> None:
    await setup(app)
    async with person(app) as jane:
        got = (await jane.get("/api/briefing")).json()
    # The lead: the newest article with a large picture (not the newest article overall).
    lead = got["lead"]
    # (without the outlet's name its site added: the page shows the outlet beside it)
    assert lead["title"] == "Acme opens a plant in Ohio" and lead["large"] and lead["image"]
    assert lead["summary"] == "Acme will build its second plant near Columbus." and lead["slug"] == "acme"
    # Then pictures first, newest first; at most two from one report (the lead counts: the Rival
    # story is in Acme's report too); no index page.
    assert [s["title"] for s in got["stories"]] == ["Acme cuts prices"]
    everything = [lead["title"], *(s["title"] for s in got["stories"])]
    assert "Secret Co launches" not in everything and "Blog | Acme" not in everything
    assert got["story_count"] == 4 and got["companies"] == 2  # the index page and Secret Co's aren't counted
    # The ticker: figures with their change (only where the source gives two years), short headlines.
    ticker = got["ticker"]
    revenue = next(t for t in ticker if t["text"] == "Revenue FY2026")
    assert revenue == {
        "kind": "figure",
        "company": "Acme",
        "text": "Revenue FY2026",
        "value": "$478.83B",
        "change": "+15.1%",
        "up": True,
        "slug": "acme",
        "url": None,  # a figure opens its report; only headlines open an article
    }
    assert not any(t["text"].startswith("Net income") for t in ticker)
    plant = next(t for t in ticker if t["kind"] == "news" and t["text"] == "Acme opens Ohio plant")  # stored short one
    assert plant["url"] == "https://news.example/acme-opens-a-plant-2026"  # a headline opens its article
    assert any(t["kind"] == "news" and t["text"] == "Acme cuts prices" for t in ticker)  # none stored: by rule
    assert not any("Secret" in t["company"] for t in ticker)
    kinds = [h["kind"] for h in got["highlights"]]
    assert kinds[:2] == ["headline", "growth"]


async def test_starter_gets_a_locked_signals_teaser_and_no_paid_risks(app: FastAPI) -> None:
    await setup(app)
    async with person(app) as jane:  # Starter
        got = (await jane.get("/api/briefing")).json()
    assert got["signals"] is None and got["signals_teaser"] == 0
    assert "risk" not in [h["kind"] for h in got["highlights"]]  # risks are part of the paid report
    await app.state.store.set_featured("acme", True)
    await app.state.store.redis.delete(SHARED)
    async with person(app) as jane:
        got = (await jane.get("/api/briefing")).json()
    assert "risk" in [h["kind"] for h in got["highlights"]]  # a featured sample's risks are shown in full anyway


async def test_a_paid_plan_gets_its_latest_signals(app: FastAPI) -> None:
    await setup(app)
    await pro(app)
    store = SignalStore(app.state.settings.signals_db)
    await store.add_company("acme", "Acme", None, [])
    await store.subscribe("google:jane", "acme")
    await store.add_signals("acme", [event("a", 4, "2026-12-05"), event("b", 1, "2026-12-04")])
    async with person(app) as jane:
        got = (await jane.get("/api/briefing")).json()
    assert got["signals_teaser"] is None
    assert [(s["title"], s["score"]) for s in got["signals"]] == [("Story a", 4)]  # scored 2 and up
    assert any(t["kind"] == "signal" and t["text"] == "Story a" for t in got["ticker"])
    assert "risk" in [h["kind"] for h in got["highlights"]]


async def test_opening_a_story_adds_its_report_for_one_report(app: FastAPI) -> None:
    """As if she'd typed its website: the report becomes hers for one report from her allowance
    (Starter's 2, for life); again, nothing; with none left, 402 and the plans."""
    from app.billing import TOTAL

    await setup(app)
    billing = BillingStore(access_of(app))
    async with person(app) as jane:
        assert (await jane.get("/api/reports/acme")).status_code == 404  # not hers yet
        opened = await jane.post("/api/briefing/open/acme")
        assert opened.status_code == 200 and opened.json() == {"slug": "acme"}
        assert (await jane.get("/api/reports/acme")).status_code == 200
        assert await billing.used("google:jane", TOTAL) == 100
        assert (await jane.post("/api/briefing/open/acme")).status_code == 200  # hers already
        assert await billing.used("google:jane", TOTAL) == 100
        assert (await jane.post("/api/briefing/open/secret-co")).status_code == 404  # private: not offered
        assert (await jane.post("/api/briefing/open/nothing")).status_code == 404
    async with person(app, "sam") as sam:
        await access_of(app).redis.set(f"compete:access:usage:google:sam:{TOTAL}", 200)  # both reports' credits used
        refused = await sam.post("/api/briefing/open/acme")
        assert refused.status_code == 402 and "Upgrade to Pro" in refused.json()["detail"]
        assert (await sam.get("/api/reports/acme")).status_code == 404


async def test_only_signed_in_people_get_the_briefing(app: FastAPI) -> None:
    async with client(app) as stranger:
        assert (await stranger.get("/api/briefing")).status_code == 401
        assert (await stranger.get("/api/briefing/stories")).status_code == 401


async def test_every_story_is_listed_newest_first_not_just_the_top_ones(app: FastAPI) -> None:
    await setup(app)
    async with person(app) as jane:
        front = (await jane.get("/api/briefing")).json()
        every = (await jane.get("/api/briefing/stories")).json()
    titles = [s["title"] for s in every["stories"]]
    # all four of Acme's articles (the front page shows two from one company), never the index
    # page, nor the private report's
    assert titles == [
        "Acme cuts prices",
        "Acme opens a plant in Ohio",
        "Acme hires a new chief",
        "Rival wins a big deal",
    ]
    assert every["story_count"] == front["story_count"] == 4 and every["companies"] == front["companies"]
    assert len(front["stories"]) + (1 if front["lead"] else 0) < len(titles)


async def test_reports_only_team_or_enterprise_asked_for_stay_private(app: FastAPI) -> None:
    redis = app.state.store.redis
    billing = BillingStore(access_of(app))
    await billing.set_plan("google:boss", plan="team", source="admin", status="active")
    await billing.set_plan("google:big", plan="enterprise", source="admin", status="active")
    await mark_private(redis, billing, "a", {"google:boss", "google:big"})
    await mark_private(redis, billing, "b", {"google:boss", "google:jane"})  # someone on Starter asked too
    await mark_private(redis, billing, "c", set())  # the admin's, or from before accounts
    assert await redis.smembers(PRIVATE) == {"a"}
    await billing.set_plan("google:jane", plan="team", source="admin", status="active")
    await mark_private(redis, billing, "b", {"google:boss", "google:jane"})  # regenerated: now private
    assert await redis.smembers(PRIVATE) == {"a", "b"}


async def test_every_paid_plans_research_is_private_but_the_admins_and_an_owner_may_show_it(app: FastAPI) -> None:
    from app.briefing import SHOWN
    from tests.test_access import ADMIN_EMAIL

    redis = app.state.store.redis
    access = access_of(app)
    billing = BillingStore(access)
    await billing.set_plan("google:pro", plan="pro", source="admin", status="active")
    await mark_private(redis, billing, "acme", {"google:pro"})
    assert await redis.sismember(PRIVATE, "acme")  # Pro too, now: a paying customer's research is theirs
    await access.save_person("9000", ADMIN_EMAIL, "The Boss")
    await billing.set_plan("google:9000", plan="pro", source="admin", status="active")
    await mark_private(redis, billing, "site-research", {"google:9000"})
    assert not await redis.sismember(PRIVATE, "site-research")  # the admin's own reports are the site's

    await setup(app)  # acme's news, on the front page unless private
    await redis.sadd(PRIVATE, "acme")
    await access.add_report("google:pro", "acme", (await app.state.store.get_report("acme")).generated_at)
    async with person(app) as jane:  # not hers: off her front page, and she can't change that
        assert [s["company"] for s in (await jane.get("/api/briefing/stories")).json()["stories"]] == []
        state = (await jane.get("/api/reports/acme/front-page")).json()
        assert state == {"private": True, "shown": False, "can_change": False}
        assert (await jane.put("/api/reports/acme/front-page", json={"shown": True})).status_code == 403
    async with person(app, "pro") as owner:  # the account that made it chooses to show it
        shown = await owner.put("/api/reports/acme/front-page", json={"shown": True})
        assert shown.json() == {"private": True, "shown": True, "can_change": True}
    assert await redis.sismember(SHOWN, "acme")
    async with person(app) as jane:
        assert len((await jane.get("/api/briefing/stories")).json()["stories"]) == 4


def test_figures_come_only_from_what_the_source_gives() -> None:
    report = report_with_news("Acme", [])
    report.sources.append(
        Source(
            id=99,
            title="App",
            url="https://apps.apple.com/x",
            domain="apps.apple.com",
            data=SourceData(
                provider="App Store",
                company="Acme",
                rows=[
                    DataRow(label="App Store rating", value="4.5 of 5 (412,628 ratings)"),
                    DataRow(label="Price", value="Free"),
                ],
            ),
        )
    )
    found: list[Any] = [(item.text, item.value, item.change) for item, _ in figures(report)]
    assert found == [("Revenue FY2026", "$478.83B", "+15.1%"), ("App Store", "4.5★ (412,628)", None)]


async def test_an_unchecked_report_is_checked_before_it_can_appear(app: FastAPI) -> None:
    """A report from before the briefing (or whose check failed) shows only once its archived
    creator's plan is known: an Enterprise customer's never appears, even once."""
    store = app.state.store
    billing = BillingStore(access_of(app))
    await billing.set_plan("google:big", plan="enterprise", source="admin", status="active")
    archive = ReportArchive(app.state.settings.archive_path)
    theirs = report_with_news(
        "Their Co", [("https://news.example/their-news-2026", "Their Co news", "2026-12-06", "Their Co")]
    )
    ours = report_with_news("Our Co", [("https://news.example/our-news-2026", "Our Co news", "2026-12-05", "Our Co")])
    for report, owner in ((theirs, "google:big"), (ours, "google:jane")):
        await store.save_report(report)
        assert await archive.add(report)
        version = await archive.version_id(report)
        assert version is not None
        await record_owner(store.redis, version, owner)
    async with person(app) as jane:
        got = (await jane.get("/api/briefing")).json()
    titles = [s["title"] for s in ([got["lead"]] if got["lead"] else []) + got["stories"]]
    assert titles == ["Our Co news"]
    assert await store.redis.smembers(PRIVATE) == {"their-co"}
    assert await store.redis.smembers(CHECKED) == {"their-co", "our-co"}


async def test_a_featured_report_is_shown_even_if_its_creator_is_on_enterprise(app: FastAPI) -> None:
    store = app.state.store
    sample = report_with_news(
        "Sample Co", [("https://news.example/sample-news-2026", "Sample Co news", "2026-12-06", "Sample Co")]
    )
    await store.save_report(sample)
    await store.redis.sadd(PRIVATE, "sample-co")
    await store.redis.sadd(CHECKED, "sample-co")
    async with person(app) as jane:
        assert (await jane.get("/api/briefing")).json()["story_count"] == 0  # private: not shown
    await store.set_featured("sample-co", True)  # the admin made it a public sample
    await store.redis.delete(SHARED)
    async with person(app) as jane:
        got = (await jane.get("/api/briefing")).json()
    assert got["story_count"] == 1 and (got["lead"] or got["stories"][0])["title"] == "Sample Co news"


async def test_the_ticker_and_stories_mix_every_report(app: FastAPI) -> None:
    store = app.state.store
    names = ["Alpha", "Bravo", "Charlie"]
    for n, name in enumerate(names):
        articles = [
            (f"https://news.example/{name.lower()}-story-{i}-2026", f"{name} story {i}", f"2026-12-0{5 - i}", name)
            for i in range(4)
        ]
        await store.save_report(report_with_news(name, articles, hours_ago=n))
        await store.redis.sadd(CHECKED, name.lower())
        for url, *_ in articles:
            await picture(app, url)
    async with person(app) as jane:
        got = (await jane.get("/api/briefing")).json()
    shown = [got["lead"], *got["stories"]]
    from collections import Counter

    assert max(Counter(s["slug"] for s in shown).values()) <= 2 and len({s["slug"] for s in shown}) == 3
    news = [t for t in got["ticker"] if t["kind"] == "news"]
    figures_ = [t for t in got["ticker"] if t["kind"] == "figure"]
    assert [t["slug"] for t in news[:3]] == ["alpha", "bravo", "charlie"]  # in turn, not one report's
    assert [t["slug"] for t in figures_[:3]] == ["alpha", "bravo", "charlie"]
    assert got["ticker"][0]["kind"] == "figure" and got["ticker"][1]["kind"] == "news"  # alternating


async def test_all_stories_include_the_articles_written_from_reports_by_date(app: FastAPI) -> None:
    from app.articles import ArticleDraft, write_article
    from tests.fakes import FakeLLM, fake_services

    await setup(app)
    draft = ArticleDraft(
        headline="Acme's new plant puts rivals on notice",
        dek="Why it matters.",
        paragraphs=["Acme is expanding, the analysis says."],
        image_scene="A factory floor",
        image_alt="A factory floor",
    )

    async def no_picture(scene: str) -> bytes | None:
        return None

    ctx = {
        "store": app.state.store,
        "services": fake_services(FakeLLM({ArticleDraft: [draft]})),
        "settings": app.state.settings,
        "image_maker": no_picture,
    }
    assert await write_article(ctx, "acme")
    async with person(app) as jane:
        every = (await jane.get("/api/briefing/stories")).json()
        front = (await jane.get("/api/briefing")).json()
    first = every["stories"][0]
    # written today: newer than every news story, and it opens its page on the site
    assert first["kind"] == "article" and first["title"] == draft.headline
    assert first["url"] == "/r/acme/article" and first["outlet"] == "Compete" and first["image"] is False
    days = [s["day"] for s in every["stories"]]
    assert days == sorted(days, reverse=True)
    assert every["story_count"] == front["story_count"] == 5
    assert all(s["kind"] == "news" for s in front["stories"])  # never among the top stories


async def test_the_top_stories_lead_with_your_market(app: FastAPI) -> None:
    await setup(app)
    beta = report_with_news(
        "Beta",
        [
            ("https://news.example/beta-launch-2026", "Beta launches a new line", "2026-12-06", "Beta"),
            ("https://news.example/beta-hires-2026", "Beta hires a chief", "2026-12-06", "Beta"),
        ],
    )
    await app.state.store.save_report(beta)
    await app.state.store.redis.sadd(CHECKED, "beta")
    async with person(app) as jane:
        plain = (await jane.get("/api/briefing")).json()
        assert plain["personal"] is False
        await access_of(app).grant("google:jane", "acme")  # her report: her market
        await app.state.store.redis.delete(SHARED)
        mine = (await jane.get("/api/briefing")).json()
    assert mine["personal"] is True
    firsts = [s["company"] for s in mine["stories"][:2]]
    assert firsts == ["Acme", "Acme"]  # hers first (at most two from one company), then the rest
    assert len(mine["stories"]) <= 4


async def test_replacement_clears_previous_visibility_and_creator(app: FastAPI) -> None:
    from app.briefing import SHOWN
    from tests.fakes import sample_report

    store = app.state.store
    first = sample_report("Acme")
    await store.save_report(first)
    await app.state.access.add_report("google:jane", "acme", first.generated_at)
    await store.redis.sadd(SHOWN, "acme")
    await store.redis.set(SHARED, "old")
    newer = sample_report("Acme")
    await store.save_report(newer, pending_privacy=True)
    assert not await store.redis.get(SHARED) and not await store.redis.sismember(SHOWN, "acme")
    await mark_private(store.redis, BillingStore(app.state.access), "acme", set(), report=first)
    assert await store.redis.sismember(PRIVATE, "acme")
    async with person(app) as jane:
        assert (await jane.put("/api/reports/acme/front-page", json={"shown": True})).status_code == 403
