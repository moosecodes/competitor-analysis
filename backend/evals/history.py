"""The results history: every eval run and every live quality check, kept in the repo, and the
tables and chart in docs/RESULTS.md made from them.

The server keeps only its last 50 eval runs (Redis) and its live checks; the repo keeps them
all, one JSON line each, so how the numbers moved stays on record with the code that moved them:

  evals/history/runs.jsonl        one eval run: when, which release, what changed (the note),
                                  the models, and the run's means over the cases
  evals/history/production.jsonl  one report the live site made: its own fact-check figures, and
                                  the independent judge's precision on it (app/monitoring.py)

Keeping it up (docs/RESULTS.md, "Keeping it up"):

  Admin → Server tasks → Export results history      downloads results-history.zip
  python -m evals.history merge results-history.zip  adds what's new to the two files
  python -m evals.history render                     rewrites RESULTS.md's generated parts
                                                     and docs/images/eval-history.svg
  (make results does both, from a zip in the repo root)

The narrative (each experiment's hypothesis, decision and why) is written by hand in RESULTS.md;
only the parts between `<!-- BEGIN generated:… -->` and `<!-- END generated:… -->` are rewritten.
"""

import io
import itertools
import json
import math
import sqlite3
import statistics
import sys
import zipfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from evals.measure import UNSCORED_SECTIONS

HERE = Path(__file__).parent
HISTORY = HERE / "history"
RUNS = HISTORY / "runs.jsonl"
PRODUCTION = HISTORY / "production.jsonl"
REPO = HERE.parent.parent
EXPERIMENTS = HISTORY / "experiments.json"  # each change measured: what was seen, changed, measured, decided
RESULTS_MD = REPO / "docs" / "RESULTS.md"
README = REPO / "README.md"
CHART = REPO / "docs" / "images" / "eval-history.svg"


def _mean(values: list[float | None]) -> float | None:
    """As the harness averages a run (evals/run.py), so these match the baseline's figures."""
    from evals.run import _mean as harness_mean

    return harness_mean(values)


def _round(value: float | None, places: int = 4) -> float | None:
    return round(value, places) if value is not None else None


# ------------------------------------------------------------------ summaries
def summarize_run(record: dict[str, Any]) -> dict[str, Any]:
    """One eval run record (Server tasks → Run the report evals) as one history line."""
    results = record.get("results") or []
    ok = [r for r in results if r.get("ok")]
    not_backed = record.get("not_backed") or {}
    return {
        "at": record["at"],
        "release": record.get("release"),
        "note": record.get("note"),
        "models": record.get("models"),
        **({"measure": record["measure"]} if record.get("measure") else {}),
        "cases": len(results),
        **({"subset": True, "set_size": record.get("set_size")} if record.get("subset") else {}),
        "failed": len(results) - len(ok),
        "backed_as_written": _round(_mean([r.get("backed_as_written") for r in results])),
        "precision": _round(_mean([r.get("precision") for r in results])),
        "claims": sum(r.get("claims") or 0 for r in ok),
        "corrected": sum(r.get("corrected") or 0 for r in ok),
        "removed": sum(r.get("removed") or 0 for r in ok),
        "not_backed": not_backed or None,  # why the fact-checker rejected claims, by kind (from v0.1.95)
        "seconds": _round(_mean([r.get("seconds") for r in ok]), 1),
        "tokens": round(sum(r.get("tokens") or 0 for r in ok) / len(ok)) if ok else None,
        "passed": record.get("passed"),
        "problems": record.get("problems") or [],
        **_quality(record, results),
    }


def _quality(record: dict[str, Any], results: list[dict[str, Any]]) -> dict[str, Any]:
    """Recall, F-scores, the fact-checker graded against the judge, precision by section and the
    judge's reasons (evals/run.py metrics), as far as the run measured them."""
    from dataclasses import fields

    from evals.run import Result, metrics

    m = record.get("metrics")
    if not m:
        names = {f.name for f in fields(Result)}
        try:
            m = metrics([Result(**{k: v for k, v in r.items() if k in names}) for r in results])
        except TypeError:  # a record too old to have every field
            return {}
    keep = (
        "recall",
        "f1",
        "f05",
        "must_have",
        "must_have_cases",
        "checker",
        "first_checker",
        "by_section",
        "judge_problems",
    )
    return {k: m.get(k) for k in keep if m.get(k)}


