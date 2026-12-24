"""Nightly off-server backups to S3-compatible storage (DigitalOcean Spaces in production).

Every night (an arq cron job in the worker, 03:17 UTC) these files go to the bucket, each run
in a folder of its own, `backups/YYYY-MM-DD/HHMMSS-xxxx/`, so a retry never mixes files from two
snapshots:

  archive.sqlite3.gz   the permanent report archive (app/archive.py), copied consistently
                       with SQLite's backup API while the worker may be writing to it
  signals.sqlite3.gz   the tracked companies, their snapshots and signals (app/signals/store.py),
                       copied the same way
  visitors.sqlite3.gz  visitors by IP and their visits (app/visitors.py), copied the same way
  redis.json.gz        every Redis key under `compete:` that doesn't expire: accounts and
                       their password hashes, plans, histories, libraries, API keys,
                       watches, featured reports and usage (including legacy expiring counters).
                       Disposable cached files are left out.
  manifest.json        written last, and only when every expected file uploaded: each file's
                       size and SHA-256. A run folder without one is incomplete; the run raises
                       (so it is logged and reported) and old backups are then not pruned.

Backups older than BACKUP_KEEP_DAYS are deleted. The bucket must be private: the files hold
email addresses and password hashes (Argon2id). Set BACKUP_S3_* to turn it on.

    python -m app.backup now                      # back up now (on the server: docker exec)
    python -m app.backup list                     # what's in the bucket
    python -m app.backup restore-redis FILE.gz    # load a redis.json.gz back (overwrites keys;
                                                  # nothing is written if any entry is invalid)
"""

import asyncio
import gzip
import hashlib
import json
import logging
import secrets
import shutil
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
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


async def _export_keys(redis: Redis) -> dict[str, Any]:
    out: dict[str, Any] = {}
    async for key in redis.scan_iter(match="compete:*", count=500):
        ttl = await redis.ttl(key)
        if ttl != -1 and (not key.startswith("compete:access:usage:") or ttl <= 0):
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
        if key in out and not out[key]["value"] and out[key]["value"] != "":
            del out[key]  # gone between the scan and the read: nothing to restore
        if ttl > 0 and key in out:
            out[key]["expires_at"] = int(time.time()) + ttl
    return out


FORMAT = 1
KINDS = {"string", "hash", "zset", "set", "list"}


class BackupIncomplete(RuntimeError):
    """A run that couldn't back up everything it should have: no manifest, no pruning."""


def _entries(data: dict[str, Any]) -> dict[str, Any]:
    """The keys of an export: the current {"format": 1, "keys": {...}}, or an older plain dict."""
    if "format" in data:
        if data["format"] != FORMAT or not isinstance(data.get("keys"), dict):
            raise ValueError(f"Unsupported backup format {data.get('format')!r}")
        keys: dict[str, Any] = data["keys"]
        return keys
    return data


def _check(key: str, item: Any) -> str | None:
    """Why this entry can't be restored, or None. Every entry is checked before any is written."""
    if not isinstance(item, dict) or not key.startswith("compete:"):
        return "not a backup entry"
    kind, value, expires = item.get("type"), item.get("value"), item.get("expires_at")
    if kind not in KINDS:
        return f"unknown type {kind!r}"
    if expires is not None and not isinstance(expires, int | float):
        return "expires_at isn't a time"
    if kind == "string":
        return None if isinstance(value, str) else "a string entry without a string"
    if kind == "hash":
        ok = isinstance(value, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in value.items())
    elif kind == "zset":
        ok = isinstance(value, list) and all(
            isinstance(m, list | tuple) and len(m) == 2 and isinstance(m[0], str) and isinstance(m[1], int | float)
            for m in value
        )
    else:
        ok = isinstance(value, list) and all(isinstance(v, str) for v in value)
    if not ok:
        return f"a malformed {kind}"
    if not value:
        return f"an empty {kind}"  # Redis never holds one: restoring it would only delete the key
    return None


async def export_redis(redis: Redis) -> dict[str, Any]:
    """Every persistent `compete:` key, by type, in a form `restore_redis` can load."""
    return {"format": FORMAT, "keys": await _export_keys(redis)}


