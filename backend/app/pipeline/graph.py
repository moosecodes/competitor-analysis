"""LangGraph workflow.

v1: plan -> research -> review (loops back to research) -> draft -> verify
v2: plan -> research (one researcher agent per company, in parallel: app/pipeline/agents.py)
    -> draft -> verify

verify is the fact-check (app/pipeline/verify.py), on unless FACT_CHECK is off.

Each run gets its own in-memory vector store, so evidence for one company can never
leak into another company's report.
"""

import asyncio
import hashlib
import inspect
import logging
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any, Literal

from langchain_core.documents import Document
from langchain_core.vectorstores import InMemoryVectorStore
from langgraph.graph import END, START, StateGraph
from pydantic import BaseModel

from app.config import Settings
from app.pipeline import agents, prompts, scoring
from app.pipeline.errors import InvalidCompanyError, PipelineError, ServiceFailure, redact
from app.pipeline.evidence import EvidenceCache
from app.pipeline.services import Role, SearchHit, Services, T, Usage, openai_failure
from app.pipeline.state import AnalysisState, Chunk, GapReview, ResearchPlan
from app.pipeline.verify import fact_check, label
from app.schemas import ProgressEvent, Report, ReportDraft, RunStats, Source, Step, renumber_citations, slugify

log = logging.getLogger(__name__)

# Sync or async: the CLI prints, the worker writes to a Redis stream.
EventHandler = Callable[[ProgressEvent], Awaitable[None] | None]


MIN_RIVALS = 2  # fewer competitors than this in a draft, and it is asked once more


__all__ = ["InvalidCompanyError", "PipelineError", "run_analysis"]


class RunContext:
    """Per-run helpers shared by the nodes: settings, services, progress events and token usage."""

    def __init__(
        self,
        settings: Settings,
        services: Services,
        on_event: EventHandler | None,
        score_cache: scoring.ScoreCache | None = None,
        evidence: EvidenceCache | None = None,
        reuse_evidence: bool = False,
    ) -> None:
        self.settings = settings
        # Each company's research, kept for reports on its rivals (app/pipeline/evidence.py); a
        # rival's report starts from it (reuse_evidence)
        self.evidence = evidence
        self.reuse_evidence = reuse_evidence
        self.score_cache = score_cache  # companies' shared scores (app/pipeline/scoring.py)
        self.services = services
        self.usage = Usage()
        self.step: Step = "plan"  # the step running now, for error messages
        self.flags: list[Any] = []  # claims the fact-check didn't find backed as written (verify.Flag)
        self.checked: list[Any] = []  # the checker's verdict on every claim as first written (verify.Checked)
        self.own_site: dict[str, str] = {}  # source URL -> the compared company whose own website it is
        self._on_event = on_event

    async def emit(
        self, step: Step, status: Literal["started", "progress", "completed"], message: str, **data: Any
    ) -> None:
        if status == "started":
            self.step = step
        if self._on_event:
            result = self._on_event(ProgressEvent(step=step, status=status, message=message, data=data))
            if inspect.isawaitable(result):
                await result

    async def structured(
        self,
        schema: type[T],
        system: str,
        user: str,
        *,
        reasoning_effort: str | None = None,
        role: Role | None = None,
    ) -> T:
        """`role`: run on that role's own model, if it has one (WRITER_MODEL, FACT_CHECK_MODEL)."""
        llm = self.services.llm_for(role)
        value, usage = await llm.structured(schema, system, user, reasoning_effort=reasoning_effort)
        self.add_usage(usage)
        return value

    def add_usage(self, usage: Usage) -> None:
        self.usage.input_tokens += usage.input_tokens
        self.usage.output_tokens += usage.output_tokens


def _dedupe(queries: list[str], already_run: list[str], limit: int) -> list[str]:
    seen = {q.strip().lower() for q in already_run}
    result: list[str] = []
    for query in queries:
        key = query.strip().lower()
        if key and key not in seen:
            seen.add(key)
            result.append(query.strip())
    return result[:limit]


