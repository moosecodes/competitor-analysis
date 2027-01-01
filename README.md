# Compete: multi-agent competitor analysis, measured like an ML system

Give Compete a company's website: LLM agents research it and its rivals on the live web, in
parallel, and write a cited competitor analysis. Two models check every cited claim against the
passage it cites; what isn't backed is corrected once or removed. A report takes about <!-- f:production.seconds -->96<!-- /f --> seconds (mean of
<!-- f:production.reports -->65<!-- /f --> live reports) and costs about <!-- f:exp1.cost_a_report -->$0.43<!-- /f -->. Quality is
measured like an ML system's, every experiment kept, including the ones that didn't help.

**Live: [compete.moosecodes.net](https://compete.moosecodes.net)** (sample reports, no account
needed) · **The write-up: [docs/CASE_STUDY.md](docs/CASE_STUDY.md)**

**What it shows:** multi-agent orchestration, per-run RAG, LLM-as-judge evals with significance
testing, and a supervised claim verifier (built and tested; awaiting training data).

![Typing a company, watching the agents work, and reading the finished report](docs/images/demo.gif)

<sub>Recorded against the frontend's mock API (a fictional company); the stills below are a live sample report.</sub>

## The pipeline

```mermaid
flowchart LR
    plan["Planner<br/>reads the site, names<br/>the sector and rivals"]
    plan --> r["Researchers, in parallel<br/>one tool-using agent per company,<br/>a search budget in code"]
    r --> score["Scorers<br/>each company on its evidence,<br/>then side by side"]
    score --> write["Writer<br/>retrieval over this run's evidence;<br/>every claim cites a passage"]
    write --> c1["Fact-check 1<br/>every cited claim<br/>against its passages"]
    c1 -- "passed" --> c2["Fact-check 2<br/>a stronger model;<br/>its no stands"]
    c1 & c2 -- "not backed" --> fix["Corrected once,<br/>else removed"]
    c2 & fix --> prose["Uncited text<br/>checked against<br/>the claims left"]
    prose --> report(["Report"])
```

