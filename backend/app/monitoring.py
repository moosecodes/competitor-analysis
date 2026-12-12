"""Live quality monitoring: after each new report, an independent judge re-checks a sample of
its cited claims against the passages they cite, and the result goes on the admin panel's
Performance screen (app/admin_metrics.py).

Every report is already fact-checked as it's made (app/pipeline/verify.py): what isn't backed
is corrected or removed. This measures what's left, from outside: the same judge the evals use
(evals/run.py `judge`, a separate prompt from the pipeline's checker), on up to LIVE_JUDGED claims a
report. One model call (about a cent), in its own job after the report is finished, so it never
slows a report down; a report made before passages were kept can't be judged and is skipped.
MONITOR_QUALITY=false turns it off.

  judged:recent   List of Judged JSON, newest first, the last KEPT
"""

import asyncio
import logging
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel

from app.archive import ArchiveReader, ReportArchive
from app.store import PREFIX

log = logging.getLogger("compete.monitoring")

KEY = f"{PREFIX}judged:recent"
KEPT = 1000


class Judged(BaseModel):
    version: int
    slug: str
    company: str
    at: datetime
    judged: int  # claims the judge ruled on
    supported: int
    precision: float | None
    judge: str | None = None  # the judge's model: a stricter judge lowers the number, not the quality
    release: str | None = None  # the code that made the report


async def judge_report(ctx: dict[str, Any], version_id: int) -> Judged | None:
    """arq job: judges one archived report version. Never raises."""
    from evals.run import LIVE_JUDGED, judge

    settings = ctx["settings"]
    if not settings.monitor_quality or not settings.archive_path:
        return None
    try:
        report = await asyncio.to_thread(ArchiveReader(settings.archive_path).report, version_id)
        passages = await ReportArchive(settings.archive_path).passages(version_id)
        if report is None or not passages:
            return None
        texts: dict[int, list[str]] = {}
        for source_id, text in passages:
            texts.setdefault(source_id, []).append(text)
        pages = {s.url: "\n\n".join(texts.get(s.id, [])) for s in report.sources}
        precision, judged = await judge(ctx["services"], report, pages, limit=LIVE_JUDGED)
        if not judged:
            return None
        result = Judged(
            version=version_id,
            slug=report.slug,
            company=report.company,
            at=datetime.now(UTC),
            judged=judged,
            supported=round((precision or 0) * judged),
            precision=round(precision, 3) if precision is not None else None,
            judge=ctx["services"].llm_for("judge").model_name,
            release=settings.app_version,
        )
        redis = ctx["store"].redis
        pipe = redis.pipeline()
        pipe.lpush(KEY, result.model_dump_json())
        pipe.ltrim(KEY, 0, KEPT - 1)
        await pipe.execute()
        return result
    except Exception:
        log.exception("Couldn't judge report version %s", version_id)
        return None


async def recent(redis: Any, limit: int = KEPT) -> list[Judged]:
    raw: list[str] = await redis.lrange(KEY, 0, limit - 1)
    return [Judged.model_validate_json(r) for r in raw]
