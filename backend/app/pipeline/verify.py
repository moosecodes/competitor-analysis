"""The fact-check: a checker agent judges every cited claim in a draft against the passages it
cites; the writer gets one chance to correct the claims that aren't backed; whatever is still
unsupported after that is removed.

What counts as a claim: anything in the draft that carries citations (key findings, company
strengths and weaknesses, SWOT entries, risks and recommendations). Prose without citations
(the summary, overviews, profiles' descriptions, scores) isn't checked.

A failed checker call leaves its claims unchecked, and kept, rather than failing a report
that is otherwise finished; a failed reviser call leaves the flagged claims uncorrected, so
they are removed.
"""

import asyncio
import logging
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.pipeline import prompts
from app.pipeline.state import Chunk, ClaimCheck, ClaimFix, ClaimVerdict, Revision
from app.schemas import CitedPoint, ProductLine, Recommendation, ReportDraft, Risk, Source, Verification

if TYPE_CHECKING:
    from app.pipeline.graph import RunContext

log = logging.getLogger(__name__)

CHECK_CONCURRENCY = 4  # checker calls at once
# Of each cited source's text, shown to the checker: the passages the writer saw first, then the
# rest. At 2,000 a third of sources were cut short, so claims written from the end of a passage
# were judged against text that didn't contain them.
PASSAGE_CHARS = 6000


@dataclass
class Flag:
    """A claim the checker didn't find backed, and what became of it: for the evals (evals/run.py),
    on the run's context, never in the report."""

    where: str
    claim: str
    problem: str
    note: str
    outcome: str = "removed"  # or "corrected"


@dataclass
class Claim:
    id: int
    where: str  # e.g. "Key finding", "AMD weakness", for the prompts
    item: CitedPoint | Risk | Recommendation | ProductLine
    owner: list  # type: ignore[type-arg]  # the list in the draft that holds it

    @property
    def text(self) -> str:
        """What the claim says: a point's text; a risk's or recommendation's title and explanation."""
        if isinstance(self.item, CitedPoint):
            return self.item.text
        if isinstance(self.item, ProductLine):
            return f"{self.item.name}: {self.item.description} Sales: {self.item.sales}"
        detail = self.item.description if isinstance(self.item, Risk) else self.item.rationale
        return f"{self.item.title}: {detail}"

    def rewrite(self, fix: ClaimFix, known: set[int]) -> bool:
        """Applies a rewrite; False if it has nothing to say or nothing to cite (so it can't stand)."""
        text = fix.text.strip()
        ids = [i for i in dict.fromkeys(fix.source_ids) if i in known]
        if fix.action != "rewrite" or not text or not ids:
            return False
        if isinstance(self.item, ProductLine):  # a row of figures: rewritten, it'd lose its shape; it goes
            return False
        if isinstance(self.item, CitedPoint):
            self.item.text = text
        elif isinstance(self.item, Risk):
            self.item.description = text
        else:
            self.item.rationale = text
        self.item.source_ids = ids
        return True

    def remove(self) -> None:
        self.owner[:] = [x for x in self.owner if x is not self.item]


def collect_claims(draft: ReportDraft, known: set[int]) -> list[Claim]:
    """Every item in the draft that cites at least one real passage, in reading order.

    Citations to passages that don't exist are dropped first: they can't back anything."""
    claims: list[Claim] = []
    seen: set[int] = set()

    def add(where: str, owner: list[CitedPoint] | list[Risk] | list[Recommendation] | list[ProductLine]) -> None:
        for item in owner:
            if id(item) in seen:
                continue
            seen.add(id(item))
            item.source_ids = [i for i in item.source_ids if i in known]
            if item.source_ids:
                claims.append(Claim(id=len(claims) + 1, where=where, item=item, owner=owner))

    add("Key finding", draft.key_findings)
    for company in draft.companies:
        add(f"{company.name} strength", company.strengths)
        add(f"{company.name} weakness", company.weaknesses)
    add("SWOT strength", draft.swot.strengths)
    add("SWOT weakness", draft.swot.weaknesses)
    add("SWOT opportunity", draft.swot.opportunities)
    add("SWOT threat", draft.swot.threats)
    add("Risk", draft.risks)
    add("Recommendation", draft.recommendations)
    add("Product", draft.products)
    return claims


def _passages(
    source_ids: set[int], chunks: list[Chunk], sources: list[Source], first: list[Chunk] | None = None
) -> str:
    """Each cited source's text: the passages in `first` (the writer's) before its others, each once."""
    by_id = {s.id: s for s in sources}
    texts: dict[int, list[str]] = {}
    for chunk in [*(first or []), *chunks]:
        if chunk.source_id in source_ids and chunk.text not in texts.get(chunk.source_id, []):
            texts.setdefault(chunk.source_id, []).append(chunk.text)
    return "\n\n".join(
        f"[S{sid}] {by_id[sid].title} ({by_id[sid].domain})\n" + "\n".join(texts[sid])[:PASSAGE_CHARS]
        for sid in sorted(texts)
    )


def _claim_lines(claims: list[Claim], notes: dict[int, str] | None = None) -> str:
    lines = []
    for c in claims:
        cites = ", ".join(f"S{i}" for i in c.item.source_ids)
        line = f"[C{c.id}] {c.where}, cites {cites}\n{c.text}"
        if notes is not None:
            line += f"\nFact-checker: {notes.get(c.id) or 'Not supported by the passages it cites.'}"
        lines.append(line)
    return "\n\n".join(lines)


