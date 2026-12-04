"""What changed between two snapshots of one probe: events, each with a significance.

Deterministic: no model call (the model's judgement of why a change matters is stage 2,
docs/PLAN-signals.md). The first snapshot of a probe is its baseline and raises nothing.
Thresholds are here, in one place, each with its tests (tests/test_signals.py).

Significance, 1 to 5: 5 act on it (a CFO leaves, a merger), 4 notable (a price change, an
IPO filing, hiring swinging hard), 3 worth knowing (results, a new quarter's report, hiring
moving), 2 minor (an app update, a new repository, a news story), 1 trivia (shown on request).
"""

from collections.abc import Callable
from typing import Any

from app.signals.probes import eight_k_named
from app.signals.store import Event, Probe

# 8-K items: significance and category (https://www.sec.gov/fast-answers/answersform8khtm.html)
EIGHT_K = {
    "1.01": (4, "partnership"),  # a material agreement
    "1.02": (3, "partnership"),  # an agreement ended
    "1.03": (5, "financial"),  # bankruptcy
    "1.05": (4, "legal"),  # a cybersecurity incident
    "2.01": (5, "financial"),  # an acquisition or disposal completed
    "2.02": (3, "financial"),  # results
    "2.03": (3, "financial"),  # a debt obligation
    "2.05": (4, "financial"),  # restructuring, exit costs
    "2.06": (4, "financial"),  # impairment
    "3.01": (4, "financial"),  # a delisting notice
    "4.01": (4, "financial"),  # the auditor changed
    "4.02": (5, "financial"),  # earlier statements can't be relied on
    "5.01": (5, "leadership"),  # control changed
    "5.02": (4, "leadership"),  # directors or officers changed
    "5.03": (2, "legal"),  # bylaws amended
    "5.07": (2, "other"),  # a shareholder vote
    "7.01": (2, "other"),  # Regulation FD disclosure
    "8.01": (2, "other"),  # other events
}
FORMS = {
    "10-K": (3, "financial", "its annual report (10-K)"),
    "20-F": (3, "financial", "its annual report (20-F)"),
    "40-F": (3, "financial", "its annual report (40-F)"),
    "10-Q": (3, "financial", "its quarterly report (10-Q)"),
    "S-1": (4, "financial", "a registration statement (S-1): it's preparing to list shares"),
    "DEF 14A": (2, "other", "its proxy statement (DEF 14A)"),
    "6-K": (2, "other", "a report as a foreign issuer (6-K)"),
}

JOBS_TOTAL_SHARE = 0.15  # open roles moving this much…
JOBS_TOTAL_MIN = 5  # …and by at least this many roles
JOBS_TOTAL_BIG = 0.40  # moving this much is notable
TEAM_SHARE = 0.30  # one team moving this much…
TEAM_MIN = 5  # …and by at least this many roles
NEW_TEAM_MIN = 3  # a team that wasn't there, with at least this many roles
REVIEWS_DROP = 0.5  # recent reviews' average falling this many stars
STARS_SHARE = 0.20  # a top repository's stars jumping this much…
STARS_MIN = 500  # …and by at least this many


