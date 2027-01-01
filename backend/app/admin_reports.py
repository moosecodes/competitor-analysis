"""The admin panel's All reports screen: GET /api/admin/reports (admin only, like all /api/admin).

Every version in the archive (app/archive.py), newest first, with who created it. The archive
holds nothing about who asked for a report, so that comes from Redis:

  access:version_owner   Hash: archive id -> the account whose run made it (the worker
                         records it from now on; app/worker.py)
  access:version_ip      Hash: archive id -> the IP address the run was asked for from
                         (recorded from 5 Dec 2026; none for older versions)

and, for versions made before that, from each account's `account:{key}:reports` (the slugs it
generated, scored by generation time), matched to the archive by slug and generation time.
"Also had" counts the other accounts with that version in their history
(`account:{key}:versions`): ones that asked for it while it ran, or opened it.

Deleting an account removes its entries (app/account_delete.py), so a deleted account's reports
show as "Deleted or unknown".

DELETE /api/admin/reports/{id} deletes one version: from the archive, and, if it's the version
the site serves, from the site too (app/store.py remove_report).
"""

import asyncio
import json
import sqlite3
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from app.access import ADMIN_ONLY, KEY, AccessStore, EmailAccount, Person
from app.monitoring import recent as judged_recent
from app.store import Store

router = APIRouter(prefix="/api/admin", dependencies=ADMIN_ONLY)

OWNERS = f"{KEY}version_owner"
IPS = f"{KEY}version_ip"


class Creator(BaseModel):
    key: str  # "google:<sub>", "email:<id>", or "admin"/"guest" from before accounts
    kind: Literal["google", "email", "legacy"]
    name: str
    email: str


class ReportRow(BaseModel):
    id: int  # the archive id: /admin/archive/{id}
    slug: str
    company: str
    sector: str
    website: str | None
    generated_at: datetime
    model: str
    rivals: list[str]
    sources: int
    seconds: float
    tokens: int
    checked: int | None  # the fact-check: claims checked, and how many were backed as written
    backed: int | None
    precision: float | None  # the live quality check, when this version was judged
    requested_as: str | None
    created_by: Creator | None
    created_ip: str | None = None  # where the run was asked for from; None for older versions
    also_had: int  # other accounts with this version in their history
    current: bool  # the version the site serves now
    featured: bool


class ReportPage(BaseModel):
    total: int  # matching the filters
    archived: int  # every version in the archive
    reports: list[ReportRow]
    creators: list[tuple[Creator, int]]  # everyone who created a version, with how many, for the filter


async def record_owner(redis: Any, version: int, account: str) -> None:
    """Called by the worker when a run's version is archived."""
    await redis.hset(OWNERS, str(version), account)


async def record_ip(redis: Any, version: int, ip: str) -> None:
    """Called by the worker when a run's version is archived: the IP it was asked for from."""
    await redis.hset(IPS, str(version), ip)


async def forget_owner(redis: Any, account: str) -> None:
    """Called when an account is deleted: who made its versions, and where from, are forgotten."""
    stale = [v async for v, who in redis.hscan_iter(OWNERS) if who == account]
    if stale:
        await redis.hdel(OWNERS, *stale)
        await redis.hdel(IPS, *stale)


def _all_versions(path: Path) -> list[tuple[int, str, str, str, str]]:
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    try:
        return db.execute(
            "SELECT id, slug, company, sector, generated_at FROM reports ORDER BY generated_at DESC, id DESC"
        ).fetchall()
    finally:
        db.close()


def _details(path: Path, ids: list[int]) -> dict[int, dict[str, Any]]:
    if not ids:
        return {}
    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    marks = ",".join("?" * len(ids))
    try:
        rows = db.execute(
            "SELECT id, model, sources, duration_seconds, input_tokens + output_tokens, requested_as, report_json"
            f" FROM reports WHERE id IN ({marks})",
            ids,
        ).fetchall()
        rivals: dict[int, list[str]] = {}
        for report_id, company in db.execute(
            f"SELECT DISTINCT report_id, company FROM scores WHERE is_target = 0 AND report_id IN ({marks})", ids
        ):
            rivals.setdefault(report_id, []).append(company)
    finally:
        db.close()
    out: dict[int, dict[str, Any]] = {}
    for report_id, model, sources, seconds, tokens, requested_as, raw in rows:
        report = json.loads(raw)
        check = (report.get("stats") or {}).get("verification") or {}
        names = [c["name"] for c in report.get("companies") or [] if not c.get("is_target") and c.get("name")]
        out[report_id] = {
            "model": model,
            "sources": sources,
            "seconds": round(seconds, 1),
            "tokens": tokens,
            "requested_as": requested_as,
            "website": report.get("website"),
            "rivals": names or sorted(rivals.get(report_id, [])),
            "checked": check.get("checked") if check else None,
            "backed": check.get("supported") if check else None,
        }
    return out


