"""Replayed structured lookups (app/pipeline/datasources.py) for the evals.

A case keeps the answers its lookups got (`Case.lookups`): each one keyed by the source and what
was asked, either the results or the source's reply that it had nothing. `ReplayData` answers
from them, so a run sees the same filings, pricing history and job counts every time, and a
lookup the case never saw gets "not in this case's saved evidence" (the researcher then searches,
as it would when a source is down). `RecordingData` asks the real sources and saves what they
answer: `python -m evals.run --live --record-lookups` fills a case's lookups once, to commit.
Outages and rate limits are never saved, only answers.
"""

import re
from typing import Any

from app.pipeline.datasources import ALL, SourceUnavailable, normalize_name
from app.pipeline.services import SearchHit

NOT_SAVED = "Not in this case's saved evidence."


def lookup_key(source: str, *args: str | None) -> str:
    """'filings', 'NVIDIA Corporation' and 'filings', 'nvidia corp' are the same lookup; for the
    pricing history, http(s)://, www. and a trailing slash don't matter."""
    parts = []
    for arg in args:
        if arg is None:
            continue
        if source == "pricing_history":
            arg = re.sub(r"^(https?://)?(www\.)?", "", arg.strip().lower()).rstrip("/")
        else:
            arg = normalize_name(arg)
        parts.append(arg)
    return f"{source}:{'|'.join(parts)}"


def _hits(saved: dict[str, Any]) -> list[SearchHit]:
    if "error" in saved:
        raise SourceUnavailable(saved["error"])
    return [
        SearchHit(
            h["title"],
            h["url"],
            h["content"],
            provider=h.get("provider"),
            rows=tuple((label, value) for label, value in h.get("rows") or []),
        )
        for h in saved["hits"]
    ]


class _Sources:
    """The lookups the researchers call (app/pipeline/agents.py, data_call), each through `_ask`."""

    enabled: list[str]

    async def _ask(self, source: str, *args: str | None) -> list[SearchHit]:
        raise NotImplementedError

    async def filings(self, company: str) -> list[SearchHit]:
        return await self._ask("filings", company)

    async def company_profile(self, company: str, website: str | None = None) -> list[SearchHit]:
        return await self._ask("profile", company, website)

    async def pricing_history(self, url: str) -> list[SearchHit]:
        return await self._ask("pricing_history", url)

    async def jobs(self, company: str, website: str | None = None) -> list[SearchHit]:
        return await self._ask("jobs", company, website)

    async def news(self, company: str) -> list[SearchHit]:
        return await self._ask("news", company)

    async def app_reviews(self, app: str) -> list[SearchHit]:
        return await self._ask("app_reviews", app)

    async def research_output(self, company: str) -> list[SearchHit]:
        return await self._ask("research_output", company)

    async def github(self, org: str) -> list[SearchHit]:
        return await self._ask("github", org)


class ReplayData(_Sources):
    def __init__(self, saved: dict[str, dict[str, Any]]) -> None:
        self.saved = saved
        self.enabled = list(ALL)
        self.asked: list[str] = []  # every lookup, in order
        self.missed: list[str] = []  # the ones the case had no answer for

    async def _ask(self, source: str, *args: str | None) -> list[SearchHit]:
        key = lookup_key(source, *args)
        self.asked.append(key)
        if key not in self.saved:
            self.missed.append(key)
            raise SourceUnavailable(NOT_SAVED)
        return _hits(self.saved[key])


class RecordingData(_Sources):
    """Answers from `saved` when it can (the same lookup asked again), else from the real sources,
    saving their answer into `saved`."""

    def __init__(self, real: Any, saved: dict[str, dict[str, Any]]) -> None:
        self.real = real
        self.saved = saved
        self.enabled = list(real.enabled)
        self.added: list[str] = []

    async def _ask(self, source: str, *args: str | None) -> list[SearchHit]:
        key = lookup_key(source, *args)
        if key in self.saved:
            return _hits(self.saved[key])
        try:
            method = "company_profile" if source == "profile" else source
            hits: list[SearchHit] = await getattr(self.real, method)(*args)
        except SourceUnavailable as exc:
            if not exc.passing:  # an answer ("no such company"), not an outage
                self.saved[key] = {"error": str(exc)}
                self.added.append(key)
            raise
        self.saved[key] = {
            "hits": [
                {"title": h.title, "url": h.url, "content": h.content, "provider": h.provider, "rows": list(h.rows)}
                for h in hits
            ]
        }
        self.added.append(key)
        return hits


def saved_pages(saved: dict[str, dict[str, Any]]) -> dict[str, str]:
    """The saved lookups' results by URL, for the judge (like the case's pages)."""
    return {h["url"]: h["content"] for s in saved.values() for h in s.get("hits", [])}
