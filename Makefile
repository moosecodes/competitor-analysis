# The development pipeline (docs/DEVELOPMENT.md, "Local development"):
#
#   make dev            1. build it: the whole app with live reload, http://localhost:5173
#   make check          2. check it: every test and lint CI runs
#   make prod-local     3. rehearse it: the production containers, http://localhost:8110
#   then commit, tag vX.Y.Z and push: the deploy workflow ships it.
#
#   make pull-dbs       copies of production's SQLite databases in .local/db/, to look through

.PHONY: dev dev-stop check check-images prod-local prod-local-logs prod-local-down mock pull-dbs

dev:
	@scripts/dev.sh

dev-stop:
	@docker rm -f compete-dev-redis >/dev/null 2>&1 && echo "Stopped the dev Redis (its data is kept)." || true

check:
	@scripts/check.sh

check-images:
	@scripts/check.sh --images

prod-local:
	@scripts/prod-local.sh up

prod-local-logs:
	@scripts/prod-local.sh logs

prod-local-down:
	@scripts/prod-local.sh down

mock:
	@cd frontend && npm run dev:mock

pull-dbs:
	@scripts/pull-dbs.sh
