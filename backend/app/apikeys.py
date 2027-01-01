"""API keys for the public API (/api/v1, app/public_api.py).

A key belongs to an account ("google:<sub>" or "email:<id>") and sees that account's reports.
People manage their own keys; the admin can issue keys for any account. The secret
("cmp_live_…") is shown once and only its SHA-256 is stored, so a leaked database can't be
used to call the API.

Keys (under `compete:access:`):
  apikey:{id}                 ApiKey JSON
  apikey_hash:{sha256}        -> id
  apikey:{id}:hash            -> sha256 (to delete the lookup on revoke)
  apikeys                     Sorted set of ids by creation time
  apikeys:account:{account}   Set of the account's ids
  apikey_rate:{id}:{minute}   Requests this minute (rate limit)
"""

import hashlib
import secrets
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator
from redis.asyncio import Redis

from app.access import ADMIN_ONLY, KEY, account_of
from app.billing import BillingStore

PREFIX = "cmp_live_"
MAX_KEYS_PER_ACCOUNT = 5
REQUESTS_PER_MINUTE = 120

router = APIRouter()


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


class ApiKey(BaseModel):
    id: str
    name: str
    account: str
    created_at: datetime
    created_by: Literal["self", "admin"]
    hint: str  # the secret's first characters, to tell keys apart: "cmp_live_Ab3x…"
    last_used_at: datetime | None = None
    last_ip: str | None = None
    requests: int = 0
    reports_started: int = 0


class NewApiKey(ApiKey):
    """Returned once, on creation: the only time the secret is shown."""

    secret: str


class KeyStore:
    def __init__(self, redis: Redis) -> None:
        self.redis = redis

    async def create(self, account: str, name: str, created_by: Literal["self", "admin"]) -> NewApiKey:
        secret = PREFIX + secrets.token_urlsafe(24)
        key = ApiKey(
            id=secrets.token_hex(6),
            name=name,
            account=account,
            created_at=datetime.now(UTC),
            created_by=created_by,
            hint=secret[: len(PREFIX) + 4] + "…",
        )
        pipe = self.redis.pipeline()
        pipe.set(f"{KEY}apikey:{key.id}", key.model_dump_json())
        pipe.set(f"{KEY}apikey_hash:{_hash(secret)}", key.id)
        pipe.set(f"{KEY}apikey:{key.id}:hash", _hash(secret))
        pipe.zadd(f"{KEY}apikeys", {key.id: key.created_at.timestamp()})
        pipe.sadd(f"{KEY}apikeys:account:{account}", key.id)
        await pipe.execute()
        return NewApiKey(**key.model_dump(), secret=secret)

    async def get(self, key_id: str) -> ApiKey | None:
        """The key, with its usage: counted apart (`apikey:{id}:usage`, incremented atomically),
        on top of any totals stored in the record itself before usage was counted that way."""
        raw = await self.redis.get(f"{KEY}apikey:{key_id}")
        if not raw:
            return None
        key = ApiKey.model_validate_json(raw)
        usage: dict[str, str] = await self.redis.hgetall(f"{KEY}apikey:{key_id}:usage")  # type: ignore[misc]
        key.requests += int(usage.get("requests") or 0)
        key.reports_started += int(usage.get("reports_started") or 0)
        if usage.get("last_used_at"):
            key.last_used_at = datetime.fromisoformat(usage["last_used_at"])
            key.last_ip = usage.get("last_ip") or key.last_ip
        return key

    async def authenticate(self, secret: str) -> ApiKey | None:
        if not secret.startswith(PREFIX):
            return None
        key_id = await self.redis.get(f"{KEY}apikey_hash:{_hash(secret)}")
        return await self.get(key_id) if key_id else None

    async def count_for(self, account: str) -> int:
        return int(await self.redis.scard(f"{KEY}apikeys:account:{account}"))  # type: ignore[misc]

    async def list(self, account: str | None = None) -> list[ApiKey]:
        """An account's keys, or every key (account None); newest first."""
        if account is None:
            ids: list[str] = await self.redis.zrevrange(f"{KEY}apikeys", 0, -1)
        else:
            ids = sorted(await self.redis.smembers(f"{KEY}apikeys:account:{account}"))  # type: ignore[misc]
        keys = [k for k in [await self.get(i) for i in ids] if k]
        return sorted(keys, key=lambda k: k.created_at, reverse=True)

    async def revoke(self, key: ApiKey) -> None:
        """Deletes the key: requests with it fail from now on."""
        digest = await self.redis.get(f"{KEY}apikey:{key.id}:hash")
        pipe = self.redis.pipeline()
        if digest:
            pipe.delete(f"{KEY}apikey_hash:{digest}")
        pipe.delete(f"{KEY}apikey:{key.id}", f"{KEY}apikey:{key.id}:hash", f"{KEY}apikey:{key.id}:usage")
        pipe.zrem(f"{KEY}apikeys", key.id)
        pipe.srem(f"{KEY}apikeys:account:{key.account}", key.id)
        await pipe.execute()

    async def note_use(self, key: ApiKey, ip: str) -> None:
        """One request with the key (each request is counted once, when it's authenticated)."""
        now = datetime.now(UTC)
        pipe = self.redis.pipeline(transaction=True)
        pipe.hincrby(f"{KEY}apikey:{key.id}:usage", "requests", 1)
        pipe.hset(f"{KEY}apikey:{key.id}:usage", mapping={"last_used_at": now.isoformat(), "last_ip": ip})
        await pipe.execute()
        key.requests += 1
        key.last_used_at, key.last_ip = now, ip

    async def note_report(self, key: ApiKey) -> None:
        """A report started with the key: counted apart from requests (that request is already)."""
        await self.redis.hincrby(f"{KEY}apikey:{key.id}:usage", "reports_started", 1)  # type: ignore[misc]
        key.reports_started += 1

    async def within_rate(self, key: ApiKey) -> tuple[bool, int]:
        """(allowed, seconds until the next minute)."""
        now = datetime.now(UTC)
        counter = f"{KEY}apikey_rate:{key.id}:{now.strftime('%Y%m%d%H%M')}"
        count = await self.redis.incr(counter)
        if count == 1:
            await self.redis.expire(counter, 120)
        return count <= REQUESTS_PER_MINUTE, 60 - now.second


