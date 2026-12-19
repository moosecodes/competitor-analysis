"""A training run's report (report.md, next to its metrics.json and predictions.jsonl): every
model on validation (out-of-fold), test and gold with company-bootstrap intervals, the error
analysis by section and by the judge's reason, and examples of failures. Figures come from the
run's files only; ml/verifier.ipynb draws the PR curves and reliability diagrams from them."""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

NONE = "\u2013"
MODELS = {
    "verifier": "Fine-tuned cross-encoder",
    "nli_zero_shot": "Zero-shot NLI cross-encoder",
    "llm_checker": "LLM fact-check (recorded verdicts)",
    "majority": "Majority class",
    "verifier_window": "Fine-tuned, the other strategy (window)",
    "verifier_max": "Fine-tuned, the other strategy (max)",
}


def _pct(v: float | None) -> str:
    return NONE if v is None else f"{v * 100:.1f}%"


def _num(v: float | None) -> str:
    return NONE if v is None else f"{v:.3f}"


def _ci(ci: list[float] | tuple[float, float] | None, pct: bool = True) -> str:
    if not ci:
        return ""
    lo, hi = ci
    return f" ({lo * 100:.1f}–{hi * 100:.1f})" if pct else f" ({lo:.3f}–{hi:.3f})"  # noqa: RUF001


def model_table(models: dict[str, Any], set_name: str) -> str:
    lines = [
        "| Model | Threshold | Precision | Recall | F1 | AUROC | Avg precision | ECE | ms a claim |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for name, result in models.items():
        m = (result.get("sets") or {}).get(set_name)
        if not m:
            continue
        ci = m["intervals"]
        ms = NONE if m.get("seconds_a_claim") is None else f"{m['seconds_a_claim'] * 1000:.0f}"
        lines.append(
            f"| {MODELS.get(name, name)} | {result['threshold']:.3f} "
            f"| {_pct(m['precision'])}{_ci(ci['precision'])} | {_pct(m['recall'])}{_ci(ci['recall'])} "
            f"| {_pct(m['f1'])}{_ci(ci['f1'])} | {_num(m['auroc'])}{_ci(ci['auroc'], False)} "
            f"| {_num(m['average_precision'])} | {_num(m['ece'])}{_ci(ci['ece'], False)} | {ms} |"
        )
    return "\n".join(lines)


def breakdown(rows: list[dict[str, Any]], key: str, threshold: float, model: str = "verifier") -> str:
    """By section or by the judge's reason: how many unsupported claims the model caught, and
    (by section) how often its flags were right."""
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        if r.get(model) is not None and (key != "reason" or r["label"] == "unsupported"):
            groups[r.get(key) or NONE].append(r)
    by_reason = key == "reason"  # only unsupported claims: how many were caught, nothing to be right about
    lines = (
        [f"| {key.title()} | Unsupported | Caught (recall) |", "|---|---|---|"]
        if by_reason
        else [
            f"| {key.title()} | Claims | Unsupported | Caught (recall) | Flags right (precision) |",
            "|---|---|---|---|---|",
        ]
    )
    for name, rs in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        pos = [r for r in rs if r["label"] == "unsupported"]
        flagged = [r for r in rs if r[model] >= threshold]
        caught = sum(1 for r in pos if r[model] >= threshold)
        right = sum(1 for r in flagged if r["label"] == "unsupported")
        recall = _pct(caught / len(pos) if pos else None)
        if by_reason:
            lines.append(f"| {name} | {len(pos)} | {recall} |")
        else:
            lines.append(
                f"| {name} | {len(rs)} | {len(pos)} | {recall} | {_pct(right / len(flagged) if flagged else None)} |"
            )
    return "\n".join(lines)


def failures(rows: list[dict[str, Any]], threshold: float, n: int = 10, model: str = "verifier") -> str:
    """The surest mistakes: unsupported claims scored lowest, supported ones scored highest."""
    scored = [r for r in rows if r.get(model) is not None]
    missed = sorted((r for r in scored if r["label"] == "unsupported" and r[model] < threshold), key=lambda r: r[model])
    alarms = sorted((r for r in scored if r["label"] == "supported" and r[model] >= threshold), key=lambda r: -r[model])
    half = n // 2
    picked = [("missed", r) for r in missed[:half]] + [("false alarm", r) for r in alarms[: n - half]]
    lines = ["| Kind | P(unsupported) | Section | Judge's reason | Claim |", "|---|---|---|---|---|"]
    for kind, r in picked:
        claim = r["claim"].replace("|", "\\|").replace("\n", " ")
        claim = claim if len(claim) <= 220 else claim[:217] + "…"
        lines.append(f"| {kind} | {r[model]:.2f} | {r['section']} | {r.get('reason') or NONE} | {claim} |")
    return "\n".join(lines)


def render(result: dict[str, Any], predictions: list[dict[str, Any]]) -> str:
    models = result["models"]
    threshold = models["verifier"]["threshold"]
    seen = [p for p in predictions if p["set"] in ("validation", "test")]
    strategies = ", ".join(f"{s}: {_num(v['average_precision_oof'])}" for s, v in result["strategies"].items())
    parts = [
        "# Claim verifier: training run",
        "",
        f"Kept the **{result['strategy']}** strategy (out-of-fold average precision, {strategies}). "
        f"Examples: {result['counts']['validation']} validation (out-of-fold), {result['counts']['test']} test, "
        f"{result['counts']['gold']} gold. Positive = unsupported. Intervals: 95%, bootstrap over companies.",
    ]
    for set_name, title in (
        ("validation", "Validation (out-of-fold; thresholds chosen here)"),
        ("test", "Test (held-out companies)"),
        ("gold", "Gold (a person's labels)"),
    ):
        if any((r.get("sets") or {}).get(set_name) for r in models.values()):
            parts += ["", f"## {title}", "", model_table(models, set_name)]
    parts += [
        "",
        "## Error analysis (the verifier, validation and test)",
        "",
        "By report section:",
        "",
        breakdown(seen, "section", threshold),
        "",
        "Unsupported claims by the judge's reason, and how many the verifier caught:",
        "",
        breakdown(seen, "reason", threshold),
        "",
        "## Ten failures",
        "",
        failures(seen, threshold),
    ]
    return "\n".join(parts) + "\n"


def write_report(run_dir: Path) -> Path:
    result = json.loads((run_dir / "metrics.json").read_text())
    predictions = [json.loads(x) for x in (run_dir / "predictions.jsonl").read_text().splitlines() if x.strip()]
    out = run_dir / "report.md"
    out.write_text(render(result, predictions))
    return out
