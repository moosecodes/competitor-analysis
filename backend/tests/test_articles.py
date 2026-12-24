"""Articles written from a report (app/articles.py), and the front page's lead (app/briefing.py)."""

import io
from typing import Any

from fastapi import FastAPI
from PIL import Image

from app.articles import (
    RECENT,
    ArticleDraft,
    drop_unsupported,
    material,
    to_jpeg,
    unsupported,
    write_article,
)
from app.briefing import CHECKED, PRIVATE, SHARED
from app.store import Store
from tests.fakes import FakeLLM, fake_services, sample_report
from tests.test_access import app, as_admin, as_jane, as_sam, client, store  # noqa: F401 (fixtures)

JANE = "google:1001"


def draft(paragraphs: list[str], headline: str = "NVIDIA keeps its lead as rivals close in") -> ArticleDraft:
    return ArticleDraft(
        headline=headline,
        dek="The analysis scores it 7 out of 10 where it matters most.",
        paragraphs=paragraphs,
        image_scene="A server hall lit in blue, rows of racks fading into the distance",
        image_alt="Rows of server racks in a dim data centre",
    )


GOOD = draft(["NVIDIA scores 7 out of 10 on technology, according to the analysis.", "Its rivals are catching up."])


def picture() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (1536, 1024), (40, 80, 120)).save(out, "PNG")
    return to_jpeg(out.getvalue())


async def no_picture(scene: str) -> bytes | None:
    return None


def ctx_for(app: FastAPI, llm: FakeLLM, maker: Any = None) -> dict[str, Any]:  # noqa: F811
    async def make(scene: str) -> bytes | None:
        return picture()

    return {
        "store": app.state.store,
        "services": fake_services(llm),
        "settings": app.state.settings,
        "image_maker": maker or make,
    }


def test_every_number_must_be_in_the_report() -> None:
    source = material(sample_report("NVIDIA"))
    assert unsupported(GOOD, source) == []
    bad = draft(["Revenue grew 97.3% last year.", "NVIDIA scores 7 out of 10. It sold 1,200 chips."])
    assert unsupported(bad, source) == ["1200", "97.3"]
    kept, dropped = drop_unsupported(bad, source, "Fallback headline")
    assert kept.paragraphs == ["NVIDIA scores 7 out of 10."] and dropped == 2
    # a headline with one gives way to the report's own
    kept, _ = drop_unsupported(draft(GOOD.paragraphs, headline="NVIDIA sells 4,000 chips"), source, "The report's")
    assert kept.headline == "The report's"


async def test_writing_one_fixes_its_figures_and_keeps_it_with_a_picture(app: FastAPI) -> None:  # noqa: F811
    cache: Store = app.state.store
    report = sample_report("NVIDIA")
    await cache.save_report(report)
    await cache.redis.set(SHARED, "{}")
    bad = draft(["Revenue grew 97.3% last year, the analysis says.", "Its rivals are catching up."])
    llm = FakeLLM({ArticleDraft: [bad, GOOD]})
    assert await write_article(ctx_for(app, llm), "nvidia") is True
    assert llm.count(ArticleDraft) == 2  # one chance to fix 97.3
    assert "97.3" in llm.calls[1][1] and "Strength:" in llm.calls[0][1] and "Risk" not in llm.calls[0][1]
    assert await cache.redis.zscore(RECENT, "nvidia") is not None
    assert await cache.redis.get(SHARED) is None  # the front page leads with it now
    assert await write_article(ctx_for(app, llm), "nvidia") is True  # written already: nothing new
    assert llm.count(ArticleDraft) == 2


async def test_an_article_for_a_refreshed_report_is_written_for_the_current_version(app: FastAPI) -> None:  # noqa: F811
    from datetime import UTC, datetime

    from app.articles import _key, version_of

    cache: Store = app.state.store
    old = sample_report("NVIDIA", generated_at=datetime(2026, 12, 1, tzinfo=UTC))
    new = sample_report("NVIDIA", generated_at=datetime(2026, 12, 2, tzinfo=UTC))
    await cache.redis.set(f"{_key('nvidia', version_of(old))}:job", "writing")  # the reader waited on the old
    await cache.save_report(new)  # refreshed before the job ran
    llm = FakeLLM({ArticleDraft: [GOOD]})
    assert await write_article(ctx_for(app, llm), "nvidia", version_of(old)) is True
    assert not await cache.redis.exists(f"{_key('nvidia', version_of(old))}:job")  # no stale "writing" left
    assert await cache.redis.exists(_key("nvidia", version_of(new)))  # written for the version shown now


