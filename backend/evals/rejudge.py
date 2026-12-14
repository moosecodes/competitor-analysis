"""Re-judging saved outputs, with no pipeline rerun: how noisy the judge is, and how far a second
judge agrees with it.

    uv run python -m evals.rejudge noise --runs <at> [<at> ...] [--times 3] [--judge openai|claude]
    uv run python -m evals.rejudge second --runs <at> [<at> ...] [--judge claude]

`noise` rules on the same final claims `--times` times with one judge and reports each case's
precision across the repeats: its standard deviation is the judge's own noise, with the
pipeline held fixed (the runs' spread mixes both).

`second` rules on the runs' final claims with a second judge (Claude by default, another model
family: evals/judges.py) and sets it against the evals' judge as recorded in the runs: agreement,
Cohen's kappa, the confusion matrix, and the claims they disagree on, flagged `ambiguous`, with
precision both with and without them. The second judge's rulings are saved
(evals/history/judgements/) for the hand-labelled comparison (evals/labels.py).

Both read the runs' claims (evals/claims.py) and the cases' pages (backend/evals/cases/, or
`--cases-dir` for the server's), and refuse a case whose pages changed since the run.
"""

import argparse
import asyncio
import gzip
import json
import statistics
from pathlib import Path
from typing import Any

from evals.agreement import HEADER, compare, line
from evals.cases import Case, load
from evals.claims import CLAIMS, for_runs, stem
from evals.lookups import saved_pages
from evals.run import case_hash

JUDGEMENTS = CLAIMS.parent / "judgements"


def pages_of(case: Case) -> dict[str, str]:
    """A case's pages by URL, as run_case gives the judge."""
    return {**saved_pages(case.lookups), **{p["url"]: p["text"] for p in case.pages}}


def final_claims(rows: list[dict[str, Any]], cases: dict[str, Case]) -> dict[str, list[dict[str, Any]]]:
    """Each case's final claims across the runs, checked against the case's pages as run."""
    hashes = {r["case"]: r.get("case_hash") for r in rows if r["kind"] == "case"}
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        if r["kind"] != "final":
            continue
        case = cases.get(r["case"])
        if case is None:
            raise SystemExit(f"No case {r['case']!r} to re-judge against: pass --cases-dir.")
        if hashes.get(r["case"]) and hashes[r["case"]] != case_hash(case):
            raise SystemExit(f"Case {r['case']!r} has changed since the run: its claims can't be re-judged on it.")
        out.setdefault(r["case"], []).append(r)
    return out


async def rule_all(
    judge: Any, by_case: dict[str, list[dict[str, Any]]], cases: dict[str, Case]
) -> dict[str, list[Any]]:
    """The judge's rulings on every case's claims, in order (cases one after another)."""
    from evals.judges import rule

    out = {}
    for name, rows in by_case.items():
        out[name] = await rule(judge, [(r["claim"], r["urls"]) for r in rows], pages_of(cases[name]))
    return out


def precision(rulings: list[Any]) -> float | None:
    ruled = [r.supported for r in rulings if r is not None]
    return sum(ruled) / len(ruled) if ruled else None


def noise_report(repeats: list[dict[str, list[Any]]]) -> str:
    """Each case's precision over the repeats, and the spread of the mean: the judge's noise."""
    lines = ["| Case | Claims | Precision, each repeat | SD |", "|---|---|---|---|"]
    names = sorted(repeats[0])
    sds = []
    for name in names:
        values = [p for rep in repeats if (p := precision(rep[name])) is not None]
        sd = statistics.stdev(values) if len(values) > 1 else 0.0
        sds.append(sd)
        shown = ", ".join(f"{v * 100:.1f}%" for v in values)
        lines.append(f"| {name} | {len(repeats[0][name])} | {shown} | {sd * 100:.1f} pts |")
    means = [statistics.mean(p for name in names if (p := precision(rep[name])) is not None) for rep in repeats]
    overall = statistics.stdev(means) if len(means) > 1 else 0.0
    lines += [
        "",
        f"Mean precision each repeat: {', '.join(f'{m * 100:.1f}%' for m in means)}. "
        f"SD of the mean, from the judge alone: {overall * 100:.2f} pts; "
        f"mean per-case SD: {statistics.mean(sds) * 100:.1f} pts.",
    ]
    return "\n".join(lines)