def build_graph(ctx: RunContext) -> Any:
    settings = ctx.settings
    today = date.today().isoformat()

    async def plan(state: AnalysisState) -> AnalysisState:
        website = state.get("website")
        if website:
            await ctx.emit("plan", "started", f"Reading {website} to identify the company")
            pages = _own_pages(await ctx.services.search.site(website), website)
            if not pages:
                await ctx.emit("plan", "completed", "Website not found", valid=False)
                reason = (
                    f"We couldn't find a website at {website}. Check the address, or use the company's main website."
                )
                return {"research_plan": _not_a_company(reason)}
            user = prompts.PLANNER_USER_WEBSITE.format(
                website=website,
                today=today,
                max_queries=settings.max_queries,
                pages="\n\n".join(f"{p.title}, {p.url}: {p.content[:800]}" for p in pages),
            )
        else:
            await ctx.emit("plan", "started", f"Identifying {state['company']} and its competitors")
            user = prompts.PLANNER_USER.format(company=state["company"], today=today, max_queries=settings.max_queries)
        chosen = state.get("chosen_competitors") or []
        if chosen:
            user += prompts.PLANNER_CHOSEN.format(competitors=", ".join(chosen))
        research_plan = await ctx.structured(ResearchPlan, prompts.PLANNER_SYSTEM, user)
        if not research_plan.is_valid_company:
            await ctx.emit("plan", "completed", "Company not recognized", valid=False)
            return {"research_plan": research_plan}
        if chosen:  # exactly the user's, whatever the planner listed: their names and websites first
            planned_names, planned_sites = research_plan.competitors, research_plan.competitor_websites
            names, sites = [], []
            for i, choice in enumerate(chosen):
                name, site = split_choice(choice)
                names.append(name or (planned_names[i] if i < len(planned_names) else site or choice))
                sites.append(site or (planned_sites[i] if i < len(planned_sites) else ""))
            research_plan.competitors, research_plan.competitor_websites = names, sites

        queries = _dedupe(research_plan.queries, [], settings.max_queries)
        await ctx.emit(
            "plan",
            "completed",
            f"{research_plan.canonical_name} · {research_plan.sector}",
            valid=True,
            company=research_plan.canonical_name,
            sector=research_plan.sector,
            competitors=research_plan.competitors,
            queries=queries,
        )
        return {
            "research_plan": research_plan,
            "pending_queries": queries,
            "executed_queries": [],
            "sources": [],
            "chunks": [],
            "research_rounds": 0,
        }

    async def research(state: AnalysisState) -> AnalysisState:
        queries = state["pending_queries"]
        round_number = state["research_rounds"] + 1
        await ctx.emit(
            "research", "started", f"Searching the web ({len(queries)} queries)", round=round_number, total=len(queries)
        )

        semaphore = asyncio.Semaphore(settings.search_concurrency)
        done = 0
        failures: list[Exception] = []

        async def run(query: str) -> tuple[str, list[Any]]:
            nonlocal done
            async with semaphore:
                try:
                    hits = await ctx.services.search.search(query)
                except Exception as exc:  # one failed query should not sink the run
                    hits = []
                    failures.append(exc)
                    await ctx.emit("research", "progress", f"Search failed: {query}", error=redact(str(exc), 300))
                done += 1
                await ctx.emit("research", "progress", query, completed=done, total=len(queries), results=len(hits))
                return query, hits

        results = await asyncio.gather(*(run(q) for q in queries))
        if queries and len(failures) == len(queries):
            raise _all_searches_failed(failures, round_number)

        sources = list(state["sources"])
        chunks = list(state["chunks"])
        source_ids = {s.url: s.id for s in sources}
        for query, hits in results:
            for hit in hits:
                if not hit.content.strip():
                    continue
                if hit.url not in source_ids:
                    source_ids[hit.url] = len(sources) + 1
                    sources.append(Source(id=source_ids[hit.url], title=hit.title, url=hit.url, domain=hit.domain))
                chunks.append(Chunk(source_id=source_ids[hit.url], query=query, text=hit.content.strip()))

        failed = f" ({len(failures)} of {len(queries)} searches failed)" if failures else ""
        await ctx.emit(
            "research",
            "completed",
            f"{len(sources)} sources collected{failed}",
            sources=len(sources),
            round=round_number,
            failed=len(failures),
        )
        return {
            "sources": sources,
            "chunks": chunks,
            "executed_queries": state["executed_queries"] + queries,
            "pending_queries": [],
            "research_rounds": round_number,
        }

    async def research_team(state: AnalysisState) -> AnalysisState:
        """v2: every company's researcher at once, then their pages merged into one source list."""
        research_plan = state["research_plan"]
        researchers = agents.team(research_plan, settings)
        sites = {r.name: state.get("website") if r.is_target else r.website for r in researchers}
        if ctx.evidence is not None and ctx.reuse_evidence:
            for r in researchers:
                try:
                    seed = await ctx.evidence.get(r.name, sites[r.name])
                except Exception:
                    log.exception("Couldn't read %s's earlier research", r.name)
                    seed = None
                if seed is not None:
                    agents.start_from(r, seed)
        budget = agents.SearchBudget(settings.max_searches)
        left = sum(max(0, r.budget - r.searches) for r in researchers)
        progress = {"done": 0, "total": min(settings.max_searches, left)}
        await ctx.emit(
            "research",
            "started",
            f"{len(researchers)} researchers working in parallel",
            agents=[r.name for r in researchers],
            total=progress["total"],
            round=1,
        )
        semaphore = asyncio.Semaphore(settings.search_concurrency)
        # A researcher still going at the deadline (a stalled call, a slow site) is stopped, so one
        # company can't run the whole report out of time; the report is written from the rest.
        limit = min(settings.research_seconds, settings.job_timeout_seconds / 2)
        running = {
            asyncio.ensure_future(
                agents.run_researcher(ctx, r, research_plan, state.get("website"), budget, semaphore, progress)
            ): r
            for r in researchers
        }
        try:
            done, late = await asyncio.wait(running, timeout=limit)
        finally:
            # Whatever happens here (the deadline, or the report itself cancelled during the wait),
            # no researcher outlives it: each still going is cancelled and waited for, so none keeps
            # calling the search or AI services for a report that's gone.
            unfinished = [t for t in running if not t.done()]
            for task in unfinished:
                task.cancel()
            await asyncio.gather(*unfinished, return_exceptions=True)
        for task in done:
            if not task.cancelled() and (exc := task.exception()) is not None:
                # run_researcher keeps its errors on the researcher; anything else is a bug: logged, not lost.
                log.error("A researcher failed unexpectedly", exc_info=exc)
        cut = [running[t] for t in late]
        for r in cut:
            r.cut_short = True
            r.error = TimeoutError(f"{r.name}'s research ran past {limit:.0f} s and was stopped")
            log.warning("%s's researcher was cut short after %.0f s", r.name, limit)
            await agents._finished(ctx, r)
        if cut and len(cut) == len(researchers):
            raise PipelineError(
                f"The research took longer than {limit:.0f} s and was stopped.",
                hint="The search or AI service is probably slow right now. Try again in a few minutes.",
                detail=f"No researcher finished within {limit:.0f} s.",
                step="research",
                kind="timeout",
            )

        failures = [f for r in researchers for f in r.failures]
        searches = sum(r.searches - r.reused for r in researchers)  # this run's own
        if searches and len(failures) == searches:
            raise _all_searches_failed(failures, 1)
        if all(r.error is not None for r in researchers):
            # Every researcher stopped (e.g. the model's quota is used up): say why, once. Not all
            # were cut short (that's raised above), so one of them has a reason of its own.
            raise next(r.error for r in researchers if r.error is not None and not r.cut_short)

        if ctx.evidence is not None:  # for reports on these companies' rivals; reused research isn't kept again
            for r in researchers:
                if r.error is None and r.searches > r.reused:
                    try:
                        await ctx.evidence.put(r, sites[r.name])
                    except Exception:
                        log.exception("Couldn't keep %s's research", r.name)
        merged = agents.merge(researchers)
        # What each company's researcher found, for scoring it on its own evidence. merge() lays
        # the passages out researcher by researcher, so each one's are the next len(hits).
        evidence: list[scoring.Evidence] = []
        offset = 0
        for researcher, best in zip(researchers, merged.key_sources, strict=True):
            mine = merged.chunks[offset : offset + len(researcher.hits)]
            offset += len(researcher.hits)
            mine = sorted(mine, key=lambda c: best.index(c.source_id) if c.source_id in best else len(best))
            texts = list(dict.fromkeys(c.text.strip() for c in mine if c.text.strip()))
            findings = researcher.findings
            evidence.append(
                scoring.Evidence(
                    name=researcher.name,
                    website=sites[researcher.name],
                    summary=findings.summary if findings else "",
                    facts=[f.text for f in findings.facts] if findings else [],
                    passages=texts[: scoring.PASSAGES_PER_COMPANY],
                )
            )
        failed = f" ({len(failures)} of {searches} searches failed)" if failures else ""
        await ctx.emit(
            "research",
            "completed",
            f"{len(merged.sources)} sources collected{failed}",
            sources=len(merged.sources),
            round=1,
            failed=len(failures),
            searches=searches,
        )
        return {
            "sources": merged.sources,
            "chunks": merged.chunks,
            "executed_queries": merged.queries,
            "pending_queries": [],
            "research_rounds": 1,
            "notes": merged.notes,
            "key_sources": merged.key_sources,
            "team_evidence": evidence,
            "cut_short": [r.name for r in cut],
        }

    async def score(state: AnalysisState) -> AnalysisState:
        """v2: every company scored on its own evidence, then all compared together; the same
        scores in every report that includes them (app/pipeline/scoring.py)."""
        research_plan = state["research_plan"]
        evidence = state.get("team_evidence") or []
        if not evidence:
            return {}
        await ctx.emit("score", "started", f"Scoring {len(evidence)} companies on a shared scale")

        async def progress(message: str) -> None:
            await ctx.emit("score", "progress", message)

        async def structured(schema: type[BaseModel], system: str, user: str) -> BaseModel:
            return await ctx.structured(schema, system, user)

        shared = await scoring.score_companies(
            structured, research_plan.sector, evidence, ctx.score_cache, on_progress=progress
        )
        await ctx.emit("score", "completed", f"{len(shared)} companies scored", companies=len(shared))
        return {"shared_scores": shared}

    async def review(state: AnalysisState) -> AnalysisState:
        research_plan = state["research_plan"]
        await ctx.emit("review", "started", "Checking the evidence for gaps")
        titles = {s.id: s.title for s in state["sources"]}
        evidence = "\n".join(f"- {titles[c.source_id]}: {c.text[:200]}" for c in state["chunks"])
        gap_review = await ctx.structured(
            GapReview,
            prompts.REVIEWER_SYSTEM,
            prompts.REVIEWER_USER.format(
                company=research_plan.canonical_name,
                sector=research_plan.sector,
                competitors=", ".join(research_plan.competitors),
                today=today,
                queries="\n".join(f"- {q}" for q in state["executed_queries"]),
                evidence=evidence,
                max_queries=settings.max_followup_queries,
            ),
        )
        follow_ups = (
            []
            if gap_review.sufficient
            else _dedupe(gap_review.follow_up_queries, state["executed_queries"], settings.max_followup_queries)
        )
        message = f"Filling {len(follow_ups)} gaps" if follow_ups else "Evidence is sufficient"
        await ctx.emit("review", "completed", message, missing_topics=gap_review.missing_topics, queries=follow_ups)
        return {"pending_queries": follow_ups}

    async def draft(state: AnalysisState) -> AnalysisState:
        research_plan = state["research_plan"]
        chunks = state["chunks"]
        if not chunks:
            searches = len(state["executed_queries"])
            raise PipelineError(
                f"The web searches found nothing usable about {research_plan.canonical_name}.",
                hint="Try the company's full legal name, or add its country or industry (for example "
                f'"{research_plan.canonical_name} {research_plan.sector}").',
                detail=f"{searches} searches ran in {state['research_rounds']} round(s) and returned no pages with "
                "readable text.",
                step="draft",
            )

        await ctx.emit("draft", "started", "Selecting the most relevant evidence")
        if settings.pipeline == "v2":
            selected = await _retrieve(
                ctx, research_plan, chunks, settings.team_context_chunks, first=state.get("key_sources", [])
            )
        else:
            selected = await _retrieve(ctx, research_plan, chunks, settings.max_context_chunks)
        await ctx.emit("draft", "progress", f"Writing the report from {len(selected)} passages", passages=len(selected))

        owners = _owners(state["sources"], research_plan, state.get("website"))
        context = _format_context(selected, state["sources"], owners)
        if state.get("notes"):
            context += "\n\n" + state["notes"]
        user = prompts.DRAFTER_USER.format(
            company=research_plan.canonical_name,
            sector=research_plan.sector,
            today=today,
            context=context,
        )
        chosen = state.get("chosen_competitors") or []
        if chosen:
            user += prompts.DRAFTER_CHOSEN.format(competitors=", ".join(chosen))
        shared = state.get("shared_scores") or {}
        if shared:
            user += prompts.DRAFTER_SCORES.format(scores=scoring.scores_for_writer(shared))
        report_draft = await ctx.structured(ReportDraft, prompts.DRAFTER_SYSTEM, user, role="writer")

        # A comparison with no one to compare against is useless (empty charts), so a draft
        # that left out the rivals gets one more try, naming the ones the planner found.
        found = _rival_count(report_draft, research_plan.canonical_name)
        wanted = min(MIN_RIVALS, len(chosen)) if chosen else MIN_RIVALS
        if found < wanted and research_plan.competitors:
            await ctx.emit(
                "draft", "progress", f"Only {found} competitor(s) profiled; asking for the rest", rivals=found
            )
            retry = await ctx.structured(
                ReportDraft,
                prompts.DRAFTER_SYSTEM,
                user
                + prompts.DRAFTER_MORE_RIVALS.format(
                    found=found,
                    company=research_plan.canonical_name,
                    competitors=", ".join(research_plan.competitors),
                ),
                role="writer",
            )
            # Keep whichever compares more; never fail the run over it.
            if _rival_count(retry, research_plan.canonical_name) > found:
                report_draft = retry
        # No more rivals than were chosen (or researched: MAX_RIVALS), whatever the writer added.
        _keep_rivals(report_draft, research_plan.canonical_name, len(chosen) if chosen else settings.max_rivals)
        # The shared scores, whatever the writer put: the same in every report.
        scoring.apply_scores(report_draft.companies, shared)
        await ctx.emit("draft", "completed", "Report drafted")
        return {"report_draft": report_draft, "selected": selected}

    async def verify(state: AnalysisState) -> AnalysisState:
        research_plan = state["research_plan"]
        draft = state["report_draft"]
        owners = _owners(state["sources"], research_plan, state.get("website"))
        # for the evals: which sources are a compared company's own website, by URL (ids are renumbered)
        ctx.own_site = {s.url: owners[s.id] for s in state["sources"] if s.id in owners}
        verification = await fact_check(
            ctx,
            draft,
            research_plan.canonical_name,
            state["chunks"],
            state["sources"],
            context=_format_context(state["selected"], state["sources"], owners),
            writer_chunks=state["selected"],
            owners=owners,
        )
        return {"report_draft": draft, "verification": verification}

    def after_plan(state: AnalysisState) -> str:
        return "research" if state["research_plan"].is_valid_company else END

    def after_research(state: AnalysisState) -> str:
        return "review" if state["research_rounds"] < settings.max_research_rounds else "draft"

    def after_review(state: AnalysisState) -> str:
        return "research" if state["pending_queries"] else "draft"

    graph = StateGraph(AnalysisState)
    graph.add_node("plan", plan)
    graph.add_node("draft", draft)
    if settings.pipeline == "v2":
        graph.add_node("research", research_team)
        graph.add_node("score", score)
    else:
        graph.add_node("research", research)
        graph.add_node("review", review)
    if settings.fact_check:
        graph.add_node("verify", verify)
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", after_plan, ["research", END])
    if settings.pipeline == "v2":
        graph.add_edge("research", "score")
        graph.add_edge("score", "draft")
    else:
        graph.add_conditional_edges("research", after_research, ["review", "draft"])
        graph.add_conditional_edges("review", after_review, ["research", "draft"])
    if settings.fact_check:
        graph.add_edge("draft", "verify")
        graph.add_edge("verify", END)
    else:
        graph.add_edge("draft", END)
    return graph.compile()


