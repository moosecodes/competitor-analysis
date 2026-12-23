"""Researcher agents (pipeline v2): one per company, the target and each rival, all at once.

Each researcher runs its own loop with WebSearch, ReadSite (pages from one company's own
website), Finish, and the structured sources that are switched on (app/pipeline/datasources.py:
SEC filings, pricing history, job postings, news, app reviews, research output, GitHub). It
decides what to search, reads the results, sees what is still missing, searches again, and stops
when it has enough, or when its budget runs out (it is then made to Finish with what it has).
Every result it sees is numbered [R#], and its findings cite those numbers.

Budgets: settings.target_searches for the target, settings.rival_searches for each rival, at
most settings.researcher_turns turns each, and settings.max_searches across the whole report.
Structured lookups are free, so they have a budget of their own (settings.data_lookups each)
and don't count as web searches.

After they finish, research() merges their pages into one numbered source list in a fixed
order (target first, then rivals in the planner's order, each in the order it found them),
so citation numbers don't depend on which researcher finished first.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import partial
from typing import TYPE_CHECKING, Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, Field, ValidationError

from app.pipeline import prompts
from app.pipeline.errors import redact
from app.pipeline.services import SearchHit
from app.pipeline.state import Chunk, ResearchPlan
from app.schemas import DataRow, Source, SourceData

if TYPE_CHECKING:
    from app.pipeline.evidence import Seed
    from app.pipeline.graph import RunContext

log = logging.getLogger(__name__)

SNIPPET_CHARS = 700  # of each result, shown to the researcher (the whole page text is kept as evidence)


# ------------------------------------------------------------------ the researcher's tools
class WebSearch(BaseModel):
    """Run one web search. Several in one turn run in parallel."""

    query: str = Field(description="What an analyst would type into a search engine; specific and self-contained.")


class ReadSite(BaseModel):
    """Read pages from one company's own website on a topic, e.g. its pricing or investor pages."""

    domain: str = Field(description="The website's domain, e.g. amd.com")
    topic: str = Field(description="What to look for there, e.g. 'pricing plans' or 'annual report revenue'")


class Fact(BaseModel):
    text: str = Field(description="One specific fact, with the numbers, dates and names as the results give them.")
    results: list[int] = Field(description="The [R#] numbers of the results it comes from.")


class Finish(BaseModel):
    """Report what you found and stop researching."""

    summary: str = Field(description="2-3 sentences: how this company competes and where it stands.")
    facts: list[Fact] = Field(description="The 6-12 most useful specific facts, each citing its results.")
    gaps: list[str] = Field(default_factory=list, description="What you looked for but couldn't find.")


class CompanyFilings(BaseModel):
    """A US-listed company's SEC filings: revenue, gross profit, operating and net income and R&D
    for its last three fiscal years and latest quarter, and its latest filings (8-K events named)."""

    company: str = Field(description="The company's name or stock ticker, e.g. 'NVIDIA' or 'NVDA'")


class CompanyProfile(BaseModel):
    """A company's facts from Wikidata: founded, headquarters, employees, revenue, founders,
    chief executive, parent or owner, stock exchange. Works for private companies too."""

    company: str = Field(description="The company's name, e.g. 'Stripe'")
    website: str | None = Field(None, description="Its website's domain, e.g. 'stripe.com', to find the right entry")


class PricingHistory(BaseModel):
    """A pricing page as the Internet Archive saw it over the last three years: its prices then
    and now, to show how pricing changed."""

    url: str = Field(description="The pricing page, e.g. 'notion.so/pricing'")


class JobPostings(BaseModel):
    """The company's open roles from its public job board (Greenhouse, Lever or Ashby): how many,
    by team and location, with example titles. Shows where it's investing."""

    company: str = Field(description="The company's name")
    website: str | None = Field(None, description="Its website's domain, e.g. 'anthropic.com', if known")


class RecentNews(BaseModel):
    """Dated news articles about the company from the last three months: headline, outlet and summary."""

    company: str = Field(description="The company's name as the press writes it, e.g. 'Nvidia'")


class AppReviews(BaseModel):
    """The company's app on the US App Store: its rating, number of ratings, and what its most
    recent reviews say. Shows customer sentiment."""

    app: str = Field(description="The app's or the company's name, e.g. 'Notion'")


