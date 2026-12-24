#!/usr/bin/env bash
# Copies of production's SQLite databases on your machine, to look through (source databases are opened read-only).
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
  # Stream a consistent copy from the database volume and clean up on failure.
  # shellcheck disable=SC2029
  ssh "$HOST" "docker exec -i compete-worker-1 python - $db" > "$OUT/$db.sqlite3.part" <<'PYTHON'
import shutil, sqlite3, sys, tempfile
from contextlib import closing
from pathlib import Path
root = Path("/data/archive")
with tempfile.TemporaryDirectory(dir=root) as tmp:
    path = Path(tmp) / "snapshot.sqlite3"
    with closing(sqlite3.connect(f"file:{root}/{sys.argv[1]}.sqlite3?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(path)) as dst:
            src.backup(dst)
    with path.open("rb") as snapshot:
        shutil.copyfileobj(snapshot, sys.stdout.buffer)
PYTHON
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
