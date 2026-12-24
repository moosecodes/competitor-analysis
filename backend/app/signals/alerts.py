"""Alerts: signals sent to the people who track a company (stage 2,
docs/PLAN-signals-stage2.md, section D).

- Slack, straight after a check: the signals at or above the account's threshold (default 4,
  High and Critical), one message per company, through the account's Slack webhook (the one
  watches use, app/watches.py).
- A digest email, at 08:00 UTC: weekly (Mondays, the default) or daily, of the signals scored
  3 and up since the last one, grouped by company: the DIGEST_MAX most significant, saying how
  many more there were, with the link to all of them. None when there's nothing to say.

Only accounts that track the company get its alerts (a team shares the feed, not the mail),
and never system accounts. Each signal goes once per account and channel (`deliveries`): it's
claimed before it's sent, so a retried job can't send it twice. Every value is escaped.
"""

import logging
from datetime import UTC, datetime, timedelta
from html import escape
from typing import Any

from app.access import AccessStore
from app.config import Settings
from app.mailer import Mailer, MailError
from app.report_email import wants_email
from app.signals.store import Signal, SignalStore
from app.watches import _slack_escape, post_to_slack, slack_webhook

log = logging.getLogger("compete.signals")

LEVEL = {5: "Critical", 4: "High", 3: "Medium", 2: "Low", 1: "Minor"}
SOURCE = {
    "filings": "SEC filing",
    "jobs": "Job board",
    "apps": "App Store",
    "github": "GitHub",
    "news": "News",
    "pricing": "Pricing page",
    "research": "Research",
}
SLACK_MAX = 5  # signals in one Slack message
DIGEST_MIN = 3  # the digest's lowest significance
DIGEST_MAX = 30  # signals in one digest


def signals_url(settings: Settings) -> str | None:
    return f"{settings.public_url.rstrip('/')}/signals" if settings.public_url else None


# ------------------------------------------------------------------ Slack
def slack_signals_message(company: str, signals: list[Signal], url: str | None) -> dict[str, Any]:
    title = f"Signals: {company}"
    lines = []
    for s in signals[:SLACK_MAX]:
        line = f"*{LEVEL.get(s.score, '')}* · {SOURCE.get(s.source, s.source)}: {s.title}"
        if s.why:
            line += f"\n{s.why}"
        lines.append(line)
    if len(signals) > SLACK_MAX:
        lines.append(f"…and {len(signals) - SLACK_MAX} more on Signals.")
    blocks: list[dict[str, Any]] = [
        {"type": "header", "text": {"type": "plain_text", "text": title[:150]}},
        {"type": "section", "text": {"type": "mrkdwn", "text": _slack_escape("\n\n".join(lines))[:2900]}},
    ]
    buttons = [
        {"type": "button", "text": {"type": "plain_text", "text": "Evidence"}, "url": s.evidence_url}
        for s in signals[:1]
        if s.evidence_url and s.evidence_url.startswith("https://")
    ]
    if url:
        buttons.append({"type": "button", "text": {"type": "plain_text", "text": "All signals"}, "url": url})
    if buttons:
        blocks.append({"type": "actions", "elements": buttons})
    return {"text": title, "blocks": blocks}


async def alert_slack(store: SignalStore, access: AccessStore, settings: Settings, key: str, ids: list[int]) -> int:
    """Slack messages for a company's new signals, to each tracker over their threshold. Returns
    how many messages went."""
    signals = await store.signals(ids)
    if not signals:
        return 0
    sent = 0
    since = await store.subscribed_since(key)
    for account in await store.subscribers(key):
        prefs, _ = await store.prefs(account)
        if not prefs.slack_min_score:
            continue
        hook = await slack_webhook(access, account)
        started = since.get(account)
        # At the threshold now (triage may have raised it since it was found), and found since
        # this person started tracking: an old signal isn't news to someone who just started.
        wanted = [
            s for s in signals if s.score >= prefs.slack_min_score and (started is None or s.detected_at >= started)
        ]
        if not hook or not wanted:
            continue
        fresh = set(await store.claim(account, [s.id for s in wanted], "slack"))
        due = sorted((s for s in wanted if s.id in fresh), key=lambda s: -s.score)
        if not due:
            continue
        if await post_to_slack(hook, slack_signals_message(due[0].company, due, signals_url(settings))):
            sent += 1
        else:
            # Not delivered: the claim is let go, so the next check (which looks at the last few
            # days' signals again) tries once more, instead of it being lost.
            await store.release(account, [s.id for s in due], "slack")
            log.warning("Signals: Slack for %s didn't go; tried again at the next check", account)
    return sent


