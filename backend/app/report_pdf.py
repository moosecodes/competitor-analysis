"""A report as a PDF, for emailing it (app/report_email.py). Rendered with WeasyPrint from
HTML and inline SVG charts, in the site's fonts (bundled in app/assets/fonts, SIL OFL)
and chart colours: blue is the report's company, orange its strongest rival, grey the rest.

Everything in a report came from a model reading the web, so all of it is escaped, links
are kept only for http(s) URLs, and the renderer may load nothing but the bundled fonts:
no remote images, stylesheets or file paths, whatever a report contains.

    uv run python -m app.report_pdf report.json out.pdf   # render a saved report
"""

import base64
import math
import re
import sys
from datetime import UTC
from html import escape
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlsplit

from app.pipeline.datasources import NEWS_PROVIDER
from app.schemas import DIMENSIONS, Battlecard, CitedPoint, CompanyProfile, Dimension, Report, Source
from app.titles import title_case

FONTS = Path(__file__).parent / "assets" / "fonts"

TARGET, RIVAL, OTHER = "#257de0", "#f47230", "#b9b9b4"
INK, INK_2, INK_3, LINE, SURFACE_2 = "#191919", "#5c5c5c", "#6f6f6b", "#e6e6e2", "#f0f0ec"
HEAT = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced", "#2370cd", "#1b64be", "#1757ac"]
SEVERITY = {"high": ("#dc3c3d", "High"), "medium": ("#f18a59", "Medium"), "low": ("#fbb315", "Low")}
SHORT_LABEL: dict[str, str] = {
    "Market position": "Market",
    "Product portfolio": "Products",
    "Technology & innovation": "Technology",
    "Pricing power": "Pricing",
    "Operations & supply chain": "Operations",
    "Brand & customer sentiment": "Brand",
}


def e(value: object) -> str:
    return escape(str(value), quote=True)


def safe_url(url: str) -> str | None:
    """Only absolute http(s) links make it into the PDF."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    return url.strip() if parts.scheme in ("http", "https") and parts.netloc else None


def _font_file(url: str) -> Path | None:
    """The bundled font a file:// URL names, or None for anything else."""
    parts = urlsplit(url)
    if parts.scheme != "file" or parts.netloc not in ("", "localhost"):
        return None
    path = Path(unquote(parts.path)).resolve()
    return path if path.parent == FONTS.resolve() and path.suffix == ".ttf" and path.is_file() else None


JPEG_DATA = "data:image/jpeg;base64,"


def _fonts_only_fetcher() -> Any:
    """A WeasyPrint URL fetcher that loads the bundled fonts, and the news thumbnails this
    module embeds as JPEG data URIs, and refuses everything else (no network, no other files),
    whatever the report's text contains."""
    from weasyprint.urls import URLFetcher, URLFetcherResponse

    class FontsOnly(URLFetcher):  # type: ignore[misc]
        def __init__(self) -> None:
            super().__init__(allowed_protocols=["file"], allow_redirects=False)

        def fetch(self, url: str, headers: dict[str, str] | None = None) -> Any:
            if url.startswith(JPEG_DATA):
                return URLFetcherResponse(url, base64.b64decode(url[len(JPEG_DATA) :]), {"Content-Type": "image/jpeg"})
            if _font_file(url) is None:
                raise ValueError(f"The report PDF doesn't load outside resources: {url[:80]}")
            return super().fetch(url, headers)

    return FontsOnly()


# ------------------------------------------------------------------ scores and charts
def average(company: CompanyProfile) -> float:
    return sum(s.score for s in company.scores) / len(company.scores) if company.scores else 0.0


def score_of(company: CompanyProfile, dimension: Dimension) -> int:
    return next((s.score for s in company.scores if s.dimension == dimension), 0)


def roles(report: Report) -> dict[str, str]:
    """Each company's colour role: the target, its strongest rival, or another rival."""
    rivals = sorted((c for c in report.companies if not c.is_target), key=average, reverse=True)
    out = {c.name: "target" for c in report.companies if c.is_target}
    for i, c in enumerate(rivals):
        out[c.name] = "rival" if i == 0 else "other"
    return out


COLOR = {"target": TARGET, "rival": RIVAL, "other": OTHER}


