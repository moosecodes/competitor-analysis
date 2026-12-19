"""How a verifier is scored, positive = unsupported (what it is for catching), on scores that are
its P(unsupported).

- **At a threshold:** precision, recall and F1 of the unsupported class, and the confusion counts.
- **Across thresholds:** the precision-recall curve, average precision and AUROC.
- **Calibration:** the reliability diagram (bins of predicted P against the observed share
  unsupported) and the expected calibration error (ECE), the bins' gaps weighted by their size.
- **Intervals:** a percentile bootstrap that resamples *companies*, not claims. A company's claims
  share evidence and the writer's habits, so resampling claims would treat them as independent
  and give intervals that are too narrow.
"""

from collections.abc import Callable, Sequence
from typing import Any

import numpy as np
from numpy.typing import NDArray

Floats = NDArray[np.float64]
Bools = NDArray[np.bool_]


def _arrays(y: Sequence[bool], p: Sequence[float]) -> tuple[Bools, Floats]:
    ya, pa = np.asarray(y, dtype=bool), np.asarray(p, dtype=float)
    if ya.shape != pa.shape:
        raise ValueError("Labels and scores must be as long.")
    return ya, pa


def at_threshold(y: Sequence[bool], p: Sequence[float], threshold: float) -> dict[str, Any]:
    """Unsupported predicted where P(unsupported) >= threshold."""
    ya, pa = _arrays(y, p)
    pred = pa >= threshold
    tp = int(np.sum(pred & ya))
    fp = int(np.sum(pred & ~ya))
    fn = int(np.sum(~pred & ya))
    tn = int(np.sum(~pred & ~ya))
    precision = tp / (tp + fp) if tp + fp else None
    recall = tp / (tp + fn) if tp + fn else None
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0 if tp + fn else None
    return {
        "threshold": threshold,
        "n": len(ya),
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "tn": tn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "accuracy": (tp + tn) / len(ya) if len(ya) else None,
    }


def pr_curve(y: Sequence[bool], p: Sequence[float]) -> list[dict[str, float]]:
    """(threshold, precision, recall) at every distinct score, highest threshold first."""
    ya, pa = _arrays(y, p)
    positives = int(ya.sum())
    out = []
    for t in np.unique(pa)[::-1]:
        pred = pa >= t
        tp = int(np.sum(pred & ya))
        out.append(
            {
                "threshold": float(t),
                "precision": tp / int(pred.sum()),
                "recall": tp / positives if positives else 0.0,
            }
        )
    return out


def average_precision(y: Sequence[bool], p: Sequence[float]) -> float | None:
    """The area under the PR curve as a step sum (precision at each recall gained)."""
    ya, _ = _arrays(y, p)
    if not ya.any():
        return None
    total, last_recall = 0.0, 0.0
    for point in pr_curve(y, p):
        total += (point["recall"] - last_recall) * point["precision"]
        last_recall = point["recall"]
    return total


def auroc(y: Sequence[bool], p: Sequence[float]) -> float | None:
    """The chance a random unsupported claim scores above a random supported one (ties half)."""
    ya, pa = _arrays(y, p)
    pos, neg = pa[ya], pa[~ya]
    if not len(pos) or not len(neg):
        return None
    order = np.argsort(np.concatenate([pos, neg]), kind="mergesort")
    values = np.concatenate([pos, neg])[order]
    ranks = np.empty(len(values))
    i = 0
    while i < len(values):  # average ranks over ties
        j = i
        while j + 1 < len(values) and values[j + 1] == values[i]:
            j += 1
        ranks[i : j + 1] = (i + j) / 2 + 1
        i = j + 1
    rank_of = np.empty(len(values))
    rank_of[order] = ranks
    pos_ranks = rank_of[: len(pos)]
    return float((pos_ranks.sum() - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg)))


