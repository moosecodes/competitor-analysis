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

## How quality is measured and improved

Report quality is treated as an ML problem: a fixed benchmark, an independent grader, error
analysis before each change, a significance test after it, and every run and experiment
recorded in the repo, including the ones that didn't help.

**The goal: 90% of final claims judged supported** by an independent model, without saying
less (recall and claims per report must not fall beyond noise, so the number can't be bought by
deleting claims). Today: 78.9% on 17 cases, about 11 points to go.

- **A replayable benchmark.** 17 real reports' evidence (pages found, structured lookups),
  saved and replayed through the live pipeline, so a difference between runs comes from the
  change or from sampling, not from the web changing.
- **An independent judge.** A model no fact-checker uses (`gpt-6.3-astra`) reads every final
  claim against the passages it cites (**precision**), and picks the most important facts from
  each case's pages to see how many the report states (**recall**). F1 and F0.5 combine them.
- **The fact-checker graded as a classifier.** Its verdict on every first-draft claim is set
  against the judge's: a confusion matrix with accuracy, precision, recall and F1. Its recall
  (how much of what the judge rejects it catches) is the lever on report precision.
- **Error analysis.** The judge gives a reason for each rejection (partly backed, a different
  figure, overstated, not a fact) and precision is split by report section, so each change aims
  at the largest share of lost points.
- **Noise first, then effects.** A run varies by a few points, so every change gets 3 runs,
  compared with the release before by Welch's t-test. A change of judge or case set starts a
  new series rather than being read as an effect.
- **Development and confirmation sets.** Ideas are tried on a few cases for a third of the
  cost, then confirmed on all 17 before they count.
- **Production monitoring.** Every live report is re-judged afterwards in its own job; the
  admin panel charts it against the eval baseline.

**The benchmark over time** (generated from
[`evals/history/runs.jsonl`](backend/evals/history/runs.jsonl), every run kept):

<!-- BEGIN generated:benchmark -->
| Release | Date | Cases | Judge | Runs | Backed as written | Judged precision | To 90% | Recall |
|---|---|---|---|---|---|---|---|---|
| v0.1.93 | 5 Dec | 12 | `gpt-6-luna` | 3 | 84.8% | 82.8% | 7.2 pts | – |
| v0.1.95 | 5 Dec | 12 | `gpt-6.2-sol` | 3 | 93.2% | 82.4% | 7.6 pts | – |
| v0.1.96 | 5 Dec | 12 | `gpt-6.2-sol` | 3 | 94.7% | 80.6% | 9.4 pts | – |
| v0.1.133 | 12 Dec | 20 | `gpt-6.3-astra` | 3 | 88.6% | 80.6% | 9.4 pts | 16.3% |
<!-- END generated:benchmark -->

![Eval results by run: backed as written and judged precision, grouped by release, with the 90% target](docs/images/eval-history.svg)

**Every experiment, kept or not** (generated from
[`evals/history/experiments.json`](backend/evals/history/experiments.json); bold: beyond
run-to-run noise, p < 0.05):