class ResearchOutput(BaseModel):
    """Research papers the company has published (OpenAlex): how many per year, citations, and
    the latest titles. Shows research and technical depth."""

    company: str = Field(description="The company's name, e.g. 'Anthropic'")


class GitHubActivity(BaseModel):
    """The company's open-source work on GitHub: its top repositories, their stars and how
    recently they changed."""

    org: str = Field(description="Its GitHub organisation, e.g. 'anthropics' (github.com/<org>)")


TOOLS: list[type[BaseModel]] = [WebSearch, ReadSite, Finish]

# Each structured source's tool (app/pipeline/datasources.py), by the name in settings.data_sources.
DATA_TOOLS: dict[str, type[BaseModel]] = {
    "filings": CompanyFilings,
    "profile": CompanyProfile,
    "pricing": PricingHistory,
    "jobs": JobPostings,
    "news": RecentNews,
    "apps": AppReviews,
    "research": ResearchOutput,
    "github": GitHubActivity,
}


def data_tools(ctx: "RunContext") -> list[type[BaseModel]]:
    """The structured sources' tools that are switched on (none without the service)."""
    data = getattr(ctx.services, "data", None)
    if data is None or ctx.settings.data_lookups <= 0:
        return []
    return [DATA_TOOLS[name] for name in data.enabled if name in DATA_TOOLS]


def data_call(
    ctx: "RunContext", name: str, args: dict[str, Any]
) -> tuple[str, Callable[[], Awaitable[list[SearchHit]]]]:
    """(a label for the progress and the evidence, the lookup) for one structured tool call."""
    data = ctx.services.data
    if name == "CompanyFilings":
        a = CompanyFilings.model_validate(args)
        return f"SEC filings: {a.company.strip()}", partial(data.filings, a.company.strip())
    if name == "CompanyProfile":
        c = CompanyProfile.model_validate(args)
        return f"Wikidata: {c.company.strip()}", partial(data.company_profile, c.company.strip(), c.website)
    if name == "PricingHistory":
        p = PricingHistory.model_validate(args)
        return f"Pricing history: {p.url.strip()}", partial(data.pricing_history, p.url.strip())
    if name == "JobPostings":
        j = JobPostings.model_validate(args)
        return f"Job postings: {j.company.strip()}", partial(data.jobs, j.company.strip(), j.website)
    if name == "RecentNews":
        n = RecentNews.model_validate(args)
        return f"News: {n.company.strip()}", partial(data.news, n.company.strip())
    if name == "AppReviews":
        r = AppReviews.model_validate(args)
        return f"App Store: {r.app.strip()}", partial(data.app_reviews, r.app.strip())
    if name == "ResearchOutput":
        o = ResearchOutput.model_validate(args)
        return f"Research papers: {o.company.strip()}", partial(data.research_output, o.company.strip())
    g = GitHubActivity.model_validate(args)
    return f"GitHub: {g.org.strip()}", partial(data.github, g.org.strip())


# ------------------------------------------------------------------ one researcher's work
@dataclass
class Researcher:
    name: str
    is_target: bool
    budget: int  # searches this researcher may run
    website: str | None = None  # the company's own website, when known (a rival's, from the plan)
    hits: list[tuple[str, SearchHit]] = field(default_factory=list)  # (what was searched, result); [R#] = index + 1
    queries: list[str] = field(default_factory=list)
    failures: list[Exception] = field(default_factory=list)
    findings: Finish | None = None
    error: Exception | None = None
    cut_short: bool = False  # still going when research ran out of time (app/pipeline/graph.py), so stopped
    lookups: list[str] = field(default_factory=list)  # structured lookups (not web searches)
    reused: int = 0  # searches it starts with, from an earlier run's research (app/pipeline/evidence.py)
    seed: "Seed | None" = None

    @property
    def searches(self) -> int:
        return len(self.queries)


class SearchBudget:
    """The report-wide ceiling, shared by every researcher."""

    def __init__(self, total: int) -> None:
        self.total = total
        self.used = 0

    def take(self) -> bool:
        if self.used >= self.total:
            return False
        self.used += 1
        return True


def team(plan: ResearchPlan, settings: Any) -> list[Researcher]:
    """The target's researcher, then one per rival (at most settings.max_rivals)."""
    target = plan.canonical_name.casefold()
    rivals = [c for c in dict.fromkeys(plan.competitors) if c.strip() and c.casefold() != target]
    return [Researcher(plan.canonical_name, True, settings.target_searches)] + [
        Researcher(rival, False, settings.rival_searches, plan.website_of(rival))
        for rival in rivals[: settings.max_rivals]
    ]


