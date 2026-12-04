"""SEC figures on a new quarterly or annual report (stage 2, docs/PLAN-signals-stage2.md,
section C): its revenue, operating income and net income against the same period a year
before, from the company's XBRL facts (one call to data.sec.gov). The period logic is the
reports' (app/pipeline/datasources.py: a quarter is 80-100 days from a 10-Q, a year 350-380
days from an annual report).
"""

from datetime import date
from typing import Any

from app.pipeline.datasources import FINANCIALS, DataSources, SourceUnavailable, _short_money
from app.signals.store import Event

FORMS = {"10-Q": "quarter", "10-K": "year", "20-F": "year", "40-F": "year"}
REVENUE_SWING = 0.20  # revenue moving this much on the year makes it notable
WANTED = ("Revenue", "Operating income", "Net income")


def _money(value: float) -> str:
    """$26.00B, -$500.0M: the reports' short form, with the sign outside."""
    return f"-{_short_money(-value)}" if value < 0 else _short_money(value)


def _bucket(entry: dict[str, Any]) -> str | None:
    try:
        days = (date.fromisoformat(entry["end"]) - date.fromisoformat(entry["start"])).days
    except (KeyError, ValueError):
        return None
    if 80 <= days <= 100 and entry.get("form") == "10-Q":
        return "quarter"
    if 350 <= days <= 380 and entry.get("form") in ("10-K", "20-F", "40-F"):
        return "year"
    return None


def year_on_year(facts: dict[str, Any], kind: str) -> list[tuple[str, float, float | None]]:
    """(label, latest value, the value a year before or None) for each figure, for the latest
    period of `kind` ("quarter" or "year")."""
    gaap = (facts.get("facts") or {}).get("us-gaap") or {}
    out = []
    for label, concepts in FINANCIALS:
        if label not in WANTED:
            continue
        periods: dict[str, dict[str, Any]] = {}
        for concept in concepts:
            for e in ((gaap.get(concept) or {}).get("units") or {}).get("USD") or []:
                if _bucket(e) != kind:
                    continue
                kept = periods.get(e["end"])
                if kept is None or str(e.get("filed", "")) > str(kept.get("filed", "")):
                    periods[e["end"]] = e
        if not periods:
            continue
        latest = periods[max(periods)]
        end = date.fromisoformat(latest["end"])
        before = next(
            (e for k, e in periods.items() if 350 <= (end - date.fromisoformat(k)).days <= 380),
            None,
        )
        out.append((label, float(latest["val"]), float(before["val"]) if before else None))
    return out


def describe(figures: list[tuple[str, float, float | None]], kind: str) -> tuple[str, bool]:
    """The detail line, and whether the change is notable (revenue ±20%, or operating income
    changing sign)."""
    parts: list[str] = []
    notable = False
    for label, now, then in figures:
        text = f"{label if not parts else label.lower()} {_money(now)}"
        if then:
            change = (now - then) / abs(then)
            if (now < 0) != (then < 0):
                text += f", {'a loss' if now < 0 else 'a profit'} where it was {_money(then)}"
                notable = notable or label == "Operating income"
            else:
                text += f", {'up' if change >= 0 else 'down'} {abs(change):.0%} on the {kind} a year before"
                notable = notable or (label == "Revenue" and abs(change) >= REVENUE_SWING)
        parts.append(text)
    return ("; ".join(parts) + ".") if parts else "", notable


async def enrich(data: DataSources, cik: str, events: list[Event]) -> list[Event]:
    """New quarterly and annual reports get their figures (and a 4 when they swing); a failure
    leaves the events as they were."""
    reports = [e for e in events if e.kind in FORMS]
    if not reports:
        return events
    try:
        facts = await data._json(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{int(cik):010d}.json") or {}
    except SourceUnavailable:
        return events
    out = []
    for e in events:
        if e.kind in FORMS:
            kind = FORMS[e.kind]
            detail, notable = describe(year_on_year(facts, kind), kind)
            if detail:
                e = e.model_copy(update={"detail": detail, "score": max(e.score, 4) if notable else e.score})
        out.append(e)
    return out
