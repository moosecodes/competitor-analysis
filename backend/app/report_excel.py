"""The report as an Excel workbook: GET /api/reports/{slug}/report.xlsx.

For people who work in spreadsheets: a finance team comparing rivals' figures, an analyst
sorting scores, a board pack built in Excel. One sheet per part of the report, each a table with
a header row (frozen, filterable), every claim with the numbers of the sources it cites:

    Summary              the company, its website and sector, the date, verdict, summary,
                         market, conclusion and the fact-check
    Companies            each company profiled: its role, website, how it competes, average score
    Products             the company's products and product lines, with their sales
    Scores               the dimensions by company (a grid)
    Score Details        one row per score, with its why
    Strengths & Weaknesses
    Key Findings, SWOT, Risks, Recommendations
    By the Numbers       the structured sources' figures (SEC filings, job boards, App Store…)
    Sources              each source's number, title, site and address

Whoever may open the report may download it, as with the PDF (app/api.py), and a free account
gets its free copy (app/free_tier.py): the paid sections' sheets say they're part of Pro.
"""

import io
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.reports import NOT_AVAILABLE
from app.schemas import Report, slugify

router = APIRouter(prefix="/api/reports")
MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
LOCKED = "Part of the full report: upgrade to Pro to see it."


def _cites(ids: list[int]) -> str:
    return ", ".join(f"[{i}]" for i in ids)


def _dimension(value: Any) -> str:
    return str(getattr(value, "value", value))


