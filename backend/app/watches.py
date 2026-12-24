"""Watches: a paid account's companies, re-researched every month, with a "what changed" email.

  GET    /api/watches            your watched companies
  PUT    /api/watches/{slug}     watch a report you can open; Pro and up
  DELETE /api/watches/{slug}     stop watching
  GET|PUT|DELETE /api/alerts/slack    where "what changed" also goes in Slack {url}: an
                                 incoming-webhook address (https://hooks.slack.com/services/…)
  POST   /api/alerts/slack/test   send a test message there

A watch runs monthly or weekly (`frequency`; each run costs a report's credits). After each run
the account gets the changes by email, and in Slack when it has a webhook set.

Every hour the worker runs `run_due_watches` (an arq cron job): each watch that's due gets a
new run for its account, paid in its credits like any other report (and
refunded if it fails). When the run finishes, `email_changes` emails the account what
changed since the version before in its history: the overall score, each dimension that
moved, rivals added or dropped, and both headlines, with the new PDF attached. Then the
watch is due again a month later. If the account's plan no longer includes watches, the
watch is dropped; if its credits for the month are used up, it tries again the next day.

What gets re-researched always comes from the report itself (its company, website and any
competitors chosen for it), never from the request: a watch can't point a run at another
company under someone else's report. When a watch runs, it reads them again from the report
cached at that slug, if there still is one.

Keys (under `compete:access:`):
  account:{account}:watches   Hash: slug -> Watch JSON
  watches:due                 Sorted set: "{account}|{slug}" by when it's next due (unix)
"""

import asyncio
import logging
import re
import time
from datetime import UTC, datetime
from html import escape
from typing import Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app import locks
from app.access import KEY, AccessStore, viewer_of
from app.archive import ArchiveReader
from app.billing import BillingStore, own_account
from app.config import Settings
from app.mailer import Attachment, Mailer, MailError
from app.report_files import pdf_filename, report_pdf_bytes, report_url_of
from app.reports import NOT_AVAILABLE
from app.schemas import Report, slugify
from app.store import Store

log = logging.getLogger("compete.watches")

MONTH_SECONDS = 30 * 86400
WEEK_SECONDS = 7 * 86400
SLACK_PREFIX = "https://hooks.slack.com/services/"  # the only host a Slack message is sent to
RETRY_SECONDS = 86400
DUE = f"{KEY}watches:due"

router = APIRouter(prefix="/api/watches")
alerts_router = APIRouter(prefix="/api/alerts")  # where a watch's changes also go (Slack)


class Watch(BaseModel):
    slug: str
    company: str
    website: str | None = None  # re-researched by its website when the report has one
    competitors: list[str] | None = None  # the rivals chosen for the report, if any (kept for each run)
    frequency: Literal["monthly", "weekly"] = "monthly"
    added_at: datetime
    next_at: datetime
    last_run_at: datetime | None = None  # the last run that made a report
    last_attempt_at: datetime | None = None  # the last run started, whatever became of it
    failures: int = 0  # runs in a row that failed (reset by one that succeeds)


class NewWatch(BaseModel):
    """Older clients send the company and website; both are ignored (they come from the report)."""

    company: str | None = Field(None, max_length=80)
    website: str | None = Field(None, max_length=2000)
    frequency: Literal["monthly", "weekly"] | None = None


def _watches_key(account: str) -> str:
    return f"{KEY}account:{account}:watches"


async def list_watches(access: AccessStore, account: str) -> list[Watch]:
    raw: dict[str, str] = await access.redis.hgetall(_watches_key(account))  # type: ignore[misc]
    return sorted((Watch.model_validate_json(v) for v in raw.values()), key=lambda w: w.company.lower())


async def _save(access: AccessStore, account: str, watch: Watch) -> None:
    pipe = access.redis.pipeline()
    pipe.hset(_watches_key(account), watch.slug, watch.model_dump_json())
    pipe.zadd(DUE, {f"{account}|{watch.slug}": watch.next_at.timestamp()})
    await pipe.execute()


