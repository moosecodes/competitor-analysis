"""Everything the service keeps in Redis.

Keys (all prefixed with `compete:`):
  report:v{N}:{slug}       Report JSON; expires after report_ttl_hours unless featured
  alias:{input-slug}       What a user typed -> canonical report slug ("nvidia-corp" -> "nvidia")
  reports:recent           Sorted set of slugs by generation time
  reports:featured         Set of slugs shown on the home page and never expired
  job:{id}                 Hash: status, company, slug, error, failure (JSON), created_at, owner (account key)
  job:{id}:events          Stream of progress events, read by the SSE endpoint
  job:{id}:viewers         Set: other accounts that asked for the same company while it ran
  inflight:{input-slug}    The job currently generating this company (dedupes double-clicks)
  ratelimit:ip:{ip}:{hour} Reports started by one client this hour
  ratelimit:day:{date}     Reports started today, across all clients

Accounts, sign-ins and the activity log live under `compete:access:` (app/access.py).
"""

import json
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from redis.asyncio import Redis

from app.config import Settings
from app.schemas import SCHEMA_VERSION, ProgressEvent, Report, ReportSummary, slugify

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
        slug = input_slug
        for _ in range(4):  # an alias can point at a report that was itself replaced later
            if await self.redis.exists(self._report_key(slug)):
                return slug
            alias: str | None = await self.redis.get(f"{PREFIX}alias:{slug}")
            if not alias or alias == slug:
                return None
            slug = alias
        return None

    async def save_report(
        self,
        report: Report,
        input_slug: str | None = None,
        featured: bool = False,
        replace_featured: bool = True,
    ) -> str | None:
        """Cache a report. If it lands at a new slug (the model named the company differently),
        it replaces the report that what the user typed led to (directly or through an alias),
        and the old slug becomes an alias for the new one, so old links keep working.
        Returns the slug it replaced that way, if any (the archive records the rename).

        Two guards change `report.slug` (in place) rather than overwrite what's there:
        - a report on another website already at that slug (two companies, or a look-alike
          site, the model named the same): this one goes to "{slug}-{its website}";
        - with `replace_featured=False` (any run the admin didn't start), a featured sample it
          would replace or overwrite: this one is kept as a dated copy, "{slug}-{date}", and
          what was typed still leads to the sample."""
        ttl = self.settings.report_ttl_hours * 3600
        featured_key = f"{PREFIX}reports:featured"
        existing = await self.get_report(report.slug)
        if existing and existing.website and report.website and existing.website != report.website:
            report.slug = f"{report.slug}-{slugify(report.website)}"
        previous = await self.resolve(input_slug) if input_slug else None
        superseded = previous if previous and previous != report.slug else None
        candidates = [s for s in (report.slug, superseded) if s]
        keep_sample = not replace_featured and any(
            [bool(await self.redis.sismember(featured_key, s)) for s in candidates]  # type: ignore[misc]
        )
        if keep_sample:
            dated = f"{report.slug}-{report.generated_at:%Y-%m-%d}"
            if await self.redis.exists(self._report_key(dated)):
                dated = f"{dated}-{report.generated_at:%H%M%S}"
            report.slug, superseded, input_slug = dated, None, None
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
        # What was typed, the report it replaced, and its website ("nvidia-com") all lead to it.
        # (Not the website for a report on rivals someone chose: that leads to the company's usual report.)
        website_slug = (
            slugify(report.website) if report.website and not report.chosen_competitors and not keep_sample else None
        )
        for old in {input_slug, superseded, website_slug} - {None, report.slug}:
            alias = f"{PREFIX}alias:{old}"
            # A featured report never expires, so neither should the way to its old URL.
            pipe.set(alias, report.slug) if is_featured else pipe.set(alias, report.slug, ex=ttl)
        pipe.zadd(f"{PREFIX}reports:recent", {report.slug: report.generated_at.timestamp()})
        pipe.zremrangebyrank(f"{PREFIX}reports:recent", 0, -(RECENT_LIMIT + 1))
        await pipe.execute()
        return superseded

    async def cached_reports(self) -> list[Report]:
        """Every report in the cache now (for the archive's catch-up on start)."""
        reports = []
        async for key in self.redis.scan_iter(match=self._report_key("*"), count=200):
            raw = await self.redis.get(key)
            if raw:
                try:
                    reports.append(Report.model_validate_json(raw))
                except ValueError:
                    continue  # unreadable: leave it out rather than fail the catch-up
        return sorted(reports, key=lambda r: r.generated_at)

    async def set_featured(self, slug: str, featured: bool) -> bool:
        """Features a report (a public sample: on the landing page, readable without signing in, never
        expired) or stops featuring it (it expires like any other). False if there's no such report."""
        key = self._report_key(slug)
        if not await self.redis.exists(key):
            return False
        pipe = self.redis.pipeline()
        if featured:
            pipe.sadd(f"{PREFIX}reports:featured", slug)
            pipe.persist(key)
        else:
            pipe.srem(f"{PREFIX}reports:featured", slug)
            pipe.expire(key, self.settings.report_ttl_hours * 3600)
        await pipe.execute()
        return True

    async def replace_report(self, report: Report) -> bool:
        """Saves a changed copy of a report already served (its scores re-done, app/pipeline/scoring.py),
        keeping when it expires, and drops its rendered PDFs and battlecards, which showed the old one.
        False if it's no longer served."""
        key = self._report_key(report.slug)
        if not await self.redis.exists(key):
            return False
        keys = [k async for k in self.redis.scan_iter(match=f"{PREFIX}pdf:*:{report.slug}:*", count=500)]
        keys += [k async for k in self.redis.scan_iter(match=f"{PREFIX}battlecard:{report.slug}:*", count=500)]
        pipe = self.redis.pipeline()
        pipe.set(key, report.model_dump_json(), keepttl=True)
        if keys:
            pipe.delete(*keys)
        await pipe.execute()
        return True

    async def remove_report(self, slug: str) -> None:
        """Stops serving a report, as if it had expired: the cached report, its place among the
        featured samples, and its rendered PDFs and battlecards. Links to it (aliases, shares,
        accounts' lists) then find nothing, as they do for an expired report."""
        keys = [self._report_key(slug)]
        for pattern in (f"{PREFIX}pdf:*:{slug}:*", f"{PREFIX}battlecard:{slug}:*"):
            keys += [k async for k in self.redis.scan_iter(match=pattern, count=500)]
        pipe = self.redis.pipeline()
        pipe.delete(*keys)
        pipe.srem(f"{PREFIX}reports:featured", slug)
        await pipe.execute()

    async def is_featured(self, slug: str) -> bool:
        return bool(await self.redis.sismember(f"{PREFIX}reports:featured", slug))  # type: ignore[misc]

    async def summaries_of(self, slugs: list[str], limit: int) -> list[ReportSummary]:
        """Summaries of these reports (or what their old slugs now point to), skipping expired ones."""
        result: list[ReportSummary] = []
        seen: set[str] = set()
        for slug in slugs:
            resolved = await self.resolve(slug)
            if resolved is None or resolved in seen:
                continue
            seen.add(resolved)
            report = await self.get_report(resolved)
            if report:
                ttl: int = await self.redis.ttl(self._report_key(resolved))
                expires_at = datetime.now(UTC) + timedelta(seconds=ttl) if ttl > 0 else None
                result.append(ReportSummary.from_report(report, featured=False, expires_at=expires_at))
            if len(result) == limit:
                break
        return result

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

    async def claim_job(self, company: str, input_slug: str, owner: str | None = None) -> tuple[str, bool]:
        """Return (job_id, created). An in-flight job for the same input is reused, not duplicated.
        `owner` is the account that asked for it (see app.access.account_of)."""
        job_id = uuid.uuid4().hex
        inflight = f"{PREFIX}inflight:{input_slug}"
        if not await self.redis.set(inflight, job_id, nx=True, ex=self.settings.job_timeout_seconds + 60):
            existing: str | None = await self.redis.get(inflight)
            if existing and await self.redis.exists(self._job_key(existing)):
                return existing, False
            await self.redis.set(inflight, job_id, ex=self.settings.job_timeout_seconds + 60)
        await self.redis.hset(  # type: ignore[misc]
            self._job_key(job_id),
            mapping={
                "status": "queued",
                "company": company,
                "input_slug": input_slug,
                "created_at": _now(),
                **({"owner": owner} if owner else {}),
            },
        )
        await self.redis.expire(self._job_key(job_id), JOB_TTL_SECONDS)
        return job_id, True

    async def add_job_viewer(self, job_id: str, account: str) -> None:
        """Another account asked for a company that was already being generated."""
        key = f"{self._job_key(job_id)}:viewers"
        await self.redis.sadd(key, account)  # type: ignore[misc]
        await self.redis.expire(key, JOB_TTL_SECONDS)

    async def job_viewers(self, job_id: str) -> set[str]:
        viewers: set[str] = await self.redis.smembers(f"{self._job_key(job_id)}:viewers")  # type: ignore[misc]
        return viewers

    async def get_job(self, job_id: str) -> dict[str, str] | None:
        job: dict[str, str] = await self.redis.hgetall(self._job_key(job_id))  # type: ignore[misc]
        return job or None

    async def note_job(self, job_id: str, **fields: str) -> None:
        """Adds fields to a job without changing its status."""
        await self.redis.hset(self._job_key(job_id), mapping=fields)  # type: ignore[misc]

    async def set_job(self, job_id: str, status: JobStatus, **fields: str) -> None:
        await self.redis.hset(self._job_key(job_id), mapping={"status": status, **fields})  # type: ignore[misc]

    async def finish_job(
        self, job_id: str, status: Literal["done", "failed"], event: dict[str, Any], **fields: str
    ) -> None:
        job = await self.get_job(job_id)
        if status == "failed":
            fields = {"failure": json.dumps(event), **fields}  # the full explanation, for the API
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
    async def check_and_count(self, client_ip: str, per_hour: int | None = None) -> LimitResult:
        """Count one new report against the per-client and daily limits; refuse if either is spent.
        `per_hour`: the client's hourly limit (the plan's, app/billing.py); default REPORTS_PER_IP_PER_HOUR."""
        hourly = per_hour or self.settings.reports_per_ip_per_hour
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

        if ip_count > hourly or day_count > self.settings.reports_per_day:
            # Refunded: a refused request shouldn't use up the allowance.
            pipe = self.redis.pipeline()
            pipe.decr(ip_key)
            pipe.decr(day_key)
            await pipe.execute()
            if ip_count > hourly:
                return LimitResult(
                    False,
                    f"You can generate {hourly} new reports per hour. Cached reports are always available.",
                    3600 - int(now % 3600),
                )
            return LimitResult(
                False,
                "The daily budget for new reports is used up. Cached reports are still available.",
                86400 - int(now % 86400),
            )
        return LimitResult(True)

    async def count_daily(self) -> bool:
        """Count one new report against the daily limit only (a run nobody asked for from an
        address: a rival's report made ahead, app/rival_prefetch.py); False when it's spent."""
        day_key = f"{PREFIX}ratelimit:day:{datetime.now(UTC).strftime('%Y%m%d')}"
        count = await self.redis.incr(day_key)
        await self.redis.expire(day_key, 2 * 86400, nx=True)
        if count > self.settings.reports_per_day:
            await self.redis.decr(day_key)
            return False
        return True

    async def ping(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except Exception:
            return False

    async def worker_alive(self, queue: str = "arq:queue") -> bool:
        """Whether a worker is serving `queue` (arq refreshes its health-check key while it runs)."""
        try:
            return bool(await self.redis.exists(f"{queue}:health-check"))
        except Exception:
            return False


def _now() -> str:
    return datetime.now(UTC).isoformat()
