"""One PDF per report version, shared by the Save as PDF button (GET /api/reports/{slug}/pdf)
and the email (app/report_email.py), so both hand out the very same file.

The first request for a version renders it (app/report_pdf.py) and caches it in Redis,
keyed by the report's slug and generation time, so a regenerated report gets a new PDF
and an old one is never served for it. Rendering takes about a second and ~70 MB, so a
process renders one at a time; waiting requests then find the cached file.
"""

import asyncio
import base64
from collections.abc import Callable
from typing import Any

from app.config import Settings
from app.news_images import stored_images
from app.report_pdf import render_pdf, safe_url
from app.schemas import SCHEMA_VERSION, Report
from app.store import PREFIX, Store

_locks: dict[int, asyncio.Semaphore] = {}

# Raised when the PDF's layout changes, so PDFs cached before it are rendered again.
# 2: the reasoning behind each score, under the score table. 3: the SWOT full width, no blank page.
# 4: the rivals' battlecards after the conclusion.
# 5: "By the Numbers" (structured data), and primary-data sources marked.
# 6: "In the News" (dated articles from the news lookup), apart from "By the Numbers".
# 7: the news articles' thumbnails.
# 8: long values in "By the Numbers" on a row of their own, wrapping.
PDF_LAYOUT = 8


def _rendering() -> asyncio.Semaphore:
    """One render at a time in this process (one semaphore per event loop)."""
    loop = id(asyncio.get_running_loop())
    return _locks.setdefault(loop, asyncio.Semaphore(1))


async def off_loop[T](build: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Builds a file (a PDF, a workbook, a deck) in a thread, one at a time in this process, so
    a large export never holds up other requests and job updates on the event loop."""
    async with _rendering():
        return await asyncio.to_thread(build, *args, **kwargs)


def pdf_key(report: Report, cards: int = 0, images: int = 0) -> str:
    """The free (trimmed) copy of a version has a PDF of its own (app/free_tier.py). `cards`:
    how many battlecards it includes, so a PDF rendered before they were all made isn't
    served once they are; `images` likewise for the news thumbnails."""
    # ":free2": the free copy since it left out the SWOT and sources; older free PDFs aren't reused
    free = ":free2" if report.locked else ""
    stamp = int(report.generated_at.timestamp() * 1000)
    pictures = f":i{images}" if images else ""
    return f"{PREFIX}pdf:v{SCHEMA_VERSION}:l{PDF_LAYOUT}:{report.slug}:{stamp}:c{cards}{pictures}{free}"


def pdf_filename(report: Report) -> str:
    return f"{report.slug}-competitor-analysis.pdf"  # slugs are [a-z0-9-]: safe in a header


def report_url_of(settings: Settings, slug: str) -> str | None:
    return safe_url(f"{settings.public_url.rstrip('/')}/r/{slug}") if settings.public_url else None


async def report_pdf_bytes(store: Store, report: Report) -> bytes:
    """The report's PDF, with the battlecards made for it so far (none in a free copy):
    cached, or rendered now and cached."""
    from app.battlecards import cached_cards

    cards = [] if report.locked else await cached_cards(store, report)
    images = await stored_images(store.redis, report)
    key = pdf_key(report, len(cards), len(images))
    if cached := await store.redis.get(key):
        return base64.b64decode(cached)
    async with _rendering():
        if cached := await store.redis.get(key):  # rendered while this request waited
            return base64.b64decode(cached)
        pdf = await asyncio.to_thread(render_pdf, report, report_url_of(store.settings, report.slug), cards, images)
        # Redis here decodes responses as text, hence base64. It lives as long as a report.
        await store.redis.set(key, base64.b64encode(pdf).decode(), ex=store.settings.report_ttl_hours * 3600)
        return pdf