async def _remove(access: AccessStore, account: str, slug: str) -> bool:
    pipe = access.redis.pipeline()
    pipe.hdel(_watches_key(account), slug)
    pipe.zrem(DUE, f"{account}|{slug}")
    removed, _ = await pipe.execute()
    return bool(removed)


def _watcher(request: Request) -> tuple[AccessStore, str]:
    account = own_account(request)
    if account is None:  # only in an open app, which has no accounts
        raise HTTPException(403, "Watches need an account: sign in with Google or email.")
    return request.app.state.access, account


@router.get("")
async def my_watches(request: Request) -> list[Watch]:
    access, account = _watcher(request)
    return await list_watches(access, account)


async def _openable_report(request: Request, slug: str) -> Report | None:
    """The report at `slug` (or what replaced it), if this request may open it."""
    store: Store = request.app.state.store
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    if report is None:
        return None
    if await store.is_featured(report.slug) or viewer_of(request) is None:
        return report
    viewer = viewer_of(request)
    return report if viewer and await request.app.state.access.can_open(viewer, report.slug, slug) else None


@router.put("/{slug}", responses={403: {}, 404: {}, 409: {}})
async def watch(slug: str, request: Request, body: NewWatch | None = None) -> Watch:
    access, account = _watcher(request)
    limits = await BillingStore(access).limits(account)
    if limits.watches == 0:
        raise HTTPException(403, "Monthly watches are part of the Pro plan.")
    report = await _openable_report(request, slugify(slug))
    if report is None:
        raise HTTPException(404, NOT_AVAILABLE)
    slug = report.slug
    existing = await list_watches(access, account)
    if found := next((w for w in existing if w.slug == slug), None):
        if body is not None and body.frequency and body.frequency != found.frequency:  # how often, changed
            found.frequency = body.frequency
            found.next_at = datetime.fromtimestamp(time.time() + _interval(found), UTC)
            await _save(access, account, found)
        return found
    # A team's members share its watches (app/teams.py): the limit counts them all. Counted and
    # saved under the circle's lock, so two requests can't both take the last place.
    circle = await access.circle(account)
    async with locks.hold(access.redis, f"{KEY}watches:admit:{circle[0]}"):
        watched = sum([len(await list_watches(access, who)) for who in circle])
        if not any(w.slug == slug for w in await list_watches(access, account)) and watched >= limits.watches:
            who = "Your team is" if watched > len(existing) else "You're"
            raise HTTPException(409, f"{who} watching {limits.watches} companies, the most your plan allows.")
        return await _add_watch(access, account, report, body)


async def _add_watch(access: AccessStore, account: str, report: Report, body: Any) -> Watch:
    slug = report.slug
    now = datetime.now(UTC)
    watch = Watch(
        slug=slug,
        company=report.company,
        website=report.website,
        competitors=report.chosen_competitors,
        frequency=(body.frequency if body and body.frequency else "monthly"),
        added_at=now,
        next_at=now,  # set just below, from the frequency
    )
    watch.next_at = datetime.fromtimestamp(now.timestamp() + _interval(watch), UTC)
    await _save(access, account, watch)
    return watch


@router.delete("/{slug}", status_code=204, responses={404: {}})
async def unwatch(slug: str, request: Request) -> None:
    access, account = _watcher(request)
    if not await _remove(access, account, slugify(slug)):
        raise HTTPException(404, "You're not watching that company.")


# ------------------------------------------------------------------ the worker's side


