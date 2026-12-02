"""Facts about a report's company, above its executive summary: GET /api/company-facts/{website}?name=

From Wikidata (CEO, founded, founders, headquarters, employees, stock listings, market value,
revenue, industry, parent) and the English Wikipedia article's summary. No API key; the server
fetches and caches them, so a visitor's browser only talks to this site (like the favicons).

**The right company, or nothing.** Searching Wikidata for a name finds many things ("Sony":
Sony Music, the PlayStation 3...), so an entity is used only if its official website
(Wikidata P856) is the report's website: the same domain, or failing that the same name in
another domain (sony.com, sony.co.in). No match means no facts, never a near miss.

Only Wikidata and Wikipedia are fetched, whatever the request, so this can't be used to make the
server request other addresses. Open without signing in (the sample reports), so new lookups are
limited per client, and cached: a week when found, a day when not.

**Finding a company by name** (GET /api/company-search?q=): the search box takes a name as well
as a website. A name is looked up the same way, and the companies found that have an official
website are offered to choose from; the report is then made from that website, as ever. Signed
in only (only accounts run reports), limited per client and cached for a day.

Keys (under `compete:`):
  facts:v1:{website}:{name}   CompanyFacts JSON, or "" for none
  facts:ip:{ip}               New lookups from one client this hour (facts and searches)
  company-search:v1:{query}   JSON list of Candidate
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.store import PREFIX
from app.websites import normalize_website

log = logging.getLogger("compete.facts")

WIKIDATA = "https://www.wikidata.org/w/api.php"
SUMMARY = "https://en.wikipedia.org/api/rest_v1/page/summary/{title}"
# Wikimedia asks automated clients to say who they are.
HEADERS = {"User-Agent": "Compete/1.0 (https://compete.moosecodes.net; company facts)"}
FOUND_TTL = 7 * 86400
MISSING_TTL = 86400
LOOKUPS_PER_IP_PER_HOUR = 60
EXTRACT_CHARS = 1200

# Wikidata items for common currencies -> ISO codes (others are shown by name).
CURRENCIES = {
    "Q4917": "USD",
    "Q4916": "EUR",
    "Q8146": "JPY",
    "Q25224": "GBP",
    "Q39099": "CNY",
    "Q1104069": "CAD",
    "Q259502": "AUD",
    "Q25344": "CHF",
    "Q202040": "KRW",
    "Q80524": "INR",
    "Q122922": "SEK",
    "Q173117": "BRL",
    "Q31015": "HKD",
    "Q25417": "DKK",
    "Q132643": "NOK",
    "Q4608": "MXN",
    "Q208526": "TWD",
    "Q1123371": "SGD",
}
LEGAL = re.compile(
    r",?\s+(inc\.?|incorporated|corporation|corp\.?|company|co\.?|ltd\.?|limited|plc|llc|pbc|gmbh(\s*&\s*co\.?\s*kg)?|"
    r"ag|se|sa|s\.a\.|nv|n\.v\.|bv|b\.v\.|oyj|ab|asa|spa|s\.p\.a\.|holdings?|group)\s*$",
    re.IGNORECASE,
)


class Money(BaseModel):
    amount: float
    currency: str  # an ISO code ("USD"), or the currency's name
    as_of: str | None  # "2026-11-29", "2025-01" or "2025"


class Listing(BaseModel):
    exchange: str
    ticker: str


class CompanyFacts(BaseModel):
    name: str
    description: str | None
    ceo: list[str]
    founded: str | None
    founders: list[str]
    headquarters: str | None
    employees: int | None
    employees_as_of: str | None
    industry: list[str]
    listings: list[Listing]
    market_cap: Money | None
    revenue: Money | None
    parent: str | None
    wikidata_url: str
    wikipedia_url: str | None
    extract: str | None  # the Wikipedia article's opening, as plain text
    fetched_at: datetime


# ------------------------------------------------------------------ reading Wikidata


def _value(snak: dict[str, Any]) -> Any:
    return (snak.get("datavalue") or {}).get("value")


def _date(value: Any) -> str | None:
    """A Wikidata time, to the precision it's known: "1993-04-05", "1993-04" or "1993"."""
    if not isinstance(value, dict) or not value.get("time"):
        return None
    match = re.match(r"^\+?(-?\d+)-(\d\d)-(\d\d)", value["time"])
    if not match:
        return None
    year, month, day = match.groups()
    precision = value.get("precision", 11)
    if precision >= 11 and day != "00":
        return f"{year}-{month}-{day}"
    if precision >= 10 and month != "00":
        return f"{year}-{month}"
    return year


def _ended(statement: dict[str, Any]) -> bool:
    return "P582" in (statement.get("qualifiers") or {})


