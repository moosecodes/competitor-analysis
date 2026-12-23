# Design notes

Why Compete is built the way it is: the decisions that mattered, what each one costs, and
what I'd change next. The system in diagrams is in [ARCHITECTURE.md](ARCHITECTURE.md); setup
and operations are in [DEVELOPMENT.md](DEVELOPMENT.md) and [DEPLOYMENT.md](DEPLOYMENT.md).

## Where it started

The first version was a course notebook
([`notebooks/origin/Multi_Agent_RAG.ipynb`](../notebooks/origin/Multi_Agent_RAG.ipynb)). It was a
straight-line LangGraph pipeline:

```
generate questions → search the web → store answers in ChromaDB → retrieve → draft the report
```

It worked for a demo, but it had four weaknesses that a real product can't have:

1. **No check that the research was enough.** If the searches missed a competitor or
   pricing data, the report quietly left it out, or the model filled the gap from
   memory.
2. **A single shared vector collection.** Evidence from one company's research could
   be retrieved for another company's report.
3. **Citations taken on trust.** Nothing checked that a citation pointed at a real
   source.
4. **Synchronous and single-user.** It took a minute to run, with nothing to show
   while it ran and nothing to stop someone running it 1,000 times.

Each section below fixes one of these, or something found later in production.

## 1. Researcher agents, with a budget

Since 30 November 2026 each company in a report has its own **researcher agent**, all
running at once:

```
plan ─┬─ researcher: the company ─┐
      ├─ researcher: rival 1      ├─ draft → fact-check
      └─ researcher: rival 2…4   ─┘
```