async def run_due_watches(ctx: dict[str, Any]) -> int:
    """arq cron job (hourly): starts a run for each watch that's due. Returns how many."""
    store: Store = ctx["store"]
    settings: Settings = ctx["settings"]
    queue = ctx.get("queue")
    if queue is None:
        return 0
    access = AccessStore(store.redis, settings)
    billing = BillingStore(access)
    now = time.time()
    started = 0
    for member in await store.redis.zrangebyscore(DUE, 0, now):
        account, _, slug = str(member).rpartition("|")
        raw = await store.redis.hget(_watches_key(account), slug)  # type: ignore[misc]
        if raw is None:
            await store.redis.zrem(DUE, member)
            continue
        watch = Watch.model_validate_json(raw)
        current = await store.get_report(await store.resolve(slug) or slug)
        if current is not None:  # what the report is now, not what was stored (or once sent)
            watch.company, watch.website, watch.competitors = (
                current.company,
                current.website,
                current.chosen_competitors,
            )
        if (await billing.limits(account)).watches == 0:
            await _remove(access, account, slug)  # the plan no longer includes watches
            log.info("Dropped a watch on %s: the account's plan has no watches", slug)
            continue
        # The same identity a search for this company would claim (its website), so a watch's run
        # and an interactive request join one run instead of researching it twice.
        from app.reports import request_identity

        identity = request_identity(watch.website, slug, watch.competitors) if watch.website else slug
        job_id, created = await store.claim_job(watch.company, identity, account)
        if created:
            allowed, _, _ = await billing.charge(account, job=store.job_key(job_id))
            if not allowed:
                await store.finish_job(job_id, "failed", {"message": "Insufficient credits", "kind": "quota"})
                watch.next_at = datetime.fromtimestamp(now + RETRY_SECONDS, UTC)
                await _save(access, account, watch)
                continue
            await store.note_job(job_id, watch="1")
            await store.add_job_watcher(job_id, account, slug)
            try:
                await queue.enqueue_job(
                    "generate_report", job_id, watch.company, identity, watch.website, watch.competitors, _job_id=job_id
                )
            except Exception:
                if await store.reject_submission(job_id):
                    log.exception("Could not queue watch for %s", slug)
                    continue
            started += 1
        else:
            # Joining someone else's run (a watch, or a search) costs what starting it would,
            # refunded if it fails, like anyone joining a run (app/reports.py).
            already = account in await store.job_viewers(job_id)
            allowed, receipt, _ = (True, None, None) if already else await billing.charge_to_join(account)
            if not allowed:
                watch.next_at = datetime.fromtimestamp(now + RETRY_SECONDS, UTC)
                await _save(access, account, watch)
                continue
            if await store.add_job_viewer(job_id, account, receipt):
                # Each watcher is recorded, so each gets the changes email and has its schedule
                # moved on when it finishes.
                await store.add_job_watcher(job_id, account, slug)
            elif receipt:
                await billing.refund_receipt(receipt)  # it ended meanwhile: due again soon
        # An attempt, not yet a success: due again in RETRY_SECONDS unless the run reports back
        # (watch_finished), which then sets the usual interval, or a sooner retry on a failure.
        watch.last_attempt_at = datetime.now(UTC)
        watch.next_at = datetime.fromtimestamp(now + min(RETRY_SECONDS, _interval(watch)), UTC)
        await _save(access, account, watch)
    return started


FAILURE_RETRIES = 3  # failed runs in a row retried sooner; then the usual interval


async def watch_finished(access: AccessStore, account: str, slug: str, ok: bool) -> None:
    """A watch's run ended (the worker says so). A report made: the next run is the usual
    interval away. A failure: tried again after an hour, then 4, then 16, and after
    FAILURE_RETRIES failures in a row at the usual interval, so a bad week isn't a lost month."""
    try:
        raw = await access.redis.hget(_watches_key(account), slugify(slug))  # type: ignore[misc]
        if raw is None:
            return
        watch = Watch.model_validate_json(raw)
        now = time.time()
        if ok:
            watch.last_run_at, watch.failures = datetime.now(UTC), 0
            wait = _interval(watch)
        else:
            watch.failures += 1
            wait = (
                _interval(watch)
                if watch.failures > FAILURE_RETRIES
                else min(3600 * 4 ** (watch.failures - 1), _interval(watch))
            )
        watch.next_at = datetime.fromtimestamp(now + wait, UTC)
        await _save(access, account, watch)
    except Exception:
        log.exception("Couldn't reschedule the watch on %s", slug)


