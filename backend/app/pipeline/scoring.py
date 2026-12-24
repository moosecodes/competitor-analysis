"""Shared scores: one set of six scores per company, the same in every report it's in.

A report used to have its writer score every company at once, "relative to each other", from
passages picked mostly about the report's own company. So each report's company tended to come
out on top: the MLB, NBA and NFL reports each said their own league led. Now:

1. Each company is scored on its own, in parallel, from its own researcher's evidence only, on a
   fixed scale (SCALE below) that doesn't depend on which report it's in, or which company that
   report is about.
2. The newly scored companies are then compared side by side with everyone in the report, and
   any score out of line with the others is adjusted. Scores another report already published
   are fixed: they are the reference points, and they don't move.
3. Every company's scores are kept (Redis, `scores:{key}`, for SCORE_TTL_HOURS), and every
   report that includes that company in that time uses them as they are. The writer is given
   them and must keep them; whatever it writes, the report gets the shared ones.

`rescore_reports` applies the same to reports already made (an admin task), from what each
report says about its companies.
"""

import asyncio
import json
import logging
import re
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

from pydantic import BaseModel, Field

from app.schemas import DIMENSIONS, CompanyProfile, DimensionScore, Report

if TYPE_CHECKING:
    from redis.asyncio import Redis

log = logging.getLogger("compete.scoring")

PASSAGES_PER_COMPANY = 10  # the evidence one company is scored from
PASSAGE_CHARS = 1500


SCALE = """The scale is the same for every company in every report, so a company gets the same
score whichever report it appears in:
- 9-10: the clear leader in its market on this dimension, by a margin the evidence shows
- 7-8: among the strongest in its market
- 5-6: a solid, established participant; middle of the pack
- 3-4: behind most of its market
- 1-2: marginal, failing, or barely present
What each dimension measures:
- Market position: share, scale, reach and momentum in its market
- Product portfolio: breadth, quality and fit of what it sells
- Technology & innovation: how advanced its technology is, and how fast it ships new things
- Pricing power: its ability to hold or raise prices, and its margins
- Operations & supply chain: scale, reliability and cost of how it delivers
- Brand & customer sentiment: how well known and well regarded it is with its customers"""

SCORER_SYSTEM = f"""You are an equity analyst scoring one company's competitive strength in its
market on six dimensions, from the evidence given.

{SCALE}

Rules:
- Judge the company against its market as a whole, not against any one competitor.
- Use only the evidence given. Where it says little about a dimension, score 5, set thin=true
  and say in the rationale that the evidence is thin: don't reward or punish what you can't
  see. Set thin=false when the evidence speaks to the dimension.
- Each rationale is one sentence naming the evidence behind the score (a figure, a fact)."""

SCORER_USER = """Company: {company}
Market: {sector}

Evidence about {company}:
{evidence}

Score {company} on every one of these dimensions: {dimensions}."""

CALIBRATOR_SYSTEM = f"""You are an equity analyst checking that scores given to companies in the
same market, each scored separately, are consistent with one another.

{SCALE}

Rules:
- Companies marked FIXED already have published scores. Don't change them: use them as
  reference points for the others.
- For every other company, keep each score that is in line with the rest, and change only one
  that is out of line seen side by side (for example two companies both 9 on market position
  when the evidence shows one is several times the other's size).
- Change a score by what the evidence supports, and give each score a one-sentence rationale
  (keep the existing one when the score is unchanged).
- Keep each score's thin flag as given (it says the evidence for that score was thin)."""

CALIBRATOR_USER = """Market: {sector}

{companies}

Return every company that isn't FIXED, by the name given, with a score for every one of these
dimensions: {dimensions}."""


class CompanyScores(BaseModel):
    scores: list[DimensionScore] = Field(description="Exactly one score for every dimension.")


class CalibratedCompany(BaseModel):
    name: str = Field(description="The company's name, exactly as given.")
    scores: list[DimensionScore] = Field(description="Exactly one score for every dimension.")


