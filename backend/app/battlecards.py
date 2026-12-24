"""Battlecards: a one-page sales card for winning against one rival in a report.

  GET /api/reports/{slug}/battlecards/{rival}       the card (JSON), made on first request
  GET /api/reports/{slug}/battlecards/{rival}/pdf   the same card as a one-page PDF

`rival` is the rival's slug ("amd" for "AMD"). The card is written from the report (its
findings, profiles and SWOT) and the passages closest to that rival (app/ask.py's retrieval
over the archived passages), every point citing the report's own numbered sources, then
fact-checked like a report: points their sources don't back are left out. A card is made once
per report version and kept as long as the report is cached.

Made ahead: when a report a Pro (or higher) account asked for is finished, the worker makes a
card for every rival straight away (`make_cards`, app/worker.py), so a card opens at once and
the report's PDF includes them (app/report_pdf.py). A card that isn't ready yet (the worker
still on it, or a report from before) is made when it's first opened; a lock keeps the worker
and a viewer from making the same card twice.

Pro and up (a free account sees an upgrade card instead); only rivals in the copy the account
may see (a free copy's hidden rivals have no card).
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, HTTPException, Request, Response

from app import locks
from app.access import viewer_of
from app.archive import ReportArchive
from app.ask import PASSAGE_CHARS, _services, closest, pieces
from app.billing import BillingStore
from app.pipeline import prompts
from app.reports import NOT_AVAILABLE
from app.schemas import Battlecard, BattlecardDraft, CitedPoint, Report, slugify
from app.store import PREFIX, Store

if TYPE_CHECKING:
    from app.config import Settings

log = logging.getLogger("compete.battlecards")

PASSAGES_PER_CARD = 18
MAKING_SECONDS = 180  # how long the lock on a card being made lasts (a card takes ~10-30 s)
CARDS_AT_ONCE = 3  # cards the worker makes at the same time
UPGRADE = "Battlecards are part of the Pro plan."

router = APIRouter()


class CardUnavailable(Exception):
    """The AI service failed while making a card."""


def _key(report: Report, rival: str) -> str:
    return f"{PREFIX}battlecard:{report.slug}:{int(report.generated_at.timestamp())}:{rival}"


def rivals_of(report: Report) -> list[tuple[str, str, str | None]]:
    """(slug, name, website) of each rival in the report, in its order."""
    return [(slugify(c.name), c.name, c.website) for c in report.companies if not c.is_target]


async def cached_cards(store: Store, report: Report) -> list[Battlecard]:
    """The cards already made for this report version, in the report's order of rivals."""
    found = []
    for rival, _name, _site in rivals_of(report):
        if raw := await store.redis.get(_key(report, rival)):
            found.append(Battlecard.model_validate_json(raw))
    return found


async def card_for(
    store: Store, services: Any, report: Report, rival: str, name: str, website: str | None
) -> Battlecard:
    """The card, from the cache, or made now (waiting for it instead when someone else is
    making it). Raises CardUnavailable when the AI service fails."""
    key = _key(report, rival)
    if cached := await store.redis.get(key):
        return Battlecard.model_validate_json(cached)
    lock = f"{key}:making"
    me = locks.token()
    # Only the one holding the lock makes the card. Everyone else waits for it, and if it
    # disappears without a card (that maker failed), tries to take the lock again, so several
    # waiters never all start generating at once.
    for _ in range(MAKING_SECONDS):
        if await locks.acquire(store.redis, lock, me, MAKING_SECONDS):
            break
        await asyncio.sleep(1)
        if cached := await store.redis.get(key):
            return Battlecard.model_validate_json(cached)
    else:
        raise CardUnavailable("The battlecard is taking too long to make. Try again in a minute.")
    try:
        if cached := await store.redis.get(key):  # made while this one waited for the lock
            return Battlecard.model_validate_json(cached)
        card = await make_card(store.settings, services, report, name, website)
        await store.redis.set(key, card.model_dump_json(), ex=store.settings.report_ttl_hours * 3600)
        return card
    finally:
        await locks.release(store.redis, lock, me)  # only this one's: never another maker's


async def make_cards(store: Store, services: Any, report: Report) -> int:
    """Makes every rival's card that isn't made yet (the worker, after a report). Never raises;
    returns how many cards the report has now."""
    gate = asyncio.Semaphore(CARDS_AT_ONCE)

    async def one(rival: str, name: str, website: str | None) -> bool:
        async with gate:
            try:
                await card_for(store, services, report, rival, name, website)
                return True
            except Exception:
                log.warning("Couldn't make the %s battlecard for %s ahead", name, report.slug, exc_info=True)
                return False

    made = await asyncio.gather(*(one(*r) for r in rivals_of(report)))
    return sum(made)


def _notes(report: Report, rival_name: str) -> str:
    """What the report itself says that a battlecard needs, with its citations."""

    def lines(points: list[CitedPoint]) -> str:
        return "\n".join(f"- {p.text} [{', '.join(f'S{i}' for i in p.source_ids)}]" for p in points)

    parts = [f"Headline: {report.headline}", f"Key findings:\n{lines(report.key_findings)}"]
    for c in report.companies:
        if c.is_target or c.name == rival_name:
            parts.append(
                f"{c.name}: {c.tagline}. {c.description}\n"
                f"Strengths:\n{lines(c.strengths)}\nWeaknesses:\n{lines(c.weaknesses)}"
            )
    parts.append(f"Threats to {report.company}:\n{lines(report.swot.threats)}")
    return "\n\n".join(parts)


