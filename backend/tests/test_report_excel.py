"""The report as an Excel workbook (app/report_excel.py)."""

import io
import re
import zipfile

from fastapi import FastAPI

from app.billing import BillingStore
from app.report_excel import LOCKED, build_workbook
from tests.fakes import sample_report
from tests.test_access import app, as_jane, client, store  # noqa: F401 (fixtures)

JANE = "google:1001"


def sheets(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return re.findall(r'<sheet name="([^"]+)"', z.read("xl/workbook.xml").decode())


def text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read("xl/sharedStrings.xml").decode()


def test_every_part_of_the_report_is_a_sheet() -> None:
    from app.schemas import ProductLine

    report = sample_report("NVIDIA")
    report.products = [
        ProductLine(name="Data Center", description="Accelerators.", sales="$115.2B in FY2025", source_ids=[1])
    ]
    data = build_workbook(report)
    assert "$115.2B in FY2025" in text(data)
    assert sheets(data) == [
        "Summary",
        "Companies",
        "Products",
        "Scores",
        "Score Details",
        "Strengths &amp; Weaknesses",
        "Key Findings",
        "SWOT",
        "Risks",
        "Recommendations",
        "By the Numbers",
        "Sources",
    ]
    strings = text(data)
    assert report.headline.replace("'", "&apos;") in strings or report.headline in strings
    assert report.companies[1].name in strings and report.risks[0].title in strings
    assert report.key_findings[0].text in strings


async def test_who_may_open_the_report_may_download_it_and_a_free_copy_stays_free(app: FastAPI) -> None:  # noqa: F811
    cache = app.state.store
    await cache.save_report(sample_report("NVIDIA"))
    await app.state.access.grant(JANE, "nvidia")
    async with client(app) as jane:  # Starter: the free copy
        await as_jane(app, jane)
        got = await jane.get("/api/reports/nvidia/report.xlsx")
        assert got.status_code == 200 and got.headers["content-type"].startswith("application/vnd.openxmlformats")
        assert got.headers["content-disposition"].startswith('attachment; filename="nvidia-competitor-analysis-')
        assert LOCKED in text(got.content)  # SWOT, risks and recommendations: part of Pro
        await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
        full = await jane.get("/api/reports/nvidia/report.xlsx")
        assert LOCKED not in text(full.content)
        assert (await jane.get("/api/reports/other/report.xlsx")).status_code == 404
    await cache.save_report(sample_report("AMD"), featured=True)
    async with client(app) as visitor:  # a sample: like its PDF, no account needed
        assert (await visitor.get("/api/reports/amd/report.xlsx")).status_code == 200
        assert (await visitor.get("/api/reports/nvidia/report.xlsx")).status_code in (401, 404)


def test_the_pdf_lists_the_products_with_their_sales() -> None:
    from app.report_pdf import report_html
    from app.schemas import ProductLine

    report = sample_report("NVIDIA")
    assert "Products and Sales" not in report_html(report)  # none: no section
    report.products = [
        ProductLine(name="Data Center", description="Accelerators.", sales="$115.2B in FY2025", source_ids=[1])
    ]
    html = report_html(report)
    assert "<h2>Products and Sales</h2>" in html and "$115.2B in FY2025" in html and "Data Center" in html
