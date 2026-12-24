"""The paired comparison (evals/compare.py) and the claims files it reads (evals/claims.py)."""

from pathlib import Path
from typing import Any

import pytest

from evals import claims
from evals.compare import accept, arms, guard, paired_bootstrap, table, welch_by_run


def rows(
    run: str, per_case: dict[str, float], n: int = 40, claims_a_report: float = 40, recall: float = 0.2
) -> list[dict[str, Any]]:
    """A run's claims: each case's final claims with the judge supporting `share` of them."""
    out: list[dict[str, Any]] = []
    for case, share in per_case.items():
        supported = round(share * n)
        for i in range(n):
            out.append({"run": run, "case": case, "kind": "final", "judge": {"supported": i < supported}})
        out.append(
            {
                "run": run,
                "case": case,
                "kind": "case",
                "claims": claims_a_report,
                "recall": recall,
                "backed_as_written": 0.88,
                "tokens": 180_000,
                "seconds": 90,
            }
        )
    return out


# cases that differ a lot from each other, as the real ones do
CASES = {f"c{i}": p for i, p in enumerate([0.6, 0.7, 0.75, 0.8, 0.85, 0.9, 0.95, 0.65, 0.72, 0.88])}


def shifted(by: float) -> dict[str, float]:
    return {c: min(1.0, p + by) for c, p in CASES.items()}


def effect(effects: list[Any], name: str) -> Any:
    return next(e for e in effects if e.metric == name)


def test_a_consistent_gain_is_accepted_and_no_change_is_not() -> None:
    base = rows("b1", CASES) + rows("b2", CASES)
    better = rows("v1", shifted(0.08)) + rows("v2", shifted(0.08))
    effects = paired_bootstrap(arms(base, better), resamples=2000)
    p = effect(effects, "precision")
    assert p.diff == pytest.approx(0.08, abs=0.01) and p.low > 0  # every case moved: surely a gain
    assert accept(effects) == (True, [])
    assert guard(effects) == []

    same = paired_bootstrap(arms(base, rows("v1", CASES)), resamples=2000)
    ok, reasons = accept(same)
    assert not ok and "isn't surely above 0" in reasons[0]
    assert guard(same) == []  # no change is no failure either


def test_the_guard_fails_a_run_that_is_surely_worse_or_says_much_less() -> None:
    base = rows("b1", CASES) + rows("b2", CASES) + rows("b3", CASES)  # 3 runs a side, as a change gets
    down = rows("v1", shifted(-0.08)) + rows("v2", shifted(-0.08)) + rows("v3", shifted(-0.08))
    worse = paired_bootstrap(arms(base, down), resamples=2000)
    assert effect(worse, "precision").high < -0.02
    assert guard(worse)[0].startswith("precision fell")
    shorter = paired_bootstrap(arms(base, rows("v1", CASES, claims_a_report=34)), resamples=2000)
    # one run of 40 claims a case: an 8-point drop is within the claims' sampling noise
    one = paired_bootstrap(arms(rows("b1", CASES), rows("v1", shifted(-0.08))), resamples=2000)
    assert effect(one, "precision").high > -0.02 and guard(one) == []
    assert effect(shorter, "claims").diff == pytest.approx(-0.15)
    [problem] = guard(shorter)
    assert "claims a report fell -15.0%" in problem
    ok, reasons = accept(paired_bootstrap(arms(base, rows("v1", shifted(0.1), claims_a_report=34)), resamples=2000))
    assert not ok and any("claims a report fell" in r for r in reasons)  # precision bought by saying less


def test_cases_only_one_arm_ran_are_left_out_and_empty_passages_can_be() -> None:
    base = rows("b1", CASES)
    variant = rows("v1", {"c0": 0.6, "c1": 0.7})  # a development run on two cases
    assert set(arms(base, variant)) == {"c0", "c1"}
    variant[0]["empty_passages"] = 1
    assert len(arms(base, variant, skip_empty=True)["c0"].variant_verdicts) == 39


def test_the_table_and_welch_for_continuity() -> None:
    base = rows("b1", CASES) + rows("b2", shifted(0.01))
    variant = rows("v1", shifted(0.05)) + rows("v2", shifted(0.06))
    effects = paired_bootstrap(arms(base, variant), resamples=500)
    text = table(effects)
    assert "| precision |" in text and " pts |" in text and "| claims | 40.0 | 40.0 | +0.0% |" in text
    w = welch_by_run(base, variant)
    assert w is not None and w[0] > 0


def test_claims_files_round_trip(tmp_path: Path) -> None:
    at = "2026-12-13T10:00:00.123456+00:00"
    path = claims.save(at, [{"case": "c0", "kind": "final"}], tmp_path)
    assert path.name == "2026-12-13T10-00-00Z.jsonl.gz"
    assert claims.load(path) == [{"run": at, "case": "c0", "kind": "final"}]
    assert claims.save(at, [{"case": "c0", "kind": "final"}], tmp_path).read_bytes() == path.read_bytes()
    assert claims.for_runs([at], tmp_path)[0]["case"] == "c0"
    with pytest.raises(FileNotFoundError, match="No claims recorded"):
        claims.for_runs(["2026-01-01T00:00:00+00:00"], tmp_path)


def test_a_run_is_judged_by_the_paired_guard_when_the_baseline_has_claims() -> None:
    from evals.run import Result, verdict

    def run_of(per_case: dict[str, float], name: str) -> list[Result]:
        out = []
        for case in per_case:
            r = Result(case, True, 3, 40, 0, 0, 0.9, 1, 0, per_case[case], 40, 1.0, 100)
            r.claim_records = [x for x in rows(name, {case: per_case[case]})]
            out.append(r)
        return out

    base_claims = [c for n in ("b1", "b2", "b3") for r in run_of(CASES, n) for c in r.claim_records]
    # 12 points down on every case: no old 10-point rule needed to catch it
    passed, problems = verdict(run_of(shifted(-0.12), "v1"), {"precision": 0.5}, base_claims)
    assert not passed and problems[0].startswith("precision fell")
    assert verdict(run_of(CASES, "v1"), {"precision": 0.99}, base_claims) == (True, [])  # the old rule would fail it
    assert not verdict(run_of(CASES, "v1"), {"precision": 0.99})[0]  # and does, without the baseline's claims


def test_recommendations_are_judged_but_left_out_of_the_comparison() -> None:
    base = rows("b1", {"c0": 0.8})
    variant = rows("v1", {"c0": 0.8})
    advice = {"run": "v1", "case": "c0", "kind": "final", "section": "Recommendation", "judge": {"supported": False}}
    assert len(arms(base, [*variant, advice])["c0"].variant_verdicts) == 40