async def check(
    ctx: "RunContext",
    claims: list[Claim],
    chunks: list[Chunk],
    sources: list[Source],
    first: list[Chunk] | None = None,
) -> dict[int, ClaimVerdict]:
    """Verdicts by claim id; claims whose batch failed, or that the checker skipped, have none."""
    size = max(1, ctx.settings.fact_check_batch_size)
    batches = [claims[i : i + size] for i in range(0, len(claims), size)]
    semaphore = asyncio.Semaphore(CHECK_CONCURRENCY)
    verdicts: dict[int, ClaimVerdict] = {}
    done = 0

    async def run(batch: list[Claim]) -> None:
        nonlocal done
        cited = {i for c in batch for i in c.item.source_ids}
        user = prompts.VERIFIER_USER.format(
            passages=_passages(cited, chunks, sources, first), claims=_claim_lines(batch)
        )
        async with semaphore:
            try:
                result = await ctx.structured(
                    ClaimCheck,
                    prompts.VERIFIER_SYSTEM,
                    user,
                    # Only for a reasoning model (one with LLM_REASONING_EFFORT set); others refuse it.
                    reasoning_effort=ctx.settings.fact_check_reasoning_effort
                    if ctx.settings.llm_reasoning_effort
                    else None,
                    role="fact_check",  # FACT_CHECK_MODEL, if set
                )
            except Exception:  # a failed check leaves these claims unchecked; the report still stands
                log.warning("Fact-check of %d claims failed", len(batch), exc_info=True)
                result = ClaimCheck(verdicts=[])
        ids = {c.id for c in batch}
        for verdict in result.verdicts:
            if verdict.claim in ids:
                verdicts.setdefault(verdict.claim, verdict)
        done += len(batch)
        await ctx.emit("verify", "progress", f"Checked {done} of {len(claims)} claims", checked=done, total=len(claims))

    await asyncio.gather(*(run(b) for b in batches))
    return verdicts


async def revise(
    ctx: "RunContext", company: str, flagged: list[Claim], notes: dict[int, str], context: str
) -> dict[int, ClaimFix]:
    """The writer's fixes for the flagged claims, by claim id; none if the call failed."""
    user = prompts.REVISER_USER.format(company=company, context=context, claims=_claim_lines(flagged, notes))
    try:
        revision = await ctx.structured(Revision, prompts.REVISER_SYSTEM, user, role="writer")
    except Exception:  # nothing gets corrected, so the flagged claims are removed
        log.warning("Revising %d flagged claims failed", len(flagged), exc_info=True)
        return {}
    return {fix.claim: fix for fix in revision.fixes}


async def fact_check(
    ctx: "RunContext",
    draft: ReportDraft,
    company: str,
    chunks: list[Chunk],
    sources: list[Source],
    context: str,
    writer_chunks: list[Chunk] | None = None,
) -> Verification:
    """Checks, corrects and prunes `draft` in place; returns what happened. `writer_chunks`: the
    passages the writer was given, shown to the checker first for each source they come from.
    The claims not backed as written go on `ctx.flags`, with what became of them."""
    known = {s.id for s in sources}
    claims = collect_claims(draft, known)
    await ctx.emit("verify", "started", f"Fact-checking {len(claims)} claims against their sources", total=len(claims))
    verdicts = await check(ctx, claims, chunks, sources, writer_chunks)

    flagged = [c for c in claims if c.id in verdicts and not verdicts[c.id].supported]
    flags = {
        c.id: Flag(c.where, c.text, verdicts[c.id].problem, verdicts[c.id].note) for c in flagged
    }  # before any rewrite changes the text
    supported = sum(1 for c in claims if c.id in verdicts and verdicts[c.id].supported)
    corrected = removed = 0
    if flagged:
        await ctx.emit(
            "verify",
            "progress",
            f"{len(flagged)} not backed by their sources; asking the writer to fix them",
            flagged=len(flagged),
        )
        fixes = await revise(ctx, company, flagged, {c.id: verdicts[c.id].note for c in flagged}, context)
        rewritten = [c for c in flagged if c.id in fixes and c.rewrite(fixes[c.id], known)]
        kept = {c.id for c in rewritten}
        for claim in flagged:
            if claim.id not in kept:
                claim.remove()
                removed += 1
        if rewritten:
            await ctx.emit("verify", "progress", f"Re-checking {len(rewritten)} corrected claims")
            again = await check(ctx, rewritten, chunks, sources, writer_chunks)
            for claim in rewritten:
                if claim.id in again and again[claim.id].supported:
                    corrected += 1
                    flags[claim.id].outcome = "corrected"
                else:  # still not backed (or couldn't be confirmed): it goes
                    claim.remove()
                    removed += 1

    result = Verification(
        checked=len(verdicts),
        supported=supported,
        corrected=corrected,
        removed=removed,
        unchecked=len(claims) - len(verdicts),
    )
    ctx.flags = list(flags.values())
    if flags:
        kinds: dict[str, int] = {}
        for flag in ctx.flags:
            kinds[flag.problem] = kinds.get(flag.problem, 0) + 1
        log.info("Fact-check for %s: not backed as written: %s", company, kinds)
    await ctx.emit(
        "verify",
        "completed",
        _summary(result),
        **result.model_dump(),
    )
    return result


def _summary(v: Verification) -> str:
    if not v.checked:
        return "No cited claims to check" if not v.unchecked else "The fact-check couldn't run"
    parts = [f"{v.supported} of {v.checked} claims backed as written"]
    if v.corrected:
        parts.append(f"{v.corrected} corrected")
    if v.removed:
        parts.append(f"{v.removed} removed")
    return ", ".join(parts)


__all__ = ["Claim", "collect_claims", "fact_check"]
