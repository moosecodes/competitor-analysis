from typing import TypedDict

from pydantic import BaseModel, Field

from app.schemas import ReportDraft, Source


class ResearchPlan(BaseModel):
    is_valid_company: bool
    reason: str | None = Field(default=None, description="Why the company is not valid, if it is not.")
    canonical_name: str
    sector: str
    competitors: list[str]
    queries: list[str]


class GapReview(BaseModel):
    sufficient: bool
    missing_topics: list[str]
    follow_up_queries: list[str]


class Chunk(BaseModel):
    source_id: int
    query: str
    text: str


class AnalysisState(TypedDict, total=False):
    company: str
    website: str  # the company's official website ("nvidia.com"), when that's how it was named
    research_plan: ResearchPlan
    pending_queries: list[str]
    executed_queries: list[str]
    sources: list[Source]
    chunks: list[Chunk]
    research_rounds: int
    report_draft: ReportDraft
