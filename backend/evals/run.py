"""Run the eval cases through the real pipeline and measure the reports.

    uv run python -m evals.run --live [--baseline evals/baseline.json] [--update-baseline] [--record-lookups]

Each case (evals/cases/*.json, see evals/cases.py) is a real report's evidence. The pipeline
runs for real, with the live model, on a replayed web (evals/replay.py): the same pages every
time, and no search cost. The structured lookups (SEC filings, pricing history, job postings…)
are replayed too, from the answers saved in the case (evals/lookups.py); --record-lookups asks
the real sources for any the case doesn't have yet and saves them into the case file, to commit.
For each report:

- structure: every claim cited, citations that exist, rivals profiled (guarantees: must hold);
- the fact-check: share of cited claims backed as written, corrected, removed;
- citation precision: an independent judge (a separate prompt, not the pipeline's checker)
  reads a sample of the final claims against the passages they cite;
- cost: tokens and seconds.

Compared with the baseline (evals/baseline.json): a guarantee that fails, or precision or
"backed as written" falling more than TOLERANCE below it (10 points: runs vary), fails the run (exit 1). The summary
goes to stdout. The admin panel runs the same thing on the server (app/admin_tasks.py). A live run costs
roughly $0.05-0.10 a case (the model only).
"""

import argparse
import asyncio
import json
import os
import random
import sys
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from app.config import Settings
from app.pipeline.graph import run_analysis
from app.pipeline.services import Services
from app.schemas import Report
from evals.cases import Case, load, save
from evals.lookups import RecordingData, ReplayData, saved_pages

BASELINE = Path(__file__).parent / "baseline.json"
TOLERANCE = 0.10  # runs vary by about this much on a few cases (evals/baseline.json); tighten with more cases
JUDGED = 15  # claims a report, at most
JUDGE_CHARS = 6000  # of each cited source's text, shown to the judge (as the pipeline's checker sees)

JUDGE_SYSTEM = """You audit citations. For each numbered claim you get the exact text of the
passages it cites. Decide only this: do those passages state or directly imply the claim?
Numbers, names and dates must match. Paraphrase is fine; anything the passages don't say is
not supported. Judge each claim on its own passages only."""


class JudgeVerdict(BaseModel):
    claim: int
    supported: bool


class JudgeVerdicts(BaseModel):
    verdicts: list[JudgeVerdict] = Field(description="One per claim, by its number.")


@dataclass
class Result:
    case: str
    ok: bool
    rivals: int
    claims: int
    uncited: int
    bad_citations: int
    backed_as_written: float | None
    corrected: int
    removed: int
    precision: float | None
    judged: int
    seconds: float
    tokens: int
    error: str | None = None
    lookups: int = 0  # structured lookups the researchers made
    missed: int = 0  # of them, ones the case had no saved answer for
    # The claims the fact-check didn't find backed as written: how many of each kind of problem,
    # and each one (where, problem, note, outcome, the claim), to see what to improve.
    problems: dict[str, int] = field(default_factory=dict)
    flagged: list[dict[str, str]] = field(default_factory=list)


def claims_of(report: Report) -> list[tuple[str, list[int]]]:
    items: list[Any] = [*report.key_findings]
    for c in report.companies:
        items += [*c.strengths, *c.weaknesses]
    s = report.swot
    items += [*s.strengths, *s.weaknesses, *s.opportunities, *s.threats]
    out = [(i.text, i.source_ids) for i in items]
    out += [(f"{r.title}: {r.description}", r.source_ids) for r in report.risks]
    out += [(f"{r.title}: {r.rationale}", r.source_ids) for r in report.recommendations]
    out += [(f"{p.name}: {p.description} Sales: {p.sales}", p.source_ids) for p in report.products]
    return out


