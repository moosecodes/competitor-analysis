"""What the front page and its ticker show of each news article (app/briefing.py), beyond its
headline: a short summary, and the headline itself shortened for the ticker.

The summary is the article's own opening, as the news search returned it: the passage the
report was written from ("News article, {day}, {outlet}: {title}. {summary}", see
app/pipeline/datasources.py), cut to a couple of sentences. The short headline comes from one
small model call per report, made by the worker after the report is saved: it keeps the facts
and names and adds nothing, and when the call fails (or a line comes back too long or empty)
the headline is shortened by rule instead (the outlet's name dropped, then cut at a word).

Kept in Redis by article, like the thumbnails (app/news_images.py), for as long:

  newsmeta:{sha256 of the article URL, 32 hex}   {"summary": "...", "short": "..."}
"""

import hashlib
import json
import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from app.pipeline.datasources import NEWS_PROVIDER
from app.pipeline.services import LLM
from app.schemas import Report
from app.store import PREFIX

log = logging.getLogger("compete.news_meta")

KEY = f"{PREFIX}newsmeta:"
TTL = 90 * 86400
SUMMARY_CHARS = 260
SHORT_CHARS = 64  # a ticker item's headline, at most

SHORTEN_SYSTEM = """You shorten news headlines for a business news ticker.

For each headline, write a version of at most 8 words (and never more than 60 characters) that
keeps its main fact and the names in it. Rules:
- Use only what the headline says. Add no fact, number, judgement or name it doesn't contain.
- Drop the outlet's or site's name ("- Reuters", "| NBA.com", "- Paper Talk | Football News").
- Plain sentence case, no quotation marks around the whole line, no final full stop.
- Return exactly one line per headline, in the same order."""


class ShortHeadlines(BaseModel):
    headlines: list[str] = Field(description="The shortened headlines, one per input headline, in the same order.")


class NewsMeta(BaseModel):
    summary: str | None = None
    short: str | None = None


def meta_key(article_url: str) -> str:
    return KEY + hashlib.sha256(article_url.encode()).hexdigest()[:32]


_PASSAGE = re.compile(r"^News article, [^,]*, [^:]*: ")


def summary_from_passage(text: str, title: str) -> str | None:
    """The article's opening, without the passage's prefix, its title, or markdown headings: a
    couple of sentences, at most SUMMARY_CHARS."""
    body = _PASSAGE.sub("", text, count=1)
    if body.startswith(title):
        body = body[len(title) :].lstrip(" .")
    body = re.sub(r"#+\s*", " ", body)  # "# Premier League Reveal…" headings repeat the title
    body = " ".join(body.split())
    if body.startswith(title):  # the heading's copy of the title
        body = body[len(title) :].lstrip(" .")
    body = body.replace("[...]", "").strip()
    if len(body) < 40:
        return None
    if len(body) <= SUMMARY_CHARS:
        return body
    cut = body[:SUMMARY_CHARS]
    sentence_end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    if sentence_end > SUMMARY_CHARS * 0.5:
        return cut[: sentence_end + 1]
    return cut[: cut.rfind(" ")].rstrip(",;:") + "…"


_OUTLET_TAIL = re.compile(r"\s+[-|\u2013\u2014]\s+[^-|\u2013\u2014]{2,60}$")  # " - X", " | X", en or em dash


def without_outlet(title: str) -> str:
    """The headline without the outlet's name its site adds ("… - CBS Sports", "… | NBA.com",
    "… - Paper Talk | Football News | Sky Sports"): the front page names the outlet beside it."""
    short = title
    for _ in range(3):
        trimmed = _OUTLET_TAIL.sub("", short)
        if trimmed == short or len(trimmed) < 20:
            break
        short = trimmed
    return short


def shorten_by_rule(title: str) -> str:
    """Without the model: the outlet's name dropped, then cut at a word to SHORT_CHARS."""
    short = without_outlet(title)
    if len(short) > SHORT_CHARS:
        short = short[:SHORT_CHARS].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return short


async def shorten(llm: LLM | None, titles: list[str]) -> list[str]:
    """Each headline shortened, by the model where it gives a usable line, else by rule."""
    fallback = [shorten_by_rule(t) for t in titles]
    if llm is None or not titles:
        return fallback
    numbered = "\n".join(f"{i}. {t}" for i, t in enumerate(titles, start=1))
    try:
        result, _ = await llm.structured(ShortHeadlines, SHORTEN_SYSTEM, f"Headlines:\n{numbered}")
    except Exception as exc:
        log.warning("Couldn't shorten %d headlines: %s", len(titles), type(exc).__name__)
        return fallback
    lines = result.headlines
    if len(lines) != len(titles):
        log.warning("The model shortened %d headlines into %d lines: using the rule", len(titles), len(lines))
        return fallback
    out = []
    for line, rule in zip(lines, fallback, strict=True):
        line = re.sub(r"^\d+[.)]\s*", "", " ".join(line.split())).strip(" .\"'")
        out.append(line if 3 <= len(line) <= SHORT_CHARS else rule)
    return out


def news_sources(report: Report) -> list[tuple[int, str, str]]:
    """(source id, url, title) of the report's news articles."""
    seen: set[str] = set()
    out = []
    for s in report.sources:
        if s.data and s.data.provider == NEWS_PROVIDER and s.url not in seen:
            seen.add(s.url)
            out.append((s.id, s.url, s.title))
    return out


async def prepare_news(
    redis: Any, report: Report, llm: LLM | None, passages: list[tuple[int, str]] | None = None
) -> int:
    """Stores the summary and short headline of each of the report's articles that has none
    stored yet. `passages`: (source id, text) the report was written from (the worker has them;
    for older reports, the archive). Returns how many articles it prepared."""
    articles = news_sources(report)
    if not articles:
        return 0
    known = await redis.mget([meta_key(url) for _, url, _ in articles])
    todo = [a for a, k in zip(articles, known, strict=True) if k is None]
    if not todo:
        return 0
    text_of: dict[int, str] = {}
    for source_id, text in passages or []:
        if text.startswith("News article, "):
            text_of.setdefault(source_id, text)
    shorts = await shorten(llm, [title for _, _, title in todo])
    for (source_id, url, title), short in zip(todo, shorts, strict=True):
        passage = text_of.get(source_id)
        meta = NewsMeta(summary=summary_from_passage(passage, title) if passage else None, short=short)
        await redis.set(meta_key(url), meta.model_dump_json(), ex=TTL)
    log.info("News for %s: %d articles prepared", report.slug, len(todo))
    return len(todo)


async def stored_meta(redis: Any, urls: list[str]) -> dict[str, NewsMeta]:
    if not urls:
        return {}
    values = await redis.mget([meta_key(u) for u in urls])
    out = {}
    for url, value in zip(urls, values, strict=True):
        if value:
            try:
                out[url] = NewsMeta.model_validate(json.loads(value))
            except ValueError:
                continue
    return out
