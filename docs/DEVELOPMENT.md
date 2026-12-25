# Development

## Local development: the pipeline

Every change goes through the same four steps, the last of which is the only one that
touches production:

| Step | Command | What it is |
|---|---|---|
| 1. Build it | `make dev` | The whole app on your machine with live reload, at http://localhost:5173 |
| 2. Check it | `make check` | Every lint, type check and test CI runs (`make check-images` adds the Docker images) |
| 3. Rehearse it | `make prod-local` | The production containers, built from your working tree, at http://localhost:8110 |
| 4. Ship it | commit, `git tag vX.Y.Z`, push the tag | The deploy workflow re-runs CI on the tag and deploys it |

**You need** Docker Desktop (running), [uv](https://docs.astral.sh/uv/), Node.js 24, and
Pango for the report PDFs (`brew install pango`). Then, once:

```bash
cp .env.example .env    # and fill in the keys
```

`.env` is your local settings file (gitignored). `.env.example` lists every setting the backend
reads (`backend/app/config.py`), grouped and commented, with each optional one commented out at
its default; `deploy/compete.env.example` is the same for production. It uses the same OpenAI, Tavily, Google
and Resend keys as production, with `ADMIN_EMAILS` set to your own account's address so you
can open the admin panel locally. Accounts live in the local Redis, so you sign up once
locally too. Two things to know:
generating a report locally spends real OpenAI and Tavily credits, and with Resend set up,
real emails (codes, report PDFs) go out from your machine.

### `make dev`: the app with live reload

Starts four things in one terminal, each line of output prefixed with its name:

- **Redis** in Docker (container `compete-dev-redis`, on port 6380, data kept in a volume);
- **the API** (`uvicorn --reload`, port 8000): Python changes restart it;
- **the worker** (`arq --watch`): Python changes restart it;
- **the frontend** (Vite, port 5173): changes show in the browser at once. It proxies
  `/api` to the API, so open http://localhost:5173.

Without Google sign-in or email accounts in `.env`, the local app is open (no sign-in).
With them, sign up as on the live site; the addresses in `ADMIN_EMAILS` get the admin
panel. Generate reports, share them, open the admin panel: everything works as on the live site. Ctrl-C stops
all four; Redis keeps running with its data for next time (`make dev-stop` stops it).
The report archive goes to `.local/archive.sqlite3`. Nothing is shared with production.

Google sign-in works locally once `http://localhost:5173/api/access/google/callback` is an
authorized redirect URI of the OAuth client (Google Cloud Console > Credentials), with
`PUBLIC_URL=http://localhost:5173` in `.env`. Use Chrome or Firefox: the sign-in cookies
are `Secure`, which those browsers allow on `http://localhost`.

For UI work without the backend or API keys, `make mock` serves the frontend with a
fictional sample report and simulated jobs (see Frontend below).

### `make check`: what CI checks

Runs what CI runs ([`scripts/check.sh`](../scripts/check.sh) follows
[`ci.yml`](../.github/workflows/ci.yml)), and stops at the first failure: the backend's ruff,
mypy, pytest and the docs' figures check; the frontend's type check, lint, tests (with their
documented count, `docs/facts.json`) and build; and the deploy scripts' ShellCheck and test
harnesses. Installs are locked as in CI: `uv sync --frozen`, and `npm ci` whenever
`package-lock.json` changed since `node_modules` was installed. ShellCheck is skipped, with a
warning, if it isn't installed (`brew install shellcheck`), and the harnesses if Docker isn't running. `make check-images` also validates
the Caddy and compose files, builds the production images and renders a PDF inside the api
image (slower; needs Docker).

### `make prod-local`: the production stack on your machine

Builds the production images from your working tree and runs them with
`deploy/compose.production.yaml`: the same read-only containers, networks, Caddy config
and settings as the droplet. Only the address (http://localhost:8110) and the data differ:
`deploy/compose.local.yaml` uses local Docker volumes (`compete-local-redis`,
`compete-local-archive`) instead of the droplet's folders. The header shows the version
as `local-<commit>` (with `-modified` for uncommitted changes).

```bash
make prod-local         # build and start; run again to pick up changes
make prod-local-logs    # follow the logs
make prod-local-down    # stop (the volumes keep the data)
```

Settings come from `.env`, like `make dev`. Google sign-in here needs
`http://localhost:8110/api/access/google/callback` as another authorized redirect URI.

### Run the pieces by hand

`make dev` is these, with `REDIS_URL=redis://localhost:6380/0` and
`ARCHIVE_PATH=.local/archive.sqlite3`:

```bash
docker run -d --name compete-dev-redis -p 127.0.0.1:6380:6379 redis:7.4-alpine
cd backend && uv run arq app.worker.WorkerSettings --watch app     # terminal 1
cd backend && uv run uvicorn app.main:app --reload --port 8000     # terminal 2
cd frontend && npm run dev                                         # terminal 3
```

The API alone: `curl -s localhost:8000/api/health`, and interactive API docs at
http://localhost:8000/api/docs.

## Run the pipeline once (no Redis needed)

```bash
uv run python -m app.cli NVIDIA --out reports/nvidia.json
```

Progress prints to stderr, followed by sources cited, research rounds, time
taken and token usage.

## Frontend

```bash
cd frontend
npm install
npm run dev        # http://localhost:5173, proxies /api to the backend on :8000
npm run dev:mock   # no backend needed: a fictional sample report and a simulated job
```

In mock mode, typing a name (say "Northwind") offers made-up matches to pick from ("asdf"
finds none); the website `northwind.example` opens the cached sample report, `asdf.com` shows
the invalid-company error, `quota.com` shows a search-service failure (out of credits), and any
other website (or a picked match) runs a ~12 second simulated job. The sample
data (`src/test/fixture.ts`) is invented, uses `.example` domains, and is never part of
the production build.

`npm run build` type-checks and builds into `dist/`. In production, `frontend/Dockerfile`
copies that build and `deploy/Caddyfile` into a `caddy:2-alpine` image. Set
`VITE_REPO_URL` at build time to show a "Source on GitHub" link in the header and footer; production sets
it to the public repo (`deploy/compose.production.yaml`, overridable with `COMPETE_REPO_URL`).

Design notes:
- Colours are CSS variables in `src/index.css` with selected values for three themes: sunset
  (neon pink and sunset orange on deep purple, the default), light and dark. The header's
  toggle steps through them and shows the theme in use; every theme prints with the light
  values. Components use roles (`bg-surface`, `text-ink-2`), never hex, so a theme is one
  block of values.
- The look is glass and glow: `.card` is a translucent surface that blurs a slow aurora fixed
  behind every page (`body::before`), with a faint two-colour gradient edge and a glow on
  hover; the main buttons carry `.glow`. Each theme sets `--glass`, `--glass-edge` and
  `--aurora` (the strongest that keeps `--ink-3` at 4.5:1 where the aurora peaks). Reduced
  motion stills the aurora; print drops all of it.
- The positioning chart shows the target company in blue, one chosen rival in orange
  and everyone else in grey. That pair is validated for colour-vision deficiency, and
  the score matrix below it is the full table view. Below that, "Why These Scores" lists
  every company's reason for every score as text, so nothing depends on colour or hover.
- Every text colour and heatmap cell meets 4.5:1 contrast in both themes.
- The report's header has a scorecard (`components/report/ScoreSpotlight.tsx`): the company's
  average score as a ring, where it ranks, every company's average as a bar (the company
  blue, its strongest rival orange) and its strongest and weakest dimension, each value also
  as text. Its ring and bars draw in once with CSS, so reduced motion shows them finished.
- A running report's page (`pages/JobPage.tsx`) shows how far along it is as a percentage,
  worked out from the steps' events (research fills by its searches), so a reload, which
  replays them, lands on the same figure; a bar per step; a card per researcher with its
  searches against the busiest one's; running totals; and the latest searches.

### The docs site (/docs)

The README and the reader-facing docs (`docs/*.md`, not the plans) are also published at
[/docs](https://compete.moosecodes.net/docs/) with [VitePress](https://vitepress.dev), in the
Sunset colours. The markdown files stay the source: edit them as before. `npm run build`
builds the site into `dist/docs/` (`npm run build:docs` on its own), and
`npm run docs:dev` previews it with live reload.

- `frontend/docs-site/prepare.mjs` copies the docs into `docs-site/content/` (not committed),
  each with its route (`docs/RESULTS.md` is `/docs/results`); its `PAGES` lists the ones
  published. Links between them become site links, links to code become GitHub links, and
  placeholders such as `<model>` are escaped, since VitePress reads each page as a Vue template.
- `docs-site/check-links.mjs` runs after the build: a link from a docs page to a page that
  doesn't exist fails it. (VitePress puts its `/docs/` base in front of every link starting
  with `/`, so the config's links to the app are written `/api`, for `/docs/api`, and `../`.)
- `docs-site/.vitepress/config.mts`: the sidebar, search, and GitHub-style heading anchors, so
  links written for GitHub land on the same headings. The site's Content-Security-Policy allows
  no inline scripts, so the page data is a separate file, and there's no light/dark toggle.
- Mermaid diagrams (code blocks marked `mermaid`) are drawn in the browser by
  `docs-site/.vitepress/theme/mermaid.ts`, in the Sunset colours; Mermaid loads only on a page
  that has one. It's Mermaid's own browser build (`mermaid.min.js`, copied in as it is), never
  bundled: bundling it (about 200 chunks) made the web image's build use up the server's
  memory, and the server stopped answering until it was power-cycled (v0.1.152, 23 Dec 2026).
- The app's API reference is at `/docs/api`. Caddy serves the docs' clean URLs (`/docs/results`
  is `docs/results.html`), sends `/docs` to `/docs/`, and answers a docs page or file that
  doesn't exist with the docs' own "not found" page and a 404. The headers and footer link to both.

## API

| Method | Path | Result |
|---|---|---|
| `GET` | `/api/access` | `{required, granted, role, google, email, identity}`: whether accounts are set up (so the app needs one), whether this browser is signed in, as `visitor` or `admin`; whether Google sign-in and email accounts are set up, and who is signed in (`{kind: "google" \| "email", name, email}` or `null`) |
| `GET` | `/api/access/google?next=/path` | `302` to Google's sign-in, which signs up or in: anyone may make an account |
| `GET` | `/api/access/google/callback` | Google sends the visitor back here; `302` to `next`, or to `/login?google=cancelled\|error` |
| `POST` | `/api/access/account/…` | Email accounts: register, confirm, sign in, reset a password (see **Email accounts** below). All open to anyone |
| `POST` | `/api/access/logout` | `204`; clears the sign-in cookie |
| `PUT` | `/api/admin/reports/{slug}/featured` | Admin only: `{"featured": true}` makes a report a public sample (never expires); `false` stops (it expires after `REPORT_TTL_HOURS`). `204`, or `404` if there's no such report |
| `POST` | `/api/plan-requests` | Public (the pricing page): `{plan: starter\|pro\|team\|enterprise, billing: monthly\|annual, email, name?, company?, note?}`. Records a request (billing isn't connected); `201`, `422` for a bad email or plan, `429` after 5 an hour from one client |
| `GET` | `/api/admin/plan-requests` | Admin only: plan requests, newest first, with the account (if signed in) and IP |
| `GET` | `/api/admin/users` | Admin only (`app/admin_users.py`): each account with its plan and team, `sign_ins`, `visits`, `views`, reports generated and this period's `used` against `limit`, `watches`, `tracked`, `api_keys`, the browser last used, and every IP seen (`{ip, events, first_seen, last_seen}`, newest first): the account's own record of its last 50 IPs (`account:{key}:ips`, deleted with the account) merged with the activity log |
| `GET` | `/api/admin/accounts` | Admin only: each Google and email account (the admin's too) with `sign_ins`, `visits`, `views`, `first_seen`, `last_seen` and the `reports` it generated (`{slug, generated_at, company}`; `company` is `null` once the report has expired) |
| `GET` | `/api/admin/log?limit=` | Admin only: activity, newest first (`google`, `email`, `visit`, `view_report`, `generate`, `logout`, `failed`; older entries also `login` and `guest`, from the access codes and guests there used to be) with IP and user agent |
| `GET` | `/api/meta` | `{version, model}`: the release name and the model reports are written with |
| `GET` | `/api/health` | `200 {"status":"ok"}` when Redis and the worker are up, else `503` |
| `GET` | `/api/reports` | `{featured: [...], recent: [...]}` report summaries, each with `model`, `generated_at` and `expires_at` (`null` = never). Shown on the home page. With accounts set up, `recent` is only the caller's own reports (all of them for the admin) |
| `GET` | `/api/reports/{slug}` | Full report JSON, or `404`: also for another account's report. An old slug that was replaced returns the new report (check its `slug`) |
| `GET` | `/api/reports/{slug}/pdf` | The report as a PDF (`attachment`), for whoever may open the report: the file **Save as PDF** downloads and the email attaches |
| `GET` | `/api/reports/{slug}/rivals` | Signed in, for whoever may open the report: each rival's `{name, website, slug}` (`slug`: its own report, when cached and this account may open it), and `free` (getting the others costs nothing here) or `upgrade` (it would on a paid plan) (`app/rival_reports.py`) |
| `POST` | `/api/reports` `{website, competitors?, refresh?, replaces?, rival_of?}` | `200 {status:"ready", slug}` if cached, `202 {status:"queued", job_id}` otherwise, `422` for an invalid website, `429` with `Retry-After` when rate limited. The company is named by its official website (`app/websites.py` reduces `https://www.NVIDIA.com/en-us/` to `nvidia.com`); the planner reads that site's own pages through Tavily before anything else, and a site that isn't a company's fails the run. `{company, refresh: true}` only regenerates an older report made before websites. `rival_of` (a report's slug): this company is a rival in that report, which makes it free for whoever created that report on a paid plan (see **Plans and billing**) |
| `POST` | `/api/reports/{slug}/share` | `{token, url}`: a public, read-only link (`/s/{token}`) to this version of a report, for anyone who may open it; the same link each time for the same person (`app/shares.py`) |
| `DELETE` | `/api/shares/{token}` | `204`: stop sharing (the person who made it, or the admin) |
| `GET` | `/api/shared/{token}` · `/pdf` | Open to anyone: the shared report (the free copy if a free account shared it) and its PDF; `404` once stopped |
| `GET` | `/api/favicon/{website}` | Open to anyone: the company's icon, fetched once from DuckDuckGo's icon service and cached (`app/favicons.py`); `404` when there's none |
| `GET` | `/api/news-image?url=[&size=large]` | Open to anyone: a news article's thumbnail for "In the News" and the front page, from its preview image (`og:image`), fetched by the worker after each report, re-encoded as a 192×128 JPEG (`size=large`: 960×540, for each report's newest articles, the front page's lead) and kept 90 days (`app/news_images.py`); this endpoint only reads what's stored. `404` when there's none (yet): the page shows the outlet's icon |
| `GET` | `/api/briefing` | Signed in: the front page and the ticker (`app/briefing.py`): the lead story, top stories, report highlights and ticker items from every report except those only Team or Enterprise accounts asked for, plus your latest signals (a paid plan) or a teaser count (Starter). The shared part is cached 10 minutes |
| `GET` | `/api/briefing/stories` | Signed in: every story the front page draws on (All Stories, its "N stories from M companies"), newest first by day: the news, and every article written from a report shown there (`kind: "article"`, by the day it was written, opening its page on the site), under the same privacy rules |
| `POST` | `/api/competitors/discover {website}` | Signed in: the company's competitors to choose from before a report (`app/competitors.py`): up to 10, found from its own website, each with why it competes and its website, cached a week; `suggested` (ticked in advance: the current report's rivals, else the first 4, up to the plan's limit), `max` (2 Starter, 4 Pro and Team, 8 Enterprise) and `existing` (the report the site serves). Sending the suggestion back with `POST /api/reports` makes the company's usual report (joined at no cost when fresh); anything else is a comparison of its own. `422` not a company's website, `429` too many new lookups this hour, `503` the search or AI service is down (the page then lets the AI choose) |
| `POST` | `/api/briefing/open/{slug}` | Signed in: adds a front-page story's report to your reports (no charge: it's already researched), then the page opens it; `404` for a report the briefing doesn't offer |
| `GET` | `/api/jobs/{id}` | Job status: `queued`, `running`, `done` (with `slug`) or `failed` (with `error`) |
| `POST` | `/api/reports/{slug}/ask` `{question}` | A cited, fact-checked answer from the report's own passages; counts against the month's questions (`429` when used up). See **Asking, battlecards and alerts** |
| `GET` | `/api/reports/{slug}/battlecards/{rival}` · `/pdf` | Pro and up: a battlecard for one rival, and its PDF |
| `GET` `POST` | `/api/reports/{slug}/article` | GET checks status without spending credits. It returns `locked` for a ready edition that requires payment. POST starts writing or unlocks a ready edition for 10 credits on the first read. Samples and admin reads are free. |
| `GET` `PUT` | `/api/reports/{slug}/front-page` | `{private, shown, can_change}`: a report only paid accounts asked for is off everyone else's front page; the account that made it (or the admin) may `PUT {shown: true}` to show it (`app/briefing.py`) |
| `GET` `PUT` `DELETE` | `/api/account/company` | Your company, `{website, name}` (`app/your_company.py`) |
| `GET` `POST` | `/api/reports/{slug}/for-you` | What the report means for your company: `{status: ready, take}`, `none` or `no_company`; `POST` writes it (10-20 s), cached per report version and company |
| `GET` `POST` | `/api/brief` | Your latest Monday brief (`app/brief.py`), `locked` off the executive plans; `POST` writes this week's now from the last 7 days |
| `POST` | `/api/brief/email` | Writes this week's brief and emails it to you now, as Monday's will be (once an hour) |
| `GET` | `/api/reports/{slug}/report.xlsx` | The report as an Excel workbook (`app/report_excel.py`): a sheet per part (summary, companies, scores, findings, SWOT, risks, recommendations, figures, sources), each claim with its source numbers. Who may open the report may download it, a free account its free copy, like the PDF |
| `GET` | `/api/reports/{slug}/deck.pptx` | The report as a board deck (`app/board_deck.py`): Pro, Executive, Team, Enterprise and the admin |
| `GET` | `/api/reports/{slug}/article/image` | The article's AI-generated picture (JPEG, `IMAGE_MODEL`), `404` when it has none |
| `GET` · `PUT` · `DELETE` | `/api/watches` · `/api/watches/{slug}` | Watched companies: list, watch (`{frequency: monthly\|weekly}`), stop |
| `GET` · `PUT` · `DELETE` | `/api/alerts/slack` (+ `POST /test`) | The account's Slack incoming webhook: finished reports, watch changes and signals |
| `GET` | `/api/history` · `/companies` · `/reports/{id}` · `/pdf` | The account's version history, from the archive |
| `…` | `/api/team` · `/api/billing` · `/api/keys` · `/api/v1` | Teams, Stripe billing, API keys and the public API: see their sections below |
| `GET` | `/api/company-search?q=` | Signed in: companies matching a name, each `{name, description, website}`, for the search box to offer (see **Company facts**) |
| `GET` | `/api/company-facts/{website}?name=` | Open to anyone: facts about a company from Wikidata and Wikipedia, `404` when none are known (see **Company facts**) |
| `GET` | `/api/quality` | Open to anyone: the fact-check's figures over every archived report (the `/quality` page) |
| `GET` | `/api/admin/reports?q=&account=&limit=&offset=` | Admin only: every archived version, newest first, with the account that created it and the IP it was asked for from (see **All reports**) |
| `GET` | `/api/admin/reports/{id}` | Admin only: one version's row (its report page's admin bar) |
| `DELETE` | `/api/admin/reports/{id}` | Admin only: deletes a version for good, and from the site if it's the version served |
| `GET` | `/api/admin/metrics` | Admin only: the Performance screen's figures (see **Admin: Performance and Server tasks**) |
| `GET` · `POST` | `/api/admin/tasks` · `/{run_id}` · `/{run_id}/download` | Admin only: the server tasks, starting one (`{task, report_ids?}`, `202`), its progress and log, and its download |
| `GET` | `/api/jobs/{id}/events` | SSE stream: `progress` events, then one `done {slug}` or `failed {message, kind, hint?, detail?, step?, service?}` (see *Errors*). Replays from the start; send `Last-Event-ID` to resume |

`competitors` (up to 4 names, 2 on the free plan) makes the report compare against exactly
those rivals; it's cached under its own slug, the company's with a short code for the choice
(`nvidia-8c5j`), and never replaces the company's usual report.

`refresh: true` regenerates a cached report once it's older than
`REFRESH_AFTER_HOURS` (default 24), or straight away if a different model wrote it
(after changing `LLM_MODEL`) or if it profiled no competitors; the admin may any time. The
report page then offers "Regenerate with <model>" (or "with fresh data"). Regenerating a
comparison also sends `replaces` (its slug): the first request may have named the rivals
differently ("AMD (amd.com)" against the report's "Advanced Micro Devices"), so this is what
lets the new report take its place, provided the website and rivals match.

**Shared scores** ([`app/pipeline/scoring.py`](../backend/app/pipeline/scoring.py), the
*Score* step between research and the draft). Each company is scored on its own, in parallel,
from its own researcher's evidence only (its summary, facts and best passages), on a fixed 1-10
scale with defined levels, without being told which report it's for. Then one call compares
everyone in the report side by side and moves only a newly scored company's score that's out
of line; scores another report already published are marked FIXED and stay as they are. Each
company's scores are kept in Redis (`compete:scores:{key}`, the name without "Inc", "Corp" and
the like) for `SCORE_TTL_HOURS` (7 days), and every report that includes it in that time uses
them unchanged, so a company has the same scores in every report it's in (regenerating within
the 7 days keeps them). The writer is given them and told not to contradict them; whatever it
writes, the report gets the shared ones. If the side-by-side call fails, the separate scores
stand. A run without a cache (the evals, `run_analysis(score_cache=None)`) scores afresh. The
older pipeline (`PIPELINE=v1`) has no Score step: its writer scores. Reports made before this
are given shared scores by **Server tasks → Re-score reports on shared scores**.

