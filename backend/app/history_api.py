"""Each account's own report history: the archived versions (app/archive.py) of the reports
it had, in order. The admin's history (app/archive_api.py) shows every version; this one
shows only the versions in the account's history (account:{key}:versions, app/access.py):
the runs it started or asked for while they ran, and the cached versions it opened.

  GET /api/history/companies                 the companies in your history
  GET /api/history/companies/{key}           your versions of one company's report, oldest first
  GET /api/history/reports/{id}              one of your versions, as a full report
  GET /api/history/reports/{id}/pdf          that version as a PDF

A version that isn't in your history answers 404, exactly like one that doesn't exist.
The admin (or an open app, without accounts) sees every version.
"""

import asyncio

from fastapi import APIRouter, HTTPException, Request, Response

from app.access import AccessStore, viewer_of
from app.archive import ArchiveReader
from app.archive_api import CompanyHistory, CompanySummary
from app.free_tier import limit_report, trims_for
from app.report_files import pdf_filename, report_pdf_bytes
from app.schemas import Report

router = APIRouter(prefix="/api/history")
NOT_YOURS = "There's no report version here that you can open."


def _reader(request: Request) -> ArchiveReader:
    reader: ArchiveReader | None = getattr(request.app.state, "archive_reader", None)
    if reader is None:
        raise HTTPException(404, "Report history isn't available here.")
    return reader


async def _allowed(request: Request) -> set[int] | None:
    """The archive ids this request may see; None for every version (the admin, an open app)."""
    viewer = viewer_of(request)
    if viewer is None:
        return None
    access: AccessStore = request.app.state.access
    return await access.versions_of(viewer)


async def _version(request: Request, report_id: int) -> Report:
    allowed = await _allowed(request)
    if allowed is not None and report_id not in allowed:
        raise HTTPException(404, NOT_YOURS)
    report = await asyncio.to_thread(_reader(request).report, report_id)
    if report is None:
        raise HTTPException(404, NOT_YOURS)
    if await trims_for(request, featured=False):  # a free account (app/free_tier.py)
        report = limit_report(report)
    return report


@router.get("/companies")
async def my_companies(request: Request) -> list[CompanySummary]:
    reader, allowed = _reader(request), await _allowed(request)
    if allowed is not None and not allowed:
        return []
    rows = await asyncio.to_thread(reader.companies, allowed)
    return [CompanySummary.model_validate(r) for r in rows]


@router.get("/companies/{key}", responses={404: {}})
async def my_company(key: str, request: Request) -> CompanyHistory:
    reader, allowed = _reader(request), await _allowed(request)
    history = await asyncio.to_thread(reader.history, key, allowed) if allowed != set() else None
    if history is None:
        raise HTTPException(404, NOT_YOURS)
    return CompanyHistory.model_validate(history)


@router.get("/reports/{report_id}", responses={404: {}})
async def my_version(report_id: int, request: Request) -> Response:
    report = await _version(request, report_id)
    return Response(
        report.model_dump_json(), media_type="application/json", headers={"Cache-Control": "private, no-store"}
    )


@router.get(
    "/reports/{report_id}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: {}},
)
async def my_version_pdf(report_id: int, request: Request) -> Response:
    report = await _version(request, report_id)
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
