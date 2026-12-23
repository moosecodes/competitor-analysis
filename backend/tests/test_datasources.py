"""The structured sources a researcher can look up (app/pipeline/datasources.py), against
responses shaped like the real APIs', served by a mock transport: no network."""

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest

import app.pipeline.datasources as ds
from app.pipeline.datasources import (
    PRICE_PASSAGE_CHARS,
    DataSources,
    SourceUnavailable,
    normalize_name,
    pack,
    price_mentions,
)
from tests.fakes import make_settings

Handler = Callable[[httpx.Request], httpx.Response]


def sources(handler: Handler, **settings: Any) -> tuple[DataSources, list[httpx.Request]]:
    seen: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(record))
    return DataSources(make_settings(**settings), client), seen


def js(data: Any, status: int = 200) -> httpx.Response:
    return httpx.Response(status, content=json.dumps(data).encode(), headers={"content-type": "application/json"})


def test_names_and_prices() -> None:
    assert normalize_name("NVIDIA Corporation") == normalize_name("NVIDIA CORP") == "nvidia"
    assert normalize_name("Anthropic, PBC") == "anthropic"
    assert normalize_name("The Group") == "the group"  # nothing left: keep the words
    text = "Free $0 for individuals. Plus $10 per seat/month for small teams. Business €19.50 per member"
    # each price with its own sentence (the last one runs to the end of the page)
    assert price_mentions(text) == [
        "Free $0 for individuals.",
        "Plus $10 per seat/month for small teams.",
        "Business €19.50 per member",
    ]


def test_a_price_comes_with_its_whole_sentence() -> None:
    # Ally's pricing page, archived (a regenerated report showed "…Tool to organize your")
    page = (
        "Round ups. We can round up to the nearest dollar. When you accrue at least $5 in round ups, we transfer "
        "it to your savings. Take a look for yourself."
    )
    assert price_mentions(page) == ["When you accrue at least $5 in round ups, we transfer it to your savings."]
    assert price_mentions("Pro costs $9.50 a month.") == ["Pro costs $9.50 a month."]  # "$9.50" isn't a sentence end

    # a table of plans has no sentences: the phrase stops at a word, and says it was cut
    row = "Plan{} monthly maintenance fees ${} minimum opening deposit $100 Tool to organize your"
    table = " ".join(row.format(i, i) for i in range(8))
    phrase = price_mentions(table)[2]
    assert phrase.startswith("…") and phrase.endswith("…")
    assert len(phrase) <= 2 + 160 + 120 + 6  # the price and its two windows, cut at words


def test_a_pages_prices_are_packed_into_passages_none_too_long() -> None:
    phrases = [
        f"Plan {i} costs ${i}0 a month for teams that need everything in the plan below it." * 3 for i in range(12)
    ]
    groups = pack(phrases)
    assert [p for g in groups for p in g] == phrases  # every price kept, in order
    assert all(len(" | ".join(g)) <= PRICE_PASSAGE_CHARS for g in groups)
    assert len(groups) < len(phrases)  # several to a passage, not one each
    assert pack([]) == []


def test_which_sources_are_on() -> None:
    assert DataSources(make_settings()).enabled == list(ds.ALL)
    assert DataSources(make_settings(data_sources="github, filings")).enabled == ["filings", "github"]  # fixed order
    assert DataSources(make_settings(data_sources="")).enabled == []


# ------------------------------------------------------------------ SEC EDGAR
def year(fy_end: str, val: float, form: str = "10-K", days: int = 364) -> dict[str, Any]:
    start = (datetime.fromisoformat(fy_end) - timedelta(days=days)).date().isoformat()
    return {"start": start, "end": fy_end, "val": val, "form": form, "filed": fy_end}


