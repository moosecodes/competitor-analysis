"""The fact-check: a checker agent judges every cited claim in a draft against the passages it
cites; a second checker on a stronger model (SECOND_CHECK_MODEL) judges again every claim the
first passed; the writer gets one chance to correct the claims either didn't find backed;
whatever is still unsupported after that is removed. Then the uncited prose (headline, summary,
sector overview, conclusion, company descriptions) is checked against the claims that remain
and the scores, and any part that says more is rewritten to say only what they back
(`check_prose`).

What counts as a claim: anything in the draft that carries citations (key findings, company
strengths and weaknesses, SWOT entries, risks, recommendations and products). Passages from a
compared company's own website are labelled as such for the checker: a self-description stated
as fact is overstated.

With VERIFIER_MODE (app/config.py) a trained verifier (ml/, docs/VERIFIER.md) scores every claim
first: under "cascade", claims it is confident are backed skip the first LLM checker (the second
still checks them); under "veto", a claim the LLM checkers passed that it is confident isn't
backed goes to the writer like any other flagged claim. If it fails, the LLM checks run as usual.

A failed checker call is tried once more; if it fails again its claims are left unchecked, and
kept (counted, and told to the reader), rather than failing a report that is otherwise
finished. A failed reviser call leaves the flagged claims uncorrected, so they are removed. A
failed prose check leaves the prose as written (counted too).
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from app.pipeline import prompts
from app.pipeline.state import Chunk, ClaimCheck, ClaimFix, ClaimVerdict, ProseCheck, ProseVerdict, Revision
from app.schemas import CitedPoint, ProductLine, Recommendation, ReportDraft, Risk, Source, Verification

if TYPE_CHECKING:
    from app.pipeline.graph import RunContext
    from app.pipeline.services import Role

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
class Checked:
    """The checker's verdict on one claim as the writer first wrote it: for the evals, which grade
    the checker as a classifier against the independent judge (evals/run.py). Never in the report."""

    where: str
    claim: str
    urls: list[str]  # of the sources it cites (ids are renumbered after the check)
    first: bool  # the first checker found it backed
    backed: bool  # the final verdict: the first checker's, overruled by the second's "no"
    second: bool | None = None  # the second checker's verdict, when it ran on it (only on what the first passed)
    outcome: str = "as_written"  # or "corrected", "removed"
    final_claim: str | None = None  # a corrected claim's new text
    final_urls: list[str] | None = None  # and what it cites now
    recheck: bool | None = None  # a correction's recheck verdict
    verifier: float | None = None  # the trained verifier's P(unsupported), with VERIFIER_MODE
    verifier_action: str | None = None  # "skipped_first" (cascade) or "vetoed" (veto)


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


Owner = list[CitedPoint] | list[Risk] | list[Recommendation] | list[ProductLine]


def _lists(draft: ReportDraft) -> list[tuple[str, Owner]]:
    """The draft's lists of cited items, in reading order, with what each item is."""
    lists: list[tuple[str, Owner]] = [("Key finding", draft.key_findings)]
    for company in draft.companies:
        lists += [(f"{company.name} strength", company.strengths), (f"{company.name} weakness", company.weaknesses)]
    lists += [
        ("SWOT strength", draft.swot.strengths),
        ("SWOT weakness", draft.swot.weaknesses),
        ("SWOT opportunity", draft.swot.opportunities),
        ("SWOT threat", draft.swot.threats),
        ("Risk", draft.risks),
        ("Recommendation", draft.recommendations),
        ("Product", draft.products),
    ]
    return lists


def collect_claims(draft: ReportDraft, known: set[int]) -> list[Claim]:
    """Every item in the draft that cites at least one real passage, in reading order.

    Citations to passages that don't exist are dropped first: they can't back anything."""
    claims: list[Claim] = []
    seen: set[int] = set()
    for where, owner in _lists(draft):
        for item in owner:
            if id(item) in seen:
                continue
            seen.add(id(item))
            item.source_ids = [i for i in item.source_ids if i in known]
            if item.source_ids:
                claims.append(Claim(id=len(claims) + 1, where=where, item=item, owner=owner))
    return claims


def cited_claims(draft: ReportDraft) -> list[Claim]:
    """Every item in the draft that cites anything, as it stands: changes nothing."""
    claims: list[Claim] = []
    seen: set[int] = set()
    for where, owner in _lists(draft):
        for item in owner:
            if id(item) not in seen and item.source_ids:
                seen.add(id(item))
                claims.append(Claim(id=len(claims) + 1, where=where, item=item, owner=owner))
    return claims


