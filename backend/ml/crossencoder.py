"""The real models (needs the `ml` dependency group: `uv sync --group ml`): a cross-encoder
fine-tuned to say whether a claim's passages back it, and a zero-shot NLI cross-encoder used as
is. Both read (claim, passage text) together, so every word of the claim can attend to every word
of the evidence, which is what checking a claim needs.

Training: AdamW with linear warmup and decay, cross-entropy weighted by inverse class frequency
(unsupported is the minority), fixed seeds, on Apple's MPS, CUDA or the CPU.
"""

import math
import random
from collections.abc import Sequence
from typing import Any

from ml.config import Config
from ml.windows import Pair


def _torch() -> Any:
    import torch

    return torch


def device_of(cfg: Config) -> str:
    torch = _torch()
    if cfg.device != "auto":
        return cfg.device
    if torch.backends.mps.is_available():
        return "mps"
    return "cuda" if torch.cuda.is_available() else "cpu"


def seed_everything(seed: int) -> None:
    torch = _torch()
    random.seed(seed)
    torch.manual_seed(seed)
    try:
        import numpy as np

        np.random.seed(seed)
    except ImportError:  # pragma: no cover
        pass


class CrossEncoderScorer:
    """P(unsupported) from a sequence classifier whose label 1 is unsupported."""

    def __init__(self, model: Any, tokenizer: Any, cfg: Config, device: str, unsupported_index: int = 1) -> None:
        self.model, self.tokenizer, self.cfg, self.device = model, tokenizer, cfg, device
        self.unsupported_index = unsupported_index

    def unsupported(self, pairs: Sequence[Pair]) -> list[float]:
        torch = _torch()
        self.model.eval()
        out: list[float] = []
        with torch.no_grad():
            for start in range(0, len(pairs), self.cfg.batch_size * 4):
                batch = pairs[start : start + self.cfg.batch_size * 4]
                enc = self.tokenizer(
                    [p.claim for p in batch],
                    [p.text for p in batch],
                    truncation="only_second",
                    max_length=self.cfg.max_length,
                    padding=True,
                    return_tensors="pt",
                ).to(self.device)
                probs = torch.softmax(self.model(**enc).logits.float(), dim=-1)[:, self.unsupported_index]
                out += [float(v) for v in probs.cpu().tolist()]
        return out


class CrossEncoderTrainer:
    """Fine-tunes a fresh copy of `cfg.model` on each call to fit (one a fold, then the final)."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self.device = device_of(cfg)

    def fit(self, pairs: Sequence[Pair], labels: Sequence[bool]) -> CrossEncoderScorer:
        torch = _torch()
        from transformers import AutoModelForSequenceClassification, AutoTokenizer, get_linear_schedule_with_warmup

        cfg = self.cfg
        seed_everything(cfg.seed)
        tokenizer = AutoTokenizer.from_pretrained(cfg.model, revision=cfg.model_revision)
        model = AutoModelForSequenceClassification.from_pretrained(
            cfg.model, revision=cfg.model_revision, num_labels=2
        ).to(self.device)
        y = [1 if v else 0 for v in labels]
        positives = max(1, sum(y))
        negatives = max(1, len(y) - positives)
        weight = (
            torch.tensor([len(y) / (2 * negatives), len(y) / (2 * positives)], dtype=torch.float32).to(self.device)
            if cfg.class_weighted
            else None
        )
        loss_fn = torch.nn.CrossEntropyLoss(weight=weight)
        optimizer = torch.optim.AdamW(model.parameters(), lr=cfg.learning_rate, weight_decay=cfg.weight_decay)
        steps = max(1, math.ceil(len(pairs) / cfg.batch_size) * cfg.epochs)
        schedule = get_linear_schedule_with_warmup(optimizer, int(cfg.warmup_share * steps), steps)
        rng = random.Random(cfg.seed)
        order = list(range(len(pairs)))
        model.train()
        for _ in range(cfg.epochs):
            rng.shuffle(order)
            for start in range(0, len(order), cfg.batch_size):
                idx = order[start : start + cfg.batch_size]
                enc = tokenizer(
                    [pairs[i].claim for i in idx],
                    [pairs[i].text for i in idx],
                    truncation="only_second",
                    max_length=cfg.max_length,
                    padding=True,
                    return_tensors="pt",
                ).to(self.device)
                target = torch.tensor([y[i] for i in idx], dtype=torch.long).to(self.device)
                loss = loss_fn(model(**enc).logits.float(), target)
                loss.backward()
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()
                schedule.step()
                optimizer.zero_grad()
        return CrossEncoderScorer(model, tokenizer, cfg, self.device)


class NLIScorer:
    """A zero-shot NLI cross-encoder: P(unsupported) = 1 - P(entailment) of passage ⇒ claim."""

    def __init__(self, cfg: Config) -> None:
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.cfg = cfg
        self.device = device_of(cfg)
        self.tokenizer = AutoTokenizer.from_pretrained(cfg.nli_model, revision=cfg.nli_revision)
        self.model = AutoModelForSequenceClassification.from_pretrained(cfg.nli_model, revision=cfg.nli_revision).to(
            self.device
        )
        labels = {str(v).lower(): int(k) for k, v in self.model.config.id2label.items()}
        entail = next((i for name, i in labels.items() if name.startswith("entail")), None)
        if entail is None:
            raise ValueError(f"{cfg.nli_model} has no entailment label: {labels}")
        self.entailment = entail

    def unsupported(self, pairs: Sequence[Pair]) -> list[float]:
        torch = _torch()
        self.model.eval()
        out: list[float] = []
        with torch.no_grad():
            for start in range(0, len(pairs), self.cfg.batch_size * 4):
                batch = pairs[start : start + self.cfg.batch_size * 4]
                # premise first (the passage), hypothesis second (the claim), as NLI models read them
                enc = self.tokenizer(
                    [p.text for p in batch],
                    [p.claim for p in batch],
                    truncation="only_first",
                    max_length=self.cfg.max_length,
                    padding=True,
                    return_tensors="pt",
                ).to(self.device)
                probs = torch.softmax(self.model(**enc).logits.float(), dim=-1)[:, self.entailment]
                out += [1.0 - float(v) for v in probs.cpu().tolist()]
        return out
