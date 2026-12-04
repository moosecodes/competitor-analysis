# Plan: Signals (Compete 2.0)

Status: **all three stages built** (section 9; [stage 2's plan](PLAN-signals-stage2.md)). Stage 3
as built: 👍/👎, the Signals section on Performance, the signals evals (13 seed cases, plus an
export of production's snapshot pairs to label), "What Changed Since the Last Version" on
regenerated reports, and Critical signals bringing watches forward. Its done-when (event
precision ≥ 80% on production cases, tracked for a month) needs those cases first. Written 4 Dec 2026, against v0.1.88.

## 1. The idea

Today Compete is a report generator: a report is worth something on the day it's made,
and a watch re-runs the whole report every week or month. **Signals** turns it into
competitive intelligence that keeps working: every tracked company is checked every day,
and you're told when something meaningful changes. Each signal says what happened, links
the evidence, and explains in a sentence or two why it matters.

> **Tesla** · 2 Dec · SEC filing · **High**
> Filed an 8-K: its Chief Financial Officer is leaving (item 5.02).
> *Why it matters:* a finance leadership change in the middle of a margin squeeze usually
> comes before new guidance. Watch the next 10-Q. [evidence]

It suits the product for three reasons:

- **It's the recurring value a subscription needs.** A report is a one-off. A feed that
  notices things for you is worth paying for every month.
- **Most of it is already built.** The structured sources (SEC EDGAR, Internet Archive,
  job boards, App Store, OpenAlex, GitHub) are free and already parsed. Watches, the
  hourly scheduled job, change emails, Slack webhooks, plan limits and the archive all
  exist. News is the only source that costs anything (a Tavily credit a check).
- **It fits the app's main cost rule.** Search is the expensive part, so it's budgeted.
  Signals runs almost entirely on free APIs and spends model calls only on changes it
  has already detected.

## 2. What the user gets

| Where | What |
|---|---|
| **Signals page** (`/signals`, in the header) | A feed of signals across tracked companies, newest first. Filters: company, category, minimum significance. Each card shows the company icon, date, source, title, significance, why it matters, an evidence link, and **Open report** / **Regenerate**. |
| **Track** (on a report) | Tracks the report's company, and optionally its rivals. Shows the sources being checked ("SEC: TESLA INC · Greenhouse board: tesla · GitHub: teslamotors"), each with when it was last checked. |
| **Report page** | A **Recent signals** section for the target and its tracked rivals. A regenerated report gets **What changed since**, built from the signals in between. |
| **Alerts** | Slack straight away for high significance (score 4 and up). A weekly email digest every Monday, optionally daily. |
| **Public demo** | A read-only feed for the featured sample companies, on the landing page. A portfolio reviewer sees the feature without signing up. |

Plans:

| | Starter | Pro | Team | Enterprise |
|---|---|---|---|---|
| Tracked companies | the demo feed only | 10 | 50 (shared by the team) | 200 |
| Slack alerts | no | yes | yes | yes |

## 3. How it works

```
hourly cron ─► due (company, source) pairs ─► check_company job (signals queue)
                                                 │
   probe each source ─► snapshot ─► diff with the last snapshot ─► candidate events
                                                 │
                       dedupe and threshold ─► triage (one model call per company per run)
                                                 │
                         signals table ─► Slack now (score ≥ 4) · digest · feed · report
```

### 3.1 Probes: what to check, per company

A **probe** is one lookup with fixed arguments: `filings("Tesla, Inc.")`,
`jobs("tesla", "tesla.com")`, `github("teslamotors")`,
`pricing_history("tesla.com/pricing")`, `app_reviews("Tesla")`, `news("Tesla")`. Probes are
stored with the company, so every check asks the same question.

**Discovery**, when a company is first tracked:

1. **From its latest report.** Its data sources' URLs already identify each probe: the
   CIK in the sec.gov address, the board in the Greenhouse/Lever/Ashby address, the org
   in the GitHub address, the app id in the App Store address, the page in the Archive
   address. This is deterministic, with no model call.
2. **Otherwise, the source's own resolver** (the same name matching the researchers use:
   SEC by name, job boards from the domain, GitHub from the domain).
3. **Validation.** Each probe runs once. The first snapshot is the baseline and raises no
   signals. A probe that finds nothing is dropped.

The user sees the probes and can remove a wrong one (a wrong job board would produce
false signals). Editing probes is an admin-only fix in the first version.

### 3.2 Snapshots: the sources return data, not just text

Today each source returns `SearchHit`s: text for the researcher, plus display rows. Signals
needs comparable data, so each source is split into **fetch → parse into a typed snapshot
→ render**. The report path renders the snapshot into the `SearchHit` it returns today;
the signals path stores the snapshot. This is the main refactor of
`app/pipeline/datasources.py`, and it doesn't change what reports see.

| Source | Snapshot | Cadence | Changes detected |
|---|---|---|---|
| SEC filings | accession numbers and forms of recent filings, 8-K items, latest annual and quarterly figures | daily | a new 8-K (items named: 5.02 leadership, 1.01 agreement, 2.02 results…); a new 10-Q/10-K with revenue and income changes against the year before |
| Job boards | open roles in total, per team and per location | daily | total moving ≥15% (and ≥5 roles); a team growing or shrinking ≥30%; a new team or location |
| App Store | rating, number of ratings, recent-review average, **version and release notes** | daily | a new version (with its notes); recent reviews dropping ≥0.3 stars against the overall rating |
| GitHub | repositories with stars, latest releases | daily | a new public repository; a release; stars jumping (≥20% in a week) |
| News (Tavily) | article URLs, titles, dates | daily (Pro and up) | new articles, grouped into stories |
| Pricing (Internet Archive) | price mentions per snapshot | weekly | a price mention changing between snapshots (the Archive lags days to weeks, so this is a date, not an alert) |
| OpenAlex | works per year, latest titles | weekly | a burst of new papers; a notable new paper (by citations) |

Rule thresholds live in one table (`app/signals/rules.py`), each with its own tests.

### 3.3 Events → signals

1. **Diff.** Deterministic rules compare the new snapshot with the last one for the same
   probe and produce **candidate events**: source, kind, a fingerprint, the evidence URL
   and the before and after values.
2. **Dedupe.** The fingerprint (`company|source|kind|subject`, e.g. the accession number,
   the app version, the story's normalised title) is unique, so an event is stored once.
   News articles are grouped into one story by title similarity, using the embedding
   model that already exists. A short cooldown per kind stops a flapping job count from
   firing every day.
3. **Triage.** One model call per company per run, over all of its new events. The prompt
   gets the company's context from its latest report (positioning, rivals, its
   weaknesses). It returns, per event: a **score from 1 to 5**, a **category** (pricing,
   product, hiring, leadership, financial, legal, partnership, other) and **why it
   matters** in at most two sentences. The rule is the same as the fact-checker's: only
   what the event says. No new facts, and every number must be in the event's evidence.
   A checker test enforces it.
4. **Store.** Events scored 1–2 are kept but hidden by default ("show all").

### 3.4 Delivery

- **Slack**, through the account's existing webhook (`app/watches.py`, `post_to_slack`), for
  scores of 4 and up, at most one message per company per run.
- **Digest**: a weekly email (Monday 08:00 UTC), or daily if chosen. Signals scored 3 and
  up, grouped by company, through the existing mailer. No PDF.
- A `deliveries` table (`account, signal, channel`) makes sending idempotent: a retried job
  never sends twice.
- **Back to the reports:** a score-5 signal offers **Regenerate**, and for a watched report
  it moves the watch's next run forward (counted like any watch run). Regenerated reports
  get **What changed since**.

## 4. Data model

A new SQLite file next to the archive, `signals.sqlite3`. It's written by the signals
worker, read by the API, and **added to the nightly backup** (`app/backup.py` uploads only
the archive today).

```
companies      key PK, name, website, probes JSON, created_at
subscriptions  account, company_key, created_at, slack_min_score, PK(account, company_key)
checks         company_key, source, next_at, last_at, last_error      -- the schedule
snapshots      id, company_key, probe, taken_at, data JSON, hash      -- only when it changed
signals        id, company_key, source, kind, fingerprint UNIQUE, occurred_at, detected_at,
               title, evidence_url, before JSON, after JSON, score, category, why, model
deliveries     account, signal_id, channel, sent_at, PK(account, signal_id, channel)
```

**Companies are shared.** Ten accounts tracking Tesla cost one check, not ten. A company
with no subscriptions stops being checked, and its data is pruned after 90 days.
Snapshots are stored only when the hash changes. Snapshots older than 180 days are pruned,
keeping the last one for each probe.

## 5. Jobs, and keeping reports fast

The worker runs 2 jobs at once, and reports must never wait behind checks. Signals gets
**its own arq queue and its own small worker container** (`signals-worker`, 1 job at a time,
about 256 MB), with the same image.

| Job | When | What |
|---|---|---|
| `schedule_checks` | hourly cron | Queues `check_company` for each company with a due source (at most 50 an hour, spread across the hour) |
| `check_company(key)` | queued | Probes, snapshots, diff, dedupe, triage, store, Slack |
| `send_digests` | daily cron, 08:00 UTC | Digests that are due (weekly on Mondays, or daily) |
| `prune_signals` | nightly cron | Drops old snapshots and companies with no subscriptions |

Rate limits are per host, in one place: SEC stays under 10 requests a second, GitHub
under 5,000 an hour (with the token), the Archive and App Store are spaced out. A source
that fails backs off (`checks.last_error`, next attempt in 6 hours) and never fails the
others.

## 6. API

```
GET    /api/signals?company=&category=&min_score=&before=   your feed (tracked companies)
GET    /api/signals/demo                                     the featured companies' feed (public)
GET    /api/tracked                                          your tracked companies, with probes and last checks
PUT    /api/tracked/{company}   {from_report: slug}          track (plan limit); runs discovery
DELETE /api/tracked/{company}
PUT    /api/tracked/{company}/settings  {slack_min_score}
GET    /api/reports/{slug}/signals                           the report's companies' recent signals
```

Admin: probe editing, a **Signals** panel on Performance (section 8), and a "check now" task.

## 7. Cost

| Per tracked company, per month | Cost |
|---|---|
| Free sources (SEC, job boards, App Store, GitHub, Archive, OpenAlex), about 150 calls | $0 |
| News, daily: 30 Tavily credits × $0.008 | ≈ $0.24 |
| Triage: about 20 calls (only on days with new events), about 3k tokens in, 0.5k out each | ≈ $0.01 |
| Digest and Slack | ≈ $0 |
| **Total** | **≈ $0.25** |

Plan margins: Pro, 10 companies ≈ $2.50 a month against $39. Team, 50 ≈ $12.50 against
$149. Shared companies make it cheaper. If news costs too much, it can be checked every
other day.

## 8. Measuring it (evals)

The same discipline as the reports: if we can't measure noise, we can't tune it.

- **Detection** is deterministic, so each rule gets unit tests over snapshot pairs (a new
  8-K, a job count moving 14% versus 16%, an app version bump, and so on).
- **A signals eval set**: real snapshot pairs saved from production, labelled as which
  events should become signals and roughly how significant they are. They're replayed like
  the report evals' lookups (`evals/lookups.py`).
  - **Event precision:** the share of produced signals that were labelled real.
  - **Recall:** the share of labelled events caught.
  - **Score agreement:** triage against the labels, within one point.
  - **Grounding:** the independent judge checks that each "why it matters" only uses what
    its evidence says.
- **Live monitoring** on Performance: signals a day, the share scored 4 and up (too many
  means noise), a source's failure rate, and per-signal 👍/👎 from the feed, which
  becomes labels for the eval set.

## 9. Stages

**Stage 1: detection and the feed (no model).** About 1–1.5 weeks.
- Snapshots split out of the data sources, with report output unchanged (the report evals
  confirm it).
- `signals.sqlite3`, discovery, the schedule, the `signals-worker` container and its queue.
- Rules and dedupe, with significance from rules alone (an 8-K item 5.02 is high, a job
  count change is medium).
- `/signals` with filters, **Track** on reports, plan limits, backups.
- *Done when:* tracking Tesla and Notion produces a correct feed for a week, and report
  timings don't change.

**Stage 2: significance and delivery.** Planned in detail in [PLAN-signals-stage2.md](PLAN-signals-stage2.md). About 1 week.
- The triage call and the grounding test, plus news stories.
- Slack alerts, weekly and daily digests, idempotent delivery.
- **Recent signals** on reports, the public demo feed, and the pricing page and docs.
- *Done when:* a week of digests reads well and Slack sends no more than about 2 alerts a
  company a week.

**Stage 3: measured, and linked back to the reports.** About 1 week.
- The signals eval set, replay, and the Performance panel with 👍/👎.
- **What changed since** in regenerated reports. Score-5 signals move watches forward.
- *Done when:* event precision is ≥ 80% on the eval set and tracked for a month.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Noise: a feed of trivia gets muted | Thresholds, cooldowns, hiding scores 1–2 by default, and precision measured and tracked, with 👍/👎 |
| Wrong probe (another company's job board) | Discovery from the report's own sources first; probes shown to the user; validation run |
| The Archive's pricing lag | Labelled "seen in the archive on…", never sent as a live alert |
| Checks slowing reports down | A separate queue and worker container |
| A model inventing why it matters | Same rule as the fact-checker: grounded in the event's evidence, with a test, and the judge in the evals |
| Source terms and rate limits | Official APIs only (SEC fair access with the contact User-Agent, the GitHub API with a token), limits per host, back-off |
| Storage growth | Snapshots kept only on change; pruning; companies shared |

## 11. Decisions for the owner

1. **A separate signals worker container** (recommended), or the same worker with strict
   limits?
2. **Watches:** keep them as they are, with Signals moving them forward (recommended), or
   fold them into Track?
3. **News cadence:** daily for Pro and up (≈ $0.24 a company a month), or every other day?
4. **The public demo feed** on the landing page: yes (recommended for the portfolio)?
5. **Your own company:** later, a workspace setting ("we are Rivian") so that significance
   is judged relative to you. Out of scope for 2.0, but the triage prompt leaves room for
   it.
