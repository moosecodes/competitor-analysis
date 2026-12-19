"""Train and evaluate the claim verifier: `make train-verifier` (docs/VERIFIER.md).

    uv run --group ml python -m ml.train --data ml/data/claims [--config ml/configs/verifier.json]
                                         [--gold evals/gold/<file>.jsonl] [--cases-dir DIR]
                                         [--no-nli] [--out ml/runs/<name>]

What it does, on the dataset's company splits (evals/dataset.py):

1. **Cross-validation.** For each fold, train on the other folds and score the held-out one, so
   every non-test example gets an out-of-fold prediction from a model that never saw its
   company. With `compare_strategies`, both ways of meeting long passages (ml/windows.py) are
   run, and the one with the higher out-of-fold average precision is kept.
2. **Thresholds on validation only.** Each model's threshold is the one with the best F1 of the
   unsupported class on the out-of-fold predictions; test and gold never move it.
3. **The final model** trains on every fold and scores test, and the gold claims of test
   companies; gold claims of fold companies take their out-of-fold prediction, so no gold claim
   is scored by a model that trained on its company.
4. **Baselines** on the same sets: the majority class, a zero-shot NLI cross-encoder, and the
   pipeline's LLM fact-check (its recorded verdicts: no model is called).
5. **The report** (ml/report.py): precision, recall and F1 of the unsupported class, AUROC,
   average precision, calibration (ECE, reliability bins), each with a company-bootstrap
   interval, latency a claim, error analysis by section and the judge's reason, and failures.

Seeds are fixed; the config and every prediction are saved with the run (ml/runs/, not
committed). The light parts here take any Trainer and Scorer, which is how the tests run them
without weights; ml/crossencoder.py is the real one.
"""

import argparse
import json
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from ml import metrics, thresholds
from ml.config import CONFIGS, Config, load
from ml.windows import Pair, combine, inference_pairs, training_pair

RUNS = Path(__file__).parent / "runs"
POSITIVE = "unsupported"


class Scorer(Protocol):
    def unsupported(self, pairs: Sequence[Pair]) -> list[float]:
        """P(unsupported) for each input."""
        ...


class Trainer(Protocol):
    def fit(self, pairs: Sequence[Pair], labels: Sequence[bool]) -> Scorer: ...


@dataclass
class Scored:
    """A model's P(unsupported) by example id, and the seconds it took a claim."""

    p: dict[str, float]
    seconds_a_claim: float | None = None


def is_positive(example: dict[str, Any]) -> bool:
    return bool(example["label"] == POSITIVE)


def score(scorer: Scorer, examples: Sequence[dict[str, Any]], cfg: Config, strategy: str) -> Scored:
    """Every example's P(unsupported), combining its inputs as the strategy says."""
    if not examples:
        return Scored({})
    started = time.perf_counter()
    pairs_of = [inference_pairs(e, strategy, cfg.window_words, cfg.stride_words, cfg.top_windows) for e in examples]
    flat = [p for pairs in pairs_of for p in pairs]
    flat_scores = scorer.unsupported(flat)
    out, i = {}, 0
    for e, pairs in zip(examples, pairs_of, strict=True):
        out[e["id"]] = combine(strategy, flat_scores[i : i + len(pairs)])
        i += len(pairs)
    return Scored(out, (time.perf_counter() - started) / len(examples))


def fit(trainer: Trainer, examples: Sequence[dict[str, Any]], cfg: Config, strategy: str) -> Scorer:
    pairs = [training_pair(e, strategy, cfg.window_words, cfg.stride_words, cfg.top_windows) for e in examples]
    return trainer.fit(pairs, [is_positive(e) for e in examples])


def folds_of(examples: Sequence[dict[str, Any]]) -> list[str]:
    return sorted({e["split"] for e in examples if e["split"] != "test"})


def cross_validate(trainer: Trainer, examples: Sequence[dict[str, Any]], cfg: Config, strategy: str) -> Scored:
    """Out-of-fold P(unsupported) for every non-test example."""
    out: dict[str, float] = {}
    seconds: list[float] = []
    for fold in folds_of(examples):
        train = [e for e in examples if e["split"] not in ("test", fold)]
        held = [e for e in examples if e["split"] == fold]
        scored = score(fit(trainer, train, cfg, strategy), held, cfg, strategy)
        out.update(scored.p)
        if scored.seconds_a_claim is not None:
            seconds.append(scored.seconds_a_claim)
    return Scored(out, sum(seconds) / len(seconds) if seconds else None)


def checker_scores(examples: Sequence[dict[str, Any]]) -> Scored:
    """The LLM fact-check's final verdict as a score: 1 rejected, 0 passed (recorded, not called).
    A claim it left unchecked counts as passed, as the pipeline keeps it."""
    return Scored({e["id"]: 1.0 if e.get("checker_final") is False else 0.0 for e in examples})


