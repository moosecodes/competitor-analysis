# Results: how Compete's output was measured, and what moved it

Compete writes competitor analyses with LLM agents, and every report is only as good as its
claims. This is the record of how I measured that, what I changed because of it, and what each
change actually did, including the ones that didn't help. The tables marked *generated* are
rebuilt from the run history in the repo ([`backend/evals/history/`](../backend/evals/history))
by `make results`; the rest is written by hand.

![Eval results by run: backed as written and judged precision, grouped by release](images/eval-history.svg)

**Where it stands (v0.1.133, mean of 3 runs on 17 cases, one a company, judged by gpt-6.3-astra):**
88.5% of cited claims backed by their sources as first written (under the stricter two-model
fact-check), 78.9% of final claims judged supported by an independent model, and 15.7% recall.
The previous baseline (v0.1.96, 12 cases, judged by gpt-6.2-sol) was 94.7% and 80.6%. On the live site, 25 reports and 1,234 fact-checked claims so far (1 to 6 December 2026).

## 1. What's measured, and why these metrics

A report makes 40 to 60 cited claims. Two questions matter: *does the writer cite claims its
sources support?* and *after the pipeline's own checks, is what's left true to its sources?*
They're measured separately because a pipeline that grades itself shares its own blind spots.

| Metric | What it is | Why | Its limits |
|---|---|---|---|
| **Backed as written** | Share of cited claims the pipeline's fact-checker accepts unchanged, against the passages they cite | The writer's quality, before any repair | Measured by the pipeline's own checker: it can only find what that checker can see (see §3, experiment 3) |
| **Corrected / removed** | Claims the fact-checker rewrote once, or deleted | The cost of repair; a removal is content lost | Same checker |
| **Precision** | Share of final claims an independent judge rules supported by the passages they cite (every claim since v0.1.133; up to 15 a case before) | The reader's question: is what's left true? | Before v0.1.133, 15 claims a case was a small sample (noisy, see §2); a judge model can drift or differ (see experiment 4) |
| **Recall** (since v0.1.133) | Of the most important facts the judge picks from 8 of a case's pages, the share the report states | Precision alone rewards saying less (experiment 6) | A judge's pick of what matters; a sample of pages |
| **Claims a run** | How many claims the reports make | A guard: a pipeline can raise its rates by saying less | Fewer claims isn't always worse: one claim, one fact is easier to check |
| **Tokens, seconds, cost** | Per case and per report | Quality has to stay affordable (about $0.43 a report) | |

The judge prompt is separate from the fact-checker's, and since v0.1.95 it runs on a different,
stronger model (`gpt-6.2-sol`; the pipeline runs on `gpt-6-luna`). From v0.1.133 the second
fact-checker runs on `gpt-6.2-sol`, so the judge moved to `gpt-6.3-astra`, a model no checker
uses: precision before and after that release were measured by different judges, and need a new
baseline to compare.

## 2. Method

- **Replayable cases.** The eval set is 12 real reports' evidence (the pages found and the
  structured lookups' answers), saved and replayed. The research is identical on every run, so
  a difference between runs comes from the change, or from the model's sampling. Cases cover AI
  labs, chip makers, consumer electronics, banks, industrials and sports leagues.
- **Noise first, then effects.** One run varies: across the three baseline runs, backed as
  written moved by about 1 point and precision by about 4 (78.3% to 85.0%), because the judge
  sees only 15 claims a case. So every change gets **3 runs**, compared with the release before
  it by **Welch's t-test** (unequal variances) on the run means. With 3 runs a side, only a
  large, consistent effect reaches p < 0.05: a small change can be real and still read as noise.
