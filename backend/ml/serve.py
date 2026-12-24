"""The trained verifier in the pipeline (VERIFIER_MODE, app/pipeline/services.py ClaimVerifier):
the final model saved by `ml.train --save-model`, with the configuration it was trained on and
the operating points chosen for it on validation, loaded from VERIFIER_PATH.

  <VERIFIER_PATH>/verifier.json   strategy, windows, thresholds, where they came from
  <VERIFIER_PATH>/config.json …   the model and tokenizer (Transformers' save_pretrained)
"""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ml.config import Config
from ml.train import Scorer, score

MANIFEST = "verifier.json"


def save(scorer: Any, directory: Path, cfg: Config, results: dict[str, Any]) -> Path:
    """The final model and what the pipeline needs to run it as it was evaluated."""
    directory.mkdir(parents=True, exist_ok=True)
    scorer.model.save_pretrained(directory)
    scorer.tokenizer.save_pretrained(directory)
    points = results["operating_points"]
    manifest = {
        "config": asdict(cfg),
        "strategy": results["strategy"],
        "skip_below": points["skip_below"],
        "veto_above": points["veto_above"],
        "operating_points": points,
        "validation": {
            k: (results["models"]["verifier"]["sets"].get("validation") or {}).get(k)
            for k in ("precision", "recall", "f1", "auroc", "average_precision", "ece")
        },
    }
    (directory / MANIFEST).write_text(json.dumps(manifest, indent=2) + "\n")
    return directory


@dataclass
class TrainedVerifier:
    """ClaimVerifier: P(unsupported) for (claim, cited text) pairs, the way it was evaluated."""

    scorer: Scorer
    cfg: Config
    strategy: str
    skip_below: float
    veto_above: float
    name: str = "trained verifier"
    meta: dict[str, Any] = field(default_factory=dict)

    def unsupported(self, claims: list[tuple[str, list[str]]]) -> list[float]:
        """One example a claim, one passage a cited source (a plain string: one passage), so the
        windows are cut within each source exactly as training cut them (ml/windows.py)."""
        examples = [
            {
                "id": str(i),
                "claim": claim,
                "passages": [{"text": t} for t in ([texts] if isinstance(texts, str) else texts)],
            }
            for i, (claim, texts) in enumerate(claims)
        ]
        scored = score(self.scorer, examples, self.cfg, self.strategy)
        return [scored.p[str(i)] for i in range(len(claims))]

    @classmethod
    def load(cls, path: str | Path, mode: str = "cascade") -> "TrainedVerifier":
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        from ml.crossencoder import CrossEncoderScorer, device_of

        directory = Path(path)
        manifest = json.loads((directory / MANIFEST).read_text())
        cfg = Config(**manifest["config"])
        device = device_of(cfg)
        model = AutoModelForSequenceClassification.from_pretrained(directory).to(device)
        tokenizer = AutoTokenizer.from_pretrained(directory)
        return cls(
            scorer=CrossEncoderScorer(model, tokenizer, cfg, device),
            cfg=cfg,
            strategy=manifest["strategy"],
            skip_below=float(manifest["skip_below"]),
            veto_above=float(manifest["veto_above"]),
            name=f"{cfg.model.rsplit('/', 1)[-1]}, fine-tuned ({mode})",
            meta=manifest,
        )
