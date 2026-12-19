"""Error analysis: where judged precision is lost, from a baseline's recorded claims.

    uv run python -m evals.errors --runs <at> [<at> ...] [--elsewhere] [--out-dir DIR]

writes one markdown report and one CSV (every judge-rejected final claim) to
evals/history/analysis/. For each rejected claim: the judge's reason, the section, its origin
(as written or corrected), what its sources are (own site, third party, which structured lookup),
the first and second checkers' verdicts, and with `--elsewhere`, whether anything else in the
case's evidence supports it.

Then the tables: reason by section; precision as written against corrected; precision by source
type; the fact-check's final verdict against the judge, split by the judge's reason; the share of
not_in_passages rejections supported elsewhere; claims a report (mean, SD); and each case's
run-to-run SD of precision.

"Supported elsewhere" asks the evals' judge, with the same rubric, whether the claim is backed by
any other page of the case's evidence (its saved pages and lookups, which are what the run's
research could find). The candidates are the case's pages ranked by words in common with the
claim (the same ranking replayed search uses), the top ELSEWHERE_PAGES besides those it cites:
judging every page for every claim would cost about ten times as much for little more.
"""

import argparse
import asyncio
import csv
import statistics
from pathlib import Path
from typing import Any

from evals.claims import CLAIMS, for_runs, stem

ANALYSIS = CLAIMS.parent / "analysis"
ELSEWHERE_PAGES = 5
NONE = chr(0x2013)  # an en dash, for a figure there isn't
REASONS = ("partly", "not_in_passages", "different_figure", "overstated", "not_a_fact", "")


def _pct(v: float | None) -> str:
    return NONE if v is None else f"{v * 100:.1f}%"


def kind_of(sources: list[str]) -> str:
    """A claim's evidence in one word: what all its sources are, or mixed."""
    kinds = {"lookup" if s.startswith("lookup:") else s for s in sources}
    return kinds.pop() if len(kinds) == 1 else ("mixed" if kinds else "none")


