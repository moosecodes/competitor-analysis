"""The admin panel's Performance screen: GET /api/admin/metrics (admin only, like all /api/admin).

- reports: every archived version (app/archive.py), so the numbers survive the cache: how many,
  how long they took (median and the slowest 5%), tokens, searches, sources, rivals, the
  fact-check's results, and reports a day for the last 30 days;
- failures: runs that failed, by step, kind and service, for the last 30 days (the worker
  counts them: `metrics:failures:{day}`, kept 90 days; a failed run isn't archived);
- evals: the results of eval runs started from Server tasks (app/admin_tasks.py), newest
  first, and the baseline they're compared with (backend/evals/baseline.json);
- monitoring: the independent judge's checks of live reports (app/monitoring.py): precision a
  day for 30 days, overall, and the latest reports judged;
- now: runs in progress and waiting.
"""

import asyncio
import json
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.store import PREFIX

router = APIRouter(prefix="/api/admin")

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
    if not values:
        return Distribution(median=None, p95=None, mean=None)
    ordered = sorted(values)

    def pick(q: float) -> float:
        return ordered[min(len(ordered) - 1, int(q * len(ordered)))]

    return Distribution(median=round(pick(0.5), 1), p95=round(pick(0.95), 1), mean=round(sum(values) / len(values), 1))


def report_metrics(path: Path | None, now: datetime) -> ReportMetrics:
    rows: list[tuple[str, str]] = []
    if path and path.exists():
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
        try:
            rows = db.execute("SELECT report_json, generated_at FROM reports ORDER BY generated_at").fetchall()
        finally:
            db.close()
    seconds, tokens, searches, sources, rivals = [], [], [], [], []
    totals = Counter()  # type: ignore[var-annotated]
    models: Counter[str] = Counter()
    per_day: Counter[str] = Counter()
    since = (now - timedelta(days=DAYS)).date().isoformat()
    for raw, generated in rows:
        r = json.loads(raw)
        stats = r.get("stats") or {}
        seconds.append(float(stats.get("duration_seconds") or 0))
        tokens.append(float((stats.get("input_tokens") or 0) + (stats.get("output_tokens") or 0)))
        searches.append(float(len(stats.get("queries") or [])))
        sources.append(float(len(r.get("sources") or [])))
        rivals.append(float(sum(1 for c in r.get("companies") or [] if not c.get("is_target"))))
        models[str(stats.get("model") or "unknown")] += 1
        if str(generated)[:10] >= since:
            per_day[str(generated)[:10]] += 1
        v = stats.get("verification")
        if v and v.get("checked"):
            totals["reports"] += 1
            for key in ("checked", "supported", "corrected", "removed"):
                totals[key] += int(v.get(key) or 0)
    days = [(now - timedelta(days=DAYS - 1 - i)).date().isoformat() for i in range(DAYS)]
    return ReportMetrics(
        total=len(rows),
        last_30_days=sum(per_day.values()),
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


def _baseline() -> dict[str, Any] | None:
    try:
        from evals.run import BASELINE
    except ImportError:  # evals not in this image
        return None
    if not BASELINE.exists():
        return None
    data: dict[str, Any] = json.loads(BASELINE.read_text())
    return {k: data.get(k) for k in ("precision", "backed_as_written", "note")}


@router.get("/metrics")
async def metrics(request: Request) -> Metrics:
    redis = request.app.state.store.redis
    settings = request.app.state.settings
    now = datetime.now(UTC)
    reports = await asyncio.to_thread(
        report_metrics, Path(settings.archive_path) if settings.archive_path else None, now
    )

    failures: dict[tuple[str, str, str], int] = defaultdict(int)
    per_day = []
    for i in range(DAYS):
        day = (now - timedelta(days=DAYS - 1 - i)).date().isoformat()
        counts: dict[str, str] = await redis.hgetall(f"{PREFIX}metrics:failures:{day}")
        per_day.append((day, sum(int(n) for n in counts.values())))
        for key, n in counts.items():
            step, kind, service = [*key.split("|"), "", "", ""][:3]
            failures[(step, kind, service)] += int(n)

    evals = [json.loads(e) for e in await redis.lrange(f"{PREFIX}evals:results", 0, 19)]
    from app.monitoring import recent

    since = (now - timedelta(days=DAYS)).date().isoformat()
    judged = [j for j in await recent(redis) if j.at.date().isoformat() >= since]
    by_day: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # claims, supported, reports
    for j in judged:
        day_totals = by_day[j.at.date().isoformat()]
        day_totals[0] += j.judged
        day_totals[1] += j.supported
        day_totals[2] += 1
    claims, supported = sum(j.judged for j in judged), sum(j.supported for j in judged)
    monitoring = Monitoring(
        reports=len(judged),
        claims=claims,
        precision=round(supported / claims, 3) if claims else None,
        per_day=[
            (d, round(by_day[d][1] / by_day[d][0], 3) if by_day[d][0] else None, by_day[d][2])
            for d in ((now - timedelta(days=DAYS - 1 - i)).date().isoformat() for i in range(DAYS))
        ],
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
        eval_baseline=_baseline(),
        monitoring=monitoring,
        running=running,
        waiting=waiting,
        updated_at=now,
    )
