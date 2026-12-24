"""Must-have facts: recall against a list a person wrote, not facts a judge picked at random.

    uv run python -m evals.must_have status                 which cases have a list, and how long
    uv run python -m evals.must_have pages <case> [--find W] a case's saved pages, numbered
    uv run python -m evals.must_have add <case>             write or extend a case's list, one fact at a time
    uv run python -m evals.must_have check                  every list against its case (CI runs this)

Recall (evals/run.py) asks the judge to pick up to 3 facts from each of 8 random pages of a case
and counts how many the report states. It guards precision (a report can't score by saying
less), but its facts are whatever those pages hold, often a rival's detail or a side issue, so
it can't say whether a report missed what matters. This is the other measure: for each case, the
5 to 25 facts an analyst would expect in any good report on that company, one detail each,
written by a person, each tied to the saved page it comes from, so the replayed research could have found it.

A run judges each report against its case's list (one judge call a case, on the report's text
alone: whether a fact is true was settled when it was written down) and records, per fact,
stated, contradicted (the report says something that can't be true with it) or missing. The
measure is the share stated; a contradiction is counted apart, since it's an error, not an
omission. Cases without a list are left out of it, so the figure is over the cases that have one.

Lists live in evals/must_have/<case>.json. Changing a list changes what's measured: start a new
series, as for the case set (docs/RESULTS.md).
"""

import argparse
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.pipeline.services import Services
from evals.cases import CASES, Case, load

FOLDER = Path(__file__).parent / "must_have"
FEWEST = 5
MOST = 25


class MustHaveFact(BaseModel):
    fact: str = Field(min_length=10, max_length=300)  # one specific fact: a figure, a name, a date, an event
    source: str  # the url of the case's saved page it comes from
    why: str = Field("", max_length=300)  # why a good report must state it: for the person, never sent to the judge


class MustHaveList(BaseModel):
    case: str
    author: str = ""
    written: str = ""  # an ISO date
    facts: list[MustHaveFact] = Field(max_length=MOST)

    @field_validator("facts")
    @classmethod
    def _distinct(cls, facts: list[MustHaveFact]) -> list[MustHaveFact]:
        seen = [f.fact.strip().lower() for f in facts]
        if len(set(seen)) != len(seen):
            raise ValueError("a fact is listed twice")
        return facts


def path_for(case: str, folder: Path | None = None) -> Path:
    return (folder or FOLDER) / f"{case}.json"


def for_case(case: str, folder: Path | None = None) -> MustHaveList | None:
    """A case's list, if it has one with enough facts to measure (FEWEST); a shorter one is a
    draft and isn't used."""
    path = path_for(case, folder)
    if not path.exists():
        return None
    found = MustHaveList.model_validate_json(path.read_text())
    return found if len(found.facts) >= FEWEST else None


def problems(found: MustHaveList, case: Case | None) -> list[str]:
    """What's wrong with a list, against its case: an unknown case, too few facts, a source that
    isn't one of the case's saved pages (the replayed research couldn't have found it)."""
    if case is None:
        return [f"{found.case}: there's no eval case of that name"]
    out = []
    if len(found.facts) < FEWEST:
        out.append(f"{found.case}: {len(found.facts)} facts, a draft (at least {FEWEST} to be measured)")
    urls = {p["url"] for p in case.pages}
    for n, f in enumerate(found.facts, start=1):
        if f.source not in urls:
            out.append(f"{found.case}: fact {n}'s source isn't one of the case's saved pages ({f.source})")
    return out


def check(folder: Path | None = None, cases_dir: Path = CASES) -> list[str]:
    """Every list in the folder against the case it names."""
    by_name = {c.name: c for c in load(cases_dir)}
    out = []
    for path in sorted((folder or FOLDER).glob("*.json")):
        try:
            found = MustHaveList.model_validate_json(path.read_text())
        except ValueError as exc:
            out.append(f"{path.name}: {exc}")
            continue
        if found.case != path.stem:
            out.append(f"{path.name}: names case {found.case}")
        out += problems(found, by_name.get(found.case))
    return out


