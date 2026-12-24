# Incidents

What has gone wrong in production, why, and what now stops it happening again. Each entry
says what was seen, what was inferred and what is still unproven.

| # | Date | Release | What happened | Fix |
|---|---|---|---|---|
| 1 | 23 Dec 2026 | v0.1.149 | One stalled researcher made a whole report time out | A timeout on every model call; a research deadline that keeps the finished work ([#23](#1-a-stalled-model-call-sank-a-whole-report)) |
| 2 | 23 Dec 2026 | v0.1.152 | A deploy ran the droplet out of memory and took it offline | Mermaid loaded prebuilt; images built in GitHub Actions; swap ([#26, #28](#2-a-deploy-ran-the-droplet-out-of-memory)) |
| 3 | 23 Dec 2026 | v0.1.151 | Links from the docs site into the app went to pages that didn't exist | Links written for the docs' base path; a link check after every docs build ([#27](#3-the-docs-links-into-the-app-were-broken)) |

## 1. A stalled model call sank a whole report

**What was seen.** A report on benihana.com failed with *"The report took longer than 4 min
45 s and was stopped."* The planner had named five companies, and five researchers started in
parallel. Four finished within a minute. The fifth, for Gyu-Kaku, ran its data lookups, got
nothing back from any of them, and then never logged anything again. When the job hit its
time limit the worker stopped it, and the four finished researchers' work was thrown away.

**Cause (inferred).** An OpenAI call with no time limit. Gyu-Kaku's next step after its
lookups was to ask the model what to search for. Web searches and lookups have their own
timeouts and log a failure when they give up; Gyu-Kaku logged none, so the call left waiting
was almost certainly the model's. The OpenAI client was set up with retries but no `timeout`,
and the library's default is 10 minutes, longer than a whole report is allowed. The logs
don't record which call was waiting, so this fits the evidence but isn't proven.

**Fix** ([#23](https://github.com/moosecodes/competitor-analysis/pull/23), v0.1.150):

- **Every model call has a time limit.** `LLM_TIMEOUT_SECONDS` (90) gives up on a stalled
  OpenAI call, and the client retries it.
- **Research has a deadline.** `RESEARCH_SECONDS` (120) stops any researcher still going,
  and the report is written from the others' evidence. The report says whose research was cut
  short. Only if every researcher is cut short does the report fail.

**What stops it recurring.** A test runs the pipeline with a researcher that never returns
and checks that the report is still written from the rest
([`test_agents.py`](../backend/tests/test_agents.py)). The job's own limit
(`JOB_TIMEOUT_SECONDS`, 300) stays as the last line of defence.

## 2. A deploy ran the droplet out of memory

**What was seen.** The v0.1.152 deploy hung during the image build on the droplet. SSH then
timed out before connecting, and the site stopped answering. The droplet also hosts other
apps, so they went down too. The deploy was cancelled during the build, before any container
was replaced, and the droplet had to be power-cycled from the DigitalOcean panel. It came
back on v0.1.151, unchanged.

**Cause (inferred from timing).** The images were built on the droplet itself, a 4 GB
machine that runs everything else too. v0.1.152 added Mermaid diagrams to the docs site,
and VitePress bundled all of Mermaid into 205 chunks. That build most likely used up the
droplet's memory, leaving it swapping too hard to answer. The previous release, without
Mermaid, had deployed normally. Once the droplet stopped answering its memory couldn't be
read, so this is the likely cause rather than a measured one.

**Fix:**

- **Mermaid loaded prebuilt** ([#26](https://github.com/moosecodes/competitor-analysis/pull/26),
  v0.1.153). The docs load Mermaid's ready-made `mermaid.min.js` as a same-origin script on
  pages with a diagram. The docs build makes 6 chunks instead of 205.
- **Images built in GitHub Actions**
  ([#28](https://github.com/moosecodes/competitor-analysis/pull/28), v0.1.154). The Deploy
  workflow builds both images and pushes them to `ghcr.io/moosecodes`. The droplet only pulls
  them and starts the stack with `--no-build`. A failed pull stops before the running
  containers are touched. `deploy.sh --build` still builds on the droplet, as a fallback for
  a ref Actions hasn't built.
- **Swap.** The droplet now has a 2 GB swap file, as a safety net for everything else it runs.

**What stops it recurring.** The droplet no longer builds anything, so no build can take the
site down. Every container already had a memory limit
([`compose.production.yaml`](../deploy/compose.production.yaml)), but a build isn't a
container, which is how this one got past them.
[`remote-deploy.test.sh`](../deploy/tests/remote-deploy.test.sh) covers pull mode, build
mode and a failed pull.

## 3. The docs links into the app were broken

**What was seen.** On the new docs site, *API reference* gave a 404, and *Back to Compete*
went to the docs home instead of the site's.

**Cause.** VitePress adds its base path (`/docs/`) to every link in its config. The links had
been written with the base already in them, so `/docs/api` became `/docs/docs/api`. The
build's dead-link check only covers links between Markdown pages, so it didn't catch them.

**Fix** ([#27](https://github.com/moosecodes/competitor-analysis/pull/27), v0.1.154). The
links are written as VitePress expects (`/api`, and `../` for the site's home), and
[`check-links.mjs`](../frontend/docs-site/check-links.mjs) runs after every docs build. It
reads every link in the built pages and fails the build on any that lead to a page that
doesn't exist.

**What stops it recurring.** The link check runs in CI and in the image build, so a broken
link fails before it can be deployed.