async def judge(services: Services, report: Report, pages: dict[str, str], seed: int = 7) -> tuple[float | None, int]:
    """Citation precision on a sample of the report's claims."""
    text_of = {s.id: pages.get(s.url, "") for s in report.sources}
    claims = [(t, ids) for t, ids in claims_of(report) if ids]
    random.Random(seed).shuffle(claims)
    sample = claims[:JUDGED]
    if not sample:
        return None, 0
    blocks = []
    for n, (text, ids) in enumerate(sample, start=1):
        cited = "\n".join(f"[S{i}] {text_of.get(i, '')[:JUDGE_CHARS]}" for i in ids)
        blocks.append(f"[C{n}] {text}\nPassages:\n{cited}")
    llm = services.llm_for("judge")  # JUDGE_MODEL, if set: a different model from the writer's
    verdicts, _ = await llm.structured(JudgeVerdicts, JUDGE_SYSTEM, "\n\n".join(blocks))
    ruled = {v.claim: v.supported for v in verdicts.verdicts if 1 <= v.claim <= len(sample)}
    return (sum(ruled.values()) / len(ruled) if ruled else None), len(ruled)


async def run_case(case: Case, settings: Settings, services: Services, on_event: Any = None) -> Result:
    started = time.perf_counter()
    try:
        report = await run_analysis(case.company, settings, services, website=case.website, on_event=on_event)
    except Exception as exc:
        seconds = round(time.perf_counter() - started, 1)
        return Result(case.name, False, 0, 0, 0, 0, None, 0, 0, None, 0, seconds, 0, str(exc))
    known = {s.id for s in report.sources}
    claims = claims_of(report)
    v = report.stats.verification
    pages = {**saved_pages(case.lookups), **{p["url"]: p["text"] for p in case.pages}}
    precision, judged = await judge(services, report, pages)
    data = services.data
    rivals = sum(1 for c in report.companies if not c.is_target)
    uncited = sum(1 for _, ids in claims if not ids)
    bad = sum(1 for _, ids in claims for i in ids if i not in known)
    return Result(
        case=case.name,
        ok=uncited == 0 and bad == 0 and rivals >= case.min_rivals,
        rivals=rivals,
        claims=len(claims),
        uncited=uncited,
        bad_citations=bad,
        backed_as_written=round(v.supported / v.checked, 3) if v and v.checked else None,
        corrected=v.corrected if v else 0,
        removed=v.removed if v else 0,
        precision=round(precision, 3) if precision is not None else None,
        judged=judged,
        seconds=round(time.perf_counter() - started, 1),
        tokens=report.stats.input_tokens + report.stats.output_tokens,
        lookups=len(getattr(data, "asked", None) or getattr(data, "added", None) or []),
        missed=len(getattr(data, "missed", [])),
        problems=_count(f.problem for f in report._flags),
        flagged=[
            {"where": f.where, "problem": f.problem, "note": f.note, "outcome": f.outcome, "claim": f.claim[:300]}
            for f in report._flags
        ],
    )


def _count(kinds: Any) -> dict[str, int]:
    counts: dict[str, int] = {}
    for kind in kinds:
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def problems_of(results: list[Result]) -> dict[str, int]:
    """Every case's claims not backed as written, by kind of problem, most common first."""
    total: dict[str, int] = {}
    for r in results:
        for kind, n in r.problems.items():
            total[kind] = total.get(kind, 0) + n
    return dict(sorted(total.items(), key=lambda kv: -kv[1]))


def _mean(values: list[float | None]) -> float | None:
    real = [v for v in values if v is not None]
    return round(sum(real) / len(real), 3) if real else None


def verdict(results: list[Result], baseline: dict[str, Any] | None) -> tuple[bool, list[str]]:
    problems = [f"{r.case}: {r.error or 'a guarantee failed'}" for r in results if not r.ok]
    summary = {
        "precision": _mean([r.precision for r in results]),
        "backed_as_written": _mean([r.backed_as_written for r in results]),
    }
    if baseline:
        for key, value in summary.items():
            before = baseline.get(key)
            if before is not None and value is not None and value < before - TOLERANCE:
                problems.append(f"{key} fell from {before:.0%} to {value:.0%}")
    return not problems, problems


