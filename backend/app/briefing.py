"""The signed-in front page's briefing, and the ticker under the site's header.

    GET  /api/briefing/stories      every story, newest first (the front page's "N stories")
    GET  /api/briefing              the lead story, top stories, report highlights, the ticker,
                                    and the viewer's signals (or, on Starter, a locked teaser)
    POST /api/briefing/open/{slug}  adds a story's report to the viewer's reports, then opens it

Stories are the news articles in the reports the site serves (app/pipeline/datasources.py
news, with their thumbnails from app/news_images.py and summaries and short headlines from
app/news_meta.py), from every report except those asked for only by paid accounts (PRIVATE,
kept by the worker): a paying customer's research stays theirs by default, unless its owner
shows it on the front page (SHOWN, PUT /api/reports/{slug}/front-page) or the admin featured it
(a featured report is a public sample anyway). Index pages
and stock-quote pages are left out (news_images.is_article). The lead is the newest article
with a large picture; then the top stories, at most PER_COMPANY from one company and
PER_REPORT from one report (a report's news includes its rivals', so one report could fill the
page). A story opens its article in a new tab; its report is a link of its own. Highlights:
the newest report's headline, the biggest revenue growth in a report's SEC figures, the
biggest score change since a company's previous version (from the archive), and a high
risk (on Starter, only from a featured report: risks are part of the paid report). The ticker
mixes figures from the reports' structured sources and shortened headlines, taken in turn from
each report (never one report's numbers), and, on a paid plan, the viewer's latest signals.

Everything but the signals is the same for everyone, so it's built once and cached for
CACHE_SECONDS. Opening a story's report works like typing its website: an already researched
report joins the account without a new run, for one report from its allowance (app/reports.py),
unless the account (or its team) has it already or it's a featured sample.

A report is shown only once it has been checked: the worker checks each new one; any other
(from before the briefing, or saved while the check failed) is checked when the briefing is
next built, from who the archive says created it. So a Team or Enterprise customer's report
never appears, even for a moment, before its privacy is known.

Keys (under `compete:`):
  briefing:private    slugs whose reports only Team or Enterprise accounts asked for
  briefing:checked    slugs whose privacy has been decided (private or not)
  briefing:shared:v4  the shared part, cached (the version changes with its shape)
"""

import asyncio
import logging
import re
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.access import account_of, session_of
from app.billing import BillingStore
from app.news_images import image_key, is_article
from app.news_meta import NewsMeta, shorten_by_rule, stored_meta, without_outlet
from app.pipeline.datasources import NEWS_PROVIDER
from app.reports import NOT_AVAILABLE
from app.schemas import Report
from app.store import PREFIX

log = logging.getLogger("compete.briefing")

KEY = f"{PREFIX}briefing:"
PRIVATE = f"{KEY}private"
CHECKED = f"{KEY}checked"
SHOWN = f"{KEY}shown"  # private reports their owner chose to show on the front page anyway
PRIVACY_RULE = f"{KEY}privacy_rule"  # which rule CHECKED was decided by: a new one re-checks every report
RULE = "paid-v1"
SHARED = f"{KEY}shared:v4"
CACHE_SECONDS = 600
TOP_STORIES = 4
PER_COMPANY = 2
PER_REPORT = 2  # stories from one report: a report about NVIDIA has news about its rivals too
FIGURES_PER_REPORT = 3  # in the ticker, taken in turn from each report
NEWS_PER_REPORT = 2
TICKER_NEWS = 8
TICKER_FIGURES = 12
SIGNALS_SHOWN = 5
TEASER_DAYS = 7
PRIVATE_PLANS = ("pro", "team", "enterprise", "executive")  # every paid plan: private by default


class Story(BaseModel):
    slug: str  # the report it's in
    report: str  # that report's company
    company: str  # whose news it is: the report's company or one of its rivals
    title: str
    short: str  # the headline shortened, for the ticker
    summary: str | None
    outlet: str
    day: str  # YYYY-MM-DD
    url: str  # the article itself
    image: bool  # a thumbnail is stored (GET /api/news-image?url=)
    large: bool  # a large copy too (&size=large)
    # "article": one written from a report (app/articles.py): `url` is its page on the site, its
    # picture is GET /api/reports/{slug}/article/image, `day` is when it was written. Only in
    # all_stories (All Stories), never the top stories or the ticker.
    kind: Literal["news", "article"] = "news"


