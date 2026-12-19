# Compete as a product

The [README](../README.md) is about the AI system and how its quality is measured. This page is
the product built around it: who it's for, what each plan includes, how reports stay current,
and what a report costs to run. The code for all of it is in the same repo; the design reasons
are in [DESIGN.md](DESIGN.md) (§7 onwards).

| The landing page | A sample report |
|---|---|
| ![The landing page in the dark theme: "See Where Any Company Stands Against Its Rivals", a sign-in form, and cards for the sample reports](images/landing.png) | ![The NVIDIA sample report: headline, rivals analyzed, sources cited, web searches, time taken, the fact-check result and the scorecard](images/report-dark.png) |

## What's in it

accounts, Stripe billing, a public REST API, battlecards, and **Signals**
(daily checks on tracked companies, on paid plans). Signed in, the home page reads like a
business news site: a lead story, top stories, signals and report highlights from every
report on the site (a ticker of figures and shortened headlines under the header is built,
and switched off for now). Each
report can be read as a one-page news article, written by the model from the report (every
figure checked against it in code) with an AI-generated picture; the newest leads the front page.

![In the News: recent articles for the NFL, the NCAA, the Premier League and the NBA, each with a thumbnail of its preview image, or the outlet's icon where it has none](images/news.png)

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
([app/watches.py](../backend/app/watches.py)). After each run the account gets a "what changed"
email (and a Slack message, if set up): the overall score, each dimension that moved, rivals
added or dropped, both headlines, and the new PDF. With Slack connected, every finished report
posts there too (new or regenerated, saying who asked for it). Each run counts as one report against the
plan's allowance; when the allowance is used up, it tries again the next day. Pro has 5
watches, Team 25, Enterprise 100.

**Tracking signals** watches public sources every day, without re-running the report
([app/signals/](../backend/app/signals/)). What to check comes from the report's own sources,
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