<!-- BEGIN generated:experiments -->
| # | Date | Release | Kind | What I saw → what I changed | Measured | Decision |
|---|---|---|---|---|---|---|
| 1 | 30 Nov | – | Cost | **Budget searches, not tokens.** Per report, web search cost about 20 times all the LLM calls together. → Researchers get a hard search budget (6 for the target, 4 a rival, 24 a report), enforced in code. | Cost a report $0.43<br>Searches a report 21 | kept |
| 2 | 30 Nov | – | Pipeline | **A fact-check stage.** Nothing checked the writer's claims against the sources they cite. → Every cited claim is checked against its passages, corrected once, removed if still unsupported. | Backed as written (production, 796 claims) 85.0%<br>Corrected 11.0%<br>Removed 4.0% | kept |
| 3 | 5 Dec | v0.1.93 | Eval set | **Three cases weren't enough.** The first eval set (3 cases) gave 95.5% precision, and one run swung by 10 points. → 12 cases from real reports, added in the admin panel; the baseline re-set on them (3 runs). | Precision 95.5% → 82.8% | new baseline |
| 4 | 5 Dec | v0.1.95 | Pipeline | **The fact-checker's blind spot.** Logging every rejected claim showed correct claims removed: the checker saw only the first 2,000 characters of a source, and 36% of sources were longer. → The checker reads the passages the writer used first, up to 6,000 characters, and says why it rejects a claim. | **Backed as written 84.8% → 93.2% (p<0.001)**<br>**Removed a run 33 → 5.7 (p=0.004)**<br>**Corrected a run 57.3 → 34.7 (p=0.006)** | kept |
| 5 | 5 Dec | v0.1.95 | Model | **A judge that isn't grading itself.** Writer, fact-checker and judge were all gpt-6-luna, sharing blind spots. → A model per role; the judge on a different, stronger model (gpt-6.2-sol). | Precision (evals) 82.8% → 82.4% (p=0.90, noise)<br>Judged precision (production) 88.0% → 75.0% | kept |
| 6 | 5 Dec | v0.1.96 | Prompt | **The writer's most common mistake.** 62% of rejected claims were only partly backed: several facts, one cited. → A writer prompt rule: every fact backed by a passage it cites, one point per item, no unstated rankings or trends. | Backed as written 93.2% → 94.7% (p=0.14, noise)<br>Precision 82.4% → 80.6% (p=0.21, noise)<br>**Claims a run 601 → 489 (p<0.001)**<br>**Corrected a run 34.7 → 20.3 (p=0.009)**<br>**Tokens a case -11% (p=0.02)** | kept |
| 7 | 6 Dec | – | Data | **Not every news result is news.** 6 of 26 news results in two real reports were index or quote pages. → An article test on the address and title, checked against every real result. | Non-articles on the front page 6 → 0 | kept |
| 8 | 6 Dec | – | Data | **Thumbnails: 56% coverage.** Of 25 real articles, 14 yielded a usable preview image; the misses were sites refusing automated requests or pages without one. → Fall back to the outlet's icon rather than fetch harder. | Articles with a preview image 56.0% | kept |
| 9 | 6 Dec | – | Prompt | **Short headlines from a model, checked in code.** Long news headlines crowded the front page. → A model shortens them; any line that comes back empty, too long or misnumbered is replaced by a rule, so the model is never on the critical path. | Real headlines that kept their names and facts, of 14 tried 14 | kept |
| 10 | 8 Dec | – | Harness | **A harness bug hid four runs.** Four server runs failed every case: the replayed lookups lacked a method a new data source needed. → Fixed in the replay; the runs kept in the history and set aside. | – | set aside |
| 11 | 12 Dec | v0.1.133 | Pipeline | **A stricter, two-model fact-check.** One checker passed claims a stronger model rejected; the uncited headline and summary weren't checked at all. → A second checker (gpt-6.2-sol) whose 'no' stands; the uncited text checked against the claims; own-site sources labelled. The judge moved to gpt-6.3-astra and reads every claim; recall measured. | Backed as written 88.6%<br>Precision 80.6%<br>Recall 16.3% | new baseline |
| 12 | 12 Dec | v0.1.135 | Eval set | **One case a company.** 3 of the 20 cases were extra versions of Apple and NVIDIA, weighting two companies. → 17 cases, one a company; the baseline is the same 3 runs' means over them. | Backed as written 88.5%<br>Precision 78.9%<br>Recall 15.7% | new baseline |
| 13 | 13 Dec | v0.1.136 | Measurement | **Measuring where precision is lost.** Precision sat at 79 to 83% through every change: no change aimed at where the points are lost. → The judge gives a reason for each rejection; precision by section; the fact-checker graded against the judge as a classifier (confusion matrix, accuracy, precision, recall, F1); F1 and F0.5. A development set of a few cases for cheap trials, confirmed on all 17. | – | in progress |
<!-- END generated:experiments -->

The lesson I'd point to is experiment 4: the biggest gain came from measuring correctly (the
fact-checker was reading only the start of long sources), not from a bigger model. And
experiment 5: a new judge dropped live precision 13 points overnight with no change to the
pipeline, which is why every figure now records the judge that measured it.
**[docs/RESULTS.md](docs/RESULTS.md)** has the full record: every run, each release compared
with the one before, the error analysis, production by day, and the plan to 90%. The same
history is in the app, on **Admin → Model quality**.

## At a glance

| | |
|---|---|
| **What it is** | A deployed SaaS product: accounts, teams, plans and Stripe billing, a public REST API, an admin panel with every report and who made it, performance metrics and server tasks, nightly backups |
| **The AI** | A LangGraph pipeline with four kinds of agent: a planner, one tool-using researcher per company running in parallel, a writer with retrieval over that run's evidence, and a fact-checker that corrects or removes unsupported claims |
| **Measured** | Across all 16 production reports (1–3 Dec 2026): 98 s end to end on average, 21 web searches, 29 sources cited (285 domains in all), 3.9 rivals profiled, every point cited and fact-checked |
| **Built with** | Python 3.13, FastAPI, arq, Redis, LangGraph, OpenAI, Tavily · React 19, TypeScript, Tailwind 4 · Docker, Caddy, GitHub Actions on a DigitalOcean droplet |
| **Quality** | 640 backend and 230 frontend tests on every push (92% backend line coverage), with no API keys (fake LLM, fake search, in-memory Redis); an eval suite, run from the admin panel, runs the real pipeline on saved evidence and catches a drop in report quality; every new report is re-checked by an independent judge, charted on the admin panel; a public [accuracy page](https://compete.moosecodes.net/quality) with live fact-check figures |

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