Each researcher runs its own loop with WebSearch, ReadSite for a company's own website, and
Finish: it searches, reads the results, decides what is still missing, and searches again,
until it calls Finish. It also has **structured sources** (`app/pipeline/datasources.py`):
SEC EDGAR filings, a pricing page's history in the Internet Archive, public job boards
(Greenhouse, Lever, Ashby), recent news articles, App Store ratings and reviews, OpenAlex
research output and GitHub activity. Reports kept saying the evidence was too thin for
operations, pricing power and customer sentiment, which is what these cover. Each returns
results shaped like a web search's, so they're numbered, cited and fact-checked like any page,
and all but news are free (news, through Tavily's news search, costs a credit a lookup, about
$0.04 a report), so they have a budget of their own (6 lookups a researcher) instead of
spending searches; the prompt tells researchers to call every one that fits in their first
turn. They call only their own APIs' fixed hosts, check what the model passes in, and send a
page address only to the Internet Archive, so a page the model read can't point the server
elsewhere. Each result also carries its figures as label and value rows (revenue by fiscal
year, open roles by team, App Store rating against recent reviews, prices by date). Those ride
on the source into the report, where **By the Numbers** shows them per company exactly as the
source gave them, never rewritten by the model, and the source list marks them "Primary data".
Data with figures stays in the report even if no claim cites it, numbered after the cited
sources. News articles (up to 5 a lookup, only ones dated in the last three months, since
Tavily's own date limit lets older and undated pages through) carry their date and outlet the
same way and get their own section, **In the News**, each with a thumbnail of the article's
preview image (`og:image`). The worker fetches those after the report is shown as done, so they
never slow it down, and only from public addresses, checking every redirect and pinning the
connection to the address it checked, since the URLs come from the web; it keeps only a small
re-encoded copy, served from this site so readers' browsers never contact the publisher. News came from GDELT at first, but GDELT
refused the server's every request (a 429 even when spaced well apart), so it moved to the
Tavily key the web search already has. Budgets keep it in check: 6 searches for the target,
4 per rival, at most 5 turns each, and 24 searches per report; a researcher that runs out is
made to Finish with what it has. One researcher failing doesn't stop the report. Their pages
are merged into one source list in a fixed order, so citation numbers don't depend on who
finished first, and the writer gets 60 passages, starting with the ones each researcher
relied on most, so every rival keeps its best evidence.

Against the earlier design (below) on NVIDIA, Stripe and Spotify, it profiled more rivals,
cited more sources and lost fewer claims to the fact-check, in about the same time. The
earlier design is still there, as `PIPELINE=v1`:

```
plan → research → review ─(gaps)→ research → review → draft
                         └─(enough)→ draft
```

After each round of research, a **reviewer agent** reads a summary of every passage and
checks it against a fixed list of topics: every named rival, market position, products,
pricing, technology, operations, sentiment, strategy, financials and risks. If any topic
has no credible evidence, it writes targeted follow-up queries for those topics only,
and never repeats a query.

**The budget is part of the design:**
- at most 12 queries in the first round;
- at most 6 follow-ups;
- at most 2 research rounds.

Without these caps, a loop like this can keep searching for as long as the model stays
unsatisfied, and search is the expensive part (see *Cost*). The caps also make the run time
predictable: about a minute and a half, which is long enough to need live progress but short enough
to watch.

## 2. Retrieval scoped to one run, and spread across sections

Every run builds its own **in-memory vector store** and discards it afterwards. There is
nothing to clean up, nothing shared between runs, and no way for one company's evidence
to appear in another company's report.

The research step usually collects more passages than fit in the drafting prompt, so the
draft step picks 40 of them. A single query like "NVIDIA competitive analysis" would favour
whichever topic the web writes about most (usually market share) and starve the others.
Instead, the drafter runs **one query per report section**, plus one per rival
("Broadcom compared with NVIDIA"). It then **interleaves** the results: every section gets
its best passage before any section gets its second. This keeps the pricing and supply
chain sections from going empty.

## 3. Citations checked in code

The model gets passages tagged with source IDs and writes structured output (a Pydantic
schema) in which every point lists the IDs it relies on. After that, code takes over:

- citations to IDs that don't exist are **dropped**;
- the remaining sources are **renumbered 1..n in reading order**, since the schema's
  field order is the page order;
- sources that are never cited are left out of the report;
- a claim left with no citation (it cited nothing, or only IDs that don't exist) is
  **removed**, so "every claim cited" is a guarantee rather than a hope.

The model never writes a citation number itself. Every number on the page is produced by
code and points at a real passage the reader can open. In practice the removal rarely
fires: across the 18 reports in the live cache (839 claims), every claim already carried a
valid citation.

### A permanent record

The cache forgets: reports expire after a week and a regeneration replaces the old one.
So every finished version is also appended to a SQLite archive on disk, with the full
report and a scores table, to study later how companies and their rivals move over time.
It's append-only, holds nothing about who asked, and a failure to write it never touches
the report.

### Report PDFs

Signed-in accounts get each report they run as a PDF by email, and **Save as PDF** downloads
the very same file: one server-rendered PDF per report version, cached, rather than the
browser's print dialog, whose output varies by browser. It's rendered with WeasyPrint from
escaped HTML and SVG charts. The renderer may load only the bundled
fonts, so text taken from the web can't make the server fetch anything. It runs as its own
queued job, after the report is saved, so email can never delay or break a report.

A PDF can't show anything on hover, so nothing in a report is only on hover. The reason for
each score, which the chart shows as a tooltip, is also written out under the score table
("Why These Scores") on the page and in the PDF. Cached PDFs are keyed by a layout number as
well as the report version, so a layout change re-renders them rather than serving old ones.

The battlecards are pages of the report's PDF too, after the conclusion, citing the report's
own numbered sources. They're made in the report job, once the report is shown as done, so
nobody waits for them on the page, and the emails are queued after them, so the emailed PDF
has them. Making them in the same job rather than a job of their own keeps that order without
the email job having to wait on another one.

### Headings in Title Case

Every heading and page title, on the site and in the PDF, is in Title Case by one rule written
twice (`app/titles.py`, `frontend/src/lib/titleCase.ts`): every word capitalised except short
articles, conjunctions and prepositions in the middle, and any word that already has a capital
(API, NVIDIA, iPhone) or is an address (nvidia.com) left alone, so names survive. Headings in
the code are written that way; headings the AI writes (risk and recommendation titles) get the
rule when they're shown. Body text, buttons, form labels and FAQ questions stay in sentence case.

## 4. Guarding against a bad draft

**What happened in production:** one report (an early run on `gpt-4o-mini`) came back with
**no rivals at all**. The model profiled only the target company. The page showed "0
rivals analyzed" and empty charts, because a competitor analysis with no competitors has
nothing to plot.

**The fix has three layers:**
- **Prevent it.** If a draft profiles fewer than 2 rivals, the drafter is asked once more,
  given the rivals the planner found. It keeps whichever draft compares more companies.
  It never fails the run over this: a thin report is better than no report.
- **Explain it.** A report with no rivals now shows a plain note instead of empty
  charts.
- **Recover from it.** Reports with no rivals can be regenerated at any time, without
  waiting out the usual 24 hours.

**The general lesson:** structured output guarantees the *shape* of the response, not
that its *content* is useful. Checks on what actually matters (here, the number of rivals)
belong in code.

## 5. Model and sampling

The pipeline runs on `gpt-6-luna` with **reasoning effort "low"**. Reasoning models only
accept an explicit temperature with reasoning turned off. I compared reasoning off at
temperature 0 against reasoning on (at the fixed temperature 1), and kept "low". The
config refuses invalid combinations at startup instead of failing on the first API call.

The model is recorded on every report. When the configured model changes, older reports
offer a one-click "Regenerate with gpt-6-luna".

**One model checks another's work, if you choose.** Every agent runs on `LLM_MODEL` by default,
which leaves the checkers sharing the writer's blind spots: a misread table the writer makes,
the fact-checker and the "independent" judge can make too. `JUDGE_MODEL`, `FACT_CHECK_MODEL`
and `WRITER_MODEL` give those roles a model of their own (an OpenAI-compatible reasoning model,
on the same settings). The judge comes first: it runs once a report, never changes one, and
only then is its precision figure a second opinion rather than the same model agreeing with
itself. A report records any role that ran on another model (`stats.role_models`), and each
eval run records the models it ran on. Changing the judge changes what precision measures, so
it takes a new eval baseline.

`WRITER_REASONING_EFFORT` and `JUDGE_REASONING_EFFORT` (with the older
`FACT_CHECK_REASONING_EFFORT`) let one role think harder on the same model. The writer's prompt
came first, though: the fact-checker's most common finding was a claim only partly backed (a
strength or SWOT item packing several facts with a passage for one), so the writer is told that
every fact in a cited item needs a passage it cites, one main point per item, and no ranking or
comparison a passage doesn't state.

## 6. Cost

| Per report | Cost |
|---|---|
| Tavily: ~22 advanced searches × 2 credits | ≈ $0.35 |
| Tavily: ~5 news lookups (one a researcher) × 1 credit | ≈ $0.04 |
| The other structured lookups (SEC, Internet Archive, job boards, App Store, OpenAlex, GitHub) | free |
| OpenAI: planning, researchers, embeddings, draft, fact-check (~108k in, ~13k out) | ≈ $0.02 |
| OpenAI: battlecards for 4 rivals, Pro and up (section 11) | ≈ $0.016 |
| OpenAI: the quality check afterwards (section 11) | ≈ $0.005–0.01 |
| Share of a $24/month droplet (shared with 3 other apps) | under a cent at modest volume |
| **Total** | **≈ $0.43** |

**Search costs about 20 times as much as all the LLM calls together.** That shaped three decisions:
- the research budget in section 1;
- **caching every report for 7 days and sharing the cache**: a second person asking for
  NVIDIA gets the existing report instantly, without a new run (it uses one report from
  their allowance, so it's theirs; the samples are free to read);
- **rate limits**: 3 reports per IP per hour (10 on Team and Enterprise), 30 per day across
  the site, and 2 running at once.

## 7. The service around the pipeline

The request's whole path is drawn in [ARCHITECTURE.md, section 3](ARCHITECTURE.md#3-one-report-from-click-to-pdf).

- **The API never runs the pipeline.** A minute-long call inside a web request is fragile
  and blocks a worker process. A separate worker runs the job instead, with its own
  concurrency limit and a 5-minute timeout.
- **Progress is a Redis stream, relayed as server-sent events.** Each event has an ID, so
  a browser that reconnects (sleep, network change) resumes where it left off rather
  than starting over. A page opened after the job finished still replays the full history.
- **Duplicate requests share one job.** An in-flight key per company means two people
  asking for the same company (or one person double-clicking) start one run, not two.
  Both get the report.
- **No run replaces a report it shouldn't.** Reports are shared, so three guards sit where
  they're saved (`Store.save_report`): a report from a different website that the model
  named the same as an existing one goes to its own slug (`nvidia-nvidia-deals-example`), so
  a look-alike site can't overwrite the real company's report; only a run the admin started
  replaces a featured sample (anyone else's refresh or watch gets a dated copy, and the
  sample stays); and a watch re-researches what its report says (company, website, chosen
  rivals), read from the report on the server, never from the request.
- **The health check means "able to work".** `/api/health` returns 200 only if Redis
  answers *and* the worker's heartbeat is fresh. A release whose worker crashes on
  startup fails its own deploy.

## 8. Access and privacy

Every run costs money, so running reports needs an account, and each account's plan
limits how many it can run: plans give credits (200 in total on the free plan, a monthly number on paid
plans), a report costs 100 and an AI-written article's first read 10, on top of per-client and site-wide
limits.

- **Teams:** Team and Enterprise are for several people (`app/teams.py`). Members are on
  the owner's plan, share one allowance (their reports count on the owner's account) and
  open each other's reports, all decided when a request is answered: the plan, the
  allowance and the library each look up the account's team, and only while the owner's
  own plan is Team or Enterprise. Nothing is copied between accounts, so leaving a team, or
  the plan ending, takes effect at once and undoes cleanly.
- **Custom terms:** an Enterprise agreement is data, not code: the admin sets an account's
  reports, seats, watches and rivals per report on top of its plan, and every limit check
  reads plan-then-terms through one function (`BillingStore.limits`), with a team using its
  owner's. The frontend asks the server for the account's rival limit rather than knowing
  the plans' numbers itself.
- **Share links:** "Share link" on a report makes a public, read-only link (`/s/{token}`,
  128 random bits) that opens it, and its PDF, without an account (`app/shares.py`). It points
  at that version in the archive, so it outlives the cache; it shows what the person who made
  it may see (a free account's link shows the free copy, until they upgrade); the same person
  and version always get the same link; they can stop sharing it, and deleting the account
  stops all of theirs. Shared pages are `noindex`.
- **Choosing the competitors:** a report can be asked for with up to 4 rivals by name (2 on
  the free plan), from the search form or "Change competitors" on a report. The planner and
  the writer are told to use exactly those, the researcher team is one per chosen rival, and
  extra rivals the writer adds are dropped. Such a report is cached under its own slug
  (the company's slug with a short code for the choice, `nvidia-8c5j`, so the address stays
  short however many rivals are chosen; found again by the website plus the rivals in any order) and never
  takes the place of the company's usual report: the website still leads to that one.
- **What the free plan shows:** reports are researched in full and shared (one per company),
  so a free account is shown a trimmed copy when it opens one (`app/free_tier.py`): the
  target and its first 2 rivals, no SWOT, risks, recommendations or sources (every citation is
  taken out too, so the copy names no source), and "Upgrade to Pro" placeholders
  saying how much was left out (the report's sidebar greys those sections out, each with a "Get
  Pro" chip). Questions are still answered from the sources behind the parts shown. Nothing
  else names a hidden rival: not the search list, the chosen
  competitors, or the live progress of a run (its other researchers' events are filtered out). The trimmed copy has its own cached PDF, and report emails attach the copy each
  recipient may see. The featured samples, the admin, and paid plans see the whole report;
  upgrading shows it at once, with no new run.

- **Accounts:** anyone signs up with Google (OAuth with PKCE, a nonce, and a single-use
  state stored on the server and tied to a cookie) or an email-and-password account
  (Argon2id hashes, breached passwords refused, the address confirmed with an emailed code
  that only the registering browser can use, password reset by code, rate limits, and no
  way to tell which addresses have accounts).
- **Sessions** are signed, `HttpOnly`, `Secure`, `SameSite=Lax` cookies, re-checked on every
  request: deleting an account or resetting its password signs it out everywhere.
- **The admin** is an account whose verified address is in `ADMIN_EMAILS`: no shared
  admin password to leak.
- **Private reports:**
  - each account sees only the reports it ran or asked for;
  - another account's report returns **404, not 403**, so a URL can't be used to find
    out what someone else researched;
  - the cache stays shared: asking for a cached company adds it to your list without
    revealing who else asked;
  - reports are sent with `Cache-Control: private, no-store`, so a shared computer
    doesn't show one person's report to the next.
- **Public samples:**
  - the admin can make any report a public sample;
  - samples are listed on the landing page and readable without an account;
  - everything else, including starting a run, needs one.

## 9. Deployment

- **Hardened containers:** every container is read-only, drops all Linux capabilities and
  has a memory limit.
- **Isolated Redis:** it's on an internal Docker network with no internet access.
- **Only the web container listens,** and only on `127.0.0.1`, behind a shared edge Caddy
  that handles TLS.
- **Restricted CI access:**
  - pushing a `vX.Y.Z` tag runs CI on that commit, refuses tags that aren't on `main`,
    deploys, and checks that the live `/api/meta` reports the new version;
  - CI logs in with an SSH key that has a forced command and a single sudo rule, so it
    can install a release and nothing else;
  - a containerised test checks that wrapper against injection attempts.

## 10. Testing

The pipeline is tested **without the network**:
- a fake LLM returns canned structured output;
- a fake search returns canned passages;
- fakeredis stands in for Redis.

That makes the tests fast (380+ backend tests in about 12 s), deterministic and free to run
in CI. It also lets them cover the awkward paths: the review loop, the rival retry, invalid
companies, rate limits, private reports, OAuth failures, plan limits and teams, and the
eval harness itself (run with the fake model).

The frontend has a **mock API mode** (`npm run dev:mock`) with a simulated job, so the
whole UI can be developed and demoed without keys. The README's GIF was recorded in that
mode.

## 11. Questions, battlecards, evals and quality checks share one store of evidence

The pages a report was written from are kept with it in the archive (`passages`), numbered as
the report numbers its sources. Three features read them: questions about a report and
battlecards (retrieval over those passages, then the same fact-check as reports), and the
eval cases, which replay them as a fixed web so the whole pipeline can be measured run to run
without search cost or a moving target. Keeping the evidence, rather than only the report,
is what makes "answered from the sources" and "measured on the same evidence" true. The same
passages let every new report be judged after it's made (`app/monitoring.py`): an independent
judge, the evals' own, re-reads a sample of claims against what they cite, so quality is
watched on live reports, not only on the fixed eval cases.

The two measure different things. The **evals** (`backend/evals/`, run from the admin panel)
replay fixed evidence through the current pipeline, so a change to a prompt, the pipeline or
the model is compared like for like against a baseline; they cost a few reports' worth of
model calls and run only when started. The **quality check** costs about a cent, runs on
every report, and can't be compared run to run (every report is a different company), so it
is a trend to watch rather than a test to pass. The judge is a different prompt from the
pipeline's own fact-checker, so it isn't the checker marking its own work.

## 12. Operating it from the admin panel

- **Metrics come from the archive, not counters.** The Performance screen
  (`app/admin_metrics.py`) reads every archived report (time, tokens, searches, sources, the
  fact-check's results), so the figures survive the cache and need no instrumentation that
  could drift. Only what isn't archived is counted: failed runs, by step, kind and service,
  per day.
- **Server tasks are a fixed list, not a shell.** Backups, eval runs, exporting eval cases and
  clearing the PDF cache are buttons (`app/admin_tasks.py`), each a Python function the worker
  runs with progress and a log, never a command line built from input. Each card says what
  it's the same as on the droplet, and whether it's read-only, changes data or costs money
  (those ask to confirm). One run of each at a time.

## 13. Being found by search engines

The app is a single-page React app, and many crawlers don't run JavaScript. So the public
pages are **rendered at build time** by the real app in jsdom (no second copy of the content
to keep in step), and featured report pages are **filled in by the API** per request, with
the report as plain HTML and `Article` data, falling back to the plain shell if the API can't
answer. Everything behind an account, and every shared link, is `noindex`: being found is for
the samples and the marketing pages, never for someone's research.

## 14. Signals: from reports to tracking

A report is worth something the day it's made; a watch re-runs it monthly. Signals checks
each tracked company's public sources every day and records what changed, which is the
recurring value a subscription needs. Three choices shaped it ([the plan](PLAN-signals.md)):

- **Rules first, the model later.** Whether a change happened is deterministic (a new 8-K's
  accession number, a job count over a threshold), so it's detected in code, tested, and
  free. The model's job (stage 2) is only to judge why a change matters, on changes already
  found, under the fact-checker's rule: nothing the evidence doesn't say.
- **Its own worker.** The report worker runs two jobs at once; a slow SEC or Archive check
  in that queue would hold up someone's report. Checks get their own queue and container,
  one at a time, and the API's health check reports it without depending on it.
- **The model weighs, code decides.** Triage (stage 2) explains why a change matters, but its
  score may move only one step from the rules', and any figure or name in its "why" that the
  evidence doesn't contain drops the "why": the fact-checker's rule, enforced in code for free.
- **Measured like the reports.** A feed of trivia gets muted, so noise is a number: the signals
  evals replay labelled snapshot pairs (precision, recall, score agreement, and a judge on each
  "why"), 👍/👎 in the feed become new labels, and Performance shows the share scored High.
- **Probes from the report.** What to check for a company comes first from its report's own
  structured sources, whose addresses name the filer, the board and the org, so it doesn't
  guess (a wrong job board would raise false signals). Companies are shared across accounts:
  one check however many track it.

## 15. A front page that reads like a business news site

Signed in, the home page is a briefing: the newest news story with a picture leads, then the
top stories, your signals, and highlights from the reports (a report's headline, the biggest
revenue growth, the biggest score change since the last version, a high risk), with a ticker
under the header on every signed-in page (switched off for now: `SHOW_TICKER` in
`frontend/src/components/Layout.tsx`). Everything on it comes from reports already made, so
it costs nothing to serve and gets richer with every report anyone runs. The choices:

- **Every report, except customers who pay for privacy.** Stories come from every report on
  the site, so even a new account's front page is full. A story opens the article itself in a
  new tab; its report is a separate link, which adds the report as typing the company's
  website does: one report from the allowance, unless it's already the account's or a sample. Stories and ticker items are taken in turn from each report,
  since one report's news covers its rivals too and would otherwise fill the page. A report that only Team or Enterprise accounts
  asked for stays off everyone else's front page: those customers' research is theirs. Who
  asked for a report is never shown. Safe by default: a report appears only once its privacy
  has been decided (by the worker, or from the archive's record of its creator the first time
  the briefing meets it), so there's no window in which a private report can leak. A featured
  report is the exception: it's already a public sample on the landing page.
- **Free tier as a teaser, not a giveaway.** Starter sees the news and public figures (facts,
  and the reason to subscribe) but not what the paid report adds: no risk highlights except a
  featured sample's, and the signals panel is a blurred placeholder with a count, never real
  signals. Signals themselves are a paid feature end to end: the API refuses Starter accounts.
- **Figures only as their sources gave them.** The ticker's numbers are the reports' structured
  data (SEC filings, the App Store, job boards); a change is shown only where the source gives
  both years, never estimated. Live stock quotes were left out: every free market-data plan
  forbids showing quotes in a paid product, and a display licence is a contract, not a key.
- **Short headlines from the model, checked in code.** One small call per report shortens its
  headlines for the ticker, under the fact-checker's rule (only what the headline says); a line
  that comes back empty, too long or misnumbered is replaced by a rule-based cut, so the
  ticker never waits on, or depends on, the model.
- **Not every "news" result is news.** News searches return section pages and quote pages too
  ("Google News", "Blog | Microsoft AI", "AMD Stock Price Today"); an address without a date,
  id or slug, or a quote-page title, doesn't make the front page.
- **Credits always in view.** Every signed-in page shows how many reports are left this period
  (a month on a paid plan, the account's lifetime on Starter), amber near the end, red at none;
  adding a report someone else made counts like making one (it's then yours), opening your own
  doesn't.
- **Fast and calm.** The shared part is built once and cached for ten minutes, with only the
  signals per person; the ticker pauses on hover, focus or its own button and stands still for
  anyone who asked their device for reduced motion.

## 16. Choosing the competitors before the report

Every new report now starts with a choice: the company's competitors, found from its own
website (up to 10, each with why it competes), with what its usual report compares ticked.
Starter picks up to 2 (what a free report shows), Pro and Team 4, Enterprise 8.

- **One discovery call, cached.** Reading the site and asking the model costs about 2 cents and
  4 to 6 seconds; the list is kept a week per website, so the next person to look at the same
  company gets it at once. Tried before shipping on NVIDIA, Stripe and HubSpot: the obvious
  leaders first (AMD and Intel; Adyen and PayPal; Salesforce and Zoho), then real challengers.
- **Keeping the suggestion keeps the shared report.** A report on chosen competitors has always
  had an address of its own, so it never replaces the company's usual report. If every report
  went through a choice, every report would become one, and a company's page would stop
  updating. So the server compares the choice with the suggestion it made: the same set is the
  company's usual report (opened at once if a fresh one exists), anything else a comparison
  of its own. The server decides, so no one can put odd rivals on the report everyone shares.
- **Never a dead end.** If the search or AI service is down, or nothing usable comes back, the
  report starts anyway with the AI choosing, as before.

## 17. An article written from each report

Read Article on a report turns it into a one-page news story, and the newest one leads the
front page with an AI-generated picture (`app/articles.py`). The choices:

- **Once per report version, for everyone.** The first reader starts it; the worker writes it
  in under a minute while a loading screen shows what it's doing; everyone after gets it at
  once, and the front page leads with it. A regenerated report gets a new one when it's next
  asked for. Cost: one model call and one image per report version.
- **A model of its own.** Articles are written by `ARTICLE_MODEL` (`gpt-6.2-sol`), a stronger
  writer than the reports need, since there's one article per report version and people read
  it as prose; reports stay on `LLM_MODEL`.
- **Only what the free copy shows.** The writer gets the headline, summary, findings,
  profiles, scores, conclusion and news, not the SWOT, risks or recommendations, so the article
  can go to anyone who may open the report without giving away the paid sections.
- **Figures checked in code.** Every number in the article must appear in the report; the
  writer gets one chance to fix those that don't, then any sentence still holding one is
  dropped (and a headline gives way to the report's own). It quotes no one: there were no
  interviews.
- **A realistic picture that can't be mistaken for news photography.** The writer describes a
  scene from the company's industry; the image model is told never to show a real person,
  product, logo, building or any text, and the picture is labelled as AI-generated wherever it
  appears. Without `IMAGE_MODEL`, or if it fails, the article goes out without one.
- **Among the news.** Every article written from a report on the front page is listed on All
  Stories with the news, by the day it was written, marked AI-written and opening its own page.

## 18. Built for the CEO

The research was good; a CEO needs less to read, "so what for us?", and confidence it stays
theirs. Six choices:

- **Private by default for anyone who pays** (`app/briefing.py`). The front page drew on every
  report but Team and Enterprise customers'; a Pro customer researching an acquisition target
  would have seen it in others' stories. Now any paid plan's report is off the front page unless
  its owner shows it, the admin's own reports (the site's research) stay public, and the rule's
  change re-decided every report once, at start.
- **Your company as the anchor** (`app/your_company.py`). One setting; each report then says
  where you stand, the threats and openings, and three moves. Cached per report version and
  company, written decisively (one caveat at most), figures checked in code; a free account's
  is written from the free copy, so the paid sections stay paid.
- **The Monday brief** (`app/brief.py`). The signals already scored and triaged, turned into
  three changes, why, and an action, by email: CEOs don't log in to read a feed. It replaces
  the weekly digest for those who get it, and never repeats a signal.
- **A board deck** (`app/board_deck.py`), built from the report without a model: instant, free,
  and nothing in it the report doesn't say. Plain, editable slides to drop into a template: the
  whole report (a slide per company, two charts, every finding, risk and recommendation, the
  figures, the news and every source), checked rendered in LibreOffice. On Pro and up (at first it was
  Executive's alone).
- **Products and sales** (`products` in the report). The planner, the researchers and the editor
  look for each product line's sales; the writer lists them with the period, "Not disclosed"
  where the sources name a product but no figure; the fact-checker checks each row like any
  claim, and drops (never rewrites) one its sources don't back, since a row of figures rewritten
  into a sentence would lose its shape.
- **Wikidata for private companies** (`CompanyProfile`): founding, headquarters, employees,
  revenue, founders, leadership. Matched by the company's own website, so a name alone never
  picks the wrong entry; only current roles; a generic User-Agent, never SEC's contact.
- **An Executive plan** at $249/month, by request until it has a Stripe price (`STRIPE_EXECUTIVE`
  then opens checkout): what a CEO pays for is the brief and privacy, not more credits.
  Credits are shown as reports too ("about 22 reports"), since that's what a CEO counts.
- **Your market first.** Signed in, the front page's top stories lead with news from your own
  reports and your company's ("Your Market"), then the rest.
- **Branded decks.** A brand colour on Your Company replaces the deck's blue, its logo goes on
  the title slide, "Prepared for" names it.
- **Plain names.** "Daily alerts" (signals) and "Re-run monthly" (watching) say what each does,
  where "Track" and "Watch" left people guessing which was which. The brief's empty page turns
  alerts on for your company and its rivals in one click, and can email you this week's now.

## 19. One score per company, shared by every report

Comparing MLB, NBA and NFL showed the problem: each league's own report said it led. The writer
scored every company "relative to each other" in one call, from passages chosen mostly about
the report's own company (eight retrieval queries about it, one per rival, and a bigger search
budget), so the report's company always had the most evidence, and nothing tied one report's
numbers to another's. Generating a full report for each rival would have balanced the
evidence but not the numbers: separate writing runs still disagree. So (`app/pipeline/scoring.py`):

- **Each company is scored on its own evidence,** from its own researcher only, on a fixed
  scale with defined levels (9-10 the clear leader in its market, 5-6 the middle of the pack),
  without being told which report it's for. Where the evidence says nothing, it scores 5 and
  says so, rather than rewarding or punishing what it can't see.
- **Then all are compared side by side.** One call sees every company's scores and reasons
  and moves only what's out of line; scores already published by another report are fixed
  reference points.
- **A company's scores are reused by every report for 7 days.** Consistency is the point, so
  it wins over freshness inside that window; the writer is handed the scores and must not
  contradict them, and the report gets them whatever the writer wrote.
- **Reports already made** are re-scored the same way by a server task, from what they say
  about each company (their research passages weren't kept), oldest first. Only the scores and
  their reasons changed; a report's text changes when it's next regenerated.

Checked with the real model on the three leagues in two orders: both ranked NFL, then the NBA,
then MLB, with averages within 0.2; with the cache the reports then agree exactly. It costs
about six small model calls for a report whose companies are new, and none for those already
scored.

## 20. Rivals' reports start from research already done

Every report's run already researches each rival: one researcher per company. A rival's full
report then researched it all again: the same searches paid for twice, and minutes of waiting.
So each company's research is kept for a day (`app/pipeline/evidence.py`), and a rival's report
starts from it. Its researchers count those searches against their budgets, so the companies
the two reports share aren't searched again. The new report's own company gets the rest of its
larger budget, with the earlier research in front of it so it only looks for what's missing. A
rival's report costs about a third of a new one. Only rivals' reports start from it: a report
someone asks for directly, or regenerates, is researched afresh, because that's what they asked
for.

For a while every paid report's rivals' reports were also made ahead in the background, on a
worker of their own, so the button would open one at once; that was taken out again. A rival's
report is made when someone asks for it.

## 21. A report page you can act on at a glance

The top of a report answers "where do we stand, and what can I do about it" before any reading:

- **The header** carries only what a signed-in person uses every visit, its links in
  alphabetical order (API, Pricing, Reports, Signals). Upgrade shows only on Starter; a paid
  plan's way up is a quiet link on the Account page, since a paying customer shouldn't be sold
  to on every page. The admin's release and model chip moved to the footer.
- **Your Competitors**, under the header: each rival on one line with Track, Full report and
  Battlecard in aligned columns (one grid, so the buttons line up), the same buttons as its card
  further down and in step with them.
- **Downloads** (PDF blue, Excel green, the board deck orange, as their apps are) beside
  **Updates and Visibility**, whose toggles are tinted orange while off, as an invitation, and
  blue once on, so on and off differ by more than a word.
- **Scores that explain themselves.** Dimension by Dimension says under each row what the
  dimension measures, in plain words that expand on the scorer's own definitions (`SCALE` in
  `app/pipeline/scoring.py`), and what the 1 to 10 scale means. Its rival can be chosen right
  there as well as above the radar; both choose the same rival.
- **The board deck is on Pro too**, not only Executive, so a Pro account can take a
  report into a meeting.

## 22. Checking what the reader sees first, not only what's cited

The fact-check used to cover only cited claims. A review of what it left out found the gaps a
reader would care about most, and each is now closed:

- **The prose.** The headline, summary, sector overview, conclusion and company descriptions
  carry no citations, and they're what a reader reads first (the headline also feeds the front
  page and articles). They're now checked against the claims that survived the fact-check and
  the shared scores, and any part that says more is rewritten to say only that. Checking prose
  against checked claims, rather than against every source, keeps it one cheap call.
- **A lenient checker.** The independent judge accepted about 81% of what the checker had
  passed at 95%. Every claim the checker passes is now checked again by a stronger model, whose
  "no" stands, and a correction has to satisfy it too. The cost is one more call on part of the
  claims; the price is the judge's independence if it runs on the same model, so the app warns
  when it does. The judge moved to `gpt-6.3-astra`, from another model line than either checker.
  From v0.1.145 the two swapped roles: `gpt-6.3-astra` is the second checker and `gpt-6.2-sol`
  the judge, still a model no checker uses. Precision under the new judge is a new series; its
  baseline (3 runs on v0.1.147) is <!-- f:exp14.precision -->78.1%<!-- /f --> precision and <!-- f:exp14.recall -->17.5%<!-- /f --> recall.
- **Failures told, not hidden.** A failed checker call is tried again; claims still unchecked
  are kept (a finished report isn't thrown away for one timeout) but the reader is told how many.
- **Who's speaking.** "Backed" used to mean only that a source said it, even when the source was
  the company's own marketing. Pages on a compared company's own website are now labelled for
  the writer, the checker and the reader, and a self-description stated as fact is overstated.
  A figure keeps the period its source gives it.
- **Thin evidence shown.** The scorer already gave a 5 when the evidence said little; it now
  flags it, and the chart draws it hollow, so a cautious middle score doesn't read as a finding.
- **Measuring all of it.** The evals judge every claim instead of 15 a case, and measure recall
  (the important facts in the evidence the report states), so a change can't look better by
  saying less. Live monitoring still samples 15 a report, to stay cheap.

None of this is measured yet: it needs eval runs against the current baseline before its effect
on precision, claims a report and cost is known (RESULTS.md, "Keeping it up").

## What I'd do next

- **Alerts on quality.** Live monitoring is on the admin panel; an email or Slack message
  when a day's judged precision falls under the baseline would close the loop.
- **More eval cases.** There are 12 now, across sectors from AI labs to sports leagues; a few
  dozen would allow a much tighter tolerance than 10 points.
- **Better data sources.** Pricing-page history, job postings, review sites and SEC
  filings would add evidence that a general web search doesn't find.