# ------------------------------------------------------------------ judging

SYSTEM = """You check a competitor analysis against facts an analyst says any good report on the
company must contain. Each numbered fact is one point: a figure, a name, a date or an event. For
each, say whether the report:
- stated: makes the same point, in any wording and anywhere in the report. A figure rounded or
  given more precisely ($8.546 billion for $8.5 billion), a date given less exactly, a
  qualifier left out ("record", "about", "a close second"), or the point attributed to a
  source ("a cited estimate puts it at...") all still count. A vaguer statement that leaves out
  the fact's specific figure, name or date doesn't.
- contradicted: says something that can't be true alongside it (a different figure for the
  same thing, the opposite trend, another company named). A different estimate that the report
  attributes to another source isn't a contradiction.
- missing: doesn't make the point.
Don't judge whether the fact is true: that's settled. For stated or contradicted, quote the
report's words; for every fact, give a short reason."""


class FactVerdict(BaseModel):
    fact: int = Field(description="The fact's number.")
    status: Literal["stated", "contradicted", "missing"]
    quote: str = Field("", description="The report's words, if stated or contradicted.")
    reason: str = Field("", description="Why, in a sentence.")


class MustHaveCheck(BaseModel):
    verdicts: list[FactVerdict] = Field(description="One per fact, by its number.")


class Measured(BaseModel):
    share: float | None  # stated / facts
    facts: int
    stated: int
    contradicted: int
    missing: list[str]  # the facts not stated (missing or contradicted), to read
    # every fact's verdict, quote and reason, to check the judge (saved with the run's claims)
    verdicts: list[dict[str, str]] = Field(default_factory=list)
    # The judge's coverage, apart from the report's: facts it gave no verdict for even after a
    # retry (counted as missing above, the conservative rule), numbers it answered twice (the
    # first answer is kept) and numbers that aren't facts on the list (ignored).
    unjudged: int = 0
    duplicates: list[int] = Field(default_factory=list)
    unknown: list[int] = Field(default_factory=list)


async def measure(services: Services, company: str, report_text: str, found: MustHaveList) -> Measured:
    """One judge call: each of the list's facts, stated, contradicted or missing from the report.
    If the judge leaves facts out, it's asked again for just those, once. A fact still without a
    verdict counts as missing, and is counted in `unjudged` so the judge's coverage is visible."""
    count = len(found.facts)
    by_number: dict[int, FactVerdict] = {}
    duplicates: list[int] = []
    unknown: list[int] = []
    wanted = list(range(1, count + 1))
    for _attempt in range(2):
        numbered = "\n".join(f"[F{n}] {found.facts[n - 1].fact}" for n in wanted)
        user = f"Company: {company}\n\nThe facts:\n{numbered}\n\nThe report:\n{report_text}"
        result, _ = await services.llm_for("judge").structured(MustHaveCheck, SYSTEM, user)
        seen: set[int] = set()
        for v in result.verdicts:
            if v.fact not in wanted:
                if v.fact not in unknown and not 1 <= v.fact <= count:
                    unknown.append(v.fact)
                continue
            if v.fact in seen:
                duplicates.append(v.fact)
                continue
            seen.add(v.fact)
            by_number.setdefault(v.fact, v)
        wanted = [n for n in range(1, count + 1) if n not in by_number]
        if not wanted:
            break
    marks = [by_number[n].status if n in by_number else "missing" for n in range(1, count + 1)]
    stated = marks.count("stated")
    return Measured(
        share=round(stated / len(marks), 3) if marks else None,
        facts=len(marks),
        stated=stated,
        contradicted=marks.count("contradicted"),
        missing=[f.fact for f, m in zip(found.facts, marks, strict=True) if m != "stated"],
        verdicts=[
            {
                "fact": f.fact,
                "status": m,
                "quote": by_number[n].quote if n in by_number else "",
                "reason": by_number[n].reason if n in by_number else "no verdict given",
            }
            for n, (f, m) in enumerate(zip(found.facts, marks, strict=True), start=1)
        ],
        unjudged=len(wanted),
        duplicates=sorted(set(duplicates)),
        unknown=sorted(unknown),
    )


