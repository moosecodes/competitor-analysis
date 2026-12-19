"""Hand-labelling (evals/labels.py): the stratified export, scoring against a person, the gold set."""

from pathlib import Path
from typing import Any

import pytest

from evals import claims
from evals.agreement import cohen_kappa, kappa_interval
from evals.labels import COLUMNS, export, freeze, label, read, score, stratified, write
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


def to_label(tmp_path: Path, n: int = 4) -> Path:
    rows = [
        {
            **dict.fromkeys(COLUMNS, ""),
            "claim_id": f"c{i}",
            "case": "nvidia",
            "kind": "final",
            "section": "SWOT",
            "claim": f"NVIDIA claim {i}",
            "passages": "[S1] https://nvidia.com/investors\nNVIDIA market share is 80%.",
            "judge_verdict": "unsupported",
            "judge_reason": "partly",
            "stage1": "supported",
        }
        for i in range(n)
    ]
    path = tmp_path / "labels.csv"
    write(path, rows)
    return path


def test_label_saves_each_answer_and_hides_the_verdicts(tmp_path: Path) -> None:
    path = to_label(tmp_path)
    answers = iter(["s", "", "x", "p", "only half", "q"])
    shown: list[str] = []
    assert label(path, ask=lambda _: next(answers), show=shown.append) == 2
    rows = read(path)
    assert [(r["human_label"], r["human_note"]) for r in rows[:3]] == [
        ("supported", ""),
        ("partly", "only half"),
        ("", ""),
    ]
    cards = [s for s in shown if s.lstrip().startswith("─")]
    assert "NVIDIA claim 0" in cards[0] and "NVIDIA market share is 80%." in cards[0]
    assert not any("unsupported" in c or "partly" in c for c in cards)  # no verdicts shown
    assert "One of s, p, u, a, b or q." in shown

    # resumed: starts at the first unlabelled claim; b takes back the last label of this session
    answers = iter(["u", "", "b", "a", "can't tell", "q"])
    shown.clear()
    assert label(path, ask=lambda _: next(answers), show=shown.append) == 1
    rows = read(path)
    assert [r["human_label"] for r in rows] == ["supported", "partly", "ambiguous", ""]
    assert "NVIDIA claim 2" in shown[0]


def test_partly_counts_as_not_supported_and_kappa_has_an_interval(tmp_path: Path) -> None:
    rows = read(to_label(tmp_path, n=40))
    for i, r in enumerate(rows):
        r["judge_verdict"] = "supported" if i % 2 else "unsupported"
        r["human_label"] = ("supported" if i % 2 else "partly") if i < 36 else "supported"
    report = score(rows)
    assert "The person's labels: supported 22, partly 18, unsupported 0, ambiguous 0." in report
    # the judge's "unsupported" and the person's "partly" agree; of the last 4, the odd 2 agree too: 38 of 40
    assert "| The evals' judge vs a person | 40 | 95.0% |" in report
    assert "Kappa, 95% interval (2,000 bootstrap resamples of the claims):" in report
    assert "- The evals' judge: 0." in report


def test_kappa_interval() -> None:
    a = [True, False] * 30
    assert kappa_interval(a, a) == (1.0, 1.0)
    b = [x if i % 6 else not x for i, x in enumerate(a)]
    low, high = kappa_interval(a, b) or (0.0, 0.0)
    assert 0.3 < low < cohen_kappa(a, b) < high <= 1.0  # type: ignore[operator]
    assert kappa_interval(a, b) == (low, high)  # seeded
    assert kappa_interval([True], [True]) is None