- **A guard, not just a score.** A run fails if a metric falls more than 10 points below the
  accepted baseline, or if any guarantee breaks (an uncited claim, a citation to a source that
  doesn't exist). A change ships only if precision doesn't fall beyond noise.
- **Production follows.** Every new report on the live site is re-checked by the same judge
  afterwards (in its own job, so it never slows a report down), and every report's fact-check
  figures are kept with it in the archive. Evals predict; production confirms.

## 3. Experiment log

Each entry: what I saw, what I changed, what happened, what I decided.

### Before the evals: building on cost and design measurements

1. **Budget searches, not tokens (30 Nov).** Measured per report: web search cost about 20
   times all LLM calls together. *Decision:* researchers get a hard search budget (6 for the
   target, 4 per rival, 24 a report), enforced in code, rather than a token budget.
   *Result:* about $0.43 a report, 21 searches on average.
2. **A fact-check stage (30 Nov).** Every cited claim is checked against its passages,
   corrected once, removed if still unsupported. *Result in production (796 claims, 1 to 3 Dec):*
   85% backed as written, 11% corrected, 4% removed. *Not measured:* the move from a fixed
   pipeline to tool-using researcher agents (same day) came before the eval harness, so there's
   no A/B for it. It would be the first thing I'd replay now.

### With the evals

3. **Three cases weren't enough (4 to 5 Dec).** The first eval set, 3 cases, gave 95.5%
   precision. The same pipeline on 12 cases: 82.8% (mean of 3 runs). One 3-case run also swung
   by 10 points. *Decision:* 12 cases, added from real reports in the admin panel, and the
   baseline re-set on them. *Lesson:* the first number was flattering because the sample was
   small, not because the pipeline was good.
4. **The fact-checker's blind spot (v0.1.95, 5 Dec).** Logging every rejected claim showed
   correct claims being removed: the checker saw only the first 2,000 characters of each source,
   and 36% of sources were longer, so a fact from later in a page looked unsupported. *Change:*
   it reads the passages the writer used first, up to 6,000 characters, and says why it rejects
   a claim (`partly`, `overstated`, `not_in_passages`, `different_figure`). *Result:* backed as
   written **+8.4 points** (84.8% to 93.2%, p < 0.001); removals fell from 33 to 6 a run
   (p = 0.004); precision unchanged (p = 0.90). *Decision:* shipped. The biggest gain came from
   measuring correctly, not from a bigger model.
5. **A judge that isn't grading itself (v0.1.95).** Writer, checker and judge were all
   `gpt-6-luna`. *Change:* model per role; the judge on `gpt-6.2-sol`. *Result:* measured in the
   same runs as experiment 4, so the two can't be separated in the evals; precision held at
   82.4%. On the live site, judged precision fell from about 88% to 75% the day the switch went
   out, with no change to the pipeline. *Reading:* a stricter judge, not worse reports. Every
   live check now records its judge, so this can't be mistaken for a regression again.
6. **The writer's most common mistake (v0.1.96, 5 Dec).** The rejection reasons from
   experiment 4 showed 62% of rejected claims were only *partly* backed: several facts, one
   cited. *Change:* a writer rule: every fact backed by a passage it cites, one point per item,
   no unstated rankings or trends. *Result:* backed as written +1.5 points (p = 0.14, **not
   significant**) and precision −1.9 points (p = 0.21, not significant). What it did change,
   significantly: **19% fewer claims a run** (601 to 489, p < 0.001), 41% fewer corrections
   (p = 0.009), 11% fewer tokens (p = 0.02). *Decision:* kept. Its real effect is fewer, cleaner
   claims that need less repair, which suits a product sold on being fact-checked, but it is a
   trade-off: reports say less. Claims a report is now watched alongside the rates.

### Data quality, found while building features

7. **Not every "news" result is news (6 Dec).** In two real reports, 6 of 26 news results were
   index or quote pages ("Google News", "Blog | Microsoft AI", "AMD Stock Price Today").
   *Change:* an article test on the address and title, checked against every real result. They
   no longer reach the front page.
8. **Thumbnails: 56% coverage.** Of 25 real articles, 14 yielded a usable preview image; the
   misses were sites refusing automated requests or pages without one. *Decision:* fall back
   to the outlet's icon rather than fetch harder.
9. **Short headlines from a model, checked in code.** Tried on 14 real headlines before
   shipping: all kept their names and facts. Any line that comes back empty, too long or
   misnumbered is replaced by a rule, so the model is never on the critical path.

### What didn't help, or isn't known yet

- The writer rule's rate gains are within noise (experiment 6); its value is in volume and repair.
- Switching the judge lowered the reported precision without changing quality (experiment 5).
- The agent architecture was never A/B tested against the fixed pipeline (experiment 2).
- `WRITER_REASONING_EFFORT=medium` is built but untested.

## 4. Results by release *(generated)*

Each release's runs on the 12 cases: mean, and the range across runs.

<!-- BEGIN generated:releases -->
| Release | Runs | Backed as written: mean (range) | Precision: mean (range) | Claims a run | Removed a run |
|---|---|---|---|---|---|
| v0.1.93 | 3 | 84.8% (83.9% to 85.8%) | 82.8% (78.3% to 85.0%) | 568 | 33.0 |
| v0.1.95 | 3 | 93.2% (92.2% to 94.0%) | 82.4% (81.1% to 84.5%) | 601 | 5.7 |
| v0.1.96 | 3 | 94.7% (93.8% to 95.9%) | 80.6% (79.5% to 81.1%) | 489 | 5.7 |
<!-- END generated:releases -->

Each release against the one before it. **Bold**: more than run-to-run noise (Welch's t-test, p < 0.05).

<!-- BEGIN generated:compare -->
| Change | Backed as written | Precision | Claims a run | Corrected a run | Tokens a case |
|---|---|---|---|---|---|
| v0.1.93 → v0.1.95 | **+8.4 pts** (p<0.001) | -0.3 pts (p=0.90, noise) | **+6%** (p=0.031) | **-40%** (p=0.006) | -1% (p=0.57, noise) |
| v0.1.95 → v0.1.96 | +1.5 pts (p=0.14, noise) | -1.9 pts (p=0.21, noise) | **-19%** (p<0.001) | **-41%** (p=0.009) | **-11%** (p=0.020) |
<!-- END generated:compare -->

Every run:

<!-- BEGIN generated:runs -->
| Run (UTC) | Release | Cases | Backed as written | Precision | Judge | Claims | Corrected | Removed | What changed |
|---|---|---|---|---|---|---|---|---|---|
| 4 Dec 04:33 | v0.1.82 | 3 | 92.8% | 95.5% | gpt-6-luna | 146 | 5 | 6 | first eval set: 3 cases (Anthropic, Rittal, Sony) |
| 5 Dec 19:41 | v0.1.93 | 12 | 86.2% | 83.9% | gpt-6-luna | 556 | 53 | 29 | 12 cases; 3 server copies were outdated (removed, run again) |
| 5 Dec 19:53 | v0.1.93 | 12 | 83.9% | 78.3% | gpt-6-luna | 558 | 59 | 35 | baseline: 12 cases |
| 5 Dec 20:04 | v0.1.93 | 12 | 84.6% | 85.0% | gpt-6-luna | 566 | 61 | 29 | baseline: 12 cases |
| 5 Dec 20:16 | v0.1.93 | 12 | 85.8% | 85.0% | gpt-6-luna | 580 | 52 | 35 | baseline: 12 cases |
| 5 Dec 21:26 | v0.1.95 | 12 | 93.3% | 81.7% | gpt-6.2-sol | 590 | 36 | 3 | fact-checker sees the writer's passages, 6,000 chars; judge on gpt-6.2-sol |
| 5 Dec 21:38 | v0.1.95 | 12 | 92.2% | 81.1% | gpt-6.2-sol | 616 | 36 | 12 | fact-checker sees the writer's passages, 6,000 chars; judge on gpt-6.2-sol |
| 5 Dec 21:50 | v0.1.95 | 12 | 94.0% | 84.5% | gpt-6.2-sol | 598 | 32 | 2 | fact-checker sees the writer's passages, 6,000 chars; judge on gpt-6.2-sol |
| 5 Dec 22:06 | v0.1.96 | 12 | 95.9% | 81.1% | gpt-6.2-sol | 495 | 16 | 4 | writer rule: every fact backed by a passage it cites, one point per item |
| 5 Dec 22:16 | v0.1.96 | 12 | 93.8% | 79.5% | gpt-6.2-sol | 478 | 22 | 8 | writer rule: every fact backed by a passage it cites, one point per item |
| 5 Dec 22:41 | v0.1.96 | 12 | 94.3% | 81.1% | gpt-6.2-sol | 494 | 23 | 5 | writer rule (a slow run: OpenAI latency, times only) |
<!-- END generated:runs -->

## 5. Production *(generated)*

The live site by day: each report's own fact-check, and the independent judge's precision on
up to 15 of its claims. The judge column matters: `gpt-6.2-sol` is stricter than `gpt-6-luna`
(experiment 5). Few reports a day, so read trends, not single days.

<!-- BEGIN generated:production -->
| Day | Reports | Claims checked | Backed as written | Corrected | Removed | Judged precision | Judge |
|---|---|---|---|---|---|---|---|
| 2026-12-01 | 11 | 544 | 85.1% | 57 | 24 | 89.2% (8 judged) | gpt-6-luna |
| 2026-12-02 | 4 | 207 | 83.1% | 27 | 8 | 85.0% (4 judged) | gpt-6-luna |
| 2026-12-03 | 1 | 45 | 88.9% | 3 | 2 | 93.3% (1 judged) | gpt-6-luna |
| 2026-12-04 | 6 | 263 | 86.7% | 28 | 7 | 84.5% (6 judged) | gpt-6-luna |
| 2026-12-05 | 1 | 0 | – | 0 | 0 | 93.3% (1 judged) | gpt-6-luna |
| 2026-12-06 | 4 | 175 | 89.1% | 16 | 3 | 75.0% (4 judged) | gpt-6.2-sol |
<!-- END generated:production -->

What it shows so far: after v0.1.95 and v0.1.96 shipped (5 December), backed as written on the
live site rose from 85 to 87% (1 to 4 December) to 89.1% (6 December), and removals fell from
4.4% of claims to 1.7%. That matches the evals, on a small number of reports.

## 6. Keeping it up

After a change that could move quality:

1. **Admin → Server tasks → Run the report evals**, three times, with a note of what changed
   (each run records its release and models itself).
2. If it's better (or no worse beyond noise), accept it as the baseline in the admin panel.
3. **Export results history** (Server tasks), save `results-history.zip` in the repo root,
   and run `make results`: it merges the new runs and live checks into
   [`backend/evals/history/`](../backend/evals/history) and rewrites the generated tables
   here, the comparison with its p-values, and the chart.
4. Add the experiment to §3: what you saw, what changed, what happened, what you decided.
5. Commit the history, this file and the chart together.

The server keeps only its last 50 eval runs; the repo keeps every one.

## 7. What I'd test next

- **The stricter fact-check (v0.1.133)**: a second checker, the prose check, own-site labels and
  retries, all unmeasured so far. Three runs against the current baseline, now judging every
  claim and measuring recall, would show what they do to precision, claims a run and cost.
- **More runs.** With 3 runs a change, a 2-point effect is still hard to see; 5 would help.
- **The writer's reasoning effort** (`WRITER_REASONING_EFFORT=medium`): does more thinking
  raise backed as written without the claim count falling?
- **Agents against the fixed pipeline**, replayed on the same 12 cases (experiment 2).
- **A judge from another model family** (Claude), to check the judge isn't sharing the
  writer's blind spots, and an agreement rate between two judges.
- **A recall baseline.** Recall is measured from v0.1.133; it needs a baseline of its own.