async def make_card(
    settings: "Settings", services: Any, report: Report, rival_name: str, rival_website: str | None
) -> Battlecard:
    from app.pipeline.errors import ServiceFailure
    from app.pipeline.graph import RunContext
    from app.pipeline.state import Chunk
    from app.pipeline.verify import Claim, check

    chosen: list[tuple[int, str]] = []
    if settings.archive_path:
        archive = ReportArchive(settings.archive_path)
        version = await archive.version_id(report)
        passages = pieces(await archive.passages(version)) if version is not None else []
        if passages and version is not None:
            question = f"{rival_name} against {report.company}: pricing, products, customers, strengths, weaknesses"
            chosen = [
                passages[i] for i in await closest(services, archive, version, passages, question, PASSAGES_PER_CARD)
            ]
    titles = {s.id: f"{s.title} ({s.domain})" for s in report.sources}
    context = "\n\n".join(f"[S{s}] {titles.get(s, '')}\n{t[:PASSAGE_CHARS]}" for s, t in chosen) or "(none kept)"
    ctx = RunContext(settings, services, None)
    user = prompts.BATTLECARD_USER.format(
        company=report.company, rival=rival_name, notes=_notes(report, rival_name), context=context
    )
    try:
        draft = await ctx.structured(BattlecardDraft, prompts.BATTLECARD_SYSTEM, user)
    except ServiceFailure as exc:
        log.warning("A battlecard for %s vs %s couldn't be made: %s", report.slug, rival_name, exc)
        raise CardUnavailable(str(exc)) from None

    known = {s.id for s in report.sources}
    lists: list[list[Any]] = [draft.why_we_win, draft.why_they_win, draft.pricing, draft.landmines, draft.recent_moves]
    for items in [*lists, draft.objections]:
        for item in items:
            item.source_ids = [i for i in dict.fromkeys(item.source_ids) if i in known]
    # Every point cites a source, as in reports; then the fact-check, on what the passages say.
    for items in lists:
        items[:] = [p for p in items if p.source_ids]
    draft.objections = [o for o in draft.objections if o.source_ids]
    checked = removed = 0
    if chosen and settings.fact_check:
        answers = [CitedPoint(text=f"{o.objection} {o.response}", source_ids=o.source_ids) for o in draft.objections]
        original = list(answers)  # claim.remove() takes a failed objection out of `answers`
        sections = [*zip(["Why we win", "Why they win", "Pricing", "Question", "Recent move"], lists, strict=True)]
        sections.append(("Objection", answers))
        claims = [
            Claim(id=n, where=where, item=p, owner=items)
            for n, (where, items, p) in enumerate(((w, i, p) for w, i in sections for p in i), start=1)
        ]
        chunks = [Chunk(source_id=s, query="", text=t) for s, t in chosen]
        verdicts = await check(ctx, claims, chunks, report.sources)
        checked = len(verdicts)
        for claim in claims:
            if claim.id in verdicts and not verdicts[claim.id].supported:
                claim.remove()
                removed += 1
        kept = {id(p) for p in answers}
        draft.objections = [o for o, p in zip(draft.objections, original, strict=True) if id(p) in kept]
    cited = {i for items in [*lists, draft.objections] for item in items for i in item.source_ids}
    return Battlecard(
        **draft.model_dump(),
        report_slug=report.slug,
        company=report.company,
        rival=rival_name,
        rival_website=rival_website,
        generated_at=datetime.now(UTC),
        checked=checked,
        removed=removed,
        sources=[s for s in report.sources if s.id in cited],
    )


async def _card(request: Request, slug: str, rival: str) -> Battlecard:
    store: Store = request.app.state.store
    access = request.app.state.access
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    viewer = viewer_of(request)
    if report is None or not (
        viewer is None or await store.is_featured(report.slug) or await access.can_open(viewer, report.slug, slug)
    ):
        raise HTTPException(404, NOT_AVAILABLE)
    if viewer is not None and (await BillingStore(access).state(viewer)).plan == "starter":
        raise HTTPException(403, UPGRADE)
    match = next((c for c in report.companies if not c.is_target and slugify(c.name) == rival), None)
    if match is None:
        raise HTTPException(404, "There's no such rival in this report.")
    try:
        return await card_for(store, _services(request), report, rival, match.name, match.website)
    except CardUnavailable:
        raise HTTPException(503, "Couldn't make the battlecard right now. Try again in a minute.") from None


@router.get("/api/reports/{slug}/battlecards/{rival}", responses={403: {}, 404: {}, 503: {}})
async def battlecard(slug: str, rival: str, request: Request) -> Battlecard:
    return await _card(request, slug, rival)


@router.get(
    "/api/reports/{slug}/battlecards/{rival}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 403: {}, 404: {}},
)
async def battlecard_pdf(slug: str, rival: str, request: Request) -> Response:
    from app.report_pdf import render_battlecard_pdf

    card = await _card(request, slug, rival)
    pdf = await asyncio.to_thread(render_battlecard_pdf, card)
    name = pdf_filename_for(card)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def pdf_filename_for(card: Battlecard) -> str:
    return f"{slugify(card.company)}-vs-{slugify(card.rival)}-battlecard.pdf"
