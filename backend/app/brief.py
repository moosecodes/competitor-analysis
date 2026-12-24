"""The Monday brief: what changed among your rivals this week, why it matters, what to do.

  GET  /api/brief         your latest brief ({status: "ready", brief} | "none" | "locked")
  POST /api/brief         write this week's now, from the last 7 days (a preview: not emailed)
  POST /api/brief/email   the same, and email it to you now (once an hour), to see it as it arrives

For the CEO, who won't log in to check a feed: every Monday at 07:00 UTC (`send_briefs`, the
signals worker's cron), each account on an executive plan (billing.EXECUTIVE_PLANS) that tracks
companies gets an email of the week's signals on them (app/signals/), scored 3 and up, turned by
the model into the three changes that matter most to its company (app/your_company.py), each
with why it matters and one suggested action. Five minutes to read; the brief links into the
reports and is kept at /brief. A week with nothing scored 3 or more sends nothing. Those who get
it don't also get the weekly signals digest (app/signals/alerts.py): it replaces it.

Like the rest, it uses only what it's given: every number must be in the signals, or the
sentence goes. Each signal goes into one brief (`claim`, channel "brief"), so none repeats.

Keys (under `compete:`):
  brief:{account}:latest    the latest Brief (JSON), for /brief, kept 30 days
  brief:{account}:{week}    set once that week's brief is sent ("2026-W50")
  brief:{account}:writing   a lock while a preview is written
  brief:{account}:emailed   set for an hour after a brief is emailed on request
"""

import logging
import re
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.access import account_of
from app.articles import _numbers
from app.billing import EXECUTIVE_PLANS, BillingStore
from app.store import PREFIX
from app.your_company import my_company

log = logging.getLogger("compete.brief")

KEY = f"{PREFIX}brief:"
MIN_SCORE = 3
MAX_SIGNALS = 25
KEEP_SECONDS = 30 * 86400
WINDOW = timedelta(days=8)

SYSTEM = """You are the chief of staff to the CEO of {me}. Write their Monday brief: the three
changes among the companies they track this week that matter most to {me}, most important
first. For each: the company, what changed (one sentence), why it matters to {me} (one or two
sentences), and one concrete action to consider. Then one closing sentence.

Use only the signals given. Every number must appear in them exactly. Be decisive and brief:
the whole brief reads in two minutes. No hype, no hedging point by point."""

USER = """{me_line}
This week's signals on the companies {me} tracks (newest first):

{signals}"""


class BriefItem(BaseModel):
    company: str
    what: str = Field(description="What changed, in one sentence.")
    why: str = Field(description="Why it matters to your company, one or two sentences.")
    action: str = Field(description="One concrete action to consider, as an imperative.")


class BriefDraft(BaseModel):
    headline: str = Field(description="The week in one sentence, under 20 words.")
    items: list[BriefItem] = Field(description="The 3 changes that matter most, most important first.")
    closing: str = Field(description="One closing sentence.")


class Brief(BriefDraft):
    week: str  # "2026-W50"
    written_at: datetime
    me: str | None  # your company, when set
    signals: int  # how many signals it was written from
    model: str


def week_of(now: datetime) -> str:
    year, week, _ = now.isocalendar()
    return f"{year}-W{week:02d}"


def _source(signals: list[Any]) -> str:
    lines = []
    for s in signals:
        day = s.occurred_at or f"{s.detected_at:%Y-%m-%d}"
        why = f" Why it matters: {s.why}" if s.why else ""
        lines.append(f"- {s.company} ({day}, {s.category}, {s.score}/5): {s.title}. {s.detail}{why}".strip())
    return "\n".join(lines)


def _clean(draft: BriefDraft, known: set[str]) -> BriefDraft:
    """Leaves out every sentence with a number the signals don't have."""

    def keep(text: str) -> str:
        return " ".join(s for s in re.split(r"(?<=[.!?])\s+", text.strip()) if not (_numbers(s) - known))

    items = []
    for item in draft.items[:3]:
        what, why, action = keep(item.what), keep(item.why), keep(item.action)
        if what and action:
            items.append(BriefItem(company=item.company, what=what, why=why, action=action))
    headline = draft.headline if not (_numbers(draft.headline) - known) else "Your week among your rivals"
    return BriefDraft(headline=headline, items=items, closing=keep(draft.closing))


async def write_brief(llm: Any, me: str | None, signals: list[Any], now: datetime) -> Brief:
    source = _source(signals)
    who = me or "your company"
    me_line = f"Your company: {me}." if me else "The CEO hasn't named their company: speak to their market."
    draft, _ = await llm.structured(
        BriefDraft, SYSTEM.format(me=who), USER.format(me_line=me_line, me=who, signals=source)
    )
    draft = _clean(draft, _numbers(source) | {"5"})
    return Brief(
        **draft.model_dump(), week=week_of(now), written_at=now, me=me, signals=len(signals), model=llm.model_name
    )