**Research kept for rivals' reports** ([`app/pipeline/evidence.py`](../backend/app/pipeline/evidence.py)).
Every v2 run keeps what each researcher found (its searches, the pages they returned and its
findings) for `RIVAL_EVIDENCE_HOURS` (24), under the company's website and its name
(`compete:evidence:site:{domain}`, `compete:evidence:name:{key}`). A rival's report (a job with
`rival_of`: asked for with the rival card's button) starts each researcher from
what's kept on its company. Its searches count against the researcher's budget and its results
keep their `[R#]` numbers. A researcher with as many searches already as its budget allows
reuses them and searches nothing. One with fewer, such as the new report's own company (whose
budget is bigger than a rival's), is shown the earlier research and searches only for the
rest. On the job page those researchers say "starting from earlier research". Research that
was only reused isn't kept again, so it's never more than a day older than its searches. Any
other report researches afresh.

**Rival guard.** If the drafted report profiles fewer than 2 competitors, the draft step
asks the model once more, naming the rivals the planner found and asking it to score each
one (saying where the evidence is thin). It keeps whichever draft compares more; a report
is never failed over this. A report that still has no rivals says so on its page instead
of showing an empty positioning chart.
If the new report lands at a different slug (the model named the company differently),
it replaces the old one: the old report is deleted, its featured status carries over,
and the old URL becomes an alias that redirects to the new address. Submitting a company that's already being
generated returns the same job instead of starting another one.

