"""Each news article's summary and short headline (app/news_meta.py): the summary from the
passage the report was written from, the headline shortened by the model, or by rule when the
model's answer can't be used."""

import json

import fakeredis

from app.news_meta import (
    SHORT_CHARS,
    ShortHeadlines,
    meta_key,
    prepare_news,
    shorten,
    shorten_by_rule,
    stored_meta,
    summary_from_passage,
)
from app.schemas import DataRow, Source, SourceData
from tests.fakes import FakeLLM, sample_report

TITLE = "Premier League Reveal Full Decision on Man City's Financial Breaches"
PASSAGE = (
    f"News article, 2026-12-06, si.com: {TITLE}. # {TITLE} Man City continue to plead their innocence. "
    "The Premier League have released a 958-page document detailing the full decision to find Manchester City "
    "guilty of the vast majority of the 115 charges of financial misconduct against them. [...]"
)


def test_the_summary_is_the_articles_opening_without_its_title() -> None:
    summary = summary_from_passage(PASSAGE, TITLE)
    assert summary is not None
    assert summary.startswith("Man City continue to plead their innocence.")
    assert TITLE not in summary and "#" not in summary and "[...]" not in summary
    assert len(summary) <= 260 and summary.endswith(".")  # cut at a sentence
    assert summary_from_passage(f"News article, 2026-12-06, x.com: {TITLE}. Short.", TITLE) is None  # too little


def test_the_outlets_name_comes_off_the_headline() -> None:
    from app.news_meta import without_outlet

    assert without_outlet("Jokic's frustration with Nuggets reaches a new level - Basketnews.com") == (
        "Jokic's frustration with Nuggets reaches a new level"
    )
    assert without_outlet("MLB news: CBA negotiations soon | True Blue LA") == "MLB news: CBA negotiations soon"
    assert without_outlet("Spurs - Lakers") == "Spurs - Lakers"  # too short to be a headline with an outlet


def test_headlines_are_shortened_by_rule_without_the_model() -> None:
    assert shorten_by_rule("NBA quarter-mark grades for every West team - CBS Sports") == (
        "NBA quarter-mark grades for every West team"
    )
    assert shorten_by_rule("Man City transfer news: Phil Foden facing a fight | Football News | Sky Sports") == (
        "Man City transfer news: Phil Foden facing a fight"
    )
    long = "Senators grill Nvidia CEO Jensen Huang over alleged AI chip diversion to China in a long hearing"
    short = shorten_by_rule(long)
    assert len(short) <= SHORT_CHARS + 1 and short.endswith("…") and not short.endswith(" …")


async def test_the_model_shortens_them_and_bad_lines_fall_back_to_the_rule() -> None:
    titles = [
        "Jokic's frustration with Nuggets reaches a new level, per NBA reporter - Basketnews.com",
        "Acme cuts prices",
    ]
    llm = FakeLLM({ShortHeadlines: [ShortHeadlines(headlines=["1. Jokic's frustration with Nuggets grows.", ""])]})
    assert await shorten(llm, titles) == ["Jokic's frustration with Nuggets grows", "Acme cuts prices"]
    wrong_count = FakeLLM({ShortHeadlines: [ShortHeadlines(headlines=["Just one"])]})
    assert await shorten(wrong_count, titles) == [shorten_by_rule(t) for t in titles]
    assert await shorten(FakeLLM({}), titles) == [shorten_by_rule(t) for t in titles]  # the call fails
    assert await shorten(None, titles) == [shorten_by_rule(t) for t in titles]


async def test_prepares_each_article_once() -> None:
    redis = fakeredis.FakeAsyncRedis(decode_responses=True)
    report = sample_report("Acme")
    url = "https://www.si.com/soccer/man-city-decision"
    report.sources.append(
        Source(
            id=7,
            title=TITLE,
            url=url,
            domain="si.com",
            data=SourceData(provider="News", company="Acme", rows=[DataRow(label="2026-12-06", value="si.com")]),
        )
    )
    llm = FakeLLM({ShortHeadlines: [ShortHeadlines(headlines=["Man City ruling: full decision published"])]})
    assert await prepare_news(redis, report, llm, [(1, "not news"), (7, PASSAGE)]) == 1
    assert await prepare_news(redis, report, llm, [(7, PASSAGE)]) == 0  # stored: no second model call
    stored = json.loads(await redis.get(meta_key(url)))
    assert stored["short"] == "Man City ruling: full decision published"
    assert stored["summary"].startswith("Man City continue to plead their innocence.")
    meta = await stored_meta(redis, [url, "https://elsewhere.example/x"])
    assert list(meta) == [url] and meta[url].short == stored["short"]
