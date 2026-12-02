"""Facts about a report's company (app/company_facts.py): from Wikidata and Wikipedia, only for
the company whose official website is the report's, fetched once and cached."""

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.company_facts import CompanyFacts, facts_from, name_of, pick, queries
from app.store import Store
from tests.fakes import make_settings
from tests.test_access import ACCOUNTS, client
from tests.test_api import FakeQueue


def item(qid: str) -> dict[str, Any]:
    return {"value": {"entity-type": "item", "id": qid}}


def when(stamp: str, precision: int = 11) -> dict[str, Any]:
    return {"value": {"time": f"+{stamp}T00:00:00Z", "precision": precision}}


def statement(value: dict[str, Any], rank: str = "normal", **qualifiers: dict[str, Any]) -> dict[str, Any]:
    snaks = {k: [{"datavalue": v}] for k, v in qualifiers.items()}
    return {"rank": rank, "mainsnak": {"datavalue": value}, "qualifiers": snaks}


def site(url: str) -> dict[str, Any]:
    return statement({"value": url})


NVIDIA: dict[str, Any] = {
    "id": "Q182477",
    "labels": {"en": {"value": "Nvidia"}},
    "descriptions": {"en": {"value": "American multinational technology company"}},
    "claims": {
        "P856": [site("https://www.nvidia.com/")],
        # an ended CEO, a vandalised one, and the current (preferred) one
        "P169": [
            statement(item("Q1"), P582=when("2026-11-23")),
            statement(item("Q2"), "deprecated"),
            statement(item("Q305177"), "preferred"),
        ],
        "P571": [statement(when("1993-04-05"))],
        "P159": [statement(item("Q159260"), P17=item("Q30"))],
        "P1128": [
            statement({"value": {"amount": "+36000", "unit": "1"}}, P585=when("2025-01-26")),
            statement({"value": {"amount": "+42000", "unit": "1"}}, P585=when("2026-01-25")),
        ],
        "P414": [statement(item("Q82059"), P249={"value": "NVDA"})],
        "P2226": [
            statement(
                {"value": {"amount": "+3634000000000", "unit": "http://www.wikidata.org/entity/Q4917"}},
                P585=when("2026-11-29"),
            ),
            statement(
                {"value": {"amount": "+1000000000000", "unit": "http://www.wikidata.org/entity/Q4917"}},
                P585=when("2023-06-01"),
            ),
        ],
        "P2139": [
            statement(
                {"value": {"amount": "+215938000000", "unit": "http://www.wikidata.org/entity/Q4917"}},
                P585=when("2025-00-00", precision=9),
            ),
        ],
    },
}
LABELS = {"Q305177": "Jensen Huang", "Q159260": "Santa Clara", "Q30": "United States", "Q82059": "Nasdaq"}
WIKIPEDIA = {
    "title": "Nvidia",
    "extract": "Nvidia Corporation is an American technology company.",
    "content_urls": {"desktop": {"page": "https://en.wikipedia.org/wiki/Nvidia"}},
}


def test_only_the_company_whose_website_it_is() -> None:
    music = {"id": "Q56760250", "claims": {"P856": [site("https://www.sonymusic.com/")]}}
    group = {"id": "Q41187", "claims": {"P856": [site("https://www.sony.com/en/"), site("https://www.sony.co.in/")]}}
    assert pick([music, group], "sony.com") is group  # not Sony Music, though it came first
    assert pick([music, group], "sony.co.in") is group
    assert pick([music], "sony.com") is None  # no near misses: no facts at all
    assert pick([group], "sony.net") is group  # the same name in another domain
    assert queries("Rittal GmbH & Co. KG", "rittal.com") == ["Rittal GmbH & Co. KG", "Rittal"]
    assert queries("Sony Group Corporation", "sony.com")[:3] == ["Sony Group Corporation", "Sony Group", "Sony"]


def test_the_facts_that_hold_now() -> None:
    facts = facts_from(NVIDIA, LABELS, WIKIPEDIA)
    assert facts.ceo == ["Jensen Huang"]  # not the ended or deprecated ones
    assert (facts.founded, facts.headquarters) == ("1993-04-05", "Santa Clara, United States")
    assert (facts.employees, facts.employees_as_of) == (42000, "2026-01-25")  # the latest figure
    assert facts.market_cap is not None and facts.market_cap.model_dump() == {
        "amount": 3634000000000.0,
        "currency": "USD",
        "as_of": "2026-11-29",
    }
    assert facts.revenue is not None and facts.revenue.as_of == "2025"  # known to the year
    assert [(listing.exchange, listing.ticker) for listing in facts.listings] == [("Nasdaq", "NVDA")]
    assert facts.wikipedia_url == "https://en.wikipedia.org/wiki/Nvidia" and facts.extract
    assert facts.wikidata_url == "https://www.wikidata.org/wiki/Q182477"


