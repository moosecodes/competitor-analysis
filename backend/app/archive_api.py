"""The admin panel's report history: every archived version of a company's report, in
order (app/archive.py). Admin only: AccessGate refuses /api/admin/* to anyone else.

  GET /api/admin/archive/companies                every company with archived reports
  GET /api/admin/archive/companies/{key}          one company's versions, oldest first
  GET /api/admin/archive/reports/{id}             one archived version, as a full report
  GET /api/admin/archive/reports/{id}/pdf         that version as a PDF
"""

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel

from app.access import ADMIN_ONLY
from app.archive import ArchiveReader
from app.report_files import pdf_filename, report_pdf_bytes

router = APIRouter(prefix="/api/admin/archive", dependencies=ADMIN_ONLY)


class RivalSummary(BaseModel):
    name: str
    average: float | None


class Version(BaseModel):
    id: int
    slug: str
    company: str
    generated_at: str
    model: str
    headline: str
    sources: int
    research_rounds: int
    duration_seconds: float
    scores: dict[str, int]  # the company's own score on each dimension
    average: float | None
    rivals: list[RivalSummary]


class CompanyHistory(BaseModel):
    key: str
    company: str
    sector: str
    versions: list[Version]


class CompanySummary(BaseModel):
    key: str  # the slug of its newest version
    company: str
    sector: str
    versions: int
    first: str
    last: str
    latest_id: int
    latest_average: float | None


def _reader(request: Request) -> ArchiveReader:
    reader: ArchiveReader | None = getattr(request.app.state, "archive_reader", None)
    if reader is None:
        raise HTTPException(404, "The report archive isn't set up here (ARCHIVE_PATH).")
    return reader


@router.get("/companies")
async def companies(request: Request) -> list[CompanySummary]:
    rows: list[dict[str, Any]] = await asyncio.to_thread(_reader(request).companies)
    return [CompanySummary.model_validate(r) for r in rows]


@router.get("/companies/{key}", responses={404: {}})
async def company(key: str, request: Request) -> CompanyHistory:
    history = await asyncio.to_thread(_reader(request).history, key)
    if history is None:
        raise HTTPException(404, "No archived reports for that company.")
    return CompanyHistory.model_validate(history)


@router.get("/reports/{report_id}", responses={404: {}})
async def archived_report(report_id: int, request: Request) -> Response:
    report = await asyncio.to_thread(_reader(request).report, report_id)
    if report is None:
        raise HTTPException(404, "No such archived report.")
    return Response(
        report.model_dump_json(), media_type="application/json", headers={"Cache-Control": "private, no-store"}
    )


@router.get(
    "/reports/{report_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: {}},
)
async def archived_report_pdf(report_id: int, request: Request) -> Response:
    report = await asyncio.to_thread(_reader(request).report, report_id)
    if report is None:
        raise HTTPException(404, "No such archived report.")
    # Cached by slug and generation time, so it's the same file the version had when it was current.
    pdf = await report_pdf_bytes(request.app.state.store, report)
    filename = pdf_filename(report).replace(".pdf", f"-{report.generated_at:%Y-%m-%d}.pdf")
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
