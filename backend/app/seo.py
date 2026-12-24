"""For search engines and link previews.

  GET /api/seo/sitemap.xml          served at /sitemap.xml (deploy/Caddyfile)
  GET /api/seo/report-page/r/{slug} what /r/{slug} serves (deploy/Caddyfile)

The sitemap lists the public pages and the featured sample reports, the only reports that
open without an account, with when each was last generated. robots.txt (in the frontend's
public files) points crawlers here and keeps them out of the pages behind an account.

A report page is the app's own HTML shell (the web container's index.html, cached for a few
minutes), so it runs the app as before. For a featured report, its "seo:page" region gets the
report's title, description, canonical URL and preview tags, and its "seo:content" <noscript>
gets the report as plain HTML, for crawlers that don't run JavaScript. Any other report gets
the shell unchanged: nothing about a private report is ever in the HTML. If the shell can't
be fetched, the answer is a 503 and Caddy serves the plain shell itself.
"""

import json
import logging
import time
from datetime import UTC, datetime
from html import escape as html_escape
from xml.sax.saxutils import escape

import httpx
from fastapi import APIRouter, HTTPException, Request, Response

from app.schemas import Report
from app.store import Store
from app.titles import title_case

log = logging.getLogger("compete.seo")

SHELL_SECONDS = 300
_shell: dict[str, tuple[str, float]] = {}  # url -> (html, fetched at)

DOCS_PAGES = ["product", "architecture", "design", "results", "case-study", "verifier", "dataset"]
DOCS_PAGES += ["development", "deployment", "incidents"]

PUBLIC_PAGES = [  # (path, how often it changes, priority)
    ("/", "weekly", "1.0"),
    ("/pricing", "monthly", "0.8"),
    ("/quality", "weekly", "0.7"),
    ("/docs/api", "monthly", "0.6"),
    # The docs site (frontend/docs-site/prepare.mjs PAGES), served by the web container.
    ("/docs/", "weekly", "0.6"),
    *((f"/docs/{page}", "weekly", "0.5") for page in DOCS_PAGES),
    ("/signup", "yearly", "0.5"),
    ("/terms", "yearly", "0.2"),
    ("/privacy", "yearly", "0.2"),
]

router = APIRouter()


@router.get("/api/seo/sitemap.xml", response_class=Response, responses={200: {"content": {"application/xml": {}}}})
async def sitemap(request: Request) -> Response:
    store: Store = request.app.state.store
    site = (request.app.state.settings.public_url or str(request.base_url)).rstrip("/")
    entries: list[tuple[str, datetime | None, str, str]] = [
        (f"{site}{path}", None, freq, priority) for path, freq, priority in PUBLIC_PAGES
    ]
    for sample in await store.summaries(featured=True, limit=100):
        entries.append((f"{site}/r/{sample.slug}", sample.generated_at, "weekly", "0.7"))
    urls = []
    for loc, lastmod, freq, priority in entries:
        modified = f"<lastmod>{lastmod.astimezone(UTC).date().isoformat()}</lastmod>" if lastmod else ""
        urls.append(
            f"<url><loc>{escape(loc)}</loc>{modified}<changefreq>{freq}</changefreq><priority>{priority}</priority></url>"
        )
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>\n"
    )
    return Response(
        body,
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600", "Last-Modified": _http_date(datetime.now(UTC))},
    )


def _http_date(when: datetime) -> str:
    return when.strftime("%a, %d %b %Y %H:%M:%S GMT")


# ------------------------------------------------------------------ report pages
async def _site_shell(url: str) -> str:
    cached = _shell.get(url)
    if cached and time.monotonic() - cached[1] < SHELL_SECONDS:
        return cached[0]
    try:
        async with httpx.AsyncClient(timeout=3) as http:
            response = await http.get(url)
        response.raise_for_status()
    except httpx.HTTPError as exc:
        if cached:  # stale is better than nothing
            return cached[0]
        log.warning("Couldn't fetch the site shell from %s: %s", url, exc)
        raise HTTPException(503, "The page shell isn't available.") from None
    _shell[url] = (response.text, time.monotonic())
    return response.text


def _region(html: str, name: str, content: str) -> str:
    start, end = html.find(f"<!-- {name} -->"), html.find(f"<!-- /{name} -->")
    if start < 0 or end < 0:
        return html
    return html[: start + len(f"<!-- {name} -->")] + "\n" + content + "\n    " + html[end:]


def _e(text: str) -> str:
    return html_escape(text, quote=True)


