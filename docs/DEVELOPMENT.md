# Development

## Setup

```bash
cp .env.example .env          # fill in OPENAI_API_KEY and TAVILY_API_KEY
cd backend
uv sync
```

## Run the pipeline once (no Redis needed)

```bash
uv run python -m app.cli NVIDIA --out reports/nvidia.json
```

Progress prints to stderr, followed by sources cited, research rounds, time
taken and token usage.

## Run the service locally

```bash
docker run -d --name compete-redis -p 127.0.0.1:6379:6379 redis:7.4-alpine
uv run arq app.worker.WorkerSettings --watch app       # terminal 1
uv run uvicorn app.main:app --reload --port 8000        # terminal 2
```

Then:

```bash
curl -s localhost:8000/api/health
curl -s -X POST localhost:8000/api/reports -H 'Content-Type: application/json' -d '{"company":"NVIDIA"}'
curl -N localhost:8000/api/jobs/<job_id>/events          # live progress (SSE)
curl -s localhost:8000/api/reports/nvidia | jq .headline
```

Interactive API docs: http://localhost:8000/api/docs

## API

| Method | Path | Result |
|---|---|---|
| `GET` | `/api/health` | `200 {"status":"ok"}` when Redis and the worker are up, else `503` |
| `GET` | `/api/reports` | `{featured: [...], recent: [...]}` report summaries |
| `GET` | `/api/reports/{slug}` | Full report JSON, or `404` |
| `POST` | `/api/reports` `{company, refresh?}` | `200 {status:"ready", slug}` if cached, `202 {status:"queued", job_id}` otherwise, `429` with `Retry-After` when rate limited |
| `GET` | `/api/jobs/{id}` | Job status: `queued`, `running`, `done` (with `slug`) or `failed` (with `error`) |
| `GET` | `/api/jobs/{id}/events` | SSE stream: `progress` events, then one `done {slug}` or `failed {message, kind}`. Replays from the start; send `Last-Event-ID` to resume |

`refresh: true` regenerates a cached report only once it's older than
`REFRESH_AFTER_HOURS` (default 24). Submitting a company that's already being
generated returns the same job instead of starting another one.

## Limits

All in `.env` / the production secrets file:

| Setting | Default | Meaning |
|---|---|---|
| `REPORTS_PER_IP_PER_HOUR` | 3 | New reports one client can start per hour |
| `REPORTS_PER_DAY` | 30 | New reports per day across everyone (the cost cap) |
| `MAX_CONCURRENT_JOBS` | 2 | Reports the worker generates at once |
| `JOB_TIMEOUT_SECONDS` | 300 | A report that takes longer is failed |
| `REPORT_TTL_HOURS` | 168 | How long a cached report is kept (featured ones never expire) |

Cached reports are free and never count against the limits.

## Featured reports

Featured reports appear on the home page and never expire. On the droplet:

```bash
cd /opt/compete/current
sudo docker compose -f deploy/compose.production.yaml exec worker python -m app.cli NVIDIA --publish --featured
```

Each one is a full pipeline run, so it counts toward your OpenAI and Tavily
usage but not toward the site's rate limits.

## Checks

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy app
cd .. && deploy/tests/remote-deploy.test.sh          # needs Docker
```

The tests use a fake LLM, fake search and fakeredis, so they never touch the
network or need API keys.