def brief(researcher: Researcher, plan: ResearchPlan, website: str | None) -> str:
    """What one researcher is asked to do, with the planner's searches about its company as a start."""
    name = researcher.name.casefold()
    target = plan.canonical_name.casefold()
    rivals = [c.casefold() for c in plan.competitors if c.strip() and c.casefold() != target]
    if researcher.is_target:  # searches that don't name a rival
        ideas = [q for q in plan.queries if not any(r in q.casefold() for r in rivals)]
    else:
        ideas = [q for q in plan.queries if name in q.casefold()]
    return prompts.RESEARCHER_USER.format(
        company=researcher.name,
        role="the company the report is about" if researcher.is_target else f"a competitor of {plan.canonical_name}",
        website=f"Its website: {site}\n" if (site := website if researcher.is_target else researcher.website) else "",
        target=plan.canonical_name,
        sector=plan.sector,
        rivals=", ".join(plan.competitors) or "none named",
        budget=max(0, researcher.budget - researcher.searches),
        ideas="\n".join(f"- {q}" for q in ideas[:6]) or "- (none: plan your own)",
    )


SEEDED_RESULTS = 24  # of an earlier run's results, shown to a researcher that starts from them


def start_from(researcher: Researcher, seed: "Seed") -> None:
    """The researcher starts with an earlier run's research on its company: its searches count
    against its budget, and its results keep their [R#] numbers."""
    researcher.hits = list(seed.hits)
    researcher.queries = list(seed.queries)
    researcher.lookups = list(seed.lookups)
    researcher.reused = len(seed.queries)
    researcher.seed = seed


