"""Nightly off-server backups to S3-compatible storage (DigitalOcean Spaces in production).

Every night (an arq cron job in the worker, 03:17 UTC) these files go to the bucket, under
`backups/YYYY-MM-DD/`:

  archive.sqlite3.gz   the permanent report archive (app/archive.py), copied consistently
                       with SQLite's backup API while the worker may be writing to it
  signals.sqlite3.gz   the tracked companies, their snapshots and signals (app/signals/store.py),
                       copied the same way
  visitors.sqlite3.gz  visitors by IP and their visits (app/visitors.py), copied the same way
  redis.json.gz        every Redis key under `compete:` that doesn't expire: accounts and
                       their password hashes, plans, histories, libraries, API keys,
                       watches, featured reports. The cache (expiring keys) is left out.

Backups older than BACKUP_KEEP_DAYS are deleted. The bucket must be private: the files hold
email addresses and password hashes (Argon2id). Set BACKUP_S3_* to turn it on.

    python -m app.backup now                      # back up now (on the server: docker exec)
    python -m app.backup list                     # what's in the bucket
    python -m app.backup restore-redis FILE.gz    # load a redis.json.gz back (overwrites keys)
"""

import asyncio
import gzip
import json
import logging
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from redis.asyncio import Redis

from app.archive import backup as backup_archive
from app.config import Settings, get_settings

log = logging.getLogger("compete.backup")
PREFIX = "backups/"


def _client(settings: Settings) -> Any:
    import boto3

    assert settings.backup_s3_key_id and settings.backup_s3_secret
    return boto3.client(
        "s3",
        endpoint_url=settings.backup_s3_endpoint,
        region_name=settings.backup_s3_region,
        aws_access_key_id=settings.backup_s3_key_id,
        aws_secret_access_key=settings.backup_s3_secret.get_secret_value(),
    )


async def export_redis(redis: Redis) -> dict[str, Any]:
    """Every persistent `compete:` key, by type, in a form `restore_redis` can load."""
    out: dict[str, Any] = {}
    async for key in redis.scan_iter(match="compete:*", count=500):
        if await redis.ttl(key) != -1:
            continue  # expiring: cache, rate limits, codes in flight
        kind = await redis.type(key)
        if kind == "string":
            out[key] = {"type": "string", "value": await redis.get(key)}
        elif kind == "hash":
            out[key] = {"type": "hash", "value": await redis.hgetall(key)}  # type: ignore[misc]
        elif kind == "zset":
            out[key] = {"type": "zset", "value": await redis.zrange(key, 0, -1, withscores=True)}
        elif kind == "set":
            out[key] = {"type": "set", "value": sorted(await redis.smembers(key))}  # type: ignore[misc]
        elif kind == "list":
            out[key] = {"type": "list", "value": await redis.lrange(key, 0, -1)}  # type: ignore[misc]
    return out


async def restore_redis(redis: Redis, data: dict[str, Any]) -> int:
    """Loads an export back, replacing those keys. Returns how many keys were written."""
    for key, item in data.items():
        kind, value = item["type"], item["value"]
        pipe = redis.pipeline()
        pipe.delete(key)
        if kind == "string":
            pipe.set(key, value)
        elif kind == "hash" and value:
            pipe.hset(key, mapping=value)
        elif kind == "zset" and value:
            pipe.zadd(key, {member: score for member, score in value})
        elif kind == "set" and value:
            pipe.sadd(key, *value)
        elif kind == "list" and value:
            pipe.rpush(key, *value)
        await pipe.execute()
    return len(data)


def _upload(settings: Settings, files: dict[str, bytes], now: datetime) -> list[str]:
    client = _client(settings)
    day = now.strftime("%Y-%m-%d")
    names = []
    for name, body in files.items():
        key = f"{PREFIX}{day}/{name}"
        # No ACL: files in a private bucket are private already, and a Spaces key limited to one
        # bucket may write files but not set their ACL (it answers AccessDenied).
        client.put_object(Bucket=settings.backup_s3_bucket, Key=key, Body=body)
        names.append(key)
    # Older than the retention: deleted.
    cutoff = (now - timedelta(days=settings.backup_keep_days)).strftime("%Y-%m-%d")
    old = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=settings.backup_s3_bucket, Prefix=PREFIX):
        for item in page.get("Contents", []):
            folder = item["Key"].removeprefix(PREFIX).split("/", 1)[0]
            if folder < cutoff:
                old.append({"Key": item["Key"]})
    for i in range(0, len(old), 1000):
        client.delete_objects(Bucket=settings.backup_s3_bucket, Delete={"Objects": old[i : i + 1000]})
    return names


def _copy_sqlite(path: Path, copy: Path) -> None:
    """A consistent copy of a SQLite file, while it may be written to (no schema of its own added)."""
    with sqlite3.connect(path, timeout=30) as db, sqlite3.connect(copy) as target:
        db.backup(target)


async def back_up(settings: Settings, redis: Redis, now: datetime | None = None) -> list[str]:
    """Makes the backups and uploads them; returns the object keys written."""
    now = now or datetime.now(UTC)
    files: dict[str, bytes] = {}
    if settings.archive_path and Path(settings.archive_path).exists():
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "archive.sqlite3"
            await asyncio.to_thread(backup_archive, Path(settings.archive_path), copy)
            files["archive.sqlite3.gz"] = gzip.compress(copy.read_bytes())
    # The other SQLite files next to it, each copied as it is (no schema added)
    for name, path in (("signals.sqlite3", settings.signals_db), ("visitors.sqlite3", settings.visitors_db)):
        if path and Path(path).exists():
            with tempfile.TemporaryDirectory() as tmp:
                copy = Path(tmp) / name
                await asyncio.to_thread(_copy_sqlite, Path(path), copy)
                files[f"{name}.gz"] = gzip.compress(copy.read_bytes())
    exported = await export_redis(redis)
    files["redis.json.gz"] = gzip.compress(json.dumps(exported, sort_keys=True).encode())
    return await asyncio.to_thread(_upload, settings, files, now)


async def nightly_backup(ctx: dict[str, Any]) -> int:
    """arq cron job: never raises; returns how many files were uploaded."""
    settings: Settings = ctx["settings"]
    if not settings.backup_enabled:
        return 0
    try:
        written = await back_up(settings, ctx["redis"])
        log.info("Backup: uploaded %s", ", ".join(written))
        return len(written)
    except Exception:
        log.exception("The nightly backup failed")
        return 0


if __name__ == "__main__":  # pragma: no cover - operator commands

    async def main() -> None:
        settings = get_settings()
        command, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
        redis = Redis.from_url(settings.redis_url, decode_responses=True)
        try:
            if command == "now":
                if not settings.backup_enabled:
                    raise SystemExit("Backups aren't set up (BACKUP_S3_*).")
                print("\n".join(await back_up(settings, redis)))
            elif command == "list":
                client = _client(settings)
                for page in client.get_paginator("list_objects_v2").paginate(
                    Bucket=settings.backup_s3_bucket, Prefix=PREFIX
                ):
                    for item in page.get("Contents", []):
                        print(f"{item['Key']}  {item['Size']:>10,} bytes")
            elif command == "restore-redis" and args:
                data = json.loads(gzip.decompress(Path(args[0]).read_bytes()))
                print(f"Restored {await restore_redis(redis, data)} keys")
            else:
                print(__doc__.split("\n\n")[-1] if __doc__ else "")
                raise SystemExit(2)
        finally:
            await redis.aclose()

    asyncio.run(main())
