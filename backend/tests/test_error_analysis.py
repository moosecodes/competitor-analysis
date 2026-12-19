"""The error analysis (evals/errors.py), from recorded claims; the judge is faked."""

from types import SimpleNamespace
from typing import Any

from evals.errors import kind_of, report, supported_elsewhere
from evals.run import JudgeVerdict, JudgeVerdicts
from tests.test_evals import CASE


def claim(run: str, section: str, ok: bool, problem: str | None = None, **extra: Any) -> dict[str, Any]:
    return {
        "run": run,
        "case": "nvidia",
        "kind": "final",
        "section": section,
        "claim": f"{section} {problem}",
        "urls": ["https://nvidia.com/investors"],
        "sources": ["third_party"],
        "origin": "as_written",
        "stage1": True,
        "stage2": True,
        "judge": {"supported": ok, "problem": problem, "note": "n"},
        **extra,
    }


def rows() -> list[dict[str, Any]]:
    out = []
    for run in ("r1", "r2"):
        out += [claim(run, "SWOT", True) for _ in range(6)]
        out += [claim(run, "SWOT", False, "not_a_fact"), claim(run, "SWOT", False, "overstated")]
        out += [claim(run, "Risk", False, "not_in_passages", sources=["own_site"])]
        out += [
            claim(run, "Product", True, sources=["lookup:filings"]),
            claim(run, "Key finding", False, "partly", origin="corrected"),
        ]
        out.append({"run": run, "case": "nvidia", "kind": "case", "claims": 11 if run == "r1" else 13})
        out.append({**claim(run, "SWOT", False, "overstated"), "kind": "draft", "final_backed": True})  # a miss
        out.append({**claim(run, "SWOT", False, "overstated"), "kind": "draft", "final_backed": False})  # caught
        out.append({**claim(run, "SWOT", True), "kind": "draft", "final_backed": False})  # a false alarm
    return out


def test_the_report_shows_where_precision_is_lost() -> None:
    text, csv_rows = report(rows())
    assert "2 runs, 1 cases, 22 final claims judged; precision (pooled over claims) 63.6%; 8 rejected" in text
    assert "| SWOT | 16 | 75.0% | 0 | 0 | 2 | 2 | 0 |" in text  # reason by section: overstated 2, not_a_fact 2
    assert "| corrected | 2 | 0.0% | 2 |" in text and "| own_site | 2 | 0.0% | 2 |" in text
    assert "| lookup:filings | 2 | 100.0% | 0 |" in text
    assert "| not supported: overstated | 4 | 2 | 2 | 50.0% |" in text and "| supported | 2 | 2 | 0 |  |" in text
    assert "Final claims a report: mean 12.0, SD 1.4" in text
    assert len(csv_rows) == 8 and {r["reason"] for r in csv_rows} >= {"not_in_passages", "partly"}
    assert kind_of(["own_site", "third_party"]) == "mixed" and kind_of(["lookup:jobs"]) == "lookup"


async def test_supported_elsewhere_asks_the_judge_with_other_pages() -> None:
    seen: list[str] = []

    async def ask(user: str) -> JudgeVerdicts:
        seen.append(user)
        return JudgeVerdicts(verdicts=[JudgeVerdict(claim=1, supported=True, note="")])

    rejected = [claim("r1", "Risk", False, "not_in_passages", urls=["https://nvidia.com/investors"])]
    rejected[0]["claim"] = "AMD pricing undercuts NVIDIA"
    found = await supported_elsewhere(SimpleNamespace(ask=ask), rejected, {"nvidia": CASE})
    assert found == {0: True}
    assert "AMD pricing for the MI300" in seen[0]  # the page that shares its words, not the one it cites
    assert "NVIDIA market share in GPUs" not in seen[0]
