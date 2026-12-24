"""The results history (evals/history.py): eval runs and live checks summarised into the repo's
history files, merged without losing what's written by hand, and rendered into docs/RESULTS.md."""

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

import evals.history as history
from evals.history import (
    NONE,
    chart,
    compare_table,
    merge,
    quality_section,
    release_table,
    replace_section,
    summarize_run,
    welch,
)


def run_record(at: str, backed: list[float], precision: list[float], **extra: object) -> dict[str, object]:
    results = [
        {
            "case": f"c{i}",
            "ok": True,
            "claims": 40,
            "corrected": 2,
            "removed": 1,
            "backed_as_written": b,
            "precision": p,
            "seconds": 50.0,
            "tokens": 100_000,
        }
        for i, (b, p) in enumerate(zip(backed, precision, strict=True))
    ]
    return {"at": at, "passed": True, "problems": [], "results": results, **extra}


def test_a_run_is_summarised_as_the_harness_averages_it() -> None:
    record = run_record(
        "2026-12-05T22:06:29+00:00",
        [0.9, 1.0],
        [0.8, 0.9],
        release="v0.1.96",
        note="writer rule",
        models={"default": "gpt-6-luna", "judge": "gpt-6.2-sol"},
        not_backed={"partly": 3},
    )
    record["results"].append({"case": "broken", "ok": False, "backed_as_written": None, "precision": None})  # type: ignore[attr-defined]
    s = summarize_run(record)
    assert s["backed_as_written"] == 0.95 and s["precision"] == 0.85  # the failed case adds nothing
    assert (s["cases"], s["failed"], s["claims"], s["corrected"], s["removed"]) == (3, 1, 80, 4, 2)
    assert s["release"] == "v0.1.96" and s["note"] == "writer rule" and s["not_backed"] == {"partly": 3}
    assert s["tokens"] == 100_000 and s["seconds"] == 50.0


def test_merging_keeps_what_was_written_by_hand(tmp_path: Path) -> None:
    path = tmp_path / "runs.jsonl"
    first = summarize_run(run_record("2026-12-05T20:04:00+00:00", [0.85], [0.85]))
    assert merge(path, [first]) == 1
    rows = history.load(path)
    rows[0]["note"], rows[0]["release"] = "baseline: 12 cases", "v0.1.93"  # annotated by hand
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    again = summarize_run(run_record("2026-12-05T20:04:00+00:00", [0.85], [0.85]))
    later = summarize_run(run_record("2026-12-05T21:26:00+00:00", [0.93], [0.82], release="v0.1.95"))
    assert merge(path, [again, later]) == 1  # only the new run is new
    rows = history.load(path)
    assert [r["at"][:16] for r in rows] == ["2026-12-05T20:04", "2026-12-05T21:26"]
    assert rows[0]["note"] == "baseline: 12 cases" and rows[0]["release"] == "v0.1.93"


def test_a_release_is_shown_with_its_spread(tmp_path: Path) -> None:
    runs = [
        summarize_run(run_record(f"2026-12-05T2{i}:00:00+00:00", [b] * 12, [p] * 12, release="v0.1.95"))
        for i, (b, p) in enumerate([(0.933, 0.817), (0.922, 0.811), (0.94, 0.845)])
    ]
    runs.append(summarize_run(run_record("2026-12-04T04:00:00+00:00", [0.93] * 3, [0.95] * 3, release="v0.1.80")))
    table = release_table(runs)
    assert (
        "| v0.1.95 (12 cases, gpt-6-luna) | 3 | 93.2% (92.2% to 94.0%) | 82.4% (81.1% to 84.5%) | 7.6 pts short "
        f"| {NONE} | {NONE} | {NONE} | 480 | 12.0 |"
    ) in table
    assert "v0.1.80" not in table  # three cases: not comparable with the 12-case runs


