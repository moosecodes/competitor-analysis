"""Articles: a one-page news story written from a report, with a realistic picture.

  GET  /api/reports/{slug}/article          status only until unlocked, then the article
  POST /api/reports/{slug}/article          start writing or purchase a ready edition
  GET  /api/reports/{slug}/article/image    its picture (JPEG)

Read Article on a report starts it; the worker writes it (`write_article`, app/worker.py) in
about a minute while the page shows a loading screen and asks again every few seconds. It's
written once per report version and kept for everyone: the next reader, and the front page,
whose lead is the newest article (app/briefing.py), get it at once. A regenerated report gets
a new article when it's next asked for.

The writer gets the report's headline, summary, sector overview, findings, company profiles
and scores, conclusion and news, not its SWOT, risks or recommendations: those are the paid
report's (app/free_tier.py), and the article is for anyone who may open the report. It's
told to use only what the report says and to quote no one. Then, in code, every number in the
article must appear in the report: the writer gets one chance to fix those that don't, and any
sentence still holding one is dropped. The fact-checker's rule, applied for free.

The picture is made by IMAGE_MODEL from a scene the writer describes: a realistic editorial
photograph of the industry's setting, never a real person, logo, product or any text. It's
labelled as AI-generated wherever it's shown. Without IMAGE_MODEL, or if it fails, the article
goes out without one.

Who may read an article: whoever may open its report, and anyone signed in for a report the
front page shows (its stories are for everyone signed in; the report itself still has to be
added). Featured samples' articles are public, like the samples. Reading one costs each account
ARTICLE_CREDITS the first time (`first_read`, app/billing.py); a sample's, and the admin, nothing.

Keys (under `compete:`):
  article:{slug}:{version}        the Article (JSON); version: the report's generation time (unix)
  article:{slug}:{version}:img    "image/jpeg|base64"
  article:{slug}:{version}:job    "writing" while the worker is on it, "failed|<why>" after a failure
  articles:recent                 sorted set: slug -> when its newest article was written
  access:account:{account}:articles   set: "{slug}:{version}" of the articles it has paid to read
"""

import base64
import io
import logging
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app.access import anonymous, session_of, viewer_of
from app.reports import NOT_AVAILABLE
from app.schemas import Report
from app.store import PREFIX, Store

log = logging.getLogger("compete.articles")

KEY = f"{PREFIX}article:"
RECENT = f"{PREFIX}articles:recent"
TTL_SECONDS = 30 * 86400  # longer than a report is cached: a featured sample's lasts as long as it does
WRITING_SECONDS = 600  # the lock on an article being written (it takes about a minute)
FAILED_SECONDS = 300  # how long a failure is shown before Read Article tries again by itself
RECENT_KEPT = 200
IMAGE_SIZE = (1200, 800)

ImageMaker = Callable[[str], Awaitable[bytes | None]]

WRITER_SYSTEM = """You are a senior business reporter. From the competitor analysis below, write
a one-page news article, as a business newspaper would publish it: a news angle, not a summary.

- Lead with the most newsworthy finding about the company's competitive position, then the
  rivals, the market and what it means. 5 to 7 short paragraphs, 450 to 650 words in all.
- Use only facts in the analysis. Every number you write must appear in it exactly as written
  there (you may drop a currency sign or round nothing). Don't invent events, dates or figures.
- Quote no one, and attribute nothing to people: there are no interviews behind this story.
  Say "according to the analysis" where it helps.
- Plain, confident newspaper prose: no headings, lists or markdown, no hype.

Also describe a picture to run with it: a realistic editorial photograph of a scene from this
company's own industry as the analysis describes it (for an insurer, say, a claims adjuster's
desk or a storm-damaged street; for a chipmaker, a cleanroom; for a railroad, a freight yard),
not any real person, product, logo, building or brand, and no text, signs or screens with words."""

WRITER_USER = """The analysis, of {company} ({sector}), generated {date}:

{material}

Write the article."""

FIX_USER = """{previous}

These numbers in your article don't appear in the analysis: {numbers}. Rewrite the article so
that every number appears in the analysis exactly as written there, or leave the number out."""

IMAGE_STYLE = (
    "A realistic editorial news photograph, natural light, shallow depth of field, shot on a "
    "full-frame camera, for a business newspaper. Scene: {scene}. No text, letters, numbers, "
    "logos, brand names or signage anywhere; no recognisable people (anyone shown is anonymous, "
    "seen from behind or at a distance); no specific real product or building."
)


class ArticleDraft(BaseModel):
    """What the writer returns."""

    headline: str = Field(description="A newspaper headline, under 14 words, sentence case.")
    dek: str = Field(description="One sentence under the headline that says why it matters.")
    paragraphs: list[str] = Field(description="5 to 7 paragraphs of plain prose.")
    image_scene: str = Field(description="The picture's scene, in one or two sentences (see the rules).")
    image_alt: str = Field(description="Alt text for the picture: what it shows, in one sentence.")


