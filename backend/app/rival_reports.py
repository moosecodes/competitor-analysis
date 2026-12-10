"""Rivals' full reports: whoever created a report may open each of its rivals' own reports, free
on a paid plan.

  GET /api/reports/{slug}/rivals   each rival of a report: its website, and its own report's slug
                                   when one is cached and this account may open it (else whether
                                   one is being made); whether getting the others is free here,
                                   or needs an upgrade

A paid account's report has its rivals' reports made ahead in the background
(app/rival_prefetch.py), so the button usually finds one; asked for while it's being made, it
joins that run. Either way a rival's report starts from the research the report's run did
(app/pipeline/evidence.py).

A rival's report is asked for like any other (POST /api/reports with its website), plus
`rival_of`: the report it's a rival in. It's free, whether it's cached already (it joins the
account's reports) or a new run, when all of these hold:
- the account, or someone on its team, created that report (it's in their `reports`, which only
  a finished run of theirs adds: not a report they added, opened or were shared);
- the account is on a paid plan (a free account is asked to upgrade, so its 200 free credits
  don't turn into three to five reports each);
- the website is one of that report's rivals (as the report knows it: from the planner).
Otherwise the request is charged as usual. The per-client and daily limits still apply.
"""

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.access import KEY, AccessStore, viewer_of
from app.billing import BillingStore
from app.free_tier import limit_report, trims_for
from app.schemas import Report, slugify
from app.store import PREFIX, Store
from app.websites import normalize_website

router = APIRouter()


class RivalReport(BaseModel):
    name: str
    website: str | None  # None: unknown, so its report can't be asked for from here
    slug: str | None  # its own report, when it's cached and this account may open it
    preparing: bool = False  # no report yet, but one is being made (made ahead: app/rival_prefetch.py)


class RivalReports(BaseModel):
    free: bool  # getting a rival's report costs nothing here
    upgrade: bool  # it would, on a paid plan: a free account that created the report
    rivals: list[RivalReport]


async def created_by(access: AccessStore, account: str, *slugs: str) -> bool:
    """Whether the account, or anyone on its team, made one of these reports (a run of theirs)."""
    for who in await access.circle(account):
        for slug in slugs:
            if await access.redis.zscore(f"{KEY}account:{who}:reports", slug) is not None:
                return True
    return False


def _site(value: str | None) -> str | None:
    try:
        return normalize_website(value) if value else None
    except ValueError:
        return None


def rival_websites(report: Report) -> set[str]:
    return {site for c in report.companies if not c.is_target and (site := _site(c.website))}


async def free_rival(request: Request, store: Store, account: str, rival_of: str, website: str | None) -> bool:
    """Whether this account gets `website`'s report free, as a rival in the report `rival_of`."""
    site = _site(website)
    slug = await store.resolve(rival_of)
    report = await store.get_report(slug) if slug else None
    if site is None or report is None or site not in rival_websites(report):
        return False
    access: AccessStore = request.app.state.access
    if not await created_by(access, account, report.slug, rival_of):
        return False
    return (await BillingStore(access).state(account)).plan != "starter"


@router.get("/api/reports/{slug}/rivals")
async def rival_reports(slug: str, request: Request) -> RivalReports:
    from app.api import _may_open  # the report's own rule for who may open it

    store: Store = request.app.state.store
    access: AccessStore = request.app.state.access
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    if report is None or not await _may_open(request, store, report.slug, slug):
        raise HTTPException(404, "There's no report at this link that you can open.")
    if await trims_for(request, await store.is_featured(report.slug)):  # a free account's rivals only
        report = limit_report(report)

    viewer = viewer_of(request)
    if viewer is None:  # the admin, or an open app: nothing is charged
        free, upgrade = True, False
    else:
        made = await created_by(access, viewer, report.slug, slug)
        paid = (await BillingStore(access).state(viewer)).plan != "starter"
        free, upgrade = made and paid, made and not paid

    rivals = []
    for company in report.companies:
        if company.is_target:
            continue
        site = _site(company.website)
        own = await store.resolve(slugify(site)) if site else None
        if own and viewer is not None and not (await access.can_open(viewer, own) or await store.is_featured(own)):
            own = None
        preparing = bool(site and not own and await store.redis.exists(f"{PREFIX}inflight:{slugify(site)}"))
        rivals.append(RivalReport(name=company.name, website=site, slug=own, preparing=preparing))
    return RivalReports(free=free, upgrade=upgrade, rivals=rivals)
