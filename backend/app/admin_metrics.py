"""The admin panel's Performance screen: GET /api/admin/metrics (admin only, like all /api/admin).

- reports: every archived version (app/archive.py), so the numbers survive the cache: how many,
  how long they took (median and the slowest 5%), tokens, searches, sources, rivals, the
  fact-check's results, and reports a day for the last 30 days;
- failures: runs that failed, by step, kind and service, for the last 30 days (the worker
  counts them: `metrics:failures:{day}`, kept 90 days; a failed run isn't archived);
- evals: the results of eval runs started from Server tasks (app/admin_tasks.py), newest
  first, and the baseline they're compared with (app/admin_evals.py: one accepted in the panel,
  else backend/evals/baseline.json);
- monitoring: the independent judge's checks of live reports (app/monitoring.py): precision a
  day for 30 days, overall, and the latest reports judged;
- now: runs in progress and waiting.
"""

import asyncio
import json
import math
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.access import ADMIN_ONLY
from app.admin_evals import current_baseline
from app.store import PREFIX

router = APIRouter(prefix="/api/admin", dependencies=ADMIN_ONLY)

DAYS = 30


class Distribution(BaseModel):
    median: float | None
    p95: float | None
    mean: float | None


class ReportMetrics(BaseModel):
    total: int
    last_30_days: int
    seconds: Distribution
    tokens: Distribution
    searches: Distribution
    sources: Distribution
    rivals: Distribution
    fact_checked: int
    claims_checked: int
    backed_as_written: int
    corrected: int
    removed: int
    per_day: list[tuple[str, int]]  # the last DAYS days, oldest first
    models: dict[str, int]


class Failure(BaseModel):
    step: str
    kind: str
    service: str
    count: int


class Monitoring(BaseModel):
    reports: int  # judged in the last DAYS days
    claims: int
    precision: float | None  # over those claims
    per_day: list[tuple[str, float | None, int]]  # (day, precision, reports judged), oldest first
    recent: list[dict[str, Any]]  # the latest judged reports, newest first


class Metrics(BaseModel):
    reports: ReportMetrics
    failures: list[Failure]
    failures_per_day: list[tuple[str, int]]
    evals: list[dict[str, Any]]
    eval_baseline: dict[str, Any] | None
    monitoring: Monitoring
    running: int
    waiting: int
    updated_at: datetime


def _dist(values: list[float]) -> Distribution:
    """Median as statistics.median (the mean of the middle pair for an even count); p95 by the
    nearest-rank rule, so it is always one of the observed values."""
    if not values:
        return Distribution(median=None, p95=None, mean=None)
    ordered = sorted(values)
    p95 = ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]
    return Distribution(
        median=round(statistics.median(ordered), 1), p95=round(p95, 1), mean=round(sum(values) / len(values), 1)
    )


def window(now: datetime) -> list[str]:
    """The DAYS UTC dates the dashboard shows, oldest first, ending today: the chart and the
    totals beside it are both counted over exactly these dates."""
    today = now.astimezone(UTC).date()
    return [(today - timedelta(days=DAYS - 1 - i)).isoformat() for i in range(DAYS)]


# Only the figures the dashboard needs, read by SQLite out of each stored report: the report JSON
# itself never reaches Python, so memory stays flat however large the archive grows.
_METRICS_SQL = """
SELECT
    substr(generated_at, 1, 10),
    coalesce(json_extract(report_json, '$.stats.duration_seconds'), 0),
    coalesce(json_extract(report_json, '$.stats.input_tokens'), 0)
        + coalesce(json_extract(report_json, '$.stats.output_tokens'), 0),
    coalesce(json_array_length(report_json, '$.stats.queries'), 0),
    coalesce(json_array_length(report_json, '$.sources'), 0),
    (SELECT count(*) FROM json_each(report_json, '$.companies')
        WHERE NOT coalesce(json_extract(value, '$.is_target'), 0)),
    coalesce(json_extract(report_json, '$.stats.model'), 'unknown'),
    coalesce(json_extract(report_json, '$.stats.verification.checked'), 0),
    coalesce(json_extract(report_json, '$.stats.verification.supported'), 0),
    coalesce(json_extract(report_json, '$.stats.verification.corrected'), 0),
    coalesce(json_extract(report_json, '$.stats.verification.removed'), 0)
FROM reports
"""