class Article(BaseModel):
    slug: str
    company: str
    sector: str
    version: int  # the report's generation time (unix): a regenerated report gets a new article
    report_date: datetime
    written_at: datetime
    headline: str
    dek: str
    paragraphs: list[str]
    image: bool
    image_alt: str
    model: str
    dropped: int = 0  # sentences left out for a number the report doesn't have


class ArticleState(BaseModel):
    status: Literal["ready", "writing", "failed", "none", "locked"]
    article: Article | None = None
    message: str | None = None
    charged: int = 0  # credits this read cost (an account's first read of the article)


def version_of(report: Report) -> int:
    return int(report.generated_at.timestamp())


def _key(slug: str, version: int) -> str:
    return f"{KEY}{slug}:{version}"


# ------------------------------------------------------------------ writing
def material(report: Report) -> str:
    """What the writer may use: the parts of the report anyone who may open it sees."""
    lines = [f"Headline: {report.headline}", f"Summary: {report.executive_summary}"]
    lines.append(f"The market: {report.sector_overview}")
    lines.append("Key findings:\n" + "\n".join(f"- {p.text}" for p in report.key_findings))
    for c in report.companies:
        role = "the company" if c.is_target else "a competitor"
        lines.append(f"{c.name} ({role}): {c.tagline}. {c.description}")
        lines += [f"  Strength: {p.text}" for p in c.strengths]
        lines += [f"  Weakness: {p.text}" for p in c.weaknesses]
        lines += [f"  {s.dimension} score: {s.score} out of 10. {s.rationale}" for s in c.scores]
    if report.products:
        lines.append(
            f"{report.company}'s products and their sales:\n"
            + "\n".join(f"- {p.name}: {p.description} Sales: {p.sales}" for p in report.products)
        )
    lines.append(f"Conclusion: {report.conclusion}")
    from app.pipeline.datasources import NEWS_PROVIDER

    news = [s for s in report.sources if s.data and s.data.provider == NEWS_PROVIDER and s.data.rows][:8]
    if news:
        lines.append("In the news:\n" + "\n".join(f"- {s.title} ({s.data.rows[0].label})" for s in news if s.data))
    return "\n\n".join(lines)


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    out = set()
    for m in NUMBER.findall(text):
        n = m.replace(",", "").rstrip(".")
        if "." in n:
            n = n.rstrip("0").rstrip(".")
        out.add(n)
    return out


def unsupported(draft: ArticleDraft, source: str) -> list[str]:
    """Numbers in the article that the report doesn't have ("10", the score scale, always may)."""
    known = _numbers(source) | {"10"}
    text = " ".join([draft.headline, draft.dek, *draft.paragraphs])
    return sorted(_numbers(text) - known, key=lambda n: (len(n), n))


def drop_unsupported(draft: ArticleDraft, source: str, fallback_headline: str) -> tuple[ArticleDraft, int]:
    """Leaves out every sentence with a number the report doesn't have (a headline with one gives
    way to `fallback_headline`, a dek with one goes). Returns the article and how many went."""
    known = _numbers(source) | {"10"}
    dropped = 0
    paragraphs = []
    for p in draft.paragraphs:
        kept = []
        for sentence in re.split(r"(?<=[.!?])\s+", p.strip()):
            if _numbers(sentence) - known:
                dropped += 1
            else:
                kept.append(sentence)
        if kept:
            paragraphs.append(" ".join(kept))
    headline = draft.headline if not _numbers(draft.headline) - known else fallback_headline
    dek = draft.dek if not _numbers(draft.dek) - known else ""
    return draft.model_copy(update={"paragraphs": paragraphs, "headline": headline, "dek": dek}), dropped


async def openai_image(settings: Any, scene: str) -> bytes | None:
    """The picture, from IMAGE_MODEL, as a JPEG of IMAGE_SIZE; None without IMAGE_MODEL."""
    if not settings.image_model:
        return None
    import openai

    client = openai.AsyncOpenAI(
        api_key=settings.openai_api_key.get_secret_value(), base_url=settings.openai_base_url, timeout=180
    )
    result = await client.images.generate(
        model=settings.image_model,
        prompt=IMAGE_STYLE.format(scene=scene.strip().rstrip(".")),
        size="1536x1024",
        quality=settings.image_quality,
        n=1,
    )
    data = result.data[0].b64_json if result.data else None
    return to_jpeg(base64.b64decode(data)) if data else None


