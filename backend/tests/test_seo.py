"""For search engines (app/seo.py): the sitemap, open to anyone even with accounts set up."""

import time
from collections.abc import AsyncIterator, Iterator

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_access import ACCOUNTS, client
from tests.test_api import FakeQueue


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


async def test_the_sitemap_lists_the_public_pages_and_only_the_samples(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("NVIDIA"), featured=True)
    await store.save_report(sample_report("Globex"))  # someone's private report: not listed
    async with client(app) as crawler:  # not signed in
        response = await crawler.get("/api/seo/sitemap.xml")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/xml")
    xml = response.text
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>')
    for path in ("/", "/pricing", "/docs/api", "/docs/", "/docs/results", "/signup", "/terms", "/privacy", "/r/nvidia"):
        assert f"<loc>https://compete.example{path}</loc>" in xml  # PUBLIC_URL, from ACCOUNTS
    assert "globex" not in xml
    assert "<lastmod>" in xml  # the sample's generation date


SHELL = """<html><head>
    <!-- seo:page -->
    <title>Compete · AI competitor analysis in ninety seconds</title>
    <!-- /seo:page -->
</head><body><div id="root"></div>
    <!-- seo:content -->
    <noscript>The landing page</noscript>
    <!-- /seo:content -->
<script type="module" src="/assets/index-abc.js"></script></body></html>"""


@pytest.fixture
def shell(app: FastAPI) -> Iterator[None]:
    from app import seo

    seo._shell[app.state.settings.site_shell_url] = (SHELL, time.monotonic())
    yield
    seo._shell.clear()


async def test_a_featured_report_page_carries_the_report(app: FastAPI, shell: None) -> None:
    store: Store = app.state.store
    report = sample_report("NVIDIA")
    report.headline = 'Leads, but "custom silicon" <script>alert(1)</script> is coming'
    report.executive_summary = "Ends with </script> on purpose."
    await store.save_report(report, featured=True)
    async with client(app) as crawler:
        page = await crawler.get("/api/seo/report-page/r/nvidia")
    html = page.text
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert "<title>NVIDIA Competitor Analysis · Compete</title>" in html
    assert '<link rel="canonical" href="https://compete.example/r/nvidia" />' in html
    assert "<h1>NVIDIA Competitor Analysis</h1>" in html and "<h2>Key Findings</h2>" in html
    assert (
        '<script src="/assets/index-abc.js"' not in html and 'src="/assets/index-abc.js"' in html
    )  # the app still loads
    assert "The landing page" not in html
    assert "<script>alert(1)</script>" not in html and "&lt;script&gt;alert(1)" in html  # escaped everywhere
    ld = html.split('<script type="application/ld+json">')[1].split("</script>")[0]
    assert ld.endswith("}")  # the JSON-LD's own "</script>" was escaped, so this is the whole object


async def test_a_private_report_page_is_the_plain_shell(app: FastAPI, shell: None) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("Globex"))  # someone's report, not a sample
    async with client(app) as crawler:
        private = (await crawler.get("/api/seo/report-page/r/globex")).text
        missing = (await crawler.get("/api/seo/report-page/r/nothing-here")).text
    assert private == SHELL and missing == SHELL  # nothing about it in the HTML


async def test_without_the_shell_the_answer_is_503(app: FastAPI) -> None:
    from app import seo

    seo._shell.clear()
    app.state.settings.site_shell_url = "http://127.0.0.1:9/index.html"  # nothing listens there
    async with client(app) as crawler:
        assert (await crawler.get("/api/seo/report-page/r/nvidia")).status_code == 503  # Caddy serves the shell