async def _signals_for(signals: Any, access: Any, account: str, since: datetime) -> list[Any]:
    keys = list(await signals.tracked_by(await access.circle(account)))
    if not keys:
        return []
    found: list[Any] = await signals.undelivered(account, keys, "brief", MIN_SCORE, since)
    return found[:MAX_SIGNALS]


def email_of(brief: Brief, name: str, url: str | None) -> tuple[str, str, str]:
    """(subject, text, html) for a brief."""
    subject = f"Your Monday brief: {' '.join(brief.headline.split())[:110]}"
    text = [f"{name},", "", brief.headline, ""]
    html = [f"<p>{escape(name)},</p>", f"<h2 style='font-family:Georgia,serif'>{escape(brief.headline)}</h2>"]
    for n, item in enumerate(brief.items, start=1):
        text += [
            f"{n}. {item.company}: {item.what}",
            f"   Why it matters: {item.why}",
            f"   Consider: {item.action}",
            "",
        ]
        html.append(
            f"<p><strong>{n}. {escape(item.company)}</strong>: {escape(item.what)}<br>"
            f"<em>Why it matters:</em> {escape(item.why)}<br><em>Consider:</em> {escape(item.action)}</p>"
        )
    if brief.closing:
        text.append(brief.closing)
        html.append(f"<p>{escape(brief.closing)}</p>")
    if url:
        text += ["", f"Read it online, with the reports: {url}"]
        html.append(f"<p><a href='{escape(url)}'>Read it online, with the reports</a></p>")
    text += ["", "Written by AI from the signals on the companies you track. Compete."]
    html.append("<p style='color:#777;font-size:12px'>Written by AI from the signals on the companies you track.</p>")
    return subject, "\n".join(text), "\n".join(html)


BRIEF_TRIES = 3  # attempts at an account's brief a week (a failure, or a draft with nothing in it)
LEASE_SECONDS = 900  # one run at a time writes an account's brief


async def send_briefs(ctx: dict[str, Any], now: datetime | None = None) -> int:
    """The signals worker's cron, hourly on Mondays from 07:00 UTC and on Tuesdays: each
    executive account's brief, once a week. Returns how many went.

    The week is marked sent only once the mailer has accepted the brief. While one run works on
    an account it holds a short lease (another run skips it); a failure or an empty draft lets
    the next hourly run try again, up to BRIEF_TRIES times a week. An account with no address
    or no signals isn't marked at all: nothing was attempted."""
    from app.mailer import MailError
    from app.report_email import wants_email

    now = now or datetime.now(UTC)
    mailer, settings = ctx.get("mailer"), ctx["settings"]
    signals, access, llm = ctx["signals"], ctx["access"], ctx["llm"]
    if mailer is None or not settings.email_enabled:
        return 0
    billing = BillingStore(access)
    url = f"{settings.public_url.rstrip('/')}/brief" if settings.public_url else None
    week, sent = week_of(now), 0
    redis = access.redis
    for account in await signals.people():
        if not wants_email(account) or (await billing.state(account)).plan not in EXECUTIVE_PLANS:
            continue
        done, lease, tries = f"{KEY}{account}:{week}", f"{KEY}{account}:{week}:sending", f"{KEY}{account}:{week}:tries"
        if await redis.exists(done) or int(await redis.get(tries) or 0) >= BRIEF_TRIES:
            continue  # this week's went, or has been tried enough
        found = await access.address_of(account)
        due = await _signals_for(signals, access, account, now - WINDOW)
        if not found or not due:
            continue
        if not await redis.set(lease, "1", nx=True, ex=LEASE_SECONDS):
            continue  # another run is on it
        try:
            await redis.incr(tries)
            await redis.expire(tries, KEEP_SECONDS)
            me = await my_company(redis, account)
            try:
                brief = await write_brief(llm, me.name if me else None, due, now)
                if not brief.items:
                    continue  # nothing to say this time: the next run tries again
                subject, text, html = email_of(brief, found[1], url)
                await mailer.send(found[0], subject, text, html)
            except (MailError, Exception):
                log.exception("The brief to %s didn't go", account)
                continue  # tried again at the next run
            await redis.set(done, "1", ex=KEEP_SECONDS)
            await signals.claim(account, [s.id for s in due], "brief")
            await redis.set(f"{KEY}{account}:latest", brief.model_dump_json(), ex=KEEP_SECONDS)
            sent += 1
        finally:
            await redis.delete(lease)
    return sent


