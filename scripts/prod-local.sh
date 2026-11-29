#!/usr/bin/env bash
# The production containers on your machine: the same images, read-only containers,
# Caddy config and settings as the droplet, built from your working tree, at
# http://localhost:8110. For a last look before deploying.
#
#   make prod-local          # build and start (or restart with your latest changes)
#   make prod-local-logs     # follow the logs
#   make prod-local-down     # stop (data is kept in Docker volumes)
#
# Settings come from .env at the repo root, like `make dev`; only the site's address
# differs (deploy/compose.local.yaml). Data lives in the Docker volumes
# compete-local-redis and compete-local-archive, separate from production.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
URL=http://localhost:8110
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"

die() { echo "prod-local: $*" >&2; exit 1; }
[ -f "$ROOT/.env" ] || die "no .env at the repo root. Copy .env.example to .env and fill in the keys."
command -v docker >/dev/null || die "Docker isn't installed (or isn't on PATH)."
docker info >/dev/null 2>&1 || die "Docker isn't running. Start Docker Desktop and try again."

cd "$ROOT"
sha="$(git rev-parse --short HEAD 2>/dev/null || echo unknown)"
[ -z "$(git status --porcelain 2>/dev/null)" ] || sha="$sha-modified"
export COMPETE_VERSION="local-$sha" COMPETE_ENV_FILE="$ROOT/.env" COMPETE_BIND=127.0.0.1 COMPETE_PORT=8110
compose() { docker compose -p compete-local -f deploy/compose.production.yaml -f deploy/compose.local.yaml "$@"; }

case "${1:-up}" in
  up)
    # The archive volume must belong to the app user (uid 10001), as on the droplet.
    docker volume create compete-local-archive >/dev/null
    docker run --rm --user 0 -v compete-local-archive:/a redis:7.4-alpine \
      sh -c 'chown 10001:10001 /a && chmod 700 /a'
    echo "prod-local: building $COMPETE_VERSION (the first build takes a few minutes)"
    compose build
    compose up -d --remove-orphans
    echo "prod-local: waiting for the health check"
    for _ in $(seq 1 45); do
      if curl -fsS "$URL/api/health" >/dev/null 2>&1; then
        echo "prod-local: running $COMPETE_VERSION at $URL"
        echo "prod-local: logs: make prod-local-logs   stop: make prod-local-down"
        exit 0
      fi
      sleep 2
    done
    compose logs --tail 60
    die "the health check didn't pass. The logs above should say why."
    ;;
  down) compose down ;;
  logs) compose logs -f --tail 100 ;;
  *) die "usage: scripts/prod-local.sh [up|down|logs]" ;;
esac
