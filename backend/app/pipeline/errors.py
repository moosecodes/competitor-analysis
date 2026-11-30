"""What can go wrong in a run, explained well enough to act on.

A failure that reaches the user carries four things:
  message  what happened, in plain words ("The web search service has run out of credits.")
  hint     what to do about it ("Reports can't run until the plan renews or is upgraded.")
  detail   the technical cause, e.g. what the provider said, with secrets removed
  step     where in the pipeline it happened (plan, research, review, draft, verify)
"""

import re
from typing import Literal

Reason = Literal["quota", "auth", "rate_limit", "timeout", "unavailable", "bad_request", "bad_output"]
Service = Literal["Tavily", "OpenAI"]

# What each service does, for messages ("the web search service (Tavily)").
ROLE: dict[str, str] = {"Tavily": "web search service", "OpenAI": "AI model service"}

_SECRETS = re.compile(r"(sk-[A-Za-z0-9_\-]{8,}|tvly-[A-Za-z0-9_\-]{6,}|Bearer\s+\S+|GOCSPX-[A-Za-z0-9_\-]+)")


def redact(text: str, limit: int = 500) -> str:
    """A provider's message, safe to show: API keys and tokens removed, length capped."""
    text = _SECRETS.sub("[redacted]", " ".join(text.split()))
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ServiceFailure(Exception):
    """An external API (Tavily, OpenAI) refused or failed a call."""

    def __init__(self, service: Service, reason: Reason, detail: str, status: int | None = None) -> None:
        self.service = service
        self.reason = reason
        self.status = status
        self.detail = redact(detail)
        super().__init__(f"{service}{f' HTTP {status}' if status else ''}: {self.detail}")

    @property
    def message(self) -> str:
        role = f"The {ROLE[self.service]} ({self.service})"
        return {
            "quota": f"{role} has run out of credits for this billing period.",
            "auth": f"{role} rejected the server's API key.",
            "rate_limit": f"{role} is rate-limiting this server: too many requests at once.",
            "timeout": f"{role} took too long to answer.",
            "unavailable": f"{role} is down or unreachable right now.",
            "bad_request": f"{role} refused the request as invalid.",
            "bad_output": f"{role} returned a response that couldn't be used.",
        }[self.reason]

    @property
    def hint(self) -> str:
        return {
            "quota": "No new reports can run until the plan renews or is topped up. Cached reports still open.",
            "auth": "The API key in the server's settings is missing, wrong or revoked; the site owner must fix it.",
            "rate_limit": "Wait a minute or two and try again.",
            "timeout": "This is usually temporary. Try again in a few minutes.",
            "unavailable": "This is usually temporary. Try again in a few minutes.",
            "bad_request": "Try again; if it keeps happening, try a different spelling of the company name.",
            "bad_output": "Try again: model output varies from run to run.",
        }[self.reason]

    @property
    def detail_line(self) -> str:
        return f"{self.service} answered{f' HTTP {self.status}' if self.status else ''}: {self.detail}"


class PipelineError(RuntimeError):
    """A run that cannot produce a report, with what to tell the user."""

    kind = "pipeline"

    def __init__(
        self,
        message: str,
        *,
        hint: str | None = None,
        detail: str | None = None,
        step: str | None = None,
        service: str | None = None,
        kind: str | None = None,
    ) -> None:
        super().__init__(message)
        if kind:
            self.kind = kind
        self.message = message
        self.hint = hint
        self.detail = detail
        self.step = step
        self.service = service

    @classmethod
    def from_failure(cls, failure: ServiceFailure, step: str | None = None, prefix: str = "") -> "PipelineError":
        return cls(
            prefix + failure.message,
            hint=failure.hint,
            detail=failure.detail_line,
            step=step,
            service=failure.service,
            kind="service",
        )

    def payload(self) -> dict[str, str]:
        """The job's `failed` event, as the UI reads it."""
        fields = {
            "message": self.message,
            "kind": self.kind,
            "hint": self.hint,
            "detail": self.detail,
            "step": self.step,
            "service": self.service,
        }
        return {k: v for k, v in fields.items() if v}


class InvalidCompanyError(PipelineError):
    kind = "invalid_company"