def radar_svg(report: Report) -> str:
    width, height, cx, cy, radius = 380, 330, 190, 165, 108
    n = len(DIMENSIONS)

    def point(i: int, value: float) -> tuple[float, float]:
        angle = -math.pi / 2 + 2 * math.pi * i / n
        r = radius * value / 10
        return cx + r * math.cos(angle), cy + r * math.sin(angle)

    box = f'viewBox="0 0 {width} {height}" width="{width * 0.24:.0f}mm" height="{height * 0.24:.0f}mm"'
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" {box}>']
    for ring in (2, 4, 6, 8, 10):
        pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in (point(i, ring) for i in range(n)))
        parts.append(f'<polygon points="{pts}" fill="none" stroke="{LINE}" stroke-width="1"/>')
    for i, dimension in enumerate(DIMENSIONS):
        x, y = point(i, 10)
        parts.append(f'<line x1="{cx}" y1="{cy}" x2="{x:.1f}" y2="{y:.1f}" stroke="{LINE}" stroke-width="1"/>')
        lx, ly = point(i, 11.9)
        anchor = "middle" if abs(lx - cx) < 4 else ("start" if lx > cx else "end")
        parts.append(
            f'<text x="{lx:.1f}" y="{ly + 4:.1f}" text-anchor="{anchor}" font-size="12.5" font-family="Inter"'
            f' fill="{INK_2}">'
            f"{e(SHORT_LABEL.get(dimension, dimension))}</text>"
        )
    role = roles(report)
    order = {"other": 0, "rival": 1, "target": 2}  # the target drawn last, on top
    for company in sorted(report.companies, key=lambda c: order[role[c.name]]):
        kind = role[company.name]
        pts = " ".join(
            f"{x:.1f},{y:.1f}" for x, y in (point(i, score_of(company, d)) for i, d in enumerate(DIMENSIONS))
        )
        color = COLOR[kind]
        if kind == "other":
            parts.append(
                f'<polygon points="{pts}" fill="none" stroke="#8d8d88" stroke-width="1.2" stroke-dasharray="3 3"/>'
            )
        else:
            opacity = "0.16" if kind == "target" else "0.08"
            parts.append(
                f'<polygon points="{pts}" fill="{color}" fill-opacity="{opacity}" stroke="{color}" stroke-width="2"'
                ' stroke-linejoin="round"/>'
            )
            for i, d in enumerate(DIMENSIONS):
                x, y = point(i, score_of(company, d))
                parts.append(
                    f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3" fill="{color}" stroke="#ffffff" stroke-width="1.5"/>'
                )
    parts.append("</svg>")
    return "".join(parts)


def legend(report: Report) -> str:
    role = roles(report)
    items = []
    for company in sorted(report.companies, key=lambda c: (role[c.name] != "target", role[c.name] != "rival")):
        kind = role[company.name]
        swatch = (
            '<span class="swatch dashed"></span>'
            if kind == "other"
            else f'<span class="swatch" style="background:{COLOR[kind]}"></span>'
        )
        items.append(f"<li>{swatch}{e(company.name)}</li>")
    return f'<ul class="legend">{"".join(items)}</ul>'


def standings(report: Report) -> str:
    role = roles(report)
    rows = []
    for rank, company in enumerate(sorted(report.companies, key=average, reverse=True), start=1):
        value = average(company)
        color = COLOR[role[company.name]]
        rows.append(
            f'<tr><td class="rank">{rank}</td><td class="who">{e(company.name)}</td>'
            f'<td class="bar"><div class="track"><div class="fill" style="width:{value * 10:.1f}%;background:{color}">'
            f'</div></div></td><td class="num">{value:.1f}</td></tr>'
        )
    return f'<table class="standings">{"".join(rows)}</table>'


def score_matrix(report: Report) -> str:
    head = "".join(f"<th>{e(SHORT_LABEL.get(d, d))}</th>" for d in DIMENSIONS)
    rows = []
    for company in report.companies:
        cells = []
        for d in DIMENSIONS:
            score = max(1, min(10, score_of(company, d)))
            fg = "#ffffff" if score >= 8 else INK
            cells.append(f'<td style="background:{HEAT[score - 1]};color:{fg}">{score}</td>')
        name = f"<strong>{e(company.name)}</strong>" if company.is_target else e(company.name)
        rows.append(f'<tr><th class="who">{name}</th>{"".join(cells)}<td class="avg">{average(company):.1f}</td></tr>')
    return (
        f'<table class="matrix"><thead><tr><th></th>{head}<th>Average</th></tr></thead>'
        f"<tbody>{''.join(rows)}</tbody></table>"
    )


def score_reasons(report: Report) -> str:
    """Why each company got each score, by dimension: the reasoning the web page shows on hover,
    in print."""
    blocks = []
    for d in DIMENSIONS:
        rows = []
        for company in report.companies:
            s = next((x for x in company.scores if x.dimension == d), None)
            if s is None:
                continue
            name = f"<strong>{e(company.name)}</strong>" if company.is_target else e(company.name)
            rows.append(f'<tr><th class="who">{name}</th><td class="num">{s.score}</td><td>{e(s.rationale)}</td></tr>')
        if rows:
            blocks.append(f'<div class="reason"><h3>{e(d)}</h3><table class="reasons">{"".join(rows)}</table></div>')
    return "".join(blocks)


