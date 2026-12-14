"""The judges: anything that rules on claims against their cited passages, with the same rubric
(evals/run.py JUDGE_SYSTEM), batches and verdicts, so two judges differ only in the model.

  openai   the evals' judge (JUDGE_MODEL on the app's OpenAI-compatible API, gpt-6.3-astra)
  claude   a second judge from another model family (SECOND_JUDGE_MODEL, claude-opus-5-5, on
           Anthropic's API through its official SDK; ANTHROPIC_API_KEY or `ant auth login`)

Two judges of one family share much of their training and blind spots, so their agreement
overstates how reliable either is; a judge from another family is what makes a disagreement
informative (docs/RESULTS.md, "Checking the judge"). The second judge is used by the eval tools
(evals/rejudge.py), never by the pipeline.

No refusal fallback for the Claude judge, deliberately: a fallback would answer with another
model, and a measuring instrument has to be one model. A refused batch gives no verdicts, and
is counted.
"""

from dataclasses import dataclass, field
from typing import Any, Protocol

from evals.run import JUDGE_SYSTEM, JudgeVerdicts, Ruling, rule_with


class Judge(Protocol):
    name: str  # its model, as recorded with its rulings

    async def ask(self, user: str) -> JudgeVerdicts: ...


async def rule(judge: Judge, claims: list[tuple[str, list[str]]], pages: dict[str, str]) -> list[Ruling | None]:
    return await rule_with(judge.ask, claims, pages)


@dataclass
class OpenAIJudge:
    """The evals' judge: JUDGE_MODEL through the app's services."""

    services: Any
    name: str = ""

    def __post_init__(self) -> None:
        self.name = self.name or self.services.llm_for("judge").model_name

    async def ask(self, user: str) -> JudgeVerdicts:
        verdicts, _ = await self.services.llm_for("judge").structured(JudgeVerdicts, JUDGE_SYSTEM, user)
        return verdicts  # type: ignore[no-any-return]


@dataclass
class ClaudeJudge:
    """A judge on Claude, through the official Anthropic SDK, with structured output."""

    name: str = "claude-opus-5-5"
    effort: str = "high"  # judging is careful reading: at least high (low, medium, high, xhigh, max)
    api_key: str | None = None  # else ANTHROPIC_API_KEY, or an `ant auth login` profile
    client: Any = None
    refusals: int = 0
    usage: dict[str, int] = field(default_factory=lambda: {"input_tokens": 0, "output_tokens": 0})

    def __post_init__(self) -> None:
        if self.client is None:
            import anthropic

            self.client = anthropic.AsyncAnthropic(api_key=self.api_key) if self.api_key else anthropic.AsyncAnthropic()

    async def ask(self, user: str) -> JudgeVerdicts:
        response = await self.client.messages.parse(
            model=self.name,
            max_tokens=16000,
            system=JUDGE_SYSTEM,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort},
            output_format=JudgeVerdicts,
        )
        self.usage["input_tokens"] += response.usage.input_tokens
        self.usage["output_tokens"] += response.usage.output_tokens
        if response.stop_reason == "refusal" or response.parsed_output is None:
            self.refusals += 1
            return JudgeVerdicts(verdicts=[])  # no verdicts for this batch: counted, not guessed
        return response.parsed_output  # type: ignore[no-any-return]


def make(kind: str, settings: Any, services: Any = None) -> Judge:
    """A judge by kind: "openai" (the evals' judge) or "claude" (the second judge)."""
    if kind == "openai":
        return OpenAIJudge(services)
    if kind == "claude":
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else None
        return ClaudeJudge(name=settings.second_judge_model, effort=settings.second_judge_effort, api_key=key)
    raise ValueError(f"No judge {kind!r}: openai or claude.")
