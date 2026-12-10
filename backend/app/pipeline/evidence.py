"""Each company's research, kept a day, so a report on one of its rivals can start from it.

Every v2 run keeps what each researcher found (its searches, the pages they returned and its
findings) under the company's website and its name: `compete:evidence:site:{domain}` and
`compete:evidence:name:{company_key}`, for RIVAL_EVIDENCE_HOURS (24).

A rival's report (one asked for from another report's rival card, or made ahead in the
background: app/rival_prefetch.py) starts each of its researchers from that research instead of
from nothing: a researcher with as many searches already as its budget allows reuses them and
doesn't search; one with fewer (the new report's own company, whose budget is bigger) searches
only for the rest. Research that was only reused isn't kept again, so it's never more than a
day older than the searches it came from.
"""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from app.pipeline.scoring import company_key
from app.pipeline.services import SearchHit

if TYPE_CHECKING:
    from redis.asyncio import Redis

    from app.pipeline.agents import Finish, Researcher


@dataclass
class Seed:
    """One company's research from an earlier run."""

    name: str
    queries: list[str]
    lookups: list[str]
    hits: list[tuple[str, SearchHit]]  # (what was searched, result), in the order it found them
    findings: "Finish | None"
    at: datetime


class EvidenceCache(Protocol):
    async def get(self, name: str, website: str | None) -> Seed | None: ...
    async def put(self, researcher: "Researcher", website: str | None) -> None: ...


def _site(website: str | None) -> str | None:
    if not website:
        return None
    from app.websites import normalize_website

    try:
        return normalize_website(website)
    except ValueError:
        return None


def dump(researcher: "Researcher") -> str:
    findings = researcher.findings.model_dump() if researcher.findings is not None else None
    return json.dumps(
        {
            "name": researcher.name,
            "queries": researcher.queries,
            "lookups": researcher.lookups,
            "hits": [
                {
                    "query": query,
                    "title": h.title,
                    "url": h.url,
                    "content": h.content,
                    "provider": h.provider,
                    "rows": [list(r) for r in h.rows],
                }
                for query, h in researcher.hits
            ],
            "findings": findings,
            "at": datetime.now(UTC).isoformat(),
        }
    )


def load(raw: str) -> Seed | None:
    from app.pipeline.agents import Finish

    try:
        data: dict[str, Any] = json.loads(raw)
        return Seed(
            name=data["name"],
            queries=list(data.get("queries") or []),
            lookups=list(data.get("lookups") or []),
            hits=[
                (
                    h["query"],
                    SearchHit(
                        title=h["title"],
                        url=h["url"],
                        content=h["content"],
                        provider=h.get("provider"),
                        rows=tuple((str(a), str(b)) for a, b in h.get("rows") or []),
                    ),
                )
                for h in data.get("hits") or []
            ],
            findings=Finish.model_validate(data["findings"]) if data.get("findings") else None,
            at=datetime.fromisoformat(data["at"]),
        )
    except (ValueError, KeyError, TypeError):
        return None  # written by an older version: researched afresh


class RedisEvidenceCache:
    def __init__(self, redis: "Redis", ttl_hours: int) -> None:
        self.redis = redis
        self.ttl = max(1, ttl_hours) * 3600

    @staticmethod
    def keys(name: str, website: str | None) -> list[str]:
        from app.store import PREFIX

        keys = []
        if site := _site(website):  # the website first: names differ ("MLB", "Major League Baseball")
            keys.append(f"{PREFIX}evidence:site:{site}")
        if key := company_key(name):
            keys.append(f"{PREFIX}evidence:name:{key}")
        return keys

    async def get(self, name: str, website: str | None) -> Seed | None:
        for key in self.keys(name, website):
            raw = await self.redis.get(key)
            if raw and (seed := load(raw)) is not None:
                return seed
        return None

    async def put(self, researcher: "Researcher", website: str | None) -> None:
        if researcher.findings is None or not researcher.hits:
            return  # nothing worth starting from
        raw = dump(researcher)
        for key in self.keys(researcher.name, website):
            await self.redis.set(key, raw, ex=self.ttl)