# ------------------------------------------------------------------ text
def cites(ids: list[int], known: set[int]) -> str:
    links = [f'<a href="#src-{i}">{i}</a>' for i in ids if i in known]
    return f'<sup class="cite">[{", ".join(links)}]</sup>' if links else ""


def points(items: list[CitedPoint], known: set[int]) -> str:
    return "<ul>" + "".join(f"<li>{e(p.text)}{cites(p.source_ids, known)}</li>" for p in items) + "</ul>"


def numbers_by_company(report: Report, news: bool = False) -> list[tuple[str, list[Source]]]:
    """The sources with figures (structured data), by company in the report's order; with `news`,
    the news articles instead (they have a section of their own)."""

    def norm(name: str) -> str:
        return " ".join(re.sub(r"[^a-z0-9]+", " ", name.lower()).split())

    groups: dict[str, list[Source]] = {}
    for s in report.sources:
        if s.data and s.data.rows and (s.data.provider == NEWS_PROVIDER) == news:
            groups.setdefault(s.data.company, []).append(s)
    order = [norm(c.name) for c in report.companies]
    return sorted(groups.items(), key=lambda g: order.index(norm(g[0])) if norm(g[0]) in order else len(order))


LONG_VALUE = 40  # characters: longer than a figure that stays on one line


def figure_row(label: str, value: str) -> str:
    """One row of "By the Numbers": "FY2024 $1.12B · FY2025 $1.31B" a figure to a line beside its
    label; text too long for that (an archived pricing page's price mentions, joined by " | ")
    gets the row to itself, the label above and each part wrapping across the full width."""
    parts = re.split(r" · | \| ", value)
    if any(len(part) > LONG_VALUE for part in parts):
        lines = "".join(f'<div class="part">{e(part)}</div>' for part in parts)
        return f'<tr><td class="long" colspan="2"><div class="what">{e(label)}</div>{lines}</td></tr>'
    return f"<tr><th>{e(label)}</th><td>{'<br>'.join(e(part) for part in parts)}</td></tr>"


def products_html(report: Report, known: set[int]) -> str:
    """ "Products and Sales": the subject company's products, each with its sales as the sources give them."""
    if not report.products:
        return ""
    rows = "".join(
        f'<tr><td><strong>{e(p.name)}</strong><div class="meta">{e(p.description)}</div></td>'
        f"<td>{e(p.sales)}{cites(p.source_ids, known)}</td></tr>"
        for p in report.products
    )
    return (
        f'<h2>Products and Sales</h2><p class="meta">{e(report.company)}\'s products and product lines, '
        "biggest first, with their sales as the sources state them.</p>"
        f'<table class="figures products"><tr><th>Product</th><th>Sales</th></tr>{rows}</table>'
    )


def numbers_html(report: Report, known: set[int]) -> str:
    """ "By the Numbers": each company's figures from structured sources, as the sources gave them."""
    out = []
    for company, sources in numbers_by_company(report):
        parts = [f"<h3>{e(company)}</h3>"]
        for s in sources:
            assert s.data is not None
            rows = "".join(figure_row(r.label, r.value) for r in s.data.rows)
            parts.append(
                f'<div class="label">{e(s.data.provider)}{cites([s.id], known)}</div><table class="figures">{rows}</table>'
            )
        out.append(f'<div class="numbers">{"".join(parts)}</div>')
    if not out:
        return ""
    return (
        '<h2>By the Numbers</h2><p class="meta">Figures straight from structured sources (SEC filings, job '
        "boards, the App Store and others), shown exactly as each source gave them.</p>" + "".join(out)
    )


def news_html(report: Report, known: set[int], images: dict[str, bytes] | None = None) -> str:
    """ "In the News": each company's recent articles from the news lookup, newest first, with
    each article's thumbnail when one was found (`images`, by article URL: app/news_images.py)."""
    out = []
    for company, sources in numbers_by_company(report, news=True):
        items = []
        for s in sorted(sources, key=lambda s: s.data.rows[0].label if s.data else "", reverse=True):
            assert s.data is not None
            day, outlet = s.data.rows[0].label, s.data.rows[0].value
            thumb = (images or {}).get(s.url)
            picture = f'<img class="thumb" alt="" src="{JPEG_DATA}{base64.b64encode(thumb).decode()}">' if thumb else ""
            items.append(
                f'<li>{picture}<span class="when">{e(day)} · {e(outlet)}</span> {e(s.title)}{cites([s.id], known)}</li>'
            )
        out.append(f'<div class="numbers"><h3>{e(company)}</h3><ul class="news">{"".join(items)}</ul></div>')
    if not out:
        return ""
    return (
        '<h2>In the News</h2><p class="meta">Recent articles about each company from the last three months, '
        "newest first.</p>" + "".join(out)
    )


