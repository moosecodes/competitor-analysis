"""API keys for the public API (/api/v1, app/public_api.py).

A key belongs to an account (app.access.account_key: "google:<sub>", "email:<id>", "guest" or
"admin") and sees what that account sees. Google and email users manage their own keys; the admin can
issue keys for any account. The secret ("cmp_live_…") is shown once and only its SHA-256 is
stored, so a leaked database can't be used to call the API.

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

from app.access import KEY, account_key, identity_of, session_of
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
        raw = await self.redis.get(f"{KEY}apikey:{key_id}")
        return ApiKey.model_validate_json(raw) if raw else None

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
        pipe.delete(f"{KEY}apikey:{key.id}", f"{KEY}apikey:{key.id}:hash")
        pipe.zrem(f"{KEY}apikeys", key.id)
        pipe.srem(f"{KEY}apikeys:account:{key.account}", key.id)
        await pipe.execute()

    async def note_use(self, key: ApiKey, ip: str, started_report: bool = False) -> None:
        key.last_used_at = datetime.now(UTC)
        key.last_ip = ip
        key.requests += 1
        key.reports_started += int(started_report)
        await self.redis.set(f"{KEY}apikey:{key.id}", key.model_dump_json())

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
    """API keys need an account of your own: Google, email, or the admin. Guests share theirs."""
    session = session_of(request)
    account = account_key(session, identity_of(request))
    if session is not None and session.role == "admin":
        return "admin"
    if account is None or account == "guest":
        raise HTTPException(403, "Sign in with Google or email to create API keys: guests share one account.")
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
@router.get("/api/admin/keys")
async def all_keys(request: Request) -> list[ApiKey]:
    """Admin only (the gate checks)."""
    return await keys_of(request).list()


@router.post("/api/admin/keys", status_code=201, responses={422: {}})
async def issue_key(body: AdminKeyRequest, request: Request) -> NewApiKey:
    """Admin only: a key for any account ("google:<sub>", "email:<id>", "guest" or "admin")."""
    if not (body.account in ("guest", "admin") or body.account.startswith(("google:", "email:"))):
        raise HTTPException(422, "Pick an account: a Google or email account, Guest or Admin.")
    return await keys_of(request).create(body.account, body.name, "admin")


@router.delete("/api/admin/keys/{key_id}", status_code=204, responses={404: {}})
async def revoke_any_key(key_id: str, request: Request) -> None:
    keys = keys_of(request)
    key = await keys.get(key_id)
    if key is None:
        raise HTTPException(404, "No such key.")
    await keys.revoke(key)
