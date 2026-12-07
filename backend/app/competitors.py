"""Choosing the competitors before a report: POST /api/competitors/discover {website}.

Before a new report starts, the person sees the company's competitors and picks the ones they
care about (up to their plan's limit: 2 on Starter, 4 on Pro and Team, 8 on Enterprise). This
finds them: it reads the company's own pages (as the planner does, app/pipeline/graph.py) and
asks the model for up to MAX_CANDIDATES direct competitors, most important first, each with a
one-line reason and its website. About 2 cents and a few seconds; kept a week per website, so
the next person to look at the same company gets the list at once.

The suggestion, ticked in advance, is what the company's usual report compares: the rivals of
the report the site already serves, if there is one, else the discovery's first 4. Keeping it
(start_report, app/reports.py) makes the company's usual report (its usual address, opened at
once when a fresh one exists, for one report from the allowance unless the account owns it
already); any other choice is a comparison of its own
("nvidia-8c5j": the company's address with a short code for the choice), as chosen
competitors always were. The server decides which, from the suggestion it made, so no one can
put odd rivals on the report everyone shares.

Keys (under `compete:`):
  competitors:{website}      the discovery (Discovery JSON), a week
  competitors:ip:{account}   new discoveries by one account this hour
"""

import logging
import re
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.access import account_of
from app.billing import MAX_CHOSEN_RIVALS, BillingStore
from app.schemas import slugify
from app.store import PREFIX
from app.websites import INVALID, normalize_website

log = logging.getLogger("compete.competitors")

KEY = f"{PREFIX}competitors:"
CACHE_SECONDS = 7 * 86400
MAX_CANDIDATES = 10
SUGGESTED = 4  # what a usual report compares
DISCOVERIES_PER_HOUR = 30  # new ones (not cached) per account

DISCOVER_SYSTEM = """You are a competitive intelligence lead. Given a company's official website
and pages from it, identify the company and list its direct competitors.

1. Decide whether it is a real, identifiable company that owns and runs this website. If the
   pages are not a company's own site (a personal site, a news or reference site, a parked or
   unrelated domain), set is_valid_company to false and say why in reason.
2. Give its canonical name and industry sector.
3. List up to 10 direct competitors, most important first: companies a customer would weigh
   against it for the same need. Include both the obvious leaders and notable challengers. For
   each, its official website domain (an empty string where you're not sure: a wrong website is
   worse than none) and one short sentence on why it competes, from what you know; no figures
   you aren't sure of.
"""

DISCOVER_USER = """Official website: {website}

Pages from {website} (title, address: excerpt):
{pages}

Identify the company that owns {website} and list its direct competitors."""


class CandidateIn(BaseModel):
    name: str
    website: str = Field(description="The competitor's official website domain, or an empty string.")
    why: str = Field(description="One short sentence: why it competes with the company.")


class DiscoveryIn(BaseModel):
    """What the model returns."""

    is_valid_company: bool
    reason: str | None = None
    canonical_name: str
    sector: str
    competitors: list[CandidateIn]


class Candidate(BaseModel):
    name: str
    website: str | None
    why: str


class Discovery(BaseModel):
    """What's cached for a website."""

    company: str
    sector: str
    candidates: list[Candidate]
    found_at: datetime


class Choices(BaseModel):
    """What the person chooses from."""

    website: str
    company: str
    sector: str
    candidates: list[Candidate]
    suggested: list[str]  # names ticked in advance (up to the plan's limit)
    max: int  # how many they may choose
    existing: str | None  # the slug of the report the site serves for this company, if any
    owned: bool = False  # this account (or its team) can open `existing` already: no report used


def _core(name: str) -> str:
    """For telling two ways of writing one company apart: "AMD (amd.com)" and "amd" match."""
    from app.pipeline.graph import split_choice

    named, site = split_choice(name)
    text = (named or site or name).casefold()
    text = re.sub(r"\b(inc|corp|corporation|ltd|limited|llc|plc|co|company|group|holdings|se|ag|sa)\b\.?", "", text)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text).split())