def to_jpeg(raw: bytes) -> bytes:
    from PIL import Image

    with Image.open(io.BytesIO(raw)) as opened:
        rgb = opened.convert("RGB")
    rgb.thumbnail(IMAGE_SIZE)
    out = io.BytesIO()
    rgb.save(out, "JPEG", quality=82, optimize=True, progressive=True)
    return out.getvalue()


async def write(
    store: Store, services: Any, settings: Any, report: Report, make_image: ImageMaker, llm: Any = None
) -> Article:
    """Writes the report's article and its picture, and keeps them. `llm`: the article's own
    model (ARTICLE_MODEL); else the report writer's."""
    source = material(report)
    llm = llm or services.llm_for("writer")
    user = WRITER_USER.format(
        company=report.company, sector=report.sector, date=f"{report.generated_at:%B %-d, %Y}", material=source
    )
    draft, _ = await llm.structured(ArticleDraft, WRITER_SYSTEM, user)
    wrong = unsupported(draft, source)
    if wrong:  # one chance to fix them; then the sentences go
        previous = "Your article:\n\n" + "\n\n".join([draft.headline, draft.dek, *draft.paragraphs])
        fix = FIX_USER.format(previous=previous, numbers=", ".join(wrong))
        draft, _ = await llm.structured(ArticleDraft, WRITER_SYSTEM, user + "\n\n" + fix)
    draft, dropped = drop_unsupported(draft, source, report.headline)
    if not draft.paragraphs:
        raise ValueError("The article had nothing left once its figures were checked.")

    picture: bytes | None = None
    try:
        picture = await make_image(draft.image_scene)
    except Exception:
        log.exception("Couldn't make the picture for %s's article", report.slug)

    version = version_of(report)
    article = Article(
        slug=report.slug,
        company=report.company,
        sector=report.sector,
        version=version,
        report_date=report.generated_at,
        written_at=datetime.now(UTC),
        headline=draft.headline.strip(),
        dek=draft.dek.strip(),
        paragraphs=[p.strip() for p in draft.paragraphs],
        image=picture is not None,
        image_alt=draft.image_alt.strip(),
        model=llm.model_name,
        dropped=dropped,
    )
    pipe = store.redis.pipeline()
    pipe.set(_key(report.slug, version), article.model_dump_json(), ex=TTL_SECONDS)
    if picture:
        encoded = f"image/jpeg|{base64.b64encode(picture).decode()}"
        pipe.set(f"{_key(report.slug, version)}:img", encoded, ex=TTL_SECONDS)
    pipe.zadd(RECENT, {report.slug: article.written_at.timestamp()})
    pipe.zremrangebyrank(RECENT, 0, -(RECENT_KEPT + 1))
    pipe.delete(f"{_key(report.slug, version)}:job")
    await pipe.execute()
    from app.briefing import SHARED

    await store.redis.delete(SHARED)  # the front page leads with it now
    return article


async def write_article(ctx: dict[str, Any], slug: str, asked: int | None = None) -> bool:
    """The worker's job: the current version's article, unless it's written already.

    `asked` is the version the reader was waiting on. If the report was refreshed since, that
    version's "writing" marker is cleared and the article is written for the current version
    instead, unless another writer already took that one."""
    store: Store = ctx["store"]
    report = await store.get_report(slug)
    if report is None:
        if asked is not None:
            await store.redis.delete(f"{_key(slug, asked)}:job")
        return False
    version = version_of(report)
    if asked is not None and asked != version:
        await store.redis.delete(f"{_key(slug, asked)}:job")  # superseded: nothing writes it now
        if not await store.redis.set(f"{_key(slug, version)}:job", "writing", nx=True, ex=WRITING_SECONDS):
            return True  # the current version's article is being written already
        log.info("%s was refreshed while its article waited: writing the current version's", slug)
    if await store.redis.exists(_key(slug, version)):
        await store.redis.delete(f"{_key(slug, version)}:job")
        return True
    settings = ctx["settings"]
    maker: ImageMaker = ctx.get("image_maker") or (lambda scene: openai_image(settings, scene))
    try:
        await write(store, ctx["services"], settings, report, maker, ctx.get("article_llm"))
        return True
    except Exception:
        log.exception("Couldn't write %s's article", slug)
        why = "Couldn't write the article this time. Try again in a minute."
        await store.redis.set(f"{_key(slug, version)}:job", f"failed|{why}", ex=FAILED_SECONDS)
        return False


# ------------------------------------------------------------------ reading
async def newest(store: Store, openable: set[str]) -> Article | None:
    """The newest article of a report in `openable` that's still that report's current version."""
    for slug in await store.redis.zrevrange(RECENT, 0, 30):
        if slug not in openable:
            continue
        report = await store.get_report(slug)
        raw = await store.redis.get(_key(slug, version_of(report))) if report else None
        if raw:
            return Article.model_validate_json(raw)
    return None


