"""Deleting your account: DELETE /api/account {"confirm": "delete my account"}.

For Google and email accounts. In this order, so a failure never leaves someone paying for a deleted account:

1. Cancels a Stripe subscription, if there is one; if Stripe can't be reached, nothing is
   deleted and the answer is 502.
2. Records pending cleanup, blocking account writes until all steps complete.
3. Revokes API keys and shares, unlinks teams and removes visitor and signal records.
4. Scrubs logs and watch schedules, then deletes the identity and account keys atomically.
   The worker retries pending deletions independently of sign-in.

Kept: the reports it generated (shared, and holding nothing about who asked) and their
versions in the archive (which never recorded who asked).
"""

import json
import logging
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import WatchError

from app.access import KEY, AccessStore, _digest, clear_cookie
from app.admin_reports import forget_owner
from app.apikeys import KeyStore
from app.billing import BillingStore, own_account
from app.shares import revoke_all
from app.signals.store import SignalStore
from app.stripe_billing import StripeClient, StripeError
from app.teams import forget_account
from app.visitors import VisitorStore, store_of
from app.watches import DUE

CONFIRM = "delete my account"
router = APIRouter()


class DeleteAccount(BaseModel):
    confirm: str


async def _rewrite_list(redis: Redis, key: str, keep: Callable[[str], str | None]) -> None:
    """Rewrites a list without the entries `keep` rejects, safely against concurrent pushes."""
    while True:
        async with redis.pipeline(transaction=True) as pipe:
            try:
                await pipe.watch(key)
                items: list[str] = await pipe.lrange(key, 0, -1)  # type: ignore[misc]
                kept = [x for x in (keep(i) for i in items) if x is not None]
                if len(kept) == len(items) and kept == items:
                    return
                pipe.multi()  # type: ignore[no-untyped-call]
                pipe.delete(key)
                if kept:
                    pipe.rpush(key, *kept)
                await pipe.execute()
                return
            except WatchError:
                continue  # a new entry arrived meanwhile: read again


async def delete_account_data(access: AccessStore, account: str) -> None:
    """Steps 3 and 4 (no Stripe, no keys): everything stored about the account."""
    redis = access.redis
    address = await access.address_of(account)
    email = address[0] if address else ""
    kind, _, ident = account.partition(":")

    customer = await BillingStore(access).customer_of(account)
    # Its history no longer holds these versions (Admin → All reports counts who has each).
    from app.access import count_held

    await count_held(redis, list(await redis.zrange(f"{KEY}account:{account}:versions", 0, -1)), by=-1)
    keys = [
        f"{KEY}account:{account}{part}"
        for part in ("", ":reports", ":library", ":versions", ":watches", ":ips", ":ip_hits", ":articles")
    ]
    keys += [f"{KEY}billing:{account}"]
    if customer:
        keys.append(f"{KEY}stripe_customer:{customer}")
    async for key in redis.scan_iter(match=f"{KEY}usage:{account}:*", count=200):
        keys.append(key)

    def scrub_log(raw: str) -> str:
        entry = json.loads(raw)
        if email and entry.get("email") == email:
            entry.update(email="", person="Deleted account")
            return json.dumps(entry)
        return raw

    def drop_requests(raw: str) -> str | None:
        entry = json.loads(raw)
        return None if entry.get("account") == account or (email and entry.get("email") == email) else raw

    await _rewrite_list(redis, f"{KEY}log", scrub_log)
    await _rewrite_list(redis, f"{KEY}plan_requests", drop_requests)
    await forget_owner(redis, account)  # Admin → All reports no longer names it

    for pattern in (f"compete:brief:{account}:*", f"{KEY}questions:{account}:*", f"{KEY}runs:{account}:*"):
        keys.extend([k async for k in redis.scan_iter(match=pattern)])
    due = [item async for item, _ in redis.zscan_iter(DUE, match=f"{account}|*")]
    pipe = redis.pipeline()
    # Outstanding jobs can outlive a browser session or wait in the queue during downtime.
    async for job_key in redis.scan_iter(match="compete:job:*", count=200):
        if job_key.endswith(":viewers"):
            pipe.srem(job_key, account)
        elif not job_key.endswith(":events"):
            job: dict[str, str] = await redis.hgetall(job_key)  # type: ignore[misc]
            if job.get("owner") == account:
                pipe.hdel(job_key, "owner", "ip")
            if job.get("payer") == account:
                pipe.hdel(job_key, "payer", "charged", "debit")
    pipe.delete(*keys)
    if due:
        pipe.zrem(DUE, *due)
    pipe.srem(f"{KEY}deletions", account)
    pipe.set(f"{KEY}deleted:{account}", "1", ex=86400)
    if kind == "email":
        pipe.hdel(f"{KEY}email_people", ident)
        if email:
            pipe.hdel(f"{KEY}email_index", _digest(email))
    elif kind == "google":
        pipe.hdel(f"{KEY}people", ident)
    await pipe.execute()