def sec(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path == "/files/company_tickers.json":
        return js({"0": {"cik_str": 1045810, "ticker": "NVDA", "title": "NVIDIA CORP"}})
    if path == "/submissions/CIK0001045810.json":
        return js(
            {
                "filings": {
                    "recent": {
                        "form": ["4", "8-K", "10-Q", "10-K"],
                        "filingDate": ["2026-12-01", "2026-11-19", "2026-08-26", "2026-02-25"],
                        "accessionNumber": ["0001-26-1", "0001045810-26-000090", "0001045810-26-000075", "0001-26-21"],
                        "primaryDocument": ["f4.xml", "8k.htm", "q2.htm", "nvda-20260125.htm"],
                        "items": ["", "2.02,9.01", "", ""],
                    }
                }
            }
        )
    if path == "/api/xbrl/companyfacts/CIK0001045810.json":
        revenue = [
            year("2024-01-28", 60_922_000_000),
            year("2025-01-26", 130_497_000_000),
            year("2026-01-25", 215_938_000_000),
            year("2026-07-26", 96_221_000_000, form="10-Q", days=91),
        ]
        return js({"facts": {"us-gaap": {"Revenues": {"units": {"USD": revenue}}}}})
    return httpx.Response(404)


async def test_sec_filings_give_the_figures_and_the_latest_filings() -> None:
    data, seen = sources(sec)
    hits = await data.filings("NVIDIA Corporation")
    figures, filings = hits
    assert "fiscal year ended 2026-01-25: $215.94 billion" in figures.content
    assert "latest quarter (ended 2026-07-26): $96.22 billion" in figures.content
    assert figures.url == "https://www.sec.gov/Archives/edgar/data/1045810/00012621/nvda-20260125.htm"  # the 10-K
    assert "2026-11-19: 8-K (results of operations)" in filings.content  # 9.01 (exhibits) left out
    assert "2026-12-01" not in filings.content  # a Form 4: not a company filing worth listing
    assert all("Compete/1.0" in r.headers["user-agent"] for r in seen)  # SEC wants clients named
    assert (await data.filings("NVDA"))[0].title.startswith("NVIDIA CORP")  # by ticker too
    with pytest.raises(SourceUnavailable, match="Only companies listed in the US"):
        await data.filings("Rittal GmbH")


# ------------------------------------------------------------------ Internet Archive
def stamp(days_ago: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days_ago)).strftime("%Y%m%d%H%M%S")


async def test_pricing_history_reads_snapshots_across_the_years() -> None:
    now, old = stamp(3), stamp(370)

    def archive(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cdx/search/cdx":
            assert request.url.params["url"] == "www.notion.so/pricing"
            return js(
                [
                    ["timestamp", "original"],
                    [old, "https://www.notion.so/pricing"],
                    [now, "https://www.notion.so/pricing"],
                ]
            )
        price = "$8" if old in request.url.path else "$10"
        return httpx.Response(200, text=f"<html><script>x=1</script><p>Plus {price} per seat/month</p></html>")

    data, _ = sources(archive)
    hits = await data.pricing_history("https://www.notion.so/pricing")
    assert [h.content.split(". ", 1)[1] for h in hits] == [
        "Prices on the page: Plus $8 per seat/month",
        "Prices on the page: Plus $10 per seat/month",
    ]  # oldest first
    assert hits[0].url.startswith("https://web.archive.org/web/") and "id_" not in hits[0].url
    with pytest.raises(SourceUnavailable, match="isn't a web address"):
        await data.pricing_history("not a url")


async def test_the_archive_cant_redirect_anywhere_else() -> None:
    def archive(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/cdx/search/cdx":
            return js([["timestamp", "original"], [stamp(1), "https://example.com/pricing"]])
        return httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})

    data, seen = sources(archive)
    with pytest.raises(SourceUnavailable):
        await data.pricing_history("example.com/pricing")
    assert all(r.url.host == "web.archive.org" for r in seen)  # never followed


# ------------------------------------------------------------------ job boards
async def test_job_postings_from_the_first_board_that_has_them() -> None:
    def boards(request: httpx.Request) -> httpx.Response:
        if request.url.host == "boards-api.greenhouse.io":
            return httpx.Response(404)
        if request.url.host == "api.lever.co" and request.url.path == "/v0/postings/acme":
            return js(
                [
                    {"text": "ML Engineer", "categories": {"team": "Engineering", "location": "London"}},
                    {"text": "Account Executive", "categories": {"team": "Sales", "location": "New York"}},
                    {"text": "Research Scientist", "categories": {"team": "Engineering", "location": "London"}},
                ]
            )
        return httpx.Response(404)

    data, _ = sources(boards)
    (hit,) = await data.jobs("Acme Inc.", "https://www.acme.com")
    assert hit.url == "https://jobs.lever.co/acme"
    assert "listed 3 open roles" in hit.content and "By team: Engineering 2; Sales 1." in hit.content
    assert "London 2" in hit.content
    with pytest.raises(SourceUnavailable, match="No public job board"):
        await data.jobs("Nobody")


def test_board_names_are_safe() -> None:
    assert DataSources.board_names("Anthropic, PBC", "anthropic.com") == ["anthropic"]
    assert DataSources.board_names("Rittal GmbH & Co. KG", None)[0] == "rittal"
    assert DataSources.board_names("../etc", "evil.example/../x") == ["evil", "etc"]  # only [a-z0-9-] survives


