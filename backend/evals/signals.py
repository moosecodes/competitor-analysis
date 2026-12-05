"""Signals evals (stage 3, docs/PLAN-signals.md section 8): are the right changes raised, are
they scored right, and does "why it matters" stay within its evidence?

    uv run python -m evals.signals [--triage]

Each case (evals/signal_cases/*.json) is a probe's two snapshots, labelled with what should be
raised:

    {"name", "source", "before", "after",
     "expected": [{"kind", "title_has"?, "min_score", "max_score"}],   # [] = nothing should be
     "context"?: "Company: … (for triage)"}

The rules run on every case (free, deterministic):
- precision: the share of raised signals that a label expects;
- recall: the share of labels raised;
- score agreement: the share of matched signals scored within the label's range.

With --triage (the live model; about a cent a case), cases with a context also go through triage
(app/signals/triage.py), and an independent judge (a separate prompt) reads each "why" against
its signal's evidence and the context: grounding is the share it finds says nothing more. The
admin panel runs the same thing (Server tasks → Run the signals evals) and shows it on
Performance. Cases come from production too: Server tasks → Export signal cases saves real
snapshot pairs with what they raised and the 👍/👎 they got, as drafts to label and commit.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.signals.rules import diff
from app.signals.store import Event, Probe, Signal

CASES = Path(__file__).parent / "signal_cases"

JUDGE_SYSTEM = """You audit short analyst notes. For each numbered note you get the change it
explains and what is known about the company. Decide only this: does the note state anything
(a figure, a date, a name, an event, a claim about the company) that the change and the context
don't say or directly imply? Interpretation is fine ("this may pressure margins"); new facts
are not. Judge each note on its own."""


class Expected(BaseModel):
    kind: str
    title_has: str | None = None
    min_score: int = Field(1, ge=1, le=5)
    max_score: int = Field(5, ge=1, le=5)


class SignalCase(BaseModel):
    name: str
    source: str
    before: dict[str, Any]
    after: dict[str, Any]
    expected: list[Expected] = []
    context: str | None = None


class JudgeNote(BaseModel):
    note: int
    grounded: bool


class JudgeNotes(BaseModel):
    notes: list[JudgeNote]


@dataclass
class CaseResult:
    case: str
    raised: int
    expected: int
    matched: int
    scored_right: int
    whys: int = 0
    grounded: int = 0
    problems: list[str] = field(default_factory=list)


def load(directory: Path = CASES) -> list[SignalCase]:
    return [SignalCase.model_validate_json(f.read_text()) for f in sorted(directory.glob("*.json"))]


def _matches(event: Event, label: Expected) -> bool:
    return event.kind == label.kind and (label.title_has is None or label.title_has.lower() in event.title.lower())


def run_rules(case: SignalCase) -> tuple[CaseResult, list[Event]]:
    events = diff(Probe(source=case.source, arg="eval", label="eval"), case.before, case.after)
    left = list(case.expected)
    matched, scored_right, problems = 0, 0, []
    for e in events:
        label = next((x for x in left if _matches(e, x)), None)
        if label is None:
            problems.append(f"raised what isn't expected: {e.kind} {e.title!r}")
            continue
        left.remove(label)
        matched += 1
        if label.min_score <= e.score <= label.max_score:
            scored_right += 1
        else:
            problems.append(f"{e.kind} scored {e.score}, expected {label.min_score}-{label.max_score}")
    problems += [f"missed {x.kind}" + (f" ({x.title_has})" if x.title_has else "") for x in left]
    return CaseResult(case.name, len(events), len(case.expected), matched, scored_right, problems=problems), events


async def run_triage(llm: Any, case: SignalCase, events: list[Event], result: CaseResult, judge: Any = None) -> None:
    """Triage the case's signals (with its context), then have the judge read each "why"
    (`judge`: its own model, JUDGE_MODEL; else the triage's)."""
    from app.signals.triage import triage

    if not case.context or not events:
        return
    signals = [
        Signal(**e.model_dump(), id=n, company_key="eval", company=case.name, detected_at=datetime.now(UTC))
        for n, e in enumerate(events, start=1)
    ]
    verdicts = await triage(llm, case.context, signals)
    whys = [(s, verdicts[s.id].why) for s in signals if s.id in verdicts and verdicts[s.id].why]
    result.whys = len(whys)
    if not whys:
        return
    blocks = [f"Context:\n{case.context}"]
    for n, (s, why) in enumerate(whys, start=1):
        blocks.append(f"[N{n}] Change: {s.title}. {s.detail}\nNote: {why}")
    judged, _ = await (judge or llm).structured(JudgeNotes, JUDGE_SYSTEM, "\n\n".join(blocks))
    ruled = {j.note: j.grounded for j in judged.notes if 1 <= j.note <= len(whys)}
    result.grounded = sum(ruled.values())
    result.problems += [f"ungrounded why: {whys[n - 1][1]!r}" for n, ok in ruled.items() if not ok]


def summary(results: list[CaseResult]) -> dict[str, Any]:
    raised = sum(r.raised for r in results)
    expected = sum(r.expected for r in results)
    matched = sum(r.matched for r in results)
    whys = sum(r.whys for r in results)
    return {
        "cases": len(results),
        "precision": round(matched / raised, 3) if raised else None,
        "recall": round(matched / expected, 3) if expected else None,
        "score_agreement": round(sum(r.scored_right for r in results) / matched, 3) if matched else None,
        "grounding": round(sum(r.grounded for r in results) / whys, 3) if whys else None,
        "whys": whys,
    }


async def evaluate(
    cases: list[SignalCase], llm: Any = None, judge: Any = None
) -> tuple[dict[str, Any], list[CaseResult]]:
    results = []
    for case in cases:
        result, events = run_rules(case)
        if llm is not None:
            try:
                await run_triage(llm, case, events, result, judge)
            except Exception as exc:  # one case's model failure doesn't stop the run
                result.problems.append(f"triage failed: {type(exc).__name__}")
        results.append(result)
    return summary(results), results


def record(summary_: dict[str, Any], results: list[CaseResult]) -> dict[str, Any]:
    return {"at": datetime.now(UTC).isoformat(), **summary_, "results": [asdict(r) for r in results]}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--triage", action="store_true", help="triage and judge too, with the live model")
    args = parser.parse_args()
    llm = judge = None
    if args.triage:
        from app.config import Settings
        from app.pipeline.services import build_services

        services = build_services(Settings())
        llm, judge = services.llm, services.llm_for("judge")
    totals, results = asyncio.run(evaluate(load(), llm, judge))
    for r in results:
        mark = "ok" if not r.problems else "; ".join(r.problems)
        print(f"{r.case}: raised {r.raised}, expected {r.expected}, matched {r.matched} — {mark}")
    print(json.dumps(totals, indent=2))
    sys.exit(0 if all(not r.problems for r in results) else 1)


if __name__ == "__main__":
    main()
