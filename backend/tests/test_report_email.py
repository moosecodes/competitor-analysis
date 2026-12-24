"""Reports as PDFs (app/report_pdf.py), and emailing them (app/report_email.py, app/worker.py)."""

import base64
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import fakeredis
import httpx
import pytest

from app.access import KEY, AccessStore, EmailAccount
from app.mailer import Attachment, MailError, ResendMailer
from app.pipeline.state import GapReview, ResearchPlan
from app.report_email import email_report, report_message, wants_email
from app.report_pdf import FONTS, _font_file, _fonts_only_fetcher, render_pdf, report_html, safe_url
from app.schemas import CitedPoint, ReportDraft, Source, Swot
from app.store import Store
from app.worker import generate_report
from tests.fakes import FakeLLM, fake_services, make_settings, sample_draft, sample_report, sufficient, valid_plan
from tests.test_access import ADMIN_EMAIL, as_admin, as_jane, as_sam, client

EMAIL_SETTINGS = {
    "resend_api_key": "re_test_placeholder",
    "email_from": "Compete <reports@compete.example>",
    "public_url": "https://compete.example",
}


class FakeMailer:
    def __init__(self, fail_for: set[str] | None = None) -> None:
        self.sent: list[dict[str, Any]] = []
        self.fail_for = fail_for or set()

    async def send(self, to: str, subject: str, text: str, html: str, attachments: Sequence[Attachment] = ()) -> None:
        if to in self.fail_for:
            raise MailError("Resend answered 422")
        self.sent.append({"to": to, "subject": subject, "text": text, "html": html, "attachments": list(attachments)})


class FakeQueue:
    def __init__(self) -> None:
        self.jobs: list[tuple[Any, ...]] = []

    async def enqueue_job(self, name: str, *args: Any, **_options: Any) -> None:
        self.jobs.append((name, *args))


@pytest.fixture
def store() -> Store:
    return Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings(**EMAIL_SETTINGS))


async def add_people(store: Store) -> None:
    """A Google account (google:1001), a confirmed email account (email:e1) and an unconfirmed one (email:e2)."""
    access = AccessStore(store.redis, store.settings)
    await access.save_person("1001", "jane@acme.example", "Jane Doe")
    now = datetime.now(UTC)
    for account_id, email, verified in (("e1", "sam@acme.example", True), ("e2", "pat@acme.example", False)):
        account = EmailAccount(
            id=account_id,
            email=email,
            name=email.split("@")[0].title(),
            password_hash="x",
            verified=verified,
            first_seen=now,
            last_seen=now,
        )
        await store.redis.hset(f"{KEY}email_people", account_id, account.model_dump_json())  # type: ignore[misc]


def ctx_for(store: Store, mailer: FakeMailer | None) -> dict[str, Any]:
    return {"store": store, "settings": store.settings, "mailer": mailer}


# ------------------------------------------------------------------ the PDF


