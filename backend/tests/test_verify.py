"""The fact-check (app/pipeline/verify.py): claims checked against their cited passages,
corrected once, and removed if still unsupported."""

import re

from app.pipeline.graph import RunContext, run_analysis
from app.pipeline.services import ServiceFailure
from app.pipeline.state import (
    Chunk,
    ClaimCheck,
    ClaimFix,
    ClaimVerdict,
    GapReview,
    ProseCheck,
    ProseVerdict,
    ResearchPlan,
    Revision,
)
from app.pipeline.verify import PASSAGE_CHARS, _passages, collect_claims, fact_check
from app.schemas import CitedPoint, ProgressEvent, ReportDraft, Source
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sufficient, valid_plan

SOURCES = [
    Source(id=1, title="Annual report", url="https://a.example/1", domain="a.example"),
    Source(id=2, title="Analyst note", url="https://b.example/2", domain="b.example"),
]
CHUNKS = [
    Chunk(source_id=1, query="q", text="NVIDIA holds about 80% of the data-center GPU market."),
    Chunk(source_id=2, query="q", text="AMD's MI300 is gaining share with cloud providers."),
]


def claim_ids(user: str) -> list[tuple[int, str]]:
    """The [C#] claims in a checker prompt, with each claim's text (the line after its label)."""
    return [(int(m[1]), m[2]) for m in re.finditer(r"\[C(\d+)\][^\n]*\n([^\n]*)", user)]


def checker(unsupported: set[str] = frozenset()):  # type: ignore[assignment]
    """A fake checker: every claim is supported unless its text is in `unsupported`."""

    def respond(user: str) -> ClaimCheck:
        return ClaimCheck(
            verdicts=[
                ClaimVerdict(claim=i, supported=text not in unsupported, note="" if text not in unsupported else "No.")
                for i, text in claim_ids(user)
            ]
        )

    return respond


def draft_with(*points: CitedPoint) -> ReportDraft:
    draft = sample_draft([1])
    draft.key_findings = list(points)
    return draft


def context(llm: FakeLLM, events: list[ProgressEvent] | None = None, **settings: object) -> RunContext:
    return RunContext(
        make_settings(fact_check=True, **settings), fake_services(llm), events.append if events is not None else None
    )


async def run(ctx: RunContext, draft: ReportDraft):  # type: ignore[no-untyped-def]
    return await fact_check(ctx, draft, "NVIDIA", CHUNKS, SOURCES, context="[S1] ...\n[S2] ...")


def test_collects_every_cited_item_and_drops_unknown_citations() -> None:
    draft = sample_draft([1])
    draft.key_findings = [
        CitedPoint(text="Cited", source_ids=[1]),
        CitedPoint(text="Uncited", source_ids=[]),
        CitedPoint(text="Made-up source only", source_ids=[999]),
        CitedPoint(text="Partly made up", source_ids=[999, 2]),
    ]
    claims = collect_claims(draft, {1, 2})
    texts = [c.text for c in claims]
    assert texts[:2] == ["Cited", "Partly made up"]
    assert draft.key_findings[3].source_ids == [2]  # the made-up id is gone
    assert draft.key_findings[2].source_ids == []
    # Every kind of cited item is a claim: strengths, SWOT, risks (title: description), recommendations.
    assert "Strong" in texts and "Finding" in texts
    assert "Export controls: d" in texts and "Act: r" in texts
    assert [c.id for c in claims] == list(range(1, len(claims) + 1))


async def test_all_supported_changes_nothing() -> None:
    llm = FakeLLM({ClaimCheck: checker()})
    events: list[ProgressEvent] = []
    draft = draft_with(CitedPoint(text="NVIDIA leads", source_ids=[1]))
    before = draft.model_dump()

    result = await run(context(llm, events), draft)

    assert draft.model_dump() == before
    assert result.checked == result.supported and result.checked > 0
    assert (result.corrected, result.removed, result.unchecked) == (0, 0, 0)
    assert llm.count(Revision) == 0
    assert [(e.step, e.status) for e in events if e.status != "progress"] == [
        ("verify", "started"),
        ("verify", "completed"),
    ]
    assert events[-1].message == f"{result.checked} of {result.checked} claims backed as written"
    assert events[-1].data["supported"] == result.checked


