#!/usr/bin/env bash
# Copies of production's SQLite databases on your machine, to look through (read-only on the
# server: nothing there is changed).
#
#   make pull-dbs        # or: scripts/pull-dbs.sh
#
# Saves .local/db/reports.sqlite3 (every report version: app/archive.py) and
# .local/db/signals.sqlite3 (tracked companies, snapshots, signals: app/signals/store.py).
# Each is copied with SQLite's backup API inside the worker container (so the copy is
# consistent even while the workers write) and streamed back over SSH. Then open one:
#
#   sqlite3 .local/db/signals.sqlite3        # .tables, then SELECT …
#   open -a "DB Browser for SQLite" .local/db/reports.sqlite3
#
# These hold real people's data (who created which report, their email addresses in signals'
# subscriptions): .local/ is never committed. Delete the copies when you're done.
# DEPLOY_HOST picks the server (default: the SSH alias yesterbox, as deploy/deploy.sh).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HOST="${DEPLOY_HOST:-yesterbox}"
OUT="$ROOT/.local/db"
DBS=(reports signals)

mkdir -p "$OUT"
chmod 700 "$ROOT/.local" "$OUT"

for db in "${DBS[@]}"; do
  echo "pull-dbs: $db.sqlite3"
  # In the worker: a consistent copy into its /tmp (memory), streamed back over SSH and removed.
  # Nothing is written on the server's disk. $db is meant to expand here, on this machine.
  # shellcheck disable=SC2029
  ssh "$HOST" "docker exec compete-worker-1 sh -c '
    python -c \"import sqlite3
src = sqlite3.connect(\\\"file:/data/archive/$db.sqlite3?mode=ro\\\", uri=True)
dst = sqlite3.connect(\\\"/tmp/pull-$db.sqlite3\\\")
src.backup(dst); dst.close(); src.close()\" &&
    cat /tmp/pull-$db.sqlite3; status=\$?; rm -f /tmp/pull-$db.sqlite3; exit \$status'" > "$OUT/$db.sqlite3.part"
  mv "$OUT/$db.sqlite3.part" "$OUT/$db.sqlite3"
  chmod 600 "$OUT/$db.sqlite3"
done

echo
for db in "${DBS[@]}"; do
  size=$(du -h "$OUT/$db.sqlite3" | cut -f1)
  if command -v sqlite3 >/dev/null; then
    tables=$(sqlite3 "$OUT/$db.sqlite3" "SELECT group_concat(name, ', ') FROM sqlite_master WHERE type = 'table'")
    echo "pull-dbs: .local/db/$db.sqlite3 ($size): $tables"
  else
    echo "pull-dbs: .local/db/$db.sqlite3 ($size)"
  fi
done
echo "pull-dbs: open one with: sqlite3 .local/db/signals.sqlite3   (real people's data: delete when done)"
