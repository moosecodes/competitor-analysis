"""What a free (Starter) account sees of a report.

Reports are researched in full and shared: one per company, whoever asked for it first. A
Starter account is shown a trimmed copy: the target and its first FREE_RIVALS competitors, and
no SWOT, risks, recommendations or sources (every citation is taken out too, so the copy names
no source at all). `report.locked` says what was left out, so the page and the PDF show an
"Upgrade to Pro" placeholder in its place. Upgrading shows the whole report at once,
with no new run.

The live progress of a run is trimmed the same way (ProgressFilter): a free account watching
it sees the target's and the first FREE_RIVALS rivals' researchers, not the others.

Not trimmed: the featured sample reports (public, the same for everyone), the admin, an open
app, and paid plans. The public API is a paid feature, so it always returns the full report.
"""

import json
import re

from fastapi import Request

from app.access import AccessStore, anonymous, viewer_of
from app.billing import BillingStore
from app.schemas import Locked, Report, Swot, renumber_citations

FREE_RIVALS = 2


def limit_report(report: Report, keep_sources: bool = False) -> Report:
    """A trimmed copy for a Starter account; `report` itself is left as it is.

    `keep_sources`: keep the sources (and citations) of the parts shown. Only for answering a free
    account's questions (app/ask.py), which come from those sources; never sent as it is."""
    rivals = [c for c in report.companies if not c.is_target]
    swot = report.swot
    locked = Locked(
        rivals=max(0, len(rivals) - FREE_RIVALS),
        risks=len(report.risks),
        recommendations=len(report.recommendations),
        swot=sum(len(part) for part in (swot.strengths, swot.weaknesses, swot.opportunities, swot.threats)),
    )
    trimmed = report.model_copy(deep=True)
    shown = {c.name for c in rivals[:FREE_RIVALS]}
    trimmed.companies = [c for c in trimmed.companies if c.is_target or c.name in shown]
    trimmed.swot = Swot(strengths=[], weaknesses=[], opportunities=[], threats=[])
    trimmed.risks = []
    trimmed.recommendations = []
    # Nothing else names the hidden rivals: the chosen list, or the searches made about them.
    hidden = [c.name for c in rivals[FREE_RIVALS:]]
    if trimmed.chosen_competitors:
        trimmed.chosen_competitors = [n for n in trimmed.chosen_competitors if not mentions(n, hidden)] or None
    trimmed.stats.queries = [q for q in trimmed.stats.queries if not mentions(q, hidden)]
    # Sources only the hidden parts cited aren't listed; the rest are renumbered 1..n.
    trimmed.sources = renumber_citations(trimmed, trimmed.sources)
    if not keep_sources:  # no source list, and no citations pointing into one
        locked.sources = len(trimmed.sources)
        trimmed.sources = renumber_citations(trimmed, [])
    trimmed.locked = locked
    return trimmed


_LEGAL = re.compile(
    r"\b(inc|incorporated|corp|corporation|co|company|ltd|limited|llc|plc|ag|se|sa|group|holdings)\b\.?"
)


def _core(name: str) -> str:
    """ "Advanced Micro Devices, Inc. (AMD)" -> "advanced micro devices"."""
    name = re.sub(r"\(.*?\)", " ", name.casefold())
    return " ".join(_LEGAL.sub(" ", re.sub(r"[^\w&]+", " ", name)).split())


def mentions(text: str, names: list[str]) -> bool:
    """Whether `text` names any of these companies (by name, or the name without "Inc." and the like)."""
    folded = " " + " ".join(re.sub(r"[^\w&]+", " ", text.casefold()).split()) + " "
    return any(
        core and f" {core} " in folded for name in names for core in {_core(name), " ".join(name.casefold().split())}
    )


class ProgressFilter:
    """A free account's view of a run's live progress: the target's and the first FREE_RIVALS
    rivals' researchers. The planner's progress event names the rivals in order; until it's
    seen, nothing about any rival goes through."""

    def __init__(self) -> None:
        self.target: str | None = None
        self.hidden: list[str] | None = None  # None until the plan is known

    def learn(self, type_: str, data: str) -> None:
        if type_ != "progress":
            return
        event = json.loads(data)
        payload = event.get("data") or {}
        if event.get("step") == "plan" and event.get("status") == "completed" and payload.get("valid"):
            rivals = [str(c) for c in payload.get("competitors") or []]
            self.target = str(payload.get("company") or "")
            self.hidden = rivals[FREE_RIVALS:]

    def apply(self, type_: str, data: str) -> str | None:
        """The event as a free account sees it, or None to leave it out."""
        self.learn(type_, data)
        if type_ != "progress":
            return data
        event = json.loads(data)
        payload = event.get("data") or {}
        hidden = self.hidden or []
        if event.get("step") == "plan" and "competitors" in payload:
            payload["competitors"] = [c for c in payload["competitors"] if c not in hidden]
            payload["queries"] = [q for q in payload.get("queries") or [] if not mentions(q, hidden)]
        elif event.get("step") == "research":
            agent = payload.get("agent")
            if agent is not None and (self.hidden is None or agent in hidden):
                return None
            if "agents" in payload:
                payload["agents"] = [a for a in payload["agents"] if a not in hidden]
                event["message"] = f"{len(payload['agents'])} researchers working in parallel"
            if "query" in payload and mentions(str(payload["query"]), hidden):
                return None
        if mentions(str(event.get("message") or ""), hidden):
            return None
        event["data"] = payload
        return json.dumps(event)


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