def _all_searches_failed(failures: list[Exception], round_number: int) -> PipelineError:
    """Every search in a round failed: stop now, saying why (usually one cause, such as a quota)."""
    prefix = f"All {len(failures)} web searches failed. "
    service = [f for f in failures if isinstance(f, ServiceFailure)]
    if service:
        # The most common cause, e.g. 12 x "out of credits".
        first = max(service, key=lambda f: sum(1 for g in service if g.reason == f.reason))
        return PipelineError.from_failure(first, step="research", prefix=prefix)
    first_error = failures[0]
    return PipelineError(
        prefix + "The search service returned errors.",
        hint="This is usually temporary. Try again in a few minutes.",
        detail=f"Round {round_number}, first error: {type(first_error).__name__}: {redact(str(first_error))}",
        step="research",
    )


async def _retrieve(
    ctx: RunContext,
    research_plan: ResearchPlan,
    chunks: list[Chunk],
    limit: int,
    first: list[list[int]] | None = None,
) -> list[Chunk]:
    """Pick the passages most relevant to each report section, using a vector store scoped to this run.

    `first` (v2): per researcher, the sources it relied on most. Up to half the passages go to
    those, a researcher at a time, so every company keeps its best evidence; the rest are the
    most relevant to each section, as in v1."""
    if len(chunks) <= limit:
        return chunks

    picked: list[int] = []
    by_source: dict[int, int] = {}
    for i, c in enumerate(chunks):
        by_source.setdefault(c.source_id, i)  # each source's first passage
    queues = [[by_source[s] for s in sources if s in by_source] for sources in (first or [])]
    while len(picked) < limit // 2 and any(queues):
        for queue in queues:
            while queue and queue[0] in picked:
                queue.pop(0)
            if queue and len(picked) < limit // 2:
                picked.append(queue.pop(0))

    store = InMemoryVectorStore(ctx.services.embeddings)
    await store.aadd_documents([Document(page_content=c.text, metadata={"index": i}) for i, c in enumerate(chunks)])
    name = research_plan.canonical_name
    section_queries = [
        f"{name} market share and competitive position",
        f"{name} products and services",
        f"{name} pricing and business model",
        f"{name} technology and innovation",
        f"{name} supply chain and operations",
        f"{name} customer sentiment and brand",
        f"{name} financial performance and recent strategy",
        f"{name} risks, regulation and threats",
        *(f"{competitor} compared with {name}" for competitor in research_plan.competitors),
    ]
    results = await asyncio.gather(*(store.asimilarity_search(q, k=ctx.settings.retrieval_k) for q in section_queries))
    # Interleave so every section gets its best passages before any section gets its fifth.
    selected: list[int] = list(picked)
    for rank in range(ctx.settings.retrieval_k):
        for docs in results:
            if rank < len(docs):
                index = docs[rank].metadata["index"]
                if index not in selected:
                    selected.append(index)
    return [chunks[i] for i in selected[:limit]]