async def send_briefs_job(ctx: dict[str, Any]) -> int:
    """Hourly on Mondays (from 07:00 UTC) and Tuesdays: a run after a failed one retries it."""
    now = datetime.now(UTC)
    if ctx.get("access") is None or not ((now.weekday() == 0 and now.hour >= 7) or now.weekday() == 1):
        return 0
    sent = await send_briefs(ctx, now)
    if sent:
        log.info("Monday briefs sent: %s", sent)
    return sent


# ------------------------------------------------------------------ routes
router = APIRouter(prefix="/api/brief")
LOCKED = "The Monday brief is part of the Executive plan."


class BriefState(BaseModel):
    status: str  # "ready", "none" (nothing yet) or "locked" (not on an executive plan)
    brief: Brief | None = None


async def _executive(request: Request) -> str:
    from app.access import session_of

    account = account_of(request)
    if account is None:
        raise HTTPException(401, "Sign in to read your brief.")
    session = session_of(request)
    admin = session is not None and session.role == "admin"
    if not admin and (await BillingStore(request.app.state.access).state(account)).plan not in EXECUTIVE_PLANS:
        raise HTTPException(403, LOCKED)
    return account


@router.get("")
async def get_brief(request: Request) -> BriefState:
    try:
        account = await _executive(request)
    except HTTPException as exc:
        if exc.status_code == 403:
            return BriefState(status="locked")
        raise
    raw = await request.app.state.access.redis.get(f"{KEY}{account}:latest")
    return BriefState(status="ready", brief=Brief.model_validate_json(raw)) if raw else BriefState(status="none")


@router.post("/email", responses={403: {}, 409: {}, 429: {}, 503: {}})
async def email_now(request: Request, response: Response) -> BriefState:
    """This week's brief, written now and emailed to you, as Monday's will be (once an hour)."""
    from app.mailer import MailError

    account = await _executive(request)
    access = request.app.state.access
    settings = request.app.state.settings
    mailer = request.app.state.mailer
    if mailer is None or not settings.email_enabled:
        raise HTTPException(409, "Email isn't set up here.")
    found = await access.address_of(account)
    if not found:
        raise HTTPException(409, "There's no email address on this account.")
    if not await access.redis.set(f"{KEY}{account}:emailed", "1", nx=True, ex=3600):
        raise HTTPException(429, "Your brief was emailed in the last hour: check your inbox.")
    try:
        state = await write_now(request, response)
    except BaseException:
        # Not written (being written already, or the model failed): nothing was emailed, so the
        # hour's cooldown doesn't start. It's kept only once the mailer accepts the brief.
        await access.redis.delete(f"{KEY}{account}:emailed")
        raise
    if state.brief is None or not state.brief.items:
        await access.redis.delete(f"{KEY}{account}:emailed")
        return state
    url = f"{settings.public_url.rstrip('/')}/brief" if settings.public_url else None
    subject, text, html = email_of(state.brief, found[1], url)
    try:
        await mailer.send(found[0], subject, text, html)
    except MailError:
        await access.redis.delete(f"{KEY}{account}:emailed")
        raise HTTPException(503, "Couldn't send the email right now. Try again in a minute.") from None
    return state


@router.post("", responses={403: {}, 409: {}, 503: {}})
async def write_now(request: Request, response: Response) -> BriefState:
    """This week's brief, now, from the last 7 days' signals (not emailed, and its signals still
    go into Monday's)."""
    from app.ask import _services
    from app.signals.api import _store

    account = await _executive(request)
    access = request.app.state.access
    lock = f"{KEY}{account}:writing"
    if not await access.redis.set(lock, "1", nx=True, ex=120):
        raise HTTPException(409, "It's being written. Try again in a few seconds.")
    try:
        if not request.app.state.settings.signals_db:
            return BriefState(status="none")
        now = datetime.now(UTC)
        due = await _signals_for(_store(request), access, account, now - timedelta(days=7))
        if not due:
            return BriefState(status="none")
        me = await my_company(access.redis, account)
        brief = await write_brief(_services(request).llm_for("writer"), me.name if me else None, due, now)
        await access.redis.set(f"{KEY}{account}:latest", brief.model_dump_json(), ex=KEEP_SECONDS)
        return BriefState(status="ready", brief=brief)
    except HTTPException:
        raise
    except Exception:
        log.exception("Couldn't write %s's brief", account)
        raise HTTPException(503, "Couldn't write the brief right now. Try again in a minute.") from None
    finally:
        await access.redis.delete(lock)