async def test_checks_in_parallel_batches_and_reports_progress() -> None:
    llm = FakeLLM({ClaimCheck: checker()})
    events: list[ProgressEvent] = []
    draft = draft_with(*(CitedPoint(text=f"Point {i}", source_ids=[1]) for i in range(10)))

    result = await run(context(llm, events, fact_check_batch_size=4), draft)

    total = result.checked
    assert llm.count(ClaimCheck) == -(-total // 4)
    # Each call sees only its own claims, and the passages they cite.
    assert all(len(claim_ids(user)) <= 4 for schema, user in llm.calls if schema is ClaimCheck)
    progress = [e for e in events if e.status == "progress" and e.message.startswith("Checked ")]
    assert progress[-1].message == f"Checked {total} of {total} claims"


async def test_an_unsupported_claim_is_corrected_and_rechecked() -> None:
    llm = FakeLLM(
        {
            ClaimCheck: checker(unsupported={"NVIDIA holds 95% of the market"}),
            Revision: [
                Revision(fixes=[ClaimFix(claim=1, action="rewrite", text="NVIDIA holds about 80%", source_ids=[1])])
            ],
        }
    )
    draft = draft_with(CitedPoint(text="NVIDIA holds 95% of the market", source_ids=[2]))
    llm_ctx = context(llm)

    result = await run(llm_ctx, draft)

    assert draft.key_findings[0].text == "NVIDIA holds about 80%"
    assert draft.key_findings[0].source_ids == [1]
    assert (result.corrected, result.removed) == (1, 0)
    assert result.supported == result.checked - 1
    # The writer saw the flagged claim with the checker's note, and the context passages.
    (_, revise_prompt) = next(c for c in llm.calls if c[0] is Revision)
    assert "NVIDIA holds 95% of the market" in revise_prompt and "Fact-checker: No." in revise_prompt
    assert "[S1] ..." in revise_prompt
    # The correction was checked again, on its own.
    last_check = [user for schema, user in llm.calls if schema is ClaimCheck][-1]
    assert [text for _, text in claim_ids(last_check)] == ["NVIDIA holds about 80%"]
    # It's on the run's flags as first written, with the checker's note and what became of it.
    ctx_flags = [(f.claim, f.note, f.outcome) for f in llm_ctx.flags]
    assert ctx_flags == [("NVIDIA holds 95% of the market", "No.", "corrected")]


async def test_claims_the_writer_removes_or_cant_fix_are_removed() -> None:
    bad = {"Wrong one", "Wrong two", "Wrong three", "Wrong four"}
    llm = FakeLLM(
        {
            ClaimCheck: checker(unsupported=bad | {"Still wrong"}),
            Revision: [
                Revision(
                    fixes=[
                        ClaimFix(claim=1, action="remove"),
                        ClaimFix(claim=2, action="rewrite", text="Still wrong", source_ids=[1]),  # fails the recheck
                        ClaimFix(claim=3, action="rewrite", text="Cites nothing real", source_ids=[999]),
                        # claim 4: no fix at all
                    ]
                )
            ],
        }
    )
    keep = CitedPoint(text="Right", source_ids=[1])
    draft = draft_with(*(CitedPoint(text=t, source_ids=[1]) for t in sorted(bad)), keep)
    # sorted: Wrong four, Wrong one, Wrong three, Wrong two -> claims 1..4
    ctx = context(llm)

    result = await run(ctx, draft)

    assert [p.text for p in draft.key_findings] == ["Right"]
    assert (result.corrected, result.removed) == (0, 4)
    assert result.supported == result.checked - 4
    assert sorted(f.claim for f in ctx.flags) == sorted(bad)
    assert {f.outcome for f in ctx.flags} == {"removed"}


async def test_a_failed_check_keeps_the_claims_unchecked() -> None:
    def broken(_: str) -> ClaimCheck:
        raise ServiceFailure("OpenAI", "unavailable", "down")

    llm = FakeLLM({ClaimCheck: broken})
    events: list[ProgressEvent] = []
    draft = draft_with(CitedPoint(text="NVIDIA leads", source_ids=[1]))
    before = draft.model_dump()

    result = await run(context(llm, events), draft)

    assert draft.model_dump() == before
    assert result.checked == 0 and result.unchecked > 0
    assert events[-1].message == "The fact-check couldn't run"


async def test_a_failed_revision_removes_the_flagged_claims() -> None:
    def broken(_: str) -> Revision:
        raise ServiceFailure("OpenAI", "unavailable", "down")

    llm = FakeLLM({ClaimCheck: checker(unsupported={"Wrong"}), Revision: broken})
    draft = draft_with(CitedPoint(text="Wrong", source_ids=[1]), CitedPoint(text="Right", source_ids=[1]))

    result = await run(context(llm), draft)

    assert [p.text for p in draft.key_findings] == ["Right"]
    assert result.removed == 1


async def test_full_run_fact_checks_and_records_it() -> None:
    llm = FakeLLM(
        {
            ResearchPlan: [valid_plan()],
            GapReview: [sufficient()],
            ReportDraft: [sample_draft([3, 1])],
            ClaimCheck: checker(unsupported={"Strong"}),  # each company's strength
            Revision: lambda user: Revision(fixes=[ClaimFix(claim=i, action="remove") for i, _ in claim_ids(user)]),
        }
    )
    events: list[ProgressEvent] = []

    report = await run_analysis("nvidia", make_settings(fact_check=True), fake_services(llm), on_event=events.append)

    steps = [(e.step, e.status) for e in events if e.status != "progress"]
    assert steps[-4:] == [("draft", "started"), ("draft", "completed"), ("verify", "started"), ("verify", "completed")]
    # The two cited "Strong" points are gone (not backed); Intel's cited nothing, so it was never
    # checked, and it isn't in the report either: every claim in a report cites a source.
    assert {c.name: len(c.strengths) for c in report.companies} == {"NVIDIA": 0, "AMD": 0, "Intel": 0}
    v = report.stats.verification
    assert v is not None and v.removed == 2 and v.checked == v.supported + 2
    # Sources only the removed claims cited aren't listed; the rest are renumbered 1..n.
    assert [s.id for s in report.sources] == list(range(1, len(report.sources) + 1))


async def test_off_means_no_fact_check() -> None:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    events: list[ProgressEvent] = []

    report = await run_analysis("nvidia", make_settings(fact_check=False), fake_services(llm), on_event=events.append)

    assert report.stats.verification is None
    assert not any(e.step == "verify" for e in events)
    assert llm.count(ClaimCheck) == 0


def test_the_reader_sentence() -> None:
    from app.schemas import Verification

    def say(**v: int) -> str | None:
        return Verification(**{"checked": 40, "supported": 40, "corrected": 0, "removed": 0, **v}).sentence()

    assert say() == "Fact-checked: 40 of 40 cited claims were backed by their sources as written."
    assert say(supported=37, corrected=2, removed=1) == (
        "Fact-checked: 37 of 40 cited claims were backed by their sources as written; 2 were corrected and 1 removed."
    )
    assert say(supported=39, corrected=1) == (
        "Fact-checked: 39 of 40 cited claims were backed by their sources as written; 1 was corrected."
    )
    assert say(supported=38, removed=2) == (
        "Fact-checked: 38 of 40 cited claims were backed by their sources as written; 2 were removed."
    )
    assert say(checked=0, supported=0) is None


def test_the_pdf_says_what_the_fact_check_found() -> None:
    from app.report_pdf import report_html
    from app.schemas import Verification
    from tests.fakes import sample_report

    report = sample_report()
    assert "Fact-checked" not in report_html(report)
    report.stats.verification = Verification(checked=40, supported=37, corrected=2, removed=1)
    assert "Fact-checked: 37 of 40 cited claims" in report_html(report)


async def test_the_checker_can_think_harder_on_a_reasoning_model_only() -> None:
    for model_effort, expected in (("low", "medium"), (None, None)):
        llm = FakeLLM({ClaimCheck: checker()})
        draft = draft_with(CitedPoint(text="NVIDIA leads", source_ids=[1]))
        await run(context(llm, llm_reasoning_effort=model_effort, fact_check_reasoning_effort="medium"), draft)
        assert {effort for schema, effort in llm.efforts if schema is ClaimCheck} == {expected}


def test_the_checker_sees_the_writers_passages_first_and_enough_of_each_source() -> None:
    """At 2,000 characters a third of sources were cut short: a claim written from the end of a
    long passage was judged against text that didn't contain it."""
    early = Chunk(source_id=1, query="q", text="Early text. " * 300)  # about 3,600 characters
    used = Chunk(source_id=1, query="q", text="Revenue grew 40% in 2026.")
    other = Chunk(source_id=2, query="q", text="Not cited here.")
    text = _passages({1}, [early, used, other], SOURCES, first=[used])
    assert text.index("Revenue grew 40%") < text.index("Early text.")  # the writer's passage first
    assert text.count("Revenue grew 40%") == 1  # once, though it's in both lists
    assert "Not cited here" not in text
    assert (
        len(_passages({1}, [early, early.model_copy(update={"text": "More. " * 2000})], SOURCES)) <= PASSAGE_CHARS + 100
    )
    # Without the writer's passages it reads as before: the source's passages in order.
    assert _passages({1}, [early, used], SOURCES).index("Early text.") < _passages({1}, [early, used], SOURCES).index(
        "Revenue grew"
    )


def test_products_are_claims_checked_like_the_rest_and_never_rewritten() -> None:
    from app.pipeline.graph import _drop_uncited
    from app.schemas import ProductLine

    draft = sample_draft([1, 2])
    draft.products = [
        ProductLine(
            name="Data Center", description="Accelerators for data centres.", sales="$115.2B in FY2025", source_ids=[1]
        ),
        ProductLine(
            name="Gaming", description="Graphics cards.", sales="Not disclosed", source_ids=[]
        ),  # cites nothing
    ]
    _drop_uncited(draft)
    assert [p.name for p in draft.products] == ["Data Center"]
    claims = collect_claims(draft, {1, 2})
    (product,) = [c for c in claims if c.where == "Product"]
    assert product.text == "Data Center: Accelerators for data centres. Sales: $115.2B in FY2025"
    # a row of figures can't be rewritten into a sentence: unsupported, it goes
    assert (
        product.rewrite(ClaimFix(claim=product.id, action="rewrite", text="Something else.", source_ids=[1]), {1})
        is False
    )


# ---------------------------------------------------------------------------- the stricter checks
def test_the_reader_sentence_says_what_else_was_checked() -> None:
    from app.schemas import Verification

    v = Verification(
        checked=40, supported=38, corrected=1, removed=1, unchecked=2, double_checked=39,
        prose_checked=8, prose_rewritten=2, prose_unchecked=1,
    )  # fmt: skip
    assert v.sentence() == (
        "Fact-checked: 38 of 40 cited claims were backed by their sources as written; 1 was corrected and 1 removed."
        " Those it passed were checked again by a second, stronger model."
        " 2 claims couldn't be checked and were kept unverified."
        " The headline, summary and other uncited text were checked against the claims; 2 parts rewritten."
        " 1 uncited part couldn't be checked."
    )


async def test_a_second_model_checks_again_what_the_first_passed() -> None:
    from app.pipeline.services import Services

    first = FakeLLM({ClaimCheck: checker(), Revision: [Revision(fixes=[])]})
    second = FakeLLM({ClaimCheck: checker(unsupported={"Point 1"})})
    base = fake_services(first)
    services = Services(llm=first, search=base.search, embeddings=base.embeddings, roles={"second_check": second})
    ctx = RunContext(make_settings(fact_check=True, second_check_model="stronger"), services, None)
    draft = draft_with(*(CitedPoint(text=f"Point {i}", source_ids=[1]) for i in range(3)))

    result = await run(ctx, draft)

    assert second.count(ClaimCheck) == 1 and second.count(ProseCheck) == 1  # the claims again, and the prose
    assert result.double_checked == result.checked  # every claim the first passed
    assert result.supported == result.checked - 1 and result.removed == 1  # the second model's "no" stands
    assert [p.text for p in draft.key_findings] == ["Point 0", "Point 2"]


async def test_without_a_second_model_there_is_one_check() -> None:
    llm = FakeLLM({ClaimCheck: checker()})
    result = await run(context(llm, second_check_model="stronger"), draft_with(CitedPoint(text="A", source_ids=[1])))
    assert llm.count(ClaimCheck) == 1 and result.double_checked == 0  # no model of its own: not run


async def test_a_failed_check_is_tried_again() -> None:
    calls = 0
    ok = checker()

    def flaky(user: str) -> ClaimCheck:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("timeout")
        return ok(user)

    llm = FakeLLM({ClaimCheck: flaky})
    result = await run(context(llm), draft_with(CitedPoint(text="A", source_ids=[1])))
    assert calls == 2 and result.checked > 0 and result.unchecked == 0  # the second try checked them all


async def test_the_uncited_text_is_checked_against_the_claims_and_rewritten() -> None:
    def prose(user: str) -> ProseCheck:
        assert "Checked claims:\n- Key finding: NVIDIA holds about 80%" in user
        parts = re.findall(r"^\[P(\d+)\] ([^\n]+)", user, flags=re.M)
        headline = next(int(n) for n, label in parts if label.startswith("Headline"))
        fixed = ProseVerdict(part=headline, supported=False, unsupported=["90% share"], text="NVIDIA leads on share.")
        return ProseCheck(
            verdicts=[fixed if int(n) == headline else ProseVerdict(part=int(n), supported=True) for n, _ in parts]
        )

    llm = FakeLLM({ClaimCheck: checker(), ProseCheck: prose})
    draft = draft_with(CitedPoint(text="NVIDIA holds about 80% of the data-center GPU market.", source_ids=[1]))
    draft.headline = "NVIDIA has a 90% share."
    ctx = context(llm)
    result = await run(ctx, draft)

    assert draft.headline == "NVIDIA leads on share."
    assert result.prose_rewritten == 1 and result.prose_checked >= 4 and result.prose_unchecked == 0
    assert any(f.problem == "prose" and f.claim == "NVIDIA has a 90% share." for f in ctx.flags)


async def test_a_failed_prose_check_leaves_it_as_written_and_says_so() -> None:
    def broken(user: str) -> ProseCheck:
        raise RuntimeError("down")

    llm = FakeLLM({ClaimCheck: checker(), ProseCheck: broken})
    draft = draft_with(CitedPoint(text="A", source_ids=[1]))
    before = draft.headline
    result = await run(context(llm), draft)
    assert draft.headline == before and result.prose_checked == 0 and result.prose_unchecked >= 4


def test_a_companys_own_pages_are_labelled_for_the_checker() -> None:
    owners = {1: "NVIDIA"}
    text = _passages({1, 2}, CHUNKS, SOURCES, owners=owners)
    assert "[S1] Annual report (a.example; NVIDIA's own website)" in text
    assert "[S2] Analyst note (b.example)\n" in text


def test_owner_of_matches_the_site_and_its_subdomains() -> None:
    from app.pipeline.graph import owner_of

    sites = {"NVIDIA": "nvidia.com", "AMD": "amd.com"}
    assert owner_of("www.nvidia.com", sites) == "NVIDIA"
    assert owner_of("investor.nvidia.com", sites) == "NVIDIA"
    assert owner_of("notnvidia.com", sites) is None
    assert owner_of("reuters.com", sites) is None
