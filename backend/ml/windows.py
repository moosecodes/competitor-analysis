"""From an example (a claim and the passages it cites, evals/dataset.py) to what a cross-encoder
reads: a claim paired with passage text short enough for it.

A source is up to 6,000 characters; the model reads a few hundred tokens. Two ways to bridge it,
compared by cross-validation (ml/train.py):

- **window**: cut every cited passage into overlapping windows of words, rank them by words in
  common with the claim (as replayed search ranks pages, evals/replay.py), and give the model the
  best few joined, once. Cheap: one forward pass a claim.
- **max**: score the claim against every window and take the most supportive, so a fact far from
  the claim's wording can still be found. Train on the best-matching window; costs one pass a
  window at inference.
"""

from dataclasses import dataclass
from typing import Any

from evals.replay import words


@dataclass(frozen=True)
class Pair:
    """One input to the model: an example's claim with some of its passage text."""

    example: str  # the example's id
    claim: str
    text: str


def windows(text: str, size: int, stride: int) -> list[str]:
    """Overlapping windows of `size` words, `stride` apart; the last one reaches the end."""
    tokens = text.split()
    if not tokens:
        return []
    if len(tokens) <= size:
        return [" ".join(tokens)]
    starts = list(range(0, len(tokens) - size + 1, stride))
    if starts[-1] + size < len(tokens):
        starts.append(len(tokens) - size)
    return [" ".join(tokens[s : s + size]) for s in starts]


def all_windows(example: dict[str, Any], size: int, stride: int) -> list[str]:
    out: list[str] = []
    for p in example["passages"]:
        out += windows(p.get("text", ""), size, stride)
    return out


def overlap(claim: str, text: str) -> float:
    """Share of the claim's words the text contains."""
    want = words(claim)
    return len(want & words(text)) / len(want) if want else 0.0


def ranked(example: dict[str, Any], size: int, stride: int) -> list[str]:
    """The example's windows, best match first (ties keep reading order)."""
    ws = all_windows(example, size, stride)
    order = sorted(range(len(ws)), key=lambda i: (-overlap(example["claim"], ws[i]), i))
    return [ws[i] for i in order]


def window_pair(example: dict[str, Any], size: int, stride: int, top: int) -> Pair:
    """The "window" strategy's single input: the best `top` windows, in reading order."""
    ws = all_windows(example, size, stride)
    best = sorted(sorted(range(len(ws)), key=lambda i: (-overlap(example["claim"], ws[i]), i))[:top])
    return Pair(example["id"], example["claim"], "\n…\n".join(ws[i] for i in best))


def max_pairs(example: dict[str, Any], size: int, stride: int) -> list[Pair]:
    """The "max" strategy at inference: one input a window (at least one, if empty)."""
    ws = all_windows(example, size, stride) or [""]
    return [Pair(example["id"], example["claim"], w) for w in ws]


def training_pair(example: dict[str, Any], strategy: str, size: int, stride: int, top: int) -> Pair:
    """What a model trains on: for "max", the best-matching window (where the evidence for a
    supported claim most likely is); for "window", the same input it is scored on."""
    if strategy == "max":
        best = ranked(example, size, stride)
        return Pair(example["id"], example["claim"], best[0] if best else "")
    return window_pair(example, size, stride, top)


def inference_pairs(example: dict[str, Any], strategy: str, size: int, stride: int, top: int) -> list[Pair]:
    if strategy == "max":
        return max_pairs(example, size, stride)
    return [window_pair(example, size, stride, top)]


def combine(strategy: str, unsupported: list[float]) -> float:
    """An example's P(unsupported) from its inputs' scores: a claim is backed if any window backs
    it, so under "max" it's the least unsupported window's score."""
    if not unsupported:
        raise ValueError("No scores to combine.")
    return min(unsupported) if strategy == "max" else unsupported[0]
