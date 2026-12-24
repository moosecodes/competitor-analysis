"""Public data contracts: the report the frontend renders and the progress events it streams.

`ReportDraft` is what the LLM fills in. `Report` adds the fields the pipeline
computes itself (sources, timing, usage) so the model never invents them.
"""

import re
import unicodedata
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, PrivateAttr

SCHEMA_VERSION = 1

Dimension = Literal[
    "Market position",
    "Product portfolio",
    "Technology & innovation",
    "Pricing power",
    "Operations & supply chain",
    "Brand & customer sentiment",
]
DIMENSIONS: tuple[Dimension, ...] = Dimension.__args__  # type: ignore[attr-defined]


class DataRow(BaseModel):
    label: str
    value: str


class SourceData(BaseModel):
    """A source that is structured data (SEC filings, a job board, the App Store…), not a page."""

    provider: str = Field(description='Where the data is from, e.g. "SEC EDGAR".')
    company: str = Field(description="The company it was looked up for.")
    rows: list[DataRow] = Field(default_factory=list, description="Its figures, as the source gave them.")


class Source(BaseModel):
    id: int
    title: str
    url: str
    domain: str
    data: SourceData | None = None  # set for structured data; older reports: none
    # The compared company whose own website this page is on: what it says about itself, not an
    # independent source. None for independent sources (and older reports).
    owner: str | None = None


class CitedPoint(BaseModel):
    text: str = Field(description="One concise, specific statement.")
    source_ids: list[int] = Field(
        default_factory=list,
        description="Ids of the [S#] context passages that support this statement.",
    )


class DimensionScore(BaseModel):
    dimension: Dimension
    score: int = Field(
        description="1 (marginal) to 10 (the clear leader in its market), on a scale shared by every report."
    )
    rationale: str = Field(description="One sentence explaining the score.")
    thin: bool = Field(
        False,
        description="True when the evidence says little about this dimension for this company, so the "
        "score is a cautious middle one rather than a finding.",
    )


class CompanyProfile(BaseModel):
    name: str
    is_target: bool = Field(description="True only for the company the report is about.")
    tagline: str = Field(description="Under 12 words: how this company competes.")
    description: str = Field(description="2-3 sentences on business model and position.")
    strengths: list[CitedPoint]
    weaknesses: list[CitedPoint]
    scores: list[DimensionScore] = Field(description="Exactly one score for every dimension.")
    website: str | None = Field(None, description="Leave empty: filled in afterwards.")


class ProductLine(BaseModel):
    """One of the target company's products or product lines, with its sales as the sources give them."""

    name: str = Field(description="The product or product line, as the company names it.")
    description: str = Field(description="One sentence: what it is and who buys it.")
    sales: str = Field(
        description="Its sales as the sources state them, with the period: revenue, units, share or growth, e.g. "
        '"$115.2B revenue in FY2025, up 142%". "Not disclosed" when the sources give none.'
    )
    source_ids: list[int] = Field(default_factory=list, description="Ids of the [S#] passages that back it.")


class Swot(BaseModel):
    strengths: list[CitedPoint]
    weaknesses: list[CitedPoint]
    opportunities: list[CitedPoint]
    threats: list[CitedPoint]


class Risk(BaseModel):
    title: str
    description: str
    severity: Literal["high", "medium", "low"]
    source_ids: list[int] = Field(default_factory=list)


class Recommendation(BaseModel):
    title: str
    rationale: str
    priority: Literal["high", "medium", "low"]
    horizon: Literal["0-6 months", "6-18 months", "18+ months"]
    source_ids: list[int] = Field(default_factory=list)


class ReportDraft(BaseModel):
    """Everything the LLM writes. Field order is reading order, which drives citation numbering."""

    headline: str = Field(description="One-sentence verdict on the company's competitive position.")
    executive_summary: str = Field(description="One tight paragraph, 80-120 words.")
    sector_overview: str = Field(description="One paragraph on the market and its dynamics.")
    key_findings: list[CitedPoint] = Field(description="4-6 most important findings.")
    companies: list[CompanyProfile] = Field(description="The target company first, then up to 4 key competitors.")
    products: list[ProductLine] = Field(
        default_factory=list,
        description="The target company's products and product lines (up to 12), largest first, each with its sales.",
    )
    swot: Swot
    risks: list[Risk] = Field(description="3-5 risks, most severe first.")
    recommendations: list[Recommendation] = Field(description="4-6 actions, highest priority first.")
    conclusion: str


