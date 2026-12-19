"""Hand labels: the check on the judge. A person labels a sample of claims against their cited
passages; the judge, the fact-checker and a second judge are then each measured against them.

    uv run python -m evals.labels export --runs <at> [<at> ...] [--size 160] [--drafts 40]
                                         [--second <judgements file>] [--out labels.csv]
    uv run python -m evals.labels label labels.csv           # label in the terminal, one claim at a time
    uv run python -m evals.labels score labels.csv
    uv run python -m evals.labels freeze labels.csv          # -> evals/gold/<date>.jsonl, never rewritten

`export` samples final claims stratified by the judge's verdict, the report section and the
judge's reason (every stratum gets some, the rest in proportion), and writes a CSV to fill in:
each claim with its cited passages (as the judge saw them) and their URLs, source types, the
judge's verdict and reason, the first and second checkers' verdicts, its origin (as written or
corrected), and empty `human_label` and `human_note` columns. Final claims all passed the
fact-check, so `--drafts` adds claims the checker rejected as first written: without them its
false alarms can't be seen. The defaults make 200 claims to label.

`label` shows one unlabelled claim at a time, with its section and passages but *not* the judge's
or the checkers' verdicts (a person who sees them is no longer an independent rater), and takes
one key: supported, partly (some of it backed, not all), unsupported, or ambiguous (can't tell
from the passages). Each answer is saved to the file at once, so it can be stopped and resumed.

`score` computes Cohen's kappa, with a 95% bootstrap interval over the claims, and the confusion
matrix (positive = not supported, so "partly" counts as not supported, as the judge's `partly`
does) of the judge, the final fact-check verdict, the first checker and, if exported with
`--second`, the second judge, each against the person's labels; "ambiguous" labels are left out
and counted. `freeze`
saves the labelled set as a gold set: the fixed reference later changes are measured against
(docs/RESULTS.md: a change to the checker's rubric counts only if agreement with the gold set
holds or improves).
"""

import argparse
import csv
import gzip
import json
import random
import sys
import textwrap
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from evals.agreement import HEADER, RESAMPLES, compare, kappa_interval, line
from evals.cases import load
from evals.claims import for_runs, stem
from evals.rejudge import pages_of
from evals.run import JUDGE_CHARS

GOLD = Path(__file__).parent / "gold"
LABELS = ("supported", "partly", "unsupported", "ambiguous")
KEYS = {"s": "supported", "p": "partly", "u": "unsupported", "a": "ambiguous"}
COLUMNS = [
    "claim_id",
    "case",
    "kind",
    "section",
    "claim",
    "passages",
    "urls",
    "sources",
    "origin",
    "judge_verdict",
    "judge_reason",
    "judge_note",
    "stage1",
    "stage2",
    "final_checker",
    "second_judge",
    "human_label",
    "human_note",
]
MIN_PER_STRATUM = 4
SEED = 20261213


def _yes(v: Any) -> str:
    return "" if v is None else ("supported" if v else "unsupported")


def stratified(rows: list[dict[str, Any]], size: int, seed: int = SEED) -> list[dict[str, Any]]:
    """`size` rows, stratified by (judge verdict, section, reason): each stratum gets up to
    MIN_PER_STRATUM, the rest go in proportion to the strata's sizes."""
    rng = random.Random(seed)
    strata: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for r in rows:
        j = r.get("judge") or {}
        key = (_yes(j.get("supported")), r["section"], j.get("problem") or "")
        strata.setdefault(key, []).append(r)
    for members in strata.values():
        rng.shuffle(members)
    chosen = {key: members[:MIN_PER_STRATUM] for key, members in strata.items()}
    taken = sum(len(v) for v in chosen.values())
    left = {key: members[MIN_PER_STRATUM:] for key, members in strata.items()}
    pool = sum(len(v) for v in left.values())
    room = max(0, size - taken)
    for key, members in left.items():
        if pool and room:
            chosen[key] += members[: round(room * len(members) / pool)]
    out = [r for members in chosen.values() for r in members]
    rng.shuffle(out)
    return out[:size] if len(out) > size else out


def _passages(row: dict[str, Any], pages: dict[str, str]) -> str:
    return "\n\n".join(
        f"[S{i}] {url}\n{pages.get(url, '')[:JUDGE_CHARS]}" for i, url in enumerate(row["urls"], start=1)
    )


