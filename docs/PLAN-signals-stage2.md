# Plan: Signals, stage 2 (significance and delivery)

Status: **built** (A–H), with the recommended decisions: the model moves a score at most one
step, the digest is on and weekly by default, Slack starts at High, and featured companies feed
the public demo. One change from the plan: Workday sites are checked only when a report cites
one (guessing at tenants would mean dozens of requests a company). Written 4 Dec 2026, against
v0.1.91. It follows
[PLAN-signals.md](PLAN-signals.md), section 9. Stage 1 (detection and the feed) is live.

## Where stage 1 left off

- Five companies are tracked in production. Their first checks all succeeded, and nine
  sources hold a baseline. No signals yet: they start with the first change.
- A signal today has a title, a detail line, evidence, and a score from the rules. Nobody
  hears about a signal unless they open the Signals page.
- Two gaps showed up in production:
  - **Few job boards.** Large companies rarely use Greenhouse, Lever or Ashby.
  - **Few apps.** Reports only include App Store data when the researchers looked it up.

## What stage 2 delivers

| | What | Why |
|---|---|---|
| **A** | **Why it matters**: a one- or two-sentence explanation per signal, written by the model from the evidence only, which may also refine the score | A title says what happened; the reader needs to know whether to care |
| **B** | **News stories**: articles about the same event become one signal, "also in 4 outlets" | Today the same story from two outlets with different headlines gives two signals |
| **C** | **SEC figures**: a new 10-Q or 10-K compares revenue, operating income and net income with the year before | Stage 1 only says a report was filed |
| **D** | **Slack alerts** for High and Critical signals, and a **weekly email digest** (or daily, or off) | The feed only helps people who open it |
| **E** | **Recent signals** on report pages, for the companies in the report you track | Signals belong next to the analysis they update |
| **F** | **A public demo feed** for the featured companies, on the landing page | Portfolio visitors can see Signals without signing up |
| **G** | **Alert settings** on the Signals page | One place for the digest and Slack threshold |
| **H** | **More probes** where stage 1 found few: Workday job boards and an App Store search by the company's name | Most large companies only had news |

Out of scope (stage 3): the signals eval set and Performance panel, "What changed since" in
regenerated reports, and score-5 signals moving watches forward.

## A. Why it matters (triage)

**When.** In `check_company`, after new signals are stored. **One model call per company per
run**, covering every new signal scored 2 or more. Signals scored 1 (trivia) are never sent.
If the call fails, the signals keep their rule scores and no "why"; the next run retries any
untriaged signal from the last 3 days (at most 20).

**Context.** Triage needs to know the company. `companies` gains `report_slug`, set when it's
tracked (the report it was tracked from). The worker reads that report from the Redis cache,
or else its latest archived version, and passes in:
- the company's tagline and description,
- its strengths and weaknesses,
- the report's other companies (its rivals),
- each signal's title, detail, before and after values, and date.

**Output** (structured):

```
TriageVerdicts.verdicts: [{signal: id, score: 1-5, category, why: str (≤ 280 chars)}]
```

**Rules, enforced in code, not just asked for in the prompt:**
- **The score moves at most one step from the rule's score.** A 5 from an 8-K item 4.02
  stays 5, and a news story can't jump from 2 to 5. Rules decide what happened; the model
  decides context.
- **Grounding check.** Every number, date and proper noun in `why` that isn't in the
  signal's own evidence (title, detail, before, after) or the company's name and rivals
  drops the `why`. The signal keeps its score, and the model's attempt is logged. This is
  the same rule as the fact-checker's, enforced deterministically, so it costs nothing.
- `why` is plain text, escaped everywhere it's shown, and never contains a link.

**Storage.** New `signals` columns: `rule_score` (the original), `why`, `triaged_at`,
`model`. `score` becomes the final score.

**Cost.** About 3k tokens in and 0.5k out per call, on days with changes only: about $0.01
per company per month.

## B. News stories

Before news events are stored, each title is embedded (`services.embeddings`, already used
for retrieval). A new article joins an existing news signal for the same company from the
last 72 hours when the cosine similarity is ≥ 0.86 (tuned on real headlines in tests):

- The existing signal gains the article in `also` (a JSON list of {url, outlet}), and its
  detail becomes "Also in 3 more outlets".