# ------------------------------------------------------------------ the CLI


def _case(name: str, cases_dir: Path) -> Case:
    by_name = {c.name: c for c in load(cases_dir)}
    if name not in by_name:
        raise SystemExit(f"There's no eval case {name}. The cases: {', '.join(sorted(by_name))}")
    return by_name[name]


def _status(folder: Path, cases_dir: Path) -> None:
    print("| Case | Facts | Status |\n|---|---|---|")
    for c in load(cases_dir):
        path = path_for(c.name, folder)
        n = len(MustHaveList.model_validate_json(path.read_text()).facts) if path.exists() else 0
        state = "none" if not n else "draft" if n < FEWEST else "measured"
        print(f"| {c.name} | {n} | {state} |")


def _pages(case: Case, find: str | None) -> None:
    for n, p in enumerate(case.pages, start=1):
        if find and find.lower() not in (p["title"] + " " + p["text"]).lower():
            continue
        print(f"{n:3}. {p['title'][:80]}\n     {p['url']} ({len(p['text']):,} characters)")


def _add(case: Case, folder: Path) -> None:
    path = path_for(case.name, folder)
    found = (
        MustHaveList.model_validate_json(path.read_text())
        if path.exists()
        else MustHaveList(case=case.name, written=datetime.now(UTC).date().isoformat(), facts=[])
    )
    print(
        f"{case.company}: {len(found.facts)} facts so far ({FEWEST} to {MOST}). One specific fact a line, "
        "a figure, a name, a date or an event, that any good report on it must state; then the "
        "number of the page it comes from (`pages` lists them). An empty fact stops."
    )
    while len(found.facts) < MOST:
        fact = input(f"\nFact {len(found.facts) + 1}: ").strip()
        if not fact:
            break
        page = input("From page number: ").strip()
        if not page.isdigit() or not 1 <= int(page) <= len(case.pages):
            print(f"  A page number from 1 to {len(case.pages)}; not added.")
            continue
        try:
            new = MustHaveFact(fact=fact, source=case.pages[int(page) - 1]["url"])
            found = MustHaveList.model_validate({**found.model_dump(), "facts": [*found.model_dump()["facts"], new]})
        except ValueError as exc:  # too short or long, or listed already: the list is as it was
            print(f"  Not added: {exc}")
    folder.mkdir(parents=True, exist_ok=True)
    path.write_text(found.model_dump_json(indent=2) + "\n")
    state = "measured from the next run" if len(found.facts) >= FEWEST else f"a draft until it has {FEWEST}"
    print(f"\nSaved {len(found.facts)} facts to {path} ({state}).")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["status", "pages", "add", "check"])
    parser.add_argument("case", nargs="?")
    parser.add_argument("--find", help="pages: only those mentioning this word")
    parser.add_argument("--folder", type=Path, default=FOLDER)
    parser.add_argument("--cases-dir", type=Path, default=CASES)
    args = parser.parse_args()
    if args.command == "status":
        _status(args.folder, args.cases_dir)
    elif args.command == "check":
        found = check(args.folder, args.cases_dir)
        print("\n".join(found) if found else "Every must-have list matches its case.")
        raise SystemExit(1 if any("draft" not in p for p in found) else 0)
    else:
        if not args.case:
            raise SystemExit(f"`{args.command}` needs a case name.")
        case = _case(args.case, args.cases_dir)
        if args.command == "pages":
            _pages(case, args.find)
        else:
            _add(case, args.folder)


if __name__ == "__main__":
    main()