class Verification(BaseModel):
    """What the fact-checker found: every claim with a citation, judged against the passages it cites."""

    checked: int = Field(description="Cited claims the fact-checker judged.")
    supported: int = Field(description="Backed by their sources as first written.")
    corrected: int = Field(description="Not backed at first; rewritten by the writer, then backed.")
    removed: int = Field(description="Not backed, and taken out of the report.")
    unchecked: int = Field(0, description="Cited claims the fact-checker couldn't judge (e.g. a failed call); kept.")
    double_checked: int = Field(0, description="Claims a second, stronger model checked again after the first passed.")
    verifier_skipped: int = Field(
        0,
        description="With VERIFIER_MODE=cascade: claims the trained verifier passed, so the first LLM checker didn't.",
    )
    verifier_vetoed: int = Field(
        0, description="With VERIFIER_MODE=veto: claims the LLM checks passed that the trained verifier sent back."
    )
    prose_checked: int = Field(0, description="Uncited parts (headline, summary, overview, conclusion, ...) checked.")
    prose_rewritten: int = Field(0, description="Of those, ones rewritten to say only what the checked claims back.")
    prose_unchecked: int = Field(0, description="Uncited parts that couldn't be checked (a failed call); kept.")

    def sentence(self) -> str | None:
        """For a reader: "Fact-checked: 37 of 40 cited claims were backed by their sources as
        written; 2 were corrected and 1 removed.", then the second check, claims left unverified
        and the uncited text's check, where there are any. None when nothing was checked."""
        if not self.checked:
            return None
        text = f"Fact-checked: {self.supported} of {self.checked} cited claims were backed by their sources as written"

        def were(n: int) -> str:
            return "was" if n == 1 else "were"

        if self.corrected and self.removed:
            text += f"; {self.corrected} {were(self.corrected)} corrected and {self.removed} removed"
        elif self.corrected:
            text += f"; {self.corrected} {were(self.corrected)} corrected"
        elif self.removed:
            text += f"; {self.removed} {were(self.removed)} removed"
        text += "."

        def count(n: int, word: str) -> str:
            return f"{n} {word}" if n == 1 else f"{n} {word}s"

        if self.double_checked:
            text += " Those it passed were checked again by a second, stronger model."
        if self.unchecked:
            text += f" {count(self.unchecked, 'claim')} couldn't be checked and {were(self.unchecked)} kept unverified."
        if self.prose_checked:
            text += " The headline, summary and other uncited text were checked against the claims"
            text += f"; {count(self.prose_rewritten, 'part')} rewritten." if self.prose_rewritten else "."
        if self.prose_unchecked:
            text += f" {count(self.prose_unchecked, 'uncited part')} couldn't be checked."
        return text


class RunStats(BaseModel):
    model: str
    research_rounds: int
    queries: list[str]
    duration_seconds: float
    input_tokens: int
    output_tokens: int
    verification: Verification | None = None  # None: not fact-checked (older reports, or FACT_CHECK off)
    pipeline: Literal["v1", "v2"] | None = None  # which pipeline wrote it (app/pipeline/graph.py); None: v1, older
    # Roles that ran on a model other than `model` (WRITER_MODEL, FACT_CHECK_MODEL): {"writer": "…"}.
    role_models: dict[str, str] | None = None
    # v2: companies whose researcher ran out of time (RESEARCH_SECONDS) and was stopped, so their
    # evidence is thinner; None when every researcher finished.
    cut_short: list[str] | None = None


class Objection(BaseModel):
    objection: str = Field(description="What a prospect says, in their words.")
    response: str = Field(description="How to answer it, using the evidence.")
    source_ids: list[int] = Field(default_factory=list)


class BattlecardDraft(BaseModel):
    """A one-page sales battlecard: the target against one rival. What the model writes."""

    summary: str = Field(description="2 sentences: how the two compete, and where the target wins.")
    why_we_win: list[CitedPoint] = Field(description="3-5 reasons a buyer picks the target over this rival.")
    why_they_win: list[CitedPoint] = Field(description="2-4 reasons a buyer picks the rival: be honest.")
    pricing: list[CitedPoint] = Field(description="1-3 points comparing price and packaging, where known.")
    objections: list[Objection] = Field(description="2-4 objections a prospect raises, with answers.")
    landmines: list[CitedPoint] = Field(
        description="2-3 questions to ask a prospect that expose the rival's weak spots."
    )
    recent_moves: list[CitedPoint] = Field(description="1-3 recent moves by the rival worth knowing.")


class Battlecard(BattlecardDraft):
    report_slug: str
    company: str
    rival: str
    rival_website: str | None = None
    generated_at: datetime
    checked: int = Field(0, description="Cited points the fact-check judged.")
    removed: int = Field(0, description="Cited points left out because their sources didn't back them.")
    sources: list[Source] = Field(
        default_factory=list, description="The report's sources these cite, by the report's numbers."
    )