def _pct(value: float | None) -> str:
    return f"{value:.0%}" if value is not None else "n/a"


def markdown(results: list[Result], problems: list[str]) -> str:
    lines = [
        "## Report quality evals",
        "",
        "| Case | Rivals | Claims | Uncited | Backed as written | Corrected | Removed | Precision (judged) | Lookups "
        "(not saved) | Seconds |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.case} | {r.rivals} | {r.claims} | {r.uncited} | {_pct(r.backed_as_written)} | {r.corrected} | "
            f"{r.removed} | {_pct(r.precision)} ({r.judged}) | {r.lookups} ({r.missed}) | {r.seconds} |"
        )
    kinds = problems_of(results)
    if kinds:
        lines += ["", "Not backed as written, by kind: " + ", ".join(f"{k} {n}" for k, n in kinds.items())]
    lines += ["", "**Passed.**" if not problems else "**Failed:**", *[f"- {p}" for p in problems]]
    return "\n".join(lines)


def replay_data(case: Case, real_data: Any, record: bool = False) -> ReplayData | RecordingData | None:
    """The case's saved lookups (none when no structured source is switched on); with `record`,
    the real sources answer what isn't saved, and their answers are saved into the case."""
    if real_data is None:
        return None
    data: ReplayData | RecordingData = RecordingData(real_data, case.lookups) if record else ReplayData(case.lookups)
    data.enabled = list(real_data.enabled)
    return data


async def evaluate(cases: list[Case], settings: Settings, services_for: Any, on_event: Any = None) -> list[Result]:
    """`on_event`: each case's pipeline progress (the admin panel's progress bar, app/admin_tasks.py)."""
    return [await run_case(case, settings, services_for(case), on_event) for case in cases]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="use the live model (needs OPENAI_API_KEY)")
    parser.add_argument("--baseline", type=Path, default=BASELINE)
    parser.add_argument("--update-baseline", action="store_true")
    parser.add_argument(
        "--record-lookups",
        action="store_true",
        help="ask the real structured sources for lookups a case hasn't saved, and save them into the case",
    )
    args = parser.parse_args()
    if not args.live:
        raise SystemExit("Pass --live to run with the real model (the tests cover the harness with a fake one).")
    cases = load()
    if not cases:
        raise SystemExit("No cases in evals/cases/: export some with `python -m evals.cases export`.")
    # Your .env (the repo's, as the app reads it) or the environment gives the model and its key;
    # search is replayed, so Tavily's key isn't needed, and nothing is archived.
    settings = Settings(tavily_api_key=os.environ.get("TAVILY_API_KEY") or "replayed", archive_path=None)
    from app.pipeline.services import build_services

    real = build_services(settings)

    def services_for(case: Case) -> Services:
        print(f"{case.name}…", flush=True)
        return Services(
            llm=real.llm,
            search=case.replay_search(),
            embeddings=real.embeddings,
            data=replay_data(case, real.data, record=args.record_lookups),
            roles=real.roles,
        )

    print("Models:", ", ".join(f"{role} {model}" for role, model in real.models().items()), flush=True)
    results = asyncio.run(evaluate(cases, settings, services_for))
    if args.record_lookups:
        for case in cases:
            print(f"saved {save(case)} ({len(case.lookups)} lookups)")
    baseline = json.loads(args.baseline.read_text()) if args.baseline.exists() else None
    passed, problems = verdict(results, baseline)
    report = markdown(results, problems)
    print(report)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a") as f:
            f.write(report + "\n")
    if args.update_baseline:
        args.baseline.write_text(
            json.dumps(
                {
                    "precision": _mean([r.precision for r in results]),
                    "backed_as_written": _mean([r.backed_as_written for r in results]),
                    "results": [asdict(r) for r in results],
                },
                indent=2,
            )
            + "\n"
        )
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
