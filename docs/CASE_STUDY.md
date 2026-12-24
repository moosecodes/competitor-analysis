# Case study: measuring an LLM pipeline before improving it

Compete writes competitor analyses with a team of LLM agents and fact-checks every claim. This
is the engineering story behind it: the problem, the decisions that shaped the system, how its
quality is measured, and the two experiments that taught me the most. Every figure below comes
from the run history in the repo ([`backend/evals/history/`](../backend/evals/history)) and is
written into this page by `make results`, so none is typed by hand.

## The problem

A competitor analysis is only useful if its claims are true. An LLM asked to research a company
will produce fluent, confident text whether or not its sources support it, and a reader can't
tell the difference. So the requirement was never "write a good report"; it was **every claim
cited, and every cited claim backed by the passage it cites**, with the rate measured rather
than assumed.

It started as a course notebook ([`notebooks/origin/`](../notebooks/origin/)): a straight-line
LangGraph pipeline that searched, stored answers in one shared vector collection, and drafted.
It had no check that the research was enough, one company's evidence could be retrieved for
another's report, and citations were taken on trust.

## Design decisions

- **Researcher agents with a budget in code.** Each company gets its own tool-using agent, all
  running in parallel, which searches, reads, decides what's missing and searches again. Web
  search turned out to cost about 20 times all the LLM calls together, so the budget is on
  *searches* (6 for the target, 4 a rival), enforced in code rather than asked for in a prompt.
  A report costs about <!-- f:exp1.cost_a_report -->$0.43<!-- /f --> and takes about
  <!-- f:production.seconds -->96<!-- /f --> seconds ([DESIGN.md §1, §6](DESIGN.md#1-researcher-agents-with-a-budget)).
- **Retrieval scoped to one run.** Each report builds its own in-memory vector store and throws
  it away, so evidence can't leak between reports, and the writer retrieves one query per report
  section, interleaved, so a topic the web writes about most can't crowd out the rest.
- **Citations checked in code.** The model cites passage IDs in structured output; code drops
  unknown IDs, renumbers the rest and removes a claim left with none. "Every claim cited" is a
  guarantee of the code, not of the model.
- **A fact-check that can only remove or repair.** Every cited claim is checked against only the
  passages it cites. A second checker, on a stronger model, rechecks
  everything the first passed, and its "no" stands. A claim neither backs gets one rewrite, then
  is removed. Then the uncited headline and summary are checked against the claims that survive.
- **A model per role.** Writer, checkers and judge can each run on their own model, because a
  model that grades itself shares its own blind spots. That decision mattered more than expected
  (experiment 5, below).

## The eval system

The question was how to tell, after a change, whether reports got better.

- **A replayable benchmark.** <!-- f:eval_cases -->17<!-- /f --> real reports' evidence (every page
  found and every structured lookup) is saved and replayed through the live pipeline. The
  research is the same on every run, so a difference comes from the change or from sampling, not
  from the web changing.
- **An independent judge.** A model no checker uses (<!-- f:judge -->gpt-6.2-sol<!-- /f --> for the current results; from v0.1.145
  `gpt-6.2-sol`, with Astra moved to the second check) reads
  every final claim against its cited passages: that's **precision**. It also picks the most
  important facts from 8 of a case's pages and checks how many the report states: **recall**,
  the guard that stops precision being bought by saying less.
- **The checker graded as a classifier.** Every claim as first written has the checker's verdict
  and the judge's, so the checker gets a confusion matrix. Its recall (how much of what the judge
  rejects it catches) is the lever on the report's precision.
