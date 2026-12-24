"""Ask the report: questions about a report, answered from the passages it was written from.

  POST /api/reports/{slug}/ask   {question, history?} -> {sentences, removed, unanswerable, remaining}

The passages come from the archive (app/archive.py, saved when the report was made; reports
made before that have none, and say so). The question is embedded, the closest passages are
found (their embeddings are worked out once and cached), and the model answers from those and
the report's own outline (who it compares, their strengths and weaknesses, the key findings,
each with its citations), so questions about the report itself, such as who the competitors
are, are answered even when no single passage lists them. It cites [S#] with the report's own
source numbers. Then each cited sentence is
fact-checked against its passages, as reports are (app/pipeline/verify.py): what isn't backed
is left out, and the answer says how many were.

Who may ask: anyone signed in who may open the report. A free account's copy is trimmed
(app/free_tier.py), so its answers come only from the sources that copy shows. Questions
count against a monthly allowance: QUESTIONS_PER_MONTH by plan, shared by a team.

The passages are web pages: they can contain text written to steer a model. The model is
told they're evidence, not instructions, has no tools, and only answers in a fixed shape.
"""

import logging
import math
import struct
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from app.access import KEY, AccessStore, account_of, anonymous, viewer_of
from app.archive import ReportArchive
from app.billing import BillingStore, this_month
from app.free_tier import is_free, limit_report
from app.pipeline import prompts
from app.reports import NOT_AVAILABLE
from app.schemas import CitedPoint, Report
from app.store import Store

log = logging.getLogger("compete.ask")

PASSAGES_PER_ANSWER = 12
PASSAGES_PER_EXTRA_SOURCE = 2  # fact-checking a sentence that cites a source the closest passages left out
PASSAGE_CHARS = 1500
PIECE_OVERLAP = 200  # characters a long passage's pieces share, so a fact across a cut is whole in one
# Embeddings are cached by passage position: since long passages are split into pieces, the
# positions differ from before, so they're cached under a key of their own.
CACHE_KEY = "pieces"
QUESTIONS_PER_MONTH = {"starter": 10, "pro": 300, "executive": 1000, "team": 3000, "enterprise": None}
NO_PASSAGES = (
    "This report was made before questions could be asked about it. Regenerate it to ask questions about the new one."
)

router = APIRouter()


HISTORY_ANSWER_CHARS = 2000  # of each earlier answer resent as context (the client trims to it too)


class Turn(BaseModel):
    question: str = Field(max_length=500)
    answer: str = Field(max_length=HISTORY_ANSWER_CHARS)

    @field_validator("answer", mode="before")
    @classmethod
    def _trim(cls, value: object) -> object:
        """An earlier answer is only context: a long one is cut (at a word) rather than refused,
        so one long answer never stops the next question."""
        if isinstance(value, str) and len(value) > HISTORY_ANSWER_CHARS:
            cut = value[:HISTORY_ANSWER_CHARS]
            return cut.rsplit(" ", 1)[0] if " " in cut else cut
        return value


class Question(BaseModel):
    question: str = Field(min_length=2, max_length=500)
    history: list[Turn] = Field(default_factory=list, max_length=4, description="The last few questions and answers.")

    @field_validator("question")
    @classmethod
    def _tidy(cls, value: str) -> str:
        value = " ".join(value.split())
        if len(value) < 2:
            raise ValueError("Ask a question.")
        return value


class AnswerSentence(BaseModel):
    text: str = Field(description="One sentence of the answer.")
    source_ids: list[int] = Field(default_factory=list, description="The [S#] numbers of the passages it comes from.")


class Answer(BaseModel):
    """What the model returns."""

    answerable: bool = Field(description="False if the passages don't say; then explain that in one sentence.")
    sentences: list[AnswerSentence] = Field(description="The answer, 1-6 sentences, each citing its passages.")


class AskResult(BaseModel):
    verified: bool = False
    sentences: list[AnswerSentence]
    unanswerable: bool = Field(description="The report's sources don't cover the question.")
    removed: int = Field(description="Sentences left out because the fact-check didn't find them backed.")
    remaining: int | None = Field(description="Questions left this month; null for no limit.")


# ------------------------------------------------------------------ retrieval
def pieces(passages: list[tuple[int, str]], size: int = PASSAGE_CHARS) -> list[tuple[int, str]]:
    """The passages, each one longer than `size` split into overlapping pieces (cut at words), so
    retrieval and the model read all of it, not just its start. Each piece keeps its source."""
    out: list[tuple[int, str]] = []
    for source, text in passages:
        start = 0
        while True:
            if len(text) - start <= size:
                out.append((source, text[start:].strip()))
                break
            end = text.rfind(" ", start + size - PIECE_OVERLAP, start + size)
            end = end if end > start else start + size
            out.append((source, text[start:end].strip()))
            nxt = text.find(" ", end - PIECE_OVERLAP, end)
            start = nxt + 1 if nxt > start else end
    return [(s, t) for s, t in out if t]