def badge(label: str, color: str) -> str:
    return f'<span class="badge"><span class="dot" style="background:{color}"></span>{e(label)}</span>'


def _face(family: str, weight: int, file: str) -> str:
    return f'@font-face {{ font-family: "{family}"; font-weight: {weight}; src: url("{(FONTS / file).as_uri()}"); }}'


FONT_FACES = "\n".join(
    _face(family, weight, file)
    for family, weight, file in (
        ("Inter", 400, "Inter-400.ttf"),
        ("Inter", 600, "Inter-600.ttf"),
        ("Inter", 700, "Inter-700.ttf"),
        ("Source Serif 4", 600, "SourceSerif4-600.ttf"),
    )
)

STYLE = (
    FONT_FACES
    + f"""
@page {{
  size: A4; margin: 18mm 17mm 20mm;
  @bottom-left {{ content: string(company) " · Competitor Analysis"; font: 8pt Inter; color: {INK_3}; }}
  @bottom-right {{ content: "Page " counter(page) " of " counter(pages); font: 8pt Inter; color: {INK_3}; }}
}}
@page :first {{ @bottom-left {{ content: "Compete · AI Competitor Analysis"; }} }}
html {{ font-family: Inter, sans-serif; font-size: 9.6pt; line-height: 1.5; color: {INK}; }}
h1, h2, h3 {{ font-family: "Source Serif 4", serif; font-weight: 600; line-height: 1.2; margin: 0; }}
h1 {{ font-size: 30pt; string-set: company content(); margin-top: 4mm; }}
h2 {{ font-size: 15pt; margin: 9mm 0 3mm; padding-top: 3mm; border-top: 1px solid {LINE}; break-after: avoid; }}
h3 {{ font-size: 11pt; margin: 0 0 1.5mm; break-after: avoid; }}
p {{ margin: 0 0 2.5mm; }}
ul {{ margin: 0 0 2mm; padding-left: 4.5mm; }}
li {{ margin-bottom: 1.2mm; }}
a {{ color: #1b64be; text-decoration: none; }}
.eyebrow {{ font-size: 8pt; font-weight: 600; letter-spacing: .08em; text-transform: uppercase; color: {INK_2}; }}
.meta {{ color: {INK_2}; font-size: 9pt; }}
.headline {{ font-family: "Source Serif 4", serif; font-size: 14pt; line-height: 1.35; color: {INK_2}; margin: 4mm 0 6mm; }}
.stats {{ display: flex; gap: 9mm; margin: 0 0 6mm; }}
.stats div {{ font-size: 8pt; color: {INK_2}; }}
.stats strong {{ display: block; font-size: 13pt; color: {INK}; }}
.box {{ background: {SURFACE_2}; border-radius: 3mm; padding: 4mm 5mm; margin-bottom: 4mm; }}
.box p:last-child {{ margin-bottom: 0; }}
.lead {{ font-size: 10.5pt; }}
.cite {{ font-size: 6.5pt; color: {INK_3}; margin-left: .5mm; }}
.cite a {{ color: {INK_3}; }}
.charts {{ display: flex; gap: 6mm; align-items: flex-start; break-inside: avoid; }}
.charts > div {{ flex: 1; }}
.legend {{ list-style: none; padding: 0; margin: 1mm 0 0; display: flex; flex-wrap: wrap; gap: 1mm 4mm; font-size: 8pt; color: {INK_2}; }}
.swatch {{ display: inline-block; width: 3mm; height: 3mm; border-radius: 1mm; margin-right: 1.2mm; vertical-align: -.4mm; }}
.swatch.dashed {{ border: 1px dashed #8d8d88; width: 2.6mm; height: 2.6mm; }}
table {{ border-collapse: collapse; width: 100%; }}
.standings td {{ padding: 1.4mm 0; vertical-align: middle; font-size: 8.8pt; }}
.standings .rank {{ width: 5mm; color: {INK_3}; }}
.standings .who {{ width: 36%; padding-right: 2mm; }}
.standings .track {{ height: 2.2mm; background: {SURFACE_2}; border-radius: 1.1mm; }}
.standings .fill {{ height: 2.2mm; border-radius: 1.1mm; }}
.standings .num {{ width: 9mm; text-align: right; font-weight: 600; }}
.matrix {{ margin-top: 3mm; font-size: 8.5pt; break-inside: avoid; }}
.matrix th, .matrix td {{ border: 1.5px solid #ffffff; padding: 1.8mm 1.5mm; text-align: center; }}
.matrix thead th {{ font-weight: 600; font-size: 7.5pt; color: {INK_2}; }}
.matrix th.who {{ text-align: left; font-weight: 400; }}
.matrix td.avg {{ font-weight: 600; background: {SURFACE_2}; }}
.reason {{ break-inside: avoid; margin-top: 4mm; }}
.reasons {{ font-size: 8.8pt; }}
.reasons th, .reasons td {{ padding: 1mm 0; vertical-align: top; text-align: left; border-top: 1px solid {LINE}; }}
.reasons th.who {{ width: 30%; padding-right: 2mm; font-weight: 400; }}
.reasons td.num {{ width: 8mm; font-weight: 600; }}
.company {{ break-inside: avoid; margin-bottom: 5mm; }}
.numbers {{ break-inside: avoid; margin-bottom: 5mm; }}
.figures {{ font-size: 8.8pt; margin-bottom: 2mm; }}
.figures th, .figures td {{ padding: 1mm 0; vertical-align: top; border-top: 1px solid {LINE}; }}
.figures th {{ text-align: left; font-weight: 400; color: {INK_2}; width: 42%; padding-right: 2mm; }}
.figures td {{ text-align: right; font-weight: 600; }}
.figures td.long {{ text-align: left; font-weight: 400; overflow-wrap: anywhere; }}
.figures td.long .what {{ color: {INK_2}; font-weight: 600; }}
.figures td.long .part {{ margin-top: 0.8mm; }}
.products {{ width: 100%; }} .products th {{ text-align: left; font-size: 8pt; color: {INK_2}; padding: 1mm 2mm 1mm 0; }}
.products td {{ vertical-align: top; padding: 1.5mm 2mm 1.5mm 0; border-top: 1px solid {LINE}; }}
.products td:first-child {{ width: 55%; }}
.news {{ list-style: none; padding: 0; margin: 0 0 2mm; font-size: 8.8pt; }}
.news li {{ padding: 1mm 0; border-top: 1px solid {LINE}; }}
.news .when {{ display: block; color: {INK_2}; font-size: 8pt; }}
.news li::after {{ content: ""; display: block; clear: both; }}
.news .thumb {{ float: left; width: 18mm; height: 12mm; margin: 0.4mm 2.5mm 0 0; border-radius: 1mm; object-fit: cover; }}
.primary {{ color: {INK_2}; font-weight: 600; }}
.bcard {{ break-before: page; }}
.bcard .cols {{ display: flex; gap: 6mm; }} .bcard .cols > div {{ flex: 1; }}
.bcard h3 {{ font-size: 10.5pt; margin: 4mm 0 1mm; }}
.bcard .title {{ font-size: 18pt; margin-top: 1mm; }}
.company .tagline {{ color: {INK_2}; font-style: italic; margin-bottom: 1.5mm; }}
.cols {{ display: flex; gap: 6mm; }}
.cols > div {{ flex: 1; }}
.label {{ font-size: 8pt; font-weight: 600; text-transform: uppercase; letter-spacing: .06em; color: {INK_2}; margin: 1.5mm 0 1mm; }}
/* Full-width blocks, one under another: WeasyPrint can't split a flex container across pages
   (it moved the whole SWOT to the next page, leaving the heading alone on a blank one). */
.swot > div {{ background: {SURFACE_2}; border-radius: 3mm; padding: 3.5mm 4mm; margin-bottom: 4mm; break-inside: avoid; }}
.item {{ break-inside: avoid; margin-bottom: 3.5mm; }}
.badge {{ font-size: 7.5pt; font-weight: 600; color: {INK_2}; margin-right: 2mm; }}
.badge .dot {{ display: inline-block; width: 2mm; height: 2mm; border-radius: 1mm; margin-right: 1mm; }}
.sources {{ font-size: 8pt; padding-left: 6mm; }}
.sources li {{ margin-bottom: 1mm; }}
.sources .domain {{ color: {INK_3}; }}
.url {{ word-break: break-all; }}
.locked {{ border: 1px dashed #8d8d88; border-radius: 3mm; padding: 4mm 5mm; margin-bottom: 4mm; break-inside: avoid; }}
.locked strong {{ display: block; margin-bottom: 1mm; }}
.locked p {{ color: {INK_2}; margin: 0; }}
.method {{ font-size: 8pt; color: {INK_2}; margin-top: 5mm; }}
"""
)