## Errors

A failed report says what happened and what to do (`app/pipeline/errors.py`). The `failed`
event carries:

| Field | Example |
|---|---|
| `kind` | `service` (Tavily or OpenAI refused or failed), `timeout`, `invalid_company`, `pipeline` (e.g. nothing usable found), `internal` (a bug) |
| `message` | "All 12 web searches failed. The web search service (Tavily) has run out of credits for this billing period." |
| `hint` | "No new reports can run until the plan renews or is topped up. Cached reports still open." |
| `detail` | "Tavily answered HTTP 432: This request exceeds your plan's set usage limit…" |
| `step`, `service` | `research`, `Tavily` |

Provider failures are classified as out of credits, bad API key, rate limited, timed
out, unavailable, bad request or unusable output. Tavily is called directly (not through
`langchain-tavily`), so its status code and reason survive. If every search in a round
fails, the run stops at once rather than drafting from nothing. `detail` has API keys
and bearer tokens removed. The CLI prints the same message, hint and detail.

### Error tracking

With `SENTRY_DSN` set, the API, the report worker, the signals worker and the site send their
errors to Sentry (`app/error_tracking.py`, `frontend/src/lib/errorTracking.ts`). Each event has
the release (`APP_VERSION`, e.g. `v0.1.124-abc1234`) and a `component` tag (`api`, `worker`,
`signals-worker` or `browser`). Unset: off, and the site downloads nothing extra.

| Setting | Default | What it does |
|---|---|---|
| `SENTRY_DSN` | empty (off) | The Sentry project for the server, and the site unless the next is set |
| `SENTRY_BROWSER_DSN` | `SENTRY_DSN` | A separate project for the site's errors |
| `SENTRY_ENVIRONMENT` | production | The environment events are filed under |
| `SENTRY_AUTH_TOKEN` | empty | An org auth token (`org:ci` only) for uploading the site's source maps at deploy |
| `SENTRY_TRACES_SAMPLE_RATE` | 0 | Performance traces for this share of requests, jobs and page loads (0: errors only; production uses 0.1, local development 1.0) |

**Google Analytics** (`frontend/src/lib/analytics.ts`). With `GA_MEASUREMENT_ID` set, a banner
asks each visitor; Google's script loads only for those who accept, and Cookie settings in the
footer changes the choice. It sends page views (inside the app too) and a few events: `sign_up`,
`report_started`, `report_finished`, `battlecard_opened`, `file_download` and `begin_checkout`.
Addresses are sent as their route (`/r/:report`, `/s/:share`), titles as the route's name, and
admin pages not at all, so no company, report or share link reaches Google. Google signals and
ad personalisation are off. In the property, turn off Enhanced measurement's history-based page
views, outbound clicks and file downloads, which would send real addresses.

| Setting | Default | What it does |
|---|---|---|
| `GA_MEASUREMENT_ID` | empty (off) | The GA4 property's measurement id, `G-…` |

**Visitors and the admin's Slack** (`app/visitors.py`). Every page load asks `/api/access` who is
signed in, so that call counts visits by IP: one visit per IP per half hour, without bots or the
admin's own use. Each IP keeps its visits, first and last seen, last page, browser and last
account, in `visitors.sqlite3` next to the archive; Admin → Visitors lists them, and an IP not
seen for a year is deleted. With `SLACK_ADMIN_WEBHOOK_URL`, your own channel gets a message for
each new visitor (at most 20 an hour), each report asked for (when its run is queued, from the
app or the public API), and a summary at 08:05 UTC: the day before's visits, new and returning
visitors, reports asked for and the busiest visitors.

| Setting | Default | What it does |
|---|---|---|
| `VISITORS_PATH` | `visitors.sqlite3` next to the archive | Where visitors are counted (no archive either: off) |
| `SLACK_ADMIN_WEBHOOK_URL` | empty (off) | Your own Slack incoming webhook, `https://hooks.slack.com/…` |

What's sent: unhandled exceptions, and everything logged at ERROR (`log.exception`), which is
how the app records a failure it recovers from. Arq jobs are covered by Sentry's arq integration,
FastAPI routes by its FastAPI one, and React's render errors by `createRoot`'s error handlers.

What isn't: who is signed in, cookies, request headers, bodies and query strings (sign-in and
reset links carry codes there), stack-frame variables (settings hold API keys; reports are
customers' work), model inputs and outputs, and job arguments. Email addresses are replaced by
`[email]` in messages, exceptions and breadcrumbs, on the server and in the browser. No session
replay and no Sentry logs. Traces (when sampled) carry span names and timings: routes, Redis
commands, outgoing HTTP hosts and paths, model calls without their prompts or replies.

The site sends its events to `POST /api/errors`, which forwards them to Sentry: the
Content-Security-Policy lets the browser talk to this site only, and ad blockers drop requests
to Sentry. The tunnel forwards envelopes for the browser DSN and nothing else (400 otherwise),
up to 200 KB, 60 an hour per client (429 beyond).

**Readable stack traces for the site.** The production build is minified. With
`SENTRY_AUTH_TOKEN` in `compete.env`, `deploy/remote-deploy.sh` hands it to the web image's build
as a Docker build secret (never in a layer or the image); `frontend/Dockerfile` then builds with
hidden source maps (`SENTRY_SOURCEMAPS`, `vite.config.ts`), injects debug IDs, uploads the maps to
`compete-frontend` under the release, and deletes them before Caddy serves the files. Without the
token (CI, `make prod-local`) no maps are made. A failed upload prints a warning and the deploy
carries on. The server's traces need nothing: Python ships its source.

## Limits

All in `.env` / the production secrets file:

| Setting | Default | Meaning |
|---|---|---|
| `REPORTS_PER_IP_PER_HOUR` | 3 | New reports one client can start per hour |
| `TEAM_REPORTS_PER_HOUR` | 10 | The same, for accounts on Team and Enterprise |
| `ARTICLE_MODEL` | `gpt-6.2-sol` | The model that writes a report's article (`app/articles.py`); empty for the report writer's (`WRITER_MODEL`, else `LLM_MODEL`) |
| `STRIPE_EXECUTIVE` | `false` | Executive by card: on once Stripe has prices with the lookup keys `compete_executive_monthly` and `compete_executive_annual`; until then it's by request |
| `IMAGE_MODEL` | `gpt-image-2.6-sunburst` | The picture with a report's article (`app/articles.py`); empty for none |
| `IMAGE_QUALITY` | `medium` | `low`, `medium` or `high`: cost and time grow with it |
| `REPORTS_PER_DAY` | 30 | New reports per day across everyone (the cost cap) |
| `MAX_CONCURRENT_JOBS` | 2 | Reports the worker generates at once |
| `JOB_TIMEOUT_SECONDS` | 300 | A report that takes longer is stopped (a little before this, so it can say so) and failed with `kind: "timeout"` |
| `LLM_TIMEOUT_SECONDS` | 90 | One OpenAI call that takes longer is given up and retried (twice), so a stalled call can't use up a report's time |
| `RESEARCH_SECONDS` | 120 | How long the researchers have, together (at most half of `JOB_TIMEOUT_SECONDS`); one still going then is stopped and the report is written from what the others found, saying whose research was cut short |
| `REPORT_TTL_HOURS` | 168 | How long a cached report is kept (featured ones never expire) |
| `SCORE_TTL_HOURS` | 168 | How long a company's shared scores are reused by every report that includes it (`app/pipeline/scoring.py`) |
| `RIVAL_EVIDENCE_HOURS` | 24 | How long each company's research is kept for its rivals' reports to start from (`app/pipeline/evidence.py`) |
| `MONITOR_QUALITY` | true | Judge a sample of each new report's claims afterwards (about a cent a report); see **Live quality monitoring** |

A cached report never counts against the hourly or daily limits (nothing is run). Adding one
to an account uses one report from its allowance, since it's then the account's; not one the
account or its team already has, nor a featured sample, nor for the admin.

## Accounts and the admin panel

With Google sign-in or email accounts set up (below), the app needs an account: signed
out, the browser shows the landing page with **Get Started** (`/signup`), a sign-in form of its
own (Google and email, the same as **Sign In** at `/login`), and every `/api` route except `/api/access*`, `/api/meta`, `/api/health`, the
pricing page's plan requests and the Stripe webhook answers `401`. Anyone may sign up;
new accounts start on the free Starter plan. Neither set up: the app is open (no one to
sign in) and nothing is logged.

Signing out, from any page, goes to the landing page. Signing in sets one HttpOnly, Secure cookie for 30 days, signed with a key kept in Redis
and naming the account. It's re-checked on every request, so deleting the account (or
resetting an email account's password) signs it out.

**The admin** is whoever signs in with an address in `ADMIN_EMAILS` (comma-separated): a
Google account's verified email, or a confirmed email account. The admin has an account
like anyone else (its own plan, reports and history), plus every report and the admin panel,
which is a submenu of the admin's account page: the account page's menu has Account, then the
Admin sections, at `/account/admin` (anyone else who opens it lands on the home page, and an
old `/admin/…` address leads to the same section there). Under an Overview (counts linking to
each section), the sections are grouped: **People** (Users, which includes each account's plan,
custom terms and reports; Visitors; Activity; Plan requests), **Reports** (one section, with two
views: All versions, and By company, the report history), **Quality** (Performance; Model
quality, with Explained and Results views; Eval set) and **Operations** (API keys, Server
tasks). One section at a time, each at its own address (`/account/admin/users`,
`/account/admin/reports/by-company` and so on); the addresses of sections since merged (Accounts,
Report history, Evals explained) lead to where their content is now. Taking an
address off the list takes the admin panel away on the next request.

**Pausing sign-ins.** The Overview's **Sign-ins** switch (`PUT /api/admin/logins {open}`,
kept in Redis as `access:logins_closed`, so it takes effect at once, with no deploy) pauses
signing in and signing up: the server refuses both, by email and by Google, for every address
but the admin's (no confirmation email goes out and no account is made), and `GET /api/access`
says `logins: false`, so the landing page and Get Started show "This site is in beta" in
place of their forms. Anyone already signed in stays signed in, and the admin can still sign
in at `/login`, which nothing links to while sign-ins are paused.

