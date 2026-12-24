# Results: how Compete's output was measured, and what moved it

Compete writes competitor analyses with LLM agents, and every report is only as good as its
claims. This is the record of how I measured that, what I changed because of it, and what each
change actually did, including the ones that didn't help. The tables marked *generated* are
rebuilt from the run history in the repo ([`backend/evals/history/`](../backend/evals/history))
by `make results`; the rest is written by hand.

![Eval results by run: backed as written and judged precision, grouped by release](images/eval-history.svg)

**Where it stands (the accepted baseline, v0.1.133: mean of 3 runs on <!-- f:eval_cases -->17<!-- /f --> cases, one a
company, judged by <!-- f:judge -->gpt-6.2-sol<!-- /f -->):** <!-- f:baseline.backed_as_written -->87.0%<!-- /f --> of cited claims backed by their
sources as first written (under the stricter two-model fact-check), <!-- f:baseline.precision -->88.3%<!-- /f --> of final
factual claims judged supported by an independent model (recommendations judged but not scored,
experiment 17; <!-- f:baseline.precision_with_recommendations -->78.1%<!-- /f --> counting them), and <!-- f:baseline.recall -->17.5%<!-- /f --> recall. The previous
baseline (v0.1.96, 12 cases, judged by gpt-6.2-sol) was 94.7% and 80.6%. On the live site,
<!-- f:production.reports -->65<!-- /f --> reports and <!-- f:production.claims -->3,192<!-- /f --> fact-checked claims are recorded, from
<!-- f:production.from -->1 Dec<!-- /f --> to <!-- f:production.to -->21 Dec 2026<!-- /f -->.

