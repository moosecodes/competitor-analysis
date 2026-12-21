# Dataset card: claim verification

The examples a claim verifier is trained and tested on: a claim Compete's writer made, the
passages it cites, and whether those passages back it. Built by
[`backend/evals/dataset.py`](../backend/evals/dataset.py) from eval runs' recorded claims;
the [case study](CASE_STUDY.md) and [RESULTS.md](RESULTS.md) explain where those come from.

**Status: not yet built.** No eval run has recorded its claims yet (recording started with
release v0.1.139; the accepted baseline's runs predate it), so every figure below is *not yet
measured*. The next full eval runs at the current release will provide the first examples.

## What an example is

| Field | What it holds |
|---|---|
| `claim` | One cited claim as the writer wrote it (a key finding, strength, weakness, SWOT entry, risk, recommendation or product), or a corrected claim's new text |
| `passages` | Each cited source's URL and text, cut to 6,000 characters: exactly what the judge saw |
| `section` | Where the claim sits in the report (e.g. Key finding, SWOT, Risk) |
| `label` | The judge's ruling: `unsupported` (the positive class) or `supported` |
| `reason`, `note` | Why the judge rejected it: `partly`, `overstated`, `not_in_passages`, `different_figure`, `not_a_fact`, and its words |
| `checker_first`, `checker_second`, `checker_final` | The pipeline's own LLM fact-check on the same text: the baseline a trained verifier has to beat |
| `sources` | What each cited source is: the company's own site, a third-party page, or a structured lookup (and which) |
| `case`, `split`, `votes`, `runs` | The company, its split, how many rulings the label rests on, and which runs |

## How it's built

- **Source:** eval runs on the replayable benchmark (17 real reports' evidence). Each run
  records every claim as first written and every correction, with both checkers' verdicts and the
  judge's ruling ([`evals/history/claims/`](../backend/evals/history)). Production reports are
  not used: their research belongs to the people who asked for it.
- **One judge per dataset.** The runs must share a judge; the exporter refuses a mix, since two
  judges label differently (experiment 5).
- **The same claim in several runs** is one example, labelled by the majority of its rulings; a
  tie is left out and counted.
- **Left out and counted:** claims the judge didn't rule on, and claims citing a page the case
  lacks (the judge saw no text, so "unsupported" would describe the case, not the claim).

## Splits

By company, never by claim, so a model is never tested on a company it trained on. About 20% of
the companies are held out as **test**, chosen so test's size and share of unsupported claims
match the whole set's. The rest are dealt into **5 folds** for grouped cross-validation (each
fold in turn is the validation set; thresholds are tuned on these out-of-fold predictions only).
The **hand-labelled gold set** ([`evals/labels.py`](../backend/evals/labels.py)) is the final
test.

With 17 companies, a held-out test set has 3 or 4 of them, so test figures carry wide intervals
and depend on which companies were drawn: every figure reported on it comes with a bootstrap
interval over companies.

| | Companies | Examples | Unsupported | Share |
|---|---|---|---|---|
| Test | not yet measured | not yet measured | not yet measured | not yet measured |
| Folds 0–4 | not yet measured | not yet measured | not yet measured | not yet measured |
| All | not yet measured | not yet measured | not yet measured | not yet measured |

`python -m evals.dataset export --runs …` prints this table and writes it to `stats.json`.

## Known limits of the labels

- **The reference is an LLM.** The label is the judge's ruling (`gpt-6.3-astra` for runs before v0.1.143,
  `gpt-6.2-sol` after; one dataset never mixes them), not a person's. Where the judge is wrong, the label is wrong, and a verifier trained to
  imitate it inherits its mistakes. Two checks measure this: the judge's own noise (the same
  claims re-judged, `evals/rejudge.py noise`) and agreement with people on the gold set (Cohen's
  kappa). Judge–human agreement: not yet measured.
- **The judge and the checker don't see the same frame.** The checker knows a source's title,
  domain, whether it is a compared company's own site, and the claim's section; the judge sees
  only the claim and the passages, and has no rule about a company's self-description stated as
  fact (RESULTS.md, measurement protocol). Disagreements on those claims are partly by design.
- **One writer.** Every claim was written by the same model and prompts, so the claims share its
  habits (bundling several facts behind one citation was the commonest, experiment 6). A
  verifier may do worse on another writer's claims.
- **Few companies.** 17 public companies across AI, chips, consumer electronics, banking,
  industrials and sports. Claims within a company are correlated (same evidence, same writer
  habits), which is why splits and intervals are by company.
- **Imbalance.** Most claims are backed (the fact-check removes or corrects the rest), so
  `unsupported` is the minority class; its share is reported per split.

## Use and licence

The passages are text from public web pages, and from public data sources (SEC EDGAR, the
Internet Archive, job boards, the App Store, OpenAlex, GitHub, Wikidata) as the pipeline fetched
them while researching real reports. Their copyright stays with their publishers; the repo's MIT
licence covers the code, not that text. The examples are for training and evaluating a verifier
inside this project. They're built locally (`backend/ml/data/`, not committed), and neither the
examples nor a model trained on them is published without checking each source's terms first.