def report_metrics(path: Path | None, now: datetime) -> ReportMetrics:
    seconds: list[float] = []
    tokens: list[float] = []
    searches: list[float] = []
    sources: list[float] = []
    rivals: list[float] = []
    totals: Counter[str] = Counter()
    models: Counter[str] = Counter()
    per_day: Counter[str] = Counter()
    days = window(now)
    shown = set(days)
    total = 0
    if path and path.exists():
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        try:
            for day, secs, toks, queries, srcs, rvls, model, checked, supported, corrected, removed in db.execute(
                _METRICS_SQL
            ):
                total += 1
                seconds.append(float(secs or 0))
                tokens.append(float(toks or 0))
                searches.append(float(queries or 0))
                sources.append(float(srcs or 0))
                rivals.append(float(rvls or 0))
                models[str(model or "unknown")] += 1
                if day in shown:
                    per_day[day] += 1
                if checked:
                    totals["reports"] += 1
                    totals["checked"] += int(checked or 0)
                    totals["supported"] += int(supported or 0)
                    totals["corrected"] += int(corrected or 0)
                    totals["removed"] += int(removed or 0)
        finally:
            db.close()
    return ReportMetrics(
        total=total,
        last_30_days=sum(per_day[d] for d in days),
        seconds=_dist(seconds),
        tokens=_dist(tokens),
        searches=_dist(searches),
        sources=_dist(sources),
        rivals=_dist(rivals),
        fact_checked=totals["reports"],
        claims_checked=totals["checked"],
        backed_as_written=totals["supported"],
        corrected=totals["corrected"],
        removed=totals["removed"],
        per_day=[(d, per_day.get(d, 0)) for d in days],
        models=dict(models.most_common()),
    )


def _baseline(data: dict[str, Any] | None) -> dict[str, Any] | None:
    keys = ("precision", "backed_as_written", "recall", "note", "source", "run_at", "runs")
    return {k: data.get(k) for k in keys} if data else None


@router.get("/metrics")
async def metrics(request: Request) -> Metrics:
    redis = request.app.state.store.redis
    settings = request.app.state.settings
    now = datetime.now(UTC)
    reports = await asyncio.to_thread(
        report_metrics, Path(settings.archive_path) if settings.archive_path else None, now
    )

    failures: dict[tuple[str, str, str], int] = defaultdict(int)
    days = window(now)
    per_day = []
    for day in days:
        counts: dict[str, str] = await redis.hgetall(f"{PREFIX}metrics:failures:{day}")
        per_day.append((day, sum(int(n) for n in counts.values())))
        for key, n in counts.items():
            step, kind, service = [*key.split("|"), "", "", ""][:3]
            failures[(step, kind, service)] += int(n)

    evals = [json.loads(e) for e in await redis.lrange(f"{PREFIX}evals:results", 0, 19)]
    from app.monitoring import recent

    shown = set(days)
    judged = [j for j in await recent(redis) if j.at.astimezone(UTC).date().isoformat() in shown]
    by_day: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # claims, supported, reports
    for j in judged:
        day_totals = by_day[j.at.astimezone(UTC).date().isoformat()]
        day_totals[0] += j.judged
        day_totals[1] += j.supported
        day_totals[2] += 1
    claims, supported = sum(j.judged for j in judged), sum(j.supported for j in judged)
    monitoring = Monitoring(
        reports=len(judged),
        claims=claims,
        precision=round(supported / claims, 3) if claims else None,
        per_day=[(d, round(by_day[d][1] / by_day[d][0], 3) if by_day[d][0] else None, by_day[d][2]) for d in days],
        recent=[j.model_dump(mode="json") for j in judged[:15]],
    )
    running = sum([1 async for _ in redis.scan_iter(match=f"{PREFIX}inflight:*", count=500)])
    waiting = int(await redis.zcard("arq:queue") or 0)
    return Metrics(
        reports=reports,
        failures=[
            Failure(step=s, kind=k, service=v, count=n)
            for (s, k, v), n in sorted(failures.items(), key=lambda item: -item[1])
        ],
        failures_per_day=per_day,
        evals=evals,
        eval_baseline=_baseline(await current_baseline(redis)),
        monitoring=monitoring,
        running=running,
        waiting=waiting,
        updated_at=now,
    )