def export(
    runs: list[str], size: int, drafts: int, second: Path | None, cases_dir: Path | None, seed: int = SEED
) -> list[dict[str, str]]:
    rows = for_runs(runs)
    cases = {c.name: c for c in load()} | ({c.name: c for c in load(cases_dir)} if cases_dir else {})
    seconds: dict[tuple[str, str, str], Any] = {}
    if second:
        for r in (json.loads(x) for x in gzip.decompress(second.read_bytes()).decode().splitlines() if x.strip()):
            seconds[(r["run"], r["case"], r["claim"])] = r["ruling"]
    final = [r for r in rows if r["kind"] == "final" and r.get("judge") is not None]
    for n, r in enumerate(final):
        r["_id"] = f"{stem(r['run'])}:{r['case']}:f{n}"
    sample = stratified(final, size, seed)
    rejected = [r for r in rows if r["kind"] == "draft" and r.get("final_backed") is False]
    rng = random.Random(seed + 1)
    rng.shuffle(rejected)
    for n, r in enumerate(rejected[:drafts]):
        r["_id"] = f"{stem(r['run'])}:{r['case']}:d{n}"
    out = []
    for r in [*sample, *rejected[:drafts]]:
        j = r.get("judge") or {}
        sj = seconds.get((r["run"], r["case"], r["claim"]))
        out.append(
            {
                "claim_id": r["_id"],
                "case": r["case"],
                "kind": r["kind"],
                "section": r["section"],
                "claim": r["claim"],
                "passages": _passages(r, pages_of(cases[r["case"]])) if r["case"] in cases else "",
                "urls": json.dumps(r["urls"]),
                "sources": ", ".join(r.get("sources") or []),
                # a final claim: as written or corrected; a draft: what became of it
                "origin": (r.get("origin") if r["kind"] == "final" else r.get("outcome")) or "",
                "judge_verdict": _yes(j.get("supported")),
                "judge_reason": j.get("problem") or "",
                "judge_note": j.get("note") or "",
                "stage1": _yes(r.get("stage1")),
                "stage2": _yes(r.get("stage2")),
                "final_checker": _yes(r.get("final_backed", True if r["kind"] == "final" else None)),
                "second_judge": _yes(sj.get("supported")) if sj else "",
                "human_label": "",
                "human_note": "",
            }
        )
    return out


def read(path: Path) -> list[dict[str, str]]:
    if path.suffix == ".jsonl":
        return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def score(rows: list[dict[str, str]]) -> str:
    """Each rater against the person's labels (ambiguous left out)."""
    labelled = [r for r in rows if r.get("human_label", "").strip() in LABELS]
    unknown = [r for r in rows if r.get("human_label", "").strip() not in ("", *LABELS)]
    if unknown:
        raise SystemExit(
            f"Labels must be one of {', '.join(LABELS)}: {unknown[0]['claim_id']} has {unknown[0]['human_label']!r}."
        )
    clear = [r for r in labelled if r["human_label"].strip() != "ambiguous"]
    given = {label: sum(r["human_label"].strip() == label for r in labelled) for label in LABELS}
    lines = [
        f"{len(labelled)} labelled ({len(labelled) - len(clear)} ambiguous, left out); "
        f"{len(rows) - len(labelled)} not labelled yet.",
        "The person's labels: " + ", ".join(f"{label} {n}" for label, n in given.items()) + ".",
        "",
        HEADER,
    ]
    intervals = []
    for column, name in (
        ("judge_verdict", "The evals' judge"),
        ("second_judge", "The second judge"),
        ("final_checker", "The fact-check (final verdict)"),
        ("stage1", "The first checker"),
        ("stage2", "The second checker (where it ran)"),
    ):
        pairs = [(r[column] == "supported", r["human_label"].strip() == "supported") for r in clear if r.get(column)]
        if pairs:
            rater, person = [a for a, _ in pairs], [b for _, b in pairs]
            lines.append(line(f"{name} vs a person", compare(rater, person)))
            ci = kappa_interval(rater, person)
            intervals.append(f"- {name}: " + ("–" if ci is None else f"{ci[0]:.2f} to {ci[1]:.2f}"))  # noqa: RUF001
    if intervals:
        lines += ["", f"Kappa, 95% interval ({RESAMPLES:,} bootstrap resamples of the claims):", *intervals]
    return "\n".join(lines)