async def _people(redis: Any) -> dict[str, Creator]:
    people: dict[str, Creator] = {}
    for raw in await redis.hvals(f"{KEY}people"):
        p = Person.model_validate_json(raw)
        people[f"google:{p.sub}"] = Creator(key=f"google:{p.sub}", kind="google", name=p.name, email=p.email)
    for raw in await redis.hvals(f"{KEY}email_people"):
        e = EmailAccount.model_validate_json(raw)
        people[f"email:{e.id}"] = Creator(key=f"email:{e.id}", kind="email", name=e.name, email=e.email)
    return people


def _creator(key: str | None, people: dict[str, Creator]) -> Creator | None:
    if key is None:
        return None
    if key in people:
        return people[key]
    if key in ("admin", "guest"):  # jobs from before accounts
        return Creator(key=key, kind="legacy", name="The admin (old sign-in)" if key == "admin" else "Guest", email="")
    return None  # an account since deleted


async def _owners(redis: Any, versions: list[tuple[int, str, str, str, str]] | None = None) -> dict[int, str]:
    """archive id -> the account that created it (recorded as each run is delivered; versions
    from before that, once, by backfill_owners at the worker's start)."""
    return {int(v): who for v, who in (await redis.hgetall(OWNERS)).items()}


async def backfill_owners(redis: Any, path: Path) -> int:
    """Who created the versions archived before creators were recorded: matched from each
    account's report list, once. Returns how many it filled in."""
    if not path.exists():
        return 0
    versions = await asyncio.to_thread(_all_versions, path)
    known = set((await redis.hgetall(OWNERS)).keys())
    by_slug_time = {(slug, round(datetime.fromisoformat(at).timestamp(), 3)): i for i, slug, _, _, at in versions}
    filled = 0
    async for key in redis.scan_iter(match=f"{KEY}account:*:reports", count=500):
        account = key.removeprefix(f"{KEY}account:").removesuffix(":reports")
        for slug, ts in await redis.zrange(key, 0, -1, withscores=True):
            found = by_slug_time.get((slug, round(ts, 3)))
            if found is not None and str(found) not in known:
                await redis.hset(OWNERS, str(found), account)
                known.add(str(found))
                filled += 1
    return filled


async def _had(redis: Any, ids: list[int]) -> Counter[int]:
    """archive id -> how many accounts have it in their history, for these versions (kept by
    app/access.py as histories change; nothing is scanned)."""
    from app.access import VERSIONS_HELD

    if not ids:
        return Counter()
    counts = await redis.hmget(VERSIONS_HELD, [str(i) for i in ids])
    return Counter({i: int(n) for i, n in zip(ids, counts, strict=True) if n and int(n) > 0})


@router.get("/reports")
async def all_reports(
    request: Request,
    q: str = Query("", max_length=200, description="Company, slug or sector contains"),
    account: str = Query("", max_length=200, description="Only versions this account created"),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
) -> ReportPage:
    settings = request.app.state.settings
    store: Store = request.app.state.store
    access: AccessStore = request.app.state.access
    redis = store.redis
    path = Path(settings.archive_path) if settings.archive_path else None
    if path is None or not path.exists():
        return ReportPage(total=0, archived=0, reports=[], creators=[])

    versions = await asyncio.to_thread(_all_versions, path)
    owners = await _owners(redis, versions)
    people = await _people(access.redis)

    needle = q.strip().lower()
    matching = [
        v
        for v in versions
        if (not needle or any(needle in field.lower() for field in v[1:4]))
        and (not account or owners.get(v[0]) == account)
    ]
    page = matching[offset : offset + limit]
    rows = await _rows(store, path, page, owners, people)

    counts = Counter(owners.get(v[0]) for v in versions)
    creators = [
        (c, n) for who, n in counts.most_common() if who is not None and (c := _creator(who, people)) is not None
    ]
    return ReportPage(total=len(matching), archived=len(versions), reports=rows, creators=creators)