def keys_of(request: Request) -> KeyStore:
    return KeyStore(request.app.state.access.redis)


class KeyRequest(BaseModel):
    name: str = Field(min_length=1, max_length=60)

    @field_validator("name")
    @classmethod
    def _name(cls, value: str) -> str:
        value = " ".join(value.split())
        if not value:
            raise ValueError("Name the key, e.g. where you'll use it.")
        return value


class AdminKeyRequest(KeyRequest):
    account: str = Field(min_length=1, max_length=80)


# ------------------------------------------------------------- your own keys
def _own_account(request: Request) -> str:
    account = account_of(request)
    if account is None:  # only in an open app, which has no accounts
        raise HTTPException(403, "Sign in with Google or email to create API keys.")
    return account


@router.get("/api/keys")
async def my_keys(request: Request) -> list[ApiKey]:
    return await keys_of(request).list(_own_account(request))


@router.post("/api/keys", status_code=201, responses={403: {}, 409: {}})
async def create_my_key(body: KeyRequest, request: Request) -> NewApiKey:
    account, keys = _own_account(request), keys_of(request)
    if not (await BillingStore(request.app.state.access).limits(account)).api:
        raise HTTPException(403, "API access is part of the Pro plan. Upgrade on the pricing page to make keys.")
    if await keys.count_for(account) >= MAX_KEYS_PER_ACCOUNT:
        raise HTTPException(409, f"You already have {MAX_KEYS_PER_ACCOUNT} keys. Revoke one to make another.")
    return await keys.create(account, body.name, "self")


@router.delete("/api/keys/{key_id}", status_code=204, responses={404: {}})
async def revoke_my_key(key_id: str, request: Request) -> None:
    account, keys = _own_account(request), keys_of(request)
    key = await keys.get(key_id)
    if key is None or key.account != account:
        raise HTTPException(404, "No such key.")
    await keys.revoke(key)


# ------------------------------------------------------------- admin
@router.get("/api/admin/keys", dependencies=ADMIN_ONLY)
async def all_keys(request: Request) -> list[ApiKey]:
    """Admin only (the gate checks)."""
    return await keys_of(request).list()


@router.post("/api/admin/keys", dependencies=ADMIN_ONLY, status_code=201, responses={422: {}})
async def issue_key(body: AdminKeyRequest, request: Request) -> NewApiKey:
    """Admin only: a key for any account ("google:<sub>" or "email:<id>")."""
    if not body.account.startswith(("google:", "email:")):
        raise HTTPException(422, "Pick an account: a Google or email account.")
    return await keys_of(request).create(body.account, body.name, "admin")


@router.delete("/api/admin/keys/{key_id}", dependencies=ADMIN_ONLY, status_code=204, responses={404: {}})
async def revoke_any_key(key_id: str, request: Request) -> None:
    keys = keys_of(request)
    key = await keys.get(key_id)
    if key is None:
        raise HTTPException(404, "No such key.")
    await keys.revoke(key)