def test_rendering_rewrites_only_the_generated_parts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    runs_file, production_file = tmp_path / "runs.jsonl", tmp_path / "production.jsonl"
    monkeypatch.setattr(history, "RUNS", runs_file)
    monkeypatch.setattr(history, "PRODUCTION", production_file)
    merge(runs_file, [summarize_run(run_record("2026-12-05T21:26:00+00:00", [0.93], [0.82], release="v0.1.95"))])
    merge(
        production_file,
        [
            {
                "version": 1,
                "slug": "acme",
                "at": "2026-12-01T10:00:00",
                "checked": 40,
                "backed_as_written": 34,
                "corrected": 4,
                "removed": 2,
                "judged": 15,
                "judge_precision": 0.8,
                "judge": "gpt-6-luna",
            },
        ],
    )
    md = tmp_path / "RESULTS.md"
    sections = "".join(
        f"<!-- BEGIN generated:{n} -->\nold\n<!-- END generated:{n} -->\n"
        for n in ("releases", "compare", "quality", "runs", "production", "experiments")
    )
    md.write_text("# Results\n\nHand-written words.\n\n" + sections + "\nMore words.\n")
    svg = tmp_path / "chart.svg"
    readme = tmp_path / "README.md"
    readme.write_text(
        "# App\n<!-- BEGIN generated:benchmark -->\nold\n<!-- END generated:benchmark -->\n"
        "<!-- BEGIN generated:experiments -->\nold\n<!-- END generated:experiments -->\nEnd.\n"
    )
    history.render(md, svg, readme)
    text = md.read_text()
    shown = readme.read_text()
    assert "old" not in shown and shown.startswith("# App") and shown.endswith("End.\n")
    assert "| Release | Date | Cases | Judge |" in shown and "The fact-checker's blind spot" in shown
    assert text.startswith("# Results\n\nHand-written words.") and text.rstrip().endswith("More words.")
    assert "old" not in text and "| v0.1.95 | 1 |" in text
    assert "| 2026-12-01 | 1 | 40 | 85.0% | 4 | 2 | 80.0% (1 judged) | gpt-6-luna |" in text
    assert svg.read_text().startswith("<svg") and "Backed as written" in svg.read_text()
    with pytest.raises(ValueError, match="generated:runs"):
        replace_section("no markers here", "runs", "x")


def test_the_chart_draws_every_run() -> None:
    full = [
        summarize_run(run_record(f"2026-12-05T2{i}:00:00+00:00", [0.9] * 12, [0.8] * 12, release="v1"))
        for i in range(3)
    ]
    small = summarize_run(run_record("2026-12-04T04:00:00+00:00", [0.93] * 3, [0.95] * 3, release="v0"))
    svg = chart([small, *full])
    assert svg.count('fill="#1b64be" stroke="#ffffff"') == 3  # the full runs: solid, and joined by a line
    assert svg.count('fill="#ffffff" stroke="#1b64be"') == 1  # 3 cases: hollow, not comparable
    assert svg.count("<polyline") == 2


def test_an_export_merges_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(history, "RUNS", tmp_path / "runs.jsonl")
    monkeypatch.setattr(history, "PRODUCTION", tmp_path / "production.jsonl")
    data = history.export_zip(
        [summarize_run(run_record("2026-12-05T21:26:00+00:00", [0.93], [0.82]))],
        [{"version": 1, "slug": "acme", "at": "2026-12-01T10:00:00", "checked": 10}],
    )
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert sorted(z.namelist()) == ["production.jsonl", "runs.jsonl"]
    assert history.merge_zip(data) == (1, 1)
    assert history.merge_zip(data) == (0, 0)


def test_welchs_t_test_matches_a_worked_example() -> None:
    # The fact-checker change (v0.1.93 -> v0.1.95), backed as written per run: t = 11.0 on ~4 df
    test = welch([0.839, 0.846, 0.858], [0.933, 0.922, 0.940])
    assert test is not None
    diff, t, p = test
    assert round(diff, 3) == 0.084 and round(t, 1) == 11.0 and p < 0.001
    _, _, noise = welch([0.817, 0.811, 0.845], [0.811, 0.795, 0.811]) or (0, 0, 0)
    assert 0.15 < noise < 0.3  # the writer rule's precision dip: within run-to-run noise
    assert welch([0.9], [0.8, 0.85]) is None and welch([0.9, 0.9], [0.9, 0.9]) is None


def test_each_release_is_compared_with_the_one_before() -> None:
    def runs(release: str, backed: list[float]) -> list[dict[str, object]]:
        return [
            summarize_run(run_record(f"2026-12-05T{release[-1]}{i}:00:00+00:00", [b] * 12, [0.8] * 12, release=release))
            for i, b in enumerate(backed)
        ]

    table = compare_table(runs("v1", [0.84, 0.85, 0.86]) + runs("v2", [0.93, 0.92, 0.94]))
    assert "| v1 → v2 | **+8.0 pts** (p<0.001) |" in table


