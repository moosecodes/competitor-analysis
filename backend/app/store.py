"""Everything the service keeps in Redis.

Keys (all prefixed with `compete:`):
  report:v{N}:{slug}       Report JSON; expires after report_ttl_hours unless featured
  alias:{input-slug}       What a user typed -> canonical report slug ("nvidia-corp" -> "nvidia")
  reports:recent           Sorted set of slugs by generation time
  reports:featured         Set of slugs shown on the home page and never expired
  job:{id}                 Hash: status, company, slug, error, created_at
  job:{id}:events          Stream of progress events, read by the SSE endpoint
  inflight:{input-slug}    The job currently generating this company (dedupes double-clicks)
  ratelimit:ip:{ip}:{hour} Reports started by one client this hour
  ratelimit:day:{date}     Reports started today, across all clients
"""

import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from redis.asyncio import Redis

from app.config import Settings
from app.schemas import SCHEMA_VERSION, ProgressEvent, Report, ReportSummary

# redis-py types hash/set commands as `T | Awaitable[T]` for its sync and async clients
# alike; with redis.asyncio they are always awaitable, hence the `type: ignore[misc]`s.

PREFIX = "compete:"
JOB_TTL_SECONDS = 60 * 60
RECENT_LIMIT = 50

JobStatus = Literal["queued", "running", "done", "failed"]
EventType = Literal["progress", "done", "failed"]


@dataclass(frozen=True)
class StreamEvent:
    id: str
    type: EventType
    data: str  # JSON


@dataclass(frozen=True)
class LimitResult:
    allowed: bool
    reason: str = ""
    retry_after_seconds: int = 0