def write(path: Path, rows: list[dict[str, str]]) -> None:
    """The rows back to their CSV, all at once (a half-written file can't lose labels)."""
    columns = [*COLUMNS, *(k for k in rows[0] if k not in COLUMNS)] if rows else COLUMNS
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    tmp.replace(path)


HIDDEN = ("judge_verdict", "judge_reason", "judge_note", "stage1", "stage2", "final_checker", "second_judge", "origin")
PROMPT = "[s]upported  [p]artly  [u]nsupported  [a]mbiguous   [b]ack  [q]uit > "


def card(row: dict[str, str], position: int, total: int, done: int, width: int = 100) -> str:
    """One claim as the person sees it: what the judge saw, and none of the verdicts (HIDDEN)."""
    rule = "─" * width
    claim = textwrap.fill(row["claim"], width)
    passages = "\n".join(
        textwrap.fill(para, width) if para.strip() else "" for para in row.get("passages", "").splitlines()
    )
    return (
        f"\n{rule}\nClaim {position} of {total} ({done} labelled) · {row['case']} · {row['section']}"
        f" · {'as first written' if row.get('kind') == 'draft' else 'in the final report'}\n{rule}\n"
        f"{claim}\n{rule}\nPassages it cites:\n\n{passages}\n{rule}"
    )


def label(path: Path, ask: Callable[[str], str] = input, show: Callable[[str], None] = print) -> int:
    """Label the file's unlabelled claims in the terminal, saving after each; returns how many
    were labelled this time. `b` takes back the last label given this time."""
    rows = read(path)
    total = len(rows)
    todo = [i for i, r in enumerate(rows) if not r.get("human_label", "").strip()]
    given: list[int] = []
    n = 0
    while n < len(todo):
        i = todo[n]
        done = sum(1 for r in rows if r.get("human_label", "").strip())
        show(card(rows[i], i + 1, total, done))
        key = ask(PROMPT).strip().lower()
        if key == "q":
            break
        if key == "b":
            if not given:
                show("Nothing to take back this time.")
                continue
            last = given.pop()
            rows[last]["human_label"], rows[last]["human_note"] = "", ""
            write(path, rows)
            n = todo.index(last)
            continue
        if key not in KEYS:
            show("One of s, p, u, a, b or q.")
            continue
        rows[i]["human_label"] = KEYS[key]
        rows[i]["human_note"] = ask("Note (Enter for none) > ").strip()
        write(path, rows)
        given.append(i)
        n += 1
    left = sum(1 for r in rows if not r.get("human_label", "").strip())
    show(f"\n{len(given)} labelled this time; {left} of {total} left. Saved to {path}.")
    return len(given)


def freeze(rows: list[dict[str, str]], directory: Path = GOLD) -> Path:
    """The labelled rows as a gold set, under a name of their own; never rewritten."""
    labelled = [r for r in rows if r.get("human_label", "").strip() in LABELS]
    if not labelled:
        raise SystemExit("Nothing labelled to freeze.")
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / f"gold-{datetime.now(UTC):%Y-%m-%d}.jsonl"
    if out.exists():
        raise SystemExit(f"{out.name} exists: a gold set is never rewritten. Rename or wait a day.")
    out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in labelled))
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="mode", required=True)
    e = sub.add_parser("export")
    e.add_argument("--runs", nargs="+", required=True)
    e.add_argument("--size", type=int, default=160)
    e.add_argument("--drafts", type=int, default=40)
    e.add_argument("--second", type=Path, help="a second judge's rulings (evals/rejudge.py second)")
    e.add_argument("--cases-dir", type=Path)
    e.add_argument("--out", type=Path, default=Path("labels.csv"))
    lab = sub.add_parser("label")
    lab.add_argument("file", type=Path)
    s = sub.add_parser("score")
    s.add_argument("file", type=Path)
    f = sub.add_parser("freeze")
    f.add_argument("file", type=Path)
    args = parser.parse_args()
    if args.mode == "export":
        rows = export(args.runs, args.size, args.drafts, args.second, args.cases_dir)
        write(args.out, rows)
        print(f"{len(rows)} claims to label: {args.out}")
    elif args.mode == "label":
        label(args.file)
    elif args.mode == "score":
        print(score(read(args.file)))
    else:
        print(f"Gold set: {freeze(read(args.file))}")
    sys.stdout.flush()


if __name__ == "__main__":
    main()
