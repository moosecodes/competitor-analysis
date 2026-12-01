"""What a free (Starter) account sees of a report.

Reports are researched in full and shared: one per company, whoever asked for it first. A
Starter account is shown a trimmed copy: the target and its first FREE_RIVALS competitors, and
no risks or recommendations. `report.locked` says what was left out, so the page and the PDF
show an "Upgrade to Pro" placeholder in its place. Upgrading shows the whole report at once,
with no new run.

Not trimmed: the featured sample reports (public, the same for everyone), the admin, an open
app, and paid plans. The public API is a paid feature, so it always returns the full report.
"""

from fastapi import Request

from app.access import AccessStore, anonymous, viewer_of
from app.billing import BillingStore
from app.schemas import Locked, Report, renumber_citations

FREE_RIVALS = 2


def limit_report(report: Report) -> Report:
    """A trimmed copy for a Starter account; `report` itself is left as it is."""
    rivals = [c for c in report.companies if not c.is_target]
    locked = Locked(
        rivals=max(0, len(rivals) - FREE_RIVALS),
        risks=len(report.risks),
        recommendations=len(report.recommendations),
    )
    trimmed = report.model_copy(deep=True)
    shown = {c.name for c in rivals[:FREE_RIVALS]}
    trimmed.companies = [c for c in trimmed.companies if c.is_target or c.name in shown]
    trimmed.risks = []
    trimmed.recommendations = []
    # Sources only the hidden parts cited aren't listed; the rest are renumbered 1..n.
    trimmed.sources = renumber_citations(trimmed, trimmed.sources)
    trimmed.locked = locked
    return trimmed


async def is_free(account: str | None, access: AccessStore) -> bool:
    """True when `account` is on the free plan. None (the admin, an open app) never is."""
    if account is None:
        return False
    return (await BillingStore(access).state(account)).plan == "starter"


async def trims_for(request: Request, featured: bool) -> bool:
    """Whether this request is shown the trimmed report."""
    if featured or anonymous(request):
        return False
    return await is_free(viewer_of(request), request.app.state.access)
