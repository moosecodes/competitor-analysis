# A trained claim verifier

The pipeline checks claims with LLMs: a first checker, then a stronger second one. This is a
small model trained to do the first part of that job: read a claim and the passages it cites,
and say how likely the claim is unsupported. It is trained on the claims the independent judge
has already ruled on ([DATASET.md](DATASET.md)) and evaluated as rigorously as the LLM parts.

**Status: built, not yet trained.** The training code, its tests and the pipeline flag that
uses it are in [`backend/ml/`](../backend/ml) and `app/pipeline/verify.py`. Training needs a
dataset, which needs eval runs that record their claims (none yet); every result below is *not
yet measured*.

## Why a cross-encoder

A cross-encoder reads the claim and the passage together, so every word of the claim can attend
to every word of the evidence: what checking "revenue grew 12% in 2025" against a page of figures
needs. A bi-encoder (embed each separately, compare vectors) is faster but measures topical
similarity, and an unsupported claim is usually *on topic*: the right company and the right
subject, with a wrong figure or one fact too many. DeBERTa-v3 is the standard strong base for
this size of task; `base` (184M parameters) trains in the time budget on an M3's GPU, and `small`
is the fallback if it doesn't.

## What it's compared with

| Model | What it is | Trained? |
|---|---|---|
| Majority class | Always "supported" | No |
| Zero-shot NLI | `cross-encoder/nli-deberta-v3-base`: P(unsupported) = 1 − P(passage entails claim) | No (MNLI/SNLI) |
| LLM fact-check | The pipeline's own verdicts on the same claims, as recorded in the eval runs | No (no model is called) |
| **Fine-tuned verifier** | DeBERTa-v3-base fine-tuned on the dataset's training folds | Yes |

## Method

- **Splits by company** ([DATASET.md](DATASET.md#splits)): about 20% of companies held out as
  test; the rest in 5 folds. Every fold example gets an out-of-fold prediction from a model that
  never saw its company.
- **Long passages.** A cited source is up to 6,000 characters; the model reads 384 tokens. Two
  strategies ([`ml/windows.py`](../backend/ml/windows.py)), both run through cross-validation and
  compared on out-of-fold average precision:
  - *window*: the 3 passage windows (120 words, stride 60) with the most words in common with
    the claim, joined, read once;
  - *max*: every window scored, the most supportive one taken (a claim is backed if any window
    backs it); trained on the best-matching window.
  Which one is kept: not yet measured.
- **Training.** AdamW (learning rate 2e-5, weight decay 0.01), 3 epochs, linear warmup over 10%,
  cross-entropy weighted by inverse class frequency (unsupported is the minority), batch 8,
  seed 20261219, on MPS. The configuration is pinned, model weights by commit, in
  [`ml/configs/verifier.json`](../backend/ml/configs/verifier.json) and saved with every run.
- **Thresholds** are chosen on the out-of-fold predictions only (best F1 of the unsupported
  class); test and gold never move them.
- **Gold.** Each gold claim is scored by a model that never trained on its company: its
  out-of-fold prediction, or the final model's for test companies.

## What's reported

On validation (out-of-fold), test and gold, for every model: precision, recall and F1 of the
unsupported class, AUROC, average precision and the PR curve, calibration (expected calibration
error and a reliability diagram), and latency a claim, each with a **95% bootstrap interval over
companies** (a company's claims are correlated, so resampling claims would understate the
uncertainty). Then error analysis by report section and by the judge's reason, and ten
failures. The run's `report.md` holds the tables; [`ml/verifier.ipynb`](../backend/ml/verifier.ipynb)
draws the curves from the same files.

| On gold | Precision | Recall | F1 | AUROC | ECE |
|---|---|---|---|---|---|
| Majority class | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| Zero-shot NLI | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| LLM fact-check | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |
| Fine-tuned verifier | not yet measured | not yet measured | not yet measured | not yet measured | not yet measured |

Cost and latency a claim against the LLM checker: not yet measured.

## In the pipeline: `VERIFIER_MODE`

The trained model can sit beside the LLM fact-check, behind a flag, so production doesn't change
until an eval says it should:

| `VERIFIER_MODE` | What it does | What it's for |
|---|---|---|
| `llm` (the default) | Nothing: the two LLM checkers only | Production today |
| `cascade` | Claims the verifier is confident are backed skip the first LLM checker; the second checker still checks them | Cost and latency, at no loss of checking strength |
| `veto` | A claim both LLM checkers passed, that the verifier is confident isn't backed, goes to the writer like any flagged claim | Judged precision: the checker's recall is the lever on it |

**Thresholds come from validation only** ([`ml/thresholds.py`](../backend/ml/thresholds.py)),
saved with the model by `ml.train --save-model`:

- *cascade* skips a claim only under the highest threshold at which the skipped claims are no
  more often unsupported than the ones the first LLM checker passes, so the verifier takes over
  only where it's at least as safe as the checker it stands in for;
- *veto* fires only at or above the lowest threshold at which at least 60% of its flags (claims
  the LLM checkers passed) are unsupported, over at least 5 flags; otherwise never.

The verifier reads each claim with its cited sources' text, cut as the checker's is. If it
fails, the LLM checks run as if it weren't there. Each eval run records which verifier ran
(`models.verifier`) and, per claim, its score and what it did (`verifier`, `verifier_action`),
so a mode is compared with `llm` claim by claim. The comparison (3 runs a mode, the paired
bootstrap and the recall and claims guard): not yet measured.

```bash
# backend/.env, with a model saved by make train-verifier … --save-model
VERIFIER_MODE=veto
VERIFIER_PATH=ml/runs/<run>/model
```

In Docker, the default image leaves PyTorch and transformers out (they're large), so a
`VERIFIER_MODE` other than `llm` stops the app at startup, saying so. Build the image with them,
and mount the model read-only where `VERIFIER_PATH` points (the image never contains
`ml/runs` or `ml/data`):

```bash
docker build --build-arg WITH_ML=true -t compete-api:ml backend
# in compose: image compete-api:ml for api and worker, VERIFIER_MODE and VERIFIER_PATH in
# compete.env, and a volume such as /opt/compete/shared/models/verifier:/models/verifier:ro
```

The default `llm` mode needs none of this.

## Running it

```bash
cd backend
uv run python -m evals.dataset export --runs <at> <at> <at>   # the dataset (no model calls)
make train-verifier                                           # from the repo root; GOLD=… adds the gold set
make train-verifier CONFIG=ml/configs/smoke.json              # the code end to end, a tiny random model
uv run --group ml python -m ml.train --data ml/data/claims --save-model   # and keep the model for VERIFIER_PATH
```

The `ml` dependency group (PyTorch, Transformers) is installed only for training and for
`VERIFIER_MODE` other than `llm`; the app's default image and CI don't need it. Runs go to `backend/ml/runs/` and weights stay out of git; publishing them (for
example to the Hugging Face Hub) waits on checking the source text's terms
([DATASET.md](DATASET.md#use-and-licence)).