def test_a_name_survives_a_missing_english_label() -> None:
    assert name_of({"labels": {"nl": {"value": "x"}}, "sitelinks": {"enwiki": {"title": "Jensen Huang"}}}) == (
        "Jensen Huang"
    )
    assert name_of({"labels": {"mul": {"value": "Rittal"}}}) == "Rittal"
    assert name_of({"labels": {}}) is None


FOUND = facts_from(NVIDIA, LABELS, WIKIPEDIA)


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    asked: list[tuple[str, str]] = []

    async def fetcher(name: str, website: str) -> CompanyFacts | None:
        asked.append((name, website))
        if website == "down.example":
            raise TimeoutError("Wikidata is slow")
        return FOUND if website == "nvidia.com" else None

    application.state.facts_fetcher = fetcher
    application.state.facts_asked = asked
    async with application.router.lifespan_context(application):
        yield application


async def test_served_to_anyone_and_fetched_once(app: FastAPI) -> None:
    async with client(app) as c:  # not signed in: the sample reports show them too
        for _ in range(2):
            got = await c.get("/api/company-facts/www.nvidia.com", params={"name": "NVIDIA Corporation"})
            assert got.status_code == 200 and got.json()["ceo"] == ["Jensen Huang"]
        for _ in range(2):
            assert (await c.get("/api/company-facts/unknown.example", params={"name": "Nobody"})).status_code == 404
        assert (await c.get("/api/company-facts/127.0.0.1", params={"name": "x"})).status_code == 404  # not a site
        assert (await c.get("/api/company-facts/nvidia.com")).status_code == 422  # the name is needed
        # Wikidata failing isn't remembered: the next view tries again
        assert (await c.get("/api/company-facts/down.example", params={"name": "Down"})).status_code == 404
        assert (await c.get("/api/company-facts/down.example", params={"name": "Down"})).status_code == 404
    assert app.state.facts_asked == [
        ("NVIDIA Corporation", "nvidia.com"),
        ("Nobody", "unknown.example"),
        ("Down", "down.example"),
        ("Down", "down.example"),
    ]
    assert FOUND.fetched_at <= datetime.now(UTC)


# ------------------------------------------------------------------ finding a company by name


def test_candidates_are_companies_with_an_official_website() -> None:
    from app.company_facts import candidates_from

    person = {
        "id": "Q305177",
        "labels": {"en": {"value": "Jensen Huang"}},
        "claims": {"P31": [statement(item("Q5"))], "P856": [site("https://jensen.example/")]},
    }
    no_site = {"id": "Q9", "labels": {"en": {"value": "Nvidia Shield"}}, "claims": {}}
    china = {
        "id": "Q8",
        "labels": {"en": {"value": "Nvidia China"}},
        "claims": {"P856": [site("https://www.nvidia.com/zh")]},
    }
    found = candidates_from([NVIDIA, person, no_site, china])
    assert [(c.name, c.website) for c in found] == [("Nvidia", "nvidia.com")]  # one per website, no people
    assert found[0].description == "American multinational technology company"


async def test_searching_by_name_is_for_accounts_and_cached(app: FastAPI) -> None:
    from app.company_facts import Candidate
    from tests.test_access import as_jane

    asked: list[str] = []

    async def searcher(q: str) -> list[Candidate]:
        asked.append(q)
        if q == "broken":
            raise TimeoutError("Wikidata is slow")
        return [Candidate(name="Nvidia", description="chips", website="nvidia.com")] if q.lower() == "nvidia" else []

    app.state.company_searcher = searcher
    async with client(app) as visitor:
        assert (await visitor.get("/api/company-search", params={"q": "nvidia"})).status_code == 401
    async with client(app) as jane:
        await as_jane(app, jane)
        for _ in range(2):
            got = await jane.get("/api/company-search", params={"q": "  Nvidia "})
            assert got.status_code == 200
            assert got.json() == [{"name": "Nvidia", "description": "chips", "website": "nvidia.com"}]
        assert (await jane.get("/api/company-search", params={"q": "zzzz"})).json() == []
        assert (await jane.get("/api/company-search", params={"q": "broken"})).status_code == 503
        assert (await jane.get("/api/company-search", params={"q": "broken"})).status_code == 503  # not cached
        assert (await jane.get("/api/company-search", params={"q": "x"})).status_code == 422  # too short
    assert asked == ["Nvidia", "zzzz", "broken", "broken"]  # the same name, in any case, is looked up once