def plural(n: int, one: str, many: str | None = None) -> str:
    return f"{n} {one if n == 1 else (many or one + 's')}"


def upgrade_box(title: str, detail: str, pricing: str | None) -> str:
    """Where a free account's copy leaves something out (app/free_tier.py)."""
    where = f' at <a href="{e(pricing)}">{e(pricing)}</a>' if pricing else ""
    return f'<div class="locked"><strong>{e(title_case(title))}</strong><p>{e(detail)} Upgrade to Pro{where} to see it.</p></div>'


def report_html(
    report: Report,
    report_url: str | None = None,
    cards: list[Battlecard] | None = None,
    images: dict[str, bytes] | None = None,
) -> str:
    """The report as print HTML; `cards`: its rivals' battlecards, each on a page of its own
    after the conclusion (a free copy gets an upgrade box there instead); `images`: the news
    thumbnails, by article URL."""
    known = {s.id for s in report.sources}
    generated = report.generated_at.astimezone(UTC).strftime("%-d %B %Y")
    rivals = sum(1 for c in report.companies if not c.is_target)
    link = safe_url(report_url) if report_url else None

    companies = []
    for c in report.companies:
        companies.append(
            f'<div class="company"><h3>{e(c.name)}{" (This Report)" if c.is_target else ""}</h3>'
            f'<div class="tagline">{e(c.tagline)}</div><p>{e(c.description)}</p>'
            f'<div class="cols"><div><div class="label">Strengths</div>{points(c.strengths, known)}</div>'
            f'<div><div class="label">Weaknesses</div>{points(c.weaknesses, known)}</div></div></div>'
        )
    swot = "".join(
        f"<div><h3>{title}</h3>{points(items, known)}</div>"
        for title, items in (
            ("Strengths", report.swot.strengths),
            ("Weaknesses", report.swot.weaknesses),
            ("Opportunities", report.swot.opportunities),
            ("Threats", report.swot.threats),
        )
    )
    risks = "".join(
        f'<div class="item">{badge(SEVERITY[r.severity][1] + " severity", SEVERITY[r.severity][0])}'
        f"<h3>{e(title_case(r.title))}{cites(r.source_ids, known)}</h3><p>{e(r.description)}</p></div>"
        for r in report.risks
    )
    recommendations = "".join(
        f'<div class="item"><span class="badge">{e(r.priority.capitalize())} priority · {e(r.horizon)}</span>'
        f"<h3>{e(title_case(r.title))}{cites(r.source_ids, known)}</h3><p>{e(r.rationale)}</p></div>"
        for r in report.recommendations
    )
    locked = report.locked
    if locked:  # a free account's copy: placeholders where the full report has more
        pricing = safe_url(link.split("/r/")[0] + "/pricing") if link and "/r/" in link else None
        if locked.rivals:
            companies.append(
                upgrade_box(
                    f"{plural(locked.rivals, 'more competitor')} in the full report",
                    "Free reports profile the two closest competitors. Pro profiles every competitor, "
                    "with their scores, strengths and weaknesses.",
                    pricing,
                )
            )
        risks = upgrade_box(
            "Risks are a Pro feature",
            f"The full report lists {plural(locked.risks, 'risk')}, rated by severity, each with its sources.",
            pricing,
        )
        recommendations = upgrade_box(
            "Recommendations are a Pro feature",
            f"The full report has {plural(locked.recommendations, 'recommendation')}, each with a priority "
            "and a timeline.",
            pricing,
        )
        swot = upgrade_box(
            "The SWOT analysis is a Pro feature",
            f"The full report has a SWOT analysis of {plural(locked.swot, 'point')}: strengths, weaknesses, "
            "opportunities and threats, each with its sources.",
            pricing,
        )
    if locked:
        battlecards = "<h2>Battlecards</h2>" + upgrade_box(
            "Battlecards are a Pro feature",
            "Pro adds a one-page sales battlecard for every competitor: why you win, why they win, "
            "pricing, objections with answers, and questions that expose their weak spots.",
            pricing,
        )
    else:
        battlecards = "".join(
            f'<section class="bcard">{"<h2>Battlecards</h2>" if n == 0 else ""}'
            f"{battlecard_body(card, known, standalone=False)}</section>"
            for n, card in enumerate(cards or [])
        )
    sources = []
    for s in report.sources:
        url = safe_url(s.url)
        title = f'<a href="{e(url)}">{e(s.title)}</a>' if url else e(s.title)
        primary = ""
        if s.data and s.data.provider == NEWS_PROVIDER:  # an article: not primary data
            primary = f' <span class="primary">· News, {e(s.data.rows[0].label if s.data.rows else "recent")}</span>'
        elif s.data:
            primary = f' <span class="primary">· Primary data: {e(s.data.provider)}</span>'
        sources.append(
            f'<li id="src-{s.id}" value="{s.id}">{title} <span class="domain">{e(s.domain)}</span>{primary}</li>'
        )

    sources_html = (
        upgrade_box(
            "Sources are a Pro feature",
            f"Every point in the full report links to the page it came from: {plural(locked.sources, 'source')} "
            "for the parts shown here.",
            pricing,
        )
        if locked
        else f'<ol class="sources">{"".join(sources)}</ol>'
    )
    online = f' Read it online at <a class="url" href="{e(link)}">{e(link)}</a>.' if link else ""
    sentence = report.stats.verification.sentence() if report.stats.verification else None
    verified = f" {e(sentence)}" if sentence else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{e(report.company)} Competitor Analysis</title>