- A story reaching **3 or more outlets** gets +1 to its rule score: wide coverage is itself a
  signal.
- New table `signal_vectors(signal_id, vector)`, pruned with the signals.

Cost: embeddings for about 5 titles a company a day, a fraction of a cent a month.

## C. SEC figures on new reports

When the rules find a new 10-Q, 10-K or 20-F, the check fetches the company's XBRL facts
(one call to `data.sec.gov/api/xbrl/companyfacts`). It compares the newest period's revenue,
operating income and net income with the same period a year before, reusing the period
logic of `DataSources._financials`. That logic moves into a helper returning numbers, so
reports and signals share it.

- The signal's detail becomes something like "Revenue $24.9B, up 8% on the year; operating
  income $2.1B, down 31%."
- Revenue moving **±20%** or more, or operating income changing sign, gives a score of 4.
- If the facts fail, the filing signal is still stored, without figures.

## D. Delivery

**Who gets what.** The accounts subscribed to a company, each by its own settings. A
team's members share the feed, but alerts go only to the members who track the company,
so nobody gets mail for something they didn't choose.

**Slack** (through the account's existing webhook, `app/watches.py` `post_to_slack`):
- Sent after triage, for signals at or above the account's threshold (default **4**: High
  and Critical).
- **One message per company per run**, with up to 5 signals. Each signal gets its
  significance, title, "why", an evidence button, and a link to Signals.
- Block Kit, escaped with the existing `_slack_escape`.

**Weekly digest email:**
- A new cron in the signals worker, `send_digests`, runs daily at 08:00 UTC. Weekly digests
  go out on Mondays, daily ones every day.
- The email covers everything scored **3 and up** since the account's last digest, grouped by
  company and ordered by significance. Each signal shows its title, "why" and evidence link.
- Plain text and HTML, every value escaped. Same mailer and same rules as the report emails
  (`wants_email`, `address_of`).
- No email when there's nothing to send.
- The subject names the busiest company, e.g. "Signals: Tesla filed an 8-K, and 6 more
  changes".
- The footer links to the Signals settings.

**Settings.** New table:

```
alert_prefs(account, digest ['weekly'|'daily'|'off'] default 'weekly',
            slack_min_score [3|4|5|0=off] default 4, last_digest_at)
```

**Idempotency.** New table `deliveries(account, signal_id, channel, sent_at)` with a primary key
on all three. A retried job, or a digest overlapping a Slack alert, never sends the same
signal twice on the same channel.

**The signals worker gains** the model and embeddings (`build_services`), the mailer, and an
`AccessStore` on Redis (for addresses, Slack webhooks and plans). It still runs one job at a
time, on its own queue.

## E. Recent signals on report pages

`GET /api/reports/{slug}/signals` returns, for the report's companies that the viewer's team
tracks, signals scored 3 and up from the last 30 days, at most 8, newest first.

On the report, a **Recent Signals** section sits after "In the News" (eyebrow "Tracked"). It
uses the same card as the Signals page, plus "All signals →". It appears only when there is
something to show. Free copies, shared links and sample previews never call the endpoint.

## F. The public demo feed

- **Featuring a report** (admin) also tracks its subject under a system subscription
  (`system:demo`), so featured companies are checked like any other. Unfeaturing removes it.
- **`GET /api/signals/demo`** is public, allowed through the access gate like the sample
  reports. It returns the 12 newest signals scored 3 and up for featured companies: title,
  "why", date, source and evidence only. No probes, and nothing about any account.
- **On the landing page**, a "Signals, live" strip under the sample reports shows 4 cards
  and links to Pricing ("Track your own with Pro"). The strip is hidden if the feed is empty.
- **Cost:** about 3–6 featured companies × $0.25 a month.

## G. Alert settings

On the Signals page, a small panel: **Email digest** (weekly / daily / off) and **Slack**
(High and Critical / Critical only / off). If no Slack webhook is set, it links to the
Account page to add one.

Endpoints: `GET` and `PUT /api/signals/settings`.

## H. More probes

- **Workday:** most large companies' career sites are `{company}.wd{N}.myworkdayjobs.com`,
  with a public JSON endpoint behind them.
  - Discovery tries the company's name on Workday's host pattern and keeps the result only if
    the site answers and names the company.
  - The probe counts open roles in total and by location. Workday's API has no team field,
    so the rule for a team appearing or emptying doesn't apply.
  - It's a fixed host pattern, checked like the other sources' names, so it can't be used
    to reach other sites.