**Google.** With `GOOGLE_CLIENT_ID` and `GOOGLE_CLIENT_SECRET` set, the sign-up and log-in
pages offer **Continue with Google**. It records only the account's name and verified
email, shown in the admin panel's accounts and activity log. Without the two settings,
the button isn't shown.

The flow is OpenID Connect's authorization-code flow with PKCE, in
[`app/google_auth.py`](../backend/app/google_auth.py): a single-use `state` (in Redis
for 10 minutes and in a cookie, so the callback must come from the same browser) and a
`nonce` checked in the ID token, along with its issuer, audience, expiry and verified
email. The `api` container joins the `outbound` network for the token exchange.

To set it up: in Google Cloud Console, **APIs & Services > OAuth consent screen**
(External; app name, support email; scopes `openid`, `email`, `profile`; publish it so
any Google account can sign in), then **Credentials > Create credentials > OAuth client
ID**, type *Web application*, with the authorized redirect URI
`https://compete.moosecodes.net/api/access/google/callback` (add
`http://localhost:5173/api/access/google/callback` for local dev). Put the client ID and
secret in the secrets file with `PUBLIC_URL=https://compete.moosecodes.net`.

**Email accounts.** With `RESEND_API_KEY` and `EMAIL_FROM` set, the sign-up and log-in
pages also offer an ordinary account: **Create account** (name, email, password), confirmed with a
6-digit code emailed to the address, then **Sign in** with email and password, and
**Forgot password?** to set a new one with an emailed code. It's in
[`app/accounts.py`](../backend/app/accounts.py), with
[`app/passwords.py`](../backend/app/passwords.py) and [`app/mailer.py`](../backend/app/mailer.py):

