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

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from redis.asyncio import Redis
from redis.exceptions import WatchError

from app.config import Settings
from app.schemas import SCHEMA_VERSION, ProgressEvent, Report, ReportSummary, site_key, slugify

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

    async def resolve_site(self, website: str) -> str | None:
        for key in (site_key(website), slugify(website)):
            slug = await self.resolve(key)
            if (
                slug
                and (report := await self.get_report(slug))
                and not report.chosen_competitors
                and report.website == website
            ):
                return slug
        return None

    async def resolve(self, input_slug: str) -> str | None:
        """The slug of a cached report for what the user typed, if there is one."""
        slug = input_slug
        seen: set[str] = set()
        while slug not in seen and len(seen) < 64:
            seen.add(slug)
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
        pending_privacy: bool = False,
        job_id: str | None = None,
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
        original = report.slug
        redis: Any = self.redis
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(self._report_key(original), f"{PREFIX}reports:featured")
                    if job_id:
                        await pipe.watch(self.job_key(job_id))
                        if await pipe.hget(self.job_key(job_id), "status") != "running":
                            raise RuntimeError("The job has already ended")
                    return await self._save_report(
                        pipe, report, input_slug, featured, replace_featured, pending_privacy, job_id
                    )
            except WatchError:
                report.slug = original

    async def _save_report(
        self,
        pipe: Any,
        report: Report,
        input_slug: str | None,
        featured: bool,
        replace_featured: bool,
        pending_privacy: bool,
        job_id: str | None,
    ) -> str | None:
        ttl = self.settings.report_ttl_hours * 3600
        featured_key = f"{PREFIX}reports:featured"
        existing = await self.get_report(report.slug)
        if existing and existing.website and report.website and existing.website != report.website:
            report.slug = f"{report.slug}-{slugify(report.website)}"
        if report.website and input_slug == site_key(report.website):
            previous = await self.resolve_site(report.website)
        else:
            previous = await self.resolve(input_slug) if input_slug else None
        if (
            previous
            and (prior := await self.get_report(previous))
            and prior.website
            and report.website
            and prior.website != report.website
        ):
            previous = None
            input_slug = None
        await pipe.watch(self._report_key(report.slug))
        existing = await self.get_report(report.slug)
        if existing and existing.website and report.website and existing.website != report.website:
            report.slug += "-" + uuid.uuid5(uuid.NAMESPACE_DNS, report.website).hex[:12]
            existing = await self.get_report(report.slug)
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
        pipe.multi()
        if job_id:
            pipe.hset(
                self.job_key(job_id), mapping={"saved_slug": report.slug, "saved_at": report.generated_at.isoformat()}
            )
        key = self._report_key(report.slug)
        from app.briefing import CHECKED, PRIVATE, SHARED, SHOWN

        if pending_privacy or (existing and existing.generated_at != report.generated_at) or superseded:
            pipe.srem(SHOWN, report.slug)
            pipe.sadd(PRIVATE, report.slug)
            pipe.sadd(CHECKED, report.slug)
        pipe.delete(SHARED)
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
            site_key(report.website) if report.website and not report.chosen_competitors and not keep_sample else None
        )
        names = self._names_key(report.slug)
        for old in {input_slug, superseded, website_slug} - {None, report.slug}:
            alias = f"{PREFIX}alias:{old}"
            # A featured report never expires, so neither should the way to its old URL.
            pipe.set(alias, report.slug) if is_featured else pipe.set(alias, report.slug, ex=ttl)
            pipe.sadd(names, old)  # the reverse: what leads here (Store.names_of)
        if superseded:  # what led to the report it replaces leads here now too
            pipe.sunionstore(names, [names, self._names_key(superseded)])
        pipe.zadd(f"{PREFIX}reports:recent", {report.slug: report.generated_at.timestamp()})
        pipe.zremrangebyrank(f"{PREFIX}reports:recent", 0, -(RECENT_LIMIT + 1))
        await pipe.execute()
        return superseded

    @staticmethod
    def _names_key(slug: str) -> str:
        return f"{PREFIX}names_of:{slug}"

    async def names_of(self, slugs: Iterable[str]) -> set[str]:
        """These slugs and every old name (alias, through any renames) that leads to one of them:
        kept as aliases are written, so who may open a report is checked against a few names, not
        by resolving a whole library."""
        wanted = list(dict.fromkeys(slugs))
        if not wanted:
            return set()
        pipe = self.redis.pipeline()
        for slug in wanted:
            pipe.smembers(self._names_key(slug))
        found: set[str] = set(wanted)
        for members in await pipe.execute():
            found |= set(members)
        return found

    async def index_names(self) -> int:
        """Builds names_of from the aliases there are (for aliases written before it existed):
        each alias's chain followed to the report it ends at. Returns how many it filed."""
        targets: dict[str, str] = {}
        async for key in self.redis.scan_iter(match=f"{PREFIX}alias:*", count=500):
            if target := await self.redis.get(key):
                targets[key.removeprefix(f"{PREFIX}alias:")] = target
        filed = 0
        pipe = self.redis.pipeline()
        for old in targets:
            at, seen = old, set[str]()
            while at in targets and at not in seen and len(seen) < 64:
                seen.add(at)
                at = targets[at]
            if at != old:
                pipe.sadd(self._names_key(at), old)
                filed += 1
        await pipe.execute()
        return filed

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
        expired) or stops featuring it (it expires like any other). False if there's no such report.
        The old links that lead to it (aliases, through any number of renames) go the same way: kept
        for as long as the sample is, and expiring with it once it isn't."""
        key = self._report_key(slug)
        if not await self.redis.exists(key):
            return False
        ttl = self.settings.report_ttl_hours * 3600
        aliases = await self._aliases_to(slug)
        pipe = self.redis.pipeline()
        if featured:
            pipe.sadd(f"{PREFIX}reports:featured", slug)
            pipe.persist(key)
            for alias in aliases:
                pipe.persist(alias)
        else:
            pipe.srem(f"{PREFIX}reports:featured", slug)
            pipe.expire(key, ttl)
            for alias in aliases:
                pipe.expire(alias, ttl)
        await pipe.execute()
        return True

    async def _aliases_to(self, slug: str) -> list[str]:
        """Every alias key whose chain of renames ends at `slug`."""
        targets: dict[str, str] = {}
        async for alias in self.redis.scan_iter(match=f"{PREFIX}alias:*", count=500):
            if target := await self.redis.get(alias):
                targets[alias.removeprefix(f"{PREFIX}alias:")] = target
        out = []
        for old in targets:
            at, seen = old, set[str]()
            while at in targets and at not in seen and len(seen) < 64:
                seen.add(at)
                at = targets[at]
            if at == slug and old != slug:
                out.append(f"{PREFIX}alias:{old}")
        return out

    async def replace_report(self, report: Report) -> bool:
        """Saves a changed copy of a report already served (its scores re-done, app/pipeline/scoring.py),
        keeping when it expires, and drops its rendered PDFs and battlecards, which showed the old one.
        Only over the same version: False if it's no longer served, or a refresh replaced it meanwhile
        (checked in the same transaction as the write, so an expired key is never recreated)."""
        key = self._report_key(report.slug)
        redis: Any = self.redis
        keys = [k async for k in self.redis.scan_iter(match=f"{PREFIX}pdf:*:{report.slug}:*", count=500)]
        keys += [k async for k in self.redis.scan_iter(match=f"{PREFIX}battlecard:{report.slug}:*", count=500)]
        for _ in range(3):
            try:
                async with redis.pipeline(transaction=True) as pipe:
                    await pipe.watch(key)
                    raw = await pipe.get(key)
                    if not raw:
                        return False
                    if Report.model_validate_json(raw).generated_at != report.generated_at:
                        return False  # another version now: its scores are its own
                    pipe.multi()
                    pipe.set(key, report.model_dump_json(), keepttl=True)
                    if keys:
                        pipe.delete(*keys)
                    await pipe.execute()
                    return True
            except WatchError:
                continue
        return False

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
        """Summaries of these reports (or what their old slugs now point to), skipping expired
        ones. Read a batch at a time (one round trip for the reports, one for their expiries),
        stopping once `limit` are found, however long the list."""
        result: list[ReportSummary] = []
        seen: set[str] = set()
        batch = max(limit, 25)
        for i in range(0, len(slugs), batch):
            resolved = [await self.resolve(s) for s in slugs[i : i + batch]]
            wanted = [r for r in dict.fromkeys(r for r in resolved if r) if r not in seen]
            if not wanted:
                continue
            pipe = self.redis.pipeline()
            for slug in wanted:
                pipe.get(self._report_key(slug))
                pipe.ttl(self._report_key(slug))
            answers = await pipe.execute()
            for n, slug in enumerate(wanted):
                raw, ttl = answers[2 * n], answers[2 * n + 1]
                seen.add(slug)
                if not raw:
                    continue
                report = Report.model_validate_json(raw)
                expires_at = datetime.now(UTC) + timedelta(seconds=ttl) if ttl and ttl > 0 else None
                result.append(ReportSummary.from_report(report, featured=False, expires_at=expires_at))
                if len(result) == limit:
                    return result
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
    def job_key(job_id: str) -> str:
        return f"{PREFIX}job:{job_id}"

    async def claim_job(self, company: str, input_slug: str, owner: str | None = None) -> tuple[str, bool]:
        """Return (job_id, created). An in-flight job for the same input is reused, not duplicated.
        `owner` is the account that asked for it (see app.access.account_of)."""
        job_id = uuid.uuid4().hex
        inflight = f"{PREFIX}inflight:{input_slug}"
        key = self.job_key(job_id)
        redis: Any = self.redis
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(inflight)
                    existing = await pipe.get(inflight)
                    if existing and await pipe.exists(self.job_key(existing)):
                        return str(existing), False
                    pipe.multi()
                    pipe.set(inflight, job_id)
                    pipe.hset(
                        key,
                        mapping={
                            "status": "queued",
                            "company": company,
                            "input_slug": input_slug,
                            "created_at": _now(),
                            **({"owner": owner} if owner else {}),
                        },
                    )
                    await pipe.execute()
                    return job_id, True
            except WatchError:
                continue

    async def start_job(self, job_id: str) -> bool:
        redis: Any = self.redis
        key = self.job_key(job_id)
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(key)
                    if await pipe.hget(key, "status") != "queued":
                        return False
                    pipe.multi()
                    pipe.hset(key, mapping={"status": "running", "started_at": _now()})
                    await pipe.execute()
                    return True
            except WatchError:
                continue

    async def reject_submission(self, job_id: str) -> bool:
        """Return false if arq accepted the job despite a lost acknowledgement."""
        if await self.redis.exists(f"arq:job:{job_id}", f"arq:in-progress:{job_id}", f"arq:result:{job_id}"):
            return False
        return await self.finish_job(
            job_id, "failed", {"kind": "internal", "message": "Could not queue the report."}, queued_only=True
        )

    async def add_job_viewer(self, job_id: str, account: str, receipt: str | None = None) -> bool:
        """Another account asked for a company that was already being generated. False when the
        job has finished meanwhile (registration is closed): the caller opens the finished report
        instead. Checked and added in one transaction with the job's status. `receipt`
        ("<usage key>|<credits>"): what joining cost, refunded with the run if it fails."""
        redis: Any = self.redis
        key = f"{self.job_key(job_id)}:viewers"
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(self.job_key(job_id))
                    if await pipe.hget(self.job_key(job_id), "status") not in ("queued", "running"):
                        await pipe.unwatch()
                        return False
                    pipe.multi()
                    pipe.sadd(key, account)
                    pipe.expire(key, JOB_TTL_SECONDS)
                    if receipt:
                        pipe.hset(f"{self.job_key(job_id)}:joiners", account, receipt)
                        pipe.expire(f"{self.job_key(job_id)}:joiners", JOB_TTL_SECONDS)
                    await pipe.execute()
                    return True
            except WatchError:
                continue

    async def add_job_watcher(self, job_id: str, account: str, slug: str) -> None:
        """A watch (account, its slug) waiting on this run: told what changed when it's done."""
        key = f"{self.job_key(job_id)}:watchers"
        await self.redis.hset(key, account, slug)  # type: ignore[misc]
        await self.redis.expire(key, JOB_TTL_SECONDS)

    async def job_watchers(self, job_id: str) -> dict[str, str]:
        """account -> the slug of its watch, for every watch waiting on this run."""
        found: dict[str, str] = await self.redis.hgetall(f"{self.job_key(job_id)}:watchers")  # type: ignore[misc]
        return found

    async def job_viewers(self, job_id: str) -> set[str]:
        viewers: set[str] = await self.redis.smembers(f"{self.job_key(job_id)}:viewers")  # type: ignore[misc]
        return viewers

    async def get_job(self, job_id: str) -> dict[str, str] | None:
        job: dict[str, str] = await self.redis.hgetall(self.job_key(job_id))  # type: ignore[misc]
        return job or None

    async def note_job(self, job_id: str, **fields: str) -> None:
        """Adds fields to a job without changing its status."""
        await self.redis.hset(self.job_key(job_id), mapping=fields)  # type: ignore[misc]

    async def set_job(self, job_id: str, status: JobStatus, **fields: str) -> None:
        await self.redis.hset(self.job_key(job_id), mapping={"status": status, **fields})  # type: ignore[misc]

    async def finish_job(
        self,
        job_id: str,
        status: Literal["done", "failed"],
        event: dict[str, Any],
        *,
        queued_only: bool = False,
        viewers: set[str] | None = None,
        **fields: str,
    ) -> bool:
        """Publish exactly one terminal event, releasing the claim and reversing a failed debit together.

        `viewers`: the viewers already given the report. If another joined since (it's checked in
        the same transaction), ViewersChanged is raised and nothing is finished: deliver to them
        and finish again, so no one who joined in time is left out."""
        from app.access import KEY
        from app.billing import REPORT_CREDITS

        redis: Any = self.redis
        key = self.job_key(job_id)
        stream = self._events_key(job_id)
        payload = json.dumps(event)
        while True:
            try:
                async with redis.pipeline() as pipe:
                    await pipe.watch(key)
                    job = await pipe.hgetall(key)
                    if not job or job["status"] in ("done", "failed") or (queued_only and job["status"] != "queued"):
                        return False
                    if viewers is not None:
                        await pipe.watch(f"{key}:viewers")
                        joined = set(await pipe.smembers(f"{key}:viewers")) - viewers
                        if joined:
                            await pipe.unwatch()
                            raise ViewersChanged(joined)
                    inflight = f"{PREFIX}inflight:{job['input_slug']}"
                    await pipe.watch(inflight)
                    release = await pipe.get(inflight) == job_id
                    refund = 0
                    usage = ""
                    joiner_refunds: list[tuple[str, int]] = []
                    if status == "failed":
                        fields["failure"] = payload
                        if job.get("charged") and (job.get("payer") or job.get("owner")):
                            usage = f"{KEY}usage:{job.get('payer') or job.get('owner')}:{job['charged']}"
                            await pipe.watch(usage)
                            refund = min(int(job.get("debit", REPORT_CREDITS)), int(await pipe.get(usage) or 0))
                        # Those who joined paid as they would to open it finished: refunded too.
                        await pipe.watch(f"{key}:joiners")
                        for receipt in (await pipe.hgetall(f"{key}:joiners")).values():
                            their_usage, _, credits = str(receipt).rpartition("|")
                            await pipe.watch(their_usage)
                            have = int(await pipe.get(their_usage) or 0)
                            joiner_refunds.append((their_usage, min(int(credits or 0), have)))
                    pipe.multi()
                    if refund > 0:
                        pipe.decrby(usage, refund)
                    for their_usage, back in joiner_refunds:
                        if back > 0:
                            pipe.decrby(their_usage, back)
                    if joiner_refunds:
                        pipe.delete(f"{key}:joiners")
                    pipe.hset(key, mapping={"status": status, "finished_at": _now(), **fields})
                    pipe.expire(key, JOB_TTL_SECONDS)
                    pipe.xadd(stream, {"type": status, "data": payload}, maxlen=500, approximate=True)
                    pipe.expire(stream, JOB_TTL_SECONDS)
                    if release:
                        pipe.delete(inflight)
                    await pipe.execute()
                    return True
            except WatchError:
                continue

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

    async def ping(self) -> bool:
        try:
            return bool(await self.redis.ping())
        except Exception:
            return False

    async def worker_alive(self, queue: str = "arq:queue", release: str | None = None) -> bool:
        """Whether a worker is serving `queue` (arq refreshes its health-check key while it runs),
        and with `release`, one of that release (its heartbeat, below): during a deploy the
        previous release's worker can still be alive while the new one hasn't started."""
        try:
            if not await self.redis.exists(f"{queue}:health-check"):
                return False
            return release is None or bool(await self.redis.exists(self._release_key(queue, release)))
        except Exception:
            return False

    @staticmethod
    def _release_key(queue: str, release: str) -> str:
        return f"{PREFIX}worker:{queue}:release:{release}"

    async def release_beat(self, queue: str, release: str) -> None:
        """A worker of `release` serves `queue`: kept for RELEASE_BEAT_TTL, refreshed while it runs."""
        await self.redis.set(self._release_key(queue, release), _now(), ex=RELEASE_BEAT_TTL)


class ViewersChanged(Exception):
    """Viewers joined a job after its report was delivered: deliver to them, then finish."""

    def __init__(self, joined: set[str]) -> None:
        super().__init__(f"{len(joined)} viewers joined")
        self.joined = joined


RELEASE_BEAT_TTL = 30  # seconds: a worker refreshes it every RELEASE_BEAT_SECONDS
RELEASE_BEAT_SECONDS = 10


def start_release_beat(store: Store, queue: str, release: str) -> asyncio.Task[None]:
    """Says, every few seconds, that a worker of this release serves `queue`: the API's
    /api/health requires one of its own release, so a worker left over from the previous
    release can't make a new deploy look ready before its own worker has started."""

    async def beat() -> None:
        while True:
            try:
                await store.release_beat(queue, release)
            except Exception:
                logging.getLogger("compete.worker").warning(
                    "Couldn't record the worker's release heartbeat", exc_info=True
                )
            await asyncio.sleep(RELEASE_BEAT_SECONDS)

    return asyncio.create_task(beat())


def _now() -> str:
    return datetime.now(UTC).isoformat()
