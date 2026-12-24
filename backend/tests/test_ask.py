"""Ask the report (app/ask.py): answers from the passages a report was written from, cited,
fact-checked, limited by plan, and never from what a free copy hides."""

import re
from collections.abc import AsyncIterator
from itertools import pairwise
from pathlib import Path

import fakeredis
import pytest
from fastapi import FastAPI

from app.api import create_app
from app.archive import ReportArchive
from app.ask import PASSAGE_CHARS, Answer, AnswerSentence, pieces
from app.billing import BillingStore
from app.pipeline.graph import run_analysis
from app.pipeline.state import ClaimCheck, ClaimVerdict, GapReview, ResearchPlan
from app.schemas import ReportDraft
from app.store import Store
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_access import ACCOUNTS, as_jane, client
from tests.test_api import FakeQueue
from tests.test_free_tier import JANE, full_report

PASSAGES = [
    (1, "NVIDIA holds about 80% of the data-center GPU market."),
    (2, "AMD's MI300 is gaining share with cloud providers."),
    (5, "Broadcom designs custom AI chips for hyperscalers."),  # a hidden rival's source in a free copy
]


def answer(*sentences: tuple[str, list[int]], answerable: bool = True) -> Answer:
    return Answer(answerable=answerable, sentences=[AnswerSentence(text=t, source_ids=s) for t, s in sentences])


def checker(unsupported: set[str] = frozenset()):  # type: ignore[assignment]
    def respond(user: str) -> ClaimCheck:
        claims = re.findall(r"\[C(\d+)\][^\n]*\n([^\n]*)", user)
        verdicts = [ClaimVerdict(claim=int(i), supported=t not in unsupported, note="") for i, t in claims]
        return ClaimCheck(verdicts=verdicts)

    return respond


@pytest.fixture
async def app(tmp_path: Path) -> AsyncIterator[FastAPI]:
    path = tmp_path / "reports.sqlite3"
    settings = make_settings(**ACCOUNTS, archive_path=str(path), fact_check=True)
    store = Store(fakeredis.FakeAsyncRedis(decode_responses=True), settings)
    llm = FakeLLM({ClaimCheck: checker({"Made up"})})
    application = create_app(settings=settings, store=store, queue=FakeQueue(), services=fake_services(llm))
    application.state.test_llm = llm
    async with application.router.lifespan_context(application):
        report = full_report()  # NVIDIA and four rivals; sources 1-6
        report._passages = list(PASSAGES)
        await store.save_report(report)
        await ReportArchive(path).add(report)
        await application.state.access.grant(JANE, "nvidia")
        yield application


def llm_of(app: FastAPI) -> FakeLLM:
    return app.state.test_llm  # type: ignore[no-any-return]


async def test_an_answer_cites_the_reports_sources_and_is_fact_checked(app: FastAPI) -> None:
    llm_of(app).responses[Answer] = [answer(("NVIDIA leads with about 80%.", [1]), ("Made up", [2]), ("No cite", []))]
    await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
    async with client(app) as jane:
        await as_jane(app, jane)
        got = await jane.post("/api/reports/nvidia/ask", json={"question": "  How big is NVIDIA's share? "})
    assert got.status_code == 200
    body = got.json()
    assert body["sentences"] == [{"text": "NVIDIA leads with about 80%.", "source_ids": [1]}]
    assert body["removed"] == 2  # one not backed, one citing nothing
    assert body["unanswerable"] is False and body["remaining"] == 299
    (_, prompt) = next(c for c in llm_of(app).calls if c[0] is Answer)
    assert "Question: How big is NVIDIA's share?" in prompt and "[S1]" in prompt and "80%" in prompt


async def test_who_the_competitors_are_is_answered_from_the_reports_outline(
    app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    """No passage need list the rivals: the model sees the report's own outline, and a sentence
    citing a source the closest passages left out is checked against that source's passages."""
    import app.ask as ask

    async def closest(*_: object, **__: object) -> list[int]:
        return [0, 2, 1]  # NVIDIA's passage, then Broadcom's, then AMD's

    monkeypatch.setattr(ask, "closest", closest)
    monkeypatch.setattr(ask, "PASSAGES_PER_ANSWER", 1)
    llm_of(app).responses[Answer] = [answer(("AMD, whose MI300 is gaining share.", [2]))]
    await BillingStore(app.state.access).set_plan(JANE, plan="pro", source="admin", status="active")
    async with client(app) as jane:
        await as_jane(app, jane)
        body = (await jane.post("/api/reports/nvidia/ask", json={"question": "Who are the competitors?"})).json()
    assert body["sentences"] == [{"text": "AMD, whose MI300 is gaining share.", "source_ids": [2]}]
    (_, prompt) = next(c for c in llm_of(app).calls if c[0] is Answer)
    for rival in ("AMD", "Intel", "Qualcomm", "Broadcom"):
        assert f"{rival} (a competitor of NVIDIA)" in prompt
    assert "Strong [S2]" in prompt and "MI300" not in prompt  # AMD's passage isn't among the closest
    (_, check) = next(c for c in llm_of(app).calls if c[0] is ClaimCheck)
    assert "MI300" in check and "custom AI chips" not in check  # its cited source's passage, nothing else uncited


async def test_a_free_copy_answers_only_from_what_it_shows(app: FastAPI) -> None:
    llm_of(app).responses[Answer] = [answer(("AMD is gaining.", [2]))]
    async with client(app) as jane:
        await as_jane(app, jane)  # Starter: the copy shows NVIDIA, AMD and Intel, not Broadcom
        got = await jane.post("/api/reports/nvidia/ask", json={"question": "What about Broadcom?"})
    assert got.status_code == 200 and got.json()["remaining"] == 9
    (_, prompt) = next(c for c in llm_of(app).calls if c[0] is Answer)
    assert "custom AI chips" not in prompt  # the hidden rival's passage never reaches the model
    assert "MI300" in prompt
    assert "Broadcom" not in prompt.split("Question:")[0] and "Qualcomm" not in prompt  # nor its outline


async def test_who_may_ask(app: FastAPI) -> None:
    store: Store = app.state.store
    await store.save_report(sample_report("Globex"))
    async with client(app) as stranger:  # not signed in
        assert (await stranger.post("/api/reports/nvidia/ask", json={"question": "Hi?"})).status_code == 401
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.post("/api/reports/globex/ask", json={"question": "Hi?"})).status_code == 404
        await app.state.access.grant(JANE, "globex")  # hers, but made before passages were kept
        older = await jane.post("/api/reports/globex/ask", json={"question": "Hi?"})
        assert older.status_code == 409 and "Regenerate" in older.json()["detail"]