# ------------------------------------------------------------------ the digest
def digest_message(name: str, signals: list[Signal], url: str | None, more: int = 0) -> tuple[str, str, str]:
    """Subject, plain text and HTML: the signals grouped by company, the gravest first. `more`:
    how many lesser ones didn't fit (the digest is the DIGEST_MAX most significant), said at the
    end with the link to all of them."""
    by_company: dict[str, list[Signal]] = {}
    for s in sorted(signals, key=lambda s: (-s.score, -s.id)):
        by_company.setdefault(s.company, []).append(s)
    top = max(signals, key=lambda s: (s.score, s.id))
    others = len(signals) - 1
    subject = f"Signals: {top.company}, {top.title[:70]}" + (f", and {others} more" if others else "")
    greeting = f"Hi {' '.join(name.split())[:80]}," if name and "@" not in name else "Hi,"
    text = [greeting, "", "What changed at the companies you track:", ""]
    html = [
        f"<p>{escape(greeting)}</p>",
        "<p>What changed at the companies you track:</p>",
    ]
    for company, items in by_company.items():
        text.append(company)
        html.append(
            f'<h3 style="margin:20px 0 6px;font-size:16px">{escape(company)}</h3><ul style="padding-left:18px">'
        )
        for s in items:
            when = s.occurred_at or s.detected_at.date().isoformat()
            text.append(f"- [{LEVEL.get(s.score, '')}] {s.title} ({SOURCE.get(s.source, s.source)}, {when})")
            if s.why:
                text.append(f"  {s.why}")
            if s.evidence_url:
                text.append(f"  {s.evidence_url}")
            link = (
                f' <a href="{escape(s.evidence_url, quote=True)}">Evidence</a>'
                if s.evidence_url and s.evidence_url.startswith(("https://", "http://"))
                else ""
            )
            html.append(
                f'<li style="margin-bottom:10px"><strong>{escape(LEVEL.get(s.score, ""))}</strong> · '
                f'{escape(s.title)} <span style="color:#666">({escape(SOURCE.get(s.source, s.source))}, '
                f"{escape(when)})</span>{link}"
                + (f'<br><span style="color:#444">{escape(s.why)}</span>' if s.why else "")
                + "</li>"
            )
        html.append("</ul>")
        text.append("")
    if more:
        line = f"These are the {len(signals)} most significant. {more} more changed: see them all on Signals."
        text += [line, ""]
        html.append(f"<p>{escape(line)}</p>")
    if url:
        text += [f"All signals, and your alert settings: {url}"]
        html.append(f'<p><a href="{escape(url, quote=True)}">All signals, and your alert settings</a></p>')
    return subject, "\n".join(text), "".join(html)


async def send_digests(
    store: SignalStore, access: AccessStore, settings: Settings, mailer: Mailer | None, now: datetime | None = None
) -> int:
    """Due digests (weekly on Mondays, daily every day). Returns how many went."""
    if mailer is None or not settings.email_enabled:
        return 0
    now = now or datetime.now(UTC)
    sent = 0
    from app.billing import EXECUTIVE_PLANS, BillingStore

    billing = BillingStore(access)
    for account in await store.people():
        prefs, last = await store.prefs(account)
        if prefs.digest == "off" or (prefs.digest == "weekly" and now.weekday() != 0):
            continue
        if prefs.digest == "weekly" and (await billing.state(account)).plan in EXECUTIVE_PLANS:
            continue  # the Monday brief (app/brief.py) replaces the weekly digest
        window = timedelta(days=8 if prefs.digest == "weekly" else 2)
        since = max(last, now - window) if last else now - window
        keys = list(await store.tracked_by([account]))
        # The gravest DIGEST_MAX (undelivered is ordered by significance): a highlights digest.
        # The rest aren't lost from view: the email says how many more, and links to them all.
        everything = await store.undelivered(account, keys, "digest", DIGEST_MIN, since)
        signals, more = everything[:DIGEST_MAX], max(0, len(everything) - DIGEST_MAX)
        if not signals or not wants_email(account):
            continue
        found = await access.address_of(account)
        if not found:
            continue
        email, name = found
        fresh = set(await store.claim(account, [s.id for s in signals], "digest"))
        due = [s for s in signals if s.id in fresh]
        if not due:
            continue
        subject, text, html = digest_message(name, due, signals_url(settings), more)
        try:
            await mailer.send(email, subject, text, html)
        except MailError:
            log.exception("Signals: the digest to %s didn't go", account)
            await store.release(account, list(fresh), "digest")  # tried again next time
            continue
        sent += 1
        await store.digest_sent(account, now)
    return sent
