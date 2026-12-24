"""The verifier's light parts (ml/): windows, metrics, the cross-validation loop and the report,
run with a fake model, so CI needs no weights, no torch and no API keys."""

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from ml import metrics as m
from ml.config import Config, load
from ml.report import render, write_report
from ml.train import Scored, checker_scores, cross_validate, majority_scores, run
from ml.windows import Pair, combine, inference_pairs, training_pair, window_pair, windows

CFG = Config(window_words=8, stride_words=4, top_windows=2, bootstrap=200, compare_strategies=True, epochs=1)


# ---------------------------------------------------------------- windows


def test_windows_overlap_and_reach_the_end() -> None:
    text = " ".join(f"w{i}" for i in range(20))
    ws = windows(text, size=8, stride=5)
    assert ws[0].split()[0] == "w0" and ws[-1].split()[-1] == "w19"
    assert all(len(w.split()) == 8 for w in ws)
    assert windows("a b c", 8, 4) == ["a b c"] and windows("", 8, 4) == []


def example(
    eid: str, claim: str, text: str, label: str = "supported", case: str = "c0", split: str = "fold0"
) -> dict[str, Any]:
    return {
        "id": eid,
        "case": case,
        "split": split,
        "section": "Key finding",
        "claim": claim,
        "passages": [{"url": "u", "text": text}],
        "label": label,
        "reason": None if label == "supported" else "partly",
        "checker_final": label == "supported",
    }


def test_the_best_matching_windows_are_chosen_in_reading_order() -> None:
    filler = " ".join(f"x{i}" for i in range(40))
    e = example("e1", "Acme revenue grew 10%", f"Acme revenue grew 10% last year. {filler} Acme revenue")
    pair = window_pair(e, size=8, stride=4, top=2)
    assert pair.text.startswith("Acme revenue grew 10%")
    assert training_pair(e, "max", 8, 4, 2).text.startswith("Acme revenue grew 10%")
    assert len(inference_pairs(e, "max", 8, 4, 2)) > 2  # every window under "max"
    assert len(inference_pairs(e, "window", 8, 4, 2)) == 1
    assert combine("max", [0.9, 0.2, 0.7]) == 0.2  # backed if any window backs it
    assert combine("window", [0.4]) == 0.4


# ---------------------------------------------------------------- metrics


def test_threshold_metrics_and_curves() -> None:
    y = [True, True, False, False, False]
    p = [0.9, 0.4, 0.6, 0.2, 0.1]
    at = m.at_threshold(y, p, 0.5)
    assert (at["tp"], at["fp"], at["fn"], at["tn"]) == (1, 1, 1, 2)
    assert at["precision"] == 0.5 and at["recall"] == 0.5 and at["f1"] == 0.5
    assert m.auroc(y, p) == pytest.approx(5 / 6)  # 5 of the 6 (pos, neg) pairs ordered right
    assert m.auroc(y, [0.5] * 5) == 0.5  # ties count half
    assert m.average_precision(y, p) == pytest.approx(0.5 * 1.0 + 0.5 * (2 / 3))
    assert m.best_f1_threshold(y, p) == 0.4  # catches both, one false alarm: F1 0.8


def test_calibration() -> None:
    y = [True] * 3 + [False] * 7
    assert m.ece(y, [0.3] * 10) == pytest.approx(0.0)  # says 30%, 30% are
    assert m.ece(y, [0.9] * 10) == pytest.approx(0.6)
    bins = m.reliability(y, [0.05] * 5 + [0.95] * 5, bins=10)
    assert bins[0]["n"] == 5 and bins[-1]["n"] == 5 and bins[-1]["high"] == 1.0


def test_bootstrap_resamples_companies() -> None:
    y = [True, False] * 20
    p = [0.9, 0.1] * 20
    groups = [f"c{i // 4}" for i in range(40)]
    assert m.bootstrap(y, p, groups, m.auroc, resamples=200) == (1.0, 1.0)
    noisy = [0.9 if i % 7 else 0.05 for i in range(40)]
    lo, hi = m.bootstrap(y, noisy, groups, m.auroc, resamples=200) or (0.0, 0.0)
    assert lo < (m.auroc(y, noisy) or 0) < hi
    assert m.bootstrap(y, p, ["one"] * 40, m.auroc) is None  # one company: no interval


# ---------------------------------------------------------------- the loop, with a fake model


class KeywordScorer:
    """Unsupported unless the passage text contains the claim's last word: a stand-in model."""

    def unsupported(self, pairs: Sequence[Pair]) -> list[float]:
        return [0.1 if p.claim.split()[-1] in p.text else 0.8 for p in pairs]


class FakeTrainer:
    def __init__(self) -> None:
        self.fits: list[int] = []

    def fit(self, pairs: Sequence[Pair], labels: Sequence[bool]) -> KeywordScorer:
        self.fits.append(len(pairs))
        return KeywordScorer()


