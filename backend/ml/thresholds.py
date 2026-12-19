"""The verifier's operating points in the pipeline (VERIFIER_MODE, docs/VERIFIER.md), chosen on
out-of-fold predictions only:

- **cascade** (`skip_below`): a claim scored under it skips the first LLM checker. It is the
  highest threshold at which the claims it would skip are no more often unsupported than the
  claims the first LLM checker itself passes: the verifier only takes over where it is at least
  as safe as the checker it stands in for.
- **veto** (`veto_above`): a claim the LLM checkers passed, scored at or over it, goes to the
  writer. It is the lowest threshold at which at least `min_precision` of such flags are right
  (the claim is unsupported), over at least `min_flags` flags; otherwise the veto never fires.
"""

from collections.abc import Sequence

NEVER = 1.01  # a P(unsupported) no claim reaches


def cascade_threshold(y: Sequence[bool], p: Sequence[float], max_miss: float) -> float:
    """The highest t such that, among claims with p < t, the share unsupported is <= max_miss
    (0.0, skip nothing, if no t qualifies)."""
    pairs = sorted(zip(p, y, strict=True))
    best, missed = 0.0, 0
    for i, (score, positive) in enumerate(pairs):
        missed += positive
        n = i + 1
        nxt = pairs[i + 1][0] if i + 1 < len(pairs) else NEVER
        if nxt > score and missed / n <= max_miss:  # all claims up to this score skip at t = nxt
            best = nxt
    return best


def veto_threshold(y: Sequence[bool], p: Sequence[float], min_precision: float, min_flags: int = 5) -> float:
    """The lowest t such that claims with p >= t are unsupported at least min_precision of the
    time, with at least min_flags of them (NEVER if none qualifies)."""
    pairs = sorted(zip(p, y, strict=True), reverse=True)
    best, right = NEVER, 0
    for i, (score, positive) in enumerate(pairs):
        right += positive
        n = i + 1
        nxt = pairs[i + 1][0] if i + 1 < len(pairs) else -1.0
        if nxt < score and n >= min_flags and right / n >= min_precision:
            best = score
    return best


def skipped_share(p: Sequence[float], threshold: float) -> float | None:
    return sum(1 for v in p if v < threshold) / len(p) if p else None