async def discover(request: Request, website: str) -> Discovery:
    """The website's competitors, from the cache or found now."""
    from app.ask import _services
    from app.pipeline.graph import _own_pages

    redis = request.app.state.store.redis
    cached = await redis.get(KEY + website)
    if cached:
        return Discovery.model_validate_json(cached)
    who = account_of(request) or (request.client.host if request.client else "unknown")
    hour = f"{KEY}ip:{who}"
    count = await redis.incr(hour)
    if count == 1:
        await redis.expire(hour, 3600)
    if count > DISCOVERIES_PER_HOUR:
        raise HTTPException(429, "Too many new companies looked up this hour. Try again later.")
    from app.pipeline.errors import ServiceFailure

    services = _services(request)
    try:
        pages = _own_pages(await services.search.site(website), website)
    except ServiceFailure as exc:  # the page then starts the report with the AI choosing
        log.warning("Couldn't read %s to find its competitors: %s", website, exc)
        raise HTTPException(503, "The search service didn't answer. Try again in a minute.") from None
    if not pages:
        raise HTTPException(
            422, f"We couldn't find a website at {website}. Check the address, or use the company's main website."
        )
    user = DISCOVER_USER.format(
        website=website, pages="\n\n".join(f"{p.title}, {p.url}: {p.content[:800]}" for p in pages)
    )
    try:
        found, _ = await services.llm.structured(DiscoveryIn, DISCOVER_SYSTEM, user)
    except ServiceFailure as exc:
        log.warning("Couldn't find %s's competitors: %s", website, exc)
        raise HTTPException(503, "The AI service didn't answer. Try again in a minute.") from None
    if not found.is_valid_company:
        raise HTTPException(422, found.reason or f"{website} doesn't look like a company's own website.")
    candidates: list[Candidate] = []
    for c in found.competitors[:MAX_CANDIDATES]:
        name = " ".join(c.name.split())[:80]
        try:
            site = normalize_website(c.website) if c.website else None
        except ValueError:
            site = None
        # one company once: the same name written two ways, or the same website ("AMD" and
        # "Advanced Micro Devices, Inc."), and never the company itself
        if (
            not name
            or _core(name) in {_core(x.name) for x in candidates}
            or (site and site in {x.website for x in candidates})
            or _core(name) == _core(found.canonical_name)
            or site == website
        ):
            continue
        candidates.append(Candidate(name=name, website=site, why=" ".join(c.why.split())[:200]))
    discovery = Discovery(
        company=found.canonical_name, sector=found.sector, candidates=candidates, found_at=datetime.now(UTC)
    )
    await redis.set(KEY + website, discovery.model_dump_json(), ex=CACHE_SECONDS)
    return discovery


async def suggestion(store: Any, website: str, discovery: Discovery | None) -> tuple[list[Candidate], str | None]:
    """What a usual report compares, most important first, and the slug of the report the site
    serves for the company (if any): its rivals when there is one, else the discovery's first."""
    slug = await store.resolve(slugify(website))
    report = await store.get_report(slug) if slug else None
    if report is not None:
        rivals = [c for c in report.companies if not c.is_target]
        if rivals:
            known = {_core(c.name): c for c in (discovery.candidates if discovery else [])}
            return [
                known.get(_core(r.name)) or Candidate(name=r.name, website=r.website, why="In the current report.")
                for r in rivals
            ], slug
    return (discovery.candidates[:SUGGESTED] if discovery else []), slug if report else None


async def usual_rivals(request: Request, website: str | None, competitors: list[str], most: int) -> list[str] | None:
    """When a choice is exactly the suggestion (as many of it as the plan allows), the rivals the
    company's usual report should research ("Name (website)" each); else None: a comparison of
    its own. Without a discovery for the website (the public API, an older page), always None."""
    if not website or not competitors:
        return None
    raw = await request.app.state.store.redis.get(KEY + website)
    if not raw:
        return None
    suggested, _ = await suggestion(request.app.state.store, website, Discovery.model_validate_json(raw))
    ticked = suggested[: min(most, SUGGESTED)]
    if not ticked or sorted(_core(c) for c in competitors) != sorted(_core(c.name) for c in ticked):
        return None
    return [f"{c.name} ({c.website})" if c.website else c.name for c in suggested[:SUGGESTED]]


router = APIRouter(prefix="/api/competitors")


class DiscoverRequest(BaseModel):
    website: str = Field(max_length=300)


@router.post("/discover", responses={422: {}, 429: {}, 503: {}})
async def discover_competitors(body: DiscoverRequest, request: Request) -> Choices:
    """The company's competitors to choose from, with the suggestion ticked in advance."""
    try:
        website = normalize_website(body.website)
    except ValueError as exc:
        raise HTTPException(422, str(exc) or INVALID) from None
    discovery = await discover(request, website)
    account = account_of(request)
    from app.access import session_of

    session = session_of(request)
    admin = session is not None and session.role == "admin"
    most = (
        MAX_CHOSEN_RIVALS
        if admin or not account
        else (await BillingStore(request.app.state.access).limits(account)).rivals
    )
    suggested, existing = await suggestion(request.app.state.store, website, discovery)
    from app.access import viewer_of

    viewer = viewer_of(request)
    owned = bool(existing) and (
        viewer is None
        or await request.app.state.store.is_featured(existing)
        or await request.app.state.access.can_open(viewer, existing)
    )
    candidates = list(suggested) + [
        c for c in discovery.candidates if _core(c.name) not in {_core(s.name) for s in suggested}
    ]
    return Choices(
        website=website,
        company=discovery.company,
        sector=discovery.sector,
        candidates=candidates,
        suggested=[c.name for c in suggested[: min(most, SUGGESTED)]],
        max=most,
        existing=existing,
        owned=owned,
    )