<style>{STYLE}</style></head><body>
<div class="eyebrow">Competitor analysis · {e(report.sector)}</div>
<h1>{e(report.company)}</h1>
<p class="headline">{e(report.headline)}</p>
<div class="stats">
  <div><strong>{rivals}</strong>Rivals analyzed</div>
  <div><strong>{len(report.sources) + (locked.sources if locked else 0)}</strong>Sources cited</div>
  <div><strong>{len(report.stats.queries)}</strong>Web searches</div>
  <div><strong>{e(generated)}</strong>Generated</div>
</div>
<div class="box"><div class="eyebrow">Executive summary</div><p class="lead">{e(report.executive_summary)}</p></div>
<h2>Key Findings</h2>{points(report.key_findings, known)}
<h2>Positioning</h2>
<div class="charts">
  <div>{radar_svg(report)}{legend(report)}</div>
  <div><div class="label">Overall Standing</div><p class="meta">Average of the six scores, out of 10.</p>{standings(report)}</div>
</div>
<div class="label" style="margin-top:5mm">Scores by Dimension</div>
{score_matrix(report)}
<div class="label" style="margin-top:6mm">Why These Scores</div>
<p class="meta">Each score out of 10, relative to the other companies in this report.</p>
{score_reasons(report)}
<h2>Market</h2><p>{e(report.sector_overview)}</p>
<h2>Companies</h2>{"".join(companies)}
{products_html(report, known)}
{numbers_html(report, known)}
{news_html(report, known, images)}
<h2>SWOT: {e(report.company)}</h2>{swot if locked else f'<div class="swot">{swot}</div>'}
<h2>Risks</h2>{risks}
<h2>Recommendations</h2>{recommendations}
<h2>Conclusion</h2><p>{e(report.conclusion)}</p>
{battlecards}
<h2>Sources</h2>{sources_html}
<p class="method">Researched and written by Compete's AI agents ({e(report.stats.model)}) from live web
sources on {e(generated)}, from {len(report.stats.queries)} web searches. Scores are relative to the
companies in this report.{verified} Check important facts against the sources.{online}</p>
</body></html>"""


def battlecard_body(card: Battlecard, known: set[int], *, standalone: bool) -> str:
    """A battlecard's contents: on a page of its own (`standalone`, with its sources listed) or
    in the report's PDF, where its numbers link to the report's own sources."""
    objections = "".join(
        f"<li><strong>“{e(o.objection)}”</strong> {e(o.response)}{cites(o.source_ids, known)}</li>"
        for o in card.objections
    )
    checked = (
        f"Fact-checked: {card.checked} cited points checked against their sources"
        + (f"; {card.removed} left out." if card.removed else ".")
        if card.checked
        else ""
    )

    def section(title: str, items: list[CitedPoint]) -> str:
        return f"<div><h3>{title_case(title)}</h3>{points(items, known)}</div>" if items else ""

    if standalone:
        sources = "".join(
            f'<li value="{s.id}">{e(s.title)} <span class="domain">{e(s.domain)}</span></li>' for s in card.sources
        )
        method = f'<p class="method">{e(checked)} Sources (numbered as in the full report):</p><ol class="sources">{sources}</ol>'
        title = f'<h1 style="font-size:22pt">{e(card.company)} vs {e(card.rival)}</h1>'
    else:
        method = f'<p class="method">{e(checked)} Numbers refer to the sources at the end of this report.</p>'
        title = f'<h3 class="title">{e(card.company)} vs {e(card.rival)}</h3>'
    return f"""<div class="eyebrow">Battlecard · {e(card.generated_at.strftime("%-d %B %Y"))}</div>
{title}
<p class="headline" style="margin:2mm 0 4mm">{e(card.summary)}</p>
<div class="cols">{section("Why we win", card.why_we_win)}{section("Why they win", card.why_they_win)}</div>
<div class="cols">{section("Pricing", card.pricing)}{section("Recent moves", card.recent_moves)}</div>
{f"<h3>Objections</h3><ul>{objections}</ul>" if objections else ""}
{section("Questions that expose their weak spots", card.landmines)}
{method}"""


def battlecard_html(card: Battlecard) -> str:
    """One page: the target against one rival, every point with its source number."""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{e(card.company)} vs {e(card.rival)} Battlecard</title>
<style>{STYLE}
@page {{ size: A4; margin: 14mm 15mm; @bottom-left {{ content: none; }} @bottom-right {{ content: none; }} }}
.cols {{ display: flex; gap: 6mm; }} .cols > div {{ flex: 1; }}
h3 {{ font-size: 10.5pt; margin: 4mm 0 1mm; }}
</style></head><body>
{battlecard_body(card, {s.id for s in card.sources}, standalone=True)}
</body></html>"""