def build_workbook(report: Report) -> bytes:
    """The report as an .xlsx file's bytes."""
    import xlsxwriter  # type: ignore[import-untyped]

    out = io.BytesIO()
    book = xlsxwriter.Workbook(out, {"in_memory": True, "strings_to_urls": False})
    book.set_properties({"title": f"{report.company}: competitor analysis", "author": "Compete", "company": "Compete"})
    head = book.add_format(
        {"bold": True, "font_color": "#FFFFFF", "bg_color": "#1F232B", "valign": "top", "text_wrap": True}
    )
    wrap = book.add_format({"text_wrap": True, "valign": "top"})
    bold = book.add_format({"bold": True, "valign": "top", "text_wrap": True})
    score = book.add_format({"num_format": "0", "align": "center", "valign": "top"})
    average = book.add_format({"num_format": "0.0", "align": "center", "valign": "top"})
    muted = book.add_format({"italic": True, "font_color": "#5B6370"})
    link = book.add_format({"font_color": "#1E5ED8", "underline": 1, "valign": "top"})

    def table(
        name: str, columns: list[tuple[str, int]], rows: list[list[Any]], formats: dict[int, Any] | None = None
    ) -> Any:
        sheet = book.add_worksheet(name[:31])
        for c, (title, width) in enumerate(columns):
            sheet.set_column(c, c, width)
            sheet.write(0, c, title, head)
        for r, row in enumerate(rows, start=1):
            for c, value in enumerate(row):
                fmt = (formats or {}).get(c, wrap)
                if value is None:
                    sheet.write_blank(r, c, None, fmt)
                elif isinstance(value, (int, float)):
                    sheet.write_number(r, c, value, fmt)
                else:
                    sheet.write_string(r, c, str(value), fmt)
        sheet.freeze_panes(1, 0)
        sheet.set_landscape()  # printed (or saved as PDF): one page wide, its header on each page
        sheet.fit_to_pages(1, 0)
        sheet.repeat_rows(0)
        if rows:
            sheet.autofilter(0, 0, len(rows), len(columns) - 1)
        return sheet

    def locked(name: str) -> None:
        sheet = book.add_worksheet(name[:31])
        sheet.set_column(0, 0, 80)
        sheet.write(0, 0, LOCKED, muted)

    # Summary: label / value
    verification = report.stats.verification.sentence() if report.stats.verification else None
    summary = [
        ["Company", report.company],
        ["Website", report.website or ""],
        ["Sector", report.sector],
        ["Generated", f"{report.generated_at:%Y-%m-%d %H:%M} UTC"],
        ["Verdict", report.headline],
        ["Summary", report.executive_summary],
        ["The market", report.sector_overview],
        ["Conclusion", report.conclusion],
    ]
    if verification:
        summary.append(["Fact-check", verification])
    sheet = table("Summary", [("", 16), ("", 110)], summary, {0: bold})
    sheet.write(0, 0, "Item", head)
    sheet.write(0, 1, "Value", head)

    companies = report.companies
    table(
        "Companies",
        [
            ("Company", 28),
            ("Role", 12),
            ("Website", 24),
            ("How it competes", 48),
            ("Description", 70),
            ("Average score", 14),
        ],
        [
            [
                c.name,
                "Subject" if c.is_target else "Competitor",
                c.website or "",
                c.tagline,
                c.description,
                round(sum(s.score for s in c.scores) / len(c.scores), 1) if c.scores else None,
            ]
            for c in companies
        ],
        {5: average},
    )

    if report.products:
        table(
            "Products",
            [("Product", 30), ("What it is", 70), ("Sales", 50), ("Sources", 14)],
            [[p.name, p.description, p.sales, _cites(p.source_ids)] for p in report.products],
        )

    dims = list(dict.fromkeys(_dimension(s.dimension) for c in companies for s in c.scores))
    if dims:
        grid = [
            [d] + [next((s.score for s in c.scores if _dimension(s.dimension) == d), None) for c in companies]
            for d in dims
        ]
        table(
            "Scores",
            [("Dimension (out of 10)", 26)] + [(c.name, max(12, min(24, len(c.name) + 2))) for c in companies],
            grid,
            {i: score for i in range(1, len(companies) + 1)},
        )
        # then one row per score, with its why, on a sheet of its own: for sorting and filtering
        table(
            "Score Details",
            [("Company", 30), ("Dimension", 26), ("Score", 8), ("Why", 100)],
            [
                [comp.name, _dimension(mark.dimension), mark.score, mark.rationale]
                for comp in companies
                for mark in comp.scores
            ],
            {2: score},
        )

    table(
        "Strengths & Weaknesses",
        [("Company", 28), ("Type", 12), ("Point", 90), ("Sources", 14)],
        [[c.name, "Strength", p.text, _cites(p.source_ids)] for c in companies for p in c.strengths]
        + [[c.name, "Weakness", p.text, _cites(p.source_ids)] for c in companies for p in c.weaknesses],
    )
    table(
        "Key Findings",
        [("#", 5), ("Finding", 100), ("Sources", 14)],
        [[i, f.text, _cites(f.source_ids)] for i, f in enumerate(report.key_findings, start=1)],
        {0: score},
    )

    locks = getattr(report, "locked", None)
    if locks and getattr(locks, "swot", False):
        locked("SWOT")
    else:
        sw = report.swot
        table(
            "SWOT",
            [("Quadrant", 15), ("Point", 100), ("Sources", 14)],
            [["Strength", p.text, _cites(p.source_ids)] for p in sw.strengths]
            + [["Weakness", p.text, _cites(p.source_ids)] for p in sw.weaknesses]
            + [["Opportunity", p.text, _cites(p.source_ids)] for p in sw.opportunities]
            + [["Threat", p.text, _cites(p.source_ids)] for p in sw.threats],
        )
    if locks and getattr(locks, "risks", False):
        locked("Risks")
    else:
        table(
            "Risks",
            [("Risk", 36), ("Severity", 11), ("Description", 90), ("Sources", 14)],
            [[r.title, r.severity.capitalize(), r.description, _cites(r.source_ids)] for r in report.risks],
        )
    if locks and getattr(locks, "recommendations", False):
        locked("Recommendations")
    else:
        table(
            "Recommendations",
            [("Recommendation", 40), ("Priority", 10), ("When", 13), ("Why", 80), ("Sources", 14)],
            [
                [r.title, r.priority.capitalize(), r.horizon, r.rationale, _cites(r.source_ids)]
                for r in report.recommendations
            ],
        )

    numbers = [
        [s.data.company, s.data.provider, row.label, row.value, f"[{s.id}]"]
        for s in report.sources
        if s.data and s.data.rows
        for row in s.data.rows
    ]
    table("By the Numbers", [("Company", 26), ("Source", 18), ("Figure", 36), ("Value", 40), ("Source #", 10)], numbers)

    if locks and getattr(locks, "sources", 0) and not report.sources:
        locked("Sources")
    else:
        sheet = table(
            "Sources",
            [("#", 6), ("Title", 70), ("Site", 26), ("Address", 70)],
            [[s.id, s.title, s.domain, None] for s in report.sources],
            {0: score},
        )
        for r, src in enumerate(report.sources, start=1):
            sheet.write_url(r, 3, src.url, link, src.url[:250])

    book.close()
    return out.getvalue()


@router.get(
    "/{slug}/report.xlsx",
    response_class=Response,
    responses={200: {"content": {MEDIA_TYPE: {}}}, 404: {}},
)
async def report_workbook(slug: str, request: Request) -> Response:
    """The report as an Excel workbook. Who may download it is who may open the report."""
    from app.api import _may_open
    from app.free_tier import limit_report, trims_for

    store = request.app.state.store
    resolved = await store.resolve(slug)
    raw = await store.get_report_json(resolved) if resolved else None
    if raw is None or not await _may_open(request, store, resolved or slug, slug):
        raise HTTPException(404, NOT_AVAILABLE)
    report = Report.model_validate_json(raw)
    if await trims_for(request, await store.is_featured(resolved or slug)):
        report = limit_report(report)
    name = f"{slugify(report.company)}-competitor-analysis-{datetime.now(UTC):%Y-%m-%d}.xlsx"
    from app.report_files import off_loop

    return Response(
        await off_loop(build_workbook, report),
        media_type=MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
