"""Locks in Redis that belong to whoever took them.

A lock is a key set with NX and an expiry, holding a token only its owner knows. Releasing or
renewing checks the token in the same transaction (WATCH/MULTI), so a process whose lock
expired and was taken by another never deletes or extends the new owner's lock.
"""

import asyncio
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from redis.exceptions import WatchError


def token() -> str:
    return secrets.token_hex(12)


async def acquire(redis: Any, key: str, owner: str, seconds: int) -> bool:
    return bool(await redis.set(key, owner, nx=True, ex=seconds))


async def _if_owner(redis: Any, key: str, owner: str, renew: int | None) -> bool:
    async with redis.pipeline(transaction=True) as pipe:
        for _ in range(5):
            try:
                await pipe.watch(key)
                if await pipe.get(key) != owner:
                    await pipe.unwatch()
                    return False
                pipe.multi()
                if renew is None:
                    pipe.delete(key)
                else:
                    pipe.expire(key, renew)
                await pipe.execute()
                return True
            except WatchError:
                continue  # changed while checking: look again
    return False


async def release(redis: Any, key: str, owner: str) -> bool:
    """Deletes the lock only if `owner` still holds it; True if it did."""
    return await _if_owner(redis, key, owner, None)


async def renew(redis: Any, key: str, owner: str, seconds: int) -> bool:
    """Extends the lock only if `owner` still holds it; False means it was lost."""
    return await _if_owner(redis, key, owner, seconds)


@asynccontextmanager
async def hold(redis: Any, key: str, seconds: int = 10, wait: float = 5.0) -> AsyncIterator[None]:
    """One at a time: waits (up to `wait` seconds) to take the lock, holds it for the block, and
    releases only its own. For a check-then-add that must not interleave (a plan's last place)."""
    owner = token()
    for _ in range(max(1, int(wait / 0.05))):
        if await acquire(redis, key, owner, seconds):
            break
        await asyncio.sleep(0.05)
    else:
        raise TimeoutError(f"Couldn't take {key}")
    try:
        yield
    finally:
        await release(redis, key, owner)