# ------------------------------------------------------------------ news (Tavily)
async def test_news_is_recent_dated_articles_one_source_each() -> None:
    def ago(days: int) -> datetime:
        return datetime.now(UTC) - timedelta(days=days)

    def iso(days: int) -> str:
        return ago(days).isoformat()

    def tavily(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.tavily.com/search" and request.method == "POST"
        assert request.headers["authorization"] == "Bearer test"
        body = json.loads(request.content)
        assert body["topic"] == "news" and body["days"] == 90 and body["query"] == '"Nvidia" news'
        return js(
            {
                "results": [
                    {
                        "title": "Nvidia beats forecasts",
                        "url": "https://www.news.example/a",
                        "content": "Nvidia reported record   revenue.",
                        "published_date": ago(10).strftime("%a, %d %b %Y %H:%M:%S GMT"),
                    },
                    {"title": "Nvidia beats forecasts", "url": "https://other.example/b", "published_date": iso(9)},
                    {"title": "Nvidia opens a lab", "url": "https://wire.example/c", "published_date": iso(2)},
                    {"title": "Nvidia in the spring", "url": "https://old.example/e", "published_date": iso(200)},
                    {"title": "Nvidia profile page", "url": "https://directory.example/f"},  # undated: not an article
                    {"title": "Graphics cards for gamers", "url": "https://x.example/d", "published_date": iso(1)},
                    {"title": "Nvidia link", "url": "javascript:alert(1)", "published_date": iso(1)},
                ]
            },
        )

    data, _ = sources(tavily)
    hits = await data.news("Nvidia Corporation")
    day = lambda n: ago(n).date().isoformat()  # noqa: E731
    assert [(h.url, h.provider, h.rows) for h in hits] == [
        ("https://wire.example/c", "News", ((day(2), "wire.example"),)),  # newest first
        ("https://www.news.example/a", "News", ((day(10), "news.example"),)),
    ]
    assert hits[1].content == (
        f"News article, {day(10)}, news.example: Nvidia beats forecasts. Nvidia reported record revenue."
    )


async def test_news_that_finds_nothing_or_is_refused_says_so() -> None:
    data, _ = sources(lambda r: js({"results": []}))
    with pytest.raises(SourceUnavailable, match="No news about Nvidia"):
        await data.news("Nvidia")
    data, _ = sources(lambda r: js({"detail": {"error": "plan limit"}}, status=432))
    with pytest.raises(SourceUnavailable, match="answered 432") as refused:
        await data.news("Nvidia")
    assert refused.value.passing  # a limit, not an answer: never saved by the evals


def test_news_dates() -> None:
    assert ds.news_date("Fri, 20 Nov 2026 10:15:00 GMT") == "2026-11-20"
    assert ds.news_date("2026-11-28T09:00:00Z") == "2026-11-28"
    assert ds.news_date("soon") is None and ds.news_date(None) is None


async def test_a_rate_limited_source_says_so() -> None:
    data, _ = sources(lambda r: httpx.Response(429, text="Please limit requests"))
    with pytest.raises(SourceUnavailable, match="rate-limiting"):
        await data.research_output("Nvidia")


# ------------------------------------------------------------------ App Store
async def test_app_reviews_give_the_rating_and_recent_sentiment() -> None:
    def itunes(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/search":
            return js(
                {
                    "results": [
                        {"trackId": 1, "trackName": "Other", "sellerName": "Someone"},
                        {
                            "trackId": 2, "trackName": "Notion: Notes", "sellerName": "Notion Labs",
                            "averageUserRating": 4.77, "userRatingCount": 90845, "formattedPrice": "Free",
                            "version": "1.7", "currentVersionReleaseDate": "2026-12-01T00:00:00Z",
                            "trackViewUrl": "https://apps.apple.com/us/app/notion/id2?uo=4",
                        },
                    ]
                }
            )  # fmt: skip
        review = lambda stars, title: {"im:rating": {"label": str(stars)}, "title": {"label": title}}  # noqa: E731
        return js({"feed": {"entry": [review(1, "Slow now"), review(5, "Love it")]}})

    data, _ = sources(itunes)
    (hit,) = await data.app_reviews("Notion")
    assert hit.url == "https://apps.apple.com/us/app/notion/id2"  # the matching app, not the first result
    assert "rated 4.8 out of 5 from 90,845 ratings" in hit.content
    assert "2 most recent reviews average 3.0 stars" in hit.content and '"Slow now" (1★)' in hit.content


# ------------------------------------------------------------------ OpenAlex
async def test_research_output_per_year_and_latest_papers() -> None:
    def openalex(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/institutions":
            return js(
                {
                    "results": [
                        {"id": "https://openalex.org/I9", "display_name": "Anthropic University", "type": "education"},
                        {
                            "id": "https://openalex.org/I4387930290", "display_name": "Anthropic", "type": "company",
                            "works_count": 1357, "cited_by_count": 38200,
                            "counts_by_year": [{"year": 2025, "works_count": 180, "cited_by_count": 9557}],
                        },
                    ]
                }
            )  # fmt: skip
        assert "type:article|preprint" in request.url.params["filter"]  # no datasets
        assert "to_publication_date:" in request.url.params["filter"]  # nothing dated in the future
        return js({"results": [{"title": "Constitutional AI", "publication_date": "2026-11-01"}]})

    data, _ = sources(openalex)
    (hit,) = await data.research_output("Anthropic")
    assert hit.url == "https://openalex.org/I4387930290"  # the company, not the university
    assert (
        "1,357 works" in hit.content
        and "2025: 180" in hit.content
        and '"Constitutional AI" (2026-11-01)' in hit.content
    )


# ------------------------------------------------------------------ GitHub
async def test_github_activity_and_names_checked() -> None:
    def github(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/orgs/anthropics":
            return js({"name": "Anthropic", "type": "Organization", "public_repos": 120, "followers": 103368})
        if request.url.path == "/search/repositories":
            assert request.url.params["q"] == "org:anthropics"
            return js(
                {
                    "items": [
                        {
                            "full_name": "anthropics/claude-code",
                            "stargazers_count": 158011,
                            "language": "TypeScript",
                            "pushed_at": "2026-12-03T00:00:00Z",
                        }
                    ]
                }
            )
        return httpx.Response(404)

    data, _ = sources(github)
    (hit,) = await data.github("https://github.com/anthropics/")
    assert hit.url == "https://github.com/anthropics"
    assert "120 public repositories" in hit.content and "claude-code: 158,011 stars" in hit.content
    for bad in ("../../admin", "a b", "x" * 50):
        with pytest.raises(SourceUnavailable, match="isn't a GitHub organisation"):
            await data.github(bad)
    with pytest.raises(SourceUnavailable, match="No GitHub organisation"):
        await data.github("nobody")


# ------------------------------------------------------------------ Wikidata
def _claim(value: Any, **qualifiers: Any) -> dict[str, Any]:
    return {
        "rank": "normal",
        "mainsnak": {"datavalue": {"value": value}},
        "qualifiers": {p: [{"datavalue": {"value": v}}] for p, v in qualifiers.items()},
    }


async def test_a_private_companys_facts_come_from_its_own_wikidata_entry() -> None:
    stripe = {
        "id": "Q7624104",
        "labels": {"en": {"value": "Stripe"}},
        "descriptions": {"en": {"value": "payments company"}},
        "claims": {
            "P856": [_claim("https://stripe.com/")],
            "P571": [_claim({"time": "+2010-00-00T00:00:00Z"})],
            "P159": [_claim({"id": "Q62"})],
            "P112": [_claim({"id": "Q1"}), _claim({"id": "Q2"})],
            "P169": [_claim({"id": "Q1"}), _claim({"id": "Q3"}, P582={"time": "+2015-00-00T00:00:00Z"})],  # Q3: past
            "P1128": [
                _claim({"amount": "+4000"}, P585={"time": "+2019-00-00T00:00:00Z"}),
                _claim({"amount": "+8000"}, P585={"time": "+2022-00-00T00:00:00Z"}),
            ],
            "P2139": [
                _claim(
                    {"amount": "+5100000000", "unit": "http://www.wikidata.org/entity/Q4917"},
                    P585={"time": "+2023-00-00T00:00:00Z"},
                )
            ],
        },
    }
    other = {
        "id": "Q99",
        "labels": {"en": {"value": "Stripe (band)"}},
        "claims": {"P856": [_claim("https://stripe.band/")]},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        assert request.headers["user-agent"] == "Compete/1.0 (+https://compete.moosecodes.net)"  # never SEC's contact
        if params["action"] == "wbsearchentities":
            return js({"search": [{"id": "Q99"}, {"id": "Q7624104"}]})
        if params["props"] == "labels":
            names = {"Q62": "San Francisco", "Q1": "Patrick Collison", "Q2": "John Collison", "Q3": "Someone Before"}
            return js({"entities": {q: {"labels": {"en": {"value": n}}} for q, n in names.items()}})
        return js({"entities": {"Q99": other, "Q7624104": stripe}})

    data, _ = sources(handler, sec_user_agent="Jane jane@example.com")
    (hit,) = await data.company_profile("Stripe", "stripe.com")  # the band has the name; the website says which
    assert hit.provider == "Wikidata" and hit.url == "https://www.wikidata.org/wiki/Q7624104"
    rows = dict(hit.rows)
    assert rows["Founded"] == "2010" and rows["Headquarters"] == "San Francisco"
    assert rows["Founders"] == "Patrick Collison, John Collison"
    assert rows["Chief executive"] == "Patrick Collison"  # not the one whose term ended
    assert rows["Employees"] == "8,000 (2022)" and rows["Revenue"] == "$5.10B (2023)"  # the newest
    assert "not listed on a stock exchange" in hit.content

    with pytest.raises(SourceUnavailable, match="no company entry"):
        await data.company_profile("Stripe", "elsewhere.com")  # no entry at that website: nothing, not a guess