# Words that don't tell companies apart: the model writes "Advanced Micro Devices, Inc." one
# month and "Advanced Micro Devices, Inc. (AMD)" the next.
_LEGAL_WORDS = frozenset(
    {"the", "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "llc", "plc"}
    | {"ag", "se", "sa", "nv", "bv", "gmbh", "kg", "holdings", "group"}
)


def _name_key(name: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", name.lower().replace("&", " and ")).split()
    kept = [w for w in words if w not in _LEGAL_WORDS]
    return " ".join(kept or words)


def _name_keys(name: str) -> set[str]:
    """Ways to recognize a rival's name: the name without its legal form, and any name in
    brackets after it ("AMD" in "Advanced Micro Devices, Inc. (AMD)")."""
    bracketed = re.findall(r"\(([^)]*)\)", name)
    keys = {_name_key(re.sub(r"\([^)]*\)", " ", name)), *map(_name_key, bracketed)}
    return {k for k in keys if k}


def _rival_changes(old: list[str], new: list[str]) -> tuple[list[str], list[str]]:
    """(newly compared with, no longer compared with), not counting a rival that's only
    named differently."""
    old_keys = [_name_keys(n) for n in old]
    new_keys = [_name_keys(n) for n in new]
    added = [n for n, keys in zip(new, new_keys, strict=True) if not any(keys & k for k in old_keys)]
    dropped = [n for n, keys in zip(old, old_keys, strict=True) if not any(keys & k for k in new_keys)]
    return sorted(set(added)), sorted(set(dropped))


def _dimension_changes(old: dict[str, int], new: dict[str, int]) -> list[tuple[str, int, int]]:
    return [(d, old[d], new[d]) for d in new if d in old and new[d] != old[d]]


def _interval(watch: Watch) -> int:
    return WEEK_SECONDS if watch.frequency == "weekly" else MONTH_SECONDS


def change_lines(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    """What changed between two versions (from the archive's history), one line each."""

    def fmt(v: object) -> str:
        return "n/a" if v is None else f"{float(str(v)):.1f}"

    then = old["generated_at"][:10]
    moved = _dimension_changes(old.get("scores") or {}, new.get("scores") or {})
    added, dropped = _rival_changes(
        [r["name"] for r in old.get("rivals") or []], [r["name"] for r in new.get("rivals") or []]
    )
    lines = [f"Overall score: {fmt(old.get('average'))} on {then} → {fmt(new.get('average'))} now."]
    if moved:
        lines.append("Scores that moved: " + "; ".join(f"{d} {a} → {b}" for d, a, b in moved) + ".")
    else:
        lines.append("No dimension's score moved.")
    if added:
        lines.append("Newly compared with: " + ", ".join(added) + ".")
    if dropped:
        lines.append("No longer compared with: " + ", ".join(dropped) + ".")
    return lines


def slack_message(
    company: str,
    old: dict[str, Any] | None,
    new: dict[str, Any],
    report_url: str | None,
    by: str | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    """The Slack message (Block Kit): what changed, or the first version's headline. `by` says
    who did it ("Regenerated by Jane Doe"), under the summary; `title` replaces the header."""
    lines = change_lines(old, new) if old else [f"First report: {new.get('headline', '')}"]
    title = title or (f"What changed: {company}" if old else f"New report: {company}")
    text = "\n".join(f"• {line}" for line in lines)
    if old:
        text += f"\n*Now:* {new.get('headline', '')}"
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": title[:150]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": _slack_escape(text)[:2900]}},
    ]
    if by:
        blocks.append({"type": "context", "elements": [{"type": "mrkdwn", "text": _slack_escape(by)[:300]}]})
    if report_url:
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {"type": "button", "text": {"type": "plain_text", "text": "Read the report"}, "url": report_url}
                ],
            }
        )
    return {"text": title, "blocks": blocks}