def majority_scores(examples: Sequence[dict[str, Any]], train: Sequence[dict[str, Any]]) -> Scored:
    """The training set's share of unsupported claims, for every example (always "supported")."""
    rate = sum(is_positive(e) for e in train) / len(train) if train else 0.0
    return Scored({e["id"]: rate for e in examples})


def evaluate(
    examples: Sequence[dict[str, Any]], scored: Scored, threshold: float, cfg: Config
) -> dict[str, Any] | None:
    have = [e for e in examples if e["id"] in scored.p]
    if not have:
        return None
    return {
        **metrics.summary(
            [is_positive(e) for e in have],
            [scored.p[e["id"]] for e in have],
            [e["case"] for e in have],
            threshold,
            cfg.bootstrap,
            cfg.reliability_bins,
            cfg.seed,
        ),
        "seconds_a_claim": scored.seconds_a_claim,
    }


def run(
    examples: list[dict[str, Any]],
    cfg: Config,
    trainer: Trainer,
    nli: Scorer | None = None,
    gold: list[dict[str, Any]] | None = None,
    log: Callable[[str], None] = print,
) -> dict[str, Any]:
    """Every model on validation (out-of-fold), test and gold: thresholds, metrics, predictions."""
    fold_examples = [e for e in examples if e["split"] != "test"]
    test = [e for e in examples if e["split"] == "test"]
    gold = gold or []
    strategies = ["window", "max"] if cfg.compare_strategies else [cfg.strategy]

    oof: dict[str, Scored] = {}
    for strategy in strategies:
        log(f"Cross-validating the verifier ({strategy}) on {len(folds_of(examples))} folds…")
        oof[strategy] = cross_validate(trainer, examples, cfg, strategy)
    labels_oof = [is_positive(e) for e in fold_examples]
    ap = {
        s: metrics.average_precision(labels_oof, [oof[s].p[e["id"]] for e in fold_examples]) or 0.0 for s in strategies
    }
    chosen = max(strategies, key=lambda s: (ap[s], s == cfg.strategy))
    log(f"Kept {chosen!r} (out-of-fold average precision: {', '.join(f'{s} {ap[s]:.3f}' for s in strategies)}).")

    log("Training the final verifier on every fold…")
    final = fit(trainer, fold_examples, cfg, chosen)
    fold_ids = {e["id"] for e in fold_examples}
    unseen = test + [g for g in gold if g["id"] not in fold_ids]  # gold from test companies, or new claims
    final_scores = score(final, unseen, cfg, chosen)
    verifier = Scored({**oof[chosen].p, **final_scores.p}, final_scores.seconds_a_claim)

    models: dict[str, Scored] = {"verifier": verifier, "llm_checker": checker_scores([*examples, *gold])}
    models["majority"] = majority_scores([*examples, *gold], fold_examples)
    for strategy in strategies:
        if strategy != chosen:
            models[f"verifier_{strategy}"] = Scored(oof[strategy].p, oof[strategy].seconds_a_claim)
    if nli is not None:
        log("Scoring the zero-shot NLI baseline…")
        models["nli_zero_shot"] = score(nli, [*examples, *gold], cfg, chosen)  # untrained: scores everything

    # thresholds on the out-of-fold set only
    thresholds = {}
    for name, s in models.items():
        if name in ("llm_checker", "majority"):
            thresholds[name] = 0.5
        else:
            have = [e for e in fold_examples if e["id"] in s.p]
            thresholds[name] = metrics.best_f1_threshold([is_positive(e) for e in have], [s.p[e["id"]] for e in have])

    points = operating_points(fold_examples, verifier, cfg)
    log(
        f"Operating points (out-of-fold): cascade skips under {points['skip_below']:.3f} "
        f"({_share(points['skipped_share'])} of claims), veto at {points['veto_above']:.3f}."
    )

    sets = {"validation": fold_examples, "test": test, "gold": gold}
    results = {
        name: {
            "threshold": thresholds[name],
            "sets": {
                set_name: evaluate(rows, s, thresholds[name], cfg)
                for set_name, rows in sets.items()
                if not (name.startswith("verifier_") and set_name != "validation")
            },
        }
        for name, s in models.items()
    }
    predictions = [
        {
            "id": e["id"],
            "set": set_name,
            "case": e["case"],
            "section": e["section"],
            "label": e["label"],
            "reason": e.get("reason"),
            "claim": e["claim"],
            **{name: s.p.get(e["id"]) for name, s in models.items()},
        }
        for set_name, rows in sets.items()
        for e in rows
    ]
    return {
        "final": final,
        "operating_points": points,
        "strategy": chosen,
        "strategies": {s: {"average_precision_oof": ap[s]} for s in strategies},
        "models": results,
        "predictions": predictions,
        "counts": {k: len(v) for k, v in sets.items()},
    }


