"""The docs' figures (evals/facts.py): computed from the repo's data, written where a doc marks
them, and checked so a doc can't fall out of date unnoticed."""

import json
from pathlib import Path

import pytest

from evals import facts as f


def write_jsonl(path: Path, rows: list[dict[str, object]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


@pytest.fixture
def data(tmp_path: Path) -> dict[str, Path]:
    runs = write_jsonl(
        tmp_path / "runs.jsonl",
        [
            {"at": "2026-12-05T20:00:00+00:00", "release": "v1", "cases": 12, "models": {"judge": "old-judge"}},
            {"at": "2026-12-12T20:00:00+00:00", "release": "v2", "cases": 17, "models": {"judge": "new-judge"}},
            {"at": "2026-12-13T20:00:00+00:00", "release": None, "cases": 17, "models": {"judge": "dev"}},
        ],
    )
    production = write_jsonl(
        tmp_path / "production.jsonl",
        [
            {
                "at": "2026-12-01T10:00:00+00:00",
                "seconds": 90.0,
                "checked": 60,
                "backed_as_written": 54,
                "corrected": 4,
            },
            {"at": "2026-12-03T10:00:00+00:00", "seconds": 110.0, "checked": 40, "backed_as_written": 36, "removed": 2},
        ],
    )
    experiments = tmp_path / "experiments.json"
    experiments.write_text(
        json.dumps(
            {
                "experiments": [
                    {
                        "id": 4,
                        "measures": [
                            {
                                "metric": "Backed as written",
                                "before": 0.848,
                                "after": 0.932,
                                "unit": "pct",
                                "p": 0.0005,
                            },
                            {"metric": "Removed a run", "before": 33.0, "after": 5.7, "unit": "count", "p": 0.21},
                            {"metric": "Cost a report", "after": 0.43, "unit": "usd"},
                        ],
                    }
                ]
            }
        )
    )
    baseline = tmp_path / "baseline.json"
    baseline.write_text(json.dumps({"precision": 0.789, "backed_as_written": 0.885, "recall": 0.157}))
    cases = tmp_path / "cases"
    cases.mkdir()
    return {"runs": runs, "production": production, "experiments": experiments, "baseline": baseline, "cases": cases}


def computed(data: dict[str, Path]) -> dict[str, str]:
    return f.data_facts(
        runs_path=data["runs"],
        production_path=data["production"],
        experiments_path=data["experiments"],
        baseline_path=data["baseline"],
        cases_dir=data["cases"],
    )


def test_figures_come_from_the_data(data: dict[str, Path]) -> None:
    facts = computed(data)
    assert facts["baseline.precision"] == "78.9%"
    assert facts["baseline.to_target"] == "11.1 points"
    assert facts["judge"] == "new-judge"  # the latest run with a release, not a development run
    assert facts["production.reports"] == "2"
    assert facts["production.claims"] == "100"
    assert facts["production.backed_as_written"] == "90.0%"
    assert (facts["production.from"], facts["production.to"]) == ("1 Dec", "3 Dec 2026")
    assert facts["production.seconds"] == "100"
    assert facts["exp4.backed_as_written"] == "84.8% → 93.2%"
    assert facts["exp4.backed_as_written.p"] == "p<0.001"
    assert facts["exp4.removed_a_run.p"] == "p=0.21, noise"
    assert facts["exp4.cost_a_report"] == "$0.43"
    assert "exp4.cost_a_report.p" not in facts  # no p-value recorded, none shown
    assert facts["experiments"] == "1"


def test_render_sets_each_marked_figure() -> None:
    text = "Precision <!-- f:p -->old<!-- /f --> on <!-- f:n -->12<!-- /f --> cases."
    assert f.render(text, {"p": "78.9%", "n": "17"}) == (
        "Precision <!-- f:p -->78.9%<!-- /f --> on <!-- f:n -->17<!-- /f --> cases."
    )
    with pytest.raises(KeyError):
        f.render("<!-- f:missing -->1<!-- /f -->", {})


def test_problems_finds_every_kind_of_drift(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(f, "REPO", tmp_path)
    doc = tmp_path / "README.md"
    doc.write_text("<!-- f:a -->1<!-- /f --> <!-- f:b -->2<!-- /f --> <!-- f:gone -->3<!-- /f -->")
    found = f.problems({"a": "1", "b": "20"}, [doc], computed={"a": "1", "b": "21"})
    assert found == [
        "b: facts.json has '20', the repo's data gives '21'",
        "README.md: b reads '2', facts.json has '20'",
        "README.md: names gone, which facts.json doesn't have",
    ]
    doc.write_text("<!-- f:a -->1<!-- /f -->")
    assert f.problems({"a": "1"}, [doc], computed={"a": "1"}) == []


def test_write_keeps_saved_test_counts_without_counting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    saved = tmp_path / "facts.json"
    saved.write_text(json.dumps({"backend_tests": "664", "frontend_tests": "236", "stale": "x"}))
    monkeypatch.setattr(f, "data_facts", lambda: {"eval_cases": "17"})
    doc = tmp_path / "doc.md"
    doc.write_text("<!-- f:backend_tests -->1<!-- /f --> tests, <!-- f:eval_cases -->1<!-- /f --> cases")
    out = f.write(path=saved, docs=[doc], count_tests=False)
    assert out == {"backend_tests": "664", "frontend_tests": "236", "eval_cases": "17"}  # "stale" dropped
    assert doc.read_text() == "<!-- f:backend_tests -->664<!-- /f --> tests, <!-- f:eval_cases -->17<!-- /f --> cases"


def test_the_repo_docs_match_their_figures() -> None:
    """The real docs, facts.json and the repo's data agree: the same check CI runs."""
    assert f.problems(f.read(), f.DOCS, f.data_facts()) == []


def test_precision_by_section_and_the_checker_recall_come_from_the_latest_series() -> None:
    def run(at: str, precision: float) -> dict[str, object]:
        return {
            "at": at,
            "release": "v1",
            "cases": 17,
            "by_section": {
                "Recommendation": {"judged": 10, "precision": precision},
                "Product": {"judged": 30, "precision": 0.5},
            },
            "checker": {"tp": 3, "fn": 9},
        }

    out = f.section_facts([run("2026-12-23T00:00:00+00:00", 0.0), run("2026-12-23T01:00:00+00:00", 0.2)])
    # pooled over both runs: recommendations 2 of 20 supported, products 30 of 60
    assert out["sections.recommendation.precision"] == "10.0%"
    assert out["sections.product.precision"] == "50.0%"
    assert out["sections.recommendation.share_of_unsupported"] == "38%"  # 18 of 48
    assert out["checker.recall"] == "25.0%"
    assert f.section_facts([]) == {}
