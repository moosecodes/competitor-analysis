#!/usr/bin/env bash
# Every check CI runs on the code, locally, before you commit: backend lint, types and
# tests, frontend types, lint, tests and build. Stops at the first failure.
#
#   make check
#
# `make check-images` also builds the production images and renders a PDF inside the
# api image, like CI's image job (needs Docker; slower).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
step() { printf '\n== %s\n' "$*"; }

step "Backend: ruff, mypy, pytest"
cd "$ROOT/backend"
uv sync --quiet
uv run ruff check .
uv run ruff format --check .
uv run mypy app evals ml
uv run pytest -q
uv run python -m evals.facts check --backend-tests

step "Frontend: types, lint, tests, build"
cd "$ROOT/frontend"
[ -d node_modules ] || npm ci --no-audit --no-fund
npm run typecheck
npm run lint
npm test
npm run build

if [ "${1:-}" = "--images" ]; then
  step "Production images, and a PDF rendered inside the api image"
  cd "$ROOT"
  export COMPETE_VERSION=check COMPETE_ENV_FILE=/dev/null
  docker compose -f deploy/compose.production.yaml config --quiet
  docker compose -f deploy/compose.production.yaml build
  docker run --rm --read-only --tmpfs /tmp --user 10001 --cap-drop ALL compete-api:check python -m app.report_pdf --selftest
fi

printf '\nAll checks passed.\n'