def _qualifier(statement: dict[str, Any], prop: str) -> Any:
    found = (statement.get("qualifiers") or {}).get(prop) or []
    return _value(found[0]) if found else None


def _current(claims: dict[str, Any], prop: str) -> list[dict[str, Any]]:
    """Statements that hold now: not deprecated, not ended, and the preferred ones if any are."""
    live = [s for s in claims.get(prop, []) if s.get("rank") != "deprecated" and not _ended(s)]
    preferred = [s for s in live if s.get("rank") == "preferred"]
    return preferred or live


def _latest(claims: dict[str, Any], prop: str) -> dict[str, Any] | None:
    """The most recent of a figure kept over time (employees, market value, revenue)."""
    statements = [s for s in claims.get(prop, []) if s.get("rank") != "deprecated"]
    # ISO-like dates sort as text; undated ones first, and a preferred one wins a tie
    statements.sort(key=lambda s: (_as_of(s) or "", s.get("rank") == "preferred"))
    return statements[-1] if statements else None


def _as_of(statement: dict[str, Any]) -> str | None:
    for q in ("P585", "P582", "P580"):
        found = _date(_qualifier(statement, q))
        if found:
            return found
    return None


def _ids(statements: list[dict[str, Any]]) -> list[str]:
    out = []
    for s in statements:
        v = _value(s.get("mainsnak") or {})
        if isinstance(v, dict) and v.get("id"):
            out.append(str(v["id"]))
    return out


def _host(url: str) -> str:
    host = (urlsplit(url if "//" in url else f"//{url}").hostname or "").lower()
    return host.removeprefix("www.")


def _brand(host: str) -> str:
    """The name part of a domain: sony.com, sony.co.in -> sony."""
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "com", "ac", "or", "ne", "go", "org", "net", "gov"}:
        return parts[-3]
    return parts[-2] if len(parts) >= 2 else host


def name_of(entity: dict[str, Any]) -> str | None:
    """An item's English name: its English label, else its English Wikipedia article's title,
    else its language-neutral label (a missing English label shouldn't drop a fact)."""
    labels = entity.get("labels") or {}
    for found in (
        (labels.get("en") or {}).get("value"),
        ((entity.get("sitelinks") or {}).get("enwiki") or {}).get("title"),
        (labels.get("mul") or {}).get("value"),
    ):
        if found:
            return str(found)
    return None


def _sites(entity: dict[str, Any]) -> list[str]:
    return [
        _host(str(_value(s["mainsnak"]))) for s in entity.get("claims", {}).get("P856", []) if _value(s["mainsnak"])
    ]


def pick(entities: list[dict[str, Any]], website: str) -> dict[str, Any] | None:
    """The entity whose official website is this one: the same domain first, else the same name."""
    host = _host(website)
    for e in entities:
        if any(s == host or s.endswith(f".{host}") or host.endswith(f".{s}") for s in _sites(e)):
            return e
    for e in entities:
        if any(_brand(s) == _brand(host) for s in _sites(e)):
            return e
    return None


def queries(name: str, website: str) -> list[str]:
    out: list[str] = []
    for q in (
        name.strip(),
        LEGAL.sub("", name.strip()),
        LEGAL.sub("", LEGAL.sub("", name.strip())),
        _brand(_host(website)),
    ):
        if q and q.lower() not in [o.lower() for o in out]:
            out.append(q)
    return out


def facts_from(entity: dict[str, Any], labels: dict[str, str], wikipedia: dict[str, Any] | None) -> CompanyFacts:
    claims = entity.get("claims", {})

    def label(qid: str) -> str:
        return labels.get(qid, "")

    hq = None
    for s in _current(claims, "P159")[:1]:
        place = label(_ids([s])[0]) if _ids([s]) else ""
        country = _qualifier(s, "P17")
        country_ids = [country["id"]] if isinstance(country, dict) else _ids(_current(claims, "P17"))
        country_name = label(country_ids[0]) if country_ids else ""
        hq = f"{place}, {country_name}" if place and country_name and place != country_name else place or None

    def money(prop: str) -> Money | None:
        s = _latest(claims, prop)
        v = _value(s["mainsnak"]) if s else None
        if not s or not isinstance(v, dict) or "amount" not in v:
            return None
        unit = str(v.get("unit", "")).rsplit("/", 1)[-1]
        return Money(amount=float(v["amount"]), currency=CURRENCIES.get(unit) or label(unit) or "", as_of=_as_of(s))

    employees = _latest(claims, "P1128")
    staff = _value(employees["mainsnak"]) if employees else None

    listings = []
    for s in _current(claims, "P414"):
        ticker = _qualifier(s, "P249")
        exchange = label(_ids([s])[0]) if _ids([s]) else ""
        if ticker and exchange:
            listings.append(Listing(exchange=exchange, ticker=str(ticker)))

    founded = _current(claims, "P571")
    parent = _ids(_current(claims, "P749"))
    qid = entity["id"]
    return CompanyFacts(
        name=name_of(entity) or qid,
        description=(entity.get("descriptions", {}).get("en") or {}).get("value"),
        ceo=[n for n in (label(i) for i in _ids(_current(claims, "P169"))) if n],
        founded=_date(_value(founded[0]["mainsnak"])) if founded else None,
        founders=[n for n in (label(i) for i in _ids(_current(claims, "P112"))) if n],
        headquarters=hq,
        employees=int(float(staff["amount"])) if isinstance(staff, dict) and staff.get("amount") else None,
        employees_as_of=_as_of(employees) if employees else None,
        industry=[n for n in (label(i) for i in _ids(_current(claims, "P452"))) if n][:3],
        listings=listings,
        market_cap=money("P2226"),
        revenue=money("P2139"),
        parent=(label(parent[0]) or None) if parent else None,
        wikidata_url=f"https://www.wikidata.org/wiki/{qid}",
        wikipedia_url=((wikipedia or {}).get("content_urls") or {}).get("desktop", {}).get("page"),
        extract=_trim((wikipedia or {}).get("extract")),
        fetched_at=datetime.now(UTC),
    )