async def _rows(
    store: Store,
    path: Path,
    page: list[tuple[int, str, str, str, str]],
    owners: dict[int, str],
    people: dict[str, Creator],
) -> list[ReportRow]:
    """The rows for these versions: their details, who created them and from where, and whether
    the site serves them now."""
    redis = store.redis
    details = await asyncio.to_thread(_details, path, [v[0] for v in page])
    had = await _had(redis, [v[0] for v in page])
    judged = {j.version: j.precision for j in await judged_recent(redis)}
    raw_ips: dict[str, str] = await redis.hgetall(IPS)  # type: ignore[misc]
    ips = {int(v): ip for v, ip in raw_ips.items()}

    rows: list[ReportRow] = []
    live: dict[str, tuple[datetime | None, bool]] = {}
    for report_id, slug, company, sector, at in page:
        if slug not in live:
            served = await store.get_report(slug)
            live[slug] = (served.generated_at if served else None, await store.is_featured(slug))
        served_at, featured = live[slug]
        generated = datetime.fromisoformat(at)
        owner = owners.get(report_id)
        d = details.get(report_id, {})
        rows.append(
            ReportRow(
                id=report_id,
                slug=slug,
                company=company,
                sector=sector,
                website=d.get("website"),
                generated_at=generated,
                model=d.get("model", ""),
                rivals=d.get("rivals", []),
                sources=d.get("sources", 0),
                seconds=d.get("seconds", 0.0),
                tokens=d.get("tokens", 0),
                checked=d.get("checked"),
                backed=d.get("backed"),
                precision=judged.get(report_id),
                requested_as=d.get("requested_as"),
                created_by=_creator(owner, people),
                created_ip=ips.get(report_id),
                also_had=max(0, had.get(report_id, 0) - (1 if owner else 0)),
                current=served_at is not None and abs((served_at - generated).total_seconds()) < 0.001,
                featured=featured and served_at is not None and abs((served_at - generated).total_seconds()) < 0.001,
            )
        )
    return rows


@router.get("/reports/{report_id}", responses={404: {}})
async def one_report(report_id: int, request: Request) -> ReportRow:
    """One version's row (its report page's admin bar): who created it, when, and from where."""
    settings = request.app.state.settings
    store: Store = request.app.state.store
    path = Path(settings.archive_path) if settings.archive_path else None
    versions = await asyncio.to_thread(_all_versions, path) if path is not None and path.exists() else []
    version = next((v for v in versions if v[0] == report_id), None)
    if path is None or version is None:
        raise HTTPException(404, "There's no such version.")
    owners = await _owners(store.redis, versions)
    [row] = await _rows(store, path, [version], owners, await _people(request.app.state.access.redis))
    return row


class Deleted(BaseModel):
    id: int
    slug: str
    was_live: bool  # it was the version the site served, so the site no longer serves the report


@router.delete("/reports/{report_id}", responses={404: {}})
async def delete_report(report_id: int, request: Request) -> Deleted:
    """Deletes one version for good: from the archive (with its scores and passages), from every
    account's history, and, if it's the version the site serves, from the site (its page, PDFs,
    battlecards and place among the featured samples). Other versions of the company stay.
    Copies in the nightly backups remain until those expire."""
    settings = request.app.state.settings
    store: Store = request.app.state.store
    if not settings.archive_path:
        raise HTTPException(404, "The report archive isn't set up here (ARCHIVE_PATH).")
    from app.archive import ReportArchive

    gone = await ReportArchive(settings.archive_path).delete(report_id)
    if gone is None:
        raise HTTPException(404, "There's no such version.")
    slug, generated_at = gone
    served = await store.get_report(slug)
    was_live = (
        served is not None and abs((served.generated_at - datetime.fromisoformat(generated_at)).total_seconds()) < 0.001
    )
    if was_live:
        await store.remove_report(slug)
        from app.briefing import SHARED

        await store.redis.delete(SHARED)  # its stories leave the front page now
    redis = store.redis
    pipe = redis.pipeline()
    from app.access import VERSIONS_HELD

    pipe.hdel(OWNERS, str(report_id))
    pipe.hdel(IPS, str(report_id))
    pipe.hdel(VERSIONS_HELD, str(report_id))
    await pipe.execute()
    async for key in redis.scan_iter(match=f"{KEY}account:*:versions", count=500):
        await redis.zrem(key, str(report_id))
    return Deleted(id=report_id, slug=slug, was_live=was_live)