def _share(v: float | None) -> str:
    return "none" if v is None else f"{v * 100:.0f}%"


def operating_points(fold_examples: Sequence[dict[str, Any]], verifier: Scored, cfg: Config) -> dict[str, Any]:
    """The pipeline's thresholds (ml/thresholds.py), from out-of-fold predictions only. The
    cascade's bar is the first LLM checker's own miss rate: the share unsupported among the
    claims it passed, on the same examples."""
    have = [e for e in fold_examples if e["id"] in verifier.p]
    passed_first = [e for e in have if e.get("checker_first") is True]
    max_miss = sum(is_positive(e) for e in passed_first) / len(passed_first) if passed_first else 0.0
    skip_below = thresholds.cascade_threshold(
        [is_positive(e) for e in have], [verifier.p[e["id"]] for e in have], max_miss
    )
    passed = [e for e in have if e.get("checker_final") is True]
    veto_above = thresholds.veto_threshold(
        [is_positive(e) for e in passed],
        [verifier.p[e["id"]] for e in passed],
        cfg.veto_min_precision,
        cfg.veto_min_flags,
    )
    return {
        "skip_below": skip_below,
        "cascade_max_miss": max_miss,
        "skipped_share": thresholds.skipped_share([verifier.p[e["id"]] for e in have], skip_below),
        "veto_above": veto_above,
        "veto_flags_oof": sum(1 for e in passed if verifier.p[e["id"]] >= veto_above),
    }


def gold_examples(path: Path, cases_dir: Path | None = None) -> list[dict[str, Any]]:
    """The hand-labelled gold set as examples: a person's label (ambiguous left out; partly counts
    as unsupported), the passages rebuilt from the case as the judge saw them."""
    from evals.cases import load as load_cases
    from evals.dataset import example_id
    from evals.labels import read as read_labels
    from evals.rejudge import pages_of
    from evals.run import JUDGE_CHARS

    cases = {c.name: c for c in (load_cases(cases_dir) if cases_dir else load_cases())}
    out = []
    for r in read_labels(path):
        human = (r.get("human_label") or "").strip()
        if human not in ("supported", "partly", "unsupported") or r["case"] not in cases:
            continue
        urls = json.loads(r["urls"]) if r.get("urls") else []
        pages = pages_of(cases[r["case"]])
        out.append(
            {
                "id": example_id(r["case"], r["claim"], urls),
                "case": r["case"],
                "split": "gold",
                "section": r["section"],
                "claim": r["claim"],
                "passages": [{"url": u, "text": pages.get(u, "")[:JUDGE_CHARS]} for u in urls],
                "label": "supported" if human == "supported" else POSITIVE,
                "reason": r.get("judge_reason") or None,
                "checker_final": {"supported": True, "unsupported": False}.get(r.get("final_checker") or ""),
            }
        )
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--data", type=Path, required=True, help="a dataset folder (evals/dataset.py export)")
    parser.add_argument("--config", type=Path, default=CONFIGS / "verifier.json")
    parser.add_argument("--gold", type=Path, help="a labelled or frozen gold set (evals/labels.py)")
    parser.add_argument("--cases-dir", type=Path)
    parser.add_argument("--no-nli", action="store_true", help="skip the zero-shot NLI baseline")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--save-model", action="store_true", help="save the final model for VERIFIER_PATH")
    args = parser.parse_args()

    from evals.dataset import read
    from ml.crossencoder import CrossEncoderTrainer, NLIScorer
    from ml.report import write_report

    cfg = load(args.config)
    examples = read(args.data / "examples.jsonl.gz")
    gold = gold_examples(args.gold, args.cases_dir) if args.gold else None
    out = args.out or RUNS / datetime.now(UTC).strftime("%Y-%m-%dT%H-%M-%SZ")
    out.mkdir(parents=True, exist_ok=True)
    (out / "config.json").write_text(cfg.to_json())
    nli = None if args.no_nli else NLIScorer(cfg)
    results = run(examples, cfg, CrossEncoderTrainer(cfg), nli, gold)
    final = results.pop("final")
    if args.save_model:
        from ml.serve import save

        print(f"Saved the model for VERIFIER_PATH: {save(final, out / 'model', cfg, results)}")
    (out / "predictions.jsonl").write_text(
        "".join(json.dumps(p, ensure_ascii=False) + "\n" for p in results.pop("predictions"))
    )
    (out / "metrics.json").write_text(json.dumps(results, indent=2) + "\n")
    write_report(out)
    print(f"Wrote {out}/report.md")


if __name__ == "__main__":
    main()