def label(source: Source, owners: dict[int, str] | None = None) -> str:
    """A passage's header: "[S3] Title (domain)", and whose own website it is, if a compared company's."""
    owner = (owners or {}).get(source.id)
    return f"[S{source.id}] {source.title} ({source.domain}" + (f"; {owner}'s own website)" if owner else ")")


def _source_texts(source_ids: set[int], chunks: list[Chunk], first: list[Chunk] | None = None) -> dict[int, list[str]]:
    texts: dict[int, list[str]] = {}
    for chunk in [*(first or []), *chunks]:
        if chunk.source_id in source_ids and chunk.text not in texts.get(chunk.source_id, []):
            texts.setdefault(chunk.source_id, []).append(chunk.text)
    return texts


def cited_passages(claim: "Claim", chunks: list[Chunk], first: list[Chunk] | None = None) -> list[str]:
    """What a trained verifier reads for a claim: each cited source's text as a passage of its
    own, cut as the checker's is, without the headers: as its training examples were
    (evals/dataset.py keeps one passage a cited URL), so serving windows them the same way."""
    texts = _source_texts(set(claim.item.source_ids), chunks, first)
    return ["\n".join(texts[sid])[:PASSAGE_CHARS] for sid in sorted(texts)]


def cited_text(claim: "Claim", chunks: list[Chunk], first: list[Chunk] | None = None) -> str:
    """The cited passages as one text (for reading; the verifier gets them apart)."""
    return "\n\n".join(cited_passages(claim, chunks, first))


async def verifier_scores(
    ctx: "RunContext", claims: list["Claim"], chunks: list[Chunk], first: list[Chunk] | None = None
) -> dict[int, float]:
    """The trained verifier's P(unsupported) by claim id; none without VERIFIER_MODE, or if it
    fails (then the LLM checks run as they would without it)."""
    verifier = ctx.services.verifier
    if ctx.settings.verifier_mode == "llm" or verifier is None or not claims:
        return {}
    try:
        scores = await asyncio.to_thread(
            verifier.unsupported, [(c.text, cited_passages(c, chunks, first)) for c in claims]
        )
    except Exception:
        log.warning("The trained verifier failed; the LLM checks run without it", exc_info=True)
        return {}
    return {c.id: float(s) for c, s in zip(claims, scores, strict=True)}


def _passages(
    source_ids: set[int],
    chunks: list[Chunk],
    sources: list[Source],
    first: list[Chunk] | None = None,
    owners: dict[int, str] | None = None,
) -> str:
    """Each cited source's text: the passages in `first` (the writer's) before its others, each once."""
    by_id = {s.id: s for s in sources}
    texts = _source_texts(source_ids, chunks, first)
    return "\n\n".join(
        label(by_id[sid], owners) + "\n" + "\n".join(texts[sid])[:PASSAGE_CHARS] for sid in sorted(texts)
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
    owners: dict[int, str] | None = None,
    second: bool = False,
) -> dict[int, ClaimVerdict]:
    """Verdicts by claim id; claims whose batch failed twice, or that the checker skipped, have
    none. `second`: the second check, on SECOND_CHECK_MODEL."""
    size = max(1, ctx.settings.fact_check_batch_size)
    batches = [claims[i : i + size] for i in range(0, len(claims), size)]
    semaphore = asyncio.Semaphore(CHECK_CONCURRENCY)
    verdicts: dict[int, ClaimVerdict] = {}
    done = 0  # claims whose batch has been processed, with or without verdicts

    async def run(batch: list[Claim]) -> None:
        nonlocal done
        cited = {i for c in batch for i in c.item.source_ids}
        user = prompts.VERIFIER_USER.format(
            passages=_passages(cited, chunks, sources, first, owners), claims=_claim_lines(batch)
        )
        result = ClaimCheck(verdicts=[])
        async with semaphore:
            for attempt in (1, 2):  # once more on a failure: an unchecked claim is one the reader can't trust
                try:
                    value = await ctx.structured(
                        ClaimCheck,
                        prompts.VERIFIER_SYSTEM,
                        user,
                        # Only for a reasoning model (one with LLM_REASONING_EFFORT set); others refuse it.
                        reasoning_effort=ctx.settings.fact_check_reasoning_effort
                        if ctx.settings.llm_reasoning_effort and not second
                        else None,
                        role="second_check" if second else "fact_check",  # its own model, if set
                    )
                    assert isinstance(value, ClaimCheck)
                    result = value
                    break
                except Exception:  # twice: these claims stay unchecked; the report still stands
                    log.warning("Fact-check of %d claims failed (attempt %d)", len(batch), attempt, exc_info=True)
        ids = {c.id for c in batch}
        for verdict in result.verdicts:
            if verdict.claim in ids:
                verdicts.setdefault(verdict.claim, verdict)
        done += len(batch)
        # Processed and verified apart: a failed batch is processed but its claims stay
        # unchecked, so "verified" is what the final report's checked count will add up to.
        unverified = done - len(verdicts)
        message = f"Checked {len(verdicts)} of {len(claims)} claims" + (
            f" ({unverified} couldn't be checked)" if unverified else ""
        )
        await ctx.emit("verify", "progress", message, processed=done, checked=len(verdicts), total=len(claims))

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