def production_rows(archive_path: str | Path, judged: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each archived report version's own fact-check figures, with the live judge's verdict on it
    when there is one. Joined on (version, slug): an id is reused after a version is deleted."""
    by_version = {(j["version"], j["slug"]): j for j in sorted(judged, key=lambda j: j["at"])}  # latest wins
    db = sqlite3.connect(f"file:{archive_path}?mode=ro", uri=True, timeout=30)
    try:
        rows = db.execute(
            "SELECT id, slug, company, generated_at, model, duration_seconds, report_json "
            "FROM reports ORDER BY generated_at"
        ).fetchall()
    finally:
        db.close()
    out = []
    for version, slug, company, generated_at, model, seconds, raw in rows:
        stats = (json.loads(raw).get("stats") or {}) if raw else {}
        check = stats.get("verification") or {}
        j = by_version.get((version, slug))
        out.append(
            {
                "version": version,
                "slug": slug,
                "company": company,
                "at": generated_at,
                "model": model,
                "seconds": _round(seconds, 1),
                "checked": check.get("checked"),
                "backed_as_written": check.get("supported"),
                "corrected": check.get("corrected"),
                "removed": check.get("removed"),
                "judged": j.get("judged") if j else None,
                "judge_precision": j.get("precision") if j else None,
                "judge": (j.get("judge") or judge_by_date(j["at"])) if j else None,
            }
        )
    return out


JUDGE_SWITCH = "2026-12-05T21:03:00"  # v0.1.95: the judge role moved from gpt-6-luna to gpt-6.2-sol


def judge_by_date(at: str) -> str:
    """Which judge scored a live check made before checks recorded it."""
    return "gpt-6.2-sol" if at >= JUDGE_SWITCH else "gpt-6-luna"


# ------------------------------------------------------------------ the files
def load(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _key(row: dict[str, Any], path: Path) -> tuple[Any, ...]:
    return (row["at"],) if path == RUNS or path.name == "runs.jsonl" else (row["version"], row["slug"], row["at"])


def merge(path: Path, rows: list[dict[str, Any]]) -> int:
    """Adds rows not in the file yet (and fills in fields a newer export knows); a note or release
    written by hand is kept. Returns how many rows are new."""
    existing = {_key(r, path): r for r in load(path)}
    new = 0
    for row in rows:
        key = _key(row, path)
        if key not in existing:
            existing[key] = row
            new += 1
            continue
        kept = existing[key]
        for field, value in row.items():
            if value is not None and (kept.get(field) is None or field not in ("note", "release")):
                kept[field] = value
    path.parent.mkdir(parents=True, exist_ok=True)
    ordered = sorted(existing.values(), key=lambda r: r["at"])
    path.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in ordered))
    return new


def export_zip(
    runs: list[dict[str, Any]], production: list[dict[str, Any]], claims: dict[str, bytes] | None = None
) -> bytes:
    """What Server tasks → Export results history downloads: the runs, the live site's reports,
    and each run's claims file (evals/claims.py), under claims/."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("runs.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in runs))
        z.writestr("production.jsonl", "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in production))
        for name, body in (claims or {}).items():
            z.writestr(f"claims/{name}", body)
    return buffer.getvalue()


def merge_zip(data: bytes, claims_dir: Path | None = None) -> tuple[int, int]:
    """Adds an export's new runs and reports to the history, and its claims files the repo lacks."""
    from evals.claims import CLAIMS

    target = claims_dir or CLAIMS
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        runs = [json.loads(line) for line in z.read("runs.jsonl").decode().splitlines() if line.strip()]
        production = [json.loads(line) for line in z.read("production.jsonl").decode().splitlines() if line.strip()]
        for name in z.namelist():
            if name.startswith("claims/") and name.endswith(".jsonl.gz") and "/" not in name[7:]:
                out = target / name[7:]
                if not out.exists():
                    target.mkdir(parents=True, exist_ok=True)
                    out.write_bytes(z.read(name))
    return merge(RUNS, runs), merge(PRODUCTION, production)


# ------------------------------------------------------------------ rendering
NONE = "\u2013"  # an en dash: shown for a figure there isn't


def _pct(value: float | None, places: int = 1) -> str:
    return f"{value * 100:.{places}f}%" if value is not None else NONE


def _day(at: str) -> str:
    return datetime.fromisoformat(at.replace("Z", "+00:00")).strftime("%-d %b %H:%M")


TARGET = 0.90  # the judged precision the pipeline is working towards (docs/RESULTS.md, "Toward 90%")


def _judge(r: dict[str, Any]) -> str:
    return (r.get("models") or {}).get("judge") or (r.get("models") or {}).get("default") or "gpt-6-luna"


def _measure_of(r: dict[str, Any]) -> int:
    """How a run counted judged precision (evals/run.py MEASURE): 1, every section, before the
    field was recorded; 2, recommendations left out."""
    return int(r.get("measure") or 1)


def _series_judge(r: dict[str, Any]) -> str:
    """The judge as a series is labelled: with the measure when it isn't the first, so the tables
    and charts show the change as a new series, not an effect."""
    return _judge(r) + (" (no recommendations)" if _measure_of(r) >= 2 else "")


def _comparable(r: dict[str, Any]) -> bool:
    """A full run: a release, the full case set of its time, not a development run on a few cases,
    and not set aside."""
    return bool(r.get("release") and r["cases"] >= 12 and not r.get("subset") and not r.get("exclude"))


def groups_of(runs: list[dict[str, Any]]) -> dict[tuple[str, str, int], list[dict[str, Any]]]:
    """Runs grouped by what makes their numbers comparable: the release measured, the judge that
    measured it (and how precision was counted), and how many cases. A new judge, measure or case
    set starts a new series."""
    out: dict[tuple[str, str, int], list[dict[str, Any]]] = {}
    for r in runs:
        if _comparable(r):
            out.setdefault((r["release"], _series_judge(r), r["cases"]), []).append(r)
    return out


def _label(key: tuple[str, str, int]) -> str:
    release, judge, cases = key
    return f"{release} ({cases} cases, {judge})"


def _checker_f1(r: dict[str, Any]) -> float | None:
    return (r.get("checker") or {}).get("f1")


def _cases(r: dict[str, Any]) -> str:
    """How many cases a run had; a development run's as "6 of 17 (development)"."""
    if r.get("subset"):
        return f"{r['cases']} of {r.get('set_size') or '?'} (development)"
    return str(r["cases"])


def runs_table(runs: list[dict[str, Any]]) -> str:
    lines = [
        "| Run (UTC) | Release | Cases | Backed as written | Precision | Recall | F1 | Checker F1 | Judge | Claims "
        "| Corrected | Removed | What changed |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in runs:
        lines.append(
            f"| {_day(r['at'])} | {r.get('release') or NONE} | {_cases(r)} | {_pct(r.get('backed_as_written'))} "
            f"| {_pct(r.get('precision'))} | {_pct(r.get('recall'))} | {_pct(r.get('f1'))} | {_pct(_checker_f1(r))} "
            f"| {_judge(r)} | {r.get('claims') or NONE} | {r.get('corrected') or 0} "
            f"| {r.get('removed') or 0} | {r.get('note') or ''} |"
        )
    return "\n".join(lines)


def _spread(rs: list[dict[str, Any]], get: Any) -> str:
    values = [v for v in (get(r) for r in rs) if v is not None]
    if not values:
        return NONE
    mean = sum(values) / len(values)
    if len(values) == 1:
        return _pct(mean)
    return f"{_pct(mean)} ({_pct(min(values))} to {_pct(max(values))})"


def release_table(runs: list[dict[str, Any]]) -> str:
    """Each release's runs, per judge and case set, as a mean with its spread (min to max): what a
    change has to beat to count as more than run-to-run noise; and how far precision is from 90%."""
    lines = [
        "| Release (cases, judge) | Runs | Backed as written | Precision | To 90% | Recall | F1 | Checker F1 "
        "| Claims a run | Removed a run |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for key, rs in groups_of(runs).items():
        precisions = [r["precision"] for r in rs if r.get("precision") is not None]
        short = TARGET - sum(precisions) / len(precisions) if precisions else None
        gap = NONE if short is None else "reached" if short <= 0 else f"{short * 100:.1f} pts short"
        claims = round(sum(r.get("claims") or 0 for r in rs) / len(rs))
        removed = round(sum(r.get("removed") or 0 for r in rs) / len(rs), 1)
        lines.append(
            f"| {_label(key)} | {len(rs)} | {_spread(rs, lambda r: r.get('backed_as_written'))} "
            f"| {_spread(rs, lambda r: r.get('precision'))} | {gap} | {_spread(rs, lambda r: r.get('recall'))} "
            f"| {_spread(rs, lambda r: r.get('f1'))} | {_spread(rs, _checker_f1)} | {claims} | {removed} |"
        )
    return "\n".join(lines)


def release_summaries(runs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each release's runs (per judge and case set) as means and ranges: the benchmark over time,
    as the README, RESULTS and Admin → Model quality show it."""

    def stats(rs: list[dict[str, Any]], key: str) -> dict[str, float | None]:
        values = [v for r in rs if (v := r.get(key)) is not None]
        if not values:
            return {"mean": None, "min": None, "max": None}
        return {"mean": round(sum(values) / len(values), 4), "min": min(values), "max": max(values)}

    out = []
    for (release, judge, cases), rs in groups_of(runs).items():
        out.append(
            {
                "release": release,
                "judge": judge,
                "cases": cases,
                "runs": len(rs),
                "date": min(r["at"] for r in rs)[:10],
                "notes": sorted({r["note"] for r in rs if r.get("note")}),
                **{k: stats(rs, k) for k in ("precision", "backed_as_written", "recall", "f1")},
                "claims": round(sum(r.get("claims") or 0 for r in rs) / len(rs)),
            }
        )
    return out


def load_experiments(path: Path = EXPERIMENTS) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {"experiments": []}


def _measure(m: dict[str, Any]) -> str:
    """One measured effect: "Backed as written 84.8% → 93.2% (p<0.001)"."""
    value, sig = _measure_parts(m)
    text = f"{m['metric']} {value}" + (f" ({sig})" if sig else "")
    p = m.get("p")
    return f"**{text}**" if p is not None and p < 0.05 else text


def _measure_parts(m: dict[str, Any]) -> tuple[str, str]:
    """A measured effect's value and significance: ("84.8% → 93.2%", "p<0.001"); "" with no p."""

    def fmt(v: float) -> str:
        unit = m.get("unit")
        if unit == "pct":
            return f"{v * 100:.1f}%"
        if unit == "usd":
            return f"${v:.2f}"
        return f"{v:,.1f}".removesuffix(".0")

    before, after, p = m.get("before"), float(m["after"]), m.get("p")
    if m.get("unit") == "ratio" and before:
        value = f"{(after / before - 1) * 100:+.0f}%"
    elif before is not None:
        value = f"{fmt(before)} → {fmt(after)}"
    else:
        value = fmt(after)
    if p is None:
        sig = ""
    elif p < 0.001:
        sig = "p<0.001"
    else:
        sig = f"p={p:.3f}" if p < 0.01 else f"p={p:.2f}{'' if p < 0.05 else ', noise'}"
    return value, sig


KIND = {
    "cost": "Cost",
    "pipeline": "Pipeline",
    "eval-set": "Eval set",
    "model": "Model",
    "prompt": "Prompt",
    "data": "Data",
    "harness": "Harness",
    "measurement": "Measurement",
}


def experiments_table(record: dict[str, Any]) -> str:
    """The experiment log as a table: every change measured, kept or not."""
    lines = [
        "| # | Date | Release | Kind | What I saw → what I changed | Measured | Decision |",
        "|---|---|---|---|---|---|---|",
    ]
    for e in record.get("experiments", []):
        measured = "<br>".join(_measure(m) for m in e.get("measures", [])) or NONE
        day = datetime.fromisoformat(e["date"]).strftime("%-d %b")
        lines.append(
            f"| {e['id']} | {day} | {e.get('release') or NONE} | {KIND.get(e['kind'], e['kind'])} "
            f"| **{e['title']}.** {e['observed']} → {e['change']} | {measured} | {e['decision']} |"
        )
    return "\n".join(lines)


def benchmark_table(runs: list[dict[str, Any]]) -> str:
    """The README's benchmark over time: each release's judged precision against the 90% target."""
    lines = [
        "| Release | Date | Cases | Judge | Runs | Backed as written | Judged precision | To 90% | Recall |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for g in release_summaries(runs):
        p = g["precision"]["mean"]
        gap = NONE if p is None else "reached" if p >= TARGET else f"{(TARGET - p) * 100:.1f} pts"
        day = datetime.fromisoformat(g["date"]).strftime("%-d %b")
        lines.append(
            f"| {g['release']} | {day} | {g['cases']} | `{g['judge']}` | {g['runs']} "
            f"| {_pct(g['backed_as_written']['mean'])} | {_pct(p)} | {gap} | {_pct(g['recall']['mean'])} |"
        )
    return "\n".join(lines)


def quality_section(runs: list[dict[str, Any]]) -> str:
    """The latest series' error analysis: precision by report section, why the judge rejected
    claims, and the fact-checker graded against the judge (its confusion matrix summed over runs)."""
    measured = [r for r in runs if _comparable(r) and (r.get("by_section") or r.get("checker"))]
    if not measured:
        return "_Measured from v0.1.136 on: no run has these figures yet._"
    groups = groups_of(measured)
    key = list(groups)[-1]
    rs = groups[key]
    out = [f"From the {len(rs)} {'run' if len(rs) == 1 else 'runs'} of {_label(key)}.", ""]
    sections: dict[str, list[float]] = defaultdict(lambda: [0, 0])
    for r in rs:
        for where, x in (r.get("by_section") or {}).items():
            sections[where][0] += x["judged"]
            sections[where][1] += x["judged"] * x["precision"]
    if sections:
        total = sum(n for n, _ in sections.values())
        out += ["| Section | Claims judged | Share of claims | Precision |", "|---|---|---|---|"]
        for where, (n, k) in sorted(sections.items(), key=lambda kv: -kv[1][0]):
            unscored = " (not scored)" if where in UNSCORED_SECTIONS else ""
            out.append(f"| {where}{unscored} | {int(n)} | {_pct(n / total, 0)} | {_pct(k / n)} |")
        out.append("")
    problems: dict[str, int] = defaultdict(int)
    for r in rs:
        for kind, n in (r.get("judge_problems") or {}).items():
            problems[kind] += n
    if problems:
        total = sum(problems.values())
        out.append(
            "Why the judge rejected claims: "
            + ", ".join(f"{k} {n} ({n / total:.0%})" for k, n in sorted(problems.items(), key=lambda kv: -kv[1]))
            + "."
        )
        out.append("")
    for field, label in (("checker", "The fact-check"), ("first_checker", "The first checker alone")):
        counts = {k: sum((r.get(field) or {}).get(k, 0) for r in rs) for k in ("tp", "fp", "fn", "tn")}
        n = sum(counts.values())
        if not n:
            continue
        tp, fp, fn, tn = counts["tp"], counts["fp"], counts["fn"], counts["tn"]
        p = tp / (tp + fp) if tp + fp else None
        rc = tp / (tp + fn) if tp + fn else None
        f1 = 2 * p * rc / (p + rc) if p is not None and rc is not None and p + rc else None
        out += [
            f"{label} against the judge, on {n} claims as first written (positive = not supported):",
            "",
            "| | Judge: not supported | Judge: supported |",
            "|---|---|---|",
            f"| **Checker: rejected** | {tp} (caught) | {fp} (false alarm) |",
            f"| **Checker: passed** | {fn} (missed) | {tn} (right to pass) |",
            "",
            f"Accuracy {_pct((tp + tn) / n)}, precision {_pct(p)}, recall {_pct(rc)}, F1 {_pct(f1)}.",
            "",
        ]
    return "\n".join(out).rstrip()


# ------------------------------------------------------------------ is a change more than noise?
def _betacf(a: float, b: float, x: float) -> float:
    """The continued fraction of the incomplete beta function (Numerical Recipes, betacf)."""
    tiny = 1e-30
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 300):
        m2 = 2 * m
        for aa in (m * (b - m) * x / ((qam + m2) * (a + m2)), -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))):
            d = 1 + aa * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + aa / (c if abs(c) > tiny else tiny)
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return h


def _ibeta(a: float, b: float, x: float) -> float:
    """The regularised incomplete beta function I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log(1 - x))
    if x < (a + 1) / (a + b + 2):
        return front * _betacf(a, b, x) / a
    return 1 - front * _betacf(b, a, 1 - x) / b


def welch(before: list[float], after: list[float]) -> tuple[float, float, float] | None:
    """Welch's t-test (unequal variances) between two releases' runs: (difference of means, t,
    two-sided p). None with fewer than two runs on either side, or no variance at all."""
    if len(before) < 2 or len(after) < 2:
        return None
    va, vb = statistics.variance(before), statistics.variance(after)
    se2 = va / len(before) + vb / len(after)
    if se2 == 0:
        return None
    diff = statistics.mean(after) - statistics.mean(before)
    t = diff / math.sqrt(se2)
    df = se2**2 / ((va / len(before)) ** 2 / (len(before) - 1) + (vb / len(after)) ** 2 / (len(after) - 1))
    return diff, t, _ibeta(df / 2, 0.5, df / (df + t * t))


COMPARED = (
    ("backed_as_written", "Backed as written", True),
    ("precision", "Precision", True),
    ("recall", "Recall", True),
    ("claims", "Claims a run", False),
    ("corrected", "Corrected a run", False),
    ("tokens", "Tokens a case", False),
)


JUDGED = {"precision", "recall"}  # measured by the judge: a new judge measures them differently


def compare_table(runs: list[dict[str, Any]]) -> str:
    """Each release against the one before it on the same number of cases: the change in each
    metric, and whether it's more than run-to-run noise (Welch's t-test on the runs; p < 0.05
    marked). Precision and recall aren't compared across a change of judge, nor anything across
    a change of case set: they measure differently."""
    groups = groups_of(runs)
    keys = list(groups)
    lines = ["| Change | " + " | ".join(label for _, label, _ in COMPARED) + " |", "|---" * (len(COMPARED) + 1) + "|"]
    for before, after in itertools.pairwise(keys):
        if before[2] != after[2]:
            cells = [f"not compared: cases {before[2]} → {after[2]}"] + [NONE] * (len(COMPARED) - 1)
            lines.append(f"| {before[0]} → {after[0]} | " + " | ".join(cells) + " |")
            continue
        cells = []
        for field, _, percent in COMPARED:
            if field in JUDGED and before[1] != after[1]:
                cells.append(f"new judge ({after[1]})")
                continue
            a = [r[field] for r in groups[before] if r.get(field) is not None]
            b = [r[field] for r in groups[after] if r.get(field) is not None]
            test = welch(a, b)
            if test is None:
                cells.append(NONE)
                continue
            diff, _, p = test
            shown = f"{diff * 100:+.1f} pts" if percent else f"{diff / statistics.mean(a) * 100:+.0f}%"
            pv = "p<0.001" if p < 0.001 else f"p={p:.3f}"
            cells.append(f"**{shown}** ({pv})" if p < 0.05 else f"{shown} (p={p:.2f}, noise)")
        lines.append(f"| {before[0]} → {after[0]} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def production_table(rows: list[dict[str, Any]]) -> str:
    """The live site by day: how much was fact-checked and how it came out, and the independent
    judge's precision (with which judge: a stricter judge lowers the number, not the quality)."""
    days: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        days[r["at"][:10]].append(r)
    lines = [
        "| Day | Reports | Claims checked | Backed as written | Corrected | Removed | Judged precision | Judge |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for day, rs in sorted(days.items()):
        checked = sum(r.get("checked") or 0 for r in rs)
        backed = sum(r.get("backed_as_written") or 0 for r in rs)
        judged = [r for r in rs if r.get("judge_precision") is not None]
        precision = sum(r["judge_precision"] for r in judged) / len(judged) if judged else None
        judges = sorted({r["judge"] for r in judged if r.get("judge")})
        lines.append(
            f"| {day} | {len(rs)} | {checked} | {_pct(backed / checked if checked else None)} "
            f"| {sum(r.get('corrected') or 0 for r in rs)} | {sum(r.get('removed') or 0 for r in rs)} "
            f"| {_pct(precision)} ({len(judged)} judged) | {', '.join(judges) or NONE} |"
        )
    return "\n".join(lines)


def chart(runs: list[dict[str, Any]]) -> str:
    """An SVG of each run's backed-as-written and precision, grouped by release. Plain SVG with its
    own background, so it reads the same on GitHub's light and dark themes."""
    shown = [r for r in runs if r.get("backed_as_written") is not None or r.get("precision") is not None]
    w, h = 900, 400
    left, right, top, bottom = 64, 24, 48, 112
    lo, hi = 0.70, 1.00
    plot_w, plot_h = w - left - right, h - top - bottom
    step = plot_w / max(1, len(shown) - 1) if len(shown) > 1 else 0

    def x(i: int) -> float:
        return left + (i * step if len(shown) > 1 else plot_w / 2)

    def y(v: float) -> float:
        return top + (hi - max(lo, min(hi, v))) / (hi - lo) * plot_h

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
        'font-family="Inter, -apple-system, Segoe UI, sans-serif" role="img" '
        'aria-label="Eval results by run: backed as written and judged precision, grouped by release">',
        f'<rect width="{w}" height="{h}" rx="14" fill="#ffffff"/>',
        f'<text x="{left}" y="28" font-size="15" font-weight="600" fill="#191919">Eval results by run</text>',
    ]
    for tick in (0.70, 0.80, 0.90, 1.00):
        out.append(
            f'<line x1="{left}" x2="{w - right}" y1="{y(tick):.1f}" y2="{y(tick):.1f}" stroke="#e6e6e2"/>'
            f'<text x="{left - 10}" y="{y(tick) + 4:.1f}" font-size="12" fill="#6f6f6b" text-anchor="end">'
            f"{tick * 100:.0f}%</text>"
        )
    # release groups: a shaded band and a label under the runs of each
    groups: list[tuple[str, int, int]] = []
    for i, r in enumerate(shown):
        label = r.get("release") or NONE
        if groups and groups[-1][0] == label:
            groups[-1] = (label, groups[-1][1], i)
        else:
            groups.append((label, i, i))
    for n, (label, a, b) in enumerate(groups):
        x0, x1 = x(a) - step / 2 if step else left, x(b) + step / 2 if step else w - right
        x0, x1 = max(left, x0), min(w - right, x1)
        if n % 2 == 0:
            out.append(f'<rect x="{x0:.1f}" y="{top}" width="{x1 - x0:.1f}" height="{plot_h}" fill="#f6f6f3"/>')
        out.append(
            f'<text x="{(x0 + x1) / 2:.1f}" y="{h - bottom + 24}" font-size="12" fill="#5c5c5c" '
            f'text-anchor="middle">{label}</text>'
        )
    series = [("backed_as_written", "Backed as written", "#1b64be"), ("precision", "Judged precision", "#d4561c")]

    def comparable(r: dict[str, Any]) -> bool:  # on the full case set, and not set aside
        return _comparable(r)

    # the target: a dashed line at 90% judged precision
    out.append(
        f'<line x1="{left}" x2="{w - right}" y1="{y(TARGET):.1f}" y2="{y(TARGET):.1f}" stroke="#d4561c" '
        'stroke-width="1.5" stroke-dasharray="6 5" opacity="0.7"/>'
        f'<text x="{w - right - 4}" y="{y(TARGET) - 6:.1f}" font-size="11" fill="#b4461a" text-anchor="end">'
        "target: 90% judged precision</text>"
    )
    for field, _, color in series:
        points = [(x(i), y(r[field]), comparable(r)) for i, r in enumerate(shown) if r.get(field) is not None]
        line = [(px, py) for px, py, ok in points if ok]
        if len(line) > 1:
            path = " ".join(f"{px:.1f},{py:.1f}" for px, py in line)
            out.append(f'<polyline points="{path}" fill="none" stroke="{color}" stroke-width="2"/>')
        for px, py, ok in points:
            fill, stroke = (color, "#ffffff") if ok else ("#ffffff", color)  # hollow: not comparable
            out.append(
                f'<circle cx="{px:.1f}" cy="{py:.1f}" r="4.5" fill="{fill}" stroke="{stroke}" stroke-width="2"/>'
            )
    for n, (_, label, color) in enumerate(series):
        lx = left + n * 190
        out.append(
            f'<circle cx="{lx + 6}" cy="{h - 50}" r="5" fill="{color}"/>'
            f'<text x="{lx + 18}" y="{h - 46}" font-size="13" fill="#191919">{label}</text>'
        )
    out.append(
        f'<text x="{left}" y="{h - 20}" font-size="11" fill="#6f6f6b">'
        "Each dot: one run's mean over its cases; hollow: fewer cases, or set aside. Judge: gpt-6-luna, "
        "gpt-6.2-sol from v0.1.95, gpt-6.3-astra from v0.1.133.</text>"
    )
    out.append("</svg>")
    return "\n".join(out) + "\n"


def replace_section(text: str, name: str, body: str) -> str:
    begin, end = f"<!-- BEGIN generated:{name} -->", f"<!-- END generated:{name} -->"
    if begin not in text or end not in text:
        raise ValueError(f"No generated:{name} section to rewrite")
    head, rest = text.split(begin, 1)
    _, tail = rest.split(end, 1)
    return f"{head}{begin}\n{body}\n{end}{tail}"


def render(results_md: Path = RESULTS_MD, chart_path: Path = CHART, readme: Path | None = None) -> None:
    runs, production = load(RUNS), load(PRODUCTION)
    text = results_md.read_text()
    text = replace_section(text, "releases", release_table(runs))
    text = replace_section(text, "compare", compare_table(runs))
    text = replace_section(text, "runs", runs_table(runs))
    text = replace_section(text, "quality", quality_section(runs))
    text = replace_section(text, "production", production_table(production))
    text = replace_section(text, "experiments", experiments_table(load_experiments()))
    results_md.write_text(text)
    if readme is not None and readme.exists():
        doc = readme.read_text()
        doc = replace_section(doc, "benchmark", benchmark_table(runs))
        doc = replace_section(doc, "experiments", experiments_table(load_experiments()))
        readme.write_text(doc)
    chart_path.parent.mkdir(parents=True, exist_ok=True)
    chart_path.write_text(chart(runs))


def main() -> None:
    args = sys.argv[1:]
    if args[:1] == ["merge"] and len(args) == 2:
        runs, production = merge_zip(Path(args[1]).read_bytes())
        print(f"{runs} new eval runs, {production} new production rows")
    elif args == ["render"]:
        render(readme=README)
        print(
            f"Rewrote the generated parts of {RESULTS_MD.relative_to(REPO)} and README.md, "
            f"and {CHART.relative_to(REPO)}"
        )
    else:
        sys.exit("python -m evals.history merge results-history.zip | render")


if __name__ == "__main__":
    main()
