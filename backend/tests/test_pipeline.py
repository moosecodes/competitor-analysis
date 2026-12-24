import pytest

from app.pipeline.graph import InvalidCompanyError, PipelineError, run_analysis
from app.pipeline.services import SearchHit
from app.pipeline.state import GapReview, ResearchPlan
from app.schemas import ProgressEvent, Report, ReportDraft, slugify
from tests.fakes import FakeLLM, FakeSearch, fake_services, make_settings, sample_draft, sufficient, valid_plan


def collect_ids(report: Report) -> set[int]:
    ids: set[int] = set()
    for p in report.key_findings:
        ids.update(p.source_ids)
    for c in report.companies:
        for p in c.strengths + c.weaknesses:
            ids.update(p.source_ids)
    for r in report.risks:
        ids.update(r.source_ids)
    for rec in report.recommendations:
        ids.update(rec.source_ids)
    return ids


async def test_full_run_produces_cited_report() -> None:
    # Ids 3 and 1 exist; 999 is a hallucinated citation that must be dropped.
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([3, 1, 999])]})
    search = FakeSearch()
    events: list[ProgressEvent] = []

    report = await run_analysis("nvidia", make_settings(), fake_services(llm, search), on_event=events.append)

    assert report.company == "NVIDIA"
    assert report.slug == "nvidia"
    assert report.companies[0].name == "NVIDIA" and report.companies[0].is_target
    # Case-insensitive duplicate query removed.
    assert search.queries == ["NVIDIA market share", "NVIDIA pricing", "NVIDIA vs AMD"]
    # Citations renumbered 1..n in reading order; unknown id gone.
    assert [s.id for s in report.sources] == [1, 2]
    assert report.key_findings[0].source_ids == [1, 2]
    assert collect_ids(report) == {1, 2}
    assert report.stats.research_rounds == 1
    assert report.stats.input_tokens == 300  # plan + review + draft

    steps = [(e.step, e.status) for e in events if e.status != "progress"]
    assert steps == [
        ("plan", "started"),
        ("plan", "completed"),
        ("research", "started"),
        ("research", "completed"),
        ("review", "started"),
        ("review", "completed"),
        ("draft", "started"),
        ("draft", "completed"),
    ]


async def test_shared_urls_become_one_source_and_empty_hits_are_skipped() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    captured: dict[str, int] = {}

    def on_event(event: ProgressEvent) -> None:
        if event.step == "research" and event.status == "completed":
            captured["sources"] = int(event.data["sources"])  # type: ignore[call-overload]

    await run_analysis("NVIDIA", make_settings(), fake_services(llm), on_event=on_event)
    # 3 unique query URLs + 1 shared URL; the empty-content hit is ignored.
    assert captured["sources"] == 4


async def test_invalid_company_stops_before_searching() -> None:
    plan = ResearchPlan(
        is_valid_company=False, reason="Not a company", canonical_name="", sector="", competitors=[], queries=[]
    )
    llm = FakeLLM({ResearchPlan: [plan]})
    search = FakeSearch()

    with pytest.raises(InvalidCompanyError, match="Not a company"):
        await run_analysis("asdfgh", make_settings(), fake_services(llm, search))
    assert search.queries == []


async def test_blank_company_is_rejected() -> None:
    with pytest.raises(InvalidCompanyError):
        await run_analysis("   ", make_settings(), fake_services(FakeLLM({})))


async def test_reviewer_gaps_trigger_another_round_without_repeating_queries() -> None:
    gaps = GapReview(
        sufficient=False,
        missing_topics=["supply chain"],
        follow_up_queries=["NVIDIA pricing", "NVIDIA TSMC supply chain"],  # first one already ran
    )
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [gaps], ReportDraft: [sample_draft([1])]})
    search = FakeSearch()

    report = await run_analysis("NVIDIA", make_settings(max_research_rounds=2), fake_services(llm, search))

    assert search.queries[-1] == "NVIDIA TSMC supply chain"
    assert search.queries.count("NVIDIA pricing") == 1
    assert report.stats.research_rounds == 2
    # Max rounds reached, so the reviewer is not asked a second time.
    assert llm.count(GapReview) == 1