def render_battlecard_pdf(card: Battlecard) -> bytes:
    from weasyprint import HTML

    pdf: bytes = HTML(string=battlecard_html(card), url_fetcher=_fonts_only_fetcher()).write_pdf()
    return pdf


def render_pdf(
    report: Report,
    report_url: str | None = None,
    cards: list[Battlecard] | None = None,
    images: dict[str, bytes] | None = None,
) -> bytes:
    """The report as PDF bytes. CPU-bound (about a second): run it in a thread."""
    from weasyprint import HTML

    html = report_html(report, report_url, cards, images)
    pdf: bytes = HTML(string=html, url_fetcher=_fonts_only_fetcher()).write_pdf()
    return pdf


def selftest() -> None:
    """Renders a small built-in report and checks the PDF and its fonts: run in the built
    image by CI (`python -m app.report_pdf --selftest`), so a missing system library or font
    fails the build instead of a user's email."""
    from datetime import datetime

    from app.schemas import DimensionScore, Recommendation, Risk, RunStats, Source, Swot

    def company(name: str, target: bool, score: int) -> CompanyProfile:
        point = [CitedPoint(text=f"{name} point.", source_ids=[1])]
        scores = [DimensionScore(dimension=d, score=score, rationale="Test.") for d in DIMENSIONS]
        return CompanyProfile(
            name=name,
            is_target=target,
            tagline="Test.",
            description="Test.",
            strengths=point,
            weaknesses=point,
            scores=scores,
        )

    point = [CitedPoint(text="Ünïcödé “quotes” — dashes €1.5bn.", source_ids=[1])]
    report = Report(
        slug="selftest",
        company="Selftest Corp",
        sector="Testing",
        generated_at=datetime.now(UTC),
        headline="A test.",
        executive_summary="Test.",
        sector_overview="Test.",
        key_findings=point,
        companies=[company("Selftest Corp", True, 8), company("Rival A", False, 6), company("Rival B", False, 4)],
        swot=Swot(strengths=point, weaknesses=point, opportunities=point, threats=point),
        risks=[Risk(title="Risk", description="Test.", severity="high", source_ids=[1])],
        recommendations=[Recommendation(title="Do", rationale="Test.", priority="high", horizon="0-6 months")],
        conclusion="Test.",
        sources=[Source(id=1, title="Source", url="https://example.com", domain="example.com")],
        stats=RunStats(
            model="test", research_rounds=1, queries=["q"], duration_seconds=1, input_tokens=1, output_tokens=1
        ),
    )
    loaded: set[str] = set()
    global _font_file
    real = _font_file

    def spy(url: str) -> Path | None:
        found = real(url)
        if found:
            loaded.add(found.name)
        return found

    _font_file = spy
    try:
        pdf = render_pdf(report, "https://example.com/r/selftest")
    finally:
        _font_file = real
    expected = {"Inter-400.ttf", "Inter-600.ttf", "Inter-700.ttf", "SourceSerif4-600.ttf"}
    if not pdf.startswith(b"%PDF-") or len(pdf) < 10_000 or loaded != expected:
        raise SystemExit(f"Report PDF selftest failed: {len(pdf)} bytes, fonts loaded {sorted(loaded)}")
    print(f"Report PDF selftest passed: {len(pdf):,} bytes, fonts {', '.join(sorted(loaded))}")


if __name__ == "__main__":  # pragma: no cover - CI's image check, and a local preview
    if sys.argv[1:] == ["--selftest"]:
        selftest()
    else:
        source, target = Path(sys.argv[1]), Path(sys.argv[2])
        target.write_bytes(render_pdf(Report.model_validate_json(source.read_text())))
        print(f"Wrote {target}")
