"""Watches: a paid account's companies, re-researched every month, with a "what changed" email.

  GET    /api/watches            your watched companies
  PUT    /api/watches/{slug}     watch a report you can open; Pro and up
  DELETE /api/watches/{slug}     stop watching

Every hour the worker runs `run_due_watches` (an arq cron job): each watch that's due gets a
new run for its account, counted against the account's monthly reports like any other (and
refunded if it fails). When the run finishes, `email_changes` emails the account what
changed since the version before in its history: the overall score, each dimension that
moved, rivals added or dropped, and both headlines, with the new PDF attached. Then the
watch is due again a month later. If the account's plan no longer includes watches, the
watch is dropped; if its reports for the month are used up, it tries again the next day.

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
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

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
RETRY_SECONDS = 86400
DUE = f"{KEY}watches:due"

router = APIRouter(prefix="/api/watches")


class Watch(BaseModel):
    slug: str
    company: str
    website: str | None = None  # re-researched by its website when the report has one
    competitors: list[str] | None = None  # the rivals chosen for the report, if any (kept for each run)
    added_at: datetime
    next_at: datetime
    last_run_at: datetime | None = None


class NewWatch(BaseModel):
    """Older clients send the company and website; both are ignored (they come from the report)."""

    company: str | None = Field(None, max_length=80)
    website: str | None = Field(None, max_length=2000)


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
    if any(w.slug == slug for w in existing):
        return next(w for w in existing if w.slug == slug)
    # A team's members share its watches (app/teams.py): the limit counts them all.
    watched = sum([len(await list_watches(access, who)) for who in await access.circle(account)])
    if watched >= limits.watches:
        who = "Your team is" if watched > len(existing) else "You're"
        raise HTTPException(409, f"{who} watching {limits.watches} companies, the most your plan allows.")
    now = datetime.now(UTC)
    watch = Watch(
        slug=slug,
        company=report.company,
        website=report.website,
        competitors=report.chosen_competitors,
        added_at=now,
        next_at=datetime.fromtimestamp(now.timestamp() + MONTH_SECONDS, UTC),
    )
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
        allowed, month, _ = await billing.charge(account)
        if not allowed:
            watch.next_at = datetime.fromtimestamp(now + RETRY_SECONDS, UTC)
            await _save(access, account, watch)
            continue
        job_id, created = await store.claim_job(watch.company, slug, account)
        if created:
            await store.set_job(job_id, "queued", charged=month, watch="1")
            await queue.enqueue_job(
                "generate_report", job_id, watch.company, slug, watch.website, watch.competitors, _job_id=job_id
            )
            started += 1
        else:
            await billing.refund(account, month)  # someone's run is already on it: join that one
            await store.add_job_viewer(job_id, account)
        watch.last_run_at = datetime.now(UTC)
        watch.next_at = datetime.fromtimestamp(now + MONTH_SECONDS, UTC)
        await _save(access, account, watch)
    return started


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


def change_message(
    company: str, old: dict[str, Any], new: dict[str, Any], name: str, report_url: str | None
) -> tuple[str, str, str]:
    """The "what changed" email: plain text and HTML, every value escaped."""

    def fmt(v: object) -> str:
        return "n/a" if v is None else f"{float(str(v)):.1f}"

    greeting = f"Hi {' '.join(name.split())[:80]}," if name and "@" not in name else "Hi,"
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
    """arq job: emails `account` what changed between the version before in its history and
    `version_id`, with the new PDF. Never raises."""
    settings: Settings = ctx["settings"]
    store: Store = ctx["store"]
    mailer: Mailer | None = ctx.get("mailer")
    if mailer is None or not settings.archive_path:
        return False
    try:
        access = AccessStore(store.redis, settings)
        address = await access.address_of(account)
        if address is None:
            return False
        reader = ArchiveReader(settings.archive_path)
        report: Report | None = await asyncio.to_thread(reader.report, version_id)
        if report is None:
            return False
        allowed = await access.versions_of(account)
        history = await asyncio.to_thread(reader.history, report.slug, allowed)
        versions: list[dict[str, Any]] = list(history["versions"]) if history else []  # type: ignore[call-overload]
        index = next((i for i, v in enumerate(versions) if v["id"] == version_id), -1)
        url = report_url_of(settings, report.slug)
        attachment = Attachment(pdf_filename(report), await report_pdf_bytes(store, report))
        if index <= 0:  # nothing earlier to compare with: the plain report email
            from app.report_email import report_message

            await mailer.send(address[0], *report_message(report, address[1], url), attachments=[attachment])
        else:
            message = change_message(report.company, versions[index - 1], versions[index], address[1], url)
            await mailer.send(address[0], *message, attachments=[attachment])
        return True
    except MailError as exc:
        log.warning("Couldn't email a watch's changes: %s", exc)
    except Exception:
        log.exception("Couldn't email a watch's changes")
    return False