async def test_single_round_skips_review() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], ReportDraft: [sample_draft([1])]})
    await run_analysis("NVIDIA", make_settings(max_research_rounds=1), fake_services(llm))
    assert llm.count(GapReview) == 0


async def test_failed_search_does_not_sink_the_run() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    report = await run_analysis("NVIDIA", make_settings(), fake_services(llm, FakeSearch(fail_on={"NVIDIA pricing"})))
    assert report.sources


async def test_no_results_raises() -> None:
    class EmptySearch(FakeSearch):
        async def search(self, query: str) -> list:  # type: ignore[override]
            return []

    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()]})
    with pytest.raises(PipelineError, match="found nothing usable about NVIDIA") as caught:
        await run_analysis("NVIDIA", make_settings(), fake_services(llm, EmptySearch()))
    assert caught.value.step == "draft"
    assert caught.value.detail and "returned no pages" in caught.value.detail


async def test_retrieval_caps_context_when_evidence_is_large() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    await run_analysis("NVIDIA", make_settings(max_context_chunks=3), fake_services(llm))

    draft_prompt = next(user for schema, user in llm.calls if schema is ReportDraft)
    passages = sum(line.count("Evidence about") + line.count("Shared note") for line in draft_prompt.splitlines())
    assert passages == 3


def test_slugify() -> None:
    assert slugify("Procter & Gamble") == "procter-gamble"
    assert slugify("  Nestlé S.A. ") == "nestle-s-a"


def test_empty_api_keys_are_rejected_at_startup() -> None:
    from pydantic import ValidationError

    from tests.fakes import make_settings

    with pytest.raises(ValidationError, match="openai_api_key"):
        make_settings(openai_api_key="  ")


def test_blank_base_url_in_environment_still_reaches_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    """Regression: Docker's env_file exports OPENAI_BASE_URL="" and the SDK used it as the URL."""
    from app.config import OPENAI_DEFAULT_BASE_URL
    from app.pipeline.services import build_services
    from tests.fakes import make_settings

    monkeypatch.setenv("OPENAI_BASE_URL", "")
    monkeypatch.setenv("OPENAI_API_BASE", "")
    settings = make_settings(openai_base_url="")
    assert settings.openai_base_url == OPENAI_DEFAULT_BASE_URL

    services = build_services(settings)
    assert str(services.embeddings.async_client._client.base_url).rstrip("/") == OPENAI_DEFAULT_BASE_URL
    assert str(services.llm._chat.root_async_client.base_url).rstrip("/") == OPENAI_DEFAULT_BASE_URL  # type: ignore[attr-defined]


def test_reasoning_settings_reach_the_request() -> None:
    from pydantic import ValidationError

    from app.pipeline.services import OpenAILLM
    from tests.fakes import make_settings

    def payload(**overrides: object) -> dict[str, object]:
        chat = OpenAILLM(make_settings(**overrides))._chat
        return chat._get_request_payload([("user", "hi")])  # type: ignore[no-any-return]

    luna = payload(llm_model="gpt-6-luna", llm_reasoning_effort="none", llm_temperature=0)
    assert (luna["model"], luna["temperature"], luna["reasoning_effort"]) == ("gpt-6-luna", 0.0, "none")

    reasoning = payload(llm_model="gpt-6-luna", llm_reasoning_effort="low", llm_temperature="")
    assert reasoning["reasoning_effort"] == "low" and "temperature" not in reasoning

    assert "reasoning_effort" not in payload(llm_model="gpt-4o-mini", llm_reasoning_effort="", llm_temperature=0)

    # Defaults: gpt-6-luna reasoning at "low", so no temperature is sent.
    default = payload()
    assert (default["model"], default["reasoning_effort"]) == ("gpt-6-luna", "low") and "temperature" not in default

    with pytest.raises(ValidationError, match="needs LLM_TEMPERATURE to be empty"):
        make_settings(llm_reasoning_effort="low", llm_temperature=0)