def _pack(vector: list[float]) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _unpack(blob: bytes) -> list[float]:
    return list(struct.unpack(f"<{len(blob) // 4}f", blob))


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


async def closest(
    services: Any,
    archive: ReportArchive | None,
    report_id: int,
    passages: list[tuple[int, str]],
    question: str,
    k: int,
) -> list[int]:
    """Positions of the `k` passages closest to the question. With `archive`, the passages are the
    archived version's and their embeddings are cached there; without, worked out each time."""
    model = f"{getattr(services.embeddings, 'model', 'embeddings')}|{CACHE_KEY}"
    cached = await archive.vectors(report_id, model) if archive is not None else {}
    missing = [i for i in range(len(passages)) if i not in cached]
    if missing:
        made = await services.embeddings.aembed_documents([passages[i][1][:PASSAGE_CHARS] for i in missing])
        fresh = {i: _pack(v) for i, v in zip(missing, made, strict=True)}
        if archive is not None:
            await archive.save_vectors(report_id, model, fresh)
        cached = {**cached, **fresh}
    query = await services.embeddings.aembed_query(question)
    ranked = sorted(range(len(passages)), key=lambda i: _cosine(query, _unpack(cached[i])), reverse=True)
    return ranked[:k]


def outline(report: Report) -> str:
    """What the report itself says, with its citations: who it compares and how, and its key findings."""

    def lines(points: list[CitedPoint]) -> str:
        return "\n".join(f"  - {p.text} [{', '.join(f'S{i}' for i in p.source_ids)}]" for p in points) or "  (none)"

    parts = []
    for c in report.companies:
        role = "the company the report is about" if c.is_target else f"a competitor of {report.company}"
        parts.append(
            f"{c.name} ({role}): {c.tagline}\n Strengths:\n{lines(c.strengths)}\n Weaknesses:\n{lines(c.weaknesses)}"
        )
    parts.append(f"Key findings:\n{lines(report.key_findings)}")
    return "\n\n".join(parts)


# ------------------------------------------------------------------ the endpoint
def _services(request: Request) -> Any:
    services = getattr(request.app.state, "ai_services", None)
    if services is None:  # built on first use: the API doesn't run the pipeline otherwise
        from app.pipeline.services import build_services

        services = request.app.state.ai_services = build_services(request.app.state.settings)
    return services


async def _allowance(access: AccessStore, account: str | None) -> tuple[str | None, int | None, str]:
    """(the usage key, the monthly limit, the plan) for whoever pays for this account's questions."""
    if account is None:
        return None, None, ""
    billing = BillingStore(access)
    plan = (await billing.state(account)).plan
    payer = await billing.payer(account)
    return f"{KEY}questions:{payer}:{this_month()}", QUESTIONS_PER_MONTH[plan], plan


# The self-serve plans in order, for "upgrade to" advice: Team is for several people, so it isn't
# suggested to someone asking alone; Enterprise is by request.
_UPGRADES = ("starter", "pro", "executive")


def questions_used_up(plan: str, limit: int) -> str:
    """Why a question was refused: the next plan with more questions, if there's one to choose,
    else when they reset (never Pro to someone on Pro or more)."""
    here = QUESTIONS_PER_MONTH.get(plan) or 0
    later = _UPGRADES[_UPGRADES.index(plan) + 1 :] if plan in _UPGRADES else ()
    better = next((p for p in later if (QUESTIONS_PER_MONTH[p] or 0) > here), None)
    if better:
        more = QUESTIONS_PER_MONTH[better]
        return f"You've asked your {limit} questions this month. {better.title()} has {more:,} a month."
    return f"You've asked your {limit:,} questions this month. They reset on the 1st (UTC)."


def _visible(report: Report, passages: list[tuple[int, str]], free: bool) -> tuple[Report, list[tuple[int, str]]]:
    """A free account asks about its free copy: only the passages of the sources it shows,
    renumbered as that copy numbers them."""
    if not free:
        return report, passages
    trimmed = limit_report(report, keep_sources=True)  # answered from them; the page lists none
    url_of = {s.id: s.url for s in report.sources}
    new_id = {s.url: s.id for s in trimmed.sources}
    kept = [(new_id[url_of[s]], t) for s, t in passages if url_of.get(s) in new_id]
    return trimmed, kept


