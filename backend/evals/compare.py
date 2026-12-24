"""Paired comparison of two sets of eval runs on the same cases: the decision rule for a change.

    uv run python -m evals.compare --baseline <at> [<at> ...] --variant <at> [<at> ...]

reads each run's claims (evals/claims.py) and, case by case, compares the variant with the
baseline. A paired bootstrap (10,000 resamples by default) resamples the cases, then the claims
within each case, and gives the mean difference and its 95% interval for precision, recall,
claims a report, backed as written, tokens and seconds. Welch's t-test on the runs' means is
printed alongside, for continuity with docs/RESULTS.md, but the bootstrap decides:

  guard (a run fails)    precision's interval lies wholly below -GUARD_PRECISION (2 points), or
                         claims a report fell more than GUARD_CLAIMS (5%)
  accept (a change)      precision's interval lies wholly above 0, claims a report fell no more
                         than 5%, and recall's interval reaches 0 or above

Why paired: the 17 cases differ far more from each other (precision 60% to 95%) than a change
moves them; comparing each case with itself removes that spread, so a smaller effect shows. Why
resample claims too: a case's precision rests on 30 to 60 claims, and that sampling noise
belongs in the interval.

Precision here is as the runs report it: the mean over cases of each case's share of final
claims the judge supported. Claims with an empty cited passage are left out with
`--skip-empty` (the judge saw no text: a missing page, not a bad claim).
"""

import argparse
import statistics
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from evals.claims import for_runs
from evals.measure import UNSCORED_SECTIONS

NONE = "\u2013"  # an en dash, for a figure there isn't

RESAMPLES = 10_000
GUARD_PRECISION = 0.02  # a run fails if precision is surely worse by more than this
GUARD_CLAIMS = 0.05  # or if it says this much less
SEED = 20261213


@dataclass
class CaseArms:
    """One case's figures in each arm: its claims' judge verdicts (1/0), and per-run values."""

    base_verdicts: list[int] = field(default_factory=list)
    variant_verdicts: list[int] = field(default_factory=list)
    base: dict[str, list[float]] = field(default_factory=dict)  # per run: claims, recall, backed, tokens, seconds
    variant: dict[str, list[float]] = field(default_factory=dict)


CASE_FIGURES = ("claims", "recall", "backed_as_written", "tokens", "seconds")


def arms(
    baseline: list[dict[str, Any]], variant: list[dict[str, Any]], skip_empty: bool = False
) -> dict[str, CaseArms]:
    """The cases both arms ran, with each arm's verdicts and per-run figures."""
    out: dict[str, CaseArms] = {}

    def add(rows: list[dict[str, Any]], side: str) -> None:
        for r in rows:
            arm = out.setdefault(r["case"], CaseArms())
            if r["kind"] == "final" and r.get("judge") is not None:
                if skip_empty and r.get("empty_passages"):
                    continue
                if r.get("section") in UNSCORED_SECTIONS:  # judged, not counted (evals/measure.py)
                    continue
                getattr(arm, f"{side}_verdicts").append(int(r["judge"]["supported"]))
            elif r["kind"] == "case":
                figures = getattr(arm, side)
                for key in CASE_FIGURES:
                    if r.get(key) is not None:
                        figures.setdefault(key, []).append(float(r[key]))

    add(baseline, "base")
    add(variant, "variant")
    return {name: a for name, a in out.items() if a.base_verdicts and a.variant_verdicts}


@dataclass
class Effect:
    metric: str
    baseline: float | None
    variant: float | None
    diff: float | None  # variant - baseline (a relative change for claims, tokens and seconds)
    low: float | None  # its 95% interval
    high: float | None
    relative: bool = False


def _interval(samples: np.ndarray) -> tuple[float, float]:
    low, high = np.percentile(samples, [2.5, 97.5])
    return float(low), float(high)


def paired_bootstrap(cases: dict[str, CaseArms], resamples: int = RESAMPLES, seed: int = SEED) -> list[Effect]:
    """Each metric's paired difference, with a 95% interval from resampling cases and, for
    precision, the claims within each sampled case."""
    if not cases:
        return []
    rng = np.random.default_rng(seed)
    names = sorted(cases)
    n = len(names)
    picks = rng.integers(0, n, size=(resamples, n))  # the cases each resample takes

    # precision: a case's share supported, from its claims resampled with replacement
    def case_precisions(verdicts: list[int]) -> np.ndarray:
        v = np.asarray(verdicts, dtype=float)
        draws = rng.integers(0, len(v), size=(resamples, len(v)))
        return v[draws].mean(axis=1)  # (resamples,)

    base_p = np.stack([case_precisions(cases[c].base_verdicts) for c in names], axis=1)  # (resamples, n)
    var_p = np.stack([case_precisions(cases[c].variant_verdicts) for c in names], axis=1)
    rows = np.arange(resamples)[:, None]
    diffs = (var_p[rows, picks] - base_p[rows, picks]).mean(axis=1)
    point_b = statistics.mean(sum(cases[c].base_verdicts) / len(cases[c].base_verdicts) for c in names)
    point_v = statistics.mean(sum(cases[c].variant_verdicts) / len(cases[c].variant_verdicts) for c in names)
    low, high = _interval(diffs)
    effects = [Effect("precision", point_b, point_v, point_v - point_b, low, high)]

    # the per-case figures: each case's mean over its runs, cases resampled
    for key in CASE_FIGURES:
        have = [c for c in names if cases[c].base.get(key) and cases[c].variant.get(key)]
        if not have:
            effects.append(Effect(key, None, None, None, None, None))
            continue
        b = np.array([statistics.mean(cases[c].base[key]) for c in have])
        v = np.array([statistics.mean(cases[c].variant[key]) for c in have])
        relative = key in ("claims", "tokens", "seconds")
        idx = rng.integers(0, len(have), size=(resamples, len(have)))
        if relative:  # the change in the total, as a share: "-4% claims"
            samples = v[idx].sum(axis=1) / np.maximum(b[idx].sum(axis=1), 1e-9) - 1
            point = float(v.sum() / b.sum() - 1) if b.sum() else None
        else:
            samples = (v[idx] - b[idx]).mean(axis=1)
            point = float((v - b).mean())
        low, high = _interval(samples)
        effects.append(Effect(key, float(b.mean()), float(v.mean()), point, low, high, relative))
    return effects