def _format_context(chunks: list[Chunk], sources: list[Source], owners: dict[int, str] | None = None) -> str:
    by_id = {s.id: s for s in sources}
    grouped: dict[int, list[str]] = {}
    for chunk in chunks:
        grouped.setdefault(chunk.source_id, []).append(chunk.text)
    return "\n\n".join(
        label(by_id[source_id], owners) + "\n" + "\n".join(texts) for source_id, texts in sorted(grouped.items())
    )


def owner_of(domain: str, sites: dict[str, str]) -> str | None:
    """The company whose own website `domain` is on (its site or a subdomain), if any."""
    domain = domain.lower().removeprefix("www.")
    for name, site in sites.items():
        if domain == site or domain.endswith(f".{site}"):
            return name
    return None


def _sites(plan: ResearchPlan, target_website: str | None) -> dict[str, str]:
    """Each compared company's own website, from what's known (the request, the plan)."""
    sites: dict[str, str] = {}
    if target_website:
        sites[plan.canonical_name] = target_website.lower().removeprefix("www.")
    for rival in plan.competitors:
        if site := plan.website_of(rival):
            sites[rival] = site.lower().removeprefix("www.")
    return sites


def _owners(sources: list[Source], plan: ResearchPlan, target_website: str | None) -> dict[int, str]:
    """The sources on a compared company's own website, by id: that company describing itself."""
    sites = _sites(plan, target_website)
    return {s.id: name for s in sources if (name := owner_of(s.domain, sites))}


