"""The board deck (app/board_deck.py): a report as PowerPoint slides, for the executive plans."""

import io

from fastapi import FastAPI
from pptx import Presentation

from app.billing import BillingStore
from app.board_deck import build_deck, short
from tests.fakes import sample_report
from tests.test_access import app, as_admin, as_jane, client, store  # noqa: F401 (fixtures)

JANE = "google:1001"


def titles(data: bytes) -> list[str]:
    deck = Presentation(io.BytesIO(data))
    out = []
    for slide in deck.slides:
        texts = [s.text_frame.text for s in slide.shapes if s.has_text_frame and s.text_frame.text.strip()]
        out.append(texts[1] if len(texts) > 1 else texts[0])
    return out


def test_the_deck_is_the_report_in_slides() -> None:
    from app.schemas import ProductLine

    report = sample_report("NVIDIA")
    report.products = [
        ProductLine(name="Data Center", description="Accelerators.", sales="$115.2B in FY2025", source_ids=[1])
    ]
    data = build_deck(report)
    deck = Presentation(io.BytesIO(data))
    assert deck.slide_width > deck.slide_height  # 16:9
    got = titles(data)
    for wanted in (
        "Executive Summary",
        "Key Findings",
        "The Market",
        "Products and Sales",
        "Who Competes",
        "Overall Standing (average score, out of 10)",
        "Scores by Dimension (out of 10)",
        "SWOT",
        "Risks",
        "Recommendations",
        "Conclusion",
        "Sources",
    ):
        assert wanted in got, wanted
    assert all(c.name in got for c in report.companies)  # a slide per company
    assert sum(1 for slide in deck.slides for s in slide.shapes if s.has_chart) == 2  # standing, and leads and trails
    everything = " ".join(
        s.text_frame.text for slide in deck.slides for s in slide.shapes if s.has_text_frame
    ) + " ".join(
        c.text for slide in deck.slides for s in slide.shapes if s.has_table for r in s.table.rows for c in r.cells
    )
    assert report.headline in everything and "$115.2B in FY2025" in everything
    assert short("one two three four", 10) == "one two…"


async def test_it_is_for_executive_plans_and_people_who_may_open_the_report(app: FastAPI) -> None:  # noqa: F811
    await app.state.store.save_report(sample_report("NVIDIA"))
    await app.state.access.grant(JANE, "nvidia")
    async with client(app) as jane:
        await as_jane(app, jane)
        locked = await jane.get("/api/reports/nvidia/deck.pptx")
        assert locked.status_code == 403 and "Executive" in locked.json()["detail"]  # Starter
        await BillingStore(app.state.access).set_plan(JANE, plan="executive", source="admin", status="active")
        got = await jane.get("/api/reports/nvidia/deck.pptx")
        assert got.status_code == 200 and got.headers["content-type"].startswith("application/vnd.openxmlformats")
        assert got.headers["content-disposition"].startswith('attachment; filename="nvidia-board-deck-')
        assert len(Presentation(io.BytesIO(got.content)).slides) >= 12
        assert (await jane.get("/api/reports/other/deck.pptx")).status_code == 404
    async with client(app, "192.0.2.1") as admin:
        await as_admin(app, admin)
        assert (await admin.get("/api/reports/nvidia/deck.pptx")).status_code == 200


def test_a_deck_carries_your_company_brand() -> None:
    from PIL import Image

    icon = io.BytesIO()
    Image.new("RGB", (32, 32), (200, 16, 46)).save(icon, "ICO")
    data = build_deck(sample_report("NVIDIA"), brand="#c8102e", logo=icon.getvalue(), prepared_for="Acme")
    deck = Presentation(io.BytesIO(data))
    title = deck.slides[0]
    assert any(s.shape_type == 13 for s in title.shapes)  # the logo, a picture
    assert any(s.has_text_frame and s.text_frame.text == "Prepared for Acme" for s in title.shapes)
    fills = {
        str(s.fill.fore_color.rgb)
        for slide in deck.slides
        for s in slide.shapes
        if s.shape_type == 1 and s.fill.type == 1
    }
    assert "C8102E" in fills  # the brand's colour, in place of the deck's blue
    assert "1E5ED8" not in fills
    assert build_deck(sample_report("NVIDIA"), logo=b"not an image")  # a bad icon: the deck goes without it