- **Noise before effects.** A run varies by a few points, so every change gets 3 runs and a test
  (Welch's t-test, and a paired bootstrap over cases once claims are recorded). A new judge or
  case set starts a new series instead of being read as an effect.
- **Everything kept.** Every run, every experiment (<!-- f:experiments -->17<!-- /f --> so far,
  including the ones that didn't help) and every claim with every verdict is in the repo; the
  README and [RESULTS.md](RESULTS.md) tables are generated from it.

One early lesson came from the benchmark itself: the first eval set had 3 cases and gave 95.5%
precision. On 12 cases the same pipeline scored <!-- f:exp3.precision -->95.5% → 82.8%<!-- /f -->. The first
number was flattering because the sample was small.

## Experiment 4: the fact-checker's blind spot

**What I saw.** Logging every claim the checker rejected showed correct claims being removed.
Reading them against their sources, the facts were there, near the end of the page.

**Why.** The checker was shown only the first 2,000 characters of each source, and 36% of
sources were longer. A fact from later in a page looked unsupported, so the claim was rewritten
or deleted.

**The change.** The checker reads the passages the writer used first, up to 6,000 characters,
and gives a reason for each rejection (partly backed, overstated, not in the passages, a
different figure).

**The result.** Claims backed as written rose from <!-- f:exp4.backed_as_written -->84.8% → 93.2%<!-- /f -->
(<!-- f:exp4.backed_as_written.p -->p<0.001<!-- /f -->); removed claims fell from
<!-- f:exp4.removed_a_run -->33 → 5.7<!-- /f --> a run (<!-- f:exp4.removed_a_run.p -->p=0.004<!-- /f -->), and
corrections from <!-- f:exp4.corrected_a_run -->57.3 → 34.7<!-- /f -->
(<!-- f:exp4.corrected_a_run.p -->p=0.006<!-- /f -->). The biggest gain in the project came from
fixing what a component could see, not from a bigger model. The rejection reasons it added
became the error analysis behind experiment 6, which cut claims a run from
<!-- f:exp6.claims_a_run -->601 → 489<!-- /f --> (<!-- f:exp6.claims_a_run.p -->p<0.001<!-- /f -->) with judged
precision unchanged beyond noise (<!-- f:exp6.precision.p -->p=0.21, noise<!-- /f -->).

## Experiment 5: the judge moved, the reports didn't

**What I saw.** The writer, the checker and the judge all ran on the same model, so the judge was
partly grading its own work.

**The change.** A model per role, with the judge on a different, stronger model.

**The result.** In the evals, precision barely moved: <!-- f:exp5.precision_evals -->82.8% → 82.4%<!-- /f -->
(<!-- f:exp5.precision_evals.p -->p=0.90, noise<!-- /f -->). On the live site, judged precision fell from
<!-- f:exp5.judged_precision_production -->88.0% → 75.0%<!-- /f --> the day it shipped, with no change to the
pipeline. Nothing about the reports had changed; the instrument had. A stricter judge reads as a
regression unless you know the judge changed.

**What it changed.** Every figure now records the judge that measured it, results are grouped
into series by judge and case set, and a change of judge starts a new baseline rather than being
compared across. The same rule later applied when the second checker moved onto the judge's
model and the judge moved again.

## Where it stands, and what's next

Today: <!-- f:baseline.precision -->88.3%<!-- /f --> of final factual claims judged supported, and
<!-- f:baseline.recall -->17.5%<!-- /f --> recall, on <!-- f:eval_cases -->17<!-- /f --> cases;
<!-- f:baseline.to_target -->1.7 points<!-- /f --> short of the 90% target. Until experiment 17 the measure counted
recommendations too, and judged precision stayed between <!-- f:precision.lowest -->78.1%<!-- /f --> and
<!-- f:precision.highest -->82.8%<!-- /f --> through every change. Splitting it by section showed why: half of every
unsupported claim was a recommendation (<!-- f:sections.recommendation.precision -->4.9%<!-- /f --> supported), advice
that no source states. Recommendations are now judged but not scored, a new measure rather than a
better report. The factual gap left is product claims, at <!-- f:sections.product.precision -->66.1%<!-- /f -->.

What comes next, in order:

1. **Check the judge against people.** A gold set of 200 claims labelled blind to every model's
   verdict, with Cohen's kappa (and its bootstrap interval) between the judge and the labels, so
   a gain means better reports, not an easier judge. The tooling is built; agreement: not yet
   measured.
2. **Find where precision is lost.** Every claim is now recorded with the judge's reason and its
   section; ranking the losses picks the targets.
3. **A trained claim verifier.** A DeBERTa-v3 cross-encoder fine-tuned on the claims the judge
   has ruled on, split by company so it's never tested on a company it trained on, and compared
   with a zero-shot NLI model and the LLM checker, with intervals from resampling companies
   ([VERIFIER.md](VERIFIER.md), [DATASET.md](DATASET.md)). A flag puts it in the pipeline, to
   skip checks it's sure of (`cascade`) or catch what the LLM checkers pass (`veto`). Built and
   tested; results: not yet measured.

The full record of every run and experiment is in [RESULTS.md](RESULTS.md).
