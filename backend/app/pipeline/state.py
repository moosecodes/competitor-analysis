from typing import Any, Literal, TypedDict

from pydantic import BaseModel, Field

from app.schemas import DimensionScore, ReportDraft, Source, Verification


class ResearchPlan(BaseModel):
    is_valid_company: bool
    reason: str | None = Field(default=None, description="Why the company is not valid, if it is not.")
    canonical_name: str
    sector: str
    competitors: list[str]
    competitor_websites: list[str] = Field(
        default_factory=list,
        description="Each competitor's official website domain (e.g. amd.com), in the same order as "
        "competitors; an empty string where you're not sure.",
    )
    queries: list[str]

    def website_of(self, name: str) -> str | None:
        """A competitor's website, checked (app/websites.py); None if unknown or not a website."""
        from app.websites import normalize_website

        for i, competitor in enumerate(self.competitors):
            if competitor.casefold() == name.casefold() and i < len(self.competitor_websites):
                try:
                    return normalize_website(self.competitor_websites[i]) if self.competitor_websites[i] else None
                except ValueError:
                    return None
        return None


class GapReview(BaseModel):
    sufficient: bool
    missing_topics: list[str]
    follow_up_queries: list[str]


Problem = Literal["none", "not_in_passages", "different_figure", "partly", "overstated"]


class ClaimVerdict(BaseModel):
    claim: int = Field(description="The claim's number, from its [C#] label.")
    supported: bool = Field(description="True only if the claim's cited passages back up everything it states.")
    note: str = Field(description="If not supported: what the passages don't back up, in one sentence. Else empty.")
    problem: Problem = Field(
        "none",
        description="If not supported, the kind of problem: not_in_passages (the cited passages don't "
        "mention it), different_figure (a number, date or name differs from the passages), partly "
        "(part of it is backed, part isn't), overstated (it goes further than the passages: a "
        "stronger claim, a ranking or comparison, or an inference stated as fact). Else none.",
    )


class ClaimCheck(BaseModel):
    verdicts: list[ClaimVerdict] = Field(description="One verdict for every claim, in order.")


class ClaimFix(BaseModel):
    claim: int = Field(description="The claim's number, from its [C#] label.")
    action: Literal["rewrite", "remove"]
    text: str = Field("", description="For rewrite: the corrected statement, saying only what the passages support.")
    source_ids: list[int] = Field(
        default_factory=list, description="For rewrite: the [S#] passage numbers that support the corrected statement."
    )


class Revision(BaseModel):
    fixes: list[ClaimFix] = Field(description="One fix for every claim listed.")


class ProseVerdict(BaseModel):
    part: int = Field(description="The part's number, from its [P#] label.")
    supported: bool = Field(description="True only if the checked claims or the scores back everything it states.")
    unsupported: list[str] = Field(default_factory=list, description="If not supported: what isn't backed.")
    text: str = Field("", description="If not supported: the part rewritten to say only what is backed. Else empty.")


class ProseCheck(BaseModel):
    verdicts: list[ProseVerdict] = Field(description="One verdict for every part, in order.")


class Chunk(BaseModel):
    source_id: int
    query: str
    text: str


class AnalysisState(TypedDict, total=False):
    company: str
    website: str  # the company's official website ("nvidia.com"), when that's how it was named
    chosen_competitors: list[str]  # the rivals the user chose: exactly these are compared (no others)
    research_plan: ResearchPlan
    pending_queries: list[str]
    executed_queries: list[str]
    sources: list[Source]
    chunks: list[Chunk]
    research_rounds: int
    notes: str  # v2: the researchers' pointers to the best passages, for the writer
    key_sources: list[list[int]]  # v2: per researcher, the source ids it relied on most
    team_evidence: list[Any]  # v2: per company, what its researcher found (scoring.Evidence)
    cut_short: list[str]  # v2: companies whose researcher ran out of time and was stopped
    shared_scores: dict[str, list[DimensionScore]]  # v2: each company's scores, the same in every report
    selected: list[Chunk]  # the passages the report was written from
    report_draft: ReportDraft
    verification: Verification
