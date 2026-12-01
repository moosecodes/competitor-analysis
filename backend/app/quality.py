"""How accurate is Compete? GET /api/quality: numbers for the public /quality page, worked out
from every report in the archive (app/archive.py), cached for an hour.

Each report's fact-check (app/pipeline/verify.py) judged every cited claim against the passages
it cites: backed as written, corrected and then backed, or removed. Summed over all reports,
that's the page's headline. Reports made before the fact-check existed are counted in the
totals but not in the fact-check figures. Nothing here says who asked for which report.
"""

import asyncio
import json
import sqlite3
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.store import PREFIX

CACHE_SECONDS = 3600
REPORTS_READ = 5000

router = APIRouter()


class Month(BaseModel):
    month: str  # "2026-11"
    reports: int
    checked: int
    backed_as_written: float | None  # share of checked claims, 0-1


class Quality(BaseModel):
    reports: int
    fact_checked_reports: int
    claims_checked: int
    backed_as_written: int
    corrected: int
    removed: int
    avg_sources: float
    avg_searches: float
    avg_seconds: float
    avg_rivals: float
    source_domains: int
    first_report: str | None
    last_report: str | None
    months: list[Month]
    updated_at: datetime


def compute(path: Path) -> Quality:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        rows = db.execute(
            "SELECT report_json, generated_at FROM reports ORDER BY generated_at DESC LIMIT ?", (REPORTS_READ,)
        ).fetchall()
    finally:
        db.close()
    totals = {"checked": 0, "supported": 0, "corrected": 0, "removed": 0}
    checked_reports = 0
    sources = searches = seconds = rivals = 0.0
    domains: set[str] = set()
    months: dict[str, list[int]] = defaultdict(lambda: [0, 0, 0])  # reports, checked, supported
    for raw, generated in rows:
        report = json.loads(raw)
        stats = report.get("stats") or {}
        sources += len(report.get("sources") or [])
        searches += len(stats.get("queries") or [])
        seconds += float(stats.get("duration_seconds") or 0)
        rivals += sum(1 for c in report.get("companies") or [] if not c.get("is_target"))
        domains |= {urlparse(s.get("url", "")).netloc.removeprefix("www.") for s in report.get("sources") or []}
        month = str(generated)[:7]
        months[month][0] += 1
        verification = stats.get("verification")
        if verification and verification.get("checked"):
            checked_reports += 1
            for key in totals:
                totals[key] += int(verification.get(key) or 0)
            months[month][1] += int(verification["checked"])
            months[month][2] += int(verification.get("supported") or 0)
    n = len(rows) or 1
    return Quality(
        reports=len(rows),
        fact_checked_reports=checked_reports,
        claims_checked=totals["checked"],
        backed_as_written=totals["supported"],
        corrected=totals["corrected"],
        removed=totals["removed"],
        avg_sources=round(sources / n, 1),
        avg_searches=round(searches / n, 1),
        avg_seconds=round(seconds / n),
        avg_rivals=round(rivals / n, 1),
        source_domains=len(domains - {""}),
        first_report=str(rows[-1][1])[:10] if rows else None,
        last_report=str(rows[0][1])[:10] if rows else None,
        months=[
            Month(month=m, reports=r, checked=c, backed_as_written=round(s / c, 3) if c else None)
            for m, (r, c, s) in sorted(months.items())
        ],
        updated_at=datetime.now(UTC),
    )


@router.get("/api/quality", responses={503: {}})
async def quality(request: Request) -> Quality:
    """Open to anyone: the figures behind the public /quality page."""
    path = request.app.state.settings.archive_path
    if not path or not Path(path).exists():
        raise HTTPException(503, "The report archive isn't available here.")
    redis = request.app.state.store.redis
    key = f"{PREFIX}quality"
    if cached := await redis.get(key):
        return Quality.model_validate_json(cached)
    result = await asyncio.to_thread(compute, Path(path))
    await redis.set(key, result.model_dump_json(), ex=CACHE_SECONDS)
    return result
