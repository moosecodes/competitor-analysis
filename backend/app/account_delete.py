"""Deleting your account: DELETE /api/account {"confirm": "delete my account"}.

For Google and email accounts. In this order, so a failure never leaves someone paying for a deleted account:

1. Cancels a Stripe subscription, if there is one; if Stripe can't be reached, nothing is
   deleted and the answer is 502.
2. Revokes the account's API keys.
3. Deletes what belongs to the account: its sign-in record (the email account with its
   password hash, or the Google profile), library, history, plan, usage, watches and the IP
   addresses it used.
4. Removes its name and email address from the activity log, and its plan requests, and its
   name from the visitors it was seen as (app/visitors.py).

Kept: the reports it generated (shared, and holding nothing about who asked) and their
versions in the archive (which never recorded who asked).
"""

import json
from collections.abc import Callable

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel
from redis.asyncio import Redis
from redis.exceptions import WatchError

from app.access import KEY, AccessStore, _digest, clear_cookie
from app.admin_reports import forget_owner
from app.apikeys import keys_of
from app.billing import BillingStore, own_account
from app.shares import revoke_all
from app.stripe_billing import StripeClient, StripeError
from app.teams import forget_account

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
    keys = [
        f"{KEY}account:{account}{part}"
        for part in ("", ":reports", ":library", ":versions", ":watches", ":ips", ":ip_hits", ":articles")
    ]
    keys += [f"{KEY}billing:{account}"]
    if customer:
        keys.append(f"{KEY}stripe_customer:{customer}")
    async for key in redis.scan_iter(match=f"{KEY}usage:{account}:*", count=200):
        keys.append(key)
    pipe = redis.pipeline()
    pipe.delete(*keys)
    if kind == "email":
        pipe.hdel(f"{KEY}email_people", ident)
        if email:
            pipe.hdel(f"{KEY}email_index", _digest(email))
    elif kind == "google":
        pipe.hdel(f"{KEY}people", ident)
    await pipe.execute()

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

    store = keys_of(request)
    for key in await store.list(account):
        await store.revoke(key)
    await delete_account_data(access, account)
    await revoke_all(access, account)  # their share links stop working
    await forget_account(access, account)  # their team goes, or they leave the one they're in
    visitors = getattr(request.app.state, "visitors", None)
    if visitors is not None:
        await visitors.forget_account(account)  # Admin → Visitors no longer names it (app/visitors.py)

    response = Response(status_code=204)
    clear_cookie(response)
    return response