- **App Store by name:** if the report had no app, discovery searches the App Store for the
  company's seller name. It keeps the top app only when the seller matches the company,
  never an app that merely shares a word.

## Data model changes

`SignalStore` gains a small migration step: `ALTER TABLE … ADD COLUMN` when a column is
missing, run once when the store opens. Existing rows keep working.

- `companies`: `report_slug`
- `signals`: `rule_score`, `why`, `triaged_at`, `model`, `also` (JSON)
- new tables: `signal_vectors`, `alert_prefs`, `deliveries`

## API changes

```
GET  /api/signals/settings              your digest and Slack settings
PUT  /api/signals/settings              {digest, slack_min_score}
GET  /api/reports/{slug}/signals        recent signals for the report's tracked companies
GET  /api/signals/demo                  public: the featured companies' latest signals
```

Signals in responses gain `why`, `rule_score` and `also`.

## Frontend changes

- **Signal cards:** "why it matters" under the title, "also in N outlets", and a small
  "score refined from Medium" note when the model moved the score (shown on hover, for
  transparency).
- **Signals page:** the alert settings panel.
- **Report page:** the Recent Signals section.
- **Landing page:** the demo strip.
- **Mock API and tests** for all of the above.

## Testing

- **Triage:** a fake model returning out-of-range scores (clamped to ±1), a "why" with a
  number not in the evidence (dropped), a failure (rule scores kept, retried next run), and
  trivia never sent.
- **Stories:** fixed vectors grouping two headlines and keeping a third apart, and the +1 at
  3 outlets.
- **SEC figures:** company facts fixtures for up 8% and down 31%, a sign change, and missing
  facts.
- **Delivery:** Slack sent once at the threshold and not below it, with one message per
  company. A digest overlapping Slack sends each signal once per channel. Weekly digests go
  out on Mondays only. Empty digests send nothing. Every value is escaped (a signal titled
  `<script>`). Team members who don't track the company get nothing.
- **API:** settings validation, report signals limited to the viewer's tracked companies, and
  a demo feed that is public and exposes nothing else.
- **Probes:** Workday discovery accepted and rejected (the wrong company), and the App Store
  seller match.

## Cost after stage 2

| Per tracked company, per month | Cost |
|---|---|
| Stage 1 (news via Tavily; the rest free) | ≈ $0.24 |
| Triage | ≈ $0.01 |
| Story embeddings | under $0.001 |
| SEC company facts on new filings | $0 |
| Digest and Slack | $0 |
| **Total** | **≈ $0.25** |

Pro's 10 companies come to about $2.50 a month against $39, and Team's 50 to about $12.50
against $149. The demo feed adds about $1–1.50 a month.

## Order of work

1. **Store migration and worker context** (model, embeddings, mailer, access). Half a day.
2. **A. Triage**, with the score bound and grounding check, plus the cards showing "why". 1–1.5 days.
3. **D. Delivery**: alert settings, deliveries, Slack, digests, and **G** on the Signals page. 1.5 days.
4. **B. Stories** and **C. SEC figures**. 1 day.
5. **E. Report section** and **F. Demo feed**. 1 day.
6. **H. Workday and App Store discovery.** Half a day to 1 day.
7. **Docs** (DEVELOPMENT, DESIGN section 14, README, the plan's status) and a deploy.

About 5–6 days of work. It could ship in two releases: steps 1–3 first (the "why" and the
alerts are the core), then steps 4–6.

**Done when:**
- A week of real signals for the tracked companies reads well.
- No "why" states anything its evidence doesn't.
- Slack sends no more than about 2 alerts per company per week at the default threshold.
- One week's digest arrives once, on Monday.

## Decisions for you

1. **The model's say over the score:** at most one step from the rules (recommended), or
   free?
2. **Digest default:** on and weekly for everyone who tracks a company (recommended; they
   chose to track, and it can be switched off), or opt-in?
3. **Slack default threshold:** High and above (score 4, recommended), or Critical only?
4. **Demo feed:** track featured companies automatically and show them on the landing page
   (recommended)?
5. **Two releases** (steps 1–3, then 4–6; recommended), or one?