async def test_inline_citation_markers_are_stripped_from_text() -> None:
    draft = sample_draft([1])
    draft.executive_summary = "NVIDIA leads [S4][S52] the market [S1]."
    draft.key_findings[0].text = "Share is about 75% [S12]."
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [draft]})
    report = await run_analysis("NVIDIA", make_settings(), fake_services(llm))
    assert report.executive_summary == "NVIDIA leads the market."
    assert report.key_findings[0].text == "Share is about 75%."
    assert report.key_findings[0].source_ids == [1]  # real citations untouched


def draft_with(*names: str) -> ReportDraft:
    """sample_draft, profiling the target and only these competitors."""
    from tests.fakes import profile

    return sample_draft([1]).model_copy(
        update={"companies": [profile("NVIDIA", True, [1]), *(profile(n, False, [1]) for n in names)]}
    )


async def test_a_draft_without_rivals_is_asked_once_to_add_them() -> None:
    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [draft_with(), draft_with("AMD", "Intel")],
        }
    )
    events: list[ProgressEvent] = []

    report = await run_analysis("nvidia", make_settings(), fake_services(llm, FakeSearch()), on_event=events.append)

    assert [c.name for c in report.companies] == ["NVIDIA", "AMD", "Intel"]
    drafts = [user for schema, user in llm.calls if schema is ReportDraft]
    assert len(drafts) == 2
    assert "profiled only 0 competitor(s)" in drafts[1] and "AMD, Intel" in drafts[1]
    assert any(e.message.startswith("Only 0 competitor(s) profiled") for e in events)


async def test_the_retry_is_kept_only_if_it_compares_more() -> None:
    llm = FakeLLM(
        {ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [draft_with("AMD"), draft_with()]}
    )

    report = await run_analysis("nvidia", make_settings(), fake_services(llm, FakeSearch()))

    assert [c.name for c in report.companies] == ["NVIDIA", "AMD"]  # the first draft: still saved, not failed


async def test_a_draft_with_two_rivals_is_not_retried() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [draft_with("AMD", "Intel")]})

    await run_analysis("nvidia", make_settings(), fake_services(llm, FakeSearch()))

    assert sum(1 for schema, _ in llm.calls if schema is ReportDraft) == 1


async def test_a_website_identifies_the_company_from_its_own_pages() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    search = FakeSearch()
    events: list[ProgressEvent] = []

    report = await run_analysis(
        "nvidia.com", make_settings(), fake_services(llm, search), on_event=events.append, website="nvidia.com"
    )

    assert search.sites == ["nvidia.com"]
    assert (report.company, report.slug, report.website) == ("NVIDIA", "nvidia", "nvidia.com")
    planner_prompt = next(user for schema, user in llm.calls if schema is ResearchPlan)
    assert "Official website: nvidia.com" in planner_prompt
    assert "NVIDIA, the AI computing company." in planner_prompt and "About NVIDIA Corporation." in planner_prompt
    assert "Not their own site." not in planner_prompt  # only pages on the website itself
    assert events[0].message == "Reading nvidia.com to identify the company"


async def test_a_website_with_no_pages_stops_before_planning() -> None:
    llm = FakeLLM({})
    search = FakeSearch(site_pages=[SearchHit(title="Elsewhere", url="https://other.example/x", content="Hi.")])
    with pytest.raises(InvalidCompanyError, match=r"couldn.t find a website at nvidia-typo\.com"):
        await run_analysis("nvidia-typo.com", make_settings(), fake_services(llm, search), website="nvidia-typo.com")
    assert llm.calls == [] and search.queries == []


async def test_a_name_alone_still_works_for_older_reports() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    search = FakeSearch()
    report = await run_analysis("NVIDIA", make_settings(), fake_services(llm, search))
    assert search.sites == [] and report.website is None


