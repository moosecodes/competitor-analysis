"""Public share links: /s/{token} opens one report for anyone, without an account.

Anyone who can open a report can make a link to it (POST /api/reports/{slug}/share). The link
is to that version in the permanent archive (app/archive.py), so it keeps working after the
cached report expires or is regenerated; without an archive it follows the cached report for
as long as that lasts. It's read-only: the report and its PDF, nothing else.

What it shows follows whoever made it: a link made by a free (Starter) account shows the
free copy (app/free_tier.py), so sharing doesn't get round the plan; once they upgrade, their
links show the whole report. The featured samples are whole for everyone anyway.

The same person sharing the same version gets the same link back. They can stop sharing it
(DELETE /api/shares/{token}); deleting their account stops all of them.

Keys (under `compete:access:`):
  share:{token}                         Hash: slug, version (archive id, or ""), account, created_at
  share:by:{account}:{slug}:{generated}  -> token (one link per person and version)
  shares:of:{account}                   Set of their tokens (for deleting the account)
"""

import asyncio
import logging
import secrets
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from redis.exceptions import WatchError

from app import locks
from app.access import KEY, AccessStore, account_of, anonymous, viewer_of
from app.archive import ArchiveReader
from app.free_tier import is_free, limit_report
from app.report_files import pdf_filename, report_pdf_bytes
from app.reports import NOT_AVAILABLE
from app.schemas import Report
from app.store import Store

log = logging.getLogger("compete.shares")

GONE = "This shared link doesn't work any more. The person who shared it may have stopped sharing it."
ADMIN = "admin"  # links made by the admin (who has no account plan to follow)

router = APIRouter()


class Share(BaseModel):
    token: str
    url: str  # the path to open it: /s/{token}


def _key(token: str) -> str:
    return f"{KEY}share:{token}"


def _sharer(request: Request) -> str:
    """Whose link it is: the account, or ADMIN for the admin (and an open app), whose links are whole."""
    return ADMIN if viewer_of(request) is None else (account_of(request) or ADMIN)


async def _may_open(request: Request, store: Store, slug: str) -> bool:
    if await store.is_featured(slug):
        return True
    if anonymous(request):
        return False
    viewer = viewer_of(request)
    return viewer is None or bool(await request.app.state.access.can_open(viewer, slug))


@router.post("/api/reports/{slug}/share", responses={401: {}, 404: {}})
async def share_report(slug: str, request: Request) -> Share:
    """A public link to this version of the report (the same one each time for the same person)."""
    store: Store = request.app.state.store
    resolved = await store.resolve(slug)
    report = await store.get_report(resolved) if resolved else None
    if report is None or not await _may_open(request, store, resolved or slug):
        raise HTTPException(404, NOT_AVAILABLE)
    if anonymous(request):
        raise HTTPException(401, "Sign in to share a report.")
    account = _sharer(request)
    redis = store.redis
    index = _index(account, report.slug, report.generated_at.isoformat())
    existing: str | None = await redis.get(index)
    if existing and await redis.exists(_key(existing)):
        return Share(token=existing, url=f"/s/{existing}")

    reader: ArchiveReader | None = getattr(request.app.state, "archive_reader", None)
    version = None
    if reader is not None:
        try:
            version = await asyncio.to_thread(reader.version_id, report)
        except Exception:
            log.exception("Couldn't look up report %s in the archive", report.slug)
    token = secrets.token_urlsafe(16)
    # The record first, then the index claimed for it: two first requests at once both write
    # a record, but only one claims the index; the other deletes its own and returns that one,
    # so one person has one link per version, and revoking it stops sharing.
    await redis.hset(
        _key(token),
        mapping={
            "slug": report.slug,
            "version": str(version or ""),
            "generated_at": report.generated_at.isoformat(),
            "account": account,
            "created_at": datetime.now(UTC).isoformat(),
        },
    )  # type: ignore[misc]
    winner = await _claim(redis, index, token)
    if winner != token:
        await redis.delete(_key(token))
        return Share(token=winner, url=f"/s/{winner}")
    await redis.sadd(f"{KEY}shares:of:{account}", token)  # type: ignore[misc]
    return Share(token=token, url=f"/s/{token}")


def _index(account: str, slug: str, generated_at: str) -> str:
    return f"{KEY}share:by:{account}:{slug}:{generated_at}"