def _trim(text: str | None) -> str | None:
    if not text:
        return None
    text = text.strip()
    if len(text) <= EXTRACT_CHARS:
        return text
    cut = text[:EXTRACT_CHARS]
    end = cut.rfind(". ")
    return cut[: end + 1] if end > EXTRACT_CHARS // 2 else cut.rstrip() + "…"


# ------------------------------------------------------------------ fetching


async def fetch_facts(name: str, website: str) -> CompanyFacts | None:
    async with httpx.AsyncClient(timeout=8, headers=HEADERS, follow_redirects=False) as http:

        async def api(**params: str) -> dict[str, Any]:
            response = await http.get(WIKIDATA, params={**params, "format": "json"})
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            return data

        entity = None
        for q in queries(name, website):
            found = await api(action="wbsearchentities", search=q, language="en", type="item", limit="7")
            ids = [s["id"] for s in found.get("search", [])]
            if not ids:
                continue
            got = await api(
                action="wbgetentities",
                ids="|".join(ids),
                props="claims|labels|descriptions|sitelinks",
                languages="en|mul",
                sitefilter="enwiki",
            )
            entity = pick([got["entities"][i] for i in ids if i in got.get("entities", {})], website)
            if entity:
                break
        if entity is None:
            return None

        claims = entity.get("claims", {})
        wanted: set[str] = set()
        for prop in ("P169", "P112", "P159", "P17", "P452", "P414", "P749"):
            wanted.update(_ids(_current(claims, prop)))
        for s in _current(claims, "P159"):
            country = _qualifier(s, "P17")
            if isinstance(country, dict) and country.get("id"):
                wanted.add(country["id"])
        for prop in ("P2226", "P2139"):
            latest = _latest(claims, prop)
            v = _value(latest["mainsnak"]) if latest else None
            unit = str(v.get("unit", "")).rsplit("/", 1)[-1] if isinstance(v, dict) else ""
            if unit.startswith("Q") and unit not in CURRENCIES:
                wanted.add(unit)
        labels: dict[str, str] = {}
        ids = sorted(wanted)
        for start in range(0, len(ids), 50):
            got = await api(
                action="wbgetentities",
                ids="|".join(ids[start : start + 50]),
                props="labels|sitelinks",
                languages="en|mul",
                sitefilter="enwiki",
            )
            for qid, e in got.get("entities", {}).items():
                value = name_of(e)
                if value:
                    labels[qid] = value

        wikipedia = None
        title = (entity.get("sitelinks", {}).get("enwiki") or {}).get("title")
        if title:
            try:
                response = await http.get(SUMMARY.format(title=quote(title.replace(" ", "_"), safe="")))
                if response.status_code == 200:
                    wikipedia = response.json()
            except httpx.HTTPError as exc:  # the facts still stand without the summary
                log.info("No Wikipedia summary for %s: %s", title, exc)
        return facts_from(entity, labels, wikipedia)


# name, website -> facts or None; replaceable in tests.
Fetcher = Callable[[str, str], Awaitable[CompanyFacts | None]]

router = APIRouter()