- **Passwords** are hashed with Argon2id (19 MiB, 2 passes: OWASP's recommendation) in
  worker threads, at most two at a time. New ones need 10 to 128 characters, mustn't be
  the email address, and mustn't appear in Have I Been Pwned's breach corpus (only the
  first 5 characters of the password's SHA-1 are sent, with padding; if that service is
  down the check is skipped). Hashes made with older settings are redone at sign-in.
- **Confirmation is tied to the browser that registered.** Registering returns a token
  and emails a code; nothing is saved as an account until both come back together. So
  someone who registers your address with their password while your own sign-up is
  pending can't get their account confirmed by you typing the latest code.
- **No account discovery.** Registering a taken address answers exactly like a new one
  (that address gets a "you already have an account" email instead of a code); a reset
  for an unknown address answers the same and sends nothing; a wrong address and a wrong
  password give the same answer after the same Argon2 work. Emails go out after the
  response, so timing doesn't differ either.
- **Codes** come from `secrets`, last 15 minutes, are stored only as an HMAC keyed with
  the server secret, allow 5 guesses and work once, even when raced.
- **Limits:** a minute between emails to an address, 5 an hour per address and 10 an hour
  per client IP; 10 wrong passwords per address and 30 per client IP in 15 minutes, then
  `429` (a password reset clears an address's count). All are counted per address
  whether or not it has an account.
- **Sessions:** signing in sets the same signed cookie as Google, carrying the account's
  session version; a password reset bumps it, signing out every other browser.
- Redis keys name addresses by their HMAC; no password or code is stored in the clear.

| Method | Path | |
|---|---|---|
| `POST` | `/api/access/account/register` | `{name, email, password}`: `202 {token, expires_in_seconds, resend_after_seconds}`; `422` for a password that breaks the rules |
| `POST` | `/api/access/account/confirm` | `{token, code}`: `204` and the sign-in cookie; `400` for a wrong, used or expired code |
| `POST` | `/api/access/account/confirm/resend` | `{token}`: a new code for that sign-up (`202`) |
| `POST` | `/api/access/account/login` | `{email, password}`: `204` and the sign-in cookie; `400` for a wrong email or password; `429` when locked for a while |
| `POST` | `/api/access/account/reset` | `{email}`: emails a reset code if there's an account (`202` either way) |
| `POST` | `/api/access/account/reset/finish` | `{email, code, password}`: `204`, signed in, other browsers signed out |

Emails go out through [Resend](https://resend.com)'s HTTPS API from the `api` container
(on the `outbound` network). To set it up: make a Resend account, add and verify the
sending domain (**Domains > Add domain**, then the DNS records it shows; a subdomain like
`mail.moosecodes.net` keeps it apart from other mail), make an API key with **Sending
access** only, and put both in the secrets file:

```
RESEND_API_KEY=re_...
EMAIL_FROM=Compete <sign-in@mail.moosecodes.net>
```

The address in `EMAIL_FROM` must be on the verified domain. Without the two settings the
option isn't shown and the routes answer `404`. Anyone can still be a nuisance to an
address: asking for its emails until the hourly cap, or using up its
wrong-password allowance so it's locked for 15 minutes. They can't get in.

**Private reports.** Each account sees only its own reports (and, in a team, its
teammates'): the ones it generated, plus cached ones it asked for (asking for a company that's already been researched adds that
report to your list without a new run, and doesn't reveal who else asked). Featured
reports are public, even signed out, and the admin may open every report. The home page's
**Your Reports** lists the account's own reports (its team's too), featured ones included; for
the admin as well, whose view of everyone's is Admin → Report History. Above it, **Your Watched
Reports** lists the companies the account watches, soonest next run first, with how often
each runs (shown only when it watches any). Another account's
report answers `404`, exactly like a missing one. Reports from before accounts existed
belong to no one, so only the admin sees them until someone asks for that company again.

**Accounts.** The admin panel's Accounts table lists every Google and email account (name
and email, with a button to copy all the emails). Each row shows sign-ins, visits, report
views, when it was first and last seen, and the reports that account generated. A new
report's job records who asked for it (`google:<sub>` or `email:<id>`), and the worker
credits the finished report to that account. Reports that have since
expired from the cache are listed by slug without a link. Accounts never expire.

**Activity log.** For every account the API logs sign-ins, sign-outs, site visits (at
most one per person and IP per half hour), report views (one per report per 10 minutes)
and report generations, each with the client IP and user agent, plus every wrong
password (without the password, or the address that was typed). The admin's own use isn't logged. The
newest 5,000 entries are kept. The client IP is the real one: the edge Caddy sets
`X-Forwarded-For`, and uvicorn runs with `--proxy-headers`.

Everything lives under `compete:access:` in Redis (see [`app/access.py`](../backend/app/access.py)).
`npm run dev:mock` starts signed out. Its Google button signs in a sample account without
going to Google. Its email accounts, both with password `correct horse battery`:
`jane@acme.example`, and `admin@compete.example`, the admin (with sample data). Anyone
can sign up there too, and every emailed code is `123456` (nothing is sent).

**The access codes there used to be.** Before 30 November 2026 the app was invite-only,
behind access codes, with a shared guest account. On startup the API deletes what's left
of the codes in Redis (`forget_access_codes` in [`app/access.py`](../backend/app/access.py)),
including who used each one. Older activity-log entries still read (`login` and `guest`
events), and reports a guest or the old admin login made stay in the archive.

## Report PDFs by email

**Save as PDF** on a report page downloads the report's PDF from
`GET /api/reports/{slug}/pdf` (for anyone who may open the report, including the public
samples, signed in or not). It's the same file the email below attaches: each report version
is rendered once and cached in Redis ([`app/report_files.py`](../backend/app/report_files.py)),
keyed by its slug and generation time, so a regenerated report gets a new PDF. A process
renders one PDF at a time (about a second and ~70 MB); later requests get the cached file.

With email set up (`RESEND_API_KEY` and `EMAIL_FROM`), a finished run (a new report or a
regenerated one) is emailed as a PDF to the accounts that asked for it: the one that
started it and any other that asked for the same company while it ran. Anyone can still
use **Save as PDF** on the report page. Opening a report that
was already cached sends nothing. While a signed-in visitor waits, the progress page says
where the PDF will go. `EMAIL_REPORTS=false` turns this off and keeps the account emails.

- The worker queues a separate arq job, `email_report` ([`app/report_email.py`](../backend/app/report_email.py)),
  after marking the run done, so rendering or sending never delays or fails the report.
  Failures are logged; the job gives up after 2 minutes.
- The PDF ([`app/report_pdf.py`](../backend/app/report_pdf.py)) is rendered once per report version
  with WeasyPrint, from HTML and inline SVG charts: the radar, the overall standing and the
  score matrix, then the reason for every score, in the site's fonts (Inter and Source Serif 4, bundled in
  `app/assets/fonts` under the SIL Open Font License) and chart colours. A 7-page report is
  about 65 KB and takes under a second. The cache key includes `PDF_LAYOUT`
  ([`app/report_files.py`](../backend/app/report_files.py)): raise it when the layout changes,
  so cached PDFs are rendered again.
- Report text comes from a model reading the web, so all of it is escaped, links are kept
  only for `http(s)` URLs, and WeasyPrint's URL fetcher loads the bundled fonts and nothing
  else: no remote images, stylesheets or local files, whatever a report contains.
- The image installs Pango and HarfBuzz for WeasyPrint. CI renders a PDF inside the built
  image, read-only and as the app user, like production
  (`python -m app.report_pdf --selftest`), so a missing library or font fails the build.
  Locally, WeasyPrint needs Pango (`brew install pango` on macOS).
- Preview a report's PDF: `uv run python -m app.report_pdf report.json out.pdf`.

## Report archive

Redis is a cache: reports expire after 7 days and regenerating one replaces it. The
archive ([`app/archive.py`](../backend/app/archive.py)) is the permanent record: every
finished run, each regeneration included, appended to a SQLite file and never changed or
deleted, so reports can later be read back in order for stats and trends.

**To look through production's databases**, `make pull-dbs` (`scripts/pull-dbs.sh`) copies
the archive and the signals file to `.local/db/` (never committed): each copied with SQLite's
backup API inside the worker, so it's consistent while the workers write, and streamed back
over SSH, so nothing is written on the server. Open one with `sqlite3 .local/db/reports.sqlite3`
or DB Browser for SQLite. They hold real people's data: delete the copies when done. Redis:
`ssh -t yesterbox docker exec -it compete-redis-1 redis-cli`, read-only commands only
(`SCAN 0 MATCH compete:*`, not `KEYS`).

- **Where:** `/opt/compete/shared/data/archive/reports.sqlite3` on the droplet (owned by
  the app user, mode 700; `deploy/remote-deploy.sh` creates the folder), mounted into the
  worker at `/data/archive`. `ARCHIVE_PATH` turns it on; compose sets it for the worker.
  Locally it's off unless you set `ARCHIVE_PATH`.
- **When:** the worker archives each report right after caching it. On start it also
  copies in any cached report that isn't archived yet (the reports from before the archive
  existed, or any made while it couldn't be written). A version is identified by its slug
  and generation time, so nothing is stored twice. If writing fails, the report is still
  served and the error is logged.
- **What:** `reports` has one row per version: the full report JSON (the source of truth),
  plus company, sector, `generated_at` (ISO 8601, UTC), model, rival and source counts,
  research rounds, duration and tokens, `requested_as` (what was typed) and `replaces_slug`
  (the slug a regeneration replaced when it came back under a new name, so a company's
  history can be followed across renames). `scores` has one row per company and dimension
  per version. `passages` keeps the pages each version was written from, numbered as its
  sources (what questions, battlecards, eval cases and the quality check read), and
  `passage_vectors` caches their embeddings. Nothing about who asked for a report is stored.

**In the admin panel:** **Reports → By company** (`/account/admin/reports/by-company`) lists every company in the
archive. Pick one to step through its versions in order (Older and Newer, the arrow keys,
or a dated timeline): a chart of its overall score against its rivals' average, what each
version said and which rivals it compared (new and dropped ones marked), and a table of
every dimension's score across versions with the change from the one before. **Open full
report** shows any version in the normal report layout, marked as archived, with its PDF
and Older/Newer links. A company's versions are grouped by slug, by the rename links and
by company name, so a report that came back under a new name stays in one history. The
API reads the archive file the worker writes (both mount it); the routes are admin only:

| Method | Path | |
|---|---|---|
| `GET` | `/api/admin/archive/companies` | Every company with archived reports, most recently updated first |
| `GET` | `/api/admin/archive/companies/{key}` | One company's versions, oldest first, with scores and rivals; `key` is any slug it has had |
| `GET` | `/api/admin/archive/reports/{id}` | One archived version as a full report |
| `GET` | `/api/admin/archive/reports/{id}/pdf` | That version as a PDF |

**For users:** **Report history** (`/history`, linked from the account page and from each
report's **Version history** button) is the same view, limited to the versions the
account had: the runs it started or asked for while they ran, and the cached versions it
opened (`account:{key}:versions` in Redis, a list of archive ids; the archive itself still
holds nothing about who asked). The worker records a finished run there for its owner and
anyone who joined it, opening a cached report records that version, and on start the worker
adds the current version of every report already in an account's library. Another
account's version answers `404`, like a missing one, and a company's key and name come
from the newest version the account had, so it never learns of later versions made by
others. Routes (`app/history_api.py`):
`GET /api/history/companies`, `/api/history/companies/{key}`, `/api/history/reports/{id}`
and `/api/history/reports/{id}/pdf`.

Questions it can answer in SQL, for example:

```sql
-- How a company's own scores moved, version by version
SELECT r.generated_at, s.dimension, s.score
FROM scores s JOIN reports r ON r.id = s.report_id
WHERE s.is_target = 1 AND r.company = 'NVIDIA Corporation'
ORDER BY r.generated_at, s.dimension;

-- Which rivals each version compared it with
SELECT r.generated_at, group_concat(DISTINCT s.company)
FROM reports r JOIN scores s ON s.report_id = r.id AND s.is_target = 0
WHERE r.company = 'NVIDIA Corporation' GROUP BY r.id ORDER BY r.generated_at;

-- Reports per month, and by model
SELECT substr(generated_at, 1, 7) AS month, model, count(*) FROM reports GROUP BY 1, 2;
```

Read it on the droplet, or take a consistent copy (safe while the worker writes):

```bash
ssh yesterbox 'docker exec compete-worker-1 python -m app.archive summary'
ssh yesterbox 'docker exec compete-worker-1 python -m app.archive backup /tmp/archive.sqlite3 \
  && docker cp compete-worker-1:/tmp/archive.sqlite3 /tmp/archive.sqlite3'
scp yesterbox:/tmp/archive.sqlite3 .   # then: sqlite3 archive.sqlite3
```

The nightly backups (see **Backups**) copy it off the droplet; **Admin → Server tasks →
Archive summary** shows the same summary as the first command.

## Plans and billing

Every account has a plan ([`app/billing.py`](../backend/app/billing.py)) that sets its
credits (in total on Starter, a month on the others), whether it may use the public API, and
how many companies it may watch:

| Plan | Credits (a report is 100, an article's first read 10) | API | Watches | People | Chosen rivals | How you get it |
|---|---|---|---|---|---|---|
| Starter | 200 in total, for the life of the account (`STARTER_CREDITS_TOTAL`) | – | – | 1 | 2 | Every Google or email account |
| Pro | 3,000 a month (`PRO_CREDITS_PER_MONTH`); the board deck | ✓ | 5 | 1 | 4 | Stripe subscription, or set by the admin |
| Executive | 10,000 a month (`EXECUTIVE_CREDITS_PER_MONTH`); the Monday brief | ✓ | 25 | 1 | 8 | Set by the admin, by request ($249/month) |
| Team | 15,000 a month for the team (`TEAM_CREDITS_PER_MONTH`) | ✓ | 25 | 10 (`TEAM_SEATS`) | 4 | Set by the admin (a deal) |
| Enterprise | No limit | ✓ | 100 | 100 (`ENTERPRISE_SEATS`) | 8 | Set by the admin |

**Rivals' full reports are free for whoever created the report** ([`app/rival_reports.py`](../backend/app/rival_reports.py)):
on a paid plan, each rival on a report's company cards has **Full report**, which opens that
rival's own report if it's cached (it joins the account's reports) or starts it, without
charging, when the account or someone on its team made the report (a finished run of theirs,
not one they added or were shared) and the website is one of the report's rivals. A free
account that made the report sees **Full report · Get Pro**; anyone else gets nothing new (a
rival's report is asked for and charged as usual). The per-client and daily limits still apply.

**Custom terms** (an Enterprise agreement, or any special deal): in the admin panel's
Accounts table, **Custom terms** under an account's plan overrides its monthly credits (a
number, or "unlimited"), people, watches and rivals per report (1–8); empty boxes keep the
plan's limits (`PUT /api/admin/accounts/{account}/terms`). A team owner's terms are the
whole team's. A report on more than 4 chosen rivals gets one researcher per rival and a
search ceiling that grows with them (6 + 4 per rival), so it costs and takes more.

**Enterprise extras:** the owner can make members **admins**, who invite people, cancel
invitations and remove members (not the owner or other admins). Team and Enterprise
owners and admins see **this month's reports by person** on the account page, with a CSV
of each report run (`GET /api/team/usage`, `/api/team/usage.csv?month=YYYY-MM`).

**Teams** ([`app/teams.py`](../backend/app/teams.py)): on Team or Enterprise, the account page
offers to make a team and invite people by email (they get an email when email is set up).
Someone invited signs in with that address and accepts on their account page. While the
owner's own plan is Team or Enterprise, every member is on that plan, the team's reports and
watches count against one allowance (the owner's), and members open each other's reports
and version history. If the owner's plan ends, the team stays but shares nothing until it's
renewed. The owner removes members and cancels invitations; members can leave; deleting the
owner's account deletes the team. The owner gets the Team plan by subscribing on the
pricing page (Stripe), or the admin gives their account the plan in the admin panel; either
way, they do the rest from their account page.

A report counts when a new run is queued, or when an account adds a cached report it didn't
have (not a featured sample), in the calendar
month (UTC), and is refunded if the run fails. Over the limit, `POST /api/reports` (and
`/api/v1/reports`) answers `402` with `{detail, plan}`, and the search box links to Pro. The
per-client hourly and daily limits still apply on top. API keys need a plan with API access,
both to make (`403`) and to use (`403` from `/api/v1`). `GET /api/account` returns your plan,
usage and limits; the **Account** page (`/account`, from your name in the header) shows them,
with **Upgrade to Pro** or **Manage billing**, your watched companies, and account deletion.
Starter accounts also get **Upgrade** in the header; a paid plan's way up (**Compare plans** on
Pro and Executive, **Upgrade to Enterprise** for a Team's owner) is only a quiet link on the
Account page's plan card (`upgradeTo` in `frontend/src/lib/plans.ts`).
The admin panel's Accounts table has a plan picker for every account
(`PUT /api/admin/accounts/{account}/plan`); plans paid by card show as Stripe's. The admin's
own account has a plan like anyone's: give it Enterprise there for no monthly limit.

**Stripe** ([`app/stripe_billing.py`](../backend/app/stripe_billing.py)): with the four
`STRIPE_*` settings, the pricing page's Pro and Team checkouts send signed-in accounts to
Stripe Checkout (`POST /api/billing/checkout` with `{plan, billing}`), and **Manage billing**
opens Stripe's customer portal
(`POST /api/billing/portal`), where they change their card or billing period, see invoices
and cancel. Stripe tells the app what happened through the webhook (`POST /api/billing/webhook`,
no sign-in), whose signature is checked, each event handled once, and out-of-order
events ignored; the plan follows the subscription's status (active, trialing and past_due are
paid). Each plan's prices are found in Stripe by their **lookup keys** (`compete_pro_monthly`,
`compete_pro_annual`, `compete_team_monthly` and `compete_team_annual`; `STRIPE_LOOKUP_*` to
change them), never from the browser, which only says which plan. The plan a subscription
gives follows its price's key: Team's keys give Team, Pro's give Pro. An account already on a
paid plan can't start a second subscription (`409`); it switches plan in the portal. Enterprise
is still set up by hand. Without the two Stripe secrets, Pro and Team send a plan request like
Enterprise.

To set it up, in the Stripe dashboard (test mode first):

1. **Product catalogue > Add product**: "Compete Pro", with two recurring prices, $39 a month
   and $384 a year. On each price, open **Advanced** and set its **lookup key**:
   `compete_pro_monthly` and `compete_pro_annual`. Then "Compete Team", with $149 a month and
   $1,488 a year: `compete_team_monthly` and `compete_team_annual`. Until Team's prices
   exist, its checkout answers that it couldn't open (`502`); Pro is unaffected.
2. **Developers > Webhooks > Add endpoint**: `https://compete.moosecodes.net/api/billing/webhook`,
   events `checkout.session.completed`, `customer.subscription.created`,
   `customer.subscription.updated` and `customer.subscription.deleted`. Copy its signing
   secret (`whsec_…`).
3. **Settings > Billing > Customer portal**: allow cancelling and updating the payment method,
   and switching plans between the Pro and Team prices (that's how Pro moves up to Team).
4. **Developers > API keys**: a restricted key with write access to Checkout Sessions,
   Customer portal and Subscriptions, and read access to Prices, is enough (or the secret key).
5. Put the two secrets in `deploy/compete.env` and deploy with `--env`. Locally, put them in
   `.env` and forward test webhooks with the Stripe CLI:
   `stripe listen --forward-to localhost:5173/api/billing/webhook` (it prints the `whsec_…`).

**Changing the price:** in Stripe, add a new price to Compete Pro with the same lookup key and
tick **Transfer lookup key from an existing price**, then archive the old price. Checkouts use
the new price within 5 minutes; nothing to deploy. Subscribers on the old price lose Pro once
its key moves (cancel or migrate their subscriptions in Stripe first, if there are any).

**Watches** ([`app/watches.py`](../backend/app/watches.py)): on a plan with watches (Pro 5, Team
25, Enterprise 100), **Re-run monthly** on a report adds its company (`PUT /api/watches/{slug}`;
`GET` and `DELETE` too), and the Account page switches a watch to weekly. Only a
report the account can open can be watched, and the company, website and chosen rivals come
from the report itself, not the request.
An hourly cron job in the worker starts a run for each watch that's due, counted against the
account's credits (a report's 100); then `email_changes` emails what changed since the version before
in its history (the overall score, each dimension that moved, rivals added or dropped, both
headlines) with the new PDF (and to Slack, if the account set a webhook, signed "Re-run monthly,
set up by" the account's name), and the watch is
due again a week or 30 days later. A lapsed plan drops the
watch; a used-up month retries the next day.

**Deleting an account** ([`app/account_delete.py`](../backend/app/account_delete.py)):
`DELETE /api/account {"confirm": "delete my account"}`, from the Account page. It cancels a
Stripe subscription first (and stops, deleting nothing, if Stripe can't be reached), revokes
API keys, deletes the sign-in record, library, history, plan, usage and watches, and removes
the name and email from the activity log and plan requests. A team owner's team is
dissolved; a member leaves theirs. Reports and archived versions stay: they hold nothing about who asked.

**Terms and privacy**: `/terms` and `/privacy` (public, linked from the footers) describe what
the app does. Have them reviewed before charging customers, and keep them in step with the code.

## Backups

[`app/backup.py`](../backend/app/backup.py): every night at 03:17 UTC the worker uploads its
files to S3-compatible storage, each run in a folder of its own,
`backups/YYYY-MM-DD/HHMMSS-xxxx/`: `archive.sqlite3.gz` (the report archive, copied
consistently while it may be written), `signals.sqlite3.gz` and `visitors.sqlite3.gz` (copied
the same way), `redis.json.gz`, and last `manifest.json` (each file's size and SHA-256). A
folder without a manifest is incomplete: a configured database was missing, so the run raised
and old backups weren't pruned. Restore from a folder that has one. `redis.json.gz` holds every Redis key
under `compete:` that doesn't expire: accounts and password hashes, plans, histories,
libraries, teams, API keys, watches, share links, Slack webhooks, featured reports, eval
results and quality checks). The cache is left out. Backups older
than `BACKUP_KEEP_DAYS` (30) are deleted.

To set it up with DigitalOcean Spaces:

1. **Spaces Object Storage > Create a Spaces Bucket**: a region (e.g. NYC3), a name (e.g.
   `compete-backups`), **File listing: Restricted** (private). Leave the CDN off.
2. **API > Spaces Keys > Generate New Key**, limited to that bucket (read/write).
3. In `deploy/compete.env`: `BACKUP_S3_ENDPOINT=https://nyc3.digitaloceanspaces.com`,
   `BACKUP_S3_REGION=nyc3`, `BACKUP_S3_BUCKET`, `BACKUP_S3_KEY_ID`, `BACKUP_S3_SECRET`. Deploy
   with `--env`.
4. Check it: `ssh yesterbox 'docker exec compete-worker-1 python -m app.backup now'`, then
   `… python -m app.backup list`.

To restore: download the files from the bucket, `gunzip` the archive back to
`/opt/compete/shared/data/archive/reports.sqlite3`, and `signals.sqlite3` and `visitors.sqlite3`
beside it (with the workers and the API stopped), and load the
Redis export with `python -m app.backup restore-redis redis.json.gz` inside the worker
container (it replaces the keys it contains, and checks every entry first: if any is
malformed or of an unsupported type, it writes nothing and names them).

## Public API and API keys

A versioned API for scripts and integrations, under `/api/v1` (`app/public_api.py`),
documented for users at `/docs` (public) with a machine-readable spec at
`/api/v1/openapi.json`. It authenticates with API keys, not the session cookie, so the
sign-in check lets `/api/v1/*` through and the endpoints check the key themselves.

| Method | Path | |
|---|---|---|
| `GET` | `/api/v1/reports?limit=` | The key's account's reports |
| `GET` | `/api/v1/reports/{slug}` | A full report (its own, asked-for or a public sample; else `404`) |
| `POST` | `/api/v1/reports` | `{website, competitors?, refresh?}`: `200 {status: ready, slug, report_url}` or `202 {status: queued, job_id, job_url}`; `402` when the plan's reports are used up, `429` over the rate limits |
| `GET` | `/api/v1/jobs/{id}` | `{status, company, slug, report_url, error}`; `error` is the app's failure explanation (`message`, `kind`, `hint`, `detail`, `step`, `service`) |

**Keys** (`app/apikeys.py`) look like `cmp_live_…`, are shown once and stored only as a
SHA-256 hash. Each belongs to an account and sees that account's reports. People manage
up to 5 of their own at `/keys` (`GET/POST /api/keys`, `DELETE /api/keys/{id}`). The admin panel lists every key with its usage and can issue one for any account
(`GET/POST /api/admin/keys`, `DELETE /api/admin/keys/{id}`). Each key may make 120
requests a minute; new reports count against the same hourly limit as a visitor's (per
key: 3, or 10 on Team and Enterprise) and the site's daily limit.

Starting a report is shared by the app and the API (`app/reports.py`), so caching,
de-duplication, privacy and limits behave the same either way.

## Pricing

`/pricing` is public: four plans, a monthly/annual switch and a comparison table, all
defined in `frontend/src/lib/plans.ts` (edit prices and features there; plan ids must match
`PlanId` in `backend/app/plans.py` and `app/billing.py`, whose `limits_for` sets the limits). The
chosen plan and period are in the URL (`/pricing?plan=pro&billing=annual`), so a plan can be
linked to directly. Pro goes to Stripe Checkout (see **Plans and billing**); Team and
Enterprise, which the admin sets up, record a request (`app/plans.py`) that the admin panel
lists under **Plan requests**, as does Pro when Stripe isn't set up.

## Featured reports (public samples)

Featured reports never expire, and they're public: the landing page links them under
"Or read a sample", and they open at `/r/<slug>` signed out, with a banner inviting the
visitor to make an account. Signed out, `GET /api/reports` lists only the featured reports
and `GET /api/reports/{slug}` opens only those; everything else (starting a run included)
needs an account.

To feature an existing report, open it as the admin and click **Make it a public
sample** (click again to stop; it then expires like any other report). Or generate a
new one and feature it in one step, on the droplet:

```bash
cd /opt/compete/current
sudo docker compose -f deploy/compose.production.yaml exec worker python -m app.cli NVIDIA --publish --featured
```

Each one is a full pipeline run, so it counts toward your OpenAI and Tavily
usage but not toward the site's rate limits.

## Admin: All reports

**Reports → All versions** (`/account/admin/reports`, [`app/admin_reports.py`](../backend/app/admin_reports.py))
lists every version in the archive, newest first: the company (opening that version in full),
its address and whether it's the one the site serves now or featured, **who created it** (name
and email; click a name to see only that account's reports), how many other accounts have it,
when, the model, the rivals, the fact-check, the live quality check, the time and the tokens.
Search by company, sector or slug; 50 a page.

The archive holds nothing about who asked, so the creator comes from Redis: the worker records
each run's version against its account (`access:version_owner`), and versions from before that
are matched by slug and generation time to the reports each account generated. Deleting an
account removes it from both, and its reports then show as "Deleted or unknown"; so do reports
made before accounts existed.

**Where it was asked for from.** Each run's job keeps the requesting IP address (the real client
address: Caddy passes `X-Forwarded-For` through), and the worker files it with the version
(`access:version_ip`), shown under the creator. Versions from before 5 Dec 2026 have none.
Deleting the account forgets these too. The activity log (Admin → Activity) also records the IP
with every sign-in, visit, report viewed and report generated.

**Deleting a version.** Every row, and the admin bar on a version's report page (which also says
who created it, when and from where), has **Delete**, which asks first. It removes the version
from the archive with its scores, passages and saved embeddings, and from every account's
history. If it's the version the site serves, the site stops serving it, as if it had expired:
its page, PDFs, battlecards and place among the public samples go. The company's other versions
stay; copies in the nightly backups remain until they expire.

## Admin: Performance and Server tasks

Two admin-only sections (everything under `/api/admin/` is refused to anyone else):

- **Performance** (`/account/admin/performance`, [`app/admin_metrics.py`](../backend/app/admin_metrics.py)):
  from every archived report, time, tokens, searches, sources and rivals per report (median and
  slowest 5%), reports a day, and the fact-check's totals; failed runs by step, kind and service
  for 30 days (the worker counts them, since failed runs aren't archived); live quality
  monitoring (below), as a chart of judged precision a day against the eval baseline, with the
  latest reports judged; the eval runs started from Server tasks, against the baseline; and
  what's running now.
- **Server tasks** (`/account/admin/tasks`, [`app/admin_tasks.py`](../backend/app/admin_tasks.py)):
  buttons for the commands in this document, with a progress bar and a live log. A fixed list
  (run the evals, with an optional note of what changed, add reports to the evals, export eval cases with a download,
  export the results history (`make results` merges it into `backend/evals/history/` and rewrites
  [RESULTS.md](RESULTS.md)), back up now, list backups, archive summary,
  prepare news for the front page, re-score reports on shared scores, clear the PDF cache), grouped under Evals, Data and maintenance, and Backups,
  each a function the worker runs, never a shell command; each card shows
  the `docker exec` command it's the same as and says whether it's read-only, changes data, or
  costs money (those ask to confirm). One run of each at a time; runs and their logs are kept a
  week. Admin tasks may run for an hour (an eval run is a few reports), with no retry.

## Report quality evals

[`backend/evals/`](../backend/evals/) runs the real pipeline (every agent, the writer and the
fact-check, with the live model) on saved evidence: each case is a real report's sources and
passages, served by a replayed search engine (`evals/replay.py`), so runs are comparable and
cost only the model (about $0.35 a case, about $7 for the full set (the 3 runs of 23 Dec 2026, 20 cases each, cost about $21 in all)). Each report is measured for the guarantees
(every claim cited, citations that exist, rivals profiled), the fact-check's figures,
citation precision from an independent judge on every claim (in batches of 15), and recall: the
judge picks the most important facts from a sample of 8 of the case's pages and says which the
report states, since precision alone rewards saying less. From v0.1.136 a run also records F1
and F0.5 (precision and recall in one number), the judge's reason for each claim it rejects,
precision by report section, and the fact-checker graded as a classifier against the judge (a
confusion matrix with accuracy, precision, recall and F1, positive = "not supported"), for the
final verdict and the first checker alone. **Performance** shows them with their definitions,
and `make results` puts them in [RESULTS.md](RESULTS.md) (§4, and §7 for the 90% target).

**A development set.** Run the report evals can run on a few chosen cases (the choice is kept
in the browser; `python -m evals.run --live --cases a,b,c` from the command line). The cases run
`EVAL_CONCURRENCY` at a time (4), about 2 minutes and $0.35 each (a full run of 20 cases took 9 to
11 minutes), so a few cases cost a fraction of the full set. A development run is compared with the baseline's figures for the same cases (an
accepted baseline keeps each case's means, `by_case`), is never counted toward "Set the
baseline from the last 3 runs", and isn't a release's figures in RESULTS (its runs table marks
it "development"). Try ideas there; confirm on every case.

**The eval set's page.** **Admin → Eval set** sums the set up (cases in runs, excluded, sectors,
when last measured), filters it (all, in runs, excluded, or by company or sector), and lists every
case with its evidence, where it comes from (the repo, added here, or edited here) and its
figures in the latest run that had it. Every row has the same **In runs** switch: off leaves the
case out of runs (its name kept in `eval-cases/excluded.txt`; it stays listed), on brings it back,
for any case. **Edit** opens the case in a dialog: company, website, sector, fewest rivals, and
dropping saved pages (at least 3 stay); and, where it applies, **Revert to the repo's version**
(a repo case edited here) or **Delete case** (one added here), each after a confirmation that
says what it does. A repo case can't be deleted (it's in the image), only switched off. **Add
reports** searches the archive by company and adds the ticked reports in one task, with its
progress (Server tasks → Add to evals); a company already in the set is flagged, since its newer
report replaces its case. Each action has its own endpoint (`…/exclude`, `…/restore`, `…/revert`,
`DELETE`). Edits and exclusions live on the server; copy an edited case's file into
`backend/evals/cases/` to keep it. Any change to the set changes what the runs measure: set the
baseline again afterwards.