class TickerItem(BaseModel):
    kind: Literal["figure", "news", "signal"]
    company: str
    text: str  # "Revenue FY2026", a short headline, a signal's title
    value: str | None = None  # "$478.83B"
    change: str | None = None  # "+15.1%", "+2"
    up: bool | None = None  # the change's direction
    slug: str | None = None  # the report a figure opens (signals open the Signals page)
    url: str | None = None  # the article a headline opens, in a new tab


class Highlight(BaseModel):
    kind: Literal["headline", "growth", "score", "risk"]
    slug: str
    company: str
    title: str
    detail: str | None = None
    value: str | None = None
    change: str | None = None
    up: bool | None = None


class BriefSignal(BaseModel):
    company: str
    title: str
    score: int
    source: str
    day: str | None
    url: str | None


class LeadArticle(BaseModel):
    """The front page's lead: the newest article written from a report (app/articles.py)."""

    slug: str
    company: str
    sector: str
    headline: str
    dek: str
    image: bool
    image_alt: str
    written_at: datetime


class Shared(BaseModel):
    """The part of the briefing that's the same for everyone (cached)."""

    generated_at: datetime
    article: LeadArticle | None = None  # when there is one, it leads instead of `lead`
    lead: Story | None
    stories: list[Story]
    highlights: list[Highlight]
    ticker: list[TickerItem]
    story_count: int
    companies: int
    openable: list[str]  # slugs a story, figure or highlight may open
    featured: list[str]
    all_stories: list[Story] = []  # every story, newest first (GET /api/briefing/stories)


class Briefing(BaseModel):
    generated_at: datetime
    personal: bool = False  # the top stories lead with the viewer's market (their reports, their company)
    article: LeadArticle | None = None
    lead: Story | None
    stories: list[Story]
    highlights: list[Highlight]
    ticker: list[TickerItem]
    story_count: int
    companies: int
    signals: list[BriefSignal] | None  # None: not on the viewer's plan
    signals_teaser: int | None  # on Starter: the featured companies' signals this week


# ------------------------------------------------------------------ who may see a report here
async def mark_private(
    redis: Any, billing: BillingStore, slug: str, accounts: set[str], *, report: Report | None = None
) -> None:
    """Called by the worker when a report is saved: its stories stay off everyone else's front
    page when every account that asked for it is on a paid plan (until its owner shows it).
    The admin's own reports are the site's research, so they never count as private."""
    admins = billing.settings.admin_addresses
    people = []
    for a in accounts:
        found = await billing.access.address_of(a)
        if not (found and found[0].lower() in admins):
            people.append(a)
    plans = [(await billing.state(a)).plan for a in people]
    async with redis.pipeline() as pipe:
        if report is not None:
            from app.store import Store

            key = Store._report_key(slug)
            await pipe.watch(key)
            current = await pipe.get(key)
            if not current or Report.model_validate_json(current).generated_at != report.generated_at:
                return
        pipe.multi()
        if plans and all(p in PRIVATE_PLANS for p in plans):
            pipe.sadd(PRIVATE, slug)
        else:
            pipe.srem(PRIVATE, slug)
        pipe.sadd(CHECKED, slug)
        pipe.delete(SHARED)
        await pipe.execute()


async def recheck_privacy(redis: Any) -> bool:
    """At start: when the privacy rule has changed (Team and Enterprise only, then every paid
    plan), every report's privacy is decided again, from its creator, when the front page is
    next built. Returns whether it reset them."""
    if await redis.get(PRIVACY_RULE) == RULE:
        return False
    pipe = redis.pipeline()
    pipe.delete(CHECKED, SHARED)
    pipe.set(PRIVACY_RULE, RULE)
    await pipe.execute()
    return True


async def check_unchecked(redis: Any, billing: BillingStore, reader: Any, reports: list[Report]) -> None:
    """Resolve archived creators. In an account-based app unknown ownership stays private."""
    from app.admin_reports import OWNERS

    checked = await redis.smembers(CHECKED)
    todo = [r for r in reports if r.slug not in checked]
    if not todo:
        return
    owners = await redis.hgetall(OWNERS)
    for report in todo:
        version = await asyncio.to_thread(reader.version_id, report) if reader else None
        owner = owners.get(str(version)) if version is not None else None
        if not owner and (billing.access.required or await redis.sismember(PRIVATE, report.slug)):
            continue
        await mark_private(redis, billing, report.slug, {owner} if owner else set(), report=report)


