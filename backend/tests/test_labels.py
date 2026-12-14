"""Hand-labelling (evals/labels.py): the stratified export, scoring against a person, the gold set."""

from pathlib import Path
from typing import Any

import pytest

from evals import claims
from evals.labels import COLUMNS, export, freeze, read, score, stratified
from tests.test_evals import CASE


def final(case: str, section: str, supported: bool, problem: str | None = None, n: int = 0) -> dict[str, Any]:
    return {
        "run": "2026-12-13T10:00:00+00:00",
        "case": case,
        "kind": "final",
        "section": section,
        "claim": f"{section} claim {n}",
        "urls": ["https://nvidia.com/investors"],
        "sources": ["own_site"],
        "origin": "as_written",
        "stage1": True,
        "stage2": True,
        "judge": {"supported": supported, "problem": problem, "note": "why"},
    }


def test_the_sample_covers_every_stratum_then_follows_their_sizes() -> None:
    rows = [final("nvidia", "SWOT", True, n=i) for i in range(200)]
    rows += [final("nvidia", "Risk", False, "overstated", n=i) for i in range(3)]
    rows += [final("nvidia", "Product", False, "different_figure", n=i) for i in range(20)]
    sample = stratified(rows, 50)
    strata = {(r["section"], r["judge"]["supported"]) for r in sample}
    assert strata == {("SWOT", True), ("Risk", False), ("Product", False)}  # the rare ones are in
    assert sum(r["section"] == "Risk" for r in sample) == 3
    assert 40 <= sum(r["section"] == "SWOT" for r in sample) <= 46  # the rest in proportion
    assert stratified(rows, 50) == sample  # seeded: the same sample each time


def test_export_score_and_freeze(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import evals.labels

    rows = [final("nvidia", "SWOT", i % 4 != 0, None if i % 4 else "partly", n=i) for i in range(12)]
    rows.append({**final("nvidia", "Risk", False), "kind": "draft", "final_backed": False, "outcome": "removed"})
    at = rows[0]["run"]
    monkeypatch.setattr(claims, "CLAIMS", tmp_path)
    claims.save(at, rows, tmp_path)
    monkeypatch.setattr(evals.labels, "for_runs", lambda ats: claims.for_runs(ats, tmp_path))
    monkeypatch.setattr(evals.labels, "load", lambda directory=None: [CASE])
    out = export([at], size=8, drafts=1, second=None, cases_dir=None)
    assert len(out) == 9 and set(out[0]) == set(COLUMNS)
    assert all(r["passages"].startswith("[S1] https://nvidia.com/investors\nNVIDIA market share") for r in out)
    draft = next(r for r in out if r["kind"] == "draft")
    assert draft["final_checker"] == "unsupported" and draft["origin"] == "removed"

    # a person agrees with the judge on every final claim, and says the removed one was fine
    for r in out:
        r["human_label"] = r["judge_verdict"] if r["kind"] == "final" else "supported"
    out[0]["human_label"] = "ambiguous"
    report = score(out)
    assert "9 labelled (1 ambiguous, left out)" in report
    assert "| The evals' judge vs a person | 8 | 87.5% |" in report  # the removed draft: judge no, person yes
    assert "| The fact-check (final verdict) vs a person | 8 |" in report  # its false alarm counts
    with pytest.raises(SystemExit, match="Labels must be one of"):
        score([{**out[1], "human_label": "maybe"}])

    gold = freeze(out, tmp_path / "gold")
    assert len(read(gold)) == 9
    with pytest.raises(SystemExit, match="never rewritten"):
        freeze(out, tmp_path / "gold")
