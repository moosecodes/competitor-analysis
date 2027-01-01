"""Visitors, by IP, and the admin's Slack channel.

Every page load asks /api/access who is signed in (app/access.py), so that call counts visits:
one visit per IP per VISIT_GAP, the first page load after half an hour without one. Known bots
and crawlers aren't counted. For each IP, the visits, when it was first and last seen, the last
page (from the request's Referer, without its query), the last browser and the last account
signed in from it. Kept in a SQLite file next to the archive (visitors.sqlite3), with a log of
each visit for the daily summary.

The admin's Slack (SLACK_ADMIN_WEBHOOK_URL, an incoming webhook; empty: no messages):
- a new visitor, the first time an IP is ever seen (at most NEW_PER_HOUR an hour; the rest are
  in the summary);
- a report a user asked for, when its run is queued (app/reports.py);
- a summary each morning (DAILY_HOUR UTC): the day before's visits, new and returning visitors,
  reports asked for, and the busiest visitors.

Kept: an IP not seen for KEEP_DAYS is deleted with its visits, by the daily summary job. Every
value in a Slack message is escaped. Never raises into a request: a failure is logged.

  GET /api/admin/visitors?limit=   the visitors, most recent first, and the totals (admin only)
"""

import asyncio
import logging
import re
import sqlite3
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, TypeVar
from urllib.parse import urlparse

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from app.access import ADMIN_ONLY
from app.config import Settings
from app.watches import _slack_escape, post_to_slack

log = logging.getLogger("compete.visitors")

T = TypeVar("T")

VISIT_GAP = timedelta(minutes=30)
NEW_PER_HOUR = 20  # new-visitor messages an hour, so a burst can't flood the channel
KEEP_DAYS = 365
DAILY_HOUR = 8  # the summary, at 08:05 UTC (app/worker.py)
TOP = 5  # the busiest visitors in the summary

