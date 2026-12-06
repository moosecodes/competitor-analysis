"""News thumbnails (app/news_images.py): found from each article's preview image, fetched only to
public addresses, re-encoded small, stored by the worker and served (never fetched) by the API."""

import base64
import io
from collections.abc import AsyncIterator

import fakeredis
import httpx
import pytest
from fastapi import FastAPI
from PIL import Image

from app.api import create_app
from app.news_images import (
    PAGE_TYPES,
    THUMB,
    Blocked,
    _public_address,
    fetch_news_images,
    fetch_thumbnail,
    image_key,
    is_article,
    news_urls,
    preview_image,
    safe_get,
    stored_images,
    thumbnail,
)
from app.report_files import pdf_key, report_pdf_bytes
from app.report_pdf import render_pdf, report_html
from app.schemas import DataRow, Report, Source, SourceData
from app.store import Store
from tests.fakes import make_settings, sample_report
from tests.test_access import ACCOUNTS, client
from tests.test_api import FakeQueue

PUBLIC = "93.184.215.14"  # a public address: used as a literal, so nothing is looked up


def picture(size: tuple[int, int] = (800, 500), mode: str = "RGB", kind: str = "PNG") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30)).save(out, kind)
    return out.getvalue()


def with_news(report: Report, urls: list[str]) -> Report:
    target = report.companies[0].name
    for n, url in enumerate(urls):
        report.sources.append(
            Source(
                id=len(report.sources) + 1,
                title=f"Headline {n}",
                url=url,
                domain="news.example",
                data=SourceData(
                    provider="News", company=target, rows=[DataRow(label="2026-12-01", value="news.example")]
                ),
            )
        )
    return report


# ------------------------------------------------------------------ the preview image
def test_finds_the_preview_image_in_order_of_preference() -> None:
    page = """<head>
      <meta name="twitter:image" content="/tw.jpg">
      <meta content='https://cdn.example/og.jpg?a=1&amp;b=2' property="og:image" />
      <link rel="image_src" href="/link.jpg">
    </head>"""
    assert preview_image(page, "https://news.example/story") == "https://cdn.example/og.jpg?a=1&b=2"
    assert preview_image('<meta name="twitter:image" content="/tw.jpg">', "https://news.example/a/b") == (
        "https://news.example/tw.jpg"  # relative to the page
    )
    assert preview_image('<link rel="image_src" href="//cdn.example/l.jpg">', "https://n.example/") == (
        "https://cdn.example/l.jpg"
    )
    assert preview_image('<meta property="og:image" content="javascript:alert(1)">', "https://n.example/") is None
    assert preview_image("<p>No preview here</p>", "https://n.example/") is None


def test_thumbnails_are_small_new_jpegs() -> None:
    thumb = thumbnail(picture((1200, 630), "RGBA"))
    assert thumb is not None and thumb.startswith(b"\xff\xd8")  # re-encoded as JPEG, alpha flattened
    with Image.open(io.BytesIO(thumb)) as img:
        assert img.size == THUMB and img.mode == "RGB"
    assert thumbnail(picture((64, 64))) is None  # an icon or a tracking pixel, not a photo
    assert thumbnail(b"<svg>not an image</svg>") is None
    assert thumbnail(b"\x89PNG\r\n\x1a\n" + b"\x00" * 100) is None  # broken


# ------------------------------------------------------------------ fetching, guarded
@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "10.1.2.3", "192.168.0.1", "169.254.169.254", "::1", "::ffff:10.0.0.1", "fd00::1", "localhost"],
)
async def test_refuses_addresses_that_arent_public(host: str) -> None:
    with pytest.raises(Blocked):
        await _public_address(host, 80)


async def test_public_addresses_are_allowed() -> None:
    assert await _public_address(PUBLIC, 443) == PUBLIC


def transport(routes: dict[str, httpx.Response], seen: list[httpx.Request]) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return routes.get(request.url.path, httpx.Response(404))

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