async def test_every_claim_in_a_report_cites_a_source() -> None:
    """Claims with no citation, or citing only passages that don't exist, aren't kept."""
    from app.schemas import CitedPoint, Recommendation, Risk

    draft = sample_draft([1])
    draft.key_findings = [CitedPoint(text="Cited", source_ids=[1]), CitedPoint(text="Bare", source_ids=[])]
    draft.swot.threats = [CitedPoint(text="Made-up source", source_ids=[999])]
    draft.risks.append(Risk(title="Uncited risk", description="d", severity="low"))
    draft.recommendations.append(Recommendation(title="Uncited", rationale="r", priority="low", horizon="0-6 months"))
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [draft]})

    report = await run_analysis("nvidia", make_settings(), fake_services(llm))

    claims = [*report.key_findings, *report.swot.strengths, *report.swot.weaknesses, *report.swot.opportunities]
    claims += [*report.swot.threats, *report.risks, *report.recommendations]
    claims += [p for c in report.companies for p in [*c.strengths, *c.weaknesses]]
    assert claims and all(c.source_ids for c in claims)
    assert [p.text for p in report.key_findings] == ["Cited"]
    assert report.swot.threats == []
    assert [r.title for r in report.risks] == ["Export controls"]


async def test_cancelling_a_report_stops_its_researchers() -> None:
    import asyncio

    started = asyncio.Event()
    stopped: list[str] = []

    class Stalled(FakeSearch):
        async def search(self, query: str) -> list[SearchHit]:
            started.set()
            try:
                await asyncio.sleep(3600)  # a provider call that never comes back
            except asyncio.CancelledError:
                stopped.append(query)
                raise
            return []

    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    report = asyncio.ensure_future(run_analysis("nvidia", make_settings(), fake_services(llm, Stalled())))
    await asyncio.wait_for(started.wait(), 5)
    report.cancel()  # the job's own time limit, or a shutdown
    with pytest.raises(asyncio.CancelledError):
        await report
    await asyncio.sleep(0)
    assert stopped  # each stalled search was cancelled with the report, not left running
    leftover = [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    assert leftover == []


def test_a_malformed_search_answer_is_the_providers_failure_and_bad_rows_are_skipped() -> None:
    import httpx

    from app.pipeline.errors import ServiceFailure
    from app.pipeline.services import parse_results

    def answer(content: bytes) -> httpx.Response:
        return httpx.Response(200, content=content, headers={"Content-Type": "application/json"})

    for broken in (b"<html>oops</html>", b'{"results": null}', b'{"results": "x"}', b"[1, 2]"):
        with pytest.raises(ServiceFailure, match="Tavily"):
            parse_results(answer(broken))
    assert parse_results(answer(b"{}")) == []  # no results: an empty search
    rows = (
        b'{"results": [{"url": "https://a.example", "title": "A", "content": "ok"}, 7, {"title": "no url"},'
        b' {"url": "javascript:alert(1)"}, {"url": "https://b.example", "title": null, "content": 5}]}'
    )
    hits = parse_results(answer(rows))
    assert [(h.url, h.title, h.content) for h in hits] == [
        ("https://a.example", "A", "ok"),
        ("https://b.example", "https://b.example", ""),
    ]


def test_a_new_writer_model_makes_a_report_refreshable() -> None:
    from app.reports import same_writer
    from tests.fakes import sample_report

    report = sample_report("NVIDIA")
    report.stats.model = "gpt-6-luna"
    report.stats.role_models = {"writer": "gpt-6.2-sol (medium)"}
    assert same_writer(report, make_settings(llm_model="gpt-6-luna", writer_model="gpt-6.2-sol"))
    assert not same_writer(
        report, make_settings(llm_model="gpt-6-luna", writer_model="gpt-7")
    )  # only the writer changed
    assert not same_writer(report, make_settings(llm_model="gpt-6-luna", writer_model=None))
    report.stats.role_models = None
    assert same_writer(report, make_settings(llm_model="gpt-6-luna", writer_model=None))


async def test_the_search_client_closes_only_what_it_made() -> None:
    import httpx

    from app.pipeline.services import Services, TavilySearchClient

    settings = make_settings()
    own = TavilySearchClient(settings)
    await Services(llm=FakeLLM({}), search=own, embeddings=None).aclose()  # type: ignore[arg-type]
    assert own._client.is_closed
    given = httpx.AsyncClient()
    await TavilySearchClient(settings, client=given).aclose()
    assert not given.is_closed  # the caller's to close
    await given.aclose()
    await Services(llm=FakeLLM({}), search=FakeSearch(), embeddings=None).aclose()  # type: ignore[arg-type]
