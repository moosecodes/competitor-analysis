# Compete: multi-agent competitor analysis

Give it a company's website. A team of AI agents researches the company and its rivals on
the live web, in parallel, and writes a cited competitor analysis. A fact-checker then checks
every claim against its source, a second, stronger model checks again what it passed, and the
ones that aren't backed are corrected or removed; the uncited headline and summary are checked
against the claims too. A report
takes about 98 seconds and costs about $0.43.

**Live: [compete.moosecodes.net](https://compete.moosecodes.net)**. Sample reports open
without an account.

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
| **79%** of final claims supported, by an independent judge | A model no fact-checker uses (`gpt-6.3-astra`) re-checks every claim of each eval report against the passages it cites: the mean of 3 runs on 17 cases (one a company), where the pipeline's own two-model fact-check found 89% backed as first written ([`evals/baseline.json`](backend/evals/baseline.json)) |
| **≈ 98 s** and **≈ $0.43** a report | 5 researcher agents in parallel, 21 web searches, 29 sources cited |

**Key design decision:** web search costs about 20 times as much as all the LLM calls put
together, so the pipeline budgets *searches*, not tokens ([DESIGN.md §6](docs/DESIGN.md#6-cost)).

## Use cases

| Who | What they use it for |
|---|---|
| **Sales** | Preparing for a deal against a named rival with battlecards; answering "but they're cheaper" with a cited reason; researching an account before the first call |
| **Product and strategy** | Finding gaps from the weakest dimensions and risks; checking pricing power; sizing up a market before entering it; quarterly reviews, with "How It Has Changed" showing movement between versions |
| **Marketing** | Positioning on the dimensions where the company leads; comparison pages where every claim has a source; watching brand sentiment |
| **Investors and analysts** | A first pass at due diligence on a company and its peers (SEC filings, hiring, news); watching a portfolio with Signals and the weekly digest |
| **Founders, consultants, job seekers** | The competitive-landscape slide in a pitch deck; a cited first draft for a client engagement; preparing for an interview |

Reports also feed other tools through the REST API, for example attaching a fresh report to
each new deal in a CRM. It's a fast, cited first draft for a person to build on: it uses only
public sources. Its scores are on one fixed scale shared by every report: a company has the
same scores in every report it's in, so the MLB, NBA and NFL reports agree on which league
leads.

## How the evals improved it

Each change below was measured the same way: the eval suite replays 12 saved cases through
the real pipeline, **3 runs per change** (one run varies by a few points), compared with the
baseline before it. A change shipped only if precision, the independent judge's figure, didn't
fall by more than that run-to-run noise.

| Step | What I found | What changed | Backed as written | Precision |
|---|---|---|---|---|
| **1. A broader baseline** | 3 test cases swung by 10 points a run, too few to trust | Grew the set to 12 (AI labs, chip makers, banks, sports leagues), added from real reports in the admin panel | 84.8% | 82.8% |
| **2. A blind spot in the fact-checker** | It saw only the first 2,000 characters of each source; 36% of sources were longer, so correct claims from later in a passage were rejected, then removed | It reads the passages the writer used first, up to 6,000 characters | **93.2%** (+8.4) | (step 3) |
| **3. A judge that isn't grading itself** | Writer, fact-checker and "independent" judge were all one model (`gpt-6-luna`), sharing blind spots | The judge runs on a different, stronger model (`gpt-6.2-sol`), set per role; measured in the same 3 runs as step 2 | – | 82.4%: held under the stricter judge |
| **4. The writer's most common mistake** | Logging *why* each claim failed: 62% were only partly backed (several facts, one cited) | A writer rule: every fact needs a passage it cites, one point per item, no unstated rankings. Significant effect: 19% fewer claims and 41% fewer corrections a run, not the rates | 94.7% (+1.5, within noise) | 80.6% (−1.9, within noise) |

Step 2 is the lesson I'd point to: the biggest gain came from measuring correctly, not from a
bigger model (p < 0.001 against run-to-run noise; step 4's rate changes are within it).
**[docs/RESULTS.md](docs/RESULTS.md)** is the full record: every run, each release compared
with the one before by Welch's t-test, production monitoring, what didn't help, and how it's
kept up to date.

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
    t & r1 & r2 --> score["Scorers<br/>each company on its own evidence,<br/>then all side by side;<br/>shared by every report"]
    score --> draft["Writer<br/>SWOT, risks,<br/>recommendations, citations"]
    draft --> check["Fact-checker<br/>every cited claim<br/>against its source"]
    check -- "not backed: corrected once, else removed" --> report(["Report + PDF"])
```

- **Agents:** the researchers are tool-using agents. Each one chooses its own searches,
  within a search budget enforced in code.
- **Sources:** besides web search, the researchers use SEC filings, job boards, App Store
  reviews, GitHub and news. Each news article shows a thumbnail of its preview image, which the
  worker fetches after the report is done, from public addresses only, and serves from the site
  itself, so readers' browsers never contact the publisher.
- **Infrastructure:** FastAPI only enqueues jobs. An arq worker runs the pipeline and streams
  progress to the browser through Redis.
- **Product:** accounts, Stripe billing, a public REST API, battlecards, and **Signals**
  (daily checks on tracked companies, on paid plans). Signed in, the home page reads like a
  business news site: a lead story, top stories, signals and report highlights from every
  report on the site (a ticker of figures and shortened headlines under the header is built,
  and switched off for now). Each
  report can be read as a one-page news article, written by the model from the report (every
  figure checked against it in code) with an AI-generated picture; the newest leads the front page.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has nine diagrams of the system.

![In the News: recent articles for the NBA, NFL and NHL, each with a thumbnail of its preview image, or the outlet's icon where it has none](docs/images/news.png)

## Built for the CEO

- **Private by default.** A paying customer's research never appears on anyone else's front
  page or stories unless they choose to show it; free accounts' reports and the public samples
  keep the front page full. Research is never used to train models.
- **Your company as the anchor.** Set your company once, and every report adds *What This
  Means for You*: where you stand, the threats and openings, and three moves, written from the
  report (and your company's own report when there is one), every figure checked against it.
- **The Monday brief.** At 07:00 UTC every Monday, the week's signals on the companies you
  track, turned into the three changes that matter most to your company, why, and what to
  consider: a two-minute email, replacing the weekly digest (Executive, Team, Enterprise).
- **A board deck.** Any report as editable PowerPoint slides, built from the report itself: the
  summary, every finding, the market, products and sales, who competes, charts of the overall
  standing and where the company leads and trails, a slide per company, the SWOT, risks,
  recommendations, the figures, the news, what it means for you, and every source.
- **Products and sales.** Each report lists the company's products and product lines with their
  sales as the sources state them (segment revenue from filings, units, growth), each cited and
  fact-checked like every other claim.
- **Excel.** Any report as a workbook, a sheet per part, every claim with its source numbers,
  for finance teams and analysts who work in spreadsheets.
- **Private companies too.** Wikidata adds founding, headquarters, employees, revenue,
  founders and leadership for companies with no SEC filing.

## Keeping reports current

Reports don't regenerate on their own. A report stays on the site for a week (featured
samples for good), then the next person to ask for that company starts a new run; every
version is kept in the archive. Anyone can regenerate a report once it's a day old, or at
once if an older model wrote it. On paid plans, two features keep a company current:

**Watching** re-runs the whole report on a schedule, monthly by default or weekly
([app/watches.py](backend/app/watches.py)). After each run the account gets a "what changed"
email (and a Slack message, if set up): the overall score, each dimension that moved, rivals
added or dropped, both headlines, and the new PDF. With Slack connected, every finished report
posts there too (new or regenerated, saying who asked for it). Each run counts as one report against the
plan's allowance; when the allowance is used up, it tries again the next day. Pro has 5
watches, Team 25, Enterprise 100.

**Tracking signals** watches public sources every day, without re-running the report
([app/signals/](backend/app/signals/)). What to check comes from the report's own sources,
with no model call:

| Source | What it notices | Checked |
|---|---|---|
| SEC filings | 8-K events: deals, results, departures, restructuring, auditor changes | Daily |
| Job boards (Greenhouse, Lever, Ashby) | Hiring rising or falling | Daily |
| App Store | Releases and ratings | Daily |
| GitHub | New repositories and activity | Daily |
| News | Stories about the company | Daily |
| Pricing page (Internet Archive) | Price changes | Weekly |
| Research (OpenAlex) | New papers | Weekly |

Each change gets a score from 1 to 5 from fixed rules (5: act on it, such as a bankruptcy or
a completed acquisition; 4: notable, such as a price change; 3: worth knowing, such as
quarterly results; 2: minor; 1: trivia). One model call per company per check then explains
why each new signal scored 2 or more matters, with the report as context. It may move a score
by at most one step, and an explanation naming a number or name that isn't in the evidence is
dropped. Signals appear on the Signals page, go to Slack straight away at 4 and up, and arrive
in a digest email at 08:00 UTC (weekly on Mondays, or daily) at 3 and up. Tracking doesn't
use reports from the allowance: Pro tracks 10 companies, Team 50, Enterprise 200.

**How they connect:** a score-5 signal on a company the account also watches makes that watch
due at once, so the report is re-researched within the hour instead of at the end of the
month. Tracking is the cheap daily alarm; watching is the full re-analysis it can set off.

## Plans

A report costs 100 credits (new, or one someone else made); reading an AI-written article the
first time costs 10.

| Plan | Credits | What a report shows | Questions a month | Also |
|---|---|---|---|---|
| **Starter** (free) | 200 in total (2 reports) | The company and its 2 closest rivals; the SWOT, risks, recommendations and sources are shown as "Upgrade to Pro" | 10 | PDFs, history, share links |
| **Pro** ($39/month or $384/year, Stripe) | 3,000 a month (30 reports) | Every rival (up to 4), the SWOT, risks, recommendations and sources | 300 | Battlecards, the board deck, API, 5 watched companies; each rival's full report, free |
| **Executive** ($249/month or $2,388/year, by request) | 10,000 a month (100 reports) | Every rival, up to 8 chosen | 1,000 | For the CEO: the Monday brief, 25 watches, 50 tracked companies |
| **Team** ($149/month or $1,488/year, Stripe) | 15,000 a month for the team (150 reports) | As Pro | 3,000 | As Pro, with 25 watches and up to 10 people sharing one plan, one allowance and each other's reports; usage by person with CSV |
| **Enterprise** | No limit | Up to 8 chosen rivals | No limit | As Team, with 100 watches, up to 100 people, team admins, and limits set per agreement (custom terms) |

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

```bash
cd frontend && npm install && npm run dev:mock   # frontend only, no API keys
cp .env.example .env && make dev                 # the whole app (needs OpenAI and Tavily keys)
```

## Documentation

| | |
|---|---|
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | The system in nine diagrams |
| [DESIGN.md](docs/DESIGN.md) | Why it's built this way: the decisions, what each costs, what's next |
| [RESULTS.md](docs/RESULTS.md) | How quality was measured and moved: metrics, method, every eval run, experiments and their significance |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | Running it, the API, settings, accounts, plans, backups, checks |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | The droplet, CI/CD, rollbacks and operations |

| The landing page | A sample report, in dark mode |
|---|---|
| ![The landing page: "See Where Any Company Stands Against Its Rivals", a sign-in form, and cards for the sample reports](docs/images/landing-light.png) | ![The Anthropic sample report in dark mode: headline, rivals analyzed, sources cited, the fact-check result and the company at a glance](docs/images/report-dark.png) |

Compete started as a course notebook ([`notebooks/Multi_Agent_RAG.ipynb`](notebooks/Multi_Agent_RAG.ipynb)).

**Licence:** open source under the [MIT License](LICENSE).
