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
    index = f"{KEY}share:by:{account}:{report.slug}:{int(report.generated_at.timestamp())}"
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
    pipe = redis.pipeline()
    pipe.hset(
        _key(token),
        mapping={
            "slug": report.slug,
            "version": str(version or ""),
            "account": account,
            "created_at": datetime.now(UTC).isoformat(),
        },
    )
    pipe.set(index, token)
    pipe.sadd(f"{KEY}shares:of:{account}", token)
    await pipe.execute()
    return Share(token=token, url=f"/s/{token}")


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
    if record.get("version") and reader is not None:
        report = await asyncio.to_thread(reader.report, int(record["version"]))
    if report is None:  # no archive: the cached report, while it lasts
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
