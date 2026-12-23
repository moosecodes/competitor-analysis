# Architecture

How Compete works, in diagrams: from who uses it, down to how one report is made. Each
diagram has a short note on what it shows and why it's built that way. The reasoning behind
each decision is in [DESIGN.md](DESIGN.md); running and deploying it is in
[DEVELOPMENT.md](DEVELOPMENT.md) and [DEPLOYMENT.md](DEPLOYMENT.md).

1. [The system and what it talks to](#1-the-system-and-what-it-talks-to)
2. [What runs where](#2-what-runs-where)
3. [One report, from click to PDF](#3-one-report-from-click-to-pdf)
4. [The agents](#4-the-agents)
5. [Inside a researcher](#5-inside-a-researcher)
6. [The fact-check](#6-the-fact-check)
7. [Who sees what](#7-who-sees-what)
8. [Where data lives](#8-where-data-lives)
9. [From commit to production](#9-from-commit-to-production)

---

## 1. The system and what it talks to

```mermaid
flowchart LR
    visitor(["Visitor<br/>reads samples and shared links"])
    user(["Signed-in user<br/>runs reports"])
    admin(["Admin<br/>accounts, every report and who made it,<br/>plans, samples, performance, server tasks"])
    script(["Script or integration<br/>with an API key"])

    subgraph compete["Compete · compete.moosecodes.net"]
        app["Web app and REST API"]
    end

    visitor --> app
    user --> app
    admin --> app
    script -- "/api/v1" --> app

    app -- "LLM calls and embeddings" --> openai[("OpenAI")]
    app -- "web search" --> tavily[("Tavily")]
    app -- "structured lookups" --> data[("SEC EDGAR · Internet Archive · job boards ·<br/>news (Tavily) · App Store · OpenAlex · GitHub")]
    app -- "sign-in" --> google[("Google OAuth")]
    app -- "checkout, billing portal, webhooks" --> stripe[("Stripe")]
    app -- "report PDFs, codes, change alerts" --> resend[("Resend email")]
    app -- "change alerts" --> slack[("Slack webhooks")]
    app -- "company icons, cached" --> ddg[("DuckDuckGo icons")]
    app -- "company facts, cached" --> wiki[("Wikidata · Wikipedia")]
    app -- "nightly backups" --> spaces[("DigitalOcean Spaces")]
```

Four kinds of people use it. Every external service sits behind the server: the browser
only ever talks to Compete, so no third party sees who's researching which company (even
favicons, company facts and news thumbnails are fetched and cached by the server).

---

## 2. What runs where

```mermaid
flowchart TB
    internet(("Internet"))

    subgraph droplet["DigitalOcean droplet · shared with other apps"]
        edge["Edge Caddy<br/>TLS for every site on the droplet"]

        subgraph project["Docker Compose project: compete · every container read-only, no Linux capabilities, memory-capped"]
            web["web · Caddy<br/>React build + /api proxy<br/>127.0.0.1:8110 only"]
            api["api · FastAPI<br/>answers requests, never runs the pipeline"]
            worker["worker · arq<br/>LangGraph pipeline, PDFs, email,<br/>quality checks, admin tasks,<br/>hourly watches, nightly backup"]
            signals["signals-worker · arq<br/>its own queue, one job at a time:<br/>checks tracked companies daily"]
            signalsdb[("SQLite signals<br/>tracked companies, snapshots,<br/>what changed")]
            redis[("redis<br/>queue · cache · progress streams ·<br/>accounts · plans")]
            archive[("SQLite archive<br/>every report version, forever")]
        end
    end

    outside[("OpenAI · Tavily · Stripe · Google ·<br/>Resend · Slack · Wikidata · Spaces")]

    internet -- ":443" --> edge --> web --> api
    api -- "enqueue jobs" --> redis
    redis -- "jobs" --> worker
    worker -- "progress events" --> redis
    worker --> archive
    redis -- "checks" --> signals
    signals --> signalsdb
    api -. "tracks, reads the feed" .-> signalsdb
    signals --> outside
    api -. "reads history" .-> archive
    api --> outside
    worker --> outside

    classDef internal fill:#f4f4f2,stroke:#8d8d88,color:#1a1a1a
    class redis internal
```

- **Two processes, one queue.** A report takes about 90 seconds; a web request shouldn't. The
  API puts a job on a Redis queue and returns at once; a separate worker runs it, with its
  own concurrency limit and timeout.
- **Redis has no internet access.** It sits on an internal Docker network that only the API
  and the worker share. Only `web` publishes a port, and only to localhost, for the edge.
- **The health check means "able to work":** `/api/health` is green only if Redis answers
  and the worker's heartbeat is fresh, so a release whose worker can't start fails its own
  deploy and the previous one keeps running.

---

## 3. One report, from click to PDF

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant B as Browser
    participant A as API
    participant R as Redis
    participant W as Worker
    participant X as OpenAI + Tavily

    U->>B: types nvidia.com (optionally picks rivals)
    B->>A: POST /api/reports
    A->>R: cached report for this company?
    alt already researched in the last 7 days
        A-->>B: 200 ready, slug
    else new
        A->>R: check plan allowance and rate limits, claim the job
        Note over A,R: two people asking for the same company<br/>share one job (only the first is charged)
        A->>R: enqueue
        A-->>B: 202 queued, job_id
        B->>A: GET /api/jobs/:id/events (server-sent events)
        R->>W: job
        loop plan, research, score, draft, fact-check
            W->>X: LLM calls and searches
            W->>R: progress event
            R-->>A: new event
            A-->>B: event (resumes from Last-Event-ID after a dropped connection)
        end
        W->>R: save report (7-day cache), archive the version
        W-->>U: email with the PDF (a separate job, never delays the report)
        W->>X: quality check: an independent judge re-reads a sample of claims (a separate job)
        A-->>B: done, slug
    end
    B->>A: GET /api/reports/:slug
    A-->>B: report JSON, trimmed for a free account
```

A failed run gives the report back to the account's allowance, and says what failed and why
(which step, which service, what to try) instead of a generic error. After a report is
archived, the worker queues an independent judge (the evals' own) to re-check a sample of its
claims against the passages they cite; the results are charted on Admin → Performance.

---

## 4. The agents

```mermaid
flowchart LR
    start(("start")) --> plan

    plan["Planner<br/>reads the company's own website,<br/>confirms it's real, names the sector<br/>and 3-4 rivals (or takes the user's)"]
    plan -- "not a company" --> stop(("stop, with the reason"))

    subgraph team["Researcher team · in parallel · shared budget of 24 searches"]
        t["Researcher: the company<br/>up to 6 searches"]
        r1["Researcher: rival 1<br/>up to 4"]
        r2["Researcher: rival 2"]
        r3["Researcher: rival 3 · 4"]
    end

    plan --> t & r1 & r2 & r3
    t & r1 & r2 & r3 --> merge["Merge<br/>one numbered source list,<br/>same order every run"]

    merge --> score["Scorer · one per company, in parallel<br/>each company on its own evidence,<br/>on a fixed 1-10 scale"]
    cache[("Shared scores<br/>Redis, 7 days")] -. "scored by another report:<br/>reused, fixed" .-> compare
    score --> compare["Compare<br/>all companies side by side;<br/>only the new scores can move"]
    compare -. "kept for the next report" .-> cache
    compare --> retrieve["Retrieve<br/>each researcher's best passages,<br/>then the best per report section,<br/>from a vector store for this run only"]
    retrieve --> draft["Writer<br/>structured report, given the shared scores: SWOT,<br/>risks, recommendations,<br/>every claim citing passages"]
    draft -- "fewer than 2 rivals: once more" --> draft
    draft --> check["Fact-checker<br/>every cited claim against<br/>the passages it cites"]
    check --> done(("report"))
```

Five kinds of agent, each with one job: planner, researchers, scorers, writer and fact-checker.

**Scores are shared between reports** (`app/pipeline/scoring.py`). Each company is scored
from its own researcher's evidence only, on a fixed scale that says nothing about which report
it's for, and the new scores are then compared side by side with everyone in the report. A
company's scores are kept for 7 days and every report that includes it uses them unchanged
(scores another report already published are the fixed reference points in that comparison),
and the writer is handed them and must stay consistent with them. Before this, one writer
scored every company "relative to each other" from passages chosen mostly about the report's
own company, so each report's company tended to come out on top: the MLB, NBA and NFL reports
each said their own league led. Admin → Server tasks → *Re-score reports on shared scores*
applies the same to reports made before.

The researchers are true agents: each decides its own
searches, reads what comes back, and decides when it has enough. The others are single,
structured LLM calls with schemas, so their output is validated rather than parsed from
prose.

---

## 5. Inside a researcher

```mermaid
stateDiagram-v2
    [*] --> Think: a brief with the company, its role<br/>and the planner's search ideas
    Think --> Search: WebSearch(query)
    Think --> ReadSite: ReadSite(domain, topic)
    Search --> Think: results, numbered R1, R2 and so on
    ReadSite --> Think: pages from that site
    Think --> Finish: has enough
    Think --> Finish: budget or turns used up<br/>(Finish is then the only tool offered)
    Finish --> [*]: a summary, facts citing R numbers, and gaps
```

- **Budgets are enforced in code, not asked for in the prompt.** A researcher's own limit
  and the report-wide limit are both checked before every search; a repeated or empty
  search is refused without spending anything. Search is about 20 times the cost of the LLM
  calls, so this is what keeps a report at about $0.43 (web search $0.35, news $0.04).
- **One failing researcher doesn't fail the report.** It's marked "stopped early" and the
  others carry on; the run only fails if every researcher fails.
- **Facts are pointers, not text.** The writer gets each researcher's summary and *which
  passages* it relied on, then reads and cites the passages themselves, so nothing written
  from a short excerpt reaches the report unchecked.

---

## 6. The fact-check

```mermaid
flowchart TB
    collect["Collect every claim that cites a source<br/>findings, strengths, weaknesses,<br/>SWOT, risks, recommendations"]
    collect --> batch["Check in batches of 12, in parallel<br/>against only the passages each claim cites"]
    batch --> ok{"Backed?"}
    second -- "yes" --> keep["Kept as written"]
    ok -- "yes" --> second{"Second check, a stronger model<br/>(SECOND_CHECK_MODEL): backed?"}
    second -- "no" --> fix
    ok -- "no" --> fix["Writer gets one chance:<br/>rewrite it to match the sources, or drop it"]
    fix --> again{"Re-checked: backed now?"}
    again -- "yes" --> corrected["Kept, counted as corrected"]
    again -- "no" --> removed["Removed"]
    keep & corrected & removed --> prose["Uncited text checked against the claims left<br/>headline, summary, overview, conclusion,<br/>descriptions: rewritten where they say more"]
    prose --> tally["Shown on the report and PDF:<br/>e.g. 35 of 45 backed as written, 6 corrected, 4 removed,<br/>and anything that couldn't be checked"]
```

A failed checker call is tried once more; claims still unchecked are kept but counted, and the
reader is told. With `VERIFIER_MODE` set, a trained cross-encoder scores every claim first:
under `cascade` the claims it is confident about skip the first check, under `veto` it can send
a claim both checks passed to the writer ([VERIFIER.md](VERIFIER.md)); the default, `llm`, is
the diagram above. Passages from a compared company's own website are labelled as such for the
writer and the checker (a self-description stated as fact is "overstated"), and on the report's
source list. A figure the source ties to a period must keep it.

Citations are also checked in code before this: the model cites passage IDs, unknown IDs are
dropped, and the rest are renumbered in reading order, so every number on the page points
to a real source.

---

## 7. Who sees what

```mermaid
flowchart TB
    open["Someone opens a report"] --> how{"How?"}

    how -- "share link /s/token" --> sharer{"Who made the link?"}
    how -- "report page /r/slug" --> signed{"Signed in?"}

    signed -- "no" --> sample{"A featured sample?"}
    sample -- "yes" --> whole["The whole report"]
    sample -- "no" --> notfound["404: the same answer<br/>as a report that doesn't exist"]

    signed -- "yes" --> mine{"In their reports, or a teammate's?<br/>(or a sample, or the admin)"}
    mine -- "no" --> notfound
    mine -- "yes" --> plan{"Their plan"}

    sharer --> plan

    plan -- "Pro, Team, Enterprise, admin<br/>(a team member: the team's plan)" --> whole
    plan -- "Starter (free)" --> trimmed["Free copy: the company and 2 rivals,<br/>no SWOT, risks, recommendations or sources,<br/>Upgrade to Pro placeholders"]
```

Reports are researched once per company and shared by everyone who asks, so plans are
applied when a report is *read*, not when it's made: upgrading shows the whole report at
once, with no new run. The same rule covers the page, the PDF, the emailed PDF and share
links. Starter also has 2 new reports for the life of the account; paid plans have a
monthly allowance.

---

## 8. Where data lives

```mermaid
flowchart LR
    subgraph redis["Redis · fast, on the server"]
        cache["Report cache<br/>expires after 7 days"]
        jobs["Jobs and progress streams<br/>expire after an hour"]
        people["Accounts · password hashes · plans · teams ·<br/>usage · report lists · API keys (hashed) ·<br/>watches · share links · Slack webhooks"]
        ops["Quality checks of live reports · eval results ·<br/>failure counts · admin task runs"]
    end
    subgraph disk["SQLite on the server's disk"]
        archive["Archive: every version of every report,<br/>the passages it was written from,<br/>never changed or deleted"]
    end
    subgraph offsite["DigitalOcean Spaces · private bucket"]
        backups["Nightly at 03:17 UTC:<br/>archive + every Redis key that doesn't expire<br/>kept 30 days"]
    end
    people -- "nightly" --> backups
    archive -- "nightly" --> backups
```

The cache is disposable (any report can be researched again); accounts and the archive are
not, so those are what's backed up. Nothing about who asked for a report is stored in the
report or the archive.

---

## 9. From commit to production

```mermaid
flowchart LR
    push["git push to main"] --> ci
    subgraph ci["CI · every push"]
        direction TB
        be["Backend: ruff, mypy,<br/>380+ pytest tests"]
        fe["Frontend: types, ESLint,<br/>140+ Vitest tests, build<br/>with public pages pre-rendered"]
        ops["Deploy scripts: shellcheck + test harness,<br/>Caddy configs validated, Docker images built"]
    end
    tag["git tag vX.Y.Z"] --> deploy
    subgraph deploy["Deploy · on a version tag"]
        direction TB
        rerun["CI again on the tagged commit,<br/>which must be on main"]
        images["Build both images on GitHub,<br/>push them to ghcr.io"]
        ship["SSH key that can run exactly one command:<br/>unpack the release, pull its images, start"]
        health{"Health check passes?"}
        rerun --> images --> ship --> health
        health -- "yes" --> live["Switch current to the new release,<br/>confirm /api/meta shows it"]
        health -- "no" --> keep["Previous release keeps running"]
    end
```

The backend tests use a fake LLM, fake search and an in-memory Redis, so CI needs no API
keys and no network. The images are built on GitHub, not on the droplet: a build there
shares the live site's memory, and once used it all up (v0.1.152). Rolling back is
re-running the deploy with an older tag, whose images are still in the registry.
