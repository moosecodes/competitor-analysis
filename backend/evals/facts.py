"""The figures the docs quote, from one place: computed from the repo, kept in docs/facts.json,
and written into the docs wherever a figure is marked, so no number is typed by hand.

    uv run python -m evals.facts write [--no-tests]   compute, save docs/facts.json, rewrite the docs
    uv run python -m evals.facts check [--backend-tests]
                                                      fail if a doc, facts.json and the repo disagree

A figure in a doc is marked inline, `<!-- f:baseline.precision -->78.9%<!-- /f -->` (GitHub shows
only the figure). `write` replaces each marked value with the current one; `check` fails when a
doc's value isn't the one facts.json holds, when a doc names a figure facts.json doesn't have, or
when a figure computed from the repo's data now differs from facts.json (run `write`, or `make
results`, and commit). CI runs `check`; its backend job also counts the backend tests
(`--backend-tests`), and its frontend job compares Vitest's count with `frontend_tests`.

Where each figure comes from:

  eval_cases               the cases in evals/cases/
  baseline.*               evals/baseline.json: the accepted baseline's means over its cases
  judge                    the judge of the latest eval run in evals/history/runs.jsonl
  precision.lowest/highest judged precision's range over every release's mean and the baseline,
                           counting every section (measure 1), as every release so far was measured
  sections.<section>.*     precision by report section, and its share of every unsupported claim,
                           over the latest series' runs in evals/history/runs.jsonl
  checker.recall           the fact-check's recall against the judge over those runs
  production.*             evals/history/production.jsonl: every report the live site recorded
  exp<N>.<metric>[.p]      a measured effect in evals/history/experiments.json, and its p-value
  experiments              how many experiments are recorded
  backend_tests            pytest's collection (`write` runs it; `check --backend-tests` re-counts)
  frontend_tests           Vitest's passing tests (`write` runs the suite)
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from evals.cases import load as load_cases
from evals.history import (
    EXPERIMENTS,
    NONE,
    PRODUCTION,
    REPO,
    RUNS,
    _comparable,
    _judge,
    _measure_parts,
    groups_of,
    load,
    load_experiments,
    release_summaries,
)

BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"
FACTS = REPO / "docs" / "facts.json"
BASELINE = BACKEND / "evals" / "baseline.json"
DOCS = [REPO / "README.md", *(REPO / "docs" / name for name in ("RESULTS.md", "CASE_STUDY.md", "PRODUCT.md"))]
TARGET = 0.90
TESTS = ("backend_tests", "frontend_tests")

MARK = re.compile(r"<!-- f:([\w.]+) -->(.*?)<!-- /f -->", re.S)


def _pct(v: float) -> str:
    return f"{v * 100:.1f}%"


def _slug(metric: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", metric.lower()).strip("_")


def _date(at: str) -> datetime:
    return datetime.fromisoformat(at.replace("Z", "+00:00"))


def data_facts(
    runs_path: Path = RUNS,
    production_path: Path = PRODUCTION,
    experiments_path: Path = EXPERIMENTS,
    baseline_path: Path = BASELINE,
    cases_dir: Path | None = None,
) -> dict[str, str]:
    """Every figure that comes from the repo's data, formatted as the docs show it."""
    facts: dict[str, str] = {}
    facts["eval_cases"] = str(len(load_cases(cases_dir) if cases_dir else load_cases()))

    baseline = json.loads(baseline_path.read_text())
    for key in ("precision", "backed_as_written", "recall"):
        facts[f"baseline.{key}"] = _pct(baseline[key])
    facts["baseline.to_target"] = f"{(TARGET - baseline['precision']) * 100:.1f} points"

    runs = [r for r in load(runs_path) if r.get("release")]
    if runs:
        facts["judge"] = _judge(runs[-1])
    # Judged precision's range over every release's mean and the accepted baseline: how far any
    # change has moved it so far.
    means = [s["precision"]["mean"] for s in release_summaries(runs) if s["precision"]["mean"] is not None]
    # The range is in the first measure's terms (every section counted), as every release so far
    # was measured; the baseline's own figure for that measure, if it has been re-scored since.
    means.append(baseline.get("precision_with_recommendations", baseline["precision"]))
    facts["precision.lowest"], facts["precision.highest"] = _pct(min(means)), _pct(max(means))
    if "precision_with_recommendations" in baseline:
        facts["baseline.precision_with_recommendations"] = _pct(baseline["precision_with_recommendations"])
    facts.update(section_facts(runs))

    rows = load(production_path)
    if rows:
        checked = sum(r.get("checked") or 0 for r in rows)
        facts["production.reports"] = str(len(rows))
        facts["production.claims"] = f"{checked:,}"
        days = sorted(_date(r["at"]) for r in rows)
        facts["production.from"] = days[0].strftime("%-d %b")
        facts["production.to"] = days[-1].strftime("%-d %b %Y")
        for key in ("backed_as_written", "corrected", "removed"):
            facts[f"production.{key}"] = _pct(sum(r.get(key) or 0 for r in rows) / checked) if checked else NONE
        seconds = [r["seconds"] for r in rows if r.get("seconds")]
        if seconds:
            facts["production.seconds"] = f"{sum(seconds) / len(seconds):.0f}"

    record = load_experiments(experiments_path)
    facts["experiments"] = str(len(record.get("experiments", [])))
    for e in record.get("experiments", []):
        for m in e.get("measures", []):
            value, sig = _measure_parts(m)
            key = f"exp{e['id']}.{_slug(m['metric'])}"
            facts[key] = value
            if sig:
                facts[f"{key}.p"] = sig
    return facts


