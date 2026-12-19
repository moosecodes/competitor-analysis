"""The verifier's training configuration: pinned in ml/configs/*.json and saved with every run,
so a result can be traced to exactly what produced it."""

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

CONFIGS = Path(__file__).parent / "configs"

Strategy = Literal["window", "max"]


@dataclass(frozen=True)
class Config:
    # The model fine-tuned, and the zero-shot NLI baseline (both from the Hugging Face Hub, pinned
    # by revision so a re-run downloads the same weights)
    model: str = "microsoft/deberta-v3-base"
    model_revision: str = "main"
    nli_model: str = "cross-encoder/nli-deberta-v3-base"
    nli_revision: str = "main"
    # How a claim meets passages longer than the model reads (ml/windows.py): "window" gives it
    # the best-matching windows joined, once; "max" scores every window and takes the most
    # supportive. compare_strategies runs both through cross-validation and reports each.
    strategy: Strategy = "window"
    compare_strategies: bool = True
    window_words: int = 120
    stride_words: int = 60
    top_windows: int = 3
    max_length: int = 384
    # Training
    epochs: int = 3
    batch_size: int = 8
    learning_rate: float = 2e-5
    weight_decay: float = 0.01
    warmup_share: float = 0.1
    class_weighted: bool = True  # unsupported is the minority class
    seed: int = 20261219
    device: str = "auto"  # mps, cuda or cpu; auto picks the first there is
    # The pipeline's operating points (ml/thresholds.py): a veto must be right this often
    veto_min_precision: float = 0.6
    veto_min_flags: int = 5
    # Evaluation
    bootstrap: int = 2000
    reliability_bins: int = 10
    extra: dict[str, Any] = field(default_factory=dict)

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2) + "\n"


def load(path: Path) -> Config:
    data = json.loads(path.read_text())
    unknown = set(data) - set(Config.__dataclass_fields__)
    if unknown:
        raise ValueError(f"Unknown settings in {path.name}: {', '.join(sorted(unknown))}")
    return Config(**data)
