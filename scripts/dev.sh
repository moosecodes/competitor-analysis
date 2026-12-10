#!/usr/bin/env bash
# The whole app on your machine, with live reload: Redis (in Docker), the API, the worker,
# the signals worker, the rivals worker and the frontend, in one terminal. Ctrl-C stops them
# all; Redis keeps its data for next time.
#
#   make dev            # or: scripts/dev.sh
#   open http://localhost:5173
#
# Settings come from .env at the repo root (copy .env.example). Real API keys are used:
# generating a report costs real OpenAI and Tavily credits, and with RESEND_API_KEY set,
# real emails go out. Local data (Redis, the report archive) is separate from production.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
REDIS_CONTAINER=compete-dev-redis
REDIS_PORT=6380          # not 6379, so it can't collide with another Redis on this machine
LOCAL="$ROOT/.local"     # gitignored: the local report archive

export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"  # Docker Desktop and Homebrew, if the shell lacks them

die() { echo "dev: $*" >&2; exit 1; }
[ -f "$ROOT/.env" ] || die "no .env at the repo root. Copy .env.example to .env and fill in the keys."
command -v docker >/dev/null || die "Docker isn't installed (or isn't on PATH)."
docker info >/dev/null 2>&1 || die "Docker isn't running. Start Docker Desktop and try again."
command -v uv >/dev/null || die "uv isn't installed: https://docs.astral.sh/uv/"
command -v npm >/dev/null || die "Node.js isn't installed."
for port in 8000 5173; do
  if lsof -iTCP:"$port" -sTCP:LISTEN -n -P >/dev/null 2>&1; then
    die "port $port is already in use. Is the app already running in another terminal?"
  fi
done

# ---------------------------------------------------------------- Redis
if ! grep -qx "$REDIS_CONTAINER" <<<"$(docker ps --format '{{.Names}}')"; then
  if grep -qx "$REDIS_CONTAINER" <<<"$(docker ps -a --format '{{.Names}}')"; then
    docker start "$REDIS_CONTAINER" >/dev/null
  else
    docker run -d --name "$REDIS_CONTAINER" -p "127.0.0.1:$REDIS_PORT:6379" \
      -v compete-dev-redis:/data redis:7.4-alpine redis-server --appendonly yes >/dev/null
  fi
fi
echo "dev: Redis on localhost:$REDIS_PORT (container $REDIS_CONTAINER)"

# ---------------------------------------------------------------- dependencies
(cd "$ROOT/backend" && uv sync --quiet)
[ -d "$ROOT/frontend/node_modules" ] || (cd "$ROOT/frontend" && npm install --no-audit --no-fund)
mkdir -p "$LOCAL"

# These override .env for local runs only.
export REDIS_URL="redis://localhost:$REDIS_PORT/0"
export ARCHIVE_PATH="$LOCAL/archive.sqlite3"
export APP_VERSION="dev"

# ---------------------------------------------------------------- run
# Each process's output is prefixed with its name. Ctrl-C (or any of them exiting) stops all.
pids=()
run() {
  local name="$1" dir="$2"; shift 2
  (cd "$dir" && exec "$@") > >(sed -u "s/^/[$name] /") 2>&1 &
  pids+=("$!")
}
stop() {
  trap - INT TERM EXIT
  echo; echo "dev: stopping (Redis keeps running; 'make dev-stop' stops it too)"
  kill "${pids[@]}" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap stop INT TERM EXIT

run api "$ROOT/backend" uv run uvicorn app.main:app --reload --port 8000
run worker "$ROOT/backend" uv run arq app.worker.WorkerSettings --watch app
run signals "$ROOT/backend" uv run arq app.signals.worker.SignalsWorkerSettings --watch app
run rivals "$ROOT/backend" uv run arq app.worker.RivalsWorkerSettings --watch app
run web "$ROOT/frontend" npm run dev -- --port 5173 --strictPort

grep -qE '^(GOOGLE_CLIENT_ID|RESEND_API_KEY)=.+' "$ROOT/.env" \
  || echo "dev: note: no Google sign-in or email accounts in .env, so the local app is open (no sign-in)."
grep -qE '^ADMIN_EMAILS=.+' "$ROOT/.env" \
  || echo "dev: note: no ADMIN_EMAILS in .env, so no one can open the admin panel locally."
echo "dev: open http://localhost:5173 (API docs: http://localhost:8000/api/docs). Ctrl-C to stop."

# Stop everything if any one of them exits (a crash shouldn't leave a half-running app).
# (A polling loop rather than `wait -n`, which macOS's bash 3.2 doesn't have.)
while :; do
  for pid in "${pids[@]}"; do
    if ! kill -0 "$pid" 2>/dev/null; then
      echo "dev: a process exited; stopping the rest."
      exit 1
    fi
  done
  sleep 1
done