# ------------------------------------------------------------------ figures
_MONEY = re.compile(r"^FY(\d{4}) \$([\d.]+)([KMBT]?)$")
_SCALE = {"": 1.0, "K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}
_GROWTH_LABELS = ("Revenue", "Operating income", "Net income")


def _years(value: str) -> list[tuple[str, str, float]]:
    """ "FY2024 $391.04B · FY2025 $416.16B · quarter to … $92.28B" -> [(FY2024, $391.04B, 3.9e11), …],
    the fiscal years only."""
    out = []
    for part in value.split(" · "):
        m = _MONEY.match(part.strip())
        if m:
            out.append((f"FY{m[1]}", f"${m[2]}{m[3]}", float(m[2]) * _SCALE[m[3]]))
    return out


def _pct(new: float, old: float) -> tuple[str, bool] | None:
    if old <= 0:
        return None
    change = (new - old) / old * 100
    return f"{change:+.1f}%", change >= 0


def figures(report: Report) -> list[tuple[TickerItem, float | None]]:
    """The ticker's figures from a report's structured sources, each with its growth (for picking
    the biggest): revenue and income year on year (only where the source gives both years),
    the App Store rating, open roles."""
    out: list[tuple[TickerItem, float | None]] = []
    for s in report.sources:
        if not s.data or s.data.provider == NEWS_PROVIDER:
            continue
        company = s.data.company
        for row in s.data.rows:
            if row.label in _GROWTH_LABELS:
                years = _years(row.value)
                if len(years) < 2:
                    continue
                (_, _, old), (year, shown, new) = years[-2], years[-1]
                change = _pct(new, old)
                if change is None:
                    continue
                item = TickerItem(
                    kind="figure",
                    company=company,
                    text=f"{row.label} {year}",
                    value=shown,
                    change=change[0],
                    up=change[1],
                    slug=report.slug,
                )
                out.append((item, (new - old) / old if row.label == "Revenue" else None))
            elif row.label == "App Store rating":
                m = re.match(r"([\d.]+) of 5 \(([\d,]+) ratings?\)", row.value)
                if m:
                    item = TickerItem(
                        kind="figure", company=company, text="App Store", value=f"{m[1]}★ ({m[2]})", slug=report.slug
                    )
                    out.append((item, None))
            elif row.label.startswith("Open roles"):
                item = TickerItem(kind="figure", company=company, text="Open roles", value=row.value, slug=report.slug)
                out.append((item, None))
    return out


# ------------------------------------------------------------------ score changes (the archive)
def _score_moves(archive: str | None, reports: list[Report]) -> list[tuple[Report, str, int, int]]:
    """For each report, its company's biggest score change since its previous archived version:
    (report, dimension, before, now)."""
    if not archive or not Path(archive).exists():
        return []
    out: list[tuple[Report, str, int, int]] = []
    db = sqlite3.connect(f"file:{archive}?mode=ro", uri=True, timeout=30)
    try:
        for report in reports:
            target = next((c for c in report.companies if c.is_target), None)
            if target is None:
                continue
            row = db.execute(
                "SELECT id FROM reports WHERE slug = ? AND generated_at < ? ORDER BY generated_at DESC LIMIT 1",
                (report.slug, report.generated_at.astimezone(UTC).isoformat()),
            ).fetchone()
            if row is None:
                continue
            before = dict(
                db.execute(
                    "SELECT dimension, score FROM scores WHERE report_id = ? AND is_target = 1", (row[0],)
                ).fetchall()
            )
            moves = [(s.dimension, int(before[s.dimension]), s.score) for s in target.scores if s.dimension in before]
            moves = [m for m in moves if m[1] != m[2]]
            if moves:
                dimension, old, new = max(moves, key=lambda m: abs(m[2] - m[1]))
                out.append((report, dimension, old, new))
    finally:
        db.close()
    return out


# ------------------------------------------------------------------ the shared part
def _in_turn(groups: list[list[TickerItem]]) -> list[TickerItem]:
    """One from each group in turn: [[a1, a2], [b1], [c1, c2]] -> [a1, b1, c1, a2, c2]."""
    out: list[TickerItem] = []
    for i in range(max((len(g) for g in groups), default=0)):
        out.extend(g[i] for g in groups if i < len(g))
    return out


def _day(value: str) -> str:
    return value if re.match(r"^\d{4}-\d{2}-\d{2}$", value) else ""


async def build_shared(
    store: Any, archive: str | None, billing: BillingStore | None = None, reader: Any = None
) -> Shared:
    redis = store.redis
    cached = await store.cached_reports()
    if billing is not None:
        await check_unchecked(redis, billing, reader, cached)
    private = await redis.smembers(PRIVATE) - await redis.smembers(SHOWN)  # an owner's choice wins
    checked = await redis.smembers(CHECKED)
    featured: set[str] = set(await redis.smembers(f"{PREFIX}reports:featured"))
    # A featured report is a public sample (on the landing page, open without signing in), so it's
    # shown whoever asked for it; any other appears once checked, and only if it isn't private.
    reports = sorted(
        (r for r in cached if r.slug in featured or (r.slug not in private and r.slug in checked)),
        key=lambda r: r.generated_at,
        reverse=True,
    )
    # Every news article once (a newer version's copy wins), with the report it's in.
    found: dict[str, tuple[Report, Any]] = {}
    for report in reports:
        for s in report.sources:
            if s.data and s.data.provider == NEWS_PROVIDER and s.data.rows and is_article(s.url, s.title):
                found.setdefault(s.url, (report, s))
    urls = list(found)
    meta = await stored_meta(redis, urls)
    small = await redis.mget([image_key(u) for u in urls]) if urls else []
    large = await redis.mget([image_key(u, large=True) for u in urls]) if urls else []
    stories = []
    for url, has_small, has_large in zip(urls, small, large, strict=True):
        report, s = found[url]
        m = meta.get(url, NewsMeta())
        row = s.data.rows[0]
        stories.append(
            Story(
                slug=report.slug,
                report=report.company,
                company=s.data.company,
                title=without_outlet(s.title),
                short=m.short or shorten_by_rule(s.title),
                summary=m.summary,
                outlet=row.value,
                day=_day(row.label),
                url=url,
                image=bool(has_small),
                large=bool(has_large),
            )
        )
    stories.sort(key=lambda st: st.day, reverse=True)  # newest first (stable: report order within a day)

    # The lead: the newest article written from a report shown here; else the newest news story
    # with a picture (which then isn't among the top stories).
    from app.articles import newest as newest_article

    written = await newest_article(store, {r.slug for r in reports})
    article = (
        LeadArticle(
            slug=written.slug,
            company=written.company,
            sector=written.sector,
            headline=written.headline,
            dek=written.dek,
            image=written.image,
            image_alt=written.image_alt,
            written_at=written.written_at,
        )
        if written
        else None
    )
    lead = (
        None
        if article
        else next((st for st in stories if st.large), None) or next((st for st in stories if st.image), None)
    )
    # With pictures first, then the rest, newest first within each (both sorts are stable); at
    # most PER_COMPANY from one company.
    rest = [st for st in stories if st is not lead]
    rest.sort(key=lambda st: not st.image)
    top: list[Story] = []
    per_company: dict[str, int] = {}
    per_report: dict[str, int] = {}
    if lead:
        per_company[lead.company] = per_report[lead.slug] = 1
    for st in rest:
        if per_company.get(st.company, 0) >= PER_COMPANY or per_report.get(st.slug, 0) >= PER_REPORT:
            continue
        top.append(st)
        per_company[st.company] = per_company.get(st.company, 0) + 1
        per_report[st.slug] = per_report.get(st.slug, 0) + 1
        if len(top) == TOP_STORIES:
            break

    # Figures: one of each kind per company (the newest report's).
    seen: set[tuple[str, str]] = set()
    figure_items: list[tuple[TickerItem, float | None]] = []
    for report in reports:
        for item, growth in figures(report):
            key = (item.company.casefold(), item.text.split(" FY")[0])
            if key not in seen:
                seen.add(key)
                figure_items.append((item, growth))

    # The most newsworthy first: revenue, then income, open roles, ratings (stable within each).
    rank = {"Revenue": 0, "Operating income": 1, "Net income": 1, "Open roles": 2, "App Store": 3}
    figure_items.sort(key=lambda fi: rank.get(fi[0].text.split(" FY")[0], 4))

    moves = await asyncio.to_thread(_score_moves, archive, reports)

    highlights: list[Highlight] = []
    if reports:
        newest = reports[0]
        highlights.append(Highlight(kind="headline", slug=newest.slug, company=newest.company, title=newest.headline))
    fastest = max(
        (fi for fi in figure_items if fi[1] is not None and fi[1] > 0), key=lambda fi: fi[1] or 0, default=None
    )
    if fastest:
        item = fastest[0]
        highlights.append(
            Highlight(
                kind="growth",
                slug=item.slug or "",
                company=item.company,
                title=item.text,
                value=item.value,
                change=item.change,
                up=item.up,
                detail="From the company's SEC filings, year on year.",
            )
        )
    if moves:
        report, dimension, old, new = max(moves, key=lambda m: abs(m[3] - m[2]))
        highlights.append(
            Highlight(
                kind="score",
                slug=report.slug,
                company=report.company,
                title=dimension,
                value=f"{old} → {new}",
                change=f"{new - old:+d}",
                up=new > old,
                detail="Out of 10, since its previous report.",
            )
        )
    risky = next(((r, k) for r in reports for k in r.risks if k.severity == "high"), None)
    if risky:
        report, risk = risky
        detail = risk.description if len(risk.description) <= 180 else risk.description[:177].rsplit(" ", 1)[0] + "…"
        highlights.append(
            Highlight(kind="risk", slug=report.slug, company=report.company, title=risk.title, detail=detail)
        )

    # The ticker: a mix from every report, not the newest one's figures. Figures (each report's
    # most newsworthy few, its score change among them) and headlines are each taken in turn
    # from the reports, then the two alternate.
    figs_by_report: dict[str, list[TickerItem]] = {}
    for item, _ in figure_items:
        figs_by_report.setdefault(item.slug or "", []).append(item)
    for report, dimension, old, new in moves:
        figs_by_report.setdefault(report.slug, []).insert(
            1,
            TickerItem(
                kind="figure",
                company=report.company,
                text=f"{dimension} score",
                value=f"{new}/10",
                change=f"{new - old:+d}",
                up=new > old,
                slug=report.slug,
            ),
        )
    news_by_report: dict[str, list[TickerItem]] = {}
    for st in ([lead] if lead else []) + top + [st for st in stories if st is not lead and st not in top]:
        news_by_report.setdefault(st.slug, []).append(
            TickerItem(kind="news", company=st.company, text=st.short, slug=st.slug, url=st.url)
        )
    figs = _in_turn([items[:FIGURES_PER_REPORT] for items in figs_by_report.values()])[:TICKER_FIGURES]
    news_items = _in_turn([items[:NEWS_PER_REPORT] for items in news_by_report.values()])[:TICKER_NEWS]
    ticker: list[TickerItem] = []
    for i in range(max(len(figs), len(news_items))):
        if i < len(figs):
            ticker.append(figs[i])
        if i < len(news_items):
            ticker.append(news_items[i])

    # All Stories: the news and every article written from a report shown here, newest first by
    # day (an article by the day it was written, ahead of that day's news; within a day, news
    # keeps the newest report's first).
    from app.articles import current_articles

    written_stories = [
        Story(
            slug=a.slug,
            report=a.company,
            company=a.company,
            title=a.headline,
            short=a.headline,
            summary=a.dek or None,
            outlet="Compete",
            day=f"{a.written_at:%Y-%m-%d}",
            url=f"/r/{a.slug}/article",
            image=a.image,
            large=a.image,
            kind="article",
        )
        for a in await current_articles(store, {r.slug for r in reports})
    ]
    everything = sorted(written_stories + stories, key=lambda st: (st.day, st.kind == "article"), reverse=True)

    return Shared(
        generated_at=datetime.now(UTC),
        article=article,
        lead=lead,
        stories=top,
        highlights=highlights,
        ticker=ticker,
        story_count=len(everything),
        companies=len({st.company for st in everything}),
        openable=sorted({r.slug for r in reports}),
        featured=sorted(featured & {r.slug for r in reports}),
        all_stories=everything,
    )


async def shared(request: Request) -> Shared:
    store = request.app.state.store
    while True:
        cached = await store.redis.get(SHARED)
        if cached:
            try:
                return Shared.model_validate_json(cached)
            except ValueError:
                pass
        from redis.exceptions import WatchError

        async with store.redis.pipeline() as pipe:
            await pipe.watch(SHARED, PRIVATE, CHECKED, SHOWN)
            built = await build_shared(
                store,
                request.app.state.settings.archive_path,
                BillingStore(request.app.state.access),
                getattr(request.app.state, "archive_reader", None),
            )
            pipe.multi()
            pipe.set(SHARED, built.model_dump_json(), ex=CACHE_SECONDS)
            try:
                await pipe.execute()
            except WatchError:
                continue
        return built


# ------------------------------------------------------------------ the viewer's part
async def _signals(request: Request, account: str | None) -> tuple[list[BriefSignal] | None, int | None, bool]:
    """(the viewer's latest signals or None if not on their plan, Starter's teaser count, paid?)"""
    from app.signals.api import DEMO
    from app.signals.store import SignalStore

    settings = request.app.state.settings
    session = session_of(request)
    admin = session is not None and session.role == "admin"
    paid = admin
    if account and not admin:
        paid = (await BillingStore(request.app.state.access).limits(account)).tracked > 0
    if not settings.signals_db:
        return ([] if paid else None), None, paid
    store = SignalStore(settings.signals_db)
    if not paid:
        keys = list(await store.tracked_by([DEMO]))
        since = datetime.now(UTC) - timedelta(days=TEASER_DAYS)
        recent = await store.recent_signals(keys, since, min_score=3, limit=50) if keys else []
        return None, len(recent), False
    if not account:
        return [], None, True
    circle = await request.app.state.access.circle(account)
    keys = list(await store.tracked_by(circle))
    latest = await store.feed(keys, min_score=2, limit=SIGNALS_SHOWN) if keys else []
    return (
        [
            BriefSignal(
                company=s.company,
                title=s.title,
                score=s.score,
                source=s.source,
                day=s.occurred_at or s.detected_at.date().isoformat(),
                url=s.evidence_url,
            )
            for s in latest
        ],
        None,
        True,
    )


router = APIRouter(prefix="/api/briefing")


@router.get("")
async def get_briefing(request: Request) -> Briefing:
    common = await shared(request)
    account = account_of(request)
    try:
        signals, teaser, paid = await _signals(request, account)
    except Exception:
        log.exception("Briefing: couldn't load signals")
        signals, teaser, paid = None, None, False
    highlights = common.highlights
    if not paid:  # risks are part of the paid report, except a featured (sample) report's
        highlights = [h for h in highlights if h.kind != "risk" or h.slug in common.featured]
    stories, personal = await _yours_first(request, account, common)
    ticker = list(common.ticker)
    if signals:
        for i, s in enumerate(signals[:3]):  # the viewer's newest signals, spread through the ticker
            item = TickerItem(kind="signal", company=s.company, text=s.title)
            ticker.insert(min(len(ticker), 2 + i * 4), item)
    return Briefing(
        generated_at=common.generated_at,
        personal=personal,
        article=common.article,
        lead=common.lead,
        stories=stories,
        highlights=highlights,
        ticker=ticker,
        story_count=common.story_count,
        companies=common.companies,
        signals=signals,
        signals_teaser=teaser,
    )


async def _yours_first(request: Request, account: str | None, common: Shared) -> tuple[list[Story], bool]:
    """The top stories with the viewer's market first: news from the reports in their library and
    from their own company's report (app/your_company.py), at most PER_COMPANY from one company;
    the usual top stories fill the rest. Returns them, and whether any were the viewer's."""
    if account is None:
        return common.stories, False
    access = request.app.state.access
    mine = set(await access.library(account))
    from app.your_company import my_company

    me = await my_company(access.redis, account)
    if me is not None:
        own = await request.app.state.store.resolve_site(me.website)
        if own:
            mine.add(own)
    lead_url = common.lead.url if common.lead else None
    picked: list[Story] = []
    per_company: dict[str, int] = {}
    for st in common.all_stories:
        if st.kind != "news" or st.slug not in mine or st.url == lead_url:
            continue
        if per_company.get(st.company, 0) >= PER_COMPANY:
            continue
        picked.append(st)
        per_company[st.company] = per_company.get(st.company, 0) + 1
        if len(picked) == TOP_STORIES:
            break
    if not picked:
        return common.stories, False
    seen = {st.url for st in picked}
    rest = [st for st in common.stories if st.url not in seen]
    return (picked + rest)[:TOP_STORIES], True


class AllStories(BaseModel):
    stories: list[Story]  # newest first
    story_count: int
    companies: int


@router.get("/stories")
async def all_stories(request: Request) -> AllStories:
    """Every story the front page draws on (its "N stories from M companies"), newest first."""
    common = await shared(request)
    return AllStories(stories=common.all_stories, story_count=common.story_count, companies=common.companies)


class Opened(BaseModel):
    slug: str


@router.post("/open/{slug}", responses={402: {}, 404: {}})
async def open_story(slug: str, request: Request) -> Opened:
    """A story's report, added to the viewer's reports (as if they'd typed its website): only
    reports the briefing shows."""
    from app.reports import _add_to_history

    common = await shared(request)
    if slug not in common.openable:
        raise HTTPException(404, NOT_AVAILABLE)
    account = account_of(request)
    session = session_of(request)
    if account and not (session and session.role == "admin"):
        store = request.app.state.store
        report = await store.get_report(slug)
        if report is None:
            raise HTTPException(404, NOT_AVAILABLE)
        access = request.app.state.access
        if not await access.can_open(account, slug) and not await store.is_featured(slug):
            from app.billing import quota_message

            billing = BillingStore(access)
            allowed, _, limits = await billing.charge(account, report=slug)
            if not allowed:
                raise HTTPException(
                    402, quota_message((await billing.state(account)).plan, limits, settings=request.app.state.settings)
                )
        await access.grant(account, slug)
        await _add_to_history(request, account, report)
    return Opened(slug=slug)


# ------------------------------------------------------------------ an owner's choice
class FrontPage(BaseModel):
    private: bool  # off the front page by default (asked for only by paid accounts)
    shown: bool  # its owner chose to show it there anyway
    can_change: bool  # this viewer may choose (an account that made it, or the admin)


front_page_router = APIRouter(prefix="/api/reports")


async def _may_choose(request: Request, slug: str) -> bool:
    session = session_of(request)
    if session is not None and session.role == "admin":
        return True
    account = account_of(request)
    from app.access import KEY as ACCESS

    report = await request.app.state.store.get_report(slug)
    if not account or not report:
        return False
    made = await request.app.state.access.redis.zscore(f"{ACCESS}account:{account}:reports", slug)
    return made is not None and float(made) == report.generated_at.timestamp()


@front_page_router.get("/{slug}/front-page", responses={404: {}})
async def front_page_state(slug: str, request: Request) -> FrontPage:
    """Whether a report is kept off the front page, and whether this viewer may change that."""
    store = request.app.state.store
    resolved = await store.resolve(slug)
    if not resolved:
        raise HTTPException(404, NOT_AVAILABLE)
    redis = store.redis
    return FrontPage(
        private=bool(await redis.sismember(PRIVATE, resolved)),
        shown=bool(await redis.sismember(SHOWN, resolved)),
        can_change=await _may_choose(request, resolved),
    )


class ShowRequest(BaseModel):
    shown: bool


@front_page_router.put("/{slug}/front-page", responses={403: {}, 404: {}})
async def set_front_page(slug: str, body: ShowRequest, request: Request) -> FrontPage:
    """A paid account's report is private by default: the account that made it (or the admin)
    may show it on the front page, or keep it off again."""
    store = request.app.state.store
    resolved = await store.resolve(slug)
    if not resolved:
        raise HTTPException(404, NOT_AVAILABLE)
    from redis.exceptions import WatchError

    async with store.redis.pipeline() as pipe:
        await pipe.watch(store._report_key(resolved))
        if not await _may_choose(request, resolved):
            raise HTTPException(403, "Only the account that made this report can choose.")
        pipe.multi()
        if body.shown:
            pipe.sadd(SHOWN, resolved)
        else:
            pipe.srem(SHOWN, resolved)
        pipe.delete(SHARED)
        try:
            await pipe.execute()
        except WatchError:
            raise HTTPException(409, "The report changed. Refresh and try again.") from None
    return await front_page_state(resolved, request)