def test_render_makes_a_pdf_in_the_sites_fonts(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.report_pdf as report_pdf

    loaded: list[str] = []
    real = report_pdf._font_file

    def spy(url: str) -> Any:
        found = real(url)
        if found:
            loaded.append(found.name)
        return found

    monkeypatch.setattr(report_pdf, "_font_file", spy)
    pdf = render_pdf(sample_report("NVIDIA"), "https://compete.example/r/nvidia")
    assert pdf.startswith(b"%PDF-")
    assert set(loaded) == {"Inter-400.ttf", "Inter-600.ttf", "Inter-700.ttf", "SourceSerif4-600.ttf"}


def test_report_text_cant_become_markup_or_load_anything() -> None:
    report = sample_report("Evil <script>alert(1)</script> Inc")
    report.headline = '<img src="http://169.254.169.254/latest/meta-data"> & more'
    report.executive_summary = '<link rel="stylesheet" href="file:///etc/passwd">'
    report.sources = [
        Source(id=1, title="<b>Bold</b>", url="javascript:alert(1)", domain="evil.example"),
        Source(id=2, title="Fine", url="https://example.com/a?b=1&c=2", domain="example.com"),
    ]
    html = report_html(report, "https://compete.example/r/evil")
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<img" not in html and "&lt;img" in html
    assert '<link rel="stylesheet" href="file:' not in html
    assert 'href="javascript:' not in html  # not a link
    assert 'href="https://example.com/a?b=1&amp;c=2"' in html
    assert render_pdf(report).startswith(b"%PDF-")  # and it still renders


def test_the_pdf_explains_every_score_in_text() -> None:
    report = sample_report("Acme")
    report.companies[0].scores[0].rationale = "Leads on <b>chips</b> & software."
    html = report_html(report, None)
    assert "Why These Scores" in html
    assert "Leads on &lt;b&gt;chips&lt;/b&gt; &amp; software." in html
    for company in report.companies:
        for score in company.scores:
            if score is not report.companies[0].scores[0]:
                assert score.rationale.replace("&", "&amp;") in html


def _page_texts(html: str) -> list[str]:
    """The text on each page of the rendered PDF (WeasyPrint's own layout)."""
    from weasyprint import HTML

    def text(box: Any) -> str:
        own = getattr(box, "text", "") or ""
        return own + " ".join(text(child) for child in getattr(box, "children", []) or [])

    return [text(page._page_box) for page in HTML(string=html, url_fetcher=_fonts_only_fetcher()).render().pages]


def test_the_swot_never_leaves_its_heading_alone_on_a_page() -> None:
    """The SWOT once sat in a flex grid, which WeasyPrint moves to the next page whole when it
    doesn't fit, leaving "SWOT: ..." alone on a blank page. Wherever it falls on the page now,
    it starts under its heading, full width, and splits between its boxes."""
    point = CitedPoint(
        text="The 11-year, $76 billion media-rights package provides long-term commitments and expands "
        "distribution across broadcast and streaming.",
        source_ids=[1],
    )
    for pad in range(0, 60, 12):
        report = sample_report("NBA")
        report.swot = Swot(
            strengths=[point] * 2, weaknesses=[point] * 3, opportunities=[point] * 3, threats=[point] * 3
        )
        report.sector_overview = " ".join(
            ["Professional sports leagues compete for media rights and fan attention."] * pad
        )
        pages = _page_texts(report_html(report, None))
        page = next(t for t in pages if "SWOT:" in t)
        assert "media-rights package" in page, f"heading alone on a page (padding {pad})"


@pytest.mark.parametrize(
    ("url", "allowed"),
    [
        ((FONTS / "Inter-400.ttf").as_uri(), True),
        ("https://example.com/font.ttf", False),
        ("file:///etc/passwd", False),
        ((FONTS / "OFL-Inter.txt").as_uri(), False),
        (FONTS.as_uri() + "/../../report_pdf.py", False),
        ("data:font/ttf;base64,AAAA", False),
        ("file://evil.example/share/x.ttf", False),
    ],
)
def test_the_renderer_may_load_only_the_bundled_fonts(url: str, allowed: bool) -> None:
    assert (_font_file(url) is not None) is allowed


@pytest.mark.parametrize(
    ("url", "kept"),
    [
        ("https://a.example/x", True),
        ("http://a.example", True),
        ("javascript:alert(1)", False),
        ("/r/x", False),
        ("ftp://a.example", False),
    ],
)
def test_only_web_links_are_kept(url: str, kept: bool) -> None:
    assert (safe_url(url) is not None) is kept


def test_the_image_selftest_passes(capsys: pytest.CaptureFixture[str]) -> None:
    from app.report_pdf import selftest

    selftest()
    assert "selftest passed" in capsys.readouterr().out


# ------------------------------------------------------------------ who gets it


@pytest.mark.parametrize(
    ("account", "expected"),
    [("google:1001", True), ("email:e1", True), ("guest", False), ("admin", False), (None, False), ("", False)],
)
def test_only_signed_in_accounts_want_email(account: str | None, expected: bool) -> None:
    assert wants_email(account) is expected


async def test_addresses_of_accounts(store: Store) -> None:
    await add_people(store)
    access = AccessStore(store.redis, store.settings)
    assert await access.address_of("google:1001") == ("jane@acme.example", "Jane Doe")
    assert await access.address_of("email:e1") == ("sam@acme.example", "Sam")
    assert await access.address_of("email:e2") is None  # never confirmed
    for account in ("guest", "admin", "google:nobody", "email:nobody", "google:", "nonsense"):
        assert await access.address_of(account) is None


# ------------------------------------------------------------------ the email job


async def test_emails_the_pdf_to_each_signed_in_account_once(store: Store) -> None:
    await add_people(store)
    await store.save_report(sample_report("NVIDIA"))
    mailer = FakeMailer()
    sent = await email_report(
        ctx_for(store, mailer), "nvidia", ["google:1001", "email:e1", "email:e2", "guest", "admin", "google:1001"]
    )
    assert sent == 2
    assert sorted(m["to"] for m in mailer.sent) == ["jane@acme.example", "sam@acme.example"]
    jane = next(m for m in mailer.sent if m["to"] == "jane@acme.example")
    assert jane["subject"] == "Your Compete report: NVIDIA"
    assert jane["text"].startswith("Hi Jane Doe,")
    assert (
        "https://compete.example/r/nvidia" in jane["text"] and 'href="https://compete.example/r/nvidia"' in jane["html"]
    )
    (attachment,) = jane["attachments"]
    assert attachment.filename == "nvidia-competitor-analysis.pdf"
    assert attachment.content.startswith(b"%PDF-")
    assert mailer.sent[0]["attachments"][0] is mailer.sent[1]["attachments"][0]  # rendered once


async def test_one_failed_address_doesnt_stop_the_others(store: Store) -> None:
    await add_people(store)
    await store.save_report(sample_report("NVIDIA"))
    mailer = FakeMailer(fail_for={"jane@acme.example"})
    assert await email_report(ctx_for(store, mailer), "nvidia", ["google:1001", "email:e1"]) == 1
    assert [m["to"] for m in mailer.sent] == ["sam@acme.example"]


async def test_nothing_is_sent_without_email_set_up_or_wanted(store: Store) -> None:
    await add_people(store)
    await store.save_report(sample_report("NVIDIA"))
    assert await email_report(ctx_for(store, None), "nvidia", ["google:1001"]) == 0
    off = Store(store.redis, make_settings(**EMAIL_SETTINGS, email_reports=False))
    mailer = FakeMailer()
    assert await email_report(ctx_for(off, mailer), "nvidia", ["google:1001"]) == 0
    assert await email_report(ctx_for(store, mailer), "nvidia", ["guest", "admin"]) == 0
    assert await email_report(ctx_for(store, mailer), "gone", ["google:1001"]) == 0  # the report expired
    assert mailer.sent == []


async def test_follows_a_report_that_was_renamed(store: Store) -> None:
    await add_people(store)
    await store.save_report(sample_report("NVIDIA"), input_slug="nvidia-corp")
    mailer = FakeMailer()
    assert await email_report(ctx_for(store, mailer), "nvidia-corp", ["google:1001"]) == 1


def test_message_text_is_escaped_and_one_line_subject() -> None:
    report = sample_report("Acme\r\nBcc: x@evil.example <b>")
    subject, _text, html = report_message(report, "Jane <i>Doe</i>", "https://compete.example/r/acme")
    assert "\n" not in subject and "\r" not in subject
    assert "<b>" not in html and "&lt;b&gt;" in html and "<i>" not in html
    assert report_message(report, "jane@acme.example", None)[1].startswith("Hi,")  # no name: no address as one


# ------------------------------------------------------------------ the worker queues it


def run_ctx(store: Store, queue: FakeQueue | None) -> dict[str, Any]:
    llm = FakeLLM({ResearchPlan: [valid_plan()], GapReview: [sufficient()], ReportDraft: [sample_draft([1])]})
    return {"store": store, "settings": store.settings, "services": fake_services(llm), "queue": queue}


async def test_a_finished_run_queues_the_email_for_signed_in_askers(store: Store) -> None:
    queue = FakeQueue()
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1001")
    await store.add_job_viewer(job_id, "email:e1")  # asked for it while it ran
    await store.add_job_viewer(job_id, "guest")
    assert await generate_report(run_ctx(store, queue), job_id, "Nvidia Corp", "nvidia-corp") == "nvidia"
    assert queue.jobs == [("email_report", "nvidia", ["email:e1", "google:1001"])]


@pytest.mark.parametrize("owner", ["guest", "admin", None])  # jobs from before, and an open app's
async def test_only_accounts_are_emailed(store: Store, owner: str | None) -> None:
    queue = FakeQueue()
    job_id, _ = await store.claim_job("Nvidia Corp", "nvidia-corp", owner=owner)
    await generate_report(run_ctx(store, queue), job_id, "Nvidia Corp", "nvidia-corp")
    assert queue.jobs == []


async def test_no_email_queued_without_email_set_up() -> None:
    plain = Store(fakeredis.FakeAsyncRedis(decode_responses=True), make_settings())
    queue = FakeQueue()
    job_id, _ = await plain.claim_job("Nvidia Corp", "nvidia-corp", owner="google:1001")
    await generate_report(run_ctx(plain, queue), job_id, "Nvidia Corp", "nvidia-corp")
    assert queue.jobs == []


async def test_a_failed_run_emails_nothing(store: Store) -> None:
    queue = FakeQueue()
    plan = ResearchPlan(is_valid_company=False, reason="No.", canonical_name="", sector="", competitors=[], queries=[])
    job_id, _ = await store.claim_job("asdf", "asdf", owner="google:1001")
    ctx = {
        "store": store,
        "settings": store.settings,
        "services": fake_services(FakeLLM({ResearchPlan: [plan]})),
        "queue": queue,
    }
    await generate_report(ctx, job_id, "asdf", "asdf")
    assert queue.jobs == []


# ------------------------------------------------------------------ Resend attachments


async def test_resend_sends_attachments_as_base64() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "x"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        await ResendMailer(make_settings(**EMAIL_SETTINGS), http).send(
            "jane@acme.example", "s", "t", "h", attachments=[Attachment("r.pdf", b"%PDF-1.7 data")]
        )
    body = json.loads(seen[0].content)
    assert body["attachments"] == [{"filename": "r.pdf", "content": base64.b64encode(b"%PDF-1.7 data").decode()}]


# ------------------------------------------------------------------ Save as PDF: the same file


@pytest.fixture
async def locked_app(store: Store) -> Any:
    from app.api import create_app
    from tests.test_api import FakeQueue as ApiQueue

    settings = make_settings(**EMAIL_SETTINGS, admin_emails=ADMIN_EMAIL)  # email accounts: signing in needed
    locked = Store(store.redis, settings)
    application = create_app(settings=settings, store=locked, queue=ApiQueue(), mailer=FakeMailer())
    async with application.router.lifespan_context(application):
        yield application


def count_renders(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    import app.report_files as report_files

    renders: list[str] = []
    real = report_files.render_pdf

    def counting(report: Any, url: str | None = None, cards: Any = None, images: Any = None) -> bytes:
        renders.append(report.slug)
        return real(report, url, cards, images)

    monkeypatch.setattr(report_files, "render_pdf", counting)
    return renders


async def test_save_as_pdf_downloads_the_reports_pdf(
    locked_app: Any, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    renders = count_renders(monkeypatch)
    await store.save_report(sample_report("NVIDIA"), featured=True)
    async with client(locked_app) as anyone:  # not signed in: the public sample
        first = await anyone.get("/api/reports/nvidia/pdf")
        again = await anyone.get("/api/reports/nvidia/pdf")
    assert first.status_code == 200
    assert first.headers["content-type"] == "application/pdf"
    assert first.headers["content-disposition"] == 'attachment; filename="nvidia-competitor-analysis.pdf"'
    assert first.headers["cache-control"] == "private, no-store"
    assert first.content.startswith(b"%PDF-")
    assert again.content == first.content  # the same file, from the cache
    assert renders == ["nvidia"]


async def test_the_email_attaches_the_same_file_save_as_pdf_downloads(
    locked_app: Any, store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    renders = count_renders(monkeypatch)
    await add_people(store)
    await store.save_report(sample_report("NVIDIA"), featured=True)
    mailer = FakeMailer()
    await email_report(ctx_for(store, mailer), "nvidia", ["google:1001"])
    async with client(locked_app) as anyone:
        downloaded = (await anyone.get("/api/reports/nvidia/pdf")).content
    assert mailer.sent[0]["attachments"][0].content == downloaded
    assert renders == ["nvidia"]


async def test_a_regenerated_report_gets_a_new_pdf(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.report_files import report_pdf_bytes

    renders = count_renders(monkeypatch)
    old = sample_report("NVIDIA", generated_at=datetime(2026, 11, 1, tzinfo=UTC))
    await report_pdf_bytes(store, old)
    await report_pdf_bytes(store, sample_report("NVIDIA"))  # regenerated: a new generation time
    assert renders == ["nvidia", "nvidia"]


async def test_private_reports_download_only_for_who_may_open_them(locked_app: Any, store: Store) -> None:
    access = AccessStore(store.redis, store.settings)
    await store.save_report(sample_report("Stripe"))
    await access.add_report("google:1002", "stripe", datetime.now(UTC))  # Sam ran it
    async with client(locked_app) as anyone:
        assert (await anyone.get("/api/reports/stripe/pdf")).status_code == 404  # not signed in
        assert (await anyone.get("/api/reports/nope/pdf")).status_code == 404
    async with client(locked_app) as sam:
        await as_sam(locked_app, sam)
        assert (await sam.get("/api/reports/stripe/pdf")).status_code == 200
    async with client(locked_app, ip="192.0.2.9") as jane:
        await as_jane(locked_app, jane)
        assert (await jane.get("/api/reports/stripe/pdf")).status_code == 404  # someone else's
    async with client(locked_app) as admin:
        await as_admin(locked_app, admin)
        assert (await admin.get("/api/reports/stripe/pdf")).status_code == 200


async def test_old_links_download_the_current_report(locked_app: Any, store: Store) -> None:
    await store.save_report(sample_report("NVIDIA"), input_slug="nvidia-corporation", featured=True)
    async with client(locked_app) as anyone:
        response = await anyone.get("/api/reports/nvidia-corporation/pdf")
    assert response.status_code == 200
    assert 'filename="nvidia-competitor-analysis.pdf"' in response.headers["content-disposition"]


@pytest.mark.parametrize(
    ("method", "path", "open_"),
    [
        ("GET", "/api/reports/nvidia/pdf", True),
        ("GET", "/api/reports/nvidia", True),
        ("POST", "/api/reports/nvidia/pdf", False),
        ("GET", "/api/reports/nvidia/other", False),
        ("GET", "/api/reports/nvidia/pdf/x", False),
    ],
)
def test_only_report_reads_skip_the_code(method: str, path: str, open_: bool) -> None:
    from app.access import PREVIEW_PATH

    assert (method == "GET" and PREVIEW_PATH.match(path) is not None) is open_


def test_the_pdf_shows_structured_data_by_the_numbers() -> None:
    from app.schemas import DataRow, SourceData

    report = sample_report("Acme")
    assert "By the Numbers" not in report_html(report, None)  # no structured data: no section
    target = report.companies[0].name
    report.sources.append(
        Source(
            id=len(report.sources) + 1,
            title="Acme: financials from SEC filings",
            url="https://www.sec.gov/acme",
            domain="sec.gov",
            data=SourceData(
                provider="SEC EDGAR",
                company=target,
                rows=[DataRow(label="Revenue", value="FY2025 <b>$1.00B</b>")],
            ),
        )
    )
    html = report_html(report, None)
    assert "<h2>By the Numbers</h2>" in html and f"<h3>{target}</h3>" in html
    assert "<th>Revenue</th><td>FY2025 &lt;b&gt;$1.00B&lt;/b&gt;</td>" in html  # escaped, as given
    assert f'href="#src-{len(report.sources)}"' in html  # cites its source
    assert "Primary data: SEC EDGAR" in html  # marked in the source list
    assert render_pdf(report).startswith(b"%PDF-")


def test_long_values_in_the_numbers_wrap_on_a_row_of_their_own() -> None:
    from app.report_pdf import figure_row

    assert figure_row("Revenue", "FY2024 $1.12B · FY2025 $1.31B") == (
        "<tr><th>Revenue</th><td>FY2024 $1.12B<br>FY2025 $1.31B</td></tr>"
    )
    long = "Galaxy S26 Ultra New Connectivity Storage 256GB $1,299.99 512GB $1,499.99"
    row = figure_row("Pricing page, 2026-02-25", f"{long} | Trade in <now>")
    assert 'colspan="2"' in row and '<div class="what">Pricing page, 2026-02-25</div>' in row
    assert f'<div class="part">{long}</div>' in row and "Trade in &lt;now&gt;" in row


def test_the_pdf_lists_news_apart_from_the_numbers() -> None:
    from app.schemas import DataRow, SourceData

    report = sample_report("Acme")
    assert "In the News" not in report_html(report, None)
    target = report.companies[0].name
    for n, (day, title) in enumerate([("2026-11-20", "Acme raises prices"), ("2026-11-28", "Acme <opens> a lab")]):
        report.sources.append(
            Source(
                id=len(report.sources) + 1,
                title=title,
                url=f"https://news.example/{n}",
                domain="news.example",
                data=SourceData(provider="News", company=target, rows=[DataRow(label=day, value="news.example")]),
            )
        )
    html = report_html(report, None)
    assert "<h2>In the News</h2>" in html and "By the Numbers" not in html  # headlines aren't figures
    news = html[html.index("<h2>In the News</h2>") :]
    assert news.index("Acme &lt;opens&gt; a lab") < news.index("Acme raises prices")  # newest first, escaped
    assert "2026-11-28 · news.example" in news
    assert render_pdf(report).startswith(b"%PDF-")


async def test_the_email_sends_the_version_the_run_made_even_after_a_refresh(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import app.report_email as report_email
    from app.archive import ReportArchive

    await add_people(store)
    path = tmp_path / "reports.sqlite3"
    settings = store.settings.model_copy(update={"archive_path": str(path)})
    archive = ReportArchive(path)
    first = sample_report("NVIDIA", generated_at=datetime(2026, 12, 1, tzinfo=UTC))
    await archive.add(first)
    version = await archive.version_id(first)
    newer = sample_report("NVIDIA", generated_at=datetime(2026, 12, 2, tzinfo=UTC))
    await archive.add(newer)
    await store.save_report(newer)  # refreshed before the email job ran
    rendered: list[datetime] = []

    async def pdf(_store: Any, report: Any) -> bytes:
        rendered.append(report.generated_at)
        return b"%PDF-1.4"

    monkeypatch.setattr(report_email, "report_pdf_bytes", pdf)
    ctx = {"store": store, "settings": settings, "mailer": FakeMailer(), "archive": archive}
    assert await email_report(ctx, "nvidia", ["google:1001"], version) == 1
    assert rendered == [first.generated_at]  # the run's own version, not the refresh
