"""A replayed web: search that answers from a saved case's pages instead of the internet, so
the real pipeline (every agent, the writer and the fact-check) runs on fixed evidence."""

import re
from dataclasses import dataclass, field

from app.pipeline.services import SearchHit

WORD = re.compile(r"[a-z0-9]+")
STOP = frozenset(
    [
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "in",
        "on",
        "for",
        "to",
        "with",
        "by",
        "vs",
        "from",
        "at",
        "is",
        "are",
        "its",
        "it",
        "what",
        "how",
    ]
)


def words(text: str) -> set[str]:
    return {w for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1}


@dataclass
class Page:
    title: str
    url: str
    text: str

    @property
    def domain(self) -> str:
        return SearchHit(self.title, self.url, "").domain


@dataclass
class ReplaySearch:
    """Ranks the case's pages by words in common with the query; the top few are the results."""

    pages: list[Page]
    per_query: int = 5
    queries: list[str] = field(default_factory=list)
    # The company's own home page, when none of its site's pages were saved (only cited pages
    # are): enough for the planner to confirm whose site it is. Never a source in the report.
    home: Page | None = None

    def _rank(self, query: str, pages: list[Page]) -> list[SearchHit]:
        wanted = words(query)
        scored = sorted(
            ((len(wanted & words(f"{p.title} {p.text}")), i, p) for i, p in enumerate(pages)),
            key=lambda t: (-t[0], t[1]),
        )
        return [SearchHit(p.title, p.url, p.text) for score, _, p in scored[: self.per_query] if score > 0]

    async def search(self, query: str) -> list[SearchHit]:
        self.queries.append(query)
        return self._rank(query, self.pages)

    async def site(self, domain: str, topic: str | None = None) -> list[SearchHit]:
        self.queries.append(f"site:{domain} {topic or ''}".strip())
        own = [p for p in self.pages if p.domain == domain or p.domain.endswith(f".{domain}")]
        if not own and self.home is not None and self.home.domain == domain:
            return [SearchHit(self.home.title, self.home.url, self.home.text)]
        if not own:
            # Only the pages a report cited are saved, and its own site's pages may not be among
            # them: then the pages that best match the company's name, as a search would find.
            return self._rank(f"{domain.split('.')[0]} {topic or ''}", self.pages)
        if not topic:
            return [SearchHit(p.title, p.url, p.text) for p in own[: self.per_query]]
        return self._rank(topic, own) or [SearchHit(p.title, p.url, p.text) for p in own[:2]]
