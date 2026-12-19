"""How far two raters of the same claims agree: a judge against a judge, a judge or a checker
against a person's labels (evals/rejudge.py, evals/labels.py).

Cohen's kappa is agreement corrected for chance: 1 is perfect, 0 no better than chance. Raw
agreement flatters a skewed set (if 85% of claims are supported, two raters who always say
"supported" agree 85% of the time and know nothing); kappa doesn't. Common reading: below 0.4
poor, 0.4 to 0.6 moderate, 0.6 to 0.8 substantial, above 0.8 near perfect.
"""

import random
from typing import Any


def cohen_kappa(a: list[bool], b: list[bool]) -> float | None:
    """Kappa for two raters' yes/no on the same items; None with no items, or if chance
    agreement is already total (both raters gave one answer only)."""
    if len(a) != len(b):
        raise ValueError("Two raters, the same items: the lists must be as long.")
    n = len(a)
    if not n:
        return None
    observed = sum(x == y for x, y in zip(a, b, strict=True)) / n
    pa, pb = sum(a) / n, sum(b) / n
    chance = pa * pb + (1 - pa) * (1 - pb)
    if chance == 1:
        return None
    return (observed - chance) / (1 - chance)


RESAMPLES = 2000
SEED = 20261219


def kappa_interval(
    a: list[bool], b: list[bool], resamples: int = RESAMPLES, level: float = 0.95, seed: int = SEED
) -> tuple[float, float] | None:
    """A percentile bootstrap interval for Cohen's kappa: the items resampled with replacement
    `resamples` times (seeded, so the same labels give the same interval). Resamples whose kappa
    is undefined (one answer only) are skipped; None if too few are left to say anything."""
    if len(a) != len(b):
        raise ValueError("Two raters, the same items: the lists must be as long.")
    n = len(a)
    if n < 2:
        return None
    rng = random.Random(seed)
    values = []
    for _ in range(resamples):
        idx = [rng.randrange(n) for _ in range(n)]
        k = cohen_kappa([a[i] for i in idx], [b[i] for i in idx])
        if k is not None:
            values.append(k)
    if len(values) < resamples // 2:
        return None
    values.sort()
    tail = (1 - level) / 2
    return values[int(tail * (len(values) - 1))], values[int((1 - tail) * (len(values) - 1))]


def compare(rater: list[bool], reference: list[bool]) -> dict[str, Any]:
    """A rater against a reference, positive = "not supported" (what a checker or judge is for
    catching): agreement, kappa, and the confusion matrix with precision and recall."""
    counts = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
    for says, truth in zip(rater, reference, strict=True):
        if not says:  # the rater says not supported
            counts["tp" if not truth else "fp"] += 1
        else:
            counts["fn" if not truth else "tn"] += 1
    n = len(rater)
    tp, fp, fn = counts["tp"], counts["fp"], counts["fn"]
    return {
        "n": n,
        "agreement": (counts["tp"] + counts["tn"]) / n if n else None,
        "kappa": cohen_kappa(rater, reference),
        **counts,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
    }


def line(label: str, c: dict[str, Any]) -> str:
    def pct(v: float | None) -> str:
        return "–" if v is None else f"{v * 100:.1f}%"  # noqa: RUF001

    kappa = "–" if c["kappa"] is None else f"{c['kappa']:.2f}"  # noqa: RUF001
    return (
        f"| {label} | {c['n']} | {pct(c['agreement'])} | {kappa} | {c['tp']} | {c['fp']} | {c['fn']} | {c['tn']} "
        f"| {pct(c['precision'])} | {pct(c['recall'])} |"
    )


HEADER = (
    "| Rater vs reference | Claims | Agreement | Kappa | TP (both: not supported) | FP | FN | TN "
    "| Precision | Recall |\n|---|---|---|---|---|---|---|---|---|---|"
)