async def test_fetches_a_page_then_its_image_pinned_to_the_checked_address() -> None:
    seen: list[httpx.Request] = []
    page = f'<html><head><meta property="og:image" content="http://{PUBLIC}/hero.png"></head></html>'
    routes = {
        "/story": httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"}, text=page),
        "/hero.png": httpx.Response(200, headers={"content-type": "image/png"}, content=picture()),
    }
    async with transport(routes, seen) as http:
        thumb = await fetch_thumbnail(f"http://{PUBLIC}/story", http)
    assert thumb is not None and thumb.startswith(b"\xff\xd8")
    assert [r.url.host for r in seen] == [PUBLIC, PUBLIC] and seen[0].headers["host"] == PUBLIC


async def test_each_redirect_is_checked_too() -> None:
    seen: list[httpx.Request] = []
    routes = {"/story": httpx.Response(302, headers={"location": "http://169.254.169.254/latest/meta-data"})}
    async with transport(routes, seen) as http:
        with pytest.raises(Blocked, match="isn't a public address"):
            await safe_get(http, f"http://{PUBLIC}/story", PAGE_TYPES, 1000)
        assert await fetch_thumbnail(f"http://{PUBLIC}/story", http) is None  # no thumbnail, no error
    assert all(r.url.host == PUBLIC for r in seen)  # the metadata address was never asked


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("ftp://news.example/a", "plain web address"),
        ("https://user:pw@news.example/a", "plain web address"),
        (f"http://{PUBLIC}:8080/a", "standard port"),
    ],
)
async def test_refuses_other_kinds_of_address(url: str, reason: str) -> None:
    async with transport({}, []) as http:
        with pytest.raises(Blocked, match=reason):
            await safe_get(http, url, PAGE_TYPES, 1000)


async def test_refuses_the_wrong_kind_of_file_and_oversized_images() -> None:
    routes = {
        "/svg": httpx.Response(200, headers={"content-type": "image/svg+xml"}, content=b"<svg/>"),
        "/big": httpx.Response(200, headers={"content-type": "image/png"}, content=b"x" * 5000),
        "/long": httpx.Response(200, headers={"content-type": "text/html"}, content=b"<head>" + b"x" * 5000),
    }
    async with transport(routes, []) as http:
        with pytest.raises(Blocked, match="image/svg"):
            await safe_get(http, f"http://{PUBLIC}/svg", {"image/png"}, 1000)
        with pytest.raises(Blocked, match="too large"):
            await safe_get(http, f"http://{PUBLIC}/big", {"image/png"}, 1000)
        _, body, _ = await safe_get(http, f"http://{PUBLIC}/long", PAGE_TYPES, 1000)  # a page: just its start
        assert len(body) == 1000


# ------------------------------------------------------------------ for a report, and the API
async def test_stores_each_articles_thumbnail_once() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    report = with_news(sample_report("Acme"), ["https://news.example/1", "https://news.example/2"])
    assert news_urls(report) == ["https://news.example/1", "https://news.example/2"]  # not the plain sources
    asked: list[tuple[str, bool]] = []

    async def fetch(url: str, large: bool) -> tuple[bytes | None, bytes | None]:
        asked.append((url, large))
        return (b"JPEG", b"LARGE" if large else None) if url.endswith("1") else (None, None)

    assert await fetch_news_images(redis, report, fetch) == 1
    assert await fetch_news_images(redis, report, fetch) == 0  # both known now: found, or none
    # both are among the report's newest articles, so each was asked for a large copy too
    assert asked == [("https://news.example/1", True), ("https://news.example/2", True)]
    assert await redis.get(image_key("https://news.example/2")) == ""
    assert await stored_images(redis, report) == {"https://news.example/1": b"JPEG"}
    assert (await redis.get(image_key("https://news.example/1", large=True))).endswith(
        base64.b64encode(b"LARGE").decode()
    )