**What's agentic, and what isn't.** Each researcher runs its own tool loop: it chooses its
searches and sources (SEC filings, job boards, app reviews, news), reads the results, decides
what's missing, and stops when it has enough. Code enforces the limits: 4–6 searches each, 24 a
report, 5 turns. The other steps are deliberately not agents: they're structured LLM calls in a
fixed order, so they're cheaper, testable and measurable. See
[the loop](backend/app/pipeline/agents.py) and
[its diagram](docs/ARCHITECTURE.md#5-inside-a-researcher).

Citations are checked in code first, so every number on the page points to a real source.
More diagrams: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## How quality is measured

- **A replayable benchmark:** <!-- f:eval_cases -->17<!-- /f --> real reports' evidence, replayed through the
  live pipeline, so runs differ by the change, not the web.
- **An independent judge:** a model no fact-checker uses (<!-- f:judge -->gpt-6.2-sol<!-- /f --> for these results) rules on every final
  claim against its passages (**precision**) and on how many of a case's key facts the report
  states (**recall**).
- **Backed as written:** the share of first-draft claims the fact-checker passes unchanged (the
  writer before repair). The checker is **graded as a classifier** against the judge (F1).
- **Noise first:** 3 runs a change, Welch's t-test and a paired bootstrap; a new judge, case set
  or way of counting starts a new series instead of being read as an effect.
- **A baseline to beat:** the accepted baseline ([`baseline.json`](backend/evals/baseline.json))
  is the mean of 3 runs, since one run can swing by several points. Every new run is compared
  with it case by case, claim verdict against claim verdict, and fails if it's surely worse or
  says much less. It's set again only when what's measured changes (a new judge, case set or
  measure), from 3 new runs or by re-scoring the saved verdicts
  ([experiment 17](docs/RESULTS.md#3-experiment-log)), never to make a change look better.
- **Everything kept:** every run, every claim with every verdict, and every experiment
  (<!-- f:experiments -->17<!-- /f --> so far) in [`backend/evals/history/`](backend/evals/history).

## Results

1. **Fixing what the fact-checker could see raised claims backed as written from
   <!-- f:exp4.backed_as_written -->84.8% → 93.2%<!-- /f --> (<!-- f:exp4.backed_as_written.p -->p<0.001<!-- /f -->), and cut removed claims from
   <!-- f:exp4.removed_a_run -->33 → 5.7<!-- /f --> a run (<!-- f:exp4.removed_a_run.p -->p=0.004<!-- /f -->).** The checker had read only a source's
   first 2,000 characters, and 36% of sources were longer
   ([experiment 4](docs/RESULTS.md#3-experiment-log)).
2. **One writer rule cut claims <!-- f:exp6.claims_a_run -->601 → 489<!-- /f --> a run (<!-- f:exp6.claims_a_run.p -->p<0.001<!-- /f -->) and
   corrections <!-- f:exp6.corrected_a_run -->34.7 → 20.3<!-- /f --> (<!-- f:exp6.corrected_a_run.p -->p=0.009<!-- /f -->), with judged precision
   unchanged beyond noise (<!-- f:exp6.precision.p -->p=0.21, noise<!-- /f -->).** Most rejected claims bundled several facts
   behind one citation; one fact a point is cleaner to check, at the cost of saying less
   ([experiment 6](docs/RESULTS.md#3-experiment-log)).
3. **Where it stands: <!-- f:baseline.precision -->88.3%<!-- /f --> of final factual claims judged supported, and
   <!-- f:baseline.recall -->17.5%<!-- /f --> recall** (the accepted baseline, mean of 3 runs on <!-- f:eval_cases -->17<!-- /f -->
   cases, [`baseline.json`](backend/evals/baseline.json)); <!-- f:baseline.to_target -->1.7 points<!-- /f --> short of the
   90% target. Recommendations are judged but not scored: they're advice, which no source states,
   so the judge rejected nearly all of them (<!-- f:sections.recommendation.precision -->4.9%<!-- /f --> supported, <!-- f:sections.recommendation.share_of_unsupported -->51%<!-- /f --> of every unsupported
   claim). Counting them, the same runs score <!-- f:baseline.precision_with_recommendations -->78.1%<!-- /f -->, and precision held at <!-- f:precision.lowest -->78.1%<!-- /f --> to
   <!-- f:precision.highest -->82.8%<!-- /f --> through every change; leaving them out is a new measure, not a better
   report ([experiment 17](docs/RESULTS.md#3-experiment-log)). Recall is a guard (precision can't be
   bought by saying less), not a target: the judge picks the key facts from 8 of a case's pages,
   and a report of a few dozen claims summarises them. Against a list a person approved for each
   case, one detail a fact, the reports state about a third of what matters
   (<!-- f:exp16.must_have_facts_stated -->15.2% → 34.7%<!-- /f --> once bundled facts were split and the judge read them fairly:
   [experiments 15 and 16](docs/RESULTS.md#3-experiment-log)); the rest is left out.

   **Where the rest is lost:** product claims, at <!-- f:sections.product.precision -->66.1%<!-- /f --> supported, are
   <!-- f:sections.product.share_of_unsupported -->18%<!-- /f --> of every unsupported claim, the one factual section well below the
   others. And the fact-check catches only <!-- f:checker.recall -->29.1%<!-- /f --> of the claims the judge
   rejects, so it's no safety net for them
   ([RESULTS.md §7](docs/RESULTS.md#7-toward-90-judged-precision)).

## What I'd build next

- **A human check on the judge:** 200 claims labelled blind to every model's verdict, scored
  against the judge and checkers (Cohen's kappa) ([`evals/labels.py`](backend/evals/labels.py)).
  Agreement: not yet measured.
- **A trained claim verifier:** a DeBERTa-v3 cross-encoder fine-tuned on the judge's rulings,
  split by company, against an NLI model and the LLM checker, and a `VERIFIER_MODE` flag to try
  it in the pipeline ([VERIFIER.md](docs/VERIFIER.md), [DATASET.md](docs/DATASET.md)). Built
  and tested; results: not yet measured.
- **Precision's biggest losses, one at a time,** each change confirmed on every case
  ([RESULTS.md §7](docs/RESULTS.md#7-toward-90-judged-precision)).

---

## Every run and experiment

**The benchmark over time** (generated from
[`evals/history/runs.jsonl`](backend/evals/history/runs.jsonl), every run kept):

<!-- BEGIN generated:benchmark -->
| Release | Date | Cases | Judge | Runs | Backed as written | Judged precision | To 90% | Recall |
|---|---|---|---|---|---|---|---|---|
| v0.1.93 | 5 Dec | 12 | `gpt-6-luna` | 3 | 84.8% | 82.8% | 7.2 pts | – |
| v0.1.95 | 5 Dec | 12 | `gpt-6.2-sol` | 3 | 93.2% | 82.4% | 7.6 pts | – |
| v0.1.96 | 5 Dec | 12 | `gpt-6.2-sol` | 3 | 94.7% | 80.6% | 9.4 pts | – |
| v0.1.133 | 12 Dec | 20 | `gpt-6.3-astra` | 3 | 88.6% | 80.6% | 9.4 pts | 16.3% |
| v0.1.147-401fbdf | 23 Dec | 20 | `gpt-6.2-sol` | 3 | 86.7% | 78.2% | 11.8 pts | 17.6% |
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
| 14 | 21 Dec | v0.1.145 | Model | **The judge and the second checker swap models.** The judge ran on gpt-6.3-astra and the second fact-checker on gpt-6.2-sol. → The judge moves to gpt-6.2-sol and the second checker to gpt-6.3-astra, so the judge is still a model no checker uses. A new judge measures differently: precision and recall start a new series. | Backed as written 87.0%<br>Precision 78.1%<br>Recall 17.5% | new baseline |
| 15 | 23 Dec | v0.1.147 | Measurement | **Must-have facts: recall against a list, on every case.** Recall's facts come from 8 random pages of a case, so recall near 16% couldn't say whether reports miss what matters or the measure asks about side issues. → Every case has a must-have list (159 facts, 8 to 12 a case, each from a saved page; an AI assistant suggested them and a person approved each list). Each run judges every report against its case's list. | Must-have facts stated 16.8%<br>Must-have facts stated in none of the 3 runs, of 159 114 | new measure |
| 16 | 23 Dec | v0.1.148 | Measurement | **Must-have facts: one detail a fact, and a judge that says why.** Experiment 15's misses included facts the reports stated nearly word for word: each fact bundled several details (a figure, a growth rate, a cause, 'record'), and the judge marked a fact missing when any detail was left out, or sometimes when none was. → The 159 facts are split into 277, one figure, name, date or event each, with the same sources and reasons; the judge counts a point stated in any wording (rounded, attributed, without qualifiers like 'record'), gives a reason for every verdict, and each run now saves the verdicts and the report's text. Re-judged on the 3 runs' final claims (their summaries weren't saved), the earlier lists and the new side by side. | Must-have facts stated 15.2% → 34.7%<br>Must-have facts contradicted, of 831 judged 0 | new measure |
| 17 | 24 Dec | – | Measurement | **Recommendations judged, not scored.** Precision by section over the 3 baseline runs (experiment 13's error analysis) put half of every unsupported claim in one section: recommendations, 4.9% supported. A recommendation is advice for the target's leadership, which no source states, so the judge rejects it whatever the report gets right. Product claims, at 66.1%, were the one factual section well below the rest. → Judged precision leaves recommendations out (evals/measure.py); they're still judged and shown in precision by section. The same in the live quality checks and the paired comparison. The baseline re-scored from the same 3 runs' saved verdicts, no new runs; a new measure, so a new series. | Judged precision 78.1% → 88.3%<br>Recommendations supported 4.9%<br>Product claims supported 66.1% | new measure |
<!-- END generated:experiments -->

The full record, with each release compared with the one before and the production figures by
day, is in **[docs/RESULTS.md](docs/RESULTS.md)**, and in the app's admin panel:

| Evals, Explained: the evals for a first-time reader | Model Quality: the benchmark over time |
|---|---|
| ![Admin → Evals, Explained: judged precision against the 90% target, backed as written and recall, each explained, and the six steps of one eval run](docs/images/admin-evals-explained.png) | ![Admin → Model Quality: judged precision of the latest release, the gap to 90%, experiments and runs recorded, and every run charted with the judge changes marked](docs/images/admin-model-quality.png) |

| What moved the numbers | Eval Set: the benchmark's cases |
|---|---|
| ![Admin → Evals, Explained: each measured effect of an experiment as before and after, labelled a real effect (p < 0.05) or within noise](docs/images/admin-eval-effects.png) | ![Admin → Eval Set: cases in runs, excluded and sectors, and each case's evidence, source, latest precision and recall, with an in-runs switch](docs/images/admin-eval-set.png) |

<sub>The live site's admin panel (v0.1.140), with its real eval history and cases.</sub>

## The product around it

Compete is a deployed SaaS: accounts, teams, Stripe plans, a REST API, battlecards, daily
Signals on tracked companies, a board deck and a Monday brief. All of it is in
**[docs/PRODUCT.md](docs/PRODUCT.md)**.

| Head-to-head positioning | Cited company profiles |
|---|---|
| ![Radar chart of NVIDIA against Broadcom on six dimensions, with every company ranked by average score](docs/images/positioning.png) | ![Company profiles with strengths, weaknesses and numbered citations](docs/images/companies.png) |

## How it runs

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

FastAPI only enqueues jobs; an arq worker runs the LangGraph pipeline and streams progress to
the browser through Redis. Web search costs about 20 times all the LLM calls together, so the
pipeline budgets *searches*, not tokens ([DESIGN.md §6](docs/DESIGN.md#6-cost)).

| | |
|---|---|
| **The AI** | A LangGraph pipeline: a planner, one tool-using researcher per company in parallel, scorers, a writer with retrieval over that run's evidence, and a two-model fact-check |
| **Live** | <!-- f:production.reports -->65<!-- /f --> reports recorded from <!-- f:production.from -->1 Dec<!-- /f --> to <!-- f:production.to -->21 Dec 2026<!-- /f -->: <!-- f:production.claims -->3,192<!-- /f --> claims fact-checked, <!-- f:production.backed_as_written -->89.8%<!-- /f --> backed as written, <!-- f:production.corrected -->6.7%<!-- /f --> corrected, <!-- f:production.removed -->3.5%<!-- /f --> removed |
| **Tests** | <!-- f:backend_tests -->802<!-- /f --> backend and <!-- f:frontend_tests -->278<!-- /f --> frontend tests on every push, with no API keys (fake LLM, fake search, in-memory Redis); strict mypy, ruff, ESLint, shellcheck |

## Running it in production

- **Deploys from a tag.** Pushing `vX.Y.Z` runs CI on the tagged commit. GitHub Actions then
  builds both images and the droplet only pulls them. A release that fails its health check
  never goes live, and the previous one is restarted. CI reaches the droplet through a
  single-purpose SSH key with a forced command, never a shell or a sudo password
  ([DEPLOYMENT.md](docs/DEPLOYMENT.md)).
- **Health means the work can run.** `/api/health` passes only when Redis answers *and* the
  report worker's heartbeat is fresh, so a worker that crashes on startup fails the deploy.
- **Contained by default.** Every container is read-only, drops all Linux capabilities and has
  a memory limit. Redis sits on an internal network with no internet, and only the web
  container publishes a port, on 127.0.0.1 behind the edge proxy.
- **Nothing waits forever.** Every model call has a time limit and a retry, and research has a
  deadline: a stalled researcher is cut short, and the report is written from the rest.
- **Watched and backed up.** Errors go to Sentry from the API, the workers and the browser.
  Admin → Performance charts run times and failures by step and service, and the archive is
  backed up to DigitalOcean Spaces every night.
- **Incidents written up.** What went wrong in production, why, and what stops it happening
  again: [INCIDENTS.md](docs/INCIDENTS.md).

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
make eval-local CASES=akai                       # the evals on a local Ollama model, at no cost
```

## Documentation

| | |
|---|---|
| [CASE_STUDY.md](docs/CASE_STUDY.md) | The engineering write-up: the problem, the decisions, the evals and what they showed |
| [RESULTS.md](docs/RESULTS.md) | Every eval run, experiment and significance test |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | The system in nine diagrams |
| [DESIGN.md](docs/DESIGN.md) | Why it's built this way: the decisions and what each costs |
| [VERIFIER.md](docs/VERIFIER.md) | The trained claim verifier: method, baselines, the pipeline flag |
| [DATASET.md](docs/DATASET.md) | Its dataset card: labels, company splits, known limits |
| [PRODUCT.md](docs/PRODUCT.md) | The product: use cases, plans, Signals, what a report costs |
| [DEVELOPMENT.md](docs/DEVELOPMENT.md) | Running it, the API, settings, checks |
| [DEPLOYMENT.md](docs/DEPLOYMENT.md) | The droplet, CI/CD, rollbacks and operations |
| [INCIDENTS.md](docs/INCIDENTS.md) | What went wrong in production, why, and what stops it recurring |

Compete grew from a course prototype, kept in [`notebooks/origin/`](notebooks/origin/).

**Licence:** open source under the [MIT License](LICENSE).
