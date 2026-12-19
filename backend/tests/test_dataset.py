"""Claim-verification examples (evals/dataset.py): which claims become examples, how their label
is decided, and that a company never lands in two splits."""

import json
from pathlib import Path
from typing import Any

import pytest

from evals import dataset as d
from evals.cases import Case
from evals.claims import save
from evals.run import case_hash

PAGES = [
    {"title": "A", "url": "https://a.example/1", "text": "Acme had revenue of $10m in 2025. " * 10},
    {"title": "B", "url": "https://b.example/2", "text": "Acme employs 120 people."},
]


def case(name: str) -> Case:
    return Case(name=name, company=name.title(), website=None, sector="Tools", pages=PAGES)


def judge(supported: bool, problem: str | None = None) -> dict[str, Any]:
    return {"supported": supported, "problem": problem, "note": "" if supported else "says more"}


def draft(name: str, claim: str, supported: bool | None, **extra: Any) -> dict[str, Any]:
    return {
        "case": name,
        "kind": "draft",
        "section": "Key finding",
        "claim": claim,
        "urls": ["https://a.example/1"],
        "sources": ["third_party"],
        "empty_passages": 0,
        "judge": None if supported is None else judge(supported, None if supported else "partly"),
        "stage1": True,
        "stage2": True,
        "final_backed": True,
        "outcome": "as_written",
        **extra,
    }


def test_examples_from_drafts_and_corrections_only() -> None:
    rows = [
        {"case": "acme", "kind": "case", "case_hash": case_hash(case("acme"))},
        draft("acme", "Acme had $10m revenue.", True, run="r1"),
        {**draft("acme", "Acme had $10m revenue.", True, run="r1"), "kind": "final", "origin": "as_written"},
        {
            **draft("acme", "Acme had $10m revenue in 2025.", True, run="r1"),
            "kind": "final",
            "origin": "corrected",
            "recheck": True,
        },
        draft("acme", "No ruling.", None, run="r1"),
        draft("acme", "Missing page.", False, run="r1", empty_passages=1),
    ]
    examples, left_out = d.build(rows, {"acme": case("acme")})
    assert sorted(e["claim"] for e in examples) == ["Acme had $10m revenue in 2025.", "Acme had $10m revenue."]
    assert left_out == {"no_ruling": 1, "missing_page": 1}
    correction = next(e for e in examples if e["kind"] == "final")
    # a correction's baseline verdict is its recheck: the first checker saw the old text
    assert (correction["checker_first"], correction["checker_final"]) == (None, True)
    assert correction["passages"][0]["text"].startswith("Acme had revenue")


def test_the_same_claim_across_runs_is_one_example_labelled_by_majority() -> None:
    claim = "Acme is the leader."
    rows = [
        draft("acme", claim, False, run="r1"),
        draft("acme", claim, False, run="r2"),
        draft("acme", claim, True, run="r3"),
        draft("acme", "A tie.", False, run="r1"),
        draft("acme", "A tie.", True, run="r2"),
    ]
    examples, left_out = d.build(rows, {"acme": case("acme")})
    assert len(examples) == 1
    e = examples[0]
    assert (e["label"], e["reason"], e["votes"]) == ("unsupported", "partly", {"rulings": 3, "unsupported": 2})
    assert e["runs"] == ["r1", "r2", "r3"]
    assert left_out == {"judge_tie": 1}


def test_a_changed_case_is_refused() -> None:
    rows = [{"case": "acme", "kind": "case", "case_hash": "not-the-hash"}, draft("acme", "x", True, run="r1")]
    with pytest.raises(SystemExit, match="changed since the run"):
        d.build(rows, {"acme": case("acme")})


def synthetic(n_cases: int, per_case: int) -> list[dict[str, Any]]:
    return [
        {"case": f"c{c:02d}", "label": "unsupported" if (c + i) % 5 == 0 else "supported"}
        for c in range(n_cases)
        for i in range(per_case + c)  # cases of different sizes
    ]


def test_splits_keep_each_company_in_one_split() -> None:
    examples = synthetic(17, 20)
    split = d.assign_splits(examples, test_share=0.2, folds=5)
    assert set(split) == {e["case"] for e in examples}
    assert sum(s == "test" for s in split.values()) == round(0.2 * 17)
    assert {s for s in split.values() if s != "test"} == {f"fold{i}" for i in range(5)}
    # deterministic: the same examples give the same splits
    assert d.assign_splits(examples, test_share=0.2, folds=5) == split
    # test's share of examples is near the target
    test_n = sum(1 for e in examples if split[e["case"]] == "test")
    assert abs(test_n / len(examples) - 0.2) < 0.05


def test_too_few_cases_for_the_folds() -> None:
    with pytest.raises(SystemExit, match="too few"):
        d.assign_splits(synthetic(5, 10), test_share=0.2, folds=5)


def test_runs_must_be_in_the_history_and_share_a_judge(tmp_path: Path) -> None:
    runs = tmp_path / "runs.jsonl"
    runs.write_text(
        json.dumps({"at": "r1", "release": "v1", "models": {"judge": "j1"}})
        + "\n"
        + json.dumps({"at": "r2", "release": "v1", "models": {"judge": "j2"}})
        + "\n"
    )
    with pytest.raises(SystemExit, match=r"Not in runs\.jsonl"):
        d.run_records(["r1", "local"], runs)
    with pytest.raises(SystemExit, match="different models"):
        d.run_records(["r1", "r2"], runs)
    assert [r["at"] for r in d.run_records(["r1"], runs)] == ["r1"]


def test_export_writes_examples_and_stats(tmp_path: Path) -> None:
    cases_dir = tmp_path / "cases"
    cases_dir.mkdir()
    names = [f"co{i:02d}" for i in range(7)]
    for name in names:
        (cases_dir / f"{name}.json").write_text(case(name).model_dump_json())
    rows = [draft(n, f"{n} claim {i}", i % 3 != 0) for n in names for i in range(6)]
    claims_dir = tmp_path / "claims"
    save("2026-12-20T10:00:00+00:00", rows, claims_dir)
    runs = tmp_path / "runs.jsonl"
    runs.write_text(json.dumps({"at": "2026-12-20T10:00:00+00:00", "release": "v9", "models": {"judge": "j"}}) + "\n")
    out = tmp_path / "out"
    s = d.export(
        ["2026-12-20T10:00:00+00:00"], out, cases_dir, test_share=0.3, folds=2, claims_dir=claims_dir, runs_path=runs
    )
    examples = d.read(out / "examples.jsonl.gz")
    assert len(examples) == s["all"]["examples"] == 42
    assert s["all"]["unsupported"] == 14 and s["judge"] == "j"
    assert {e["split"] for e in examples} == {"test", "fold0", "fold1"}
    for name in names:  # one split a company
        assert len({e["split"] for e in examples if e["case"] == name}) == 1
    assert json.loads((out / "stats.json").read_text()) == s
    assert "42 examples from 7 cases" in d.report(s)
