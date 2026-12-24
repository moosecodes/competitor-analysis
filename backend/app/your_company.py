"""Your company: every report framed against the company you run.

  GET    /api/account/company              your company ({website, name}), or null
  PUT    /api/account/company {website, name?}
  DELETE /api/account/company
  GET    /api/reports/{slug}/for-you       what the report means for your company, if written
  POST   /api/reports/{slug}/for-you       the same, written now when it isn't (10-20 s)

A CEO's first question about a competitor report is "so what for us?". With their company set
(once, on the account page or from any report), each report gets a section of its own: where
the company stands against the report's, the threats and opportunities it shows, and three
moves to consider. Written by the model from the report, and from the company's own report when
the site has one; it's told to say so where the report doesn't cover the company, and, as with
articles (app/articles.py), every number must be in the material or the sentence goes.

It's cached per report version and company, so everyone at one company shares it, and it costs
no credits: it's part of reading a report. On a free (Starter) account it's written from the
parts the free copy shows (app/free_tier.py); the SWOT, risks and recommendations stay paid.

Keys (under `compete:`):
  access:account:{account}             hash fields my_company_website, my_company_name and
                                       my_company_color (its board decks' brand colour)
  foryou:{slug}:{version}:{website}    the take (JSON), as long as an article (":free": from the
                                       free copy, for Starter accounts)
  foryou:{slug}:{version}:{website}:making   a lock while it's written
"""

import hashlib
import logging
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.access import KEY as ACCESS
from app.access import account_of
from app.articles import TTL_SECONDS, _numbers, material, version_of
from app.schemas import Report, slugify
from app.store import PREFIX, Store
from app.websites import INVALID, normalize_website

log = logging.getLogger("compete.your_company")

KEY = f"{PREFIX}foryou:"
MAKING_SECONDS = 120

SYSTEM = """You advise the CEO of {me}. From the competitor analysis below (of {company}), tell
them what it means for {me}: plainly, as a chief of staff would, in the second person ("you").

- Where they stand against {company} and its rivals, in two or three sentences.
- Up to 3 threats and up to 3 opportunities for {me} that the analysis shows.
- Exactly 3 moves to consider, each with why, most important first.
- Use only what the material says. Every number must appear in it exactly. Where the analysis
  doesn't cover {me}, say so once and reason from what it does say about the market; never
  invent facts about {me}.
- Be decisive, as a CEO needs: state each point plainly. Caveat at most once in the whole
  answer, never point by point ("the analysis does not establish…"). The headline is under 20
  words and says what to do or watch, not what the analysis lacks.
- If {me} is {company} itself, speak to their own position and next moves."""

USER = """Your company: {me} ({me_site}).
{me_report}
The analysis, of {company} ({sector}), generated {date}:

{material}"""


class Move(BaseModel):
    title: str = Field(description="The move, as an imperative, under 10 words.")
    why: str = Field(description="One or two sentences on why, from the analysis.")


class TakeDraft(BaseModel):
    headline: str = Field(description="One sentence: the bottom line for your company.")
    standing: str = Field(description="Where your company stands, 2-3 sentences.")
    threats: list[str] = Field(description="Up to 3, one sentence each.")
    opportunities: list[str] = Field(description="Up to 3, one sentence each.")
    moves: list[Move] = Field(description="Exactly 3, most important first.")


class Take(TakeDraft):
    slug: str
    company: str  # the report's
    me: str  # your company's name
    website: str  # your company's website
    covered: bool  # the report profiles your company (as the subject or a rival)
    model: str


class MyCompany(BaseModel):
    website: str
    name: str
    color: str | None = None  # the brand colour for its board decks ("#1e5ed8"), if chosen


class CompanyRequest(BaseModel):
    website: str = Field(max_length=300)
    name: str | None = Field(None, max_length=80)
    color: str | None = Field(None, pattern=r"^#[0-9a-fA-F]{6}$", description="The brand colour for board decks.")