async def _claim(redis: Any, index: str, token: str) -> str:
    """The index's token once this request is done: `token` if it claimed it (the index was
    free, or named a link that no longer exists), else the live link another request made."""
    for _ in range(10):
        if await redis.set(index, token, nx=True):
            return token
        async with redis.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(index)
                current = await pipe.get(index)
                if current and await pipe.exists(_key(current)):
                    await pipe.unwatch()
                    return str(current)
                pipe.multi()
                pipe.set(index, token)  # a revoked or expired link's: replaced
                await pipe.execute()
                return token
            except WatchError:
                continue  # another request changed it meanwhile: look again
    return token


@router.delete("/api/shares/{token}", status_code=204, responses={404: {}})
async def stop_sharing(token: str, request: Request) -> Response:
    """Only the person who made the link (or the admin) can stop it."""
    access: AccessStore = request.app.state.access
    record: dict[str, str] = await access.redis.hgetall(_key(token))  # type: ignore[misc]
    if not record or (record.get("account") != _sharer(request) and viewer_of(request) is not None):
        raise HTTPException(404, GONE)
    await revoke(access, token, record)
    return Response(status_code=204)


async def revoke(access: AccessStore, token: str, record: dict[str, str] | None = None) -> None:
    record = record if record is not None else await access.redis.hgetall(_key(token))  # type: ignore[misc]
    pipe = access.redis.pipeline()
    pipe.delete(_key(token))
    if record and record.get("account"):
        pipe.srem(f"{KEY}shares:of:{record['account']}", token)
    await pipe.execute()
    if record and record.get("account") and record.get("slug") and record.get("generated_at"):
        # The reverse index too, but only while it still names this link (a newer one stays).
        await locks.release(access.redis, _index(record["account"], record["slug"], record["generated_at"]), token)


async def revoke_all(access: AccessStore, account: str) -> None:
    """Every link an account made (when it's deleted)."""
    tokens: set[str] = await access.redis.smembers(f"{KEY}shares:of:{account}")  # type: ignore[misc]
    pipe = access.redis.pipeline()
    for token in tokens:
        pipe.delete(_key(token))
    pipe.delete(f"{KEY}shares:of:{account}")
    async for key in access.redis.scan_iter(match=f"{KEY}share:by:{account}:*", count=200):
        pipe.delete(key)
    await pipe.execute()


async def _shared(request: Request, token: str) -> Report:
    store: Store = request.app.state.store
    access: AccessStore = request.app.state.access
    record: dict[str, Any] = await access.redis.hgetall(_key(token))  # type: ignore[misc]
    if not record:
        raise HTTPException(404, GONE)
    report: Report | None = None
    reader: ArchiveReader | None = getattr(request.app.state, "archive_reader", None)
    if record.get("version"):
        if reader is None:
            raise HTTPException(404, GONE)
        report = await asyncio.to_thread(reader.report, int(record["version"]))
        if (
            not report
            or report.slug != record["slug"]
            or (record.get("generated_at") and report.generated_at != datetime.fromisoformat(record["generated_at"]))
            or (not record.get("generated_at") and report.generated_at > datetime.fromisoformat(record["created_at"]))
        ):
            raise HTTPException(404, GONE)
    else:
        resolved = await store.resolve(record["slug"])
        report = await store.get_report(resolved) if resolved else None
    if report is None:
        raise HTTPException(404, GONE)
    account = record.get("account")
    if account != ADMIN and not await store.is_featured(report.slug) and await is_free(account, access):
        report = limit_report(report)
    return report


@router.get("/api/shared/{token}", responses={404: {}})
async def open_shared(token: str, request: Request) -> Response:
    report = await _shared(request, token)
    return Response(
        report.model_dump_json(),
        media_type="application/json",
        # Never in a shared cache: a link stops working the moment it's revoked.
        headers={"Cache-Control": "private, no-store", "X-Robots-Tag": "noindex"},
    )


@router.get(
    "/api/shared/{token}/pdf",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}}, 404: {}},
)
async def shared_pdf(token: str, request: Request) -> Response:
    report = await _shared(request, token)
    pdf = await report_pdf_bytes(request.app.state.store, report)
    return Response(
        pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{pdf_filename(report)}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex",
        },
    )