def _second_check_on(ctx: "RunContext") -> bool:
    """A second check runs when SECOND_CHECK_MODEL gives it a model of its own."""
    return bool(ctx.settings.second_check_model) and "second_check" in ctx.services.roles


async def fact_check(
    ctx: "RunContext",
    draft: ReportDraft,
    company: str,
    chunks: list[Chunk],
    sources: list[Source],
    context: str,
    writer_chunks: list[Chunk] | None = None,
    owners: dict[int, str] | None = None,
) -> Verification:
    """Checks, corrects and prunes `draft` in place; returns what happened. `writer_chunks`: the
    passages the writer was given, shown to the checker first for each source they come from.
    `owners`: the sources on a compared company's own website, by id. The claims not backed as
    written go on `ctx.flags`, with what became of them."""
    known = {s.id for s in sources}
    claims = collect_claims(draft, known)
    await ctx.emit("verify", "started", f"Fact-checking {len(claims)} claims against their sources", total=len(claims))
    scores = await verifier_scores(ctx, claims, chunks, writer_chunks)
    skipped: set[int] = set()
    if ctx.settings.verifier_mode == "cascade" and scores and ctx.services.verifier is not None:
        bar = ctx.services.verifier.skip_below
        skipped = {c.id for c in claims if c.id in scores and scores[c.id] < bar}
        if skipped:
            await ctx.emit(
                "verify", "progress", f"{len(skipped)} claims backed by the trained verifier; checking the rest"
            )
    verdicts = await check(ctx, [c for c in claims if c.id not in skipped], chunks, sources, writer_chunks, owners)
    for claim_id in skipped:  # passed, as the first checker would; the second still checks them
        verdicts[claim_id] = ClaimVerdict(claim=claim_id, supported=True, note="")
    first = {claim_id: v.supported for claim_id, v in verdicts.items()}

    # The second check: every claim the first passed, judged again by a stronger model. Where
    # it disagrees, its verdict stands (the claim goes to the writer like any other).
    double_checked = 0
    second_verdicts: dict[int, bool] = {}
    if _second_check_on(ctx):
        passed = [c for c in claims if c.id in verdicts and verdicts[c.id].supported]
        if passed:
            await ctx.emit("verify", "progress", f"Checking the {len(passed)} backed claims again with a second model")
            again = await check(ctx, passed, chunks, sources, writer_chunks, owners, second=True)
            double_checked = len(again)
            second_verdicts = {claim_id: v.supported for claim_id, v in again.items()}
            for claim_id, verdict in again.items():
                if not verdict.supported:
                    verdicts[claim_id] = verdict

    # The veto: a claim every LLM check passed that the trained verifier is confident isn't backed
    vetoed: set[int] = set()
    if ctx.settings.verifier_mode == "veto" and scores and ctx.services.verifier is not None:
        bar = ctx.services.verifier.veto_above
        for c in claims:
            if c.id in verdicts and verdicts[c.id].supported and scores.get(c.id, 0.0) >= bar:
                verdicts[c.id] = ClaimVerdict(
                    claim=c.id,
                    supported=False,
                    problem="not_in_passages",
                    note="A trained verifier found the cited passages unlikely to back this claim.",
                )
                vetoed.add(c.id)

    flagged = [c for c in claims if c.id in verdicts and not verdicts[c.id].supported]
    flags = {
        c.id: Flag(c.where, c.text, verdicts[c.id].problem, verdicts[c.id].note) for c in flagged
    }  # before any rewrite changes the text
    url_of = {s.id: s.url for s in sources}
    checked = {
        c.id: Checked(
            c.where,
            c.text,
            [url_of[i] for i in c.item.source_ids if i in url_of],
            first[c.id],
            verdicts[c.id].supported,
            second=second_verdicts.get(c.id),
            verifier=scores.get(c.id),
            verifier_action="skipped_first" if c.id in skipped else "vetoed" if c.id in vetoed else None,
        )
        for c in claims
        if c.id in verdicts
    }  # before any rewrite: what the writer first wrote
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
            # the stricter checker, when there is one: a correction must satisfy it too
            again = await check(ctx, rewritten, chunks, sources, writer_chunks, owners, second=_second_check_on(ctx))
            for claim in rewritten:
                lineage = checked.get(claim.id)
                if lineage is not None:  # for the evals: what it became, and the recheck's verdict
                    lineage.final_claim = claim.text
                    lineage.final_urls = [url_of[i] for i in claim.item.source_ids if i in url_of]
                    lineage.recheck = again[claim.id].supported if claim.id in again else None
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
        double_checked=double_checked,
        verifier_skipped=len(skipped),
        verifier_vetoed=len(vetoed),
    )
    for claim_id, flag in flags.items():
        if claim_id in checked:
            checked[claim_id].outcome = flag.outcome
    ctx.flags = list(flags.values())
    ctx.checked = list(checked.values())
    if flags:
        kinds: dict[str, int] = {}
        for flag in ctx.flags:
            kinds[flag.problem] = kinds.get(flag.problem, 0) + 1
        log.info("Fact-check for %s: not backed as written: %s", company, kinds)

    await check_prose(ctx, draft, company, result)
    await ctx.emit(
        "verify",
        "completed",
        _summary(result),
        **result.model_dump(),
    )
    return result