def reliability(y: Sequence[bool], p: Sequence[float], bins: int = 10) -> list[dict[str, Any]]:
    """Equal-width bins of P(unsupported): each one's count, mean prediction and observed share."""
    ya, pa = _arrays(y, p)
    edges = np.linspace(0.0, 1.0, bins + 1)
    out = []
    for b in range(bins):
        inside = (pa >= edges[b]) & ((pa < edges[b + 1]) if b < bins - 1 else (pa <= edges[b + 1]))
        n = int(inside.sum())
        out.append(
            {
                "low": float(edges[b]),
                "high": float(edges[b + 1]),
                "n": n,
                "predicted": float(pa[inside].mean()) if n else None,
                "observed": float(ya[inside].mean()) if n else None,
            }
        )
    return out


def ece(y: Sequence[bool], p: Sequence[float], bins: int = 10) -> float | None:
    rows = reliability(y, p, bins)
    n = sum(r["n"] for r in rows)
    if not n:
        return None
    return float(sum(r["n"] / n * abs(r["predicted"] - r["observed"]) for r in rows if r["n"]))


def best_f1_threshold(y: Sequence[bool], p: Sequence[float]) -> float:
    """The threshold with the highest F1 of the unsupported class (the lowest such, on ties)."""
    best_t, best_f1 = 0.5, -1.0
    for point in pr_curve(y, p):
        pr, rc = point["precision"], point["recall"]
        f1 = 2 * pr * rc / (pr + rc) if pr + rc else 0.0
        if f1 >= best_f1:
            best_t, best_f1 = point["threshold"], f1
    return best_t


Metric = Callable[[Sequence[bool], Sequence[float]], float | None]


def bootstrap(
    y: Sequence[bool],
    p: Sequence[float],
    groups: Sequence[str],
    metric: Metric,
    resamples: int = 2000,
    level: float = 0.95,
    seed: int = 0,
) -> tuple[float, float] | None:
    """A percentile interval for `metric`, resampling whole groups (companies) with replacement;
    resamples where the metric is undefined are skipped. None with under two groups."""
    ya, pa = _arrays(y, p)
    names = sorted(set(groups))
    if len(names) < 2:
        return None
    index = {g: np.flatnonzero(np.asarray(groups) == g) for g in names}
    rng = np.random.default_rng(seed)
    values = []
    for _ in range(resamples):
        drawn = rng.choice(len(names), size=len(names), replace=True)
        idx = np.concatenate([index[names[d]] for d in drawn])
        v = metric(list(ya[idx]), list(pa[idx]))
        if v is not None:
            values.append(v)
    if len(values) < resamples // 2:
        return None
    tail = (1 - level) / 2
    return float(np.quantile(values, tail)), float(np.quantile(values, 1 - tail))


def summary(
    y: Sequence[bool],
    p: Sequence[float],
    groups: Sequence[str],
    threshold: float,
    resamples: int = 2000,
    bins: int = 10,
    seed: int = 0,
) -> dict[str, Any]:
    """Every figure for one model on one set, each with its company-bootstrap interval."""

    def at(name: str) -> Metric:
        return lambda yy, pp: at_threshold(yy, pp, threshold)[name]

    point = at_threshold(y, p, threshold)
    measures: dict[str, Metric] = {
        "precision": at("precision"),
        "recall": at("recall"),
        "f1": at("f1"),
        "auroc": auroc,
        "average_precision": average_precision,
        "ece": lambda yy, pp: ece(yy, pp, bins),
    }
    values = {
        "precision": point["precision"],
        "recall": point["recall"],
        "f1": point["f1"],
        "auroc": auroc(y, p),
        "average_precision": average_precision(y, p),
        "ece": ece(y, p, bins),
    }
    return {
        **point,
        **values,
        "positives": int(sum(bool(v) for v in y)),
        "companies": len(set(groups)),
        "intervals": {k: bootstrap(y, p, groups, m, resamples, seed=seed) for k, m in measures.items()},
        "reliability": reliability(y, p, bins),
        "pr_curve": pr_curve(y, p),
    }
