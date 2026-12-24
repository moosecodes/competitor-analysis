# The development pipeline (docs/DEVELOPMENT.md, "Local development"):
#
#   make dev            1. build it: the whole app with live reload, http://localhost:5173
#   make check          2. check it: every test and lint CI runs
#   make prod-local     3. rehearse it: the production containers, http://localhost:8110
#   then commit, tag vX.Y.Z and push: the deploy workflow ships it.
#
#   make pull-dbs       copies of production's SQLite databases in .local/db/, to look through
#   make eval-local     the report evals on this machine's Ollama, at no cost (CASES=a,b for a few)
#   make train-verifier train and evaluate the claim verifier (docs/VERIFIER.md)

.PHONY: dev dev-stop check check-images prod-local prod-local-logs prod-local-down mock pull-dbs results eval-local eval-local-baseline train-verifier

# The whole app with live reload: Redis, the API, both workers and the frontend
dev:
	@scripts/dev.sh

# Stop the dev Redis left running by make dev (its data is kept)
dev-stop:
	@docker rm -f compete-dev-redis >/dev/null 2>&1 && echo "Stopped the dev Redis (its data is kept)." || true

# Every lint, type check and test CI runs; check-images also builds the production images
check:
	@scripts/check.sh

check-images:
	@scripts/check.sh --images

# The production containers on this machine (http://localhost:8110), with local data only
prod-local:
	@scripts/prod-local.sh up

prod-local-logs:
	@scripts/prod-local.sh logs

prod-local-down:
	@scripts/prod-local.sh down

# Just the frontend, against a built-in fake API: no backend, Redis or API keys
mock:
	@cd frontend && npm run dev:mock

# Copies of production's SQLite databases in .local/db/, to look through
pull-dbs:
	@scripts/pull-dbs.sh

# The results history (docs/RESULTS.md): merge an export from Admin → Server tasks → Export
# results history, if one is in the repo root, then rewrite RESULTS.md's tables and the chart,
# and every figure the docs quote (docs/facts.json: test counts, cases, baseline, production).
# A merge that fails stops here, keeps its export and leaves the docs as they were.
results:
	@set -e; cd backend; \
	for f in ../results-history*.zip; do \
	  [ -f "$$f" ] || continue; \
	  uv run python -m evals.history merge "$$f" || { echo "Merging $$f failed: kept it, and RESULTS.md wasn't rewritten." >&2; exit 1; }; \
	  rm "$$f"; \
	done; \
	uv run python -m evals.history render; \
	uv run python -m evals.facts write

# The report evals on this machine's Ollama, at no cost (scripts/eval-local.sh), on .env's models
# when .env points at Ollama (else gpt-oss writes and checks, Qwen3 judges). eval-local compares
# with evals/baseline.local.json (CASES=a,b for a few cases); eval-local-baseline runs every case
# and writes it. The OpenAI baseline is untouched.
eval-local:
	@scripts/eval-local.sh run "$(CASES)"

eval-local-baseline:
	@scripts/eval-local.sh baseline

# Train and evaluate the claim verifier (docs/VERIFIER.md) on a dataset built by
# `python -m evals.dataset export` (backend/ml/data/claims); GOLD=path adds the hand-labelled
# gold set; CONFIG=ml/configs/smoke.json runs the code end to end with a tiny random model.
train-verifier:
	@cd backend && uv run --group ml python -m ml.train --data ml/data/claims \
		--config $(or $(CONFIG),ml/configs/verifier.json) $(if $(GOLD),--gold $(GOLD))