def _slack_escape(text: str) -> str:
    """Slack's own escaping: &, < and > (so nothing from a report turns into a link or mention)."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def change_message(
    company: str, old: dict[str, Any], new: dict[str, Any], name: str, report_url: str | None
) -> tuple[str, str, str]:
    """The "what changed" email: plain text and HTML, every value escaped."""
    greeting = f"Hi {' '.join(name.split())[:80]}," if name and "@" not in name else "Hi,"
    then = old["generated_at"][:10]
    lines = change_lines(old, new)
    subject = " ".join(f"What changed: {company}".split())[:120]
    link = f"\nRead the new report: {report_url}\n" if report_url else ""
    text = (
        f"{greeting}\n\nYou're watching {company}, so it was researched again. Here's what changed since {then}.\n\n"
        + "\n".join(lines)
        + f"\n\nThen: {old.get('headline', '')}\nNow: {new.get('headline', '')}\n{link}\n"
        "The full report is attached. Stop watching from your account page.\n"
    )
    items = "".join(f"<li>{escape(line)}</li>" for line in lines)
    link_html = f'<p><a href="{escape(report_url)}">Read the new report</a></p>' if report_url else ""
    html = (
        '<div style="font-family:system-ui,sans-serif;font-size:16px;line-height:1.5;color:#1a1a1a">'
        f"<p>{escape(greeting)}</p>"
        f"<p>You're watching <strong>{escape(company)}</strong>, so it was researched again. "
        f"Here's what changed since {escape(then)}.</p><ul>{items}</ul>"
        f'<p style="color:#5c5c5c"><strong>Then:</strong> {escape(str(old.get("headline", "")))}<br>'
        f"<strong>Now:</strong> {escape(str(new.get('headline', '')))}</p>{link_html}"
        '<p style="font-size:13px;color:#6f6f6b">The full report is attached. Stop watching from your account '
        "page.</p></div>"
    )
    return subject, text, html


async def email_changes(ctx: dict[str, Any], account: str, version_id: int) -> bool:
    """arq job: tells `account` what changed between the version before in its history and
    `version_id`: by email with the new PDF, and in Slack when it has a webhook. Never raises."""
    settings: Settings = ctx["settings"]
    store: Store = ctx["store"]
    mailer: Mailer | None = ctx.get("mailer")
    if not settings.archive_path:
        return False
    try:
        access = AccessStore(store.redis, settings)
        reader = ArchiveReader(settings.archive_path)
        report: Report | None = await asyncio.to_thread(reader.report, version_id)
        if report is None:
            return False
        allowed = await access.versions_of(account)
        history = await asyncio.to_thread(reader.history, report.slug, allowed)
        versions: list[dict[str, Any]] = list(history["versions"]) if history else []  # type: ignore[call-overload]
        index = next((i for i, v in enumerate(versions) if v["id"] == version_id), -1)
        before = versions[index - 1] if index > 0 else None
        url = report_url_of(settings, report.slug)
        if (hook := await slack_webhook(access, account)) and index >= 0:
            who = await account_label(access, account)
            by = f"Re-run monthly, set up by {who}" if who else "Re-run monthly"
            await post_to_slack(hook, slack_message(report.company, before, versions[index], url, by=by))
        address = await access.address_of(account)
        if mailer is None or not settings.email_enabled or address is None:
            return False
        attachment = Attachment(pdf_filename(report), await report_pdf_bytes(store, report))
        if before is None:  # nothing earlier to compare with: the plain report email
            from app.report_email import report_message

            await mailer.send(address[0], *report_message(report, address[1], url), attachments=[attachment])
        else:
            message = change_message(report.company, before, versions[index], address[1], url)
            await mailer.send(address[0], *message, attachments=[attachment])
        return True
    except MailError as exc:
        log.warning("Couldn't email a watch's changes: %s", exc)
    except Exception:
        log.exception("Couldn't send a watch's changes")
    return False


# ------------------------------------------------------------------ Slack
async def account_label(access: AccessStore, account: str) -> str | None:
    """How a Slack message names the account that did something: its name, else its address.
    Only ever posted to that account's own webhook."""
    known = await access.address_of(account)
    if known is None:
        return None
    email, name = known
    return " ".join((name or "").split())[:80] or email


