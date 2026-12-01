# Compete: multi-agent competitor analysis

Name a company. AI agents plan the research, search the live web, check their own
gaps, and write a cited competitor analysis that scores the company against its rivals on
six dimensions. A fact-checker then checks every cited claim against its source: the writer
corrects what isn't backed, and anything still unsupported is removed. It takes about a
minute and a half and costs about $0.35.

**Live demo: [compete.moosecodes.net](https://compete.moosecodes.net)**. Make a free
account (Google or email) to run your own reports; the sample reports open without one:
click **"Or read a sample"** under **Get Started**.

![Typing a company, watching the agents work, and reading the finished report](docs/images/demo.gif)

<sub>Recorded against the frontend's mock API (a fictional company), so it runs without API keys. The stills below are a real report.</sub>

| Head-to-head positioning | Cited company profiles |
|---|---|
| ![Radar chart of NVIDIA against Broadcom on six dimensions, with every company ranked by average score](docs/images/positioning.png) | ![Company profiles with strengths, weaknesses and numbered citations](docs/images/companies.png) |

## Plans, billing and accounts

Anyone can sign up with Google or an email address. Accounts are on **Starter** (2 free reports in total, not a month, each showing the target and its 2 closest
rivals, without risks or recommendations), **Pro** ($29/month through Stripe: 30
reports with every rival, risks and recommendations, the public API, and up to 5 companies re-researched monthly with "what changed"
emails), or **Team**/**Enterprise** (set up by hand). The Account page shows the plan and
this month's usage, opens Stripe's billing portal, lists watched companies, and deletes the
account. Any report can be shared with a public, read-only link that opens without an account
(and can be stopped). Every report is kept in a permanent archive with a per-user version history, and
backed up nightly off-server. Terms and privacy pages describe what's kept and where.

## Run it locally

```bash
cp .env.example .env    # add your OpenAI and Tavily keys
make dev                # the whole app with live reload: http://localhost:5173, code "local"
```

`make check` runs what CI runs, and `make prod-local` runs the production containers at
http://localhost:8110. Details in [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md).

## What it does

- **Plans** the research: confirms the company is real, finds its sector and 3–5 rivals (or takes the ones the user chose), and suggests searches.
- **Researches** with one agent per company, all in parallel: each researcher chooses its own searches through Tavily (and can read a company's own website), reads the results, searches again for what's missing, and stops when it has enough. Budgets: 6 searches for the target, 4 per rival, 24 per report.
- **Drafts** the report: retrieves the passages each researcher relied on most, then the most relevant for each section, from a vector store built for that run only, and writes structured output with numbered citations.
- **Fact-checks** it: a checker agent judges every cited claim against the passages it cites; the writer corrects what isn't backed, and anything still unsupported is removed.

The report has a summary, key findings, a radar chart and ranking of every company, a
dimension-by-dimension chart and score matrix, company
profiles, a SWOT, risks, recommendations and every source. Each claim links to the passage
it came from. Progress streams to the browser as each step runs. Signed-in users also get
each report they run as a PDF by email, rendered on the server with the same charts.
Every version of every report is also kept in a permanent archive, so how companies and
their rivals change over time can be studied later.

**Measured on test reports** (NVIDIA, Stripe and Spotify, 30 November 2026): about 86 s
from start to finish, 22 searches, 34 sources cited, 4 rivals profiled, and every point backed
by a cited source that the fact-checker checked.

## Architecture

```mermaid
flowchart LR
    subgraph Browser
        UI[React app]
    end
    subgraph Droplet["DigitalOcean droplet (Docker Compose)"]
        Web[Caddy<br/>static build + /api proxy]
        API[FastAPI]
        Worker[arq worker<br/>LangGraph pipeline]
        Redis[(Redis<br/>queue · cache · event streams)]
    end
    UI -- "POST /api/reports" --> Web --> API
    API -- enqueue --> Redis
    Redis -- job --> Worker
    Worker -- progress events --> Redis
    API -- "SSE: /api/jobs/:id/events" --> UI
    Worker --> OpenAI[(OpenAI)]
    Worker --> Tavily[(Tavily search)]
```

```mermaid
flowchart LR
    START((start)) --> Plan
    Plan -- "not a real company" --> END((end))
    Plan --> T[Researcher: the company]
    Plan --> R1[Researcher: rival 1]
    Plan --> R2[Researcher: rival 2…4]
    T --> Draft
    R1 --> Draft
    R2 --> Draft
    Draft -- "fewer than 2 rivals: retry once" --> Draft
    Draft --> Check[Fact-check]
    Check -- "unsupported claims: fix once" --> Check
    Check --> END
```

Each researcher loops on its own (search, read, decide what's missing, search again) until it
calls Finish or its budget runs out. `PIPELINE=v1` switches back to the earlier design: the
planner's searches, a review agent and a second round of searches.

- **The API never runs the pipeline.** It enqueues a job, and an arq worker runs it. Progress goes into a Redis stream, and the API relays it as server-sent events. A dropped connection resumes from its `Last-Event-ID`.
- **Each run gets its own in-memory vector store,** so evidence about one company can never leak into another company's report.
- **Citations are checked in code.** The model cites passage IDs. Unknown IDs are dropped, and the rest are renumbered in reading order, so every number on the page points to a real source.
- **Reports are cached for 7 days** and shared: asking for a company someone already researched returns instantly and costs nothing.

The design decisions and trade-offs are in **[docs/DESIGN.md](docs/DESIGN.md)**.

## Stack

| | |
|---|---|
| Agents and RAG | LangGraph, LangChain, OpenAI (`gpt-6-luna`, `text-embedding-3-small`), Tavily |
| Backend | Python 3.13, FastAPI, arq, Redis, Pydantic, uv |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS 4, React Router; SVG charts written from scratch, no chart library |
| Auth | Google sign-in (OAuth with PKCE) or email-and-password accounts (Argon2id, email confirmation and reset via Resend), in a signed `HttpOnly` cookie; an admin panel for the accounts in `ADMIN_EMAILS` |
| Infrastructure | Docker Compose, Caddy, GitHub Actions (CI on every push, deploy on version tags) |
| Quality | pytest with a fake LLM, fake search and fakeredis; Vitest and Testing Library; ruff, mypy, ESLint |

## Built for real use

- **Cost and abuse limits:** 3 reports per IP per hour, 30 per day across the site, 2 jobs at a time, and a 5-minute timeout. Duplicate requests for a company that's already running join the same job.
- **Public REST API:** versioned under `/api/v1`, with API keys (stored hashed, shown once, per-key rate limits), an OpenAPI spec, and [docs](https://compete.moosecodes.net/docs) with curl, Python and JavaScript examples.
- **Private reports:** each account sees only its own reports. Someone else's report returns 404, the same as a missing one. The admin can make any report a public sample.
- **Hardened deploy:** every container is read-only, drops all Linux capabilities and has a memory limit. Redis sits on an internal network with no internet access. A Content Security Policy is set. CI deploys with an SSH key that can run exactly one command.
- **Accessible, both themes:** full keyboard support, reduced-motion support, and separately chosen light and dark colours. The charts have text equivalents.

![The landing page in dark mode](docs/images/landing-dark.png)

## Run it locally

No API keys needed for the frontend alone:

```bash
cd frontend && npm install && npm run dev:mock    # http://localhost:5173; admin@compete.example / correct horse battery
```

To run the full stack, you need OpenAI and Tavily keys:

```bash
cp .env.example .env                                # add OPENAI_API_KEY and TAVILY_API_KEY
docker run -d -p 127.0.0.1:6379:6379 redis:7.4-alpine
cd backend && uv sync
uv run arq app.worker.WorkerSettings                # terminal 1
uv run uvicorn app.main:app --port 8000             # terminal 2
cd ../frontend && npm run dev                       # terminal 3, http://localhost:5173

# or a single report, no Redis needed:
cd backend && uv run python -m app.cli NVIDIA --out nvidia.json
```

**Docs:** [DEVELOPMENT.md](docs/DEVELOPMENT.md) covers the API, settings, accounts and
checks. [DEPLOYMENT.md](docs/DEPLOYMENT.md) covers the droplet, CI/CD and rollbacks.

## Tests

```bash
cd backend && uv run pytest && uv run ruff check . && uv run mypy app
cd frontend && npm run typecheck && npm run lint && npm test
```

The backend tests use a fake LLM, fake search and an in-memory Redis, so they need no
network or API keys. CI also checks the deploy scripts and builds both Docker images.

## Origins

This started as a course notebook ([`notebooks/Multi_Agent_RAG.ipynb`](notebooks/Multi_Agent_RAG.ipynb)):
a straight-line LangGraph pipeline of question generation, search, ChromaDB and a draft.
This repo turns it into a deployed service: a self-review loop, per-run retrieval,
citations checked in code, a job queue with live progress, accounts and access control, and
a tested CI/CD pipeline. [docs/DESIGN.md](docs/DESIGN.md) explains each change.

## Licence

Proprietary: all rights reserved. See [LICENSE](LICENSE). No permission is granted to use,
copy or redistribute this code.