async def test_read_article_starts_it_once_then_everyone_gets_it(app: FastAPI) -> None:  # noqa: F811
    cache: Store = app.state.store
    await cache.save_report(sample_report("NVIDIA"))
    await app.state.access.grant(JANE, "nvidia")
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/reports/nvidia/article")).json() == {
            "status": "none",
            "article": None,
            "message": None,
            "charged": 0,
        }
        started = await jane.post("/api/reports/nvidia/article")
        assert started.status_code == 202 and started.json()["status"] == "writing"
        assert (await jane.post("/api/reports/nvidia/article")).status_code == 202  # already on it
        assert app.state.queue.articles == ["nvidia"]

        await write_article(ctx_for(app, FakeLLM({ArticleDraft: [GOOD]})), "nvidia")
        ready = (await jane.post("/api/reports/nvidia/article")).json()
        assert ready["status"] == "ready" and ready["article"]["headline"] == GOOD.headline
        assert ready["article"]["image"] is True and ready["article"]["dropped"] == 0
        image = await jane.get("/api/reports/nvidia/article/image")
        assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
        assert (await jane.post("/api/reports/nvidia/article")).status_code == 200  # ready: no new job
    assert app.state.queue.articles == ["nvidia"]

    await cache.redis.sadd(PRIVATE, "nvidia")  # only a Team customer asked for it: not on the front page
    await cache.redis.sadd(CHECKED, "nvidia")
    await cache.redis.delete(SHARED)
    async with client(app, "198.51.100.4") as sam:  # not his report, and not on the front page
        await as_sam(app, sam)
        assert (await sam.get("/api/reports/nvidia/article")).status_code == 404
        assert (await sam.get("/api/reports/nvidia/article/image")).status_code == 404
        await cache.redis.srem(PRIVATE, "nvidia")  # now it is: its article is for everyone signed in
        await cache.redis.delete(SHARED)
        assert (await sam.post("/api/reports/nvidia/article")).json()["status"] == "ready"

    # a regenerated report gets a new article
    from datetime import UTC, datetime, timedelta

    await cache.save_report(sample_report("NVIDIA", generated_at=datetime.now(UTC) + timedelta(minutes=5)))
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/reports/nvidia/article")).json()["status"] == "none"


async def test_a_samples_article_is_public_and_a_failure_can_be_retried(app: FastAPI) -> None:  # noqa: F811
    cache: Store = app.state.store
    await cache.save_report(sample_report("NVIDIA"), featured=True)
    async with client(app) as visitor:  # not signed in
        assert (await visitor.post("/api/reports/nvidia/article")).status_code == 202
    llm = FakeLLM({ArticleDraft: lambda user: (_ for _ in ()).throw(RuntimeError("the model is down"))})
    assert await write_article(ctx_for(app, llm, no_picture), "nvidia") is False
    async with client(app) as visitor:
        failed = (await visitor.get("/api/reports/nvidia/article")).json()
        assert failed["status"] == "failed" and "Try again" in failed["message"]
        assert (await visitor.post("/api/reports/nvidia/article")).status_code == 202  # Try again
    assert app.state.queue.articles == ["nvidia", "nvidia"]
    await write_article(ctx_for(app, FakeLLM({ArticleDraft: [GOOD]}), no_picture), "nvidia")
    async with client(app) as visitor:
        ready = (await visitor.get("/api/reports/nvidia/article")).json()
        assert ready["status"] == "ready" and ready["article"]["image"] is False  # no picture: it goes without
        assert (await visitor.get("/api/reports/nvidia/article/image")).status_code == 404
        assert (await visitor.post("/api/reports/other/article")).status_code == 404  # not a sample: no


