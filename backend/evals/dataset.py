"""Claim-verification examples for training and testing a verifier (docs/DATASET.md): each claim
the writer made, the passages it cites, its report section, and the independent judge's ruling
as the label, from eval runs' recorded claims (evals/claims.py).

    uv run python -m evals.dataset export --runs <at> [<at> ...] [--out ml/data/claims]
                                          [--cases-dir DIR] [--test-share 0.2] [--folds 5]

writes <out>/examples.jsonl.gz (one example a line) and <out>/stats.json, and prints the stats.

What an example is:

- **Which claims.** Every claim as the writer first wrote it (the claims the fact-checker decides
  on), and every claim the writer corrected (its new text, also checked). A final claim kept as
  written is the same text as its draft, so it isn't counted twice.
- **The label** is the judge's ruling: `unsupported` (the positive class, what a verifier is for
  catching) or `supported`, with its reason (partly, overstated, not_in_passages,
  different_figure, not_a_fact) and note. It is an LLM's ruling, not a person's: docs/DATASET.md
  has what that means, and the hand-labelled gold set (evals/labels.py) measures it.
- **The same claim in several runs** (same case, text and sources) is one example, labelled by
  the judge's majority across the runs; a tie is left out and counted. `votes` keeps how many
  rulings it had and how many said unsupported.
- **Left out, and counted:** a claim the judge gave no ruling, and a claim citing a page the case
  doesn't have (the judge saw no text, so "unsupported" would say nothing about the claim).
- **Also kept:** the first checker's verdict, the final fact-check verdict and what became of the
  claim (the LLM checker as a baseline), the source types, and the case.

**Splits are by company**, never by claim: a company's claims all land in one split, so a model
is never tested on a company it trained on. A share of the companies (`--test-share`) is held out
as **test**, chosen so its size and share of unsupported claims are near the whole set's; the
rest are dealt into `--folds` folds for grouped cross-validation (each fold in turn is the
validation set). The hand-labelled gold set is the final test. The runs must share a judge: two
judges label differently (docs/RESULTS.md, experiment 5).
"""

import argparse
import gzip
import hashlib
import itertools
import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from evals.cases import Case, load
from evals.claims import for_runs
from evals.history import NONE, RUNS, _judge
from evals.history import load as load_jsonl
from evals.rejudge import pages_of
from evals.run import JUDGE_CHARS, case_hash

OUT = Path(__file__).parent.parent / "ml" / "data" / "claims"
SEED = 20261219
POSITIVE = "unsupported"


def example_id(case: str, claim: str, urls: list[str]) -> str:
    return hashlib.sha256(json.dumps([case, claim, urls]).encode()).hexdigest()[:12]


def run_records(ats: list[str], runs_path: Path = RUNS) -> list[dict[str, Any]]:
    """The runs' entries in the history, in order; a run missing from it is an error (its models,
    and so its judge, wouldn't be known), and so are runs with different judges."""
    by_at = {r["at"]: r for r in load_jsonl(runs_path)}
    missing = [at for at in ats if at not in by_at]
    if missing:
        raise SystemExit(f"Not in {runs_path.name}: {', '.join(missing)} (merge the results history first).")
    records = [by_at[at] for at in ats]
    judges = {_judge(r) for r in records}
    if len(judges) > 1:
        raise SystemExit(
            f"The runs were judged by different models ({', '.join(sorted(judges))}): one judge a dataset."
        )
    return records


