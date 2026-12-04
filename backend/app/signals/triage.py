"""Why a change matters: the model's verdict on a company's new signals (stage 2,
docs/PLAN-signals-stage2.md, section A).

One call per company per check, over its new signals scored 2 and up (trivia never goes).
The model gets the company's context from the report it was tracked from (who it is, its
strengths and weaknesses, its rivals) and each signal's evidence, and says, per signal, a
significance from 1 to 5, a category and why it matters in a sentence or two.

Two rules are enforced here, not just asked for:
- the score moves at most one step from the rules' score (rules decide what happened, and
  how grave the kind of event is; the model only weighs it in context);
- every number, and every capitalised name, in "why" must appear in the signal's own evidence
  or the company's context, or the "why" is dropped (the signal keeps its score). The
  fact-checker's rule, applied deterministically, so it costs nothing.
"""

import json
import logging
import re
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas import Report
from app.signals.store import Signal

log = logging.getLogger("compete.signals")

Category = Literal["pricing", "product", "hiring", "leadership", "financial", "legal", "partnership", "news", "other"]
WHY_CHARS = 280
MAX_STEP = 1  # the most the model may move a score from the rules'

SYSTEM = """You are a competitive-intelligence analyst. For each numbered change at a company,
say how much it matters to someone competing with or selling against it, and why.

Score each from 1 to 5: 5 act on it now, 4 notable, 3 worth knowing, 2 minor, 1 trivia. Each
change comes with the score its kind usually deserves; keep it unless the context clearly
says otherwise.

"why": one or two plain sentences, at most 280 characters, on what the change means given
who the company is (its strengths, weaknesses and rivals, below). Use only what the change
and the context say: no figures, dates, names or events that aren't there, no speculation
dressed as fact, no links. If there's nothing meaningful to add, leave "why" empty."""


class Verdict(BaseModel):
    signal: int = Field(description="The change's number")
    score: int = Field(ge=1, le=5)
    category: Category
    why: str = Field(description="Why it matters, at most 280 characters; empty if nothing to add")


class Verdicts(BaseModel):
    verdicts: list[Verdict]


class Triaged(BaseModel):
    score: int
    category: str
    why: str | None
    dropped: bool = False  # it wrote a "why" the grounding check refused


def context_of(company: str, report: Report | None) -> str:
    """What triage knows about the company: from the report it was tracked from."""
    if report is None:
        return f"Company: {company}. (No report on it is at hand: judge the changes on their own.)"
    wanted = re.sub(r"[^a-z0-9]", "", company.lower())
    profile = next((c for c in report.companies if re.sub(r"[^a-z0-9]", "", c.name.lower()) == wanted), None)
    rivals = [c.name for c in report.companies if c is not profile]
    lines = [f"Company: {company}" + (f" ({report.sector})" if report.sector else "")]
    if profile:
        lines.append(f"Who it is: {profile.tagline}. {profile.description}")
        lines.append("Strengths: " + "; ".join(p.text for p in profile.strengths[:4]))
        lines.append("Weaknesses: " + "; ".join(p.text for p in profile.weaknesses[:4]))
    if rivals:
        lines.append("Its rivals in the report: " + ", ".join(rivals))
    return "\n".join(lines)


def prompt_of(context: str, signals: list[Signal]) -> str:
    blocks = [context, "", "Changes:"]
    for s in signals:
        blocks.append(
            f"[{s.id}] {s.occurred_at or s.detected_at.date().isoformat()} · {s.source} · usual score {s.score}\n"
            f"{s.title}" + (f"\n{s.detail}" if s.detail else "")
        )
    return "\n\n".join(blocks)


async def triage(llm: object, context: str, signals: list[Signal]) -> dict[int, Triaged]:
    """The verdicts, by signal id, with the score bound and the grounding check applied."""
    if not signals:
        return {}
    verdicts, _ = await llm.structured(Verdicts, SYSTEM, prompt_of(context, signals))  # type: ignore[attr-defined]
    by_id = {s.id: s for s in signals}
    out: dict[int, Triaged] = {}
    for v in verdicts.verdicts:
        signal = by_id.get(v.signal)
        if signal is None:
            continue
        score = max(signal.score - MAX_STEP, min(signal.score + MAX_STEP, v.score))
        why = " ".join(v.why.split())[:WHY_CHARS] or None
        dropped = False
        if why and not grounded(why, signal, context):
            log.info("Signals: dropped an ungrounded why for signal %s: %r", signal.id, why)
            why, dropped = None, True
        out[signal.id] = Triaged(score=score, category=v.category, why=why, dropped=dropped)
    return out


# Capitalised words a "why" may use without the evidence saying them (acronyms of roles and
# terms, not names). A sentence's first word is capitalised anyway, so it isn't checked as a name
# (a cheap check's limit: a name invented to start a sentence gets through; the prompt forbids it).
_COMMON = {"ceo", "cfo", "coo", "cto", "sec", "ipo", "ai", "us", "eu", "uk", "q1", "q2", "q3", "q4", "fy", "r&d"}
_NUMBER = re.compile(r"\$?\d[\d,.]*%?[BMK]?")  # "$24.9B", "12%": a number with its unit, so a date's "12" isn't "12%"
_NAME = re.compile(r"\b[A-Z][A-Za-z&'-]{2,}\b")
_SENTENCE_START = re.compile(r"(?:^|[.!?:;]\s+)([A-Z][A-Za-z&'-]*)")


def grounded(why: str, signal: Signal, context: str) -> bool:
    """Every number, and every capitalised name not starting a sentence, in `why` is in the
    signal's evidence or the company's context."""
    evidence = " ".join(
        [signal.title, signal.detail, signal.company, signal.occurred_at or "", json.dumps(signal.also), context]
    )
    digits = {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(evidence)}
    if any(n.replace(",", "").rstrip(".") not in digits for n in _NUMBER.findall(why)):
        return False
    lowered = evidence.lower()
    starts = {m.start(1) for m in _SENTENCE_START.finditer(why)}
    for m in _NAME.finditer(why):
        name = m.group(0)
        if m.start() in starts or name.lower() in _COMMON:
            continue
        if name.lower().removesuffix("'s") not in lowered:
            return False
    return True