Figures in the prose here and in the README are generated too (`evals/facts.py`, from
[`docs/facts.json`](facts.json)), and CI fails if one falls out of date.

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
| **Must-have facts** (from v0.1.147; single-detail facts from experiment 16: <!-- f:exp16.must_have_facts_stated -->15.2% → 34.7%<!-- /f --> stated) | For a case with a list a person wrote ([`evals/must_have/`](../backend/evals/must_have), 5 to 25 facts an analyst would expect in any good report on the company, one figure, name, date or event each, each from one of the case's saved pages), the share the report states; contradictions are counted apart | Recall's facts come from random pages, so it can't say whether a report missed what matters; this can | Only cases with a list count, so the figure is over those; a person's choice of what matters; changing a list starts a new series. All 17 cases have a list (277 facts, 13 to 21 a case, from 159 bundled ones split in experiment 16); the judge gives a reason for every verdict, saved with the run; an AI assistant suggested the facts and a person reviewed and approved each list, as its `author` says |
| **F1 and F0.5** (since v0.1.136) | Precision and recall in one number: F1 = 2PR / (P + R) weighs them equally; F0.5 weighs precision more, as a product sold on being fact-checked should | One number to track, that saying less can't raise | Recall's ceiling is low by design (a report can't state every fact on 8 pages), so F1 is far below precision; compare it across runs, not with precision |
| **The fact-checker as a classifier** (since v0.1.136) | Every claim as the writer first wrote it, the checker's verdict against the judge's. Positive = "not supported", what a checker exists to catch: **accuracy** (share of verdicts the judge agrees with), **precision** (of the claims it rejected, the share the judge also rejects; low = false alarms, good claims lost), **recall** (of the claims the judge rejects, the share it caught; low = errors reaching the reader), **F1** | Precision of the report can only rise if the checker catches more of what the judge rejects: its recall is the lever | The judge is the reference, not the truth: where they disagree either could be wrong. A hand-labelled sample would measure the judge itself |
| **Precision by section, the judge's reasons** (since v0.1.136) | The judge says why it rejects a claim (partly, not in the passages, a different figure, overstated, not a fact), and precision is split by report section | Where the lost points are, so a change can aim at the biggest share | |
| **Claims a run** | How many claims the reports make | A guard: a pipeline can raise its rates by saying less | Fewer claims isn't always worse: one claim, one fact is easier to check |
| **Tokens, seconds, cost** | Per case and per report | Quality has to stay affordable (about $0.43 a report) | |

The judge prompt is separate from the fact-checker's, and since v0.1.95 it runs on a different,
stronger model (`gpt-6.2-sol`; the pipeline runs on `gpt-6-luna`). From v0.1.133 the second
fact-checker runs on `gpt-6.2-sol`, so the judge moved to `gpt-6.3-astra`, a model no checker
uses: precision before and after that release were measured by different judges, and need a new
baseline to compare.

From v0.1.145 the two swap roles: the second fact-checker runs on `gpt-6.3-astra` and the judge
on `gpt-6.2-sol`, still a model no checker uses (experiment 14). Precision and recall under Sol are
a new series, compared only with each other. Its baseline, the mean of 3 runs on v0.1.147 over the
17 cases: <!-- f:exp14.precision -->78.1%<!-- /f --> precision, <!-- f:exp14.backed_as_written -->87.0%<!-- /f --> backed as written, <!-- f:exp14.recall -->17.5%<!-- /f --> recall
([`baseline.json`](../backend/evals/baseline.json)).

## 2. Method

- **Replayable cases.** The eval set is <!-- f:eval_cases -->17<!-- /f --> real reports' evidence, one a company (the
  pages found and the structured lookups' answers), saved and replayed (12 cases until v0.1.133,
  20 for that release; see experiments 3, 11 and 12). The research is identical on every run, so
  a difference between runs comes from the change, or from the model's sampling. Cases cover AI
  labs, chip makers, consumer electronics, banks, industrials and sports leagues.
- **What a run costs.** Only the model is paid for: the search is replayed. The three runs of
  23 Dec 2026 (v0.1.147, the server's 20 cases each) cost about $21 in OpenAI credit together:
  about $7 a run, $0.35 a case. A run took 9 to 11 minutes, 4 cases at a time.
- **Noise first, then effects.** One run varies: across the three v0.1.93 baseline runs, backed
  as written moved by about 1 point and precision by about 4 (78.3% to 85.0%), because the judge
  then saw only 15 claims a case. So every change gets **3 runs**, compared with the release before
  it by **Welch's t-test** (unequal variances) on the run means. With 3 runs a side, only a
  large, consistent effect reaches p < 0.05: a small change can be real and still read as noise.
- **A guard, not just a score.** A run fails if a metric falls more than 10 points below the
  accepted baseline, or if any guarantee breaks (an uncited claim, a citation to a source that
  doesn't exist). A change ships only if precision doesn't fall beyond noise.
- **Production follows.** Every new report on the live site is re-checked by the same judge
  afterwards (in its own job, so it never slows a report down), and every report's fact-check
  figures are kept with it in the archive. Evals predict; production confirms.

### Measurement protocol, from v0.1.139

Before any change aimed at 90%, the measurement itself was checked and tightened:

- **What precision covers.** Only *cited* claims: key findings, strengths and weaknesses, SWOT,
  risks (`title: description`), recommendations (`title: rationale`) and products
  (`name: description Sales: …`), judged as the same text the fact-checker sees. The uncited prose
  (headline, summary, overview, conclusion, company descriptions) is never judged; only the
  pipeline's own prose check reads it.
- **Judge and checker input: same text, not the same frame.** Both see each cited source's text
  cut to 6,000 characters (in a replay a page is one chunk, so the same text in the same order).
  But the checker sees each source's title, domain and whether it is a compared company's own
  website, and the claim's section; the judge sees neither, and its rubric has no rule about a
  company's self-description stated as fact, which the checker is told to reject. The two can
  disagree on exactly those claims by design; the error analysis measures how often.
- **A missing page is not a bad claim.** A claim whose cited page the case lacks gets an empty
  passage and would be judged unsupported; every run now counts these (`empty_passages`), and
  comparisons can leave them out.
- **A correction's recheck.** A rewritten claim is rechecked by the second checker only (the first
  checker reruns only when there is no second); a rewrite with no verdict is removed, and a
  product row is never rewritten, so a flagged product is always removed.
- **Every claim is recorded.** Each run keeps every claim, final and as first written, with its
  section, sources (own site, third party, which structured lookup), origin (as written or
  corrected), both checkers' verdicts, the recheck and the judge's ruling and reason
  ([`evals/history/claims/`](../backend/evals/history/claims)).
- **The decision rule is a paired bootstrap.** Each case is compared with itself across the two
  arms; 10,000 resamples of the cases, then the claims within each, give a 95% interval for each
  difference ([`evals/compare.py`](../backend/evals/compare.py)). A run *fails* if precision's
  interval lies wholly below −2 points or claims a report fall more than 5%; a change is
  *accepted* only if precision's interval lies wholly above 0, claims fall no more than 5% and
  recall isn't surely worse, with cost and latency reported (flagged above +20%). Welch's t-test
  stays in §4 for continuity. Until a baseline's runs have recorded claims, the old 10-point rule
  applies.
- **Checking the judge.** Its own noise (the same outputs re-judged 3 times), a second judge from
  another model family (`claude-opus-5-5`, through Anthropic's API: agreement, Cohen's kappa, and
  precision with and without the claims the judges disagree on), and a hand-labelled gold set of
  200 claims (160 final, stratified by verdict, section and reason, and 40 the checker rejected as
  first written), labelled in the terminal without seeing any model's verdict (supported, partly,
  unsupported, ambiguous; `python -m evals.labels label`), that the judge, the checkers and the
  second judge are each scored against: Cohen's kappa with a 95% bootstrap interval and the
  confusion matrix. Judge–human agreement: not yet measured.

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

10. **A harness bug hid four runs (8 Dec).** Four server runs failed every case: the replayed
    structured lookups lacked a method a new data source needed (`company_profile`), so no
    report was made. *Change:* fixed in the replay; the runs are kept in the history, set aside.
    *Lesson:* a run that fails every case is a harness problem until shown otherwise.
11. **A stricter, two-model fact-check (v0.1.133, 12 Dec).** Every claim the first checker passes
    is checked again by `gpt-6.2-sol`, whose "no" stands; the uncited text (headline, summary,
    overview, conclusion, descriptions) is checked against the claims; own-site sources are
    labelled. The judge moved to `gpt-6.3-astra` (no checker's model) and now reads every claim,
    and the set grew to 20 cases. *Result:* backed as written 88.6%, precision 80.6%, recall
    16.3% (3 runs). *Not comparable* with v0.1.96: the judge, the number of claims judged and
    the cases all changed at once, so this is a new baseline, not an effect. Backed as written
    fell 6 points because the second checker rejects more, which is what it's for.
12. **One case a company (v0.1.135, 12 Dec).** Three of the 20 cases were extra versions of
    Apple and NVIDIA, weighting two companies. *Change:* the set is one case a company (17); the
    baseline is the same 3 runs' means over them: backed as written 88.5%, precision 78.9%,
    recall 15.7%.
13. **Measuring where precision is lost (v0.1.136).** Precision has sat at 79 to 83% through
    every change. *Change:* the judge says why it rejects each claim, precision is split by
    section, and the fact-checker is graded against the judge as a classifier (confusion matrix,
    accuracy, precision, recall, F1). Release names were also missing from server runs (`dev`):
    the worker now gets the release. A development set (a few cases, compared with the
    baseline's figures for the same cases) makes trying an idea a third of the cost; a change
    only counts once confirmed on all 17. *Next:* the first runs with these figures pick the
    first target (§7).

### Every experiment at a glance *(generated)*

From [`backend/evals/history/experiments.json`](../backend/evals/history/experiments.json), the
same record the README and Admin → Model quality show. Bold: beyond run-to-run noise (p < 0.05).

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

### What didn't help, or isn't known yet

- The writer rule's rate gains are within noise (experiment 6); its value is in volume and repair.
- Switching the judge lowered the reported precision without changing quality (experiment 5).
- The agent architecture was never A/B tested against the fixed pipeline (experiment 2).
- `WRITER_REASONING_EFFORT=medium` is built but untested.

## 4. Results by release *(generated)*

Each release's runs, by judge and number of cases: mean, and the range across runs. A new judge
or a new case set measures differently, so it starts a new series rather than being compared
with the old one. **To 90%** is how far mean judged precision is from the target (§7).

<!-- BEGIN generated:releases -->
| Release (cases, judge) | Runs | Backed as written | Precision | To 90% | Recall | F1 | Checker F1 | Claims a run | Removed a run |
|---|---|---|---|---|---|---|---|---|---|
| v0.1.93 (12 cases, gpt-6-luna) | 3 | 84.8% (83.9% to 85.8%) | 82.8% (78.3% to 85.0%) | 7.2 pts short | – | – | – | 568 | 33.0 |
| v0.1.95 (12 cases, gpt-6.2-sol) | 3 | 93.2% (92.2% to 94.0%) | 82.4% (81.1% to 84.5%) | 7.6 pts short | – | – | – | 601 | 5.7 |
| v0.1.96 (12 cases, gpt-6.2-sol) | 3 | 94.7% (93.8% to 95.9%) | 80.6% (79.5% to 81.1%) | 9.4 pts short | – | – | – | 489 | 5.7 |
| v0.1.133 (20 cases, gpt-6.3-astra) | 3 | 88.6% (88.3% to 88.8%) | 80.6% (79.2% to 82.7%) | 9.4 pts short | 16.3% (15.6% to 17.0%) | 27.2% (26.1% to 28.0%) | – | 872 | 53.3 |
| v0.1.147-401fbdf (20 cases, gpt-6.2-sol) | 3 | 86.7% (86.4% to 87.3%) | 78.2% (77.3% to 79.1%) | 11.8 pts short | 17.6% (15.4% to 19.8%) | 28.7% (25.7% to 31.5%) | 39.1% (36.5% to 44.1%) | 813 | 56.3 |
<!-- END generated:releases -->

Each release against the one before it. **Bold**: more than run-to-run noise (Welch's t-test, p < 0.05).

<!-- BEGIN generated:compare -->
| Change | Backed as written | Precision | Recall | Claims a run | Corrected a run | Tokens a case |
|---|---|---|---|---|---|---|
| v0.1.93 → v0.1.95 | **+8.4 pts** (p<0.001) | new judge (gpt-6.2-sol) | new judge (gpt-6.2-sol) | **+6%** (p=0.031) | **-40%** (p=0.006) | -1% (p=0.57, noise) |
| v0.1.95 → v0.1.96 | +1.5 pts (p=0.14, noise) | -1.9 pts (p=0.21, noise) | – | **-19%** (p<0.001) | **-41%** (p=0.009) | **-11%** (p=0.020) |
| v0.1.96 → v0.1.133 | not compared: cases 12 → 20 | – | – | – | – | – |
| v0.1.133 → v0.1.147-401fbdf | **-1.9 pts** (p=0.010) | new judge (gpt-6.2-sol) | new judge (gpt-6.2-sol) | **-7%** (p=0.003) | +14% (p=0.08, noise) | **-2%** (p=0.045) |
<!-- END generated:compare -->

Where the latest series loses precision, and how well the fact-checker catches what the judge
rejects (the error analysis each improvement starts from):

<!-- BEGIN generated:quality -->
From the 3 runs of v0.1.147-401fbdf (20 cases, gpt-6.2-sol).

| Section | Claims judged | Share of claims | Precision |
|---|---|---|---|
| SWOT | 474 | 19% | 89.0% |
| Strength | 463 | 19% | 91.6% |
| Weakness | 362 | 15% | 93.9% |
| Key finding | 326 | 13% | 91.4% |
| Recommendation (not scored) | 286 | 12% | 4.9% |
| Product | 286 | 12% | 66.1% |
| Risk | 243 | 10% | 92.2% |

Why the judge rejected claims: partly 360 (68%), not_a_fact 115 (22%), different_figure 28 (5%), overstated 13 (2%), not_in_passages 13 (2%).

The fact-check against the judge, on 2609 claims as first written (positive = not supported):

| | Judge: not supported | Judge: supported |
|---|---|---|
| **Checker: rejected** | 206 (caught) | 136 (false alarm) |
| **Checker: passed** | 501 (missed) | 1766 (right to pass) |

Accuracy 75.6%, precision 60.2%, recall 29.1%, F1 39.3%.

The first checker alone against the judge, on 2609 claims as first written (positive = not supported):

| | Judge: not supported | Judge: supported |
|---|---|---|
| **Checker: rejected** | 135 (caught) | 90 (false alarm) |
| **Checker: passed** | 572 (missed) | 1812 (right to pass) |

Accuracy 74.6%, precision 60.0%, recall 19.1%, F1 29.0%.
<!-- END generated:quality -->

Every run:

<!-- BEGIN generated:runs -->
| Run (UTC) | Release | Cases | Backed as written | Precision | Recall | F1 | Checker F1 | Judge | Claims | Corrected | Removed | What changed |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 4 Dec 04:33 | v0.1.82 | 3 | 92.8% | 95.5% | – | – | – | gpt-6-luna | 146 | 5 | 6 | first eval set: 3 cases (Anthropic, Rittal, Sony) |
| 5 Dec 19:41 | v0.1.93 | 12 | 86.2% | 83.9% | – | – | – | gpt-6-luna | 556 | 53 | 29 | 12 cases; 3 server copies were outdated (removed, run again) |
| 5 Dec 19:53 | v0.1.93 | 12 | 83.9% | 78.3% | – | – | – | gpt-6-luna | 558 | 59 | 35 | baseline: 12 cases |
| 5 Dec 20:04 | v0.1.93 | 12 | 84.6% | 85.0% | – | – | – | gpt-6-luna | 566 | 61 | 29 | baseline: 12 cases |
| 5 Dec 20:16 | v0.1.93 | 12 | 85.8% | 85.0% | – | – | – | gpt-6-luna | 580 | 52 | 35 | baseline: 12 cases |
| 5 Dec 21:26 | v0.1.95 | 12 | 93.3% | 81.7% | – | – | – | gpt-6.2-sol | 590 | 36 | 3 | fact-checker sees the writer's passages, 6,000 chars; judge on gpt-6.2-sol |
| 5 Dec 21:38 | v0.1.95 | 12 | 92.2% | 81.1% | – | – | – | gpt-6.2-sol | 616 | 36 | 12 | fact-checker sees the writer's passages, 6,000 chars; judge on gpt-6.2-sol |
| 5 Dec 21:50 | v0.1.95 | 12 | 94.0% | 84.5% | – | – | – | gpt-6.2-sol | 598 | 32 | 2 | fact-checker sees the writer's passages, 6,000 chars; judge on gpt-6.2-sol |
| 5 Dec 22:06 | v0.1.96 | 12 | 95.9% | 81.1% | – | – | – | gpt-6.2-sol | 495 | 16 | 4 | writer rule: every fact backed by a passage it cites, one point per item |
| 5 Dec 22:16 | v0.1.96 | 12 | 93.8% | 79.5% | – | – | – | gpt-6.2-sol | 478 | 22 | 8 | writer rule: every fact backed by a passage it cites, one point per item |
| 5 Dec 22:41 | v0.1.96 | 12 | 94.3% | 81.1% | – | – | – | gpt-6.2-sol | 494 | 23 | 5 | writer rule (a slow run: OpenAI latency, times only) |
| 8 Dec 03:16 | – | 19 | – | – | – | – | – | gpt-6.2-sol | – | 0 | 0 | harness bug: the replayed lookups lacked company_profile, so every case failed (no figures) |
| 8 Dec 07:23 | – | 19 | – | – | – | – | – | gpt-6.2-sol | – | 0 | 0 | harness bug: the replayed lookups lacked company_profile, so every case failed (no figures) |
| 8 Dec 07:31 | – | 19 | – | – | – | – | – | gpt-6.2-sol | – | 0 | 0 | harness bug: the replayed lookups lacked company_profile, so every case failed (no figures) |
| 8 Dec 08:01 | – | 19 | – | – | – | – | – | gpt-6.2-sol | – | 0 | 0 | harness bug: the replayed lookups lacked company_profile, so every case failed (no figures) |
| 12 Dec 20:40 | v0.1.133 | 20 | 88.7% | 79.8% | 17.0% | 28.0% | – | gpt-6.3-astra | 876 | 54 | 47 | two-model fact-check, prose check, own-site labels; judge gpt-6.3-astra; 20 cases (7 added on the server) |
| 12 Dec 21:32 | v0.1.133 | 20 | 88.3% | 82.7% | 16.4% | 27.4% | – | gpt-6.3-astra | 859 | 46 | 60 | two-model fact-check, prose check, own-site labels; judge gpt-6.3-astra; 20 cases (7 added on the server) |
| 12 Dec 22:05 | v0.1.133 | 20 | 88.8% | 79.2% | 15.6% | 26.1% | – | gpt-6.3-astra | 881 | 52 | 53 | two-model fact-check, prose check, own-site labels; judge gpt-6.3-astra; 20 cases (7 added on the server) |
| 23 Dec 05:25 | v0.1.147-401fbdf | 20 | 86.5% | 77.3% | 19.8% | 31.5% | 44.1% | gpt-6.2-sol | 825 | 60 | 57 | baseline 1 of 3: judge gpt-6.2-sol, must-have lists for 17 cases (v0.1.147) |
| 23 Dec 05:36 | v0.1.147-401fbdf | 20 | 86.4% | 78.1% | 15.4% | 25.7% | 36.7% | gpt-6.2-sol | 806 | 58 | 59 | baseline 2 of 3: judge gpt-6.2-sol, must-have lists for 17 cases (v0.1.147) |
| 23 Dec 05:47 | v0.1.147-401fbdf | 20 | 87.3% | 79.1% | 17.7% | 28.9% | 36.5% | gpt-6.2-sol | 809 | 55 | 53 | baseline 3 of 3: judge gpt-6.2-sol, must-have lists for 17 cases (v0.1.147) |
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
| 2026-12-07 | 13 | 671 | 95.5% | 20 | 10 | 80.0% (11 judged) | gpt-6.2-sol |
| 2026-12-09 | 2 | 125 | 89.6% | 5 | 8 | 80.0% (2 judged) | gpt-6.2-sol |
| 2026-12-10 | 18 | 882 | 90.7% | 37 | 45 | 79.2% (18 judged) | gpt-6.2-sol |
| 2026-12-11 | 2 | 119 | 91.6% | 7 | 3 | 86.7% (2 judged) | gpt-6.2-sol |
| 2026-12-13 | 1 | 63 | 87.3% | 6 | 2 | 86.7% (1 judged) | gpt-6.3-astra |
| 2026-12-14 | 1 | 52 | 96.2% | 1 | 1 | 80.0% (1 judged) | gpt-6.3-astra |
| 2026-12-21 | 1 | 46 | 84.8% | 7 | 0 | 86.7% (1 judged) | gpt-6.3-astra |
<!-- END generated:production -->

What it shows so far: after v0.1.95 and v0.1.96 shipped (5 December), backed as written on the
live site rose from 85 to 87% (1 to 4 December) to 89.1% (6 December), and removals fell from
4.4% of claims to 1.7%. That matches the evals, on a small number of reports.

## 6. Keeping it up

After a change that could move quality:

1. Try the idea on a **development set** first (Run the report evals → A development set: a
   few cases, for a fraction of the cost). It's compared with the baseline's figures for the
   same cases, and never becomes the baseline or a release's figures.
2. If it looks better, **Admin → Server tasks → Run the report evals** on all cases, three
   times, with a note of what changed (each run records its release and models itself).
3. If it's better (or no worse beyond noise), accept it as the baseline in the admin panel.
4. **Export results history** (Server tasks), save `results-history.zip` in the repo root,
   and run `make results`: it merges the new runs and live checks into
   [`backend/evals/history/`](../backend/evals/history) and rewrites the generated tables
   here and in the README, the comparison with its p-values, and the chart.
5. Add the experiment to [`experiments.json`](../backend/evals/history/experiments.json)
   (what you saw, what changed, the measured effects with their p-values from §4, what you
   decided), kept or not, and to §3 in words; run `make results` again. The README, this
   file and Admin → Model quality all show it.
6. Commit the history, this file, the README and the chart together.

The server keeps only its last 50 eval runs; the repo keeps every one.

## 7. Toward 90% judged precision

The goal: **90% of final claims judged supported, without saying less** (recall and claims a
run must not fall beyond noise, so the number can't be bought by deleting claims). From 78.9%
on the 17 cases, that's about 11 points. The plan, each step measured with 3 runs and Welch's
t-test against the one before, and logged in §3 whether it helped or not:

1. **Error analysis first** (v0.1.136): the judge's reasons, precision by section and the
   checker's confusion matrix show where the points are. If most rejected claims are ones the
   checker passed (its false negatives), the checker is the lever; if they're in a few sections
   (recommendations and SWOT opportunities state advice and forecasts, not facts), the writer
   and those sections' rules are. **Done, with the v0.1.147 baseline runs (§4's error analysis):
   both.** Recommendations were <!-- f:sections.recommendation.precision -->4.9%<!-- /f --> supported and <!-- f:sections.recommendation.share_of_unsupported -->51%<!-- /f --> of every
   unsupported claim: advice the measure doesn't fit, so from experiment 17 they're judged but
   not scored, a new measure (<!-- f:baseline.precision_with_recommendations -->78.1%<!-- /f --> → <!-- f:baseline.precision -->88.3%<!-- /f --> on the same runs, not a better report).
   Product claims are the factual gap (<!-- f:sections.product.precision -->66.1%<!-- /f -->, <!-- f:sections.product.share_of_unsupported -->18%<!-- /f --> of unsupported claims), and the
   fact-check catches only <!-- f:checker.recall -->29.1%<!-- /f --> of the claims the judge rejects.
2. **Aim at the largest share**: now product claims, e.g. a writer rule that a product's
   features and sales say no more than its sources, or a stricter checker prompt for them.
3. **Check the judge**: a hand-labelled sample of its verdicts (agreement, Cohen's kappa) so a
   gain is the reports getting better, not the judge getting easier, and a second judge from
   another model family.

Progress is the **To 90%** column in §4 and the dashed line on the chart.

## 8. What I'd test next

- **The stricter fact-check (v0.1.133)**: a second checker, the prose check, own-site labels and
  retries, all unmeasured so far. Three runs against the current baseline, now judging every
  claim and measuring recall, would show what they do to precision, claims a run and cost.
- **More runs.** With 3 runs a change, a 2-point effect is still hard to see; 5 would help.
- **The writer's reasoning effort** (`WRITER_REASONING_EFFORT=medium`): does more thinking
  raise backed as written without the claim count falling?
- **Agents against the fixed pipeline**, replayed on the same cases (experiment 2).
- **A judge from another model family** (Claude), to check the judge isn't sharing the
  writer's blind spots, and an agreement rate between two judges.
- **What the reports leave out.** With single-detail facts, reports state about a third of the
  listed facts (experiment 16), and the judge's reasons are saved: grouping the missed ones (by
  section, rival or kind of fact) would show what the writer drops. Not yet measured.
- **A trained verifier in the pipeline** (`VERIFIER_MODE`, [VERIFIER.md](VERIFIER.md)): `veto`
  aims at the checker's recall, the lever this section's plan names; `cascade` at cost and
  latency. Each mode, 3 runs against `llm` on the paired bootstrap, with the recall and claims
  guard. Built; not yet measured.