def _age(at: datetime) -> str:
    hours = int((datetime.now(UTC) - at).total_seconds() // 3600)
    return "less than an hour ago" if hours < 1 else f"{hours} hour{'s' if hours != 1 else ''} ago"


def seeded_brief(researcher: Researcher) -> str:
    seed = researcher.seed
    assert seed is not None
    findings = seed.findings
    return prompts.RESEARCHER_SEEDED.format(
        company=researcher.name,
        age=_age(seed.at),
        queries="\n".join(f"- {q}" for q in seed.queries) or "- (none)",
        summary=findings.summary.strip() if findings else "(none)",
        facts="\n".join(f"- {f.text}" for f in findings.facts) if findings else "",
        results=_results_text(1, [h for _, h in seed.hits[:SEEDED_RESULTS]]),
    )


def _results_text(start: int, hits: list[SearchHit]) -> str:
    if not hits:
        return "No results."
    return "\n\n".join(
        f"[R{start + i}] {h.title} ({h.domain})\n{h.content.strip()[:SNIPPET_CHARS]}" for i, h in enumerate(hits)
    )


async def run_researcher(
    ctx: "RunContext",
    researcher: Researcher,
    plan: ResearchPlan,
    website: str | None,
    budget: SearchBudget,
    semaphore: asyncio.Semaphore,
    progress: dict[str, int],
) -> None:
    """One researcher's loop; what it found ends up on `researcher` (an error too, rather than raising)."""
    settings = ctx.settings
    extra = data_tools(ctx)
    system = prompts.RESEARCHER_SYSTEM.format(
        today=date.today().isoformat(),
        turns=settings.researcher_turns,
        data_tools=prompts.data_tools_text([t.__name__ for t in extra], settings.data_lookups),
    )
    asked = brief(researcher, plan, website)
    if researcher.seed is not None:
        pages = len({h.url for _, h in researcher.hits})
        await ctx.emit(
            "research",
            "progress",
            f"{researcher.name}: starting from earlier research ({researcher.reused} searches, {pages} pages)",
            agent=researcher.name,
            reused=researcher.reused,
        )
        if researcher.searches >= researcher.budget or budget.used >= budget.total:
            researcher.findings = researcher.seed.findings  # nothing left to search: it's reused as it is
            await _finished(ctx, researcher)
            return
        asked += seeded_brief(researcher)
    messages: list[BaseMessage] = [SystemMessage(system), HumanMessage(asked)]
    ran: set[str] = {q.casefold() for q in [*researcher.queries, *researcher.lookups]}  # a seed's too
    tools: list[type[BaseModel]] = [WebSearch, ReadSite, *extra, Finish]
    names = {t.__name__ for t in extra}

    async def use(call: Any) -> str:
        args = call.get("args") or {}
        search: Callable[[], Awaitable[list[SearchHit]]]
        if call["name"] in names:
            return await lookup(call["name"], args)
        try:
            if call["name"] == "WebSearch":
                label = WebSearch.model_validate(args).query.strip()
                search = partial(ctx.services.search.search, label)
            elif call["name"] == "ReadSite":
                site = ReadSite.model_validate(args)
                domain = site.domain.strip().lower().removeprefix("https://").removeprefix("http://")
                domain = domain.split("/")[0].removeprefix("www.")
                label = f"site:{domain} {site.topic.strip()}"
                search = partial(ctx.services.search.site, domain, site.topic.strip())
            else:
                return (
                    "Unknown tool. Use WebSearch, ReadSite, " + "".join(f"{n}, " for n in sorted(names)) + "or Finish."
                )
        except ValidationError as exc:
            return f"Those arguments aren't valid: {redact(str(exc), 200)}"
        key = label.casefold()
        if not label or label.startswith("site: "):
            return "That search is empty. Say what to search for."
        if key in ran:
            return "You already ran that search. Try a different one, or Finish."
        if researcher.searches >= researcher.budget or not budget.take():
            return "Your search budget is used up. Call Finish now with what you have."
        ran.add(key)
        researcher.queries.append(label)
        async with semaphore:
            try:
                hits = await search()
            except Exception as exc:  # one failed search shouldn't stop the researcher
                researcher.failures.append(exc)
                progress["done"] += 1
                await ctx.emit(
                    "research",
                    "progress",
                    f"Search failed: {label}",
                    agent=researcher.name,
                    completed=progress["done"],
                    total=progress["total"],
                    error=redact(str(exc), 300),
                )
                return "That search failed. Try another, or Finish."
        hits = [h for h in hits if h.content.strip()]
        start = len(researcher.hits) + 1
        researcher.hits.extend((label, h) for h in hits)
        progress["done"] += 1
        await ctx.emit(
            "research",
            "progress",
            label,
            agent=researcher.name,
            completed=progress["done"],
            total=progress["total"],
            results=len(hits),
        )
        return _results_text(start, hits)

    async def lookup(name: str, args: dict[str, Any]) -> str:
        """A structured source: free, so it has its own budget and isn't a web search."""
        try:
            label, fetch = data_call(ctx, name, args)
        except ValidationError as exc:
            return f"Those arguments aren't valid: {redact(str(exc), 200)}"
        key = label.casefold()
        if key in ran:
            return "You already looked that up. Try something else, or Finish."
        if len(researcher.lookups) >= settings.data_lookups:
            return "You've used your structured lookups. Use WebSearch, or Finish."
        ran.add(key)
        researcher.lookups.append(label)
        try:
            hits = await fetch()
        except Exception as exc:  # nothing there (e.g. not listed in the US), or the source is down
            from app.pipeline.datasources import SourceUnavailable

            reason = str(exc) if isinstance(exc, SourceUnavailable) else "That source failed."
            await ctx.emit("research", "progress", f"{label}: nothing found", agent=researcher.name, lookup=True)
            return f"{reason} Try WebSearch instead."
        hits = [h for h in hits if h.content.strip()]
        start = len(researcher.hits) + 1
        researcher.hits.extend((label, h) for h in hits)
        await ctx.emit("research", "progress", label, agent=researcher.name, lookup=True, results=len(hits))
        return _results_text(start, hits)

    try:
        for turn in range(settings.researcher_turns):
            out_of_budget = researcher.searches >= researcher.budget or budget.used >= budget.total
            last = turn == settings.researcher_turns - 1 or out_of_budget
            message: AIMessage
            message, usage = await ctx.services.llm.tool_turn(
                messages, [Finish] if last else tools, only=Finish if last else None
            )
            ctx.add_usage(usage)
            messages.append(message)
            done = next((c for c in message.tool_calls if c["name"] == "Finish"), None)
            if done is not None:
                try:
                    researcher.findings = Finish.model_validate(done.get("args") or {})
                except ValidationError:
                    log.warning("%s's researcher finished with findings that don't parse", researcher.name)
                break
            answers = await asyncio.gather(*(use(c) for c in message.tool_calls))
            messages.extend(
                ToolMessage(content=a, tool_call_id=c["id"] or "")
                for c, a in zip(message.tool_calls, answers, strict=True)
            )
    except Exception as exc:  # the others carry on; research() decides if the run can continue
        researcher.error = exc
        log.warning("%s's researcher stopped: %s", researcher.name, exc)
    if researcher.findings is None and researcher.seed is not None and researcher.seed.findings is not None:
        researcher.findings = researcher.seed.findings  # what it started from still stands
        researcher.error = None
    await _finished(ctx, researcher)


async def _finished(ctx: "RunContext", researcher: Researcher) -> None:
    how = "cut short: out of time" if researcher.cut_short else "stopped early" if researcher.error else "done"
    await ctx.emit(
        "research",
        "progress",
        f"{researcher.name}: {how} · {researcher.searches} searches, {len({h.url for _, h in researcher.hits})} pages",
        agent=researcher.name,
        finished=True,
        searches=researcher.searches,
        sources=len({h.url for _, h in researcher.hits}),
        failed=researcher.error is not None,
        cut_short=researcher.cut_short,
        reused=researcher.reused,
    )


# ------------------------------------------------------------------ after they finish
KEY_SOURCES = 8  # per researcher: the sources its findings rely on most, in the order it cited them


@dataclass
class Merged:
    sources: list[Source]
    chunks: list[Chunk]
    queries: list[str]
    notes: str  # each researcher's summary, the passages it relied on and what it couldn't find, for the writer
    key_sources: list[list[int]]  # per researcher, the source ids its findings cite (best first)


def merge(researchers: list[Researcher]) -> Merged:
    """One numbered source list, in a fixed order whatever order the researchers finished in."""
    sources: list[Source] = []
    chunks: list[Chunk] = []
    ids: dict[str, int] = {}
    numbering: list[dict[int, int]] = []  # per researcher: [R#] -> source id
    for researcher in researchers:
        mine: dict[int, int] = {}
        for r, (query, hit) in enumerate(researcher.hits, start=1):
            if hit.url not in ids:
                ids[hit.url] = len(sources) + 1
                data = None
                if hit.provider:
                    data = SourceData(
                        provider=hit.provider,
                        company=researcher.name,
                        rows=[DataRow(label=label, value=value) for label, value in hit.rows],
                    )
                sources.append(Source(id=ids[hit.url], title=hit.title, url=hit.url, domain=hit.domain, data=data))
            mine[r] = ids[hit.url]
            chunks.append(Chunk(source_id=ids[hit.url], query=query, text=hit.content.strip()))
        numbering.append(mine)

    # The writer gets pointers, not the researchers' facts: those were written from short excerpts,
    # so the writer reads (and cites) the passages themselves.
    sections = []
    key_sources: list[list[int]] = []
    for researcher, mine in zip(researchers, numbering, strict=True):
        findings = researcher.findings
        cited: list[int] = []
        if findings is not None:
            for fact in findings.facts:
                cited.extend(mine[r] for r in fact.results if r in mine)  # results that don't exist are dropped
        best = list(dict.fromkeys(cited))[:KEY_SOURCES]
        key_sources.append(best)
        role = "the target" if researcher.is_target else "competitor"
        if findings is None:
            if researcher.cut_short:  # the writer says so, rather than writing it up as a finding
                sections.append(
                    f"## {researcher.name} ({role})\nIts research was cut short: it ran out of time, so only "
                    f"the passages from its {researcher.searches} finished searches are here. Say that the "
                    f"evidence on {researcher.name} is thin; don't treat what's missing as a finding."
                )
            continue
        lines = [f"## {researcher.name} ({role})", findings.summary.strip()]
        if best:
            lines.append("Most useful passages: " + ", ".join(f"S{i}" for i in best))
        if findings.gaps:
            lines.append("Not found: " + "; ".join(findings.gaps))
        sections.append("\n".join(lines))
    notes = (
        "Researcher notes: where each company's researcher found the best evidence. Read and cite the "
        "passages themselves; the notes are only a guide.\n\n" + "\n\n".join(sections)
        if sections
        else ""
    )
    return Merged(sources, chunks, [q for r in researchers for q in r.queries], notes, key_sources)
