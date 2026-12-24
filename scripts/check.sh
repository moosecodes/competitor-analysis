#!/usr/bin/env bash
# Every check CI runs (.github/workflows/ci.yml), locally, before you commit, the same way:
# backend lint, types, tests and the docs' figures; frontend types, lint, tests (and the
# documented test count) and build; the deploy scripts' shellcheck and harnesses. Installs are
# locked, as in CI: uv.lock's exact versions, and a fresh `npm ci` whenever package-lock.json
# has changed since node_modules was installed. Stops at the first failure.
#
#   make check
#
# `make check-images` also validates the Caddy files and the compose file, builds the
# production images and renders a PDF inside the api image, like CI's image job (needs Docker;
# slower).
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
export PATH="/usr/local/bin:/opt/homebrew/bin:$PATH"
step() { printf '\n== %s\n' "$*"; }

step "Backend: ruff, mypy, pytest, the docs' figures"
cd "$ROOT/backend"
uv sync --quiet --frozen # exactly uv.lock's versions, as CI installs them
uv run ruff check .
uv run ruff format --check .
uv run mypy app evals ml
uv run pytest -q
uv run python -m evals.facts check --backend-tests

step "Frontend: types, lint, tests (and their documented count), build"
cd "$ROOT/frontend"
# npm writes node_modules/.package-lock.json on install: older than the lockfile means stale.
if [ ! -f node_modules/.package-lock.json ] || [ package-lock.json -nt node_modules/.package-lock.json ]; then
  npm ci --no-audit --no-fund
fi
npm run typecheck
npm run lint
report_dir="$(mktemp -d)"
trap 'rm -rf "$report_dir"' EXIT
report="$report_dir/vitest.json" # .json: node's require reads it as JSON
npm test -- --reporter=default --reporter=json --outputFile="$report"
ran=$(node -p "require('$report').numPassedTests")
documented=$(node -p 'require("../docs/facts.json").frontend_tests')
if [ "$ran" != "$documented" ]; then
  echo "$ran frontend tests pass, but docs/facts.json says $documented: run make results and commit" >&2
  exit 1
fi
npm run build

step "Deploy scripts: shellcheck, harnesses"
cd "$ROOT"
if command -v shellcheck >/dev/null; then
  shellcheck scripts/*.sh deploy/deploy.sh deploy/remote-deploy.sh deploy/ci/compete-ci-deploy \
    deploy/ci/install-ci-access.sh deploy/ci/remote-install-ci.sh deploy/tests/*.sh
else
  echo "shellcheck isn't installed (brew install shellcheck): CI runs it, so this check was skipped here." >&2
fi
# The harnesses run the scripts in a throwaway container: they need Docker.
if docker info >/dev/null 2>&1; then
  deploy/tests/remote-deploy.test.sh
  deploy/tests/ci-deploy.test.sh
else
  echo "Docker isn't running: CI runs the deploy harnesses, so they were skipped here." >&2
fi

if [ "${1:-}" = "--images" ]; then
  step "Caddy and compose files, production images, and a PDF rendered inside the api image"
  cd "$ROOT"
  export COMPETE_VERSION=check COMPETE_ENV_FILE=/dev/null
  docker run --rm -v "$PWD/deploy:/cfg:ro" caddy:2-alpine sh -c '
    caddy validate --adapter caddyfile --config /cfg/Caddyfile &&
    caddy validate --adapter caddyfile --config /cfg/compete.caddy'
  docker compose -f deploy/compose.production.yaml config --quiet
  docker compose -f deploy/compose.production.yaml build
  docker run --rm --read-only --tmpfs /tmp --user 10001 --cap-drop ALL compete-api:check python -m app.report_pdf --selftest
fi

printf '\nAll checks passed.\n'