def report_head(report: Report, url: str) -> str:
    title = f"{report.company} Competitor Analysis · Compete"
    rivals = [c.name for c in report.companies if not c.is_target]
    against = f" against {', '.join(rivals[:4])}" if rivals else ""
    description = f"{report.headline} An AI competitor analysis of {report.company}{against}, with every claim cited."
    data = {
        "@context": "https://schema.org",
        "@type": "Article",
        "headline": f"{report.company} Competitor Analysis",
        "description": report.headline,
        "datePublished": report.generated_at.isoformat(),
        "dateModified": report.generated_at.isoformat(),
        "author": {"@type": "Organization", "name": "Compete"},
        "about": {"@type": "Organization", "name": report.company},
        "url": url,
    }
    ld = json.dumps(data).replace("</", "<\\/")  # never closes the script element early
    tags = [
        f"<title>{_e(title)}</title>",
        f'<meta name="description" content="{_e(description)}" />',
        f'<link rel="canonical" href="{_e(url)}" />',
        f'<meta property="og:title" content="{_e(title)}" />',
        f'<meta property="og:description" content="{_e(description)}" />',
        f'<meta property="og:url" content="{_e(url)}" />',
        '<meta property="og:type" content="article" />',
        f'<meta name="twitter:title" content="{_e(title)}" />',
        f'<meta name="twitter:description" content="{_e(description)}" />',
        f'<script type="application/ld+json">{ld}</script>',
    ]
    return "\n".join(f"    {t}" for t in tags)


def report_content(report: Report) -> str:
    """The report as plain HTML (no JavaScript, no styling): what a crawler reads."""

    def items(points: list) -> str:  # type: ignore[type-arg]
        return "<ul>" + "".join(f"<li>{_e(p.text)}</li>" for p in points) + "</ul>"

    parts = [
        f"<article><h1>{_e(report.company)} Competitor Analysis</h1>",
        f"<p>{_e(report.sector)} · generated {report.generated_at.astimezone(UTC):%-d %B %Y}</p>",
        f"<p><strong>{_e(report.headline)}</strong></p>",
        f"<h2>Executive Summary</h2><p>{_e(report.executive_summary)}</p>",
        f"<h2>Key Findings</h2>{items(report.key_findings)}",
        f"<h2>The Market</h2><p>{_e(report.sector_overview)}</p>",
        "<h2>Companies</h2>",
    ]
    for c in report.companies:
        role = " (This Report)" if c.is_target else ""
        parts.append(f"<h3>{_e(c.name)}{role}</h3><p>{_e(c.tagline)}</p><p>{_e(c.description)}</p>")
        if c.strengths:
            parts.append(f"<p>Strengths</p>{items(c.strengths)}")
        if c.weaknesses:
            parts.append(f"<p>Weaknesses</p>{items(c.weaknesses)}")
    swot = report.swot
    parts.append("<h2>SWOT</h2>")
    for label, points in (
        ("Strengths", swot.strengths),
        ("Weaknesses", swot.weaknesses),
        ("Opportunities", swot.opportunities),
        ("Threats", swot.threats),
    ):
        parts.append(f"<h3>{label}</h3>{items(points)}")
    if report.risks:
        parts.append(
            "<h2>Risks</h2><ul>"
            + "".join(f"<li><strong>{_e(title_case(r.title))}</strong>: {_e(r.description)}</li>" for r in report.risks)
            + "</ul>"
        )
    if report.recommendations:
        parts.append(
            "<h2>Recommendations</h2><ul>"
            + "".join(
                f"<li><strong>{_e(title_case(r.title))}</strong>: {_e(r.rationale)}</li>"
                for r in report.recommendations
            )
            + "</ul>"
        )
    parts.append(f"<h2>Conclusion</h2><p>{_e(report.conclusion)}</p><h2>Sources</h2><ol>")
    for s in report.sources:
        if s.url.lower().startswith(("https://", "http://")):
            parts.append(f'<li><a href="{_e(s.url)}" rel="nofollow noopener">{_e(s.title)}</a> ({_e(s.domain)})</li>')
    parts.append('</ol><p><a href="/signup">Make your own competitor analysis with Compete</a></p></article>')
    return "    <noscript>" + "".join(parts) + "</noscript>"


@router.get("/api/seo/report-page/r/{slug}", response_class=Response, responses={200: {"content": {"text/html": {}}}})
async def report_page(slug: str, request: Request) -> Response:
    """The HTML for /r/{slug}: the app's shell, with a featured report's head and content filled in."""
    settings = request.app.state.settings
    shell = await _site_shell(settings.site_shell_url)
    store: Store = request.app.state.store
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    html = shell
    if report is not None and await store.is_featured(report.slug):  # only the public samples
        site = (settings.public_url or str(request.base_url)).rstrip("/")
        html = _region(html, "seo:page", report_head(report, f"{site}/r/{report.slug}"))
        html = _region(html, "seo:content", report_content(report))
    # no-cache, like the shell itself: a new deploy (or a report that stops being a sample) shows at once.
    return Response(html, media_type="text/html; charset=utf-8", headers={"Cache-Control": "no-cache"})