def test_a_new_judge_or_case_set_is_not_compared_as_an_effect() -> None:
    def runs(release: str, judge: str, cases: int, b: float, p: float) -> list[dict[str, Any]]:
        out = []
        for i, d in enumerate((-0.01, 0.0, 0.01)):
            r = summarize_run(
                run_record(
                    f"2026-12-0{len(release)}T2{i}:{cases}:00+00:00", [b + d] * cases, [p + d] * cases, release=release
                )
            )
            r["models"] = {"judge": judge}
            out.append(r)
        return out

    table = compare_table(
        [*runs("v1", "a", 12, 0.80, 0.80), *runs("v2", "b", 12, 0.90, 0.70), *runs("v3", "b", 20, 0.90, 0.70)]
    )
    v1_v2, v2_v3 = table.splitlines()[2:4]
    # backed as written is the pipeline's own measure: compared across a new judge; precision isn't
    assert "**+10.0 pts**" in v1_v2 and "new judge (b)" in v1_v2
    assert "not compared: cases 12 → 20" in v2_v3


def test_the_quality_section_shows_the_checker_as_a_classifier() -> None:
    record = run_record("2026-12-13T10:00:00+00:00", [0.9] * 12, [0.8] * 12, release="v0.1.136")
    record["metrics"] = {
        "recall": 0.2,
        "f1": 0.32,
        "by_section": {"SWOT": {"judged": 40, "precision": 0.7}, "Risk": {"judged": 10, "precision": 0.9}},
        "judge_problems": {"partly": 6, "overstated": 2},
        "checker": {
            "tp": 5,
            "fp": 2,
            "fn": 8,
            "tn": 85,
            "accuracy": 0.9,
            "precision": 0.714,
            "recall": 0.385,
            "f1": 0.5,
        },
    }
    run = summarize_run(record)
    assert run["f1"] == 0.32 and run["checker"]["fn"] == 8
    text = quality_section([run])
    assert "| SWOT | 40 | 80% | 70.0% |" in text
    assert "partly 6 (75%)" in text
    assert "| **Checker: passed** | 8 (missed) | 85 (right to pass) |" in text
    assert "Accuracy 90.0%, precision 71.4%, recall 38.5%, F1 50.0%." in text
    assert "no run has these figures yet" in quality_section([])


def test_recommendations_are_marked_unscored_and_a_new_measure_is_a_new_series() -> None:
    old = summarize_run(run_record("2026-12-23T05:00:00+00:00", [0.9] * 12, [0.78] * 12, release="v0.1.147"))
    record = run_record("2026-12-24T05:00:00+00:00", [0.9] * 12, [0.88] * 12, release="v0.1.147", measure=2)
    record["metrics"] = {"by_section": {"Recommendation": {"judged": 20, "precision": 0.05}}}
    new = summarize_run(record)
    assert new["measure"] == 2 and "measure" not in old
    labels = list(history.groups_of([old, new]))
    assert labels == [
        ("v0.1.147", "gpt-6-luna", 12),
        ("v0.1.147", "gpt-6-luna (no recommendations)", 12),
    ]
    assert "| Recommendation (not scored) | 20 |" in quality_section([new])


def test_the_experiments_and_the_benchmark_over_time() -> None:
    from evals.history import _measure, benchmark_table, experiments_table, load_experiments, release_summaries

    assert _measure({"metric": "Backed", "before": 0.848, "after": 0.932, "unit": "pct", "p": 0.0005}) == (
        "**Backed 84.8% → 93.2% (p<0.001)**"
    )
    assert _measure({"metric": "Precision", "before": 0.824, "after": 0.806, "unit": "pct", "p": 0.21}) == (
        "Precision 82.4% → 80.6% (p=0.21, noise)"
    )
    assert _measure({"metric": "Tokens", "before": 1.0, "after": 0.89, "unit": "ratio", "p": 0.02}) == (
        "**Tokens -11% (p=0.02)**"
    )
    assert _measure({"metric": "Cost", "after": 0.43, "unit": "usd"}) == "Cost $0.43"
    record = load_experiments()
    ids = [e["id"] for e in record["experiments"]]
    assert ids == sorted(ids) == list(range(1, len(ids) + 1))  # numbered in order, none missing
    for e in record["experiments"]:
        assert e["kind"] in history.KIND and e["decision"] and e["observed"] and e["change"]
    assert record["target"]["value"] == history.TARGET
    assert "| 4 | 5 Dec | v0.1.95 | Pipeline |" in experiments_table(record)

    runs = [
        summarize_run(run_record(f"2026-12-05T2{i}:00:00+00:00", [0.9] * 12, [0.8] * 12, release="v1"))
        for i in range(3)
    ]
    [g] = release_summaries(runs)
    assert g["release"] == "v1" and g["runs"] == 3 and g["precision"]["mean"] == 0.8 and g["date"] == "2026-12-05"
    assert "| v1 | 5 Dec | 12 |" in benchmark_table(runs) and "10.0 pts" in benchmark_table(runs)