def diff(probe: Probe, before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    rule = RULES.get(probe.source)
    return rule(before, after) if rule else []


def _filings(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    seen = {f["accession"] for f in before.get("filings") or []}
    oldest = min((f["date"] for f in before.get("filings") or []), default="")
    events = []
    for f in after.get("filings") or []:
        if f["accession"] in seen or f["date"] < oldest:  # not new: just older than the list was
            continue
        if f["form"] == "8-K":
            items = f.get("items") or []
            if not items:
                continue
            ranked = sorted((EIGHT_K.get(i, (2, "other")) for i in items), reverse=True)
            score, category = ranked[0]
            named = "; ".join(eight_k_named(items))
            events.append(
                Event(
                    source="filings",
                    kind="8-K",
                    subject=f["accession"],
                    title=f"Filed an 8-K: {named}",
                    detail=f"Items {', '.join(items)}.",
                    evidence_url=f["url"],
                    score=score,
                    category=category,
                    occurred_at=f["date"],
                )
            )
        elif f["form"] in FORMS:
            score, category, what = FORMS[f["form"]]
            events.append(
                Event(
                    source="filings",
                    kind=f["form"],
                    subject=f["accession"],
                    title=f"Filed {what}",
                    evidence_url=f["url"],
                    score=score,
                    category=category,
                    occurred_at=f["date"],
                )
            )
    return events


def _jobs(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    events = []
    old, new = int(before.get("total") or 0), int(after.get("total") or 0)
    change = new - old
    if old and abs(change) >= JOBS_TOTAL_MIN and abs(change) / old >= JOBS_TOTAL_SHARE:
        share = change / old
        events.append(
            Event(
                source="jobs",
                kind="jobs.total",
                subject=f"{old}->{new}",
                title=f"Open roles {'up' if change > 0 else 'down'} {abs(share):.0%}: {old:,} → {new:,}",
                evidence_url=after.get("page"),
                score=4 if abs(share) >= JOBS_TOTAL_BIG else 3,
                category="hiring",
            )
        )
    old_teams, new_teams = before.get("teams") or {}, after.get("teams") or {}
    for team, count in sorted(new_teams.items(), key=lambda kv: -kv[1]):
        was = int(old_teams.get(team) or 0)
        if not was:
            if count >= NEW_TEAM_MIN and old_teams:
                events.append(
                    Event(
                        source="jobs",
                        kind="jobs.new_team",
                        subject=team,
                        title=f"Hiring in a new team: {team} ({count} roles)",
                        evidence_url=after.get("page"),
                        score=2,
                        category="hiring",
                    )
                )
            continue
        delta = count - was
        if abs(delta) >= TEAM_MIN and abs(delta) / was >= TEAM_SHARE:
            events.append(
                Event(
                    source="jobs",
                    kind="jobs.team",
                    subject=f"{team}:{was}->{count}",
                    title=f"{team} roles {'up' if delta > 0 else 'down'} {abs(delta) / was:.0%}: {was} → {count}",
                    evidence_url=after.get("page"),
                    score=3 if abs(delta) >= 15 else 2,
                    category="hiring",
                )
            )
    for team, was in old_teams.items():  # a team whose roles are all gone
        if team not in new_teams and was >= TEAM_MIN:
            events.append(
                Event(
                    source="jobs",
                    kind="jobs.team_gone",
                    subject=f"{team}:{was}->0",
                    title=f"No more open roles in {team} (was {was})",
                    evidence_url=after.get("page"),
                    score=3,
                    category="hiring",
                )
            )
    return events


def _apps(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    events = []
    name = after.get("name") or "Its app"
    if after.get("version") and after["version"] != before.get("version"):
        notes = after.get("notes") or ""
        events.append(
            Event(
                source="apps",
                kind="app.version",
                subject=f"{name}:{after['version']}",
                title=f"{name} released version {after['version']}",
                detail=notes,
                evidence_url=after.get("url"),
                score=2,
                category="product",
                occurred_at=after.get("released") or None,
            )
        )
    old, new = before.get("recent"), after.get("recent")
    if old is not None and new is not None and old - new >= REVIEWS_DROP:
        events.append(
            Event(
                source="apps",
                kind="app.reviews",
                subject=f"{name}:{old}->{new}",
                title=f"{name}'s recent reviews fell from {old:.1f} to {new:.1f} stars",
                detail=f"Rated {after.get('rating', 0):.1f} overall from {after.get('ratings', 0):,} ratings.",
                evidence_url=after.get("url"),
                score=3,
                category="product",
            )
        )
    return events


def _github(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    events = []
    known = set(before.get("new") or {}) | set(before.get("top") or {})
    for repo, info in (after.get("new") or {}).items():
        if repo in known:
            continue
        events.append(
            Event(
                source="github",
                kind="github.repo",
                subject=repo,
                title=f"New public repository: {repo}",
                detail=info.get("description") or "",
                evidence_url=info.get("url") or f"https://github.com/{repo}",
                score=2,
                category="product",
                occurred_at=info.get("created") or None,
            )
        )
    old_top = before.get("top") or {}
    for repo, stars in (after.get("top") or {}).items():
        was = int(old_top.get(repo) or 0)
        if was and stars - was >= STARS_MIN and (stars - was) / was >= STARS_SHARE:
            events.append(
                Event(
                    source="github",
                    kind="github.stars",
                    subject=f"{repo}:{was}->{stars}",
                    title=f"{repo} jumped to {stars:,} stars (from {was:,})",
                    evidence_url=f"https://github.com/{repo}",
                    score=2,
                    category="product",
                )
            )
    return events


def _news(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    seen = {a["url"] for a in before.get("articles") or []}
    seen_titles = {_title_key(a["title"]) for a in before.get("articles") or []}
    events = []
    for a in after.get("articles") or []:
        if a["url"] in seen or _title_key(a["title"]) in seen_titles:
            continue
        seen_titles.add(_title_key(a["title"]))
        events.append(
            Event(
                source="news",
                kind="news",
                subject=_title_key(a["title"])[:120],
                title=a["title"],
                detail=a.get("outlet") or "",
                evidence_url=a["url"],
                score=2,
                category="news",
                occurred_at=a.get("date"),
            )
        )
    return events


def _pricing(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    old, new = before.get("prices") or [], after.get("prices") or []
    if not old or not new or set(old) == set(new):
        return []
    added = [p for p in new if p not in old][:4]
    removed = [p for p in old if p not in new][:4]
    return [
        Event(
            source="pricing",
            kind="pricing.change",
            subject=after.get("stamp") or "",
            title="Its pricing page changed (seen in the Internet Archive)",
            detail=(f"Now: {' | '.join(added)}. " if added else "")
            + (f"Gone: {' | '.join(removed)}." if removed else ""),
            evidence_url=after.get("url"),
            score=4,
            category="pricing",
            occurred_at=after.get("seen"),
        )
    ]


def _research(before: dict[str, Any], after: dict[str, Any]) -> list[Event]:
    seen = {p["id"] for p in before.get("papers") or []}
    return [
        Event(
            source="research",
            kind="research.paper",
            subject=p["id"],
            title=f"Published a paper: {p['title']}",
            evidence_url=p["id"],
            score=1,
            category="product",
            occurred_at=p.get("date"),
        )
        for p in after.get("papers") or []
        if p["id"] not in seen
    ]


def _title_key(title: str) -> str:
    return " ".join("".join(ch for ch in title.lower() if ch.isalnum() or ch == " ").split())


RULES: dict[str, Callable[[dict[str, Any], dict[str, Any]], list[Event]]] = {
    "filings": _filings,
    "jobs": _jobs,
    "apps": _apps,
    "github": _github,
    "news": _news,
    "pricing": _pricing,
    "research": _research,
}