async def test_a_lead_article_without_its_large_copy_gets_only_that() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    report = with_news(sample_report("Acme"), ["https://news.example/1"])
    await redis.set(image_key("https://news.example/1"), "image/jpeg|SlBFRw==")  # a thumbnail from before
    asked: list[tuple[str, bool]] = []

    async def fetch(url: str, large: bool) -> tuple[bytes | None, bytes | None]:
        asked.append((url, large))
        return b"NEW", b"LARGE"

    assert await fetch_news_images(redis, report, fetch) == 0  # no new thumbnail…
    assert asked == [("https://news.example/1", True)]
    assert await redis.get(image_key("https://news.example/1")) == "image/jpeg|SlBFRw=="  # …the old one kept
    assert await redis.get(image_key("https://news.example/1", large=True)) == "image/jpeg|TEFSR0U="


@pytest.mark.parametrize(
    ("url", "title", "article"),
    [
        ("https://basketnews.com/news-260757-jokics-frustration", "Jokic's frustration grows", True),
        ("https://www.youtube.com/watch?v=xZSmfd8Yeus", "Chelsea showed a lot of life", True),
        ("https://news.microsoft.com/source/2026/11/17/ignite", "Microsoft Ignite 2026", True),
        ("https://news.google.com?topic=el&ned=us", "Google News", False),
        ("https://maps.google.com/maps/search/ridden+news/data=!4m2!3m1", "Ridden News", False),
        ("https://microsoft.ai/blog", "Blog | Microsoft AI", False),
        ("https://www.nbcsports.com/mlb", "MLB Baseball: News, Videos, Stats", False),
        ("https://ximitime.com", "XimiTimes - Xiaomi News", False),
        ("https://www.moomoo.com/stock/AMD-US-2026", "AMD Stock Price Today | Quotes & News - Moomoo", False),
    ],
)
def test_tells_articles_from_index_and_quote_pages(url: str, title: str, article: bool) -> None:
    assert is_article(url, title) is article


@pytest.fixture
async def app() -> AsyncIterator[FastAPI]:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**ACCOUNTS))
    application = create_app(settings=store.settings, store=store, queue=FakeQueue())
    async with application.router.lifespan_context(application):
        yield application


async def test_served_to_anyone_only_from_what_is_stored(app: FastAPI) -> None:
    url = "https://news.example/story?id=1"
    async with client(app) as c:  # not signed in: the sample reports show them too
        missing = await c.get("/api/news-image", params={"url": url})
        assert missing.status_code == 404 and "max-age=300" in missing.headers["cache-control"]
        await app.state.store.redis.set(image_key(url), f"image/jpeg|{base64.b64encode(b'JPEG').decode()}")
        found = await c.get("/api/news-image", params={"url": url})
        assert found.status_code == 200 and found.content == b"JPEG"
        assert found.headers["content-type"] == "image/jpeg" and found.headers["x-content-type-options"] == "nosniff"
        assert (await c.get("/api/news-image", params={"url": "x" * 2001})).status_code == 422
        # the lead story's larger copy is kept apart from the thumbnail
        assert (await c.get("/api/news-image", params={"url": url, "size": "large"})).status_code == 404
        await app.state.store.redis.set(image_key(url, large=True), f"image/jpeg|{base64.b64encode(b'BIG').decode()}")
        big = await c.get("/api/news-image", params={"url": url, "size": "large"})
        assert big.status_code == 200 and big.content == b"BIG"
        assert (await c.get("/api/news-image", params={"url": url, "size": "huge"})).status_code == 422


async def test_the_pdf_shows_thumbnails_and_is_made_again_once_they_arrive() -> None:
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    report = with_news(sample_report("Acme"), ["https://news.example/1", "https://news.example/2"])
    thumb = thumbnail(picture())
    assert thumb is not None
    html = report_html(report, None, images={"https://news.example/1": thumb})
    news = html[html.index("<h2>In the News</h2>") :]
    assert news.count('<img class="thumb"') == 1 and "data:image/jpeg;base64," in news
    assert render_pdf(report, images={"https://news.example/1": thumb}).startswith(b"%PDF-")

    await report_pdf_bytes(store, report)
    assert await store.redis.exists(pdf_key(report, 0, 0))
    await store.redis.set(image_key("https://news.example/1"), f"image/jpeg|{base64.b64encode(thumb).decode()}")
    await report_pdf_bytes(store, report)
    assert await store.redis.exists(pdf_key(report, 0, 1))  # not the copy without it