def _key(slug: str, version: int, website: str, free: bool = False, name: str = "", own: int = 0) -> str:
    """Everything a take is written from: the report's version, the company (its website and the
    name as entered), and the version of the company's own report (its analysis is read too),
    so renaming the company or refreshing its report writes a new one instead of showing the
    old. A free account's take is written from the free copy, so it's kept apart from the full one."""
    who = hashlib.sha256(" ".join(name.casefold().split()).encode()).hexdigest()[:12]
    return f"{KEY}{slug}:{version}:{website}:{who}:{own}" + (":free" if free else "")


async def take_key(store: Store, report: Report, me: "MyCompany", free: bool = False) -> str:
    """The cache key of `me`'s take on this version of `report`."""

    own_slug = await store.resolve_site(me.website)
    own = await store.get_report(own_slug) if own_slug and own_slug != report.slug else None
    return _key(report.slug, version_of(report), me.website, free, me.name, version_of(own) if own else 0)


async def my_company(redis: Any, account: str) -> MyCompany | None:
    record: dict[str, str] = await redis.hgetall(f"{ACCESS}account:{account}")
    website = record.get("my_company_website")
    if not website:
        return None
    return MyCompany(
        website=website, name=record.get("my_company_name") or website, color=record.get("my_company_color")
    )


def _covers(report: Report, me: MyCompany) -> bool:
    names = {slugify(me.name), slugify(me.website.split(".")[0])}
    return any(
        (c.website and c.website == me.website) or slugify(c.name) in names or slugify(c.name).split("-")[0] in names
        for c in report.companies
    )


def _drop_unsupported(draft: TakeDraft, known: set[str]) -> TakeDraft:
    """Leaves out every sentence (or item) with a number the material doesn't have."""

    def keep(text: str) -> str:
        sentences = re.split(r"(?<=[.!?])\s+", text.strip())
        return " ".join(s for s in sentences if not (_numbers(s) - known))

    return TakeDraft(
        headline=draft.headline if not (_numbers(draft.headline) - known) else "",
        standing=keep(draft.standing),
        threats=[t for t in (keep(x) for x in draft.threats[:3]) if t],
        opportunities=[o for o in (keep(x) for x in draft.opportunities[:3]) if o],
        moves=[m for m in draft.moves[:3] if not (_numbers(m.title + " " + m.why) - known)],
    )


async def write_take(store: Store, llm: Any, report: Report, me: MyCompany, free: bool) -> Take:
    from app.free_tier import limit_report

    seen = limit_report(report) if free else report
    source = material(seen)
    if not free:  # the paid report's own conclusions, too
        source += "\n\nRisks:\n" + "\n".join(f"- {r.title}: {r.description}" for r in seen.risks)
        source += "\n\nRecommendations:\n" + "\n".join(f"- {r.title}: {r.rationale}" for r in seen.recommendations)
    own_slug = await store.resolve_site(me.website)
    own = await store.get_report(own_slug) if own_slug and own_slug != report.slug else None
    me_report = f"\nYour company's own analysis:\n{material(own)}\n" if own else ""
    known = _numbers(source + me_report) | {"10"}
    user = USER.format(
        me=me.name,
        me_site=me.website,
        me_report=me_report,
        company=report.company,
        sector=report.sector,
        date=f"{report.generated_at:%B %-d, %Y}",
        material=source,
    )
    draft, _ = await llm.structured(TakeDraft, SYSTEM.format(me=me.name, company=report.company), user)
    draft = _drop_unsupported(draft, known)
    if not draft.headline:
        draft.headline = f"What {report.company}'s position means for {me.name}"
    return Take(
        **draft.model_dump(),
        slug=report.slug,
        company=report.company,
        me=me.name,
        website=me.website,
        covered=_covers(report, me),
        model=llm.model_name,
    )


# ------------------------------------------------------------------ routes
router = APIRouter()