**Measuring a change (from v0.1.139).** Every eval run records every claim with its lineage and
verdicts in its own gzipped file (`eval-runs/` next to the archive on the server; merged into
`backend/evals/history/claims/` by `make results`). With those, from `backend/`:

    uv run python -m evals.compare --baseline <at> <at> <at> --variant <at> <at> <at>
    uv run python -m evals.rejudge noise --runs <at> --times 3      # the judge's own noise
    uv run python -m evals.rejudge second --runs <at> <at> <at>     # a second judge (Claude)
    uv run python -m evals.errors --runs <at> <at> <at>              # where judged precision is lost
    uv run python -m evals.labels export --runs <at> <at> <at> --second <judgements file>
    uv run python -m evals.labels label labels.csv                  # label in the terminal, blind
    uv run python -m evals.labels score labels.csv                  # once a person has labelled it
    uv run python -m evals.labels freeze labels.csv                 # the gold set, never rewritten
    uv run python -m evals.dataset export --runs <at> <at> <at>     # the verifier's training data

`compare` is the decision rule (a paired bootstrap; docs/RESULTS.md §2, Measurement protocol).
The second judge needs `ANTHROPIC_API_KEY` in `.env`. Cases run `EVAL_CONCURRENCY` at a time
(default 4). A baseline set in the admin panel keeps its runs' times, so later runs are judged by
the paired guard against them once their claims are recorded.

