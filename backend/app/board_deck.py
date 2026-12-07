"""The board deck: GET /api/reports/{slug}/deck.pptx, a report as PowerPoint slides for a board.

Where a CEO uses competitive research is a board or leadership meeting, and the PDF isn't a
deck. This one is built from the report itself, without a model (so it's instant, free, and has
nothing in it the report doesn't): the title and verdict, the summary and key findings, who
competes, the scores by dimension, the SWOT, the risks, the recommendations, what the report
means for your company (app/your_company.py, when it's been written), and the sources. Plain,
editable slides in 16:9, to drop into a company template.

For the executive plans (billing.EXECUTIVE_PLANS) and the admin; for anyone who may open the
report (not a front-page reader: the deck is the report itself).
"""

import io
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from app.access import account_of, session_of, viewer_of
from app.billing import EXECUTIVE_PLANS, BillingStore
from app.reports import NOT_AVAILABLE
from app.schemas import Report, slugify

router = APIRouter(prefix="/api/reports")
LOCKED = "The board deck is part of the Executive plan."
MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"

INK = (0x1F, 0x23, 0x2B)
MUTED = (0x5B, 0x63, 0x70)
ACCENT = (0x1E, 0x5E, 0xD8)
TINT = (0xEE, 0xF2, 0xFA)


def short(value: str, limit: int) -> str:
    """At most `limit` characters, cut at a word: a slide has no scroll bar."""
    value = " ".join(value.split())
    return value if len(value) <= limit else value[: limit - 1].rsplit(" ", 1)[0] + "…"


_SUFFIX = (
    r"(,?\s+(inc\.?|incorporated|corporation|corp\.?|limited|ltd\.?|llc|plc|company|co\.?"
    r"|group|holdings|s\.a\.|ag|se))+$"
)


def short_name(name: str) -> str:
    """For a narrow column: "The Progressive Corporation" -> "Progressive"."""
    import re

    text = re.sub(_SUFFIX, "", name.strip(), flags=re.IGNORECASE)
    text = re.sub(r"^the\s+", "", text, flags=re.IGNORECASE)
    return short(text or name, 22)