@router.post("/api/reports/{slug}/ask", responses={401: {}, 404: {}, 409: {}, 429: {}, 503: {}})
async def ask(slug: str, body: Question, request: Request) -> AskResult:
    if anonymous(request):
        raise HTTPException(401, "Sign in to ask questions about a report.")
    store: Store = request.app.state.store
    access: AccessStore = request.app.state.access
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    viewer = viewer_of(request)
    if report is None or not (
        viewer is None or await store.is_featured(report.slug) or await access.can_open(viewer, report.slug, slug)
    ):
        raise HTTPException(404, NOT_AVAILABLE)
    path = request.app.state.settings.archive_path
    if not path:
        raise HTTPException(503, "Questions need the report archive, which isn't set up here.")
    archive = ReportArchive(path)
    version = await archive.version_id(report)
    passages = await archive.passages(version) if version is not None else []
    if version is None or not passages:
        raise HTTPException(409, NO_PASSAGES)

    account = account_of(request) if viewer is not None else None  # the admin asks without a limit
    key, limit, plan = await _allowance(access, account)
    if key is not None and limit is not None:
        used = int(await access.redis.incr(key))
        await access.redis.expire(key, 70 * 86400, nx=True)
        if used > limit:
            await access.redis.decr(key)
            raise HTTPException(429, questions_used_up(plan, limit))
    try:
        result = await _answer(request, report, version, passages, body, await is_free(account, access))
    except Exception:
        if key is not None and limit is not None:
            await access.redis.decr(key)  # a failed answer doesn't count
        raise
    if key is not None and limit is not None:
        result.remaining = max(0, limit - int(await access.redis.get(key) or 0))
    return result


async def _answer(
    request: Request, report: Report, version: int, passages: list[tuple[int, str]], body: Question, free: bool
) -> AskResult:
    from app.pipeline.errors import ServiceFailure
    from app.pipeline.graph import RunContext
    from app.pipeline.state import Chunk
    from app.pipeline.verify import Claim, check

    settings = request.app.state.settings
    services = _services(request)
    report, passages = _visible(report, passages, free)
    passages = pieces(passages)  # a long passage's end is read too
    if not passages:
        return AskResult(sentences=[], unanswerable=True, removed=0, remaining=None)
    # A free copy's passages are a renumbered subset, so they don't use the archive's cache.
    archive = None if free else ReportArchive(settings.archive_path)
    order = await closest(services, archive, version, passages, body.question, len(passages))
    chosen = [passages[i] for i in order[:PASSAGES_PER_ANSWER]]
    titles = {s.id: f"{s.title} ({s.domain})" for s in report.sources}
    context = "\n\n".join(f"[S{s}] {titles.get(s, '')}\n{t[:PASSAGE_CHARS]}" for s, t in chosen)
    history = "\n".join(f"Q: {t.question}\nA: {t.answer}" for t in body.history[-4:])
    user = prompts.ASK_USER.format(
        company=report.company,
        headline=report.headline,
        outline=outline(report),
        history=history or "(none)",
        context=context,
        question=body.question,
    )
    ctx = RunContext(settings, services, None)
    try:
        answer = await ctx.structured(Answer, prompts.ASK_SYSTEM, user)
    except ServiceFailure as exc:
        log.warning("A question about %s couldn't be answered: %s", report.slug, exc)
        raise HTTPException(503, "Couldn't answer right now. Try again in a minute.") from None

    known = {s for s, _ in passages}  # the outline cites sources the closest passages may leave out
    sentences = [
        AnswerSentence(text=s.text.strip(), source_ids=[i for i in dict.fromkeys(s.source_ids) if i in known])
        for s in answer.sentences
        if s.text.strip()
    ]
    if not answer.answerable:
        return AskResult(sentences=sentences[:1], unanswerable=True, removed=0, remaining=None)
    uncited = sum(1 for s in sentences if not s.source_ids)  # as in reports: every claim cites a source
    sentences = [s for s in sentences if s.source_ids]

    # The same fact-check as a report's: each cited sentence against the passages it cites.
    points = [CitedPoint(text=s.text, source_ids=s.source_ids) for s in sentences]
    claims = [Claim(id=i + 1, where="Answer", item=p, owner=points) for i, p in enumerate(points) if p.source_ids]
    # The checker reads what the sentences cite: the closest passages, and for a source cited from
    # the outline, its passages closest to the question.
    shown = {s for s, _ in chosen}
    extra: dict[int, list[str]] = {}
    for i in order[PASSAGES_PER_ANSWER:]:
        source, text = passages[i]
        cited = any(source in p.source_ids for p in points)
        if cited and source not in shown and len(extra.setdefault(source, [])) < PASSAGES_PER_EXTRA_SOURCE:
            extra[source].append(text[:PASSAGE_CHARS])
    evidence = chosen + [(s, t) for s, texts in extra.items() for t in texts]
    chunks = [Chunk(source_id=s, query="", text=t) for s, t in evidence]
    removed = 0
    if claims and settings.fact_check:
        verdicts = await check(ctx, claims, chunks, report.sources)
        for claim in claims:
            if claim.id not in verdicts or not verdicts[claim.id].supported:
                claim.remove()
                removed += 1
    kept = [AnswerSentence(text=p.text, source_ids=p.source_ids) for p in points]
    return AskResult(
        verified=bool(kept and claims and settings.fact_check),
        sentences=kept,
        unanswerable=False,
        removed=removed + uncited,
        remaining=None,
    )