def dataset() -> list[dict[str, Any]]:
    rows = []
    for c in range(6):
        split = "test" if c == 5 else f"fold{c % 3}"
        for i in range(10):
            backed = i % 3 != 0
            text = f"Company {c} sells item{i} widely." if backed else f"Company {c} sells other things."
            rows.append(
                example(
                    f"c{c}e{i}",
                    f"Company {c} sells item{i}",
                    text,
                    "supported" if backed else "unsupported",
                    f"c{c}",
                    split,
                )
            )
    return rows


def test_cross_validation_never_scores_a_company_it_trained_on() -> None:
    trainer = FakeTrainer()
    scored = cross_validate(trainer, dataset(), CFG, "window")
    assert len(scored.p) == 50  # every non-test example, once
    # folds 0 and 1 hold two companies each, fold 2 one: each trains on the companies outside it
    assert trainer.fits == [30, 30, 40]


def test_run_reports_every_model_on_every_set(tmp_path: Path) -> None:
    examples = dataset()
    gold = [{**examples[0], "split": "gold", "label": "unsupported"}, {**examples[55], "split": "gold"}]
    result = run(examples, CFG, FakeTrainer(), nli=KeywordScorer(), gold=gold, log=lambda _: None)
    assert result["strategy"] in ("window", "max")
    models = result["models"]
    assert set(models) >= {"verifier", "llm_checker", "majority", "nli_zero_shot"}
    v = models["verifier"]["sets"]
    assert v["validation"]["recall"] == 1.0 and v["test"]["n"] == 10 and v["gold"]["n"] == 2
    assert models["majority"]["sets"]["validation"]["recall"] == 0.0  # always "supported"
    assert set(v["validation"]["intervals"]) == {"precision", "recall", "f1", "auroc", "average_precision", "ece"}
    preds = result.pop("predictions")
    assert hasattr(result.pop("final"), "unsupported")  # the final model, for --save-model
    points = result["operating_points"]
    assert 0.0 <= points["skip_below"] <= 1.01 and 0.0 <= points["veto_above"] <= 1.01
    assert {p["set"] for p in preds} == {"validation", "test", "gold"}

    (tmp_path / "metrics.json").write_text(json.dumps(result))
    (tmp_path / "predictions.jsonl").write_text("".join(json.dumps(p) + "\n" for p in preds))
    report = write_report(tmp_path).read_text()
    for heading in ("## Validation", "## Test", "## Gold", "## Error analysis", "## Ten failures"):
        assert heading in report
    assert "| Fine-tuned cross-encoder |" in report and "| Majority class |" in report


def test_baselines_need_no_model() -> None:
    examples = dataset()[:6]
    assert checker_scores(examples).p["c0e0"] == 1.0  # the checker rejected it
    assert checker_scores(examples).p["c0e1"] == 0.0
    assert list(majority_scores(examples, examples).p.values()) == [pytest.approx(2 / 6)] * 6


def test_the_pinned_config_loads_and_rejects_typos(tmp_path: Path) -> None:
    cfg = load(Path(__file__).parent.parent / "ml" / "configs" / "verifier.json")
    assert cfg.seed == 20261219 and cfg.model_revision != "main"  # pinned to a commit
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({"epoch": 3}))
    with pytest.raises(ValueError, match="Unknown settings"):
        load(bad)


def test_render_handles_a_run_without_gold() -> None:
    result: dict[str, Any] = {
        "strategy": "window",
        "strategies": {"window": {"average_precision_oof": 0.5}},
        "counts": {"validation": 0, "test": 0, "gold": 0},
        "models": {"verifier": {"threshold": 0.5, "sets": {}}},
    }
    assert "## Gold" not in render(result, [])
    assert isinstance(Scored({}).p, dict)


def test_serving_cuts_two_sources_into_the_windows_training_did(monkeypatch: pytest.MonkeyPatch) -> None:
    """Two short sources: training windows each passage on its own (evals/dataset.py keeps one
    a cited URL); serving gets them apart too, so the model reads the same inputs."""
    import ml.serve as serve
    from ml.windows import all_windows

    cfg = Config()
    first, second = "NVIDIA holds 80% of the GPU market.", "AMD launched a rival accelerator in 2026."
    trained = {"id": "x", "claim": "NVIDIA leads", "passages": [{"text": first}, {"text": second}]}
    seen: list[dict[str, Any]] = []

    def fake_score(_scorer: Any, examples: list[dict[str, Any]], _cfg: Any, _strategy: str) -> Any:
        seen.extend(examples)
        return Scored(p={e["id"]: 0.5 for e in examples})

    monkeypatch.setattr(serve, "score", fake_score)
    verifier = serve.TrainedVerifier(
        scorer=None,  # type: ignore[arg-type]
        cfg=cfg,
        strategy="window",
        skip_below=0.2,
        veto_above=0.8,
    )
    verifier.unsupported([("NVIDIA leads", [first, second])])
    size, stride = cfg.window_words, cfg.stride_words
    assert all_windows(seen[0], size, stride) == all_windows(trained, size, stride)
    assert len(all_windows(seen[0], size, stride)) == 2  # not one merged window