async def current_articles(store: Store, openable: set[str]) -> list[Article]:
    """Every article that's still its report's current version, for reports in `openable`,
    newest first (All Stories, app/briefing.py)."""
    out = []
    for slug in await store.redis.zrevrange(RECENT, 0, -1):
        if slug not in openable:
            continue
        report = await store.get_report(slug)
        raw = await store.redis.get(_key(slug, version_of(report))) if report else None
        if raw:
            out.append(Article.model_validate_json(raw))
    return out


async def _report(request: Request, slug: str) -> Report:
    """The report, if this request may read its article."""
    store: Store = request.app.state.store
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    if report is None:
        raise HTTPException(404, NOT_AVAILABLE)
    if await store.is_featured(report.slug):
        return report
    if anonymous(request):
        raise HTTPException(404, NOT_AVAILABLE)
    viewer = viewer_of(request)
    if viewer is None or await request.app.state.access.can_open(viewer, report.slug, slug):
        return report
    from app.briefing import shared

    if session_of(request) is not None and report.slug in (await shared(request)).openable:
        return report  # on the front page, for everyone signed in
    raise HTTPException(404, NOT_AVAILABLE)


async def state_of(store: Store, report: Report) -> ArticleState:
    key = _key(report.slug, version_of(report))
    raw = await store.redis.get(key)
    if raw:
        return ArticleState(status="ready", article=Article.model_validate_json(raw))
    job = await store.redis.get(f"{key}:job")
    if job == "writing":
        return ArticleState(status="writing")
    if job and job.startswith("failed|"):
        return ArticleState(status="failed", message=job.split("|", 1)[1])
    return ArticleState(status="none")


async def first_read(request: Request, report: Report, state: ArticleState) -> ArticleState:
    """A ready article costs ARTICLE_CREDITS the first time each account reads it (app/billing.py);
    again, nothing. Free: a featured sample's, the admin, and anyone without an account."""
    from app.access import account_of
    from app.billing import ARTICLE_CREDITS, BillingStore, quota_message

    account = account_of(request)
    session = session_of(request)
    if (
        state.status != "ready"
        or state.article is None
        or account is None
        or (session is not None and session.role == "admin")
        or await request.app.state.store.is_featured(report.slug)
    ):
        return state
    which = f"{report.slug}:{state.article.version}"
    if request.method == "GET":
        from app.access import KEY as ACCESS

        if await request.app.state.access.redis.sismember(f"{ACCESS}account:{account}:articles", which):
            return state
        return ArticleState(status="locked", message=f"Read this article for {ARTICLE_CREDITS} credits")
    billing = BillingStore(request.app.state.access)
    allowed, period, limits = await billing.charge(account, ARTICLE_CREDITS, article=which)
    if allowed and not period:
        return state
    if not allowed:
        plan = (await billing.state(account)).plan
        raise HTTPException(402, quota_message(plan, limits, ARTICLE_CREDITS, request.app.state.settings))
    return state.model_copy(update={"charged": ARTICLE_CREDITS})


router = APIRouter(prefix="/api/reports")


@router.get("/{slug}/article", responses={404: {}})
async def get_article(slug: str, request: Request) -> ArticleState:
    report = await _report(request, slug)
    return await first_read(request, report, await state_of(request.app.state.store, report))


@router.post("/{slug}/article", responses={202: {"model": ArticleState}, 402: {}, 404: {}})
async def start_article(slug: str, request: Request, response: Response) -> ArticleState:
    store: Store = request.app.state.store
    report = await _report(request, slug)
    state = await state_of(store, report)
    if state.status in ("ready", "writing"):
        response.status_code = 200 if state.status == "ready" else 202
        return await first_read(request, report, state)
    job = f"{_key(report.slug, version_of(report))}:job"
    if state.status == "failed":
        await store.redis.delete(job)  # Try again
    if await store.redis.set(job, "writing", nx=True, ex=WRITING_SECONDS):  # one writer per article
        try:
            await request.app.state.queue.enqueue_article(report.slug, version_of(report))
        except Exception:
            await store.redis.delete(job)
            log.exception("Couldn't queue %s's article", report.slug)
            raise HTTPException(503, "Couldn't start the article. Try again in a minute.") from None
    response.status_code = 202
    return ArticleState(status="writing")


@router.get("/{slug}/article/image", response_class=Response, responses={200: {"content": {"image/jpeg": {}}}, 404: {}})
async def article_image(slug: str, request: Request) -> Response:
    report = await _report(request, slug)
    raw = await request.app.state.store.redis.get(f"{_key(report.slug, version_of(report))}:img")
    if not raw:
        raise HTTPException(404, "This article has no picture.")
    kind, data = raw.split("|", 1)
    return Response(
        base64.b64decode(data),
        media_type=kind,
        headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"},
    )