def judged_final(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [r for r in rows if r["kind"] == "final" and r.get("judge") is not None]


def precision_of(rows: list[dict[str, Any]]) -> tuple[float | None, int]:
    return (sum(r["judge"]["supported"] for r in rows) / len(rows) if rows else None), len(rows)


def reason_by_section(final: list[dict[str, Any]]) -> str:
    sections = sorted({r["section"] for r in final})
    reasons = [x for x in REASONS[:-1] if any(r["judge"].get("problem") == x for r in final)]
    head = "| Section | Judged | Precision | " + " | ".join(reasons) + " | No reason |"
    lines = [head, "|---" * (len(reasons) + 4) + "|"]
    for section in sections:
        rows = [r for r in final if r["section"] == section]
        p, n = precision_of(rows)
        rejected = [r for r in rows if not r["judge"]["supported"]]
        cells = [str(sum(r["judge"].get("problem") == x for r in rejected)) for x in reasons]
        none = sum(not r["judge"].get("problem") for r in rejected)
        lines.append(f"| {section} | {n} | {_pct(p)} | " + " | ".join(cells) + f" | {none} |")
    return "\n".join(lines)


def by(final: list[dict[str, Any]], key: Any, label: str) -> str:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in final:
        groups.setdefault(key(r), []).append(r)
    lines = [f"| {label} | Judged | Precision | Rejected |", "|---|---|---|---|"]
    for name, rows in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        p, n = precision_of(rows)
        lines.append(f"| {name} | {n} | {_pct(p)} | {sum(not r['judge']['supported'] for r in rows)} |")
    return "\n".join(lines)


def checker_by_reason(rows: list[dict[str, Any]]) -> str:
    """The fact-check's final verdict on every claim as first written, against the judge,
    split by the judge's reason (positive = not supported)."""
    drafts = [
        r for r in rows if r["kind"] == "draft" and r.get("judge") is not None and r.get("final_backed") is not None
    ]
    lines = [
        "| Judge's verdict | Claims | Checker rejected (TP / FP) | Checker passed (FN / TN) | Checker caught |",
        "|---|---|---|---|---|",
    ]
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in drafts:
        j = r["judge"]
        groups.setdefault(
            "supported" if j["supported"] else f"not supported: {j.get('problem') or 'no reason'}", []
        ).append(r)
    for name, members in sorted(groups.items()):
        rejected = sum(not r["final_backed"] for r in members)
        passed = len(members) - rejected
        caught = "" if name == "supported" else _pct(rejected / len(members))
        lines.append(f"| {name} | {len(members)} | {rejected} | {passed} | {caught} |")
    return "\n".join(lines)


def volume_and_spread(rows: list[dict[str, Any]]) -> str:
    cases = [r for r in rows if r["kind"] == "case"]
    claims = [r["claims"] for r in cases if r.get("claims") is not None]
    per_case: dict[str, dict[str, list[int]]] = {}
    for r in judged_final(rows):
        per_case.setdefault(r["case"], {}).setdefault(r["run"], []).append(int(r["judge"]["supported"]))
    lines = [
        f"Final claims a report: mean {statistics.mean(claims):.1f}, SD {statistics.stdev(claims):.1f} "
        f"({len(claims)} reports)."
        if len(claims) > 1
        else "Final claims a report: too few reports for an SD.",
        "",
        "| Case | Runs | Precision each run | Run-to-run SD |",
        "|---|---|---|---|",
    ]
    for case, runs in sorted(per_case.items()):
        values = [sum(v) / len(v) for v in runs.values()]
        sd = statistics.stdev(values) if len(values) > 1 else None
        shown = ", ".join(_pct(v) for v in values)
        lines.append(f"| {case} | {len(values)} | {shown} | {'' if sd is None else f'{sd * 100:.1f} pts'} |")
    return "\n".join(lines)


async def supported_elsewhere(
    judge: Any, claims: list[dict[str, Any]], cases: dict[str, Any]
) -> dict[int, bool | None]:
    """For each claim (by its index), whether the judge finds it backed by other pages of its
    case: the top ELSEWHERE_PAGES by words in common, besides those it cites."""
    from evals.judges import rule
    from evals.rejudge import pages_of
    from evals.replay import words

    out: dict[int, bool | None] = {}
    by_case: dict[str, list[tuple[int, dict[str, Any]]]] = {}
    for i, r in enumerate(claims):
        by_case.setdefault(r["case"], []).append((i, r))
    for name, members in by_case.items():
        pages = pages_of(cases[name])
        asks = []
        for _, r in members:
            wanted = words(r["claim"])
            ranked = sorted(
                (u for u in pages if u not in r["urls"] and pages[u].strip()),
                key=lambda u: -len(wanted & words(pages[u])),
            )
            asks.append((r["claim"], ranked[:ELSEWHERE_PAGES]))
        rulings = await rule(judge, asks, pages)
        for (i, _), ruling in zip(members, rulings, strict=True):
            out[i] = None if ruling is None else ruling.supported
    return out


def report(
    rows: list[dict[str, Any]], elsewhere: dict[int, bool | None] | None = None
) -> tuple[str, list[dict[str, Any]]]:
    """The markdown report and the CSV's rows."""
    final = judged_final(rows)
    rejected = [r for r in final if not r["judge"]["supported"]]
    p, n = precision_of(final)
    csv_rows = []
    for i, r in enumerate(rejected):
        csv_rows.append(
            {
                "case": r["case"],
                "run": r["run"],
                "section": r["section"],
                "reason": r["judge"].get("problem") or "",
                "note": r["judge"].get("note") or "",
                "origin": r.get("origin") or "",
                "sources": ", ".join(r.get("sources") or []),
                "evidence": kind_of(r.get("sources") or []),
                "stage1": r.get("stage1"),
                "stage2": r.get("stage2"),
                "empty_passages": r.get("empty_passages", 0),
                "supported_elsewhere": "" if elsewhere is None else elsewhere.get(i),
                "claim": r["claim"],
            }
        )
    parts = [
        "# Where judged precision is lost",
        "",
        f"{len({r['run'] for r in rows})} runs, {len({r['case'] for r in final})} cases, {n} final claims judged; "
        f"precision (pooled over claims) {_pct(p)}; {len(rejected)} rejected. Every rejected claim is in the CSV.",
        "",
        "## Reason by section",
        "",
        reason_by_section(final),
        "",
        "## As written against corrected",
        "",
        by(final, lambda r: r.get("origin") or "unknown", "Origin"),
        "",
        "## By source type",
        "",
        by(final, lambda r: kind_of(r.get("sources") or []), "What its sources are"),
        "",
        "Structured lookups, by which:",
        "",
        by(
            [r for r in final if any(s.startswith("lookup:") for s in r.get("sources") or [])],
            lambda r: ", ".join(sorted({s for s in r["sources"] if s.startswith("lookup:")})),
            "Lookup",
        ),
        "",
        "## The fact-check against the judge, by the judge's reason",
        "",
        checker_by_reason(rows),
        "",
    ]
    nip = [i for i, r in enumerate(rejected) if r["judge"].get("problem") == "not_in_passages"]
    if elsewhere is not None and nip:
        found = [bool(elsewhere[i]) for i in nip if elsewhere.get(i) is not None]
        share = sum(found) / len(found) if found else None
        parts += [
            "## not_in_passages: supported elsewhere?",
            "",
            f"{len(nip)} rejected as not in their passages; of the {len(found)} checked, {_pct(share)} are backed by "
            f"another page of the case's evidence (the top {ELSEWHERE_PAGES} by words in common): a citation to "
            "repair, not a claim to drop.",
            "",
        ]
    empties = sum(1 for r in final if r.get("empty_passages"))
    parts += [
        "## Volume and spread",
        "",
        volume_and_spread(rows),
        "",
        f"Claims citing a page the judge had no text for: {empties}.",
    ]
    return "\n".join(parts) + "\n", csv_rows


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--runs", nargs="+", required=True)
    parser.add_argument(
        "--elsewhere", action="store_true", help="ask the judge whether rejected claims are backed elsewhere"
    )
    parser.add_argument("--cases-dir", type=Path)
    parser.add_argument("--out-dir", type=Path, default=ANALYSIS)
    args = parser.parse_args()
    rows = for_runs(args.runs)
    elsewhere = None
    if args.elsewhere:
        from app.config import Settings
        from app.pipeline.services import build_services
        from evals.cases import load
        from evals.judges import OpenAIJudge

        settings = Settings(tavily_api_key="replayed", archive_path=None)
        cases = {c.name: c for c in load()} | ({c.name: c for c in load(args.cases_dir)} if args.cases_dir else {})
        rejected = [r for r in judged_final(rows) if not r["judge"]["supported"]]
        elsewhere = asyncio.run(supported_elsewhere(OpenAIJudge(build_services(settings)), rejected, cases))
    text, csv_rows = report(rows, elsewhere)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    md = args.out_dir / f"{stem(args.runs[0])}.md"
    md.write_text(text)
    out = args.out_dir / f"{stem(args.runs[0])}-rejected.csv"
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(csv_rows[0]) if csv_rows else ["claim"])
        writer.writeheader()
        writer.writerows(csv_rows)
    print(text)
    print(f"Wrote {md} and {out}")


if __name__ == "__main__":
    main()