class Store:
    def __init__(self, redis: Redis, settings: Settings) -> None:
        self.redis = redis
        self.settings = settings

    # ------------------------------------------------------------- reports
    @staticmethod
    def _report_key(slug: str) -> str:
        return f"{PREFIX}report:v{SCHEMA_VERSION}:{slug}"

    async def get_report_json(self, slug: str) -> str | None:
        value: str | None = await self.redis.get(self._report_key(slug))
        return value

    async def get_report(self, slug: str) -> Report | None:
        raw = await self.get_report_json(slug)
        return Report.model_validate_json(raw) if raw else None

    async def resolve(self, input_slug: str) -> str | None:
        """The slug of a cached report for what the user typed, if there is one."""
        if await self.redis.exists(self._report_key(input_slug)):
            return input_slug
        alias: str | None = await self.redis.get(f"{PREFIX}alias:{input_slug}")
        if alias and await self.redis.exists(self._report_key(alias)):
            return alias
        return None

    async def save_report(self, report: Report, input_slug: str | None = None, featured: bool = False) -> None:
        """Cache a report. If it lands at a new slug (the model named the company differently),
        it replaces the report at the old slug, which then becomes an alias for the new one."""
        ttl = self.settings.report_ttl_hours * 3600
        featured_key = f"{PREFIX}reports:featured"
        superseded = (
            input_slug
            if input_slug and input_slug != report.slug and await self.redis.exists(self._report_key(input_slug))
            else None
        )
        is_featured = (
            featured
            or bool(await self.redis.sismember(featured_key, report.slug))  # type: ignore[misc]
            or (superseded is not None and bool(await self.redis.sismember(featured_key, superseded)))  # type: ignore[misc]
        )
        pipe = self.redis.pipeline()
        key = self._report_key(report.slug)
        if is_featured:
            pipe.set(key, report.model_dump_json())
            pipe.sadd(featured_key, report.slug)
        else:
            pipe.set(key, report.model_dump_json(), ex=ttl)
        if superseded:
            pipe.delete(self._report_key(superseded))
            pipe.srem(featured_key, superseded)
            pipe.zrem(f"{PREFIX}reports:recent", superseded)
        if input_slug and input_slug != report.slug:
            alias = f"{PREFIX}alias:{input_slug}"
            # A featured report never expires, so neither should the way to its old URL.
            pipe.set(alias, report.slug) if is_featured else pipe.set(alias, report.slug, ex=ttl)
        pipe.zadd(f"{PREFIX}reports:recent", {report.slug: report.generated_at.timestamp()})
        pipe.zremrangebyrank(f"{PREFIX}reports:recent", 0, -(RECENT_LIMIT + 1))
        await pipe.execute()

    async def summaries(self, featured: bool, limit: int) -> list[ReportSummary]:
        if featured:
            slugs = sorted(await self.redis.smembers(f"{PREFIX}reports:featured"))  # type: ignore[misc]
        else:
            slugs = await self.redis.zrevrange(f"{PREFIX}reports:recent", 0, limit * 2)
        result: list[ReportSummary] = []
        for slug in slugs:
            report = await self.get_report(slug)
            if report:  # recent entries can outlive an expired report
                ttl: int = await self.redis.ttl(self._report_key(slug))
                expires_at = datetime.now(UTC) + timedelta(seconds=ttl) if ttl > 0 else None  # -1: no expiry
                result.append(ReportSummary.from_report(report, featured=featured, expires_at=expires_at))
            if len(result) == limit:
                break
        return result

    # ---------------------------------------------------------------- jobs
    @staticmethod
    def _job_key(job_id: str) -> str:
        return f"{PREFIX}job:{job_id}"

    async def claim_job(self, company: str, input_slug: str) -> tuple[str, bool]:
        """Return (job_id, created). An in-flight job for the same input is reused, not duplicated."""
        job_id = uuid.uuid4().hex
        inflight = f"{PREFIX}inflight:{input_slug}"
        if not await self.redis.set(inflight, job_id, nx=True, ex=self.settings.job_timeout_seconds + 60):
            existing: str | None = await self.redis.get(inflight)
            if existing and await self.redis.exists(self._job_key(existing)):
                return existing, False
            await self.redis.set(inflight, job_id, ex=self.settings.job_timeout_seconds + 60)
        await self.redis.hset(  # type: ignore[misc]
            self._job_key(job_id),
            mapping={"status": "queued", "company": company, "input_slug": input_slug, "created_at": _now()},
        )
        await self.redis.expire(self._job_key(job_id), JOB_TTL_SECONDS)
        return job_id, True

    async def get_job(self, job_id: str) -> dict[str, str] | None:
        job: dict[str, str] = await self.redis.hgetall(self._job_key(job_id))  # type: ignore[misc]
        return job or None

    async def set_job(self, job_id: str, status: JobStatus, **fields: str) -> None:
        await self.redis.hset(self._job_key(job_id), mapping={"status": status, **fields})  # type: ignore[misc]

    async def finish_job(
        self, job_id: str, status: Literal["done", "failed"], event: dict[str, Any], **fields: str
    ) -> None:
        job = await self.get_job(job_id)
        await self.set_job(job_id, status, finished_at=_now(), **fields)
        await self.add_event(job_id, status, event)
        if job and job.get("input_slug"):
            inflight = f"{PREFIX}inflight:{job['input_slug']}"
            if await self.redis.get(inflight) == job_id:
                await self.redis.delete(inflight)

    # -------------------------------------------------------------- events
    @staticmethod
    def _events_key(job_id: str) -> str:
        return f"{PREFIX}job:{job_id}:events"

    async def add_event(self, job_id: str, type_: EventType, data: dict[str, Any] | ProgressEvent) -> None:
        payload = data.model_dump_json() if isinstance(data, ProgressEvent) else json.dumps(data)
        key = self._events_key(job_id)
        await self.redis.xadd(key, {"type": type_, "data": payload}, maxlen=500, approximate=True)
        await self.redis.expire(key, JOB_TTL_SECONDS)

    async def read_events(self, job_id: str, after: str, block_ms: int) -> list[StreamEvent]:
        response = await self.redis.xread({self._events_key(job_id): after}, block=block_ms, count=100)
        if not response:
            return []
        _, entries = response[0]
        return [StreamEvent(id=entry_id, type=fields["type"], data=fields["data"]) for entry_id, fields in entries]

    # --------------------------------------------------------- rate limits
    async def access_attempts(self, client_ip: str) -> int:
        """Wrong access codes from this client in the current 15-minute window."""
        return int(await self.redis.get(f"{PREFIX}access-fail:{client_ip}") or 0)

    async def record_access_failure(self, client_ip: str) -> None:
        key = f"{PREFIX}access-fail:{client_ip}"
        pipe = self.redis.pipeline()
        pipe.incr(key)
        pipe.expire(key, 900, nx=True)
        await pipe.execute()

    async def check_and_count(self, client_ip: str) -> LimitResult:
        """Count one new report against the per-client and daily limits; refuse if either is spent."""
        now = time.time()
        hour, day = int(now // 3600), datetime.now(UTC).strftime("%Y%m%d")
        ip_key = f"{PREFIX}ratelimit:ip:{client_ip}:{hour}"
        day_key = f"{PREFIX}ratelimit:day:{day}"

        pipe = self.redis.pipeline()
        pipe.incr(ip_key)
        pipe.expire(ip_key, 3600, nx=True)
        pipe.incr(day_key)
        pipe.expire(day_key, 2 * 86400, nx=True)
        ip_count, _, day_count, _ = await pipe.execute()

        if ip_count > self.settings.reports_per_ip_per_hour or day_count > self.settings.reports_per_day:
            # Refunded: a refused request shouldn't use up the allowance.
            pipe = self.redis.pipeline()
            pipe.decr(ip_key)
            pipe.decr(day_key)
            await pipe.execute()
            if ip_count > self.settings.reports_per_ip_per_hour:
                return LimitResult(
                    False,
                    f"You can generate {self.settings.reports_per_ip_per_hour} new reports per hour. "
                    "Cached reports are always available.",
                    3600 - int(now % 3600),
                )
            return LimitResult(
                False,
                "The daily budget for new reports is used up. Cached reports are still available.",
                86400 - int(now % 86400),
            )
        return LimitResult(True)

    async def ping(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except Exception:
            return False

    async def worker_alive(self) -> bool:
        try:
            return bool(await self.redis.exists("arq:queue:health-check"))
        except Exception:
            return False


def _now() -> str:
    return datetime.now(UTC).isoformat()