_INLINE_MARKER = re.compile(r"\s*\[S\d+\]")


def _strip_inline_markers(node: object) -> None:
    """Remove [S12]-style markers a model wrote into text despite the prompt.

    They would show as literal text and use pre-renumbering ids; citations belong in source_ids.
    """
    if isinstance(node, BaseModel):
        for field, value in node:
            if isinstance(value, str) and "[S" in value:
                setattr(node, field, _INLINE_MARKER.sub("", value).strip())
            else:
                _strip_inline_markers(value)
    elif isinstance(node, list):
        for item in node:
            _strip_inline_markers(item)


def _rival_count(draft: ReportDraft, company: str) -> int:
    """Competitors profiled in a draft (anything that isn't the target)."""
    return sum(1 for c in draft.companies if not c.is_target and c.name.casefold() != company.casefold())


_CHOICE = re.compile(r"^(.*?)\s*\(([^()]+)\)\s*$")


def split_choice(choice: str) -> tuple[str | None, str | None]:
    """A chosen competitor as typed: "AMD", "amd.com" or "AMD (amd.com)" -> (name, website)."""
    from app.websites import normalize_website

    text = " ".join(choice.split())
    match = _CHOICE.match(text)
    name, site = (match.group(1), match.group(2)) if match else (text, None)
    if site is None and "." in name and " " not in name:  # just a website
        name, site = "", name
    try:
        site = normalize_website(site) if site else None
    except ValueError:
        site = None
    return (name or None), site