def _account(request: Request) -> str:
    account = account_of(request)
    if account is None:
        raise HTTPException(401, "Sign in to set your company.")
    return account


@router.get("/api/account/company")
async def get_my_company(request: Request) -> MyCompany | None:
    return await my_company(request.app.state.access.redis, _account(request))


@router.put("/api/account/company", responses={422: {}})
async def set_my_company(body: CompanyRequest, request: Request) -> MyCompany:
    account = _account(request)
    try:
        website = normalize_website(body.website)
    except ValueError as exc:
        raise HTTPException(422, str(exc) or INVALID) from None
    name = " ".join((body.name or "").split())
    if not name:  # the site's report of it knows its name; else the website will do
        store: Store = request.app.state.store
        own = await store.resolve_site(website)
        report = await store.get_report(own) if own else None
        name = report.company if report else website
    redis = request.app.state.access.redis
    await redis.hset(f"{ACCESS}account:{account}", mapping={"my_company_website": website, "my_company_name": name})
    if body.color:
        await redis.hset(f"{ACCESS}account:{account}", "my_company_color", body.color.lower())
    else:
        await redis.hdel(f"{ACCESS}account:{account}", "my_company_color")
    return MyCompany(website=website, name=name, color=body.color.lower() if body.color else None)


@router.delete("/api/account/company", status_code=204)
async def clear_my_company(request: Request) -> Response:
    account = _account(request)
    await request.app.state.access.redis.hdel(
        f"{ACCESS}account:{account}", "my_company_website", "my_company_name", "my_company_color"
    )
    return Response(status_code=204)


class ForYou(BaseModel):
    status: str  # "ready", "none" (not written yet) or "no_company" (none set)
    take: Take | None = None
    company: MyCompany | None = None


async def _report(request: Request, slug: str) -> Report:
    from app.articles import _report as readable

    return await readable(request, slug)  # whoever may read the report's article may read this


@router.get("/api/reports/{slug}/for-you", responses={404: {}})
async def get_for_you(slug: str, request: Request) -> ForYou:
    from app.free_tier import is_free

    account = _account(request)
    report = await _report(request, slug)
    me = await my_company(request.app.state.access.redis, account)
    if me is None:
        return ForYou(status="no_company")
    free = await is_free(account, request.app.state.access)
    raw = await request.app.state.store.redis.get(await take_key(request.app.state.store, report, me, free))
    return (
        ForYou(status="ready", take=Take.model_validate_json(raw), company=me)
        if raw
        else ForYou(status="none", company=me)
    )


@router.post("/api/reports/{slug}/for-you", responses={404: {}, 409: {}, 503: {}})
async def make_for_you(slug: str, request: Request) -> ForYou:
    from app.ask import _services
    from app.free_tier import is_free

    account = _account(request)
    report = await _report(request, slug)
    redis = request.app.state.store.redis
    me = await my_company(request.app.state.access.redis, account)
    if me is None:
        return ForYou(status="no_company")
    free = await is_free(account, request.app.state.access)
    key = await take_key(request.app.state.store, report, me, free)
    raw = await redis.get(key)
    if raw:
        return ForYou(status="ready", take=Take.model_validate_json(raw), company=me)
    if not await redis.set(f"{key}:making", "1", nx=True, ex=MAKING_SECONDS):
        raise HTTPException(409, "It's being written. Try again in a few seconds.")
    try:
        take = await write_take(request.app.state.store, _services(request).llm_for("writer"), report, me, free)
        await redis.set(key, take.model_dump_json(), ex=TTL_SECONDS)
        return ForYou(status="ready", take=take, company=me)
    except HTTPException:
        raise
    except Exception:
        log.exception("Couldn't write %s for %s", report.slug, me.website)
        raise HTTPException(503, "Couldn't write it right now. Try again in a minute.") from None
    finally:
        await redis.delete(f"{key}:making")