**The trained verifier** ([VERIFIER.md](VERIFIER.md), [DATASET.md](DATASET.md)): `make
train-verifier` (from the repo root) fine-tunes and evaluates it on the dataset above, with the
gold set if `GOLD=` names one; `CONFIG=ml/configs/smoke.json` runs the same code with a tiny
random model in seconds. It needs the `ml` dependency group (`uv sync --group ml`: PyTorch and
Transformers), which neither CI nor the default image installs.

**The evals at no cost, on this machine** (`make eval-local`, `scripts/eval-local.sh`): the same
cases on a local Ollama model (gpt-oss writes and checks, Qwen3 14B judges, by default; or the
models `.env` names when it points at Ollama). Every call goes to Ollama, never a paid API. Its
figures compare only with other local runs (`evals/baseline.local.json`, set with `make
eval-local-baseline`): a local model is not production's.

**Figures in the docs** (`evals/facts.py`, `docs/facts.json`): every number the README,
RESULTS.md, CASE_STUDY.md and PRODUCT.md quote is marked (`<!-- f:key -->…<!-- /f -->`) and
written by `make results` from the repo (cases, the baseline, production, experiments, test
counts). `make check` and CI fail when one is out of date.

**The experiment record.** [`backend/evals/history/experiments.json`](../backend/evals/history/experiments.json)
holds every change measured: what was seen, what changed, the measured effects (before, after,
p) and the decision, kept or not. `make results` renders it, with the benchmark by release, into
the README and RESULTS.md (`generated:` markers), and **Admin → Model quality**
(`GET /api/admin/evals/history`) shows it with every run (the repo's history plus the server's
runs not yet merged), each release's figures against the 90% target, and the chart. **Admin →
Evals, Explained** tells the same record for someone seeing it for the first time: where quality
stands against the target (precision, backed as written and recall, each explained), the six
steps of one eval run, precision over time with the judge changes named, every effect measured
with a test as before and after, labelled a real effect or within noise, and what's next. It
reads the same endpoint, so it types in no figure of its own.

**It runs only when you start it**, typically after changing prompts, the pipeline or the model:

- **Admin → Server tasks → Run the report evals** runs it on the server (with the server's
  OpenAI key); the results show on **Admin → Performance**.
- **Growing the eval set from the panel:** **Admin → Eval set → Add reports** (search by
  company), or open a version in **Report history** and press **Add to evals** (or **Server
  tasks → Add to evals** with archive ids). It saves the version's
  sources as a case on the server (`eval-cases/` next to the archive), then runs it once on the
  real structured sources to save their answers into the case (about
  the cost of one eval case, $0.35 or so). Adding several one after another is fine: each waits for the one before
  to finish (the others run one at a time and refuse a second). One case per company: adding another version replaces it, and a server case
  replaces a repo case of the same name. **Performance** lists the set (the repo's cases and the
  ones added here, which can be removed there) and, under the latest run, **Set the baseline
  from the last 3 runs**: their mean, kept in Redis (`evals:baseline`, in the nightly backup),
  becomes what later runs are compared with, until **Use the repo's baseline**
  ([`app/admin_evals.py`](../backend/app/admin_evals.py)). A single run varies by up to 10 points
  on a few cases, so the mean is steadier than any one run; the 3 must be on the same cases and
  hold every guarantee. **Use this run alone** takes just the latest run. The results table's
  **Lookups (not saved)** column should show few or none not saved for a case added this way. The task's download is the case
  files, to commit to `backend/evals/cases/` for local runs.