async def complete_deletion(access: AccessStore, account: str, visitors: VisitorStore | None) -> None:
    redis = access.redis
    lock = f"{KEY}deleting:{account}"
    token = uuid.uuid4().hex
    if not await redis.set(lock, token, nx=True, ex=300):
        return
    try:
        if not await redis.sismember(f"{KEY}deletions", account):  # type: ignore[misc]
            return
        store = KeyStore(redis)
        for key in await store.list(account):
            await store.revoke(key)
        await revoke_all(access, account)
        await forget_account(access, account)
        if visitors:
            await visitors.forget_account(account)
        if access.settings.signals_db:
            await SignalStore(access.settings.signals_db).forget_account(account)
        await delete_account_data(access, account)
    finally:
        client: Any = redis
        async with client.pipeline() as pipe:
            await pipe.watch(lock)
            if await pipe.get(lock) == token:
                pipe.multi()
                pipe.delete(lock)
                await pipe.execute()


async def resume_deletions(ctx: dict[str, Any]) -> None:
    access = AccessStore(ctx["redis"], ctx["settings"])
    for account in await access.redis.smembers(f"{KEY}deletions"):  # type: ignore[misc]
        try:
            await complete_deletion(access, account, store_of(access.settings))
        except Exception:
            logging.getLogger(__name__).exception("Account cleanup will be retried")


@router.delete("/api/account", status_code=204, responses={400: {}, 403: {}, 502: {}})
async def delete_my_account(body: DeleteAccount, request: Request) -> Response:
    if body.confirm.strip().lower() != CONFIRM:
        raise HTTPException(400, f'Type "{CONFIRM}" to confirm.')
    account = own_account(request)
    if account is None:  # only in an open app, which has no accounts
        raise HTTPException(403, "Sign in to delete your account.")
    access: AccessStore = request.app.state.access
    billing = BillingStore(access)

    subscription = await billing.subscription_of(account)
    state = await billing.state(account)
    if subscription and state.subscribed:  # even when the admin set the plan, Stripe may still be billing
        stripe: StripeClient | None = getattr(request.app.state, "stripe", None)
        if stripe is None:
            raise HTTPException(502, "Your subscription couldn't be cancelled right now, so nothing was deleted.")
        try:
            await stripe.cancel(subscription)
        except StripeError:
            raise HTTPException(
                502, "Your subscription couldn't be cancelled right now, so nothing was deleted. Try again."
            ) from None

    await access.redis.sadd(f"{KEY}deletions", account)  # type: ignore[misc]
    await complete_deletion(access, account, getattr(request.app.state, "visitors", None))
    if await access.redis.sismember(f"{KEY}deletions", account):  # type: ignore[misc]
        raise HTTPException(409, "Account deletion is in progress.")
    response = Response(status_code=204)
    clear_cookie(response)
    return response