@router.get("/api/company-facts/{website}", responses={404: {}, 429: {}})
async def company_facts(
    website: str, request: Request, name: str = Query(..., min_length=1, max_length=200)
) -> CompanyFacts:
    try:
        host = normalize_website(website)
    except ValueError:
        raise HTTPException(404, "No facts.") from None
    redis = request.app.state.store.redis
    key = f"{PREFIX}facts:v1:{host}:{re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')[:80]}"
    cached: str | None = await redis.get(key)
    if cached is None:
        ip = request.client.host if request.client else "unknown"
        hour = f"{PREFIX}facts:ip:{ip}"
        count = await redis.incr(hour)
        if count == 1:
            await redis.expire(hour, 3600)
        if count > LOOKUPS_PER_IP_PER_HOUR:
            raise HTTPException(429, "Too many lookups. Try again later.")
        fetcher: Fetcher = getattr(request.app.state, "facts_fetcher", None) or fetch_facts
        try:
            found = await asyncio.wait_for(fetcher(name, host), timeout=20)
        except Exception as exc:  # Wikidata slow or down: the report shows without the facts
            log.info("No company facts for %s: %s", host, exc)
            raise HTTPException(404, "No facts right now.") from None  # not cached: try again next time
        cached = found.model_dump_json() if found else ""
        await redis.set(key, cached, ex=FOUND_TTL if found else MISSING_TTL)
    if not cached:
        raise HTTPException(404, "No facts for this company.")
    return CompanyFacts.model_validate_json(cached)


# ------------------------------------------------------------------ finding a company by name

SEARCH_TTL = 86400
CANDIDATES = 6
HUMAN = "Q5"  # people have official websites too: never offered as a company


class Candidate(BaseModel):
    name: str
    description: str | None
    website: str  # its official website's host: what the report is made from


def candidates_from(entities: list[dict[str, Any]]) -> list[Candidate]:
    """Entities with an official website, in search order, one per website."""
    out: list[Candidate] = []
    seen: set[str] = set()
    for e in entities:
        if HUMAN in _ids(_current(e.get("claims", {}), "P31")):
            continue
        sites = [str(_value(st["mainsnak"])) for st in _current(e.get("claims", {}), "P856") if _value(st["mainsnak"])]
        host = ""
        for site in sites:
            try:
                host = normalize_website(site)
                break
            except ValueError:
                continue
        name = name_of(e)
        if not host or not name or host in seen:
            continue
        seen.add(host)
        description = (e.get("descriptions", {}).get("en") or {}).get("value")
        out.append(Candidate(name=name, description=description, website=host))
        if len(out) == CANDIDATES:
            break
    return out


async def search_companies(q: str) -> list[Candidate]:
    async with httpx.AsyncClient(timeout=8, headers=HEADERS, follow_redirects=False) as http:

        async def api(**params: str) -> dict[str, Any]:
            response = await http.get(WIKIDATA, params={**params, "format": "json"})
            response.raise_for_status()
            data: dict[str, Any] = response.json()
            return data

        ids: list[str] = []
        for query in queries(q, ""):
            found = await api(action="wbsearchentities", search=query, language="en", type="item", limit="12")
            ids += [r["id"] for r in found.get("search", []) if r["id"] not in ids]
            if len(ids) >= 12:
                break
        if not ids:
            return []
        got = await api(
            action="wbgetentities",
            ids="|".join(ids[:50]),
            props="claims|labels|descriptions|sitelinks",
            languages="en|mul",
            sitefilter="enwiki",
        )
        entities = got.get("entities", {})
        return candidates_from([entities[i] for i in ids if i in entities])


Searcher = Callable[[str], Awaitable[list[Candidate]]]


@router.get("/api/company-search", responses={401: {}, 429: {}, 503: {}})
async def company_search(request: Request, q: str = Query(..., min_length=2, max_length=120)) -> list[Candidate]:
    """Companies matching a name, each with its official website, to choose which one a report is about."""
    query = " ".join(q.split())
    redis = request.app.state.store.redis
    key = f"{PREFIX}company-search:v1:{query.lower()}"
    cached: str | None = await redis.get(key)
    if cached is None:
        ip = request.client.host if request.client else "unknown"
        hour = f"{PREFIX}facts:ip:{ip}"
        count = await redis.incr(hour)
        if count == 1:
            await redis.expire(hour, 3600)
        if count > LOOKUPS_PER_IP_PER_HOUR:
            raise HTTPException(429, "Too many searches. Try again later, or enter the company's website.")
        searcher: Searcher = getattr(request.app.state, "company_searcher", None) or search_companies
        try:
            found = await asyncio.wait_for(searcher(query), timeout=15)
        except Exception as exc:  # not cached: the next search tries again
            log.info("Company search for %r failed: %s", query, exc)
            raise HTTPException(503, "Couldn't search for companies right now. Enter the company's website.") from None
        cached = json.dumps([c.model_dump() for c in found])
        await redis.set(key, cached, ex=SEARCH_TTL)
    return [Candidate.model_validate(c) for c in json.loads(cached)]