def build_deck(report: Report, take: Any = None) -> bytes:
    """The report as a deck (PPTX bytes). `take`: what it means for your company, if written."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Inches, Pt

    deck = Presentation()
    deck.slide_width, deck.slide_height = Inches(13.333), Inches(7.5)
    blank = deck.slide_layouts[6]
    width = deck.slide_width

    def rgb(color: tuple[int, int, int]) -> RGBColor:
        return RGBColor(*color)  # type: ignore[no-untyped-call]

    def text(
        slide: Any,
        left: float,
        top: float,
        w: float,
        h: float,
        lines: list[tuple[str, int, bool, tuple[int, int, int]]],
    ) -> None:
        box = slide.shapes.add_textbox(Inches(left), Inches(top), Inches(w), Inches(h))
        frame = box.text_frame
        frame.word_wrap = True
        for i, (value, size, bold, color) in enumerate(lines):
            para = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            run = para.add_run()
            run.text = value
            run.font.size, run.font.bold, run.font.color.rgb = Pt(size), bold, rgb(color)
            run.font.name = "Calibri"
            para.space_after = Pt(6)

    def slide(title: str, kicker: str = report.company) -> Any:
        s = deck.slides.add_slide(blank)
        bar = s.shapes.add_shape(1, 0, 0, width, Inches(0.12))
        bar.fill.solid()
        bar.fill.fore_color.rgb = rgb(ACCENT)
        bar.line.fill.background()
        text(s, 0.6, 0.35, 12, 0.4, [(kicker.upper(), 11, True, MUTED)])
        text(s, 0.6, 0.65, 12, 0.9, [(title, 28, True, INK)])
        return s

    def bullets(s: Any, items: list[str], top: float = 1.7, size: int = 16, w: float = 12.1, left: float = 0.6) -> None:
        text(s, left, top, w, 5.4, [(f"•  {item}", size, False, INK) for item in items])

    def table(
        s: Any, rows: list[list[str]], top: float = 1.7, widths: list[float] | None = None, head_size: int = 12
    ) -> None:
        cols = len(rows[0])
        total = 12.1
        shape = s.shapes.add_table(len(rows), cols, Inches(0.6), Inches(top), Inches(total), Inches(0.4 * len(rows)))
        grid = shape.table
        widths = widths or [total / cols] * cols
        for c, w in enumerate(widths):
            grid.columns[c].width = Emu(int(Inches(w)))
        for r, row in enumerate(rows):
            for c, value in enumerate(row):
                cell = grid.cell(r, c)
                cell.text = value
                para = cell.text_frame.paragraphs[0]
                para.runs[0].font.size = Pt(head_size if r == 0 else 12)
                para.runs[0].font.bold = r == 0
                para.runs[0].font.color.rgb = rgb((0xFF, 0xFF, 0xFF) if r == 0 else INK)
                cell.fill.solid()
                cell.fill.fore_color.rgb = rgb(INK if r == 0 else (TINT if r % 2 else (0xFF, 0xFF, 0xFF)))

    # 1. Title
    s = deck.slides.add_slide(blank)
    back = s.shapes.add_shape(1, 0, 0, width, deck.slide_height)
    back.fill.solid()
    back.fill.fore_color.rgb = rgb(INK)
    back.line.fill.background()
    text(
        s,
        0.8,
        1.6,
        11.5,
        0.5,
        [(f"{short(report.sector, 70)}  ·  COMPETITIVE LANDSCAPE", 14, True, (0xA9, 0xC2, 0xF5))],
    )
    text(s, 0.8, 2.2, 11.5, 1.4, [(report.company, 48, True, (0xFF, 0xFF, 0xFF))])
    text(s, 0.8, 3.7, 11.5, 1.6, [(report.headline, 22, False, (0xE6, 0xE9, 0xEF))])
    text(
        s,
        0.8,
        6.3,
        11.5,
        0.5,
        [(f"From the report of {report.generated_at:%B %-d, %Y}  ·  Compete", 12, False, (0xA0, 0xA7, 0xB4))],
    )

    # 2. Summary and findings
    s = slide("Summary")
    text(s, 0.6, 1.6, 12.1, 1.8, [(short(report.executive_summary, 700), 15, False, INK)])
    bullets(s, [short(f.text, 190) for f in report.key_findings[:5]], top=3.6, size=15)

    # 3. Who competes
    rivals = [c for c in report.companies]
    s = slide("Who Competes")
    table(
        s,
        [["Company", "How it competes", "Average score"]]
        + [
            [
                c.name + (" (subject)" if c.is_target else ""),
                short(c.tagline, 110),
                f"{sum(x.score for x in c.scores) / len(c.scores):.1f} / 10" if c.scores else "n/a",
            ]
            for c in rivals
        ],
        widths=[3.2, 6.9, 2.0],
    )

    # 4. Scores by dimension
    dims = [str(getattr(d.dimension, "value", d.dimension)) for d in (rivals[0].scores if rivals else [])]
    if dims:
        s = slide("Scores by Dimension (out of 10)")
        rows = [["Dimension"] + [short_name(c.name) for c in rivals]]
        for d in dims:
            row = [d]
            for c in rivals:
                got = next((x.score for x in c.scores if str(getattr(x.dimension, "value", x.dimension)) == d), None)
                row.append(str(got) if got is not None else "n/a")
            rows.append(row)
        first = 3.0
        table(
            s,
            rows,
            widths=[first] + [(12.1 - first) / len(rivals)] * len(rivals),
            head_size=12 if len(rivals) <= 5 else 10,
        )

    # 5. SWOT
    s = slide("SWOT")
    quads = [
        ("Strengths", report.swot.strengths, 0.6, 1.6),
        ("Weaknesses", report.swot.weaknesses, 6.8, 1.6),
        ("Opportunities", report.swot.opportunities, 0.6, 4.3),
        ("Threats", report.swot.threats, 6.8, 4.3),
    ]
    for title, points, left, top in quads:
        text(s, left, top, 5.9, 0.4, [(title.upper(), 13, True, ACCENT)])
        text(s, left, top + 0.4, 5.9, 2.2, [(f"•  {short(p.text, 130)}", 13, False, INK) for p in points[:4]])

    # 6. Risks
    if report.risks:
        s = slide("Risks")
        table(
            s,
            [["Risk", "Severity", "Why"]]
            + [[short(r.title, 70), r.severity.capitalize(), short(r.description, 170)] for r in report.risks[:5]],
            widths=[3.4, 1.3, 7.4],
        )

    # 7. Recommendations
    if report.recommendations:
        s = slide("Recommendations")
        table(
            s,
            [["Recommendation", "Priority", "When", "Why"]]
            + [
                [short(r.title, 70), r.priority.capitalize(), r.horizon, short(r.rationale, 150)]
                for r in report.recommendations[:5]
            ],
            widths=[3.3, 1.2, 1.5, 6.1],
        )

    # 8. What it means for you
    if take is not None:
        s = slide(f"What This Means for {take.me}")
        text(s, 0.6, 1.6, 12.1, 0.9, [(take.headline, 18, True, INK)])
        bullets(s, [short(f"{m.title}: {m.why}", 260) for m in take.moves[:3]], top=2.7, size=15)

    # 9. Sources
    s = slide("Sources")
    cited = [f"[{src.id}] {short(src.title, 110)} ({src.domain})" for src in report.sources[:18]]
    more = len(report.sources) - len(cited)
    text(
        s,
        0.6,
        1.6,
        12.1,
        5.4,
        [(line, 11, False, MUTED) for line in cited]
        + ([(f"…and {more} more, in the full report", 11, False, MUTED)] if more > 0 else [])
        + [("Every cited claim in the report was fact-checked against these sources.", 11, True, INK)],
    )

    out = io.BytesIO()
    deck.save(out)
    return out.getvalue()


@router.get(
    "/{slug}/deck.pptx",
    response_class=Response,
    responses={200: {"content": {MEDIA_TYPE: {}}}, 403: {}, 404: {}},
)
async def board_deck(slug: str, request: Request) -> Response:
    store = request.app.state.store
    access = request.app.state.access
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    viewer = viewer_of(request)
    if report is None or not (
        viewer is None or await store.is_featured(report.slug) or await access.can_open(viewer, report.slug, slug)
    ):
        raise HTTPException(404, NOT_AVAILABLE)
    account = account_of(request)
    session = session_of(request)
    admin = session is not None and session.role == "admin"
    if not admin and (account is None or (await BillingStore(access).state(account)).plan not in EXECUTIVE_PLANS):
        raise HTTPException(403, LOCKED)
    take = None
    if account:  # what it means for your company, when it's been written
        from app.articles import version_of
        from app.your_company import Take, _key, my_company

        me = await my_company(access.redis, account)
        raw = await store.redis.get(_key(report.slug, version_of(report), me.website)) if me else None
        take = Take.model_validate_json(raw) if raw else None
    deck = build_deck(report, take)
    name = f"{slugify(report.company)}-board-deck-{datetime.now(UTC):%Y-%m-%d}.pptx"
    return Response(
        deck,
        media_type=MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"},
    )