def prose_parts(draft: ReportDraft) -> list[tuple[str, str, Callable[[str], None]]]:
    """The draft's uncited text, as (what it is, its text, how to replace it)."""
    parts: list[tuple[str, str, Callable[[str], None]]] = []

    def field(name: str, label: str) -> None:
        if getattr(draft, name).strip():
            parts.append((label, getattr(draft, name), lambda text: setattr(draft, name, text)))

    field("headline", "Headline (one sentence)")
    field("executive_summary", "Executive summary")
    field("sector_overview", "Sector overview")
    field("conclusion", "Conclusion")
    for company in draft.companies:
        if company.description.strip():
            parts.append(
                (
                    f"{company.name}: description",
                    company.description,
                    lambda text, c=company: setattr(c, "description", text),  # type: ignore[misc]
                )
            )
    return parts


def _scores_text(draft: ReportDraft) -> str:
    return (
        "\n".join(
            f"- {c.name}: " + ", ".join(f"{s.dimension} {s.score}" for s in c.scores)
            for c in draft.companies
            if c.scores
        )
        or "None."
    )


async def check_prose(ctx: "RunContext", draft: ReportDraft, company: str, result: Verification) -> None:
    """Checks the draft's uncited text against the claims left after the fact-check and the
    scores, and rewrites in place each part that says more than they back. Counts on `result`."""
    parts = prose_parts(draft)
    if not parts:
        return
    claims = cited_claims(draft)  # what's left after the fact-check
    claim_lines = "\n".join(f"- {c.where}: {c.text}" for c in claims) or "None."
    user = prompts.PROSE_USER.format(
        company=company,
        claims=claim_lines,
        scores=_scores_text(draft),
        parts="\n\n".join(f"[P{n}] {label}\n{text}" for n, (label, text, _) in enumerate(parts, start=1)),
    )
    await ctx.emit("verify", "progress", f"Checking the headline, summary and {len(parts) - 1} other uncited parts")
    role: Role = "second_check" if _second_check_on(ctx) else "fact_check"
    verdicts: dict[int, ProseVerdict] = {}
    for attempt in (1, 2):
        try:
            value = await ctx.structured(ProseCheck, prompts.PROSE_SYSTEM, user, role=role)
            verdicts = {v.part: v for v in value.verdicts if 1 <= v.part <= len(parts)}
            break
        except Exception:
            log.warning("The prose check failed (attempt %d)", attempt, exc_info=True)
    rewritten = 0
    for n, (label, _text, replace) in enumerate(parts, start=1):
        verdict = verdicts.get(n)
        if verdict is None or verdict.supported:
            continue
        text = verdict.text.strip()
        if text:
            replace(text)
            rewritten += 1
            ctx.flags.append(Flag(label, _text, "prose", "; ".join(verdict.unsupported)[:300], outcome="corrected"))
    result.prose_checked = len(verdicts)
    result.prose_rewritten = rewritten
    result.prose_unchecked = len(parts) - len(verdicts)


def _summary(v: Verification) -> str:
    if not v.checked:
        return "No cited claims to check" if not v.unchecked else "The fact-check couldn't run"
    parts = [f"{v.supported} of {v.checked} claims backed as written"]
    if v.corrected:
        parts.append(f"{v.corrected} corrected")
    if v.removed:
        parts.append(f"{v.removed} removed")
    return ", ".join(parts)


__all__ = ["Claim", "check_prose", "collect_claims", "fact_check", "label", "prose_parts"]