class Calibration(BaseModel):
    companies: list[CalibratedCompany]


class SharedScores(BaseModel):
    """A company's scores as every report shows them."""

    name: str
    sector: str
    scores: list[DimensionScore]
    scored_at: datetime
    website: str | None = None


@dataclass
class Evidence:
    """What one company is scored from."""

    name: str
    summary: str = ""
    facts: list[str] = field(default_factory=list)
    passages: list[str] = field(default_factory=list)
    website: str | None = None

    def text(self) -> str:
        parts = []
        if self.summary.strip():
            parts.append("Summary: " + self.summary.strip())
        if self.facts:
            parts.append("Facts:\n" + "\n".join(f"- {f.strip()}" for f in self.facts if f.strip()))
        if self.passages:
            parts.append(
                "Passages:\n"
                + "\n\n".join(f"[{i}] {p.strip()[:PASSAGE_CHARS]}" for i, p in enumerate(self.passages, 1))
            )
        return "\n\n".join(parts) or "No evidence was found."


# ---------------------------------------------------------------------------- the cache
class ScoreCache(Protocol):
    async def get(self, name: str) -> SharedScores | None: ...

    async def put(self, scores: SharedScores) -> None: ...


def company_key(name: str) -> str:
    """The same company however it's written: "NVIDIA Corp." and "Nvidia" -> "nvidia"."""
    words = re.sub(r"[^a-z0-9]+", " ", re.sub(r"\(.*?\)", " ", name.lower())).split()
    legal = {"inc", "corp", "corporation", "co", "ltd", "limited", "llc", "plc", "ag", "se", "sa", "the", "group"}
    return " ".join(w for w in words if w not in legal)


def same_company(a: str, b: str) -> bool:
    x, y = company_key(a), company_key(b)
    return bool(x and y and (x == y or x.startswith(f"{y} ") or y.startswith(f"{x} ")))


def match_name(names: Iterable[str], wanted: str) -> str | None:
    candidates = list(names)
    if wanted in candidates:
        return wanted
    for matches in (
        [n for n in candidates if n.casefold() == wanted.casefold()],
        [n for n in candidates if company_key(wanted) and company_key(n) == company_key(wanted)],
        [n for n in candidates if same_company(n, wanted)],
    ):
        if matches:
            return matches[0] if len(matches) == 1 else None
    return None


def _identity(name: str, sector: str, website: str | None) -> str:
    return json.dumps(
        [sector.casefold().strip(), ("site", website.casefold()) if website else ("name", name.casefold())]
    )


async def _cached(cache: ScoreCache, item: Evidence, sector: str) -> SharedScores | None:
    if isinstance(cache, RedisScoreCache):
        result = await cache.get(item.name, sector, item.website)
    else:
        result = await cache.get(item.name)
    return (
        result if result and result.sector.casefold() == sector.casefold() and result.website == item.website else None
    )


class RedisScoreCache:
    """`compete:scores:{key}`: a company's shared scores, kept `ttl_hours`."""

    def __init__(self, redis: "Redis", ttl_hours: int) -> None:
        self.redis = redis
        self.ttl = max(1, ttl_hours) * 3600

    @staticmethod
    def key(name: str, sector: str = "", website: str | None = None) -> str:
        from app.store import PREFIX

        return f"{PREFIX}scores:v2:{_identity(name, sector, website)}"

    async def get(self, name: str, sector: str = "", website: str | None = None) -> SharedScores | None:
        raw = await self.redis.get(self.key(name, sector, website))
        if not raw:
            return None
        try:
            return SharedScores.model_validate_json(raw)
        except ValueError:
            return None

    async def put(self, scores: SharedScores) -> None:
        await self.redis.set(
            self.key(scores.name, scores.sector, scores.website), scores.model_dump_json(), ex=self.ttl
        )