def _core(name: str) -> str:
    words = re.sub(r"[^a-z0-9]+", " ", re.sub(r"\(.*?\)", " ", name.lower())).split()
    legal = {"inc", "corp", "corporation", "co", "ltd", "limited", "llc", "plc", "ag", "se", "sa", "the", "group"}
    return " ".join(w for w in words if w not in legal)


def _add_websites(draft: ReportDraft, plan: ResearchPlan, target_website: str | None) -> None:
    """Each company's website, from what's known (the request, the plan), never the writer's guess."""
    for company in draft.companies:
        company.website = None
        if company.is_target:
            company.website = target_website
            continue
        core = _core(company.name)
        for rival in plan.competitors:
            other = _core(rival)
            if core and other and (core == other or core.startswith(other) or other.startswith(core)):
                company.website = plan.website_of(rival)
                break


def _passages_of(chunks: list[Chunk], before: list[Source], after: list[Source]) -> list[tuple[int, str]]:
    """The passages from the sources the report cites, numbered as the report numbers them."""
    new_id = {s.url: s.id for s in after}
    old_url = {s.id: s.url for s in before}
    seen: set[tuple[int, str]] = set()
    passages = []
    for chunk in chunks:
        source = new_id.get(old_url.get(chunk.source_id, ""))
        text = chunk.text.strip()
        if source is not None and text and (source, text) not in seen:
            seen.add((source, text))
            passages.append((source, text))
    return passages