async def restore_redis(redis: Redis, data: dict[str, Any]) -> int:
    """Loads an export back, replacing those keys. Returns how many keys were written.

    The whole file is validated first: one unsupported or malformed entry and nothing is
    written (ValueError naming them). Entries already expired are skipped and not counted."""
    entries = _entries(data)
    problems = [f"{key}: {why}" for key, item in entries.items() if (why := _check(key, item))]
    if problems:
        raise ValueError(f"The backup has {len(problems)} entries that can't be restored: " + "; ".join(problems[:5]))
    restored = 0
    for key, item in entries.items():
        kind, value = item["type"], item["value"]
        expires = item.get("expires_at")
        if expires and expires <= time.time():
            continue
        pipe = redis.pipeline(transaction=True)
        pipe.delete(key)
        if kind == "string":
            pipe.set(key, value)
        elif kind == "hash":
            pipe.hset(key, mapping=value)
        elif kind == "zset":
            pipe.zadd(key, {member: score for member, score in value})
        elif kind == "set":
            pipe.sadd(key, *value)
        elif kind == "list":
            pipe.rpush(key, *value)
        if expires:
            pipe.expireat(key, int(expires))
        await pipe.execute()
        restored += 1
    return restored


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _upload(settings: Settings, exported: dict[str, Any], now: datetime) -> list[str]:
    client = _client(settings)
    bucket = settings.backup_s3_bucket
    run = f"{PREFIX}{now:%Y-%m-%d}/{now:%H%M%S}-{secrets.token_hex(2)}/"
    names: list[str] = []
    files: list[dict[str, Any]] = []
    missing: list[str] = []
    for name, path in (
        ("archive", settings.archive_path),
        ("signals", settings.signals_db),
        ("visitors", settings.visitors_db),
    ):
        if not path:
            continue  # not configured: not expected
        if not Path(path).is_file():
            missing.append(name)  # configured but absent: the backup is incomplete
            continue
        key = f"{run}{name}.sqlite3.gz"
        # Use the database's disk volume. Neither a snapshot nor its gzip needs to fit in RAM.
        with tempfile.TemporaryDirectory(dir=Path(path).parent) as tmp:
            copy = Path(tmp) / "snapshot.sqlite3"
            compressed = Path(tmp) / "snapshot.gz"
            (backup_archive if name == "archive" else _copy_sqlite)(Path(path), copy)
            with copy.open("rb") as src, gzip.open(compressed, "wb") as dst:
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            files.append({"key": key, "bytes": compressed.stat().st_size, "sha256": _sha256(compressed)})
            with compressed.open("rb") as body:
                client.put_object(Bucket=bucket, Key=key, Body=body)
        names.append(key)
    key = f"{run}redis.json.gz"
    redis_gz = gzip.compress(json.dumps(exported, sort_keys=True).encode())
    client.put_object(Bucket=bucket, Key=key, Body=redis_gz)
    files.append({"key": key, "bytes": len(redis_gz), "sha256": hashlib.sha256(redis_gz).hexdigest()})
    names.append(key)
    if missing:
        raise BackupIncomplete(
            f"Backup {run} is incomplete: no {', '.join(missing)} database to copy. "
            "No manifest was written and old backups were kept."
        )
    manifest = {"format": FORMAT, "created_at": now.isoformat(), "files": files}
    key = f"{run}manifest.json"
    client.put_object(Bucket=bucket, Key=key, Body=json.dumps(manifest, indent=2).encode())
    names.append(key)
    # Older than the retention: deleted, now that a complete backup exists.
    cutoff = (now - timedelta(days=settings.backup_keep_days)).strftime("%Y-%m-%d")
    old = []
    for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=PREFIX):
        for item in page.get("Contents", []):
            folder = item["Key"].removeprefix(PREFIX).split("/", 1)[0]
            if folder < cutoff:
                old.append({"Key": item["Key"]})
    failed: list[str] = []
    for i in range(0, len(old), 1000):
        result = client.delete_objects(Bucket=bucket, Delete={"Objects": old[i : i + 1000]}) or {}
        failed += [f"{e.get('Key')}: {e.get('Code')}" for e in result.get("Errors", [])]
    if failed:
        raise BackupIncomplete(f"Backup {run} uploaded, but {len(failed)} old files weren't deleted: {failed[:3]}")
    return names


def _copy_sqlite(path: Path, copy: Path) -> None:
    """A consistent copy of a SQLite file, while it may be written to (no schema of its own added)."""
    with closing(sqlite3.connect(path, timeout=30)) as db, closing(sqlite3.connect(copy)) as target:
        db.backup(target)


async def back_up(settings: Settings, redis: Redis, now: datetime | None = None) -> list[str]:
    """Makes the backups and uploads them; returns the object keys written."""
    now = now or datetime.now(UTC)
    return await asyncio.to_thread(_upload, settings, await export_redis(redis), now)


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
