"""The board deck: GET /api/reports/{slug}/deck.pptx, a report as PowerPoint slides for a board.

Where a CEO uses competitive research is a board or leadership meeting, and the PDF isn't a
deck. This one is built from the report itself, without a model (so it's instant, free, and has
nothing in it the report doesn't): the title and verdict; the whole summary; every key finding;
the market; the company's products and their sales; who competes; two charts (the overall
standing, and where the company leads and trails its rivals by dimension) and the full score
table; a slide per company (its strengths, weaknesses and scores); the SWOT; the risks and the
recommendations; the structured sources' figures; the recent news; what the report means for
your company (app/your_company.py, when it's been written); the conclusion; every source.
Plain, editable slides in 16:9, to drop into a company template.

For Pro and the executive plans (DECK_PLANS) and the admin; for anyone who may open the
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
DECK_PLANS = ("pro", *EXECUTIVE_PLANS)
LOCKED = "The board deck is part of Pro."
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


def _png(icon: bytes | None) -> bytes | None:
    """A logo for a slide: PowerPoint takes PNG, not the .ico a favicon often is."""
    if not icon:
        return None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(icon)) as opened:
            image = opened.convert("RGBA")
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()
    except Exception:
        return None


def build_deck(
    report: Report,
    take: Any = None,
    *,
    brand: str | None = None,
    logo: bytes | None = None,
    prepared_for: str | None = None,
) -> bytes:
    """The report as a deck (PPTX bytes). `take`: what it means for your company, if written.
    Your company's branding, when set (app/your_company.py): `brand` its colour ("#1e5ed8") in
    place of the deck's blue, `logo` its icon on the title slide, `prepared_for` its name."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.util import Emu, Inches, Pt

    accent: tuple[int, int, int] = (int(brand[1:3], 16), int(brand[3:5], 16), int(brand[5:7], 16)) if brand else ACCENT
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
        bar.fill.fore_color.rgb = rgb(accent)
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

    def chart(
        s: Any, kind: str, categories: list[str], series: list[tuple[str, list[float]]], top: float = 1.7
    ) -> None:
        """A bar chart, scores out of 10."""
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION

        data = CategoryChartData()  # type: ignore[no-untyped-call]
        data.categories = categories
        for name, values in series:
            data.add_series(name, values)  # type: ignore[no-untyped-call]
        shape_type = XL_CHART_TYPE.BAR_CLUSTERED if kind == "bar" else XL_CHART_TYPE.COLUMN_CLUSTERED
        frame = s.shapes.add_chart(shape_type, Inches(0.6), Inches(top), Inches(12.1), Inches(5.4), data)
        c = frame.chart
        c.has_title = False  # the slide's title says what it is
        c.has_legend = len(series) > 1
        if c.has_legend:
            c.legend.position = XL_LEGEND_POSITION.BOTTOM
            c.legend.include_in_layout = False
            c.legend.font.size = Pt(12)
        axis = c.value_axis
        axis.minimum_scale, axis.maximum_scale, axis.major_unit = 0, 10, 2
        axis.tick_labels.font.size = Pt(11)
        c.category_axis.tick_labels.font.size = Pt(12)
        plot = c.plots[0]
        plot.has_data_labels = True
        plot.data_labels.font.size = Pt(11)
        plot.data_labels.number_format = "0.0" if kind == "bar" else "0"
        plot.data_labels.number_format_is_linked = False
        palette = [accent, (0x9A, 0xA3, 0xB2), (0x2E, 0x9E, 0x6A), (0xD9, 0x8E, 0x2B)]
        for i, ser in enumerate(plot.series):
            ser.format.fill.solid()
            ser.format.fill.fore_color.rgb = rgb(palette[i % len(palette)])

    def average(c: Any) -> float:
        return sum(x.score for x in c.scores) / len(c.scores) if c.scores else 0.0

    companies = list(report.companies)
    subject = next((c for c in companies if c.is_target), companies[0] if companies else None)
    rivals = [c for c in companies if c is not subject]

    # 1. Title
    s = deck.slides.add_slide(blank)
    back = s.shapes.add_shape(1, 0, 0, width, deck.slide_height)
    back.fill.solid()
    back.fill.fore_color.rgb = rgb(INK)
    back.line.fill.background()
    stripe = s.shapes.add_shape(1, 0, Inches(7.32), width, Inches(0.18))  # the foot of a 7.5-inch slide
    stripe.fill.solid()
    stripe.fill.fore_color.rgb = rgb(accent)
    stripe.line.fill.background()
    picture = _png(logo)
    if picture:
        s.shapes.add_picture(io.BytesIO(picture), Inches(0.8), Inches(0.7), height=Inches(0.6))
    if prepared_for:
        text(
            s,
            1.6 if picture else 0.8,
            0.78,
            10.5,
            0.4,
            [(f"Prepared for {prepared_for}", 13, True, (0xFF, 0xFF, 0xFF))],
        )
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
    rivals_line = ", ".join(short_name(c.name) for c in rivals)
    text(
        s,
        0.8,
        5.5,
        11.5,
        0.6,
        [(short(f"Compared with {rivals_line}", 160), 13, False, (0xC4, 0xCB, 0xD6))] if rivals else [],
    )
    text(
        s,
        0.8,
        6.3,
        11.5,
        0.5,
        [
            (
                f"From the report of {report.generated_at:%B %-d, %Y}  ·  {len(report.sources)} sources  ·  Compete",
                12,
                False,
                (0xA0, 0xA7, 0xB4),
            )
        ],
    )

    # 2. Summary, whole
    s = slide("Executive Summary")
    body = report.executive_summary
    text(s, 0.6, 1.6, 12.1, 5.4, [(short(body, 1400), 18 if len(body) < 700 else 15, False, INK)])

    # 3. Key findings, all of them
    if report.key_findings:
        s = slide("Key Findings")
        findings = [short(f.text, 240) for f in report.key_findings[:6]]
        text(s, 0.6, 1.6, 12.1, 5.6, [(f"{i}.  {t}", 15, False, INK) for i, t in enumerate(findings, start=1)])

    # 4. The market
    if report.sector_overview:
        s = slide("The Market")
        text(s, 0.6, 1.6, 12.1, 5.4, [(short(report.sector_overview, 1300), 17, False, INK)])

    # 5. Products and sales
    if report.products:
        s = slide("Products and Sales")
        table(
            s,
            [["Product", "What it is", "Sales"]]
            + [[short(p.name, 40), short(p.description, 110), short(p.sales, 90)] for p in report.products[:10]],
            widths=[2.8, 5.6, 3.7],
        )

    # 6. Who competes
    s = slide("Who Competes")
    table(
        s,
        [["Company", "How it competes", "Average score"]]
        + [
            [
                c.name + (" (subject)" if c.is_target else ""),
                short(c.tagline, 110),
                f"{average(c):.1f} / 10" if c.scores else "n/a",
            ]
            for c in companies
        ],
        widths=[3.2, 6.9, 2.0],
    )

    # 7. Overall standing (a chart)
    scored = [c for c in companies if c.scores]
    if scored:
        s = slide("Overall Standing (average score, out of 10)")
        ranked = sorted(scored, key=average)  # a bar chart draws bottom-up: the best on top
        chart(
            s, "bar", [short_name(c.name) for c in ranked], [("Average score", [round(average(c), 1) for c in ranked])]
        )

    # 8. Where the subject leads and trails (a chart), then 9. the full table
    dims = [str(getattr(d.dimension, "value", d.dimension)) for d in (subject.scores if subject else [])]

    def score_of(c: Any, d: str) -> float | None:
        return next((float(x.score) for x in c.scores if str(getattr(x.dimension, "value", x.dimension)) == d), None)

    if subject and dims and rivals:
        s = slide(f"Where {short_name(subject.name)} Leads and Trails")
        rival_avg = []
        for d in dims:
            got = [v for v in (score_of(c, d) for c in rivals) if v is not None]
            rival_avg.append(round(sum(got) / len(got), 1) if got else 0.0)
        chart(
            s,
            "column",
            dims,
            [
                (short_name(subject.name), [score_of(subject, d) or 0.0 for d in dims]),
                ("Competitors' average", rival_avg),
            ],
        )
    if dims:
        s = slide("Scores by Dimension (out of 10)")
        rows = [["Dimension"] + [short_name(c.name) for c in companies]]
        for d in dims:
            rows.append([d] + [(str(int(v)) if (v := score_of(c, d)) is not None else "n/a") for c in companies])
        first = 3.0
        table(
            s,
            rows,
            widths=[first] + [(12.1 - first) / len(companies)] * len(companies),
            head_size=12 if len(companies) <= 5 else 10,
        )

    # 10. A slide per company
    for c in companies:
        s = slide(c.name, kicker="Subject" if c.is_target else "Competitor")
        text(
            s,
            0.6,
            1.5,
            12.1,
            0.9,
            [(short(c.tagline, 120), 16, True, accent), (short(c.description, 420), 13, False, INK)],
        )
        text(s, 0.6, 3.0, 5.9, 0.4, [("STRENGTHS", 12, True, accent)])
        text(s, 0.6, 3.4, 5.9, 2.6, [(f"•  {short(p.text, 150)}", 12, False, INK) for p in c.strengths[:4]])
        text(s, 6.8, 3.0, 5.9, 0.4, [("WEAKNESSES", 12, True, accent)])
        text(s, 6.8, 3.4, 5.9, 2.6, [(f"•  {short(p.text, 150)}", 12, False, INK) for p in c.weaknesses[:4]])
        if c.scores:
            line = "   ·   ".join(f"{getattr(x.dimension, 'value', x.dimension)}: {x.score}" for x in c.scores)
            text(s, 0.6, 6.5, 12.1, 0.6, [(f"Scores  ·  {line}   (average {average(c):.1f})", 11, False, MUTED)])

    # 11. SWOT
    s = slide("SWOT")
    quads = [
        ("Strengths", report.swot.strengths, 0.6, 1.6),
        ("Weaknesses", report.swot.weaknesses, 6.8, 1.6),
        ("Opportunities", report.swot.opportunities, 0.6, 4.3),
        ("Threats", report.swot.threats, 6.8, 4.3),
    ]
    for title, points, left, top in quads:
        text(s, left, top, 5.9, 0.4, [(title.upper(), 13, True, accent)])
        text(s, left, top + 0.4, 5.9, 2.2, [(f"•  {short(p.text, 130)}", 13, False, INK) for p in points[:4]])

    # 12. Risks, 13. Recommendations: all of them
    if report.risks:
        s = slide("Risks")
        table(
            s,
            [["Risk", "Severity", "Why"]]
            + [[short(r.title, 70), r.severity.capitalize(), short(r.description, 170)] for r in report.risks[:6]],
            widths=[3.4, 1.3, 7.4],
        )
    if report.recommendations:
        s = slide("Recommendations")
        table(
            s,
            [["Recommendation", "Priority", "When", "Why"]]
            + [
                [short(r.title, 70), r.priority.capitalize(), r.horizon, short(r.rationale, 150)]
                for r in report.recommendations[:6]
            ],
            widths=[3.3, 1.2, 1.5, 6.1],
        )

    # 14. By the numbers: the structured sources' figures, the subject's first
    from app.pipeline.datasources import NEWS_PROVIDER

    figures = [
        (src.data.company, src.data.provider, row.label, row.value)
        for src in report.sources
        if src.data and src.data.rows and src.data.provider != NEWS_PROVIDER
        for row in src.data.rows
    ]
    figures.sort(key=lambda f: f[0] != report.company)
    if figures:
        s = slide("By the Numbers")
        table(
            s,
            [["Company", "Source", "Figure", "Value"]]
            + [[short_name(c), short(p, 24), short(label, 40), short(value, 46)] for c, p, label, value in figures[:9]],
            widths=[2.6, 2.0, 3.6, 3.9],
        )

    # 15. In the news
    news = sorted(
        (src for src in report.sources if src.data and src.data.provider == NEWS_PROVIDER and src.data.rows),
        key=lambda src: src.data.rows[0].label if src.data else "",
        reverse=True,
    )
    if news:
        s = slide("In the News")
        lines: list[tuple[str, int, bool, tuple[int, int, int]]] = []
        for src in news[:8]:
            assert src.data is not None
            lines.append((short(src.title, 120), 14, True, INK))
            lines.append(
                (f"{src.data.company}  ·  {src.data.rows[0].value}  ·  {src.data.rows[0].label}", 11, False, MUTED)
            )
        text(s, 0.6, 1.6, 12.1, 5.6, lines)

    # 16. What it means for you, whole
    if take is not None:
        s = slide(f"What This Means for {take.me}", kicker="For you")
        text(
            s,
            0.6,
            1.5,
            12.1,
            1.0,
            [(short(take.headline, 200), 18, True, INK), (short(take.standing, 400), 13, False, INK)],
        )
        text(s, 0.6, 3.0, 5.9, 0.4, [("THREATS", 12, True, accent)])
        text(s, 0.6, 3.4, 5.9, 1.6, [(f"•  {short(t, 140)}", 12, False, INK) for t in take.threats[:3]])
        text(s, 6.8, 3.0, 5.9, 0.4, [("OPPORTUNITIES", 12, True, accent)])
        text(s, 6.8, 3.4, 5.9, 1.6, [(f"•  {short(o, 140)}", 12, False, INK) for o in take.opportunities[:3]])
        text(s, 0.6, 5.2, 12.1, 0.4, [("MOVES TO CONSIDER", 12, True, accent)])
        text(
            s,
            0.6,
            5.6,
            12.1,
            1.6,
            [
                (f"{i}.  {short(m.title + ': ' + m.why, 200)}", 12, False, INK)
                for i, m in enumerate(take.moves[:3], start=1)
            ],
        )

    # 17. Conclusion
    if report.conclusion:
        s = slide("Conclusion")
        text(s, 0.6, 1.6, 12.1, 5.4, [(short(report.conclusion, 1300), 18, False, INK)])

    # 18. Sources, all of them, 20 a slide
    per = 20
    pages = [report.sources[i : i + per] for i in range(0, len(report.sources), per)] or [[]]
    for n, chunk in enumerate(pages, start=1):
        s = slide("Sources" if len(pages) == 1 else f"Sources ({n} of {len(pages)})")
        lines = [(f"[{src.id}] {short(src.title, 110)} ({src.domain})", 10, False, MUTED) for src in chunk]
        if n == len(pages):
            lines.append(("Every cited claim in the report was fact-checked against these sources.", 11, True, INK))
        text(s, 0.6, 1.5, 12.1, 5.8, lines)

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
    if not admin and (account is None or (await BillingStore(access).state(account)).plan not in DECK_PLANS):
        raise HTTPException(403, LOCKED)
    take, me, logo = None, None, None
    if account:  # what it means for your company, when it's been written, and its branding
        from app.favicons import fetch_icon
        from app.your_company import Take, my_company, take_key

        me = await my_company(access.redis, account)
        raw = await store.redis.get(await take_key(store, report, me)) if me else None
        take = Take.model_validate_json(raw) if raw else None
        if me is not None:
            try:
                icon = await fetch_icon(me.website)
                logo = icon[1] if icon else None
            except Exception:
                logo = None  # the deck goes without it
    from app.report_files import off_loop

    deck = await off_loop(
        build_deck, report, take, brand=me.color if me else None, logo=logo, prepared_for=me.name if me else None
    )
    name = f"{slugify(report.company)}-board-deck-{datetime.now(UTC):%Y-%m-%d}.pptx"
    return Response(
        deck,
        media_type=MEDIA_TYPE,
        headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "private, no-store"},
    )