def second_report(by_case: dict[str, list[dict[str, Any]]], second: dict[str, list[Any]], name: str) -> str:
    """The second judge against the recorded one: agreement, kappa, and precision with and
    without the claims they disagree on."""
    first_v, second_v = [], []
    with_all: list[tuple[str, bool]] = []
    for case, rows in by_case.items():
        for row, ruling in zip(rows, second[case], strict=True):
            if row.get("judge") is None or ruling is None:
                continue
            first_v.append(row["judge"]["supported"])
            second_v.append(ruling.supported)
            with_all.append((case, row["judge"]["supported"] == ruling.supported))
    c = compare(second_v, first_v)
    agreed_cases: dict[str, list[bool]] = {}
    all_cases: dict[str, list[bool]] = {}
    for (case, agree), supported in zip(with_all, first_v, strict=True):
        all_cases.setdefault(case, []).append(supported)
        if agree:
            agreed_cases.setdefault(case, []).append(supported)

    def mean_precision(per: dict[str, list[bool]]) -> float:
        return statistics.mean(sum(v) / len(v) for v in per.values() if v)

    ambiguous = len(first_v) - sum(a for _, a in with_all)
    return "\n".join(
        [
            HEADER,
            line(f"{name} vs the evals' judge", c),
            "",
            f"Ambiguous (the judges disagree): {ambiguous} of {len(first_v)} claims "
            f"({ambiguous / len(first_v) * 100:.1f}%)."
            if first_v
            else "No claims both judges ruled on.",
            f"Precision (the evals' judge): {mean_precision(all_cases) * 100:.1f}% with them, "
            f"{mean_precision(agreed_cases) * 100:.1f}% without them."
            if first_v
            else "",
        ]
    )


def save_judgements(
    runs: list[str], name: str, by_case: dict[str, list[dict[str, Any]]], rulings: dict[str, list[Any]]
) -> Path:
    """The second judge's rulings, claim by claim, for evals/labels.py."""
    JUDGEMENTS.mkdir(parents=True, exist_ok=True)
    out = JUDGEMENTS / f"{stem(runs[0])}-{name}.jsonl.gz"
    rows = []
    for case, claims in by_case.items():
        for row, r in zip(claims, rulings[case], strict=True):
            ruling = None if r is None else {"supported": r.supported, "problem": r.problem, "note": r.note}
            rows.append(
                {
                    "run": row["run"],
                    "case": case,
                    "claim": row["claim"],
                    "urls": row["urls"],
                    "judge": name,
                    "ruling": ruling,
                }
            )
    out.write_bytes(gzip.compress("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows).encode(), mtime=0))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("mode", choices=["noise", "second"])
    parser.add_argument("--runs", nargs="+", required=True)
    parser.add_argument("--times", type=int, default=3)
    parser.add_argument("--judge", choices=["openai", "claude"])
    parser.add_argument("--cases-dir", type=Path, help="the cases as run, if not the repo's")
    args = parser.parse_args()

    from app.config import Settings
    from app.pipeline.services import build_services

    settings = Settings(tavily_api_key="replayed", archive_path=None)
    cases = {c.name: c for c in load()} | ({c.name: c for c in load(args.cases_dir)} if args.cases_dir else {})
    by_case = final_claims(for_runs(args.runs), cases)
    from evals.judges import make

    kind = args.judge or ("openai" if args.mode == "noise" else "claude")
    judge = make(kind, settings, build_services(settings) if kind == "openai" else None)
    claims = sum(len(v) for v in by_case.values())
    print(f"{len(by_case)} cases, {claims} final claims; judge {judge.name}.", flush=True)
    if args.mode == "noise":
        repeats = []
        for n in range(args.times):
            repeats.append(asyncio.run(rule_all(judge, by_case, cases)))
            print(f"repeat {n + 1} of {args.times} done", flush=True)
        print(noise_report(repeats))
    else:
        rulings = asyncio.run(rule_all(judge, by_case, cases))
        print(second_report(by_case, rulings, judge.name))
        print(f"\nSaved: {save_judgements(args.runs, judge.name, by_case, rulings)}")
    if getattr(judge, "refusals", 0):
        print(f"Batches the judge refused (no verdicts): {judge.refusals}")  # type: ignore[attr-defined]


if __name__ == "__main__":
    main()