class Locked(BaseModel):
    """What a free (Starter) account doesn't see of a report (app/free_tier.py)."""

    plan: Literal["pro"] = Field("pro", description="The plan that shows the whole report.")
    rivals: int = Field(description="Competitors profiled in the full report but not shown.")
    risks: int = Field(description="Risks in the full report, not shown.")
    recommendations: int = Field(description="Recommendations in the full report, not shown.")
    swot: int = Field(0, description="Points in the full report's SWOT, not shown.")
    sources: int = Field(0, description="Sources the parts shown cite, not listed (nor are the citations).")


class Report(ReportDraft):
    schema_version: int = SCHEMA_VERSION
    slug: str
    company: str
    website: str | None = None  # the official website it was asked for by ("nvidia.com"); older reports: none
    sector: str
    generated_at: datetime
    sources: list[Source]
    stats: RunStats
    # The passages the report was written from, as (source id, text), numbered like `sources`.
    # Never in the JSON: the worker archives them (app/archive.py) for questions and evals.
    _passages: list[tuple[int, str]] = PrivateAttr(default_factory=list)
    # The claims the fact-check didn't find backed as written (app/pipeline/verify.py Flag), for
    # the evals. Never in the JSON or the archive.
    _flags: list[Any] = PrivateAttr(default_factory=list)
    _checked: list[Any] = PrivateAttr(default_factory=list)  # the checker's verdicts, for the evals
    _own_site: dict[str, str] = PrivateAttr(default_factory=dict)  # source URL -> whose own website, for the evals
    chosen_competitors: list[str] | None = Field(
        None, description="The competitors the person who asked chose; null when the AI chose them."
    )
    locked: Locked | None = Field(
        None, description="Set when parts are left out for a free account; null for the whole report."
    )


class ReportSummary(BaseModel):
    """A cached report as listed on the home page and in the header's reports panel."""

    slug: str
    company: str
    website: str | None = None  # its official website, for the card's icon (app/favicons.py)
    sector: str
    headline: str
    competitors: list[str]
    model: str
    generated_at: datetime
    featured: bool = False
    expires_at: datetime | None = Field(default=None, description="When the cache drops it; null = never.")

    @classmethod
    def from_report(
        cls, report: "Report", featured: bool = False, expires_at: datetime | None = None
    ) -> "ReportSummary":
        return cls(
            slug=report.slug,
            company=report.company,
            website=report.website,
            sector=report.sector,
            headline=report.headline,
            competitors=[c.name for c in report.companies if not c.is_target],
            model=report.stats.model,
            generated_at=report.generated_at,
            featured=featured,
            expires_at=expires_at,
        )


Step = Literal["plan", "research", "review", "score", "draft", "verify"]


class ProgressEvent(BaseModel):
    step: Step
    status: Literal["started", "progress", "completed"]
    message: str
    data: dict[str, object] = Field(default_factory=dict)


def site_key(website: str) -> str:
    """A request identity is independent of the human-readable report slug."""
    return "site:" + website.casefold()


def slugify(name: str) -> str:
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def renumber_citations(draft: ReportDraft, sources: list[Source]) -> list[Source]:
    """Drop citations to unknown passages and renumber the rest 1..n in reading order.

    Mutates `draft` and returns only the sources that are actually cited.
    """
    known = {s.id: s for s in sources}
    new_ids: dict[int, int] = {}

    def remap(ids: list[int]) -> list[int]:
        result: list[int] = []
        for old in ids:
            if old not in known:
                continue
            new = new_ids.setdefault(old, len(new_ids) + 1)
            if new not in result:
                result.append(new)
        return result

    visited: set[int] = set()

    def walk(node: object) -> None:
        if isinstance(node, BaseModel):
            if id(node) in visited:  # never remap a shared object twice
                return
            visited.add(id(node))
            if isinstance(getattr(node, "source_ids", None), list):
                node.source_ids = remap(node.source_ids)  # type: ignore[attr-defined]
            for field in type(node).model_fields:
                walk(getattr(node, field))
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(draft)
    return [known[old].model_copy(update={"id": new}) for old, new in sorted(new_ids.items(), key=lambda kv: kv[1])]


class QuotaExceeded(BaseModel):
    """402 from starting a report: the plan's credits for the period are used up."""

    detail: str  # what happened and what to do, for the person
    plan: str | None = None  # the plan whose allowance is used up ("starter", "pro", ...)