def candidates(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The claims an example can come from: every draft, and every corrected final claim."""
    return [r for r in rows if r["kind"] == "draft" or (r["kind"] == "final" and r.get("origin") == "corrected")]


def build(rows: list[dict[str, Any]], cases: dict[str, Case]) -> tuple[list[dict[str, Any]], Counter[str]]:
    """The examples, and how many claims were left out and why."""
    left_out: Counter[str] = Counter()
    hashes = {r["case"]: r.get("case_hash") for r in rows if r["kind"] == "case"}
    for name, recorded in hashes.items():
        if name in cases and recorded and recorded != case_hash(cases[name]):
            raise SystemExit(f"Case {name!r} has changed since the run: its claims' passages can't be rebuilt.")
    grouped: dict[tuple[str, str, tuple[str, ...]], list[dict[str, Any]]] = defaultdict(list)
    for r in candidates(rows):
        if r.get("judge") is None:
            left_out["no_ruling"] += 1
        elif r.get("empty_passages"):
            left_out["missing_page"] += 1
        elif r["case"] not in cases:
            left_out["no_case"] += 1
        else:
            grouped[(r["case"], r["claim"], tuple(r["urls"]))].append(r)
    pages = {name: pages_of(case) for name, case in cases.items()}
    out = []
    for (case, claim, urls), group in grouped.items():
        votes = [not g["judge"]["supported"] for g in group]
        unsupported = sum(votes)
        if unsupported * 2 == len(votes):
            left_out["judge_tie"] += 1
            continue
        label = POSITIVE if unsupported * 2 > len(votes) else "supported"
        # the ruling and the checkers' verdicts from a run that agrees with the majority
        first = next(g for g, v in zip(group, votes, strict=True) if v == (label == POSITIVE))
        judge = first["judge"]
        out.append(
            {
                "id": example_id(case, claim, list(urls)),
                "case": case,
                "kind": first["kind"],  # draft: as written; final: a correction
                "section": first["section"],
                "claim": claim,
                "passages": [{"url": u, "text": pages[case].get(u, "")[:JUDGE_CHARS]} for u in urls],
                "sources": first.get("sources") or [],
                "label": label,
                "reason": judge.get("problem") if label == POSITIVE else None,
                "note": judge.get("note") or "",
                "votes": {"rulings": len(votes), "unsupported": unsupported},
                # the LLM fact-check on this text: a baseline for a trained verifier. A draft has
                # the first checker's verdict, the second's (on what the first passed) and the
                # final one; a correction only its recheck (stage1/2 were on the old text)
                "checker_first": first.get("stage1") if first["kind"] == "draft" else None,
                "checker_second": first.get("stage2") if first["kind"] == "draft" else None,
                "checker_final": first.get("final_backed") if first["kind"] == "draft" else first.get("recheck"),
                "outcome": first.get("outcome") or first.get("origin"),
                "runs": sorted({g["run"] for g in group}),
            }
        )
    out.sort(key=lambda e: (e["case"], e["id"]))
    return out, left_out


def assign_splits(
    examples: list[dict[str, Any]], test_share: float = 0.2, folds: int = 5, seed: int = SEED
) -> dict[str, str]:
    """Each case's split: "test", or "fold0" … "fold<folds-1>". Test is the set of
    round(test_share * cases) cases whose share of the examples and of unsupported claims are
    nearest the whole set's (of up to 5,000 seeded draws); the rest are dealt, largest first,
    to the fold with the fewest examples."""
    size: Counter[str] = Counter(e["case"] for e in examples)
    positive: Counter[str] = Counter(e["case"] for e in examples if e["label"] == POSITIVE)
    names = sorted(size)
    total, rate = sum(size.values()), (sum(positive.values()) / max(1, sum(size.values())))
    k = round(test_share * len(names))
    if k and len(names) - k < folds:
        raise SystemExit(f"{len(names)} cases: too few for a test share of {test_share} and {folds} folds.")
    rng = random.Random(seed)
    test: tuple[str, ...] = ()
    if k:
        every = list(itertools.combinations(names, k))
        draws = every if len(every) <= 5000 else rng.sample(every, 5000)

        def cost(chosen: tuple[str, ...]) -> float:
            n = sum(size[c] for c in chosen)
            share = n / total
            pos = sum(positive[c] for c in chosen) / n if n else 0.0
            return abs(share - test_share) + abs(pos - rate)

        test = min(draws, key=lambda c: (cost(c), c))
    split = {c: "test" for c in test}
    load_of = [0] * folds
    for c in sorted((c for c in names if c not in split), key=lambda c: (-size[c], c)):
        fold = min(range(folds), key=lambda f: (load_of[f], f))
        split[c] = f"fold{fold}"
        load_of[fold] += size[c]
    return split


def stats(
    examples: list[dict[str, Any]], split: dict[str, str], left_out: Counter[str], runs: list[dict[str, Any]]
) -> dict[str, Any]:
    def summary(es: list[dict[str, Any]]) -> dict[str, Any]:
        n, pos = len(es), sum(e["label"] == POSITIVE for e in es)
        return {"examples": n, "unsupported": pos, "unsupported_share": round(pos / n, 4) if n else None}

    by_split: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for e in examples:
        by_split[split[e["case"]]].append(e)
    return {
        "runs": [r["at"] for r in runs],
        "releases": sorted({r.get("release") or "" for r in runs}),
        "judge": _judge(runs[0]) if runs else None,
        "cases": len(split),
        "all": summary(examples),
        "splits": {
            name: {**summary(es), "cases": sorted({e["case"] for e in es})} for name, es in sorted(by_split.items())
        },
        "by_section": {
            s: summary([e for e in examples if e["section"] == s]) for s in sorted({e["section"] for e in examples})
        },
        "by_kind": {k: summary([e for e in examples if e["kind"] == k]) for k in sorted({e["kind"] for e in examples})},
        "reasons": dict(Counter(e["reason"] or "" for e in examples if e["label"] == POSITIVE).most_common()),
        "left_out": dict(left_out),
        "split_disagreements": sum(1 for e in examples if 0 < e["votes"]["unsupported"] < e["votes"]["rulings"]),
    }


def report(s: dict[str, Any]) -> str:
    def row(name: str, v: dict[str, Any]) -> str:
        share = NONE if v["unsupported_share"] is None else f"{v['unsupported_share'] * 100:.1f}%"
        cases = len(v["cases"]) if v.get("cases") else ""
        return f"| {name} | {cases} | {v['examples']} | {v['unsupported']} | {share} |"

    lines = [
        f"{s['all']['examples']} examples from {s['cases']} cases, {len(s['runs'])} runs, judged by {s['judge']}.",
        f"Left out: {s['left_out'] or 'none'}. Claims the runs' judges split on (kept, by majority): "
        f"{s['split_disagreements']}.",
        "",
        "| Split | Cases | Examples | Unsupported | Share |",
        "|---|---|---|---|---|",
        *(row(name, v) for name, v in s["splits"].items()),
        row("all", {**s["all"], "cases": None}),
    ]
    return "\n".join(lines)


def export(
    ats: list[str],
    out: Path = OUT,
    cases_dir: Path | None = None,
    test_share: float = 0.2,
    folds: int = 5,
    claims_dir: Path | None = None,
    runs_path: Path = RUNS,
) -> dict[str, Any]:
    runs = run_records(ats, runs_path)
    rows = for_runs(ats, claims_dir) if claims_dir else for_runs(ats)
    cases = {c.name: c for c in (load(cases_dir) if cases_dir else load())}
    examples, left_out = build(rows, cases)
    if not examples:
        raise SystemExit("No examples: the runs recorded no judged claims.")
    split = assign_splits(examples, test_share, folds)
    for e in examples:
        e["split"] = split[e["case"]]
    s = stats(examples, split, left_out, runs)
    out.mkdir(parents=True, exist_ok=True)
    body = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in examples)
    (out / "examples.jsonl.gz").write_bytes(gzip.compress(body.encode(), mtime=0))
    (out / "stats.json").write_text(json.dumps(s, indent=2, ensure_ascii=False) + "\n")
    return s


def read(path: Path) -> list[dict[str, Any]]:
    """A dataset's examples (examples.jsonl.gz)."""
    return [json.loads(x) for x in gzip.decompress(path.read_bytes()).decode().splitlines() if x.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export")
    e.add_argument("--runs", nargs="+", required=True)
    e.add_argument("--out", type=Path, default=OUT)
    e.add_argument("--cases-dir", type=Path)
    e.add_argument("--test-share", type=float, default=0.2)
    e.add_argument("--folds", type=int, default=5)
    args = parser.parse_args()
    s = export(args.runs, args.out, args.cases_dir, args.test_share, args.folds)
    print(report(s))
    print(f"\nWrote {args.out / 'examples.jsonl.gz'} and {args.out / 'stats.json'}")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
