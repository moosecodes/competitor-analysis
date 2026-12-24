"""Emailing a finished report as a PDF to the signed-in accounts that asked for it.

The worker (app/worker.py) queues `email_report` when a run finishes: a new report or a
regenerated one. Opening a report that was already cached sends nothing. Who gets it: the
account that started the run and any others that asked for the same company while it
ran, if they're Google or confirmed email accounts; anyone can still save the PDF from the
report page.

The PDF is the one Save as PDF downloads: rendered once per report version and cached
(app/report_files.py). It goes through the same mailer as the account emails. It's a
separate job so that a slow render or email never delays or fails the report itself; if
it fails, the reason is logged and the report is unaffected.
"""

import asyncio
import logging
from html import escape
from typing import Any

from app.access import AccessStore
from app.config import Settings
from app.free_tier import is_free, limit_report
from app.mailer import Attachment, Mailer, MailError
from app.report_files import pdf_filename, report_pdf_bytes, report_url_of
from app.schemas import Report
from app.store import Store

log = logging.getLogger("compete.report_email")

EMAIL_TIMEOUT_SECONDS = 120


def wants_email(account: str | None) -> bool:
    """Accounts that can have an address: Google and email accounts (older entries in a job's
    viewers can name the guest or admin accounts there were before, which have none)."""
    return bool(account) and str(account).startswith(("google:", "email:"))


def _one_line(value: str, limit: int = 120) -> str:
    """For a subject line: no line breaks, and not too long."""
    return " ".join(value.split())[:limit]


def report_message(report: Report, name: str, report_url: str | None) -> tuple[str, str, str]:
    subject = _one_line(f"Your Compete report: {report.company}")
    greeting = f"Hi {_one_line(name, 80)}," if name and "@" not in name else "Hi,"
    link_text = f"\nRead it online: {report_url}\n" if report_url else ""
    text = (
        f"{greeting}\n\nYour competitor analysis of {report.company} is ready. The PDF is attached.\n\n"
        f"{report.headline}\n{link_text}\n"
        "You're getting this because you asked for this report while signed in to Compete.\n"
    )
    link_html = f'<p><a href="{escape(report_url)}">Read it online</a></p>' if report_url else ""
    html = (
        '<div style="font-family:system-ui,sans-serif;font-size:16px;line-height:1.5;color:#1a1a1a">'
        f"<p>{escape(greeting)}</p>"
        f"<p>Your competitor analysis of <strong>{escape(report.company)}</strong> is ready. The PDF is attached.</p>"
        f'<p style="color:#5c5c5c">{escape(report.headline)}</p>{link_html}'
        '<p style="font-size:13px;color:#6f6f6b">You\'re getting this because you asked for this report while '
        "signed in to Compete.</p></div>"
    )
    return subject, text, html


async def _the_version(
    ctx: dict[str, Any], settings: Settings, version: int, current: Report | None, slug: str
) -> Report | None:
    """The report as it was at `version`: the cached one if it's still that version, else from the archive."""
    from app.archive import ArchiveReader

    archive = ctx.get("archive")
    if current is not None and archive is not None and await archive.version_id(current) == version:
        return current
    if settings.archive_path:
        try:
            found = await asyncio.to_thread(ArchiveReader(settings.archive_path).report, version)
        except Exception:
            log.exception("Couldn't read version %s of %s from the archive", version, slug)
            found = None
        if found is not None:
            return found
    if current is not None:
        log.warning("Emailing the current %s: version %s, the one asked for, has been superseded", slug, version)
    return current


async def email_report(ctx: dict[str, Any], slug: str, accounts: list[str], version: int | None = None) -> int:
    """arq job: emails the report at `slug` as a PDF to each of `accounts` that has an
    address. Returns how many emails were sent. Never raises: failures are logged.

    `version` (its archive id) is the version the run made: if the report was refreshed before
    this job ran, that version is sent (from the archive), not the newer one at the slug. Without
    the archive, a superseded version is said in the log and the current one goes instead."""
    settings: Settings = ctx["settings"]
    store: Store = ctx["store"]
    mailer: Mailer | None = ctx.get("mailer")
    if mailer is None or not settings.email_enabled or not settings.email_reports:
        return 0
    access = AccessStore(store.redis, settings)
    recipients: dict[str, tuple[str, bool]] = {}  # email -> (name, on the free plan), so nobody gets it twice
    for account in accounts:
        if wants_email(account) and (found := await access.address_of(account)):
            recipients.setdefault(found[0], (found[1], await is_free(account, access)))
    if not recipients:
        return 0
    resolved = await store.resolve(slug)  # it may have been regenerated under a new name since
    report = await store.get_report(resolved) if resolved else None
    if version is not None:
        report = await _the_version(ctx, settings, version, report, slug)
    if report is None:
        log.warning("Not emailing %s: the report is gone", slug)
        return 0

    url = report_url_of(settings, report.slug)
    try:
        async with asyncio.timeout(EMAIL_TIMEOUT_SECONDS):
            # The same file Save as PDF downloads (app/report_files.py).
            # A free account gets the free copy (app/free_tier.py); the sample reports are whole for everyone.
            featured = await store.is_featured(report.slug)
            copies = {False: report, True: report if featured else limit_report(report)}
            attachments: dict[bool, Attachment] = {}
            sent = 0
            for email, (name, free) in recipients.items():
                if free not in attachments:
                    pdf = await report_pdf_bytes(store, copies[free])
                    attachments[free] = Attachment(pdf_filename(report), pdf)
                try:
                    await mailer.send(email, *report_message(report, name, url), attachments=[attachments[free]])
                    sent += 1
                except MailError as exc:
                    log.warning("Couldn't email report %s to an account: %s", slug, exc)
    except TimeoutError:
        log.warning("Emailing report %s took longer than %d s and was stopped", slug, EMAIL_TIMEOUT_SECONDS)
        return 0
    except Exception:
        log.exception("Couldn't email report %s", slug)
        return 0
    log.info("Emailed report %s to %d of %d accounts", slug, sent, len(recipients))
    return sent