def section_facts(runs: list[dict[str, Any]]) -> dict[str, str]:
    """Precision by report section and the fact-check's recall against the judge, pooled over the
    latest series that measured them (as RESULTS.md's error analysis shows them)."""
    measured = [r for r in runs if _comparable(r) and r.get("by_section")]
    if not measured:
        return {}
    rs = list(groups_of(measured).values())[-1]
    sections: dict[str, list[float]] = {}
    for r in rs:
        for where, x in r["by_section"].items():
            tally = sections.setdefault(where, [0, 0.0])
            tally[0] += x["judged"]
            tally[1] += x["judged"] * x["precision"]
    lost = sum(n - k for n, k in sections.values())
    out: dict[str, str] = {}
    for where, (n, k) in sections.items():
        key = f"sections.{_slug(where)}"
        out[f"{key}.precision"] = _pct(k / n)
        if lost:
            out[f"{key}.share_of_unsupported"] = f"{(n - k) / lost * 100:.0f}%"
    caught = sum((r.get("checker") or {}).get("tp", 0) for r in rs)
    missed = sum((r.get("checker") or {}).get("fn", 0) for r in rs)
    if caught + missed:
        out["checker.recall"] = _pct(caught / (caught + missed))
    return out


def backend_test_count() -> int:
    out = subprocess.run(
        ["uv", "run", "pytest", "--collect-only", "-q"], cwd=BACKEND, capture_output=True, text=True, check=True
    ).stdout
    found = re.search(r"(\d+) tests? collected", out)
    if not found:
        raise RuntimeError(f"pytest didn't report a count: {out[-300:]}")
    return int(found.group(1))


def frontend_test_count() -> int:
    """Vitest's passing tests (a skipped test isn't counted as one that runs)."""
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "vitest.json"
        subprocess.run(
            ["npx", "vitest", "run", "--reporter=json", f"--outputFile={report}"],
            cwd=FRONTEND,
            capture_output=True,
            check=True,
        )
        return int(json.loads(report.read_text())["numPassedTests"])


def render(text: str, facts: dict[str, str]) -> str:
    """A doc with each marked figure set to its value in `facts`."""

    def sub(m: re.Match[str]) -> str:
        key = m.group(1)
        if key not in facts:
            raise KeyError(key)
        return f"<!-- f:{key} -->{facts[key]}<!-- /f -->"

    return MARK.sub(sub, text)


def problems(facts: dict[str, str], docs: list[Path], computed: dict[str, str]) -> list[str]:
    """Every way the docs, facts.json and the repo's data disagree."""
    out = [
        f"{key}: facts.json has {facts.get(key)!r}, the repo's data gives {value!r}"
        for key, value in computed.items()
        if facts.get(key) != value
    ]
    for doc in docs:
        if not doc.exists():
            continue
        text = doc.read_text()
        name = doc.relative_to(REPO)
        for m in MARK.finditer(text):
            key, shown = m.group(1), m.group(2)
            if key not in facts:
                out.append(f"{name}: names {key}, which facts.json doesn't have")
            elif shown != facts[key]:
                out.append(f"{name}: {key} reads {shown!r}, facts.json has {facts[key]!r}")
    return out


def read(path: Path = FACTS) -> dict[str, str]:
    return json.loads(path.read_text()) if path.exists() else {}


def write(path: Path = FACTS, docs: list[Path] = DOCS, count_tests: bool = True) -> dict[str, str]:
    facts = {**{k: v for k, v in read(path).items() if k in TESTS}, **data_facts()}
    if count_tests:
        facts["backend_tests"] = str(backend_test_count())
        facts["frontend_tests"] = str(frontend_test_count())
    path.write_text(json.dumps(dict(sorted(facts.items())), indent=2, ensure_ascii=False) + "\n")
    for doc in docs:
        if doc.exists():
            doc.write_text(render(doc.read_text(), facts))
    return facts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write")
    w.add_argument("--no-tests", action="store_true", help="keep the saved test counts")
    c = sub.add_parser("check")
    c.add_argument("--backend-tests", action="store_true", help="also re-count the backend tests")
    args = parser.parse_args()
    if args.command == "write":
        facts = write(count_tests=not args.no_tests)
        print(f"Wrote {len(facts)} figures to {FACTS.relative_to(REPO)} and the docs that quote them")
        return
    facts = read()
    found = problems(facts, DOCS, data_facts())
    if args.backend_tests and facts.get("backend_tests") != str(n := backend_test_count()):
        found.append(f"backend_tests: facts.json has {facts.get('backend_tests')}, pytest collects {n}")
    if found:
        print("The docs' figures are out of date (run `make results` and commit):", *found, sep="\n  ")
        sys.exit(1)
    print(f"The docs' {len(facts)} figures match the repo")


if __name__ == "__main__":
    main()