- **Admin → Server tasks → Export eval cases** saves reports as cases without recording their
  lookups (they're then answered "not saved" and the researchers search instead).
- Locally: `cd backend && uv run python -m evals.run --live` (reads `OPENAI_API_KEY` from
  `.env`); `--update-baseline` accepts the current results as the new baseline, but only from a
  complete run (every case ran, held its guarantees and was measured by the judge); a complete
  run worse than the baseline also needs `--accept-regression` (`ACCEPT_REGRESSION=1 make
  eval-local-baseline` locally). A refused update leaves the old baseline as it was.

**Structured lookups are replayed too** ([`evals/lookups.py`](../backend/evals/lookups.py)): each
case keeps the answers its lookups got (`lookups` in the case file), so SEC figures, pricing
history and job counts are the same on every run. A lookup the case never saw is answered "not
in this case's saved evidence" and the researcher searches instead; the results table counts
lookups and misses per case. `--record-lookups` asks the real sources for what a case hasn't
saved and writes their answers into the case file, to commit. It saves answers, including "no
such company", but never outages or rate limits: `uv run python -m evals.run --live
--record-lookups` (news needs `TAVILY_API_KEY` in your `.env`; leave it out with
`DATA_SOURCES=filings,profile,pricing,jobs,apps,research,github`). Cases saved before the
Wikidata source (`profile`, `CompanyProfile`) have no answers for it: their runs count those
calls as misses until `--record-lookups` saves them.

A run fails when a guarantee breaks or precision, "backed as written" or recall falls more than 10
points below the baseline (the one accepted in the panel, else `evals/baseline.json`) (runs vary by about that much with only a few cases; more
cases, then a tighter tolerance). Nothing runs on a schedule. The tests run the same harness
with the fake model.

**The fact-check's stages** (`app/pipeline/verify.py`): the checker (`FACT_CHECK_MODEL`)
judges every cited claim; a second checker (`SECOND_CHECK_MODEL`, default `gpt-6.3-astra`; empty
for none) judges again every claim the first passed, and its "no" stands; the writer corrects or
drops what either rejected, and a correction is re-checked by the stricter one; then the uncited
text (headline, summary, sector overview, conclusion, company descriptions) is checked against
the claims left and the scores, and any part that says more is rewritten (counted as
`prose_rewritten`, and kept as a `prose` flag for the evals). A failed call is tried once more;
what still couldn't be checked is counted (`unchecked`, `prose_unchecked`) and told to the
reader. Sources on a compared company's own website carry `owner`, and are labelled for the
writer, the checker and the reader. Scores the scorer made from thin evidence carry `thin` and
are drawn hollow (an asterisk in the score table). Keep `JUDGE_MODEL` on a model no checker
uses: the app logs a warning at startup when it isn't.

**A trained verifier beside the checkers** (`VERIFIER_MODE`, [VERIFIER.md](VERIFIER.md)):
`llm` (the default) leaves the fact-check as above; `cascade` lets claims the trained model is
confident are backed skip the first checker (the second still checks them); `veto` sends a claim
both checkers passed to the writer when the model is confident it isn't backed. Its thresholds
were chosen on validation and come with the model (`VERIFIER_PATH`, a folder saved by
`ml.train --save-model`). It needs the `ml` dependency group and the `ml/` package: without
them the report worker refuses to start rather than quietly checking with the LLMs alone. If the model
fails on a report, the LLM checks run as usual. The verification record counts
`verifier_skipped` and `verifier_vetoed`.

**Why claims weren't backed as written.** For every claim it rejects, the fact-checker gives a
one-sentence note and a kind of problem: `not_in_passages` (the cited passages don't mention
it), `different_figure` (a number, date or name differs), `partly` (only part is backed) or
`overstated` (a stronger claim, ranking or inference than the passages make). Each case's result
keeps them (`problems`, the counts, and `flagged`: each claim as first written, with its note and
whether it was corrected or removed), and the run's log and results table total them by kind.
They're for deciding what to improve in the writer; they never go in the report. The checker,
and the judge, see up to 6,000 characters of each cited source, the passages the writer was
given first.

**Live quality monitoring** ([`app/monitoring.py`](../backend/app/monitoring.py)) applies the
evals' judge to real reports: after each new report is archived, the worker queues a
`judge_report` job that reads a sample of its claims (up to 15, `LIVE_JUDGED`) against the passages they cite.
One model call, about a cent, in its own job so it never slows a report. Results (the last
1,000, in Redis as `judged:recent`) show on **Admin → Performance** as precision a day for 30
days next to the eval baseline, and a report more than 10 points under the baseline is flagged.
The evals answer "did my change make reports worse?" on fixed evidence; monitoring answers "are
today's reports as good as they should be?" on live ones. `MONITOR_QUALITY=false` turns it off.

**The public accuracy page** (`/quality`, `app/quality.py`) shows the fact-check's figures
summed over every report in the archive, updated hourly.

## Asking, battlecards and alerts

- **Questions** (`POST /api/reports/{slug}/ask`, `app/ask.py`): answered from the passages the
  report was written from, which the archive keeps since this feature (older reports say to
  regenerate). The question is embedded, the 12 closest passages are found (their embeddings
  cached in the archive), the model answers citing them, and the fact-check drops sentences
  their passages don't back. A free account is answered only from the sources behind the parts
  its copy shows (its copy lists no sources, so its answers carry no citation links). Monthly
  questions: Starter 10, Pro 300, Team 3,000 (shared), Enterprise no limit.
- **Battlecards** (`GET /api/reports/{slug}/battlecards/{rival}` and `/pdf`, `app/battlecards.py`):
  Pro and up; written from the report and the passages closest to that rival, fact-checked,
  cached for the report's lifetime. They're **made ahead**: when a report that a Pro (or
  higher) account, the admin or an open app asked for is finished, the report job makes every
  rival's card (three at a time, in the job's time left, `PREPARE_BATTLECARDS`), after marking
  the report done and before queueing its emails, so the emailed PDF has them. A card that
  isn't ready is made when it's opened; a Redis lock (`…:making`) means the worker and a
  viewer never make the same card twice (the viewer waits for the worker's). The report's
  PDF has a page per card after the conclusion; its cache key counts the cards in it, so a
  PDF rendered before they were all made isn't served once they are. A Starter copy shows the
  Battlecard button greyed out with a "Get Pro" chip, and its PDF an upgrade box instead.
- **Watches** run weekly or monthly; after each run the owner gets what changed by email and,
  with a Slack incoming webhook set on the account page (`/api/alerts/slack`), in Slack.
- **Every finished report goes to Slack** too, for each account that asked for it (the one who
  started the run and any who asked while it ran) and has a webhook: the `slack_report` job
  (`app/watches.py`), queued by the report job. A version with one before it in that account's
  history is "Regenerated: {company}" with what changed (the overall score, the dimensions that
  moved, rivals added or dropped, the new headline); a first one is "New report: {company}" with
  its headline. Both say who did it ("Regenerated by Jane Doe", from the account's name, else its
  address), and only ever the account whose webhook it is, never another account that asked for
  the same company. A watch's run posts once, through `email_changes`, signed "Re-run monthly,
  set up by …". Opening a cached report doesn't post; a failed post is logged, not retried.

## Signals

Tracked companies, checked every day, and what changed at them (`app/signals/`; the design
and what's still to build: [PLAN-signals.md](PLAN-signals.md)). Stage 1 is built: detection
and the feed; stage 2 adds the model's "why it matters", news stories, SEC figures, Slack
alerts and digests, recent signals on reports, a public demo feed and Workday and App Store
discovery ([PLAN-signals-stage2.md](PLAN-signals-stage2.md)); stage 3 measures them and links
them back to reports and watches (below).

- **Paid plans only.** Signals are a Pro-and-up feature end to end: `/api/tracked`, `/api/signals`,
  feedback, settings and a report's recent signals answer `403` to a Starter account (the admin
  always may), the header has no Signals link for one, and `/signals` sends it to the plans.
  Stopping tracking, a report's "What Changed Since" and the public demo feed stay open.
- **Tracking** (`PUT /api/tracked {report, company}`, Pro and up: Pro 10, Team 50 shared,
  Enterprise 200; `PRO_TRACKED`, `TEAM_TRACKED`, `ENTERPRISE_TRACKED`): from a report you can
  open, one of the companies it profiles (the **Track** button on each company card). Its
  probes come from that report's own structured sources (the CIK in the SEC address, the
  board in Greenhouse's, the org in GitHub's…), plus news by name. The signals worker then
  looks up what the report didn't have, once (the SEC filer by name, a job board from the
  website, the GitHub org from the domain, each kept only if it answers).
- **Checks** run on the **signals worker** (`arq app.signals.worker.SignalsWorkerSettings`;
  the `signals-worker` container in production, started by `make dev` locally), on its own
  queue (`compete:signals`), one at a time, so they never hold up a report. Every hour it
  queues the companies with a source due (at most 50). SEC filings, the job board, the App
  Store, GitHub and news are checked daily; the pricing page (Internet Archive) and research
  (OpenAlex) weekly; a source that fails is tried again in 6 hours. News is the only one that
  costs anything (a Tavily credit a check, about $0.24 a company a month).
- **What counts as a change** is in `app/signals/rules.py`, each threshold with its tests: a
  new SEC filing (an 8-K scored by its items: 5.02 officers changing is 4, 4.02 non-reliance is
  5), open roles moving 15% and 5 roles or more, a team moving 30%, a new team or one emptied,
  an app version or recent reviews falling half a star, a new GitHub repository or a star
  jump, a new news story (the same story from two outlets counts once), a price change on the
  archived pricing page, a new paper. The first check of a probe is its baseline.
- **Storage**: `signals.sqlite3` next to the archive (`SIGNALS_PATH` to move it), in the
  nightly backup. Companies are shared: ten accounts tracking Tesla cost one check. Snapshots
  are stored only when they change, pruned after 180 days (each probe keeps its last), and a
  company no one tracks is dropped after 90.
- **Why it matters** (`app/signals/triage.py`): after a check, one model call per company over
  its new signals scored 2 and up, with the company's context from the report it was tracked
  from. The model's score may move at most one step from the rules' (`rule_score` keeps the
  original), and a "why" with any number, or a capitalised name not starting a sentence, that
  isn't in the signal's evidence or the company's context is dropped (the score stands). A
  failed call leaves the rules' scores; the next check retries the last 3 days' untriaged ones.
- **News stories** (`app/signals/stories.py`): a new article whose title embeds within 0.86
  (cosine) of a news signal of the last 72 hours joins it ("also in…"); three outlets in all
  raise it a step. **SEC figures** (`app/signals/figures.py`): a new 10-Q or annual report gets
  revenue, operating income and net income against the same period a year before (revenue
  ±20%, or operating income changing sign, makes it a 4).
- **Alerts** (`app/signals/alerts.py`), to the accounts that track the company (not their
  teammates, never `system:` accounts), each signal once per channel (`deliveries`):
  **Slack** right after a check, at or above the account's threshold (default 4), one message
  per company, through the account's Slack webhook; the **digest** email at 08:03 UTC, weekly
  on Mondays (default) or daily, of what's scored 3 and up since the last one (a failed send
  is released and goes next time). Settings: `GET|PUT /api/signals/settings`, on the Signals
  page.
- **On reports**: `GET /api/reports/{slug}/signals`, the last 30 days' signals scored 3 and up
  for the report's companies your team tracks (**Recent Signals**). **Demo**: featuring a
  report tracks its subject under `system:demo`; `GET /api/signals/demo` (public) shows their
  latest signals on the landing page.
- **More probes**: a Workday career site a report cites (`{tenant}.wd{N}.myworkdayjobs.com`,
  only when the tenant is the company's own name), and the company's own App Store app found
  by its seller name.
- **Measuring them** (stage 3): 👍/👎 on each signal (`PUT /api/signals/{id}/feedback`, on the
  Signals page and a report's Recent Signals). **Admin → Performance → Signals** shows signals a
  day, the share scored High or Critical (too large means noise), "why"s written and dropped by
  the grounding check, 👍/👎 and failing checks by source, and the signals evals' latest run
  (`GET /api/admin/signals/metrics`). **The signals evals** (`evals/signals.py`,
  `uv run python -m evals.signals [--triage]`, or Server tasks → Run the signals evals): labelled
  snapshot pairs in `evals/signal_cases/` through the rules (precision, recall, score agreement)
  and, with the live model, through triage, an independent judge reading each "why" against its
  evidence (grounding). The 13 seed cases were written with the rules in view, so they pass;
  the real test is production's: **Server tasks → Export signal cases** saves the latest real
  snapshot pairs with what they raised and their 👍/👎 (a 👎 is labelled "not to be raised") as
  drafts to check and commit.
- **Back to reports and watches**: a regenerated report shows **What Changed Since the Last
  Version** (`GET /api/reports/{slug}/changes`: the signals found at its companies between its
  previous archived version and this one, scored 2 and up). A **Critical** signal (5) makes the
  trackers' watches on that company due now, so the next hourly watch run re-researches it
  (counted like any watch run), once per signal and account.
- **The feed**: `GET /api/signals?company=&min_score=&before=` (newest first; significance 2
  and up unless `min_score=1`), on the **Signals** page (`/signals`, in the header), with
  what's tracked, what's checked for each and when it last was. `/api/health` reports
  `"signals"`: whether the signals worker is running (reported, not required).

## Company facts

Above a report's executive summary, **At a glance** shows the company's CEO, when it was founded
and by whom, its headquarters, stock listings, market value, revenue, employees, parent company
and industry, with the opening of its English Wikipedia article
(`GET /api/company-facts/{website}?name=`, [`app/company_facts.py`](../backend/app/company_facts.py)).

- **Source:** Wikidata (structured, dated: a market value says "as of" its date) and the Wikipedia
  REST summary. No API key; the server fetches them and caches the result a week (a day when
  nothing is found), so visitors' browsers only talk to this site. Failures aren't cached.
- **The right company, or nothing:** Wikidata is searched by the company's name (then without
  "Inc.", "GmbH & Co. KG" and so on, then the website's name), and an entity is used only if its
  official website is the report's (the same domain, else the same name in another domain:
  sony.com and sony.co.in). "Sony" also finds Sony Music; only Sony Group has sony.com.
- **What holds now:** ended and deprecated statements are skipped (a past CEO), preferred ones
  win, and figures kept over time (employees, market value, revenue) use the latest. A missing
  English label falls back to the English Wikipedia title.
- Open without signing in (the samples), 60 new lookups an hour per client. Private companies
  often have no market value in Wikidata, and some have only a few facts: the card shows what
  there is, and nothing at all when the company isn't found.
- **Searching by name:** the search box takes a company's name or its website. A website starts
  a report at once; a name is looked up (`GET /api/company-search?q=`) and the matches that have
  an official website (never people) are offered as buttons, each with its icon, description
  and website, in Wikidata's order. Picking one starts the report from that website, so every
  report is still identified by its website. Signed in only, cached a day, and counted in the
  same hourly limit as facts; if the lookup fails, the box asks for the website instead.
- The card says the facts come from Wikidata and Wikipedia (CC BY-SA 4.0), not the report's
  research, so they aren't fact-checked against its sources. They aren't in the PDF.

## Search engines

- **`robots.txt`** ([`frontend/public/robots.txt`](../frontend/public/robots.txt)) lets crawlers
  into the public pages and the sample reports, and keeps them out of `/api/`, `/admin`,
  `/account`, `/keys`, `/history` and `/jobs/`.
- **`/sitemap.xml`** is made by the API ([`app/seo.py`](../backend/app/seo.py)): the public
  pages, and every featured report with the date it was generated. Featuring a report adds
  it; nothing to update by hand.
- **Each page sets its own title, description and canonical URL** (`usePageMeta`), and the
  pages behind an account, shared links and "not found" are `noindex`. Shared links also send
  `X-Robots-Tag: noindex`.
- **`index.html`** carries what crawlers that don't run JavaScript need: Open Graph and
  Twitter tags with a 1200×630 preview image (`public/og-image.jpg`, a screenshot of the
  landing page) and schema.org `WebApplication` data. Two marked regions, `seo:page` (title,
  description, canonical, previews) and `seo:content` (a `<noscript>`), change per page:
- **The public pages are pre-rendered at build time** (`npm run build` runs
  [`scripts/prerender.mjs`](../frontend/scripts/prerender.mjs)): the real app renders `/`,
  `/pricing`, `/quality`, `/docs`, `/terms`, `/privacy` and `/signup` in jsdom, signed out, and each page's
  head and HTML go into `dist/<page>/index.html` (its HTML inside the `<noscript>`, so visitors
  with JavaScript see exactly the app). Caddy serves `{path}/index.html` before the shell.
- **Featured report pages are filled in by the API** (`GET /api/seo/report-page/r/{slug}`,
  which `/r/*` goes through in the Caddyfile): the shell (fetched from the web container,
  `SITE_SHELL_URL`) with the report's title, description, canonical URL, `Article` data and
  the whole report as plain HTML. A report that isn't featured gets the shell unchanged, and
  if the API can't answer, Caddy serves the shell itself.

After a deploy, add the site to Google Search Console (and Bing Webmaster Tools), verify it,
and submit `https://compete.moosecodes.net/sitemap.xml`.

## Checks

```bash
cd backend
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run mypy app
cd .. && deploy/tests/remote-deploy.test.sh          # needs Docker

cd frontend
npm run typecheck && npm run lint && npm test
```

The tests use a fake LLM, fake search and fakeredis, so they never touch the
network or need API keys.