BOT = re.compile(
    r"bot|crawl|spider|slurp|preview|monitor|headless|lighthouse|pingdom|uptime|curl|wget|python|httpx|"
    r"go-http|java/|okhttp|axios|node-fetch|scrapy|facebookexternalhit|embedly|quora link",
    re.I,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS visitors (
    ip TEXT PRIMARY KEY,
    visits INTEGER NOT NULL,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    last_visit_at TEXT NOT NULL,
    last_path TEXT NOT NULL DEFAULT '',
    user_agent TEXT NOT NULL DEFAULT '',
    account TEXT NOT NULL DEFAULT '',
    account_id TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS visitors_account_id ON visitors (account_id);
CREATE INDEX IF NOT EXISTS visitors_last_seen ON visitors (last_seen);
CREATE TABLE IF NOT EXISTS visits (ip TEXT NOT NULL, at TEXT NOT NULL, new INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS visits_at ON visits (at);
CREATE TABLE IF NOT EXISTS reports_asked (at TEXT NOT NULL, label TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS reports_asked_at ON reports_asked (at);
"""


class Visitor(BaseModel):
    ip: str
    visits: int
    first_seen: datetime
    last_seen: datetime  # the latest page load
    last_visit_at: datetime  # the latest one that counted as a visit
    last_path: str
    user_agent: str
    account: str  # the last account signed in from it: its name, or email
    account_id: str = ""  # that account ("google:<sub>"), so deleting it clears it here (app/account_delete.py)


class Seen(BaseModel):
    """What one page load did: counted a visit or not, and whether the IP is new."""

    counted: bool
    new: bool
    visitor: Visitor | None = None


class VisitorList(BaseModel):
    visitors: list[Visitor]
    total: int
    visits: int


def is_bot(user_agent: str) -> bool:
    return not user_agent.strip() or bool(BOT.search(user_agent))


def page_of(referer: str | None) -> str:
    """The page a request came from, as a path without its query: "/r/apple-inc"."""
    if not referer:
        return ""
    path = urlparse(referer).path or "/"
    return path[:200]


def _visitor(row: sqlite3.Row) -> Visitor:
    return Visitor(**{k: row[k] for k in row.keys()})  # noqa: SIM118 (a Row isn't a dict)


class VisitorStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        if not self._ready:
            self.path.parent.mkdir(parents=True, exist_ok=True)  # before connect: a fresh nested path
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        if not self._ready:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            db.commit()
            self._ready = True
        return db

    async def _run(self, work: Callable[[sqlite3.Connection], T]) -> T:
        def go() -> T:
            db = self._connect()
            try:
                with db:
                    return work(db)
            finally:
                db.close()

        return await asyncio.to_thread(go)

    async def seen(
        self, ip: str, path: str, user_agent: str, account: str, account_id: str = "", now: datetime | None = None
    ) -> Seen:
        """A page load from `ip`: counts a visit if it's the first in VISIT_GAP."""
        at = now or datetime.now(UTC)

        def work(db: sqlite3.Connection) -> Seen:
            row = db.execute("SELECT * FROM visitors WHERE ip = ?", (ip,)).fetchone()
            if row is None:
                db.execute(
                    "INSERT INTO visitors (ip, visits, first_seen, last_seen, last_visit_at, last_path,"
                    " user_agent, account, account_id) VALUES (?, 1, ?, ?, ?, ?, ?, ?, ?)",
                    (ip, at.isoformat(), at.isoformat(), at.isoformat(), path, user_agent, account, account_id),
                )
                db.execute("INSERT INTO visits (ip, at, new) VALUES (?, ?, 1)", (ip, at.isoformat()))
                new_row = db.execute("SELECT * FROM visitors WHERE ip = ?", (ip,)).fetchone()
                return Seen(counted=True, new=True, visitor=_visitor(new_row))
            counted = at - datetime.fromisoformat(row["last_visit_at"]) >= VISIT_GAP
            db.execute(
                "UPDATE visitors SET visits = visits + ?, last_seen = ?, last_visit_at = ?, last_path = ?,"
                " user_agent = ?, account = CASE WHEN ? = '' THEN account ELSE ? END,"
                " account_id = CASE WHEN ? = '' THEN account_id ELSE ? END WHERE ip = ?",
                (
                    int(counted),
                    at.isoformat(),
                    at.isoformat() if counted else row["last_visit_at"],
                    path or row["last_path"],
                    user_agent,
                    account,
                    account,
                    account_id,
                    account_id,
                    ip,
                ),
            )
            if counted:
                db.execute("INSERT INTO visits (ip, at, new) VALUES (?, ?, 0)", (ip, at.isoformat()))
            updated = db.execute("SELECT * FROM visitors WHERE ip = ?", (ip,)).fetchone()
            return Seen(counted=counted, new=False, visitor=_visitor(updated))

        return await self._run(work)

    async def forget_account(self, account_id: str) -> int:
        """A deleted account: its name goes from every IP it was seen on (the visits stay)."""
        return await self._run(
            lambda db: (
                db.execute(
                    "UPDATE visitors SET account = '', account_id = '' WHERE account_id = ?", (account_id,)
                ).rowcount
            )
        )

    async def report_asked(self, label: str, now: datetime | None = None) -> None:
        at = (now or datetime.now(UTC)).isoformat()
        await self._run(lambda db: db.execute("INSERT INTO reports_asked (at, label) VALUES (?, ?)", (at, label[:200])))

    async def visitors(self, limit: int = 500) -> VisitorList:
        def work(db: sqlite3.Connection) -> VisitorList:
            rows = db.execute("SELECT * FROM visitors ORDER BY last_seen DESC LIMIT ?", (limit,)).fetchall()
            total, visits = db.execute("SELECT COUNT(*), COALESCE(SUM(visits), 0) FROM visitors").fetchone()
            return VisitorList(visitors=[_visitor(r) for r in rows], total=total, visits=visits)

        return await self._run(work)

    async def day(self, day: date) -> dict[str, Any]:
        """One UTC day's numbers, for the summary."""
        start = datetime(day.year, day.month, day.day, tzinfo=UTC)
        lo, hi = start.isoformat(), (start + timedelta(days=1)).isoformat()

        def work(db: sqlite3.Connection) -> dict[str, Any]:
            visits, visitors, new = db.execute(
                "SELECT COUNT(*), COUNT(DISTINCT ip), COALESCE(SUM(new), 0) FROM visits WHERE at >= ? AND at < ?",
                (lo, hi),
            ).fetchone()
            top = db.execute(
                "SELECT v.ip, COUNT(*) AS n, MAX(x.visits) AS total, MAX(x.account) AS account FROM visits v"
                " JOIN visitors x ON x.ip = v.ip WHERE v.at >= ? AND v.at < ? GROUP BY v.ip ORDER BY n DESC, v.ip"
                " LIMIT ?",
                (lo, hi, TOP),
            ).fetchall()
            reports = db.execute(
                "SELECT label FROM reports_asked WHERE at >= ? AND at < ? ORDER BY at", (lo, hi)
            ).fetchall()
            return {
                "visits": visits,
                "visitors": visitors,
                "new": new,
                "returning": visitors - new,
                "top": [dict(r) for r in top],
                "reports": [r["label"] for r in reports],
            }

        return await self._run(work)

    async def new_in_last_hour(self, now: datetime | None = None) -> int:
        since = ((now or datetime.now(UTC)) - timedelta(hours=1)).isoformat()
        return await self._run(
            lambda db: db.execute("SELECT COUNT(*) FROM visits WHERE new = 1 AND at >= ?", (since,)).fetchone()[0]
        )

    async def prune(self, now: datetime | None = None) -> int:
        """Deletes IPs not seen for KEEP_DAYS, with their visits, and older visit and report logs."""
        cutoff = ((now or datetime.now(UTC)) - timedelta(days=KEEP_DAYS)).isoformat()

        def work(db: sqlite3.Connection) -> int:
            gone = db.execute("DELETE FROM visitors WHERE last_seen < ?", (cutoff,)).rowcount
            db.execute("DELETE FROM visits WHERE at < ? OR ip NOT IN (SELECT ip FROM visitors)", (cutoff,))
            db.execute("DELETE FROM reports_asked WHERE at < ?", (cutoff,))
            return gone

        return await self._run(work)


def store_of(settings: Settings) -> VisitorStore | None:
    path = settings.visitors_db
    return VisitorStore(path) if path else None


# ------------------------------------------------------------------ Slack
_tasks: set[asyncio.Task[Any]] = set()


def _later(coro: Any) -> None:
    """Sends in the background, so a request never waits on Slack."""
    task = asyncio.get_running_loop().create_task(coro)
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


def _admin_hook(settings: Settings) -> str | None:
    return settings.slack_admin_webhook_url or None


def _link(settings: Settings, path: str) -> str:
    base = (settings.public_url or "").rstrip("/")
    return f"{base}{path}" if base and path else path


def new_visitor_message(v: Visitor, settings: Settings) -> dict[str, Any]:
    page = _slack_escape(_link(settings, v.last_path) or "an unknown page")
    who = f" (signed in as {_slack_escape(v.account)})" if v.account else ""
    agent = _slack_escape(v.user_agent[:160] or "unknown browser")
    return {"text": f":wave: New visitor {_slack_escape(v.ip)}{who} on {page}\n{agent}"}


def report_message(
    label: str, website: str | None, who: str, competitors: list[str], regenerate: bool, settings: Settings
) -> dict[str, Any]:
    what = "regenerated" if regenerate else "asked for"
    site = f" ({_slack_escape(website)})" if website else ""
    rivals = f"\nRivals: {_slack_escape(', '.join(competitors))}" if competitors else "\nRivals: chosen by the AI"
    return {"text": f":page_facing_up: {_slack_escape(who)} {what} a report on *{_slack_escape(label)}*{site}{rivals}"}


def summary_message(day: date, numbers: dict[str, Any]) -> dict[str, Any]:
    lines = [
        f"*Compete, {day.strftime('%a %-d %b %Y')}* (UTC)",
        f"Visits: {numbers['visits']} from {numbers['visitors']} visitors"
        f" ({numbers['new']} new, {numbers['returning']} returning)",
        f"Reports asked for: {len(numbers['reports'])}",
    ]
    if numbers["reports"]:
        lines.append("  " + ", ".join(_slack_escape(r) for r in numbers["reports"][:20]))
    if numbers["top"]:
        lines.append("Busiest visitors:")
        for t in numbers["top"]:
            who = f", {_slack_escape(t['account'])}" if t["account"] else ""
            lines.append(f"  {_slack_escape(t['ip'])}: {t['n']} visits that day, {t['total']} in all{who}")
    return {"text": "\n".join(lines)}


async def page_load(request: Request, account: str, account_id: str = "") -> None:
    """Called from /api/access on every page load. Never raises."""
    settings: Settings = request.app.state.settings
    visitors = getattr(request.app.state, "visitors", None)
    if visitors is None:
        return
    from app.access import client_of

    ip, agent = client_of(request)
    if is_bot(agent):
        return
    try:
        seen = await visitors.seen(ip, page_of(request.headers.get("referer")), agent, account, account_id)
        hook = _admin_hook(settings)
        if seen.new and seen.visitor and hook and await visitors.new_in_last_hour() <= NEW_PER_HOUR:
            _later(post_to_slack(hook, new_visitor_message(seen.visitor, settings)))
    except Exception:
        log.exception("Couldn't record a visit")


async def report_asked(
    request: Request, label: str, website: str | None, who: str, competitors: list[str], regenerate: bool
) -> None:
    """Called when a report's run is queued (app/reports.py). Never raises."""
    settings: Settings = request.app.state.settings
    try:
        visitors = getattr(request.app.state, "visitors", None)
        if visitors is not None:
            await visitors.report_asked(label)
        hook = _admin_hook(settings)
        if hook:
            _later(post_to_slack(hook, report_message(label, website, who, competitors, regenerate, settings)))
    except Exception:
        log.exception("Couldn't announce a report")


async def daily_summary(ctx: dict[str, Any]) -> None:
    """arq cron (app/worker.py): yesterday's numbers to the admin's Slack, then the old rows go."""
    settings: Settings = ctx["settings"]
    visitors = store_of(settings)
    if visitors is None:
        return
    yesterday = datetime.now(UTC).date() - timedelta(days=1)
    hook = _admin_hook(settings)
    if hook:
        await post_to_slack(hook, summary_message(yesterday, await visitors.day(yesterday)))
    if gone := await visitors.prune():
        log.info("Deleted %d visitors not seen for %d days", gone, KEEP_DAYS)


# ------------------------------------------------------------------ the admin's list
router = APIRouter()


@router.get("/api/admin/visitors", dependencies=ADMIN_ONLY)
async def list_visitors(request: Request, limit: Annotated[int, Query(ge=1, le=5000)] = 500) -> VisitorList:
    visitors: VisitorStore | None = getattr(request.app.state, "visitors", None)
    if visitors is None:
        return VisitorList(visitors=[], total=0, visits=0)
    return await visitors.visitors(limit)