def _drop_uncited(draft: ReportDraft) -> int:
    """Removes every claim that cites nothing (after citations to unknown passages were dropped):
    key findings, strengths, weaknesses, SWOT entries, risks, recommendations and products. Returns how many."""
    removed = 0

    def keep(items: list[Any]) -> list[Any]:
        nonlocal removed
        cited = [i for i in items if i.source_ids]
        removed += len(items) - len(cited)
        return cited

    draft.key_findings = keep(draft.key_findings)
    for company in draft.companies:
        company.strengths = keep(company.strengths)
        company.weaknesses = keep(company.weaknesses)
    swot = draft.swot
    swot.strengths, swot.weaknesses = keep(swot.strengths), keep(swot.weaknesses)
    swot.opportunities, swot.threats = keep(swot.opportunities), keep(swot.threats)
    draft.risks = keep(draft.risks)
    draft.recommendations = keep(draft.recommendations)
    draft.products = keep(draft.products)
    return removed


def report_slug(company: str, competitors: list[str] | None = None) -> str:
    """The report's slug: the company's ("nvidia"), or for rivals the user chose, the company's with
    a short code for the choice ("nvidia-8c5j"). The code comes from the rivals, in any order, so
    the same choice always has the same address, and the address stays as short as the company's
    whatever was chosen (the report itself names the rivals)."""
    base = slugify(company) or "report-" + company.encode().hex()[:40]
    rivals = sorted(slugify(c) or c.encode().hex() for c in competitors or [])
    if not rivals:
        return base
    return f"{base}-{choice_code(rivals)}"


CODE_LENGTH = 4  # 36^4 codes: two choices for one company sharing one is vanishingly unlikely
_DIGITS = "0123456789abcdefghijklmnopqrstuvwxyz"


def choice_code(rivals: list[str]) -> str:
    """A short, stable code for a choice of rivals (slugs, sorted)."""
    n = int.from_bytes(hashlib.sha256("|".join(rivals).encode()).digest()[:8], "big")
    out = ""
    for _ in range(CODE_LENGTH):
        n, d = divmod(n, len(_DIGITS))
        out += _DIGITS[d]
    return out


def _keep_rivals(draft: ReportDraft, target: str, limit: int) -> None:
    """At most `limit` rivals in the draft, the target always kept."""
    kept, rivals = [], 0
    for company in draft.companies:
        if company.is_target or company.name.casefold() == target.casefold():
            kept.append(company)
        elif rivals < limit:
            kept.append(company)
            rivals += 1
    draft.companies = kept


def _own_pages(hits: list[SearchHit], website: str) -> list[SearchHit]:
    """Only pages on the website itself (or its subdomains), with something on them."""

    def on_site(hit: SearchHit) -> bool:
        domain = hit.domain.lower().split(":")[0]
        return domain == website or domain.endswith(f".{website}")

    return [h for h in hits if h.content.strip() and on_site(h)]


def _not_a_company(reason: str) -> ResearchPlan:
    return ResearchPlan(is_valid_company=False, reason=reason, canonical_name="", sector="", competitors=[], queries=[])


def _target_first(draft: ReportDraft, company: str) -> None:
    if not any(c.is_target for c in draft.companies) and draft.companies:
        match = next((c for c in draft.companies if c.name.lower() == company.lower()), draft.companies[0])
        match.is_target = True
    draft.companies.sort(key=lambda c: not c.is_target)