# ---------------------------------------------------------------------------- scoring
def complete(scores: list[DimensionScore], fallback: list[DimensionScore] | None = None) -> list[DimensionScore]:
    """Exactly one score per dimension, in the usual order, each 1-10: a missing one from
    `fallback`, else a 5 that says so."""
    given = {s.dimension: s for s in scores}
    backup = {s.dimension: s for s in fallback or []}
    result = []
    for dimension in DIMENSIONS:
        score = given.get(dimension) or backup.get(dimension)
        if score is None:
            score = DimensionScore(dimension=dimension, score=5, rationale="Not enough evidence to score.", thin=True)
        result.append(score.model_copy(update={"score": min(10, max(1, int(score.score)))}))
    return result


Structured = Callable[..., Awaitable[BaseModel]]


async def score_companies(
    structured: Structured,
    sector: str,
    evidence: list[Evidence],
    cache: ScoreCache | None,
    on_progress: Callable[[str], Awaitable[None]] | None = None,
) -> dict[str, list[DimensionScore]]:
    """Every company's shared scores, by its name as given in `evidence`: from the cache when
    another report scored it lately, else scored here (on its own, then compared with the
    rest), and then kept for the next report. `structured(schema, system, user)` is the model."""
    fixed: dict[str, list[DimensionScore]] = {}
    for item in evidence:
        cached = await _cached(cache, item, sector) if cache else None
        if cached is not None:
            fixed[item.name] = complete(cached.scores)
    new = [e for e in evidence if e.name not in fixed]
    if not new:
        return fixed
    if on_progress:
        reused = f"; {len(fixed)} already scored by other reports" if fixed else ""
        await on_progress(
            f"Scoring {len(new)} {'company' if len(new) == 1 else 'companies'} on their own evidence{reused}"
        )

    dimensions = ", ".join(DIMENSIONS)

    async def score_one(item: Evidence) -> list[DimensionScore]:
        user = SCORER_USER.format(company=item.name, sector=sector, evidence=item.text(), dimensions=dimensions)
        value = await structured(CompanyScores, SCORER_SYSTEM, user)
        assert isinstance(value, CompanyScores)
        return complete(value.scores)

    provisional = dict(zip([e.name for e in new], await asyncio.gather(*(score_one(e) for e in new)), strict=True))

    # Side by side: everyone in the report, the cached ones FIXED. One company with nothing
    # to compare against is left as scored.
    calibrated = dict(provisional)
    if len(evidence) > 1:
        if on_progress:
            await on_progress(f"Comparing all {len(evidence)} companies side by side")
        blocks = []
        for item in evidence:
            scores = fixed.get(item.name) or provisional[item.name]
            label = "FIXED" if item.name in fixed else "to check"
            lines = [f"## {item.name} ({label})"]
            if item.summary.strip():
                lines.append(item.summary.strip())
            lines += [f"- {s.dimension}: {s.score}{' [thin]' if s.thin else ''} ({s.rationale})" for s in scores]
            blocks.append("\n".join(lines))
        try:
            value = await structured(
                Calibration,
                CALIBRATOR_SYSTEM,
                CALIBRATOR_USER.format(sector=sector, companies="\n\n".join(blocks), dimensions=dimensions),
            )
            assert isinstance(value, Calibration)
            for company in value.companies:
                name = match_name(provisional, company.name)
                if name is not None:
                    thin = {s.dimension for s in provisional[name] if s.thin}
                    calibrated[name] = [
                        s.model_copy(update={"thin": s.thin or s.dimension in thin})
                        for s in complete(company.scores, provisional[name])
                    ]
        except Exception:  # the separate scores stand: better than no report
            log.exception("Couldn't compare the scores side by side; keeping them as scored")

    if cache is not None:
        now = datetime.now(UTC)
        for name, scores in calibrated.items():
            await cache.put(
                SharedScores(
                    name=name,
                    sector=sector,
                    scores=scores,
                    scored_at=now,
                    website=next(i.website for i in new if i.name == name),
                )
            )
    return {**fixed, **calibrated}


