# Compete: multi-agent competitor analysis

Give it a company's website. A team of AI agents researches the company and its rivals on
the live web, in parallel, and writes a competitor analysis that scores every company on
six dimensions. A fact-checker then checks every cited claim against its source: claims
that aren't backed are corrected or removed. About a minute and a half, about $0.43 a
report.

**Live: [compete.moosecodes.net](https://compete.moosecodes.net)**. The sample reports
open without an account (**Read a Sample Report** on the landing page); a free account
(Google or email) runs your own.

![Typing a company, watching the agents work, and reading the finished report](docs/images/demo.gif)

<sub>Recorded against the frontend's mock API (a fictional company), so it runs without API keys. The stills below are a real report.</sub>

| Head-to-head positioning | Cited company profiles |
|---|---|
| ![Radar chart of Anthropic against Google DeepMind on six dimensions, with every company ranked by average score](docs/images/positioning.png) | ![Company profiles with strengths, weaknesses and numbered citations](docs/images/companies.png) |

## Results

From every report the live site has produced (16 reports, 796 cited claims, 1–3 Dec 2026)
and the eval suite:

| | |
|---|---|
| **85%** of cited claims backed by their sources as first written | The fact-checker corrected another **11%** and removed **4%**; all 796 were checked ([live figures](https://compete.moosecodes.net/quality)) |
| **95%** of final claims supported, by an independent judge | A second model re-checks a sample of each eval report's claims against the passages they cite ([`evals/baseline.json`](backend/evals/baseline.json)) |
| **≈ 98 s** and **≈ $0.43** a report | 5 researcher agents in parallel, 21 web searches, 29 sources cited |

**The design decision that shaped the rest:** web search costs about 20 times as much as every
LLM call in a report put together, so the pipeline budgets *searches*, not tokens: each
researcher gets a search budget, reports are cached and shared for 7 days, and rate limits
guard the expensive part ([DESIGN.md, section 6](docs/DESIGN.md#6-cost)).

## At a glance

| | |
|---|---|
| **What it is** | A deployed SaaS product: accounts, teams, plans and Stripe billing, a public REST API, an admin panel with every report and who made it, performance metrics and server tasks, nightly backups |
| **The AI** | A LangGraph pipeline with four kinds of agent: a planner, one tool-using researcher per company running in parallel, a writer with retrieval over that run's evidence, and a fact-checker that corrects or removes unsupported claims |
| **Measured** | Across all 16 production reports (1–3 Dec 2026): 98 s end to end on average, 21 web searches, 29 sources cited (285 domains in all), 3.9 rivals profiled, every point cited and fact-checked |
| **Built with** | Python 3.13, FastAPI, arq, Redis, LangGraph, OpenAI, Tavily · React 19, TypeScript, Tailwind 4 · Docker, Caddy, GitHub Actions on a DigitalOcean droplet |
| **Quality** | 400+ backend and 160 frontend tests on every push (92% backend line coverage), with no API keys (fake LLM, fake search, in-memory Redis); an eval suite, run from the admin panel, runs the real pipeline on saved evidence and catches a drop in report quality; every new report is re-checked by an independent judge, charted on the admin panel; a public [accuracy page](https://compete.moosecodes.net/quality) with live fact-check figures |

## How it works

```mermaid
flowchart LR
    subgraph Browser
        UI["React app"]
    end
    subgraph Droplet["DigitalOcean droplet · Docker Compose"]
        Web["Caddy<br/>static build + /api proxy"]
        API["FastAPI<br/>never runs the pipeline"]
        Worker["arq worker<br/>LangGraph agents"]
        Redis[("Redis<br/>queue · cache · progress streams")]
        Archive[("SQLite archive<br/>every report version")]
    end
    UI -- "POST /api/reports" --> Web --> API
    API -- "enqueue" --> Redis
    Redis -- "job" --> Worker
    Worker -- "progress events" --> Redis
    API -- "live progress (server-sent events)" --> UI
    Worker --> Archive
    Worker --> OpenAI[("OpenAI")]
    Worker --> Tavily[("Tavily search")]
```

```mermaid
flowchart LR
    plan["Planner<br/>reads the company's website,<br/>names its sector and rivals"]
    plan --> t["Researcher: the company"]
    plan --> r1["Researcher: rival 1"]
    plan --> r2["Researcher: rivals 2-4"]
    t & r1 & r2 --> draft["Writer<br/>scores, SWOT, risks,<br/>recommendations, citations"]
    draft --> check["Fact-checker<br/>every cited claim<br/>against its source"]
    check -- "not backed: corrected once, else removed" --> report(["Report + PDF"])
```

**[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has nine diagrams**: the system and its
external services, what runs where, one report from click to PDF, the agents, inside a
researcher, the fact-check, who sees what, where data lives, and the CI/CD pipeline.

## Engineering highlights

- **Real agents, with budgets enforced in code.** Each researcher chooses its own searches,
  reads the results, decides what's missing and stops when it has enough. Search costs
  about 20 times as much as the LLM calls, so every search is checked against the
  researcher's budget and a report-wide ceiling before it runs, and repeats are refused.
- **Structured sources beside the web.** Researchers can also look up SEC filings (revenue,
  income, 8-K events), a pricing page's history in the Internet Archive, public job boards,
  recent news, App Store reviews, research papers (OpenAlex) and GitHub activity. They're
  authoritative and cited like any page, filling the dimensions the web covers worst:
  finances, pricing power, strategy and customer sentiment. Their figures also get a section
  of their own, **By the Numbers**, copied straight from the source rather than written by the
  model, and the source list marks them as primary data. Dated articles from the last three
  months get theirs too: **In the News**.
- **Claims are verified, not trusted.** Citations are checked in code (unknown passage IDs
  dropped, the rest renumbered), then a fact-checker judges each claim against the exact
  passages it cites. The report says how many claims were backed, corrected and removed.
- **Evidence can't leak between reports.** Each run builds its own in-memory vector store,
  and the writer gets pointers to the researchers' best passages, not their summaries, so
  nothing written from a short excerpt reaches the report unchecked.
- **Long jobs, responsive UI.** The API only enqueues; a worker runs the pipeline and
  streams progress through Redis to the browser as server-sent events, resumable after a
  dropped connection. Two people asking for the same company share one run.
- **Built to be operated.** Plans are applied when a report is read, so one cached report
  serves every plan and upgrades take effect instantly. Failed runs give the report back
  and say which step and service failed. Nightly off-server backups, a permanent archive of
  every version, and a health check that fails a deploy whose worker can't start.
- **Quality is measured, not assumed.** An eval suite replays saved evidence through the
  real pipeline and fails on a drop against a baseline; on live traffic, an independent judge
  re-checks a sample of every new report's claims. Both are charted on the admin panel's
  Performance screen, next to run times, tokens and failures by step and service; the
  admin's Server tasks run backups and evals from buttons, with progress bars.
- **Hardened.** Read-only containers with no Linux capabilities, Redis on a network with no
  internet, a Content Security Policy, hashed API keys, Argon2id passwords with
  breached-password checks, and a CI deploy key that can run exactly one command.

The decisions and their trade-offs are in **[docs/DESIGN.md](docs/DESIGN.md)**.

## What's in a report

The company at a glance (CEO, founding, headquarters, stock listing and market value, revenue
and employees, from Wikidata, with the opening of its Wikipedia article); a summary and key
findings; a radar chart, ranking and score matrix of every company on six
dimensions, with the reason for every score written out; company profiles with strengths and weaknesses; a SWOT; risks;
recommendations; and every source, each claim linked to the passage it came from. It's
downloadable as a PDF (rendered on the server, with the same charts) and emailed to the
person who ran it.

**Around the report:**

- **Ask the report:** follow-up questions answered only from the report's own sources, each
  sentence cited and fact-checked, so it can't wander off into the model's memory.
- **Battlecards (Pro and up):** a one-page sales card for each rival (why we win, why they
  win, pricing, objections and answers), cited and fact-checked. They're made as soon as the
  report is, so they open at once, and each is a page of the report's PDF as well as its own.
- **Change over time:** each report shows its score trend and what moved since the last
  version; watched companies are re-researched weekly or monthly, with alerts by email and Slack.
- **Signals (Pro and up):** track any company a report profiles, and its public sources are
  checked every day: SEC filings, its job board, its App Store app, GitHub, news, and weekly its
  pricing page and research. What changed (a new 8-K, hiring up 40%, a price change, a new app
  version) shows on the Signals page with its evidence, a significance from 1 to 5 and why it
  matters (written by the model, checked against the evidence in code), on the report's Recent
  Signals, in Slack for the big ones and in a weekly digest. A regenerated report shows what
  changed since its last version, and a Critical signal brings a watch's next run forward. Noise
  is measured: 👍/👎 on each signal, and a signals eval set (precision, recall, scoring, and a
  judge on every "why"). Checks run on their own worker, so they never slow a report. See
  [the plan](docs/PLAN-signals.md).
- **Find the company by name or website:** type "Sony" and pick Sony Group (sony.com) from the
  matches, or type the website straight away.
- **Choose the competitors** by name or website, or let the AI pick them. A report on chosen rivals gets its
  own address (`nvidia-vs-amd-intel`) and never replaces the company's usual report.
- **Share** any report with a public, read-only link that opens without an account, and
  stop sharing it at any time.
- **Version history** of every report you've run, from the permanent archive.
- **Public REST API** under `/api/v1` with API keys, an OpenAPI spec and
  [docs](https://compete.moosecodes.net/docs) with curl, Python and JavaScript examples.

## Plans

| Plan | New reports | What a report shows | Questions a month | Also |
|---|---|---|---|---|
| **Starter** (free) | 2 in total | The company and its 2 closest rivals; the SWOT, risks, recommendations and sources are shown as "Upgrade to Pro" | 10 | PDFs, history, share links |
| **Pro** ($39/month or $384/year, Stripe) | 30 a month | Every rival (up to 4), the SWOT, risks, recommendations and sources | 300 | Battlecards, API, 5 watched companies |
| **Team** ($149/month or $1,488/year, Stripe) | 150 a month for the team | As Pro | 3,000 | As Pro, with 25 watches and up to 10 people sharing one plan, one allowance and each other's reports; usage by person with CSV |
| **Enterprise** | No limit | Up to 8 chosen rivals | No limit | As Team, with 100 watches, up to 100 people, team admins, and limits set per agreement (custom terms) |

Reports are researched once per company and cached for 7 days, so asking for a company
someone already researched is instant and doesn't count. Cost limits sit on top: 3 new
reports per IP per hour, 30 a day site-wide, 2 running at once, a 5-minute timeout.

## Cost

What one report costs to run, from the token and search counts of recent production reports
(4 rivals, `gpt-6-luna`), at each service's pay-as-you-go price:

| Service | Per report | Cost |
|---|---|---|
| Tavily web search | 22 advanced searches × 2 credits × $0.008 | ≈ $0.35 |
| Tavily news search | ~5 news lookups (one a researcher) × 1 credit × $0.008 | ≈ $0.04 |
| SEC, Internet Archive, job boards, App Store, OpenAlex, GitHub | the other structured lookups: free public APIs | $0 |
| OpenAI `gpt-6-luna`: the report | planner, 5 researchers, writer, fact-check: ~108k input, ~13k output tokens ($0.10 / $0.50 per million) | ≈ $0.017 |
| OpenAI `gpt-6-luna`: battlecards (Pro and up) | 4 cards, each written and fact-checked: ~25k input, ~3k output tokens a card | ≈ $0.016 |
| OpenAI `gpt-6-luna`: quality check | an independent re-check of a sample of claims, afterwards | ≈ $0.005–0.01 |
| OpenAI `text-embedding-3-small` | the passages the writer and battlecards retrieve from | ≈ $0.002 |
| Resend, Wikidata, Wikipedia | the PDF email, the company facts | ≈ $0 |
| Droplet | a share of $24 a month, with 3 other apps | under a cent |
| **Total** | | **≈ $0.43** (≈ $0.41 on Starter, which gets no battlecards) |

Search is about 90% of it (≈ 49 Tavily credits a report: 44 for web search, 5 for news), so
it's what the limits guard: fewer rivals means fewer searches and news lookups (2 rivals: 14
searches and 3 news lookups, ≈ $0.25), a cached report costs nothing to open again, and a
Tavily monthly plan ($0.005–0.0075 a credit) brings search down to $0.25–0.37. A free copy
(Starter) shows no sources, but the lookups ran all the same, so it costs the same to make. Questions about a
report are a fraction of a cent each. More on the trade-offs in
[DESIGN.md, section 6](docs/DESIGN.md#6-cost).

## Stack

| | |
|---|---|
| Agents and RAG | LangGraph, LangChain, OpenAI (`gpt-6-luna`, `text-embedding-3-small`), Tavily |
| Backend | Python 3.13, FastAPI, arq, Redis, Pydantic, SQLite, WeasyPrint, uv |
| Frontend | React 19, TypeScript, Vite, Tailwind CSS 4, React Router; SVG charts written from scratch, no chart library |
| Auth and billing | Google sign-in (OAuth with PKCE) or email accounts (Argon2id, confirmation and reset by email via Resend), a signed `HttpOnly` cookie; Stripe Checkout, billing portal and webhooks |
| Infrastructure | Docker Compose, Caddy, GitHub Actions (CI on every push, deploy on version tags), DigitalOcean (droplet, Spaces for backups) |
| Quality | pytest with a fake LLM, fake search and fakeredis; Vitest and Testing Library; ruff, mypy, ESLint, shellcheck |

## Run it locally

The frontend alone, with no API keys (a fictional sample report and simulated jobs):

```bash
cd frontend && npm install && npm run dev:mock    # http://localhost:5173 · admin@compete.example / correct horse battery
```

The whole app, with live reload (needs Docker, and OpenAI and Tavily keys):

```bash
cp .env.example .env    # add OPENAI_API_KEY and TAVILY_API_KEY
make dev                # Redis, API, worker and frontend: http://localhost:5173
```

Without Google or email sign-in configured, the local app is open (no sign-in). `make
check` runs what CI runs; `make prod-local` runs the production containers at
<http://localhost:8110>. One report from the command line, no Redis needed:

```bash
cd backend && uv run python -m app.cli NVIDIA --out nvidia.json
```

## Documentation

| | |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | The system in nine diagrams |
| [DESIGN.md](docs/DESIGN.md) | Why it's built this way: the decisions, what each costs, what's next |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | Running it, the API, settings, accounts, plans, backups, checks |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | The droplet, CI/CD, rollbacks and operations |

| The landing page | A sample report, in dark mode |
|---|---|
| ![The landing page: "See Where Any Company Stands Against Its Rivals", a sign-in form, and cards for the sample reports](docs/images/landing-light.png) | ![The Anthropic sample report in dark mode: headline, rivals analyzed, sources cited, the fact-check result and the company at a glance](docs/images/report-dark.png) |

## Origins

This started as a course notebook ([`notebooks/Multi_Agent_RAG.ipynb`](notebooks/Multi_Agent_RAG.ipynb)):
a straight-line LangGraph pipeline of question generation, search, ChromaDB and a draft.
This repo turns it into a product: parallel researcher agents with budgets, per-run
retrieval, citations checked in code, a fact-checker, a job queue with live progress,
accounts, plans and billing, a public API, and a tested CI/CD pipeline.
[docs/DESIGN.md](docs/DESIGN.md) explains each change.

## Licence

Proprietary: all rights reserved. See [LICENSE](LICENSE). No permission is granted to use,
copy or redistribute this code.
