"""The judges (evals/judges.py), agreement (evals/agreement.py) and re-judging saved outputs
(evals/rejudge.py), with fake models: no API is called."""

from types import SimpleNamespace
from typing import Any

import pytest

from evals.agreement import cohen_kappa, compare
from evals.judges import ClaudeJudge, rule
from evals.rejudge import final_claims, noise_report, pages_of, second_report
from evals.run import JUDGE_SYSTEM, JudgeVerdict, JudgeVerdicts, Ruling, case_hash
from tests.test_evals import CASE


class FakeMessages:
    """Anthropic's messages.parse, answering from a rule; records what it was asked."""

    def __init__(self, supported: Any, refuse: bool = False) -> None:
        self.supported, self.refuse, self.calls = supported, refuse, []  # type: ignore[var-annotated]

    async def parse(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        user = kwargs["messages"][0]["content"]
        n = user.count("[C")
        parsed = JudgeVerdicts(
            verdicts=[JudgeVerdict(claim=i, supported=self.supported(i), note="") for i in range(1, n + 1)]
        )
        return SimpleNamespace(
            stop_reason="refusal" if self.refuse else "end_turn",
            parsed_output=None if self.refuse else parsed,
            usage=SimpleNamespace(input_tokens=100, output_tokens=10),
        )


PAGES = {"https://a.com": "A sells chips.", "https://b.com": "B makes phones."}


async def test_the_claude_judge_uses_the_same_rubric_batches_and_verdicts() -> None:
    messages = FakeMessages(lambda i: i % 2 == 1)
    judge = ClaudeJudge(client=SimpleNamespace(messages=messages))
    claims = [(f"claim {i}", ["https://a.com"]) for i in range(20)]  # two batches of up to 15
    rulings = await rule(judge, claims, PAGES)
    assert [r.supported for r in rulings if r] == [i % 2 == 0 for i in range(15)] + [i % 2 == 0 for i in range(5)]
    first = messages.calls[0]
    assert first["model"] == "claude-opus-5-5" and first["system"] == JUDGE_SYSTEM
    assert first["output_format"] is JudgeVerdicts and first["output_config"] == {"effort": "high"}
    assert "[S1] A sells chips." in first["messages"][0]["content"]
    assert judge.usage == {"input_tokens": 200, "output_tokens": 20}


async def test_a_refused_batch_gives_no_verdicts_and_is_counted() -> None:
    judge = ClaudeJudge(client=SimpleNamespace(messages=FakeMessages(lambda i: True, refuse=True)))
    assert await rule(judge, [("c", ["https://a.com"])], PAGES) == [None]
    assert judge.refusals == 1


def test_kappa_corrects_agreement_for_chance() -> None:
    always = [True] * 9 + [False]
    assert cohen_kappa(always, always) == 1
    assert cohen_kappa([True] * 10, always) == 0  # 90% agreement, nothing known
    assert cohen_kappa([True] * 4, [True] * 4) is None
    c = compare([True, False, False, True], [True, False, True, False])  # rater vs reference
    assert (c["tp"], c["fp"], c["fn"], c["tn"]) == (1, 1, 1, 1) and c["agreement"] == 0.5 and c["kappa"] == 0
    with pytest.raises(ValueError):
        cohen_kappa([True], [])


def rows(run: str = "r1") -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = [
        {"run": run, "case": "nvidia", "kind": "case", "case_hash": case_hash(CASE)},
    ]
    for i in range(4):
        out.append(
            {
                "run": run,
                "case": "nvidia",
                "kind": "final",
                "claim": f"c{i}",
                "urls": ["https://nvidia.com/investors"],
                "judge": {"supported": i != 0, "problem": None, "note": ""},
            }
        )
    return out


def test_saved_claims_are_re_judged_only_on_the_pages_they_were_judged_on() -> None:
    by_case = final_claims(rows(), {"nvidia": CASE})
    assert [r["claim"] for r in by_case["nvidia"]] == ["c0", "c1", "c2", "c3"]
    assert pages_of(CASE)["https://nvidia.com/investors"].startswith("NVIDIA market share")
    changed = CASE.model_copy(update={"sector": "Other"})
    with pytest.raises(SystemExit, match="has changed since the run"):
        final_claims(rows(), {"nvidia": changed})
    with pytest.raises(SystemExit, match="No case"):
        final_claims(rows(), {})


def test_the_judges_noise_and_a_second_judges_agreement() -> None:
    r = lambda ok: Ruling(ok)  # noqa: E731
    repeats = [
        {"nvidia": [r(True), r(True), r(False), r(True)]},
        {"nvidia": [r(True), r(False), r(False), r(True)]},
        {"nvidia": [r(True), r(True), r(True), r(True)]},
    ]
    text = noise_report(repeats)
    assert "| nvidia | 4 | 75.0%, 50.0%, 100.0% | 25.0 pts |" in text and "SD of the mean" in text

    by_case = final_claims(rows(), {"nvidia": CASE})  # the recorded judge: c0 unsupported, others supported
    second = {"nvidia": [r(False), r(True), r(False), None]}  # agrees on c0 and c1, not c2; none on c3
    report = second_report(by_case, second, "claude-opus-5-5")
    assert "| claude-opus-5-5 vs the evals' judge | 3 |" in report
    assert "Ambiguous (the judges disagree): 1 of 3 claims" in report
    assert "66.7% with them, 50.0% without them" in report