async def test_the_newest_article_leads_the_front_page(app: FastAPI) -> None:  # noqa: F811
    cache: Store = app.state.store
    await cache.save_report(sample_report("NVIDIA"))
    await cache.redis.sadd(CHECKED, "nvidia")
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/briefing")).json()["article"] is None
        await write_article(ctx_for(app, FakeLLM({ArticleDraft: [GOOD]})), "nvidia")
        got = (await jane.get("/api/briefing")).json()
    assert got["article"]["slug"] == "nvidia" and got["article"]["headline"] == GOOD.headline
    assert got["article"]["image"] is True and got["lead"] is None


async def test_each_accounts_first_read_costs_ten_credits(app: FastAPI) -> None:  # noqa: F811
    from app.billing import TOTAL, BillingStore

    cache: Store = app.state.store
    await cache.save_report(sample_report("NVIDIA"))
    await app.state.access.grant(JANE, "nvidia")
    await write_article(ctx_for(app, FakeLLM({ArticleDraft: [GOOD]})), "nvidia")
    billing = BillingStore(app.state.access)
    async with client(app) as jane:
        await as_jane(app, jane)
        preview = (await jane.get("/api/reports/nvidia/article")).json()
        assert preview["status"] == "locked" and preview["article"] is None and await billing.used(JANE, TOTAL) == 0
        first = (await jane.post("/api/reports/nvidia/article")).json()
        assert first["status"] == "ready" and first["charged"] == 10
        assert await billing.used(JANE, TOTAL) == 10  # Starter: from her 200 free credits
        again = (await jane.get("/api/reports/nvidia/article")).json()
        assert again["charged"] == 0 and (await jane.post("/api/reports/nvidia/article")).json()["charged"] == 0
        assert await billing.used(JANE, TOTAL) == 10  # reading it again is free
        assert (await jane.get("/api/reports/nvidia/article/image")).status_code == 200  # the picture is free

    await app.state.access.redis.set(f"compete:access:usage:{JANE}:{TOTAL}", 195)  # 5 left: not enough
    await app.state.access.redis.delete(f"compete:access:account:{JANE}:articles")
    async with client(app) as jane:
        await as_jane(app, jane)
        refused = await jane.post("/api/reports/nvidia/article")
        assert refused.status_code == 402 and "needs 10 credits" in refused.json()["detail"]
    assert await billing.used(JANE, TOTAL) == 195  # a refused charge isn't counted

    async with client(app, "192.0.2.1") as admin:  # the admin reads for nothing
        await as_admin(app, admin)
        assert (await admin.get("/api/reports/nvidia/article")).json()["charged"] == 0


async def test_a_samples_article_is_free_to_read(app: FastAPI) -> None:  # noqa: F811
    from app.billing import TOTAL, BillingStore

    cache: Store = app.state.store
    await cache.save_report(sample_report("NVIDIA"), featured=True)
    await write_article(ctx_for(app, FakeLLM({ArticleDraft: [GOOD]})), "nvidia")
    async with client(app) as jane:
        await as_jane(app, jane)
        assert (await jane.get("/api/reports/nvidia/article")).json()["charged"] == 0
    assert await BillingStore(app.state.access).used(JANE, TOTAL) == 0


async def test_an_article_is_written_by_its_own_model_when_there_is_one(app: FastAPI) -> None:  # noqa: F811
    cache: Store = app.state.store
    await cache.save_report(sample_report("NVIDIA"))
    reports_model = FakeLLM({})  # the report writer: never asked
    article_model = FakeLLM({ArticleDraft: [GOOD]})
    article_model.model_name = "gpt-6.2-sol"
    ctx = ctx_for(app, reports_model) | {"article_llm": article_model}
    assert await write_article(ctx, "nvidia") is True
    assert article_model.count(ArticleDraft) == 1 and reports_model.calls == []
    async with client(app) as jane:
        await app.state.access.grant(JANE, "nvidia")
        await as_jane(app, jane)
        assert (await jane.post("/api/reports/nvidia/article")).json()["article"]["model"] == "gpt-6.2-sol"