async def test_questions_are_limited_by_plan(app: FastAPI) -> None:
    llm_of(app).responses[Answer] = lambda _: answer(("NVIDIA leads.", [1]))
    async with client(app) as jane:
        await as_jane(app, jane)
        for _ in range(10):
            assert (await jane.post("/api/reports/nvidia/ask", json={"question": "Share?"})).status_code == 200
        refused = await jane.post("/api/reports/nvidia/ask", json={"question": "Share?"})
        assert refused.status_code == 429 and "10 questions" in refused.json()["detail"]


async def test_unanswerable_questions_say_so(app: FastAPI) -> None:
    llm_of(app).responses[Answer] = [
        answer(("The sources don't cover NVIDIA's office locations.", []), answerable=False)
    ]
    async with client(app) as jane:
        await as_jane(app, jane)
        body = (await jane.post("/api/reports/nvidia/ask", json={"question": "Where are its offices?"})).json()
    assert body["unanswerable"] is True and "don't cover" in body["sentences"][0]["text"]


async def test_a_new_report_keeps_its_passages_numbered_as_it_cites_them(tmp_path: Path) -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    report = await run_analysis("nvidia", make_settings(), fake_services(llm))
    assert report._passages and {s for s, _ in report._passages} <= {s.id for s in report.sources}
    assert "_passages" not in report.model_dump_json()  # never served
    archive = ReportArchive(tmp_path / "a.sqlite3")
    await archive.add(report)
    version = await archive.version_id(report)
    assert version is not None and await archive.passages(version) == report._passages


def test_a_long_passage_is_split_so_its_end_is_read() -> None:
    words = " ".join(f"word{i}" for i in range(900))  # about 7,000 characters
    split = pieces([(3, words), (4, "short one")])
    assert split[-1] == (4, "short one")  # short passages stay as they are
    parts = [t for s, t in split if s == 3]
    assert len(parts) > 1 and all(len(t) <= PASSAGE_CHARS for t in parts)
    assert parts[0].startswith("word0 ") and parts[-1].endswith("word899")  # nothing lost at either end
    joined = set(" ".join(parts).split())
    assert joined == set(words.split())  # every word is in a piece
    for a, b in pairwise(parts):  # neighbours overlap, cut at words
        assert a.split()[-1] in b.split()


async def test_missing_verdict_is_never_treated_as_support(app: FastAPI) -> None:
    llm_of(app).responses[Answer] = [answer(("No verdict", [1]))]
    llm_of(app).responses[ClaimCheck] = [ClaimCheck(verdicts=[])]
    async with client(app) as jane:
        await as_jane(app, jane)
        result = (await jane.post("/api/reports/nvidia/ask", json={"question": "How big?"})).json()
    assert result["sentences"] == [] and not result["verified"]


def test_a_long_earlier_answer_is_trimmed_not_refused() -> None:
    from app.ask import HISTORY_ANSWER_CHARS, Question

    long = "word " * 2000  # 10,000 characters: one long answer
    q = Question.model_validate({"question": "And next?", "history": [{"question": "First?", "answer": long}] * 4})
    assert all(len(t.answer) <= HISTORY_ANSWER_CHARS for t in q.history)
    assert q.history[0].answer.endswith("word")  # cut at a word


def test_used_up_questions_suggest_a_bigger_plan_or_the_reset() -> None:
    from app.ask import questions_used_up

    assert "Pro has 300 a month" in questions_used_up("starter", 10)
    assert "Executive has 1,000 a month" in questions_used_up("pro", 300)
    assert "reset on the 1st" in questions_used_up("executive", 1000)  # never "upgrade to Pro"
    assert "reset on the 1st" in questions_used_up("team", 3000)
    assert "Pro" not in questions_used_up("team", 3000)