async def slack_report(ctx: dict[str, Any], account: str, version_id: int) -> bool:
    """arq job: a finished report (new, or regenerated) in `account`'s Slack, saying who asked for
    it: what changed since the version before in its history, or the first one's headline.
    Scheduled re-runs post through `email_changes` instead. Never raises."""
    settings: Settings = ctx["settings"]
    store: Store = ctx["store"]
    if not settings.archive_path:
        return False
    try:
        access = AccessStore(store.redis, settings)
        hook = await slack_webhook(access, account)
        if hook is None:
            return False
        reader = ArchiveReader(settings.archive_path)
        report: Report | None = await asyncio.to_thread(reader.report, version_id)
        if report is None:
            return False
        allowed = await access.versions_of(account)
        history = await asyncio.to_thread(reader.history, report.slug, allowed)
        versions: list[dict[str, Any]] = list(history["versions"]) if history else []  # type: ignore[call-overload]
        index = next((i for i, v in enumerate(versions) if v["id"] == version_id), -1)
        if index < 0:
            return False
        before = versions[index - 1] if index > 0 else None
        who = await account_label(access, account) or "someone on your account"
        by, title = (
            (f"Regenerated by {who}", f"Regenerated: {report.company}")
            if before
            else (f"Requested by {who}", f"New report: {report.company}")
        )
        message = slack_message(
            report.company, before, versions[index], report_url_of(settings, report.slug), by=by, title=title
        )
        return await post_to_slack(hook, message)
    except Exception:
        log.exception("Couldn't post report version %s to Slack for %s", version_id, account)
        return False


async def slack_webhook(access: AccessStore, account: str) -> str | None:
    hook: str | None = await access.redis.hget(f"{KEY}account:{account}", "slack_webhook")  # type: ignore[misc]
    return hook if hook and hook.startswith(SLACK_PREFIX) else None


async def post_to_slack(hook: str, message: dict[str, Any]) -> bool:
    """Never raises: a failed Slack message is logged, not retried."""
    if not hook.startswith(SLACK_PREFIX):
        return False
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as http:
            response = await http.post(hook, json=message)
        if response.status_code == 200:
            return True
        log.warning("Slack refused a message: %s", response.status_code)
    except httpx.HTTPError as exc:
        log.warning("Couldn't reach Slack: %s", type(exc).__name__)
    return False


class SlackHook(BaseModel):
    url: str = Field(max_length=500)

    @field_validator("url")
    @classmethod
    def _slack_only(cls, value: str) -> str:
        value = value.strip()
        if not value.startswith(SLACK_PREFIX) or any(c.isspace() for c in value):
            raise ValueError("Use a Slack incoming-webhook address: https://hooks.slack.com/services/…")
        return value


class SlackState(BaseModel):
    connected: bool
    hint: str | None = None  # the address's last characters, to tell which one it is


@alerts_router.get("/slack")
async def get_slack(request: Request) -> SlackState:
    access, account = _watcher(request)
    hook = await slack_webhook(access, account)
    return SlackState(connected=hook is not None, hint=f"…{hook[-6:]}" if hook else None)


@alerts_router.put("/slack", responses={403: {}, 422: {}})
async def set_slack(body: SlackHook, request: Request) -> SlackState:
    access, account = _watcher(request)
    if (await BillingStore(access).limits(account)).watches == 0:
        raise HTTPException(403, "Slack alerts are part of the Pro plan.")
    await access.redis.hset(f"{KEY}account:{account}", "slack_webhook", body.url)  # type: ignore[misc]
    return SlackState(connected=True, hint=f"…{body.url[-6:]}")


@alerts_router.delete("/slack", status_code=204)
async def remove_slack(request: Request) -> None:
    access, account = _watcher(request)
    await access.redis.hdel(f"{KEY}account:{account}", "slack_webhook")  # type: ignore[misc]


@alerts_router.post("/slack/test", responses={404: {}, 502: {}})
async def test_slack(request: Request) -> dict[str, bool]:
    access, account = _watcher(request)
    hook = await slack_webhook(access, account)
    if hook is None:
        raise HTTPException(404, "Add a Slack webhook first.")
    sent = await post_to_slack(
        hook, {"text": "Compete is connected: what changes in the companies you watch will show up here."}
    )
    if not sent:
        raise HTTPException(502, "Slack didn't accept the message. Check the webhook address.")
    return {"sent": True}