def apply_scores(companies: Iterable[CompanyProfile], scores: dict[str, list[DimensionScore]]) -> int:
    """Puts the shared scores on the report's companies (matched by name). Returns how many matched."""
    matched = 0
    for company in companies:
        name = match_name(scores, company.name)
        if name is not None:
            company.scores = [s.model_copy() for s in scores[name]]
            matched += 1
    return matched


def scores_for_writer(scores: dict[str, list[DimensionScore]]) -> str:
    """The shared scores, for the writer's prompt."""
    blocks = []
    for name, company_scores in scores.items():
        lines = [f"{name}:"] + [
            f"- {s.dimension}: {s.score}{' (thin evidence)' if s.thin else ''} ({s.rationale})" for s in company_scores
        ]
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------- reports already made
def report_evidence(reports: list[Report]) -> dict[str, Evidence]:
    """Per company (by key), what the reports say about it: for re-scoring reports already made,
    whose research passages weren't kept. A company in several reports gets all of it."""
    found: dict[str, Evidence] = {}
    for report in reports:
        for company in report.companies:
            site = report.website if company.is_target else company.website
            key = _identity(company.name, report.sector, site)
            item = found.setdefault(key, Evidence(name=company.name, website=site))
            if company.description.strip() and company.description.strip() not in item.passages:
                item.passages.append(f"{company.tagline.strip()} {company.description.strip()}".strip())
            for point in [*company.strengths, *company.weaknesses]:
                if point.text.strip() and point.text.strip() not in item.facts:
                    item.facts.append(point.text.strip())
    for item in found.values():
        item.facts = item.facts[:24]
        item.passages = item.passages[:PASSAGES_PER_COMPANY]
    return found


async def rescore_reports(
    reports: list[Report],
    structured: Structured,
    cache: ScoreCache,
    save: Callable[[Report], Awaitable[None]],
    on_progress: Callable[[str], Awaitable[None]] | None = None,
) -> tuple[int, int]:
    """Gives every report the shared scores: report by report, oldest first, each company scored
    once (the first report it's in scores it, alongside the companies already scored, which stay
    fixed) and then the same in every report. Returns (reports changed, companies scored).

    The cache should be empty or trusted: what's in it is used as is."""
    evidence = report_evidence(reports)
    changed = 0
    scored: set[str] = set()
    for report in sorted(reports, key=lambda r: r.generated_at):
        if not report.companies:
            continue
        items = [
            evidence[_identity(c.name, report.sector, report.website if c.is_target else c.website)]
            for c in report.companies
        ]
        items = list({id(i): i for i in items}.values())
        new = [i for i in items if await _cached(cache, i, report.sector) is None]
        scores = await score_companies(structured, report.sector, items, cache)
        scored.update(_identity(i.name, report.sector, i.website) for i in new)
        before = json.dumps([[s.model_dump() for s in c.scores] for c in report.companies])
        apply_scores(report.companies, scores)
        if json.dumps([[s.model_dump() for s in c.scores] for c in report.companies]) != before:
            await save(report)
            changed += 1
        if on_progress:
            await on_progress(f"{report.company}: {', '.join(c.name for c in report.companies)}")
    return changed, len(scored)


def evidence_from_team(
    names: list[str],
    summaries: list[str],
    facts: list[list[str]],
    passages: list[list[str]],
) -> list[Evidence]:
    """A run's evidence per company, from its researchers (graph.research_team)."""
    return [
        Evidence(name=n, summary=s, facts=f, passages=p[:PASSAGES_PER_COMPANY])
        for n, s, f, p in zip(names, summaries, facts, passages, strict=True)
    ]


__all__ = [
    "Calibration",
    "CompanyScores",
    "Evidence",
    "RedisScoreCache",
    "ScoreCache",
    "SharedScores",
    "apply_scores",
    "company_key",
    "rescore_reports",
    "same_company",
    "score_companies",
    "scores_for_writer",
]