async def run_analysis(
    company: str,
    settings: Settings,
    services: Services,
    on_event: EventHandler | None = None,
    website: str | None = None,
    competitors: list[str] | None = None,
    usual: bool = False,
    score_cache: scoring.ScoreCache | None = None,
    evidence: EvidenceCache | None = None,
    reuse_evidence: bool = False,
) -> Report:
    """`website`: the company's official website ("nvidia.com", from app/websites.py), which
    identifies it; `company` is then just what to call the run until the planner names it.
    `competitors`: the rivals the user chose; the report compares exactly these (else the
    planner chooses). Such a report has a slug of its own ("nvidia-8c5j", report_slug), so it never
    takes the place of the company's usual report. `usual`: the competitors are the suggestion
    the person kept (app/competitors.py), so it is the company's usual report, with its slug.
    `score_cache`: the companies' shared scores (app/pipeline/scoring.py); none: scored afresh.
    `evidence`: each company's research is kept there; with `reuse_evidence` (a rival's report),
    each researcher starts from what's kept on its company (app/pipeline/evidence.py)."""
    company = company.strip() or (website or "")
    if not company:
        raise InvalidCompanyError("Enter a company name.")

    if competitors and len(competitors) > settings.max_rivals:
        # More rivals were chosen than a usual report has (Enterprise): one researcher each, and
        # a report-wide search ceiling that grows with them.
        settings = settings.model_copy(
            update={
                "max_rivals": len(competitors),
                "max_searches": max(
                    settings.max_searches, settings.target_searches + len(competitors) * settings.rival_searches
                ),
            }
        )
    started = time.perf_counter()
    ctx = RunContext(settings, services, on_event, score_cache, evidence, reuse_evidence)
    try:
        start: AnalysisState = {"company": company, "website": website} if website else {"company": company}
        if competitors:
            start["chosen_competitors"] = list(competitors)
        final: AnalysisState = await build_graph(ctx).ainvoke(start)
    except PipelineError as exc:
        exc.step = exc.step or ctx.step
        raise
    except ServiceFailure as exc:
        raise PipelineError.from_failure(exc, step=ctx.step) from exc
    except Exception as exc:
        failure = openai_failure(exc)  # e.g. the embeddings call, which isn't wrapped
        if failure is None:
            exc.add_note(f"step: {ctx.step}")
            raise
        raise PipelineError.from_failure(failure, step=ctx.step) from exc

    research_plan = final["research_plan"]
    if not research_plan.is_valid_company:
        raise InvalidCompanyError(research_plan.reason or f"'{company}' is not a recognizable company.")

    draft = final["report_draft"]
    _strip_inline_markers(draft)
    _target_first(draft, research_plan.canonical_name)
    _add_websites(draft, research_plan, website)
    cited_sources = renumber_citations(draft, final["sources"])
    # Structured data with figures stays in the report even when no claim cites it: "By the
    # Numbers" shows it, numbered after the cited sources.
    cited_urls = {s.url for s in cited_sources}
    extra = [s for s in final["sources"] if s.data and s.data.rows and s.url not in cited_urls]
    cited_sources += [s.model_copy(update={"id": len(cited_sources) + n}) for n, s in enumerate(extra, start=1)]
    _drop_uncited(draft)  # every claim in a report cites a source: what doesn't isn't kept
    sites = _sites(research_plan, website)
    for source in cited_sources:  # a company's own pages, labelled as such for the reader
        source.owner = owner_of(source.domain, sites)
    passages = _passages_of(final["chunks"], final["sources"], cited_sources)

    report = Report(
        **draft.model_dump(),
        slug=report_slug(
            research_plan.canonical_name
            if slugify(research_plan.canonical_name)
            else website or research_plan.canonical_name,
            research_plan.competitors if competitors and not usual else None,
        ),
        company=research_plan.canonical_name,
        chosen_competitors=list(research_plan.competitors) if competitors and not usual else None,
        website=website,
        sector=research_plan.sector,
        generated_at=datetime.now(UTC),
        sources=cited_sources,
        stats=RunStats(
            model=services.llm.model_name,
            research_rounds=final["research_rounds"],
            queries=final["executed_queries"],
            duration_seconds=round(time.perf_counter() - started, 1),
            input_tokens=ctx.usage.input_tokens,
            output_tokens=ctx.usage.output_tokens,
            verification=final.get("verification"),
            pipeline=settings.pipeline,
            role_models={r: m for r, m in services.models().items() if r in ("writer", "fact_check")} or None,
            cut_short=final.get("cut_short") or None,
        ),
    )
    report._passages = passages
    report._flags = ctx.flags
    report._checked = ctx.checked
    report._own_site = ctx.own_site
    return report