def guard(effects: list[Effect], precision: float = GUARD_PRECISION, claims: float = GUARD_CLAIMS) -> list[str]:
    """Why a run fails against its baseline (empty: it passes)."""
    by = {e.metric: e for e in effects}
    problems = []
    p = by.get("precision")
    if p and p.diff is not None and p.low is not None and p.high is not None and p.high < -precision:
        problems.append(
            f"precision fell: {p.diff * 100:+.1f} pts (95% CI {p.low * 100:+.1f} to {p.high * 100:+.1f}), "
            f"surely worse by more than {precision * 100:.0f} pts"
        )
    c = by.get("claims")
    if c and c.diff is not None and c.diff < -claims:
        problems.append(f"claims a report fell {c.diff * 100:+.1f}%, more than {claims * 100:.0f}%")
    return problems


def accept(effects: list[Effect], claims: float = GUARD_CLAIMS) -> tuple[bool, list[str]]:
    """Whether a change is accepted (docs/RESULTS.md, "Acceptance"), and why not if it isn't."""
    by = {e.metric: e for e in effects}
    reasons = []
    p, c, r = by.get("precision"), by.get("claims"), by.get("recall")
    if not p or p.low is None or p.low <= 0:
        reasons.append("precision's gain isn't surely above 0 (its 95% CI includes 0 or less)")
    if c and c.diff is not None and c.diff < -claims:
        reasons.append(f"claims a report fell {c.diff * 100:.1f}%, more than {claims * 100:.0f}%")
    if r and r.high is not None and r.high < 0:
        reasons.append("recall is surely worse (its 95% CI is below 0)")
    for key in ("tokens", "seconds"):
        e = by.get(key)
        if e and e.diff is not None and e.diff > 0.20:
            reasons.append(f"note: {key} rose {e.diff * 100:.0f}% (flagged over 20%, not a rejection)")
    return not [x for x in reasons if not x.startswith("note:")], reasons


def welch_by_run(baseline: list[dict[str, Any]], variant: list[dict[str, Any]]) -> tuple[float, float, float] | None:
    """Welch's t-test on the runs' mean precision, as docs/RESULTS.md compares releases."""
    from evals.history import welch

    def run_means(rows: list[dict[str, Any]]) -> list[float]:
        per: dict[str, dict[str, list[int]]] = {}
        for r in rows:
            if r["kind"] == "final" and r.get("judge") is not None:
                per.setdefault(r["run"], {}).setdefault(r["case"], []).append(int(r["judge"]["supported"]))
        return [statistics.mean(sum(v) / len(v) for v in cases.values()) for cases in per.values()]

    return welch(run_means(baseline), run_means(variant))


def table(effects: list[Effect]) -> str:
    lines = ["| Metric | Baseline | Variant | Difference | 95% CI |", "|---|---|---|---|---|"]
    for e in effects:
        if e.diff is None or e.low is None or e.high is None or e.baseline is None or e.variant is None:
            lines.append(f"| {e.metric} | {NONE} | {NONE} | {NONE} | {NONE} |")
            continue
        if e.relative:
            values = f"{e.baseline:,.1f} | {e.variant:,.1f}"
            diff = f"{e.diff * 100:+.1f}%"
            ci = f"{e.low * 100:+.1f}% to {e.high * 100:+.1f}%"
        else:
            values = f"{e.baseline * 100:.1f}% | {e.variant * 100:.1f}%"
            diff = f"{e.diff * 100:+.1f} pts"
            ci = f"{e.low * 100:+.1f} to {e.high * 100:+.1f} pts"
        lines.append(f"| {e.metric} | {values} | {diff} | {ci} |")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--baseline", nargs="+", required=True, help="the baseline runs, by time (at)")
    parser.add_argument("--variant", nargs="+", required=True, help="the variant's runs, by time (at)")
    parser.add_argument("--resamples", type=int, default=RESAMPLES)
    parser.add_argument("--guard-precision", type=float, default=GUARD_PRECISION)
    parser.add_argument("--guard-claims", type=float, default=GUARD_CLAIMS)
    parser.add_argument("--skip-empty", action="store_true", help="leave out claims whose cited page had no text")
    args = parser.parse_args()
    base, var = for_runs(args.baseline), for_runs(args.variant)
    cases = arms(base, var, skip_empty=args.skip_empty)
    effects = paired_bootstrap(cases, args.resamples)
    print(f"{len(cases)} cases in both arms; {args.resamples:,} paired resamples (cases, then claims).\n")
    print(table(effects))
    w = welch_by_run(base, var)
    print(
        "\nWelch's t-test on the runs' precision (for continuity): "
        + (f"{w[0] * 100:+.1f} pts, p={w[2]:.3f}" if w else "needs 2 runs a side")
    )
    problems = guard(effects, args.guard_precision, args.guard_claims)
    print("\nGuard: " + ("passes" if not problems else "FAILS: " + "; ".join(problems)))
    ok, reasons = accept(effects, args.guard_claims)
    print("Accept: " + ("yes" if ok else "no") + "".join(f"\n  - {r}" for r in reasons))


if __name__ == "__main__":
    main()
