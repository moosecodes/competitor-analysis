"""Eval cases: a report's evidence (its sources' pages), saved as JSON in evals/cases/.

    uv run python -m evals.cases export <archive.sqlite3> <report id> [<report id> ...]

exports archived reports (made after passages were kept, app/archive.py) as cases. On the
server: docker exec compete-worker-1 python -m evals.cases export /data/archive/reports.sqlite3 42
then copy the files out (docker cp) into backend/evals/cases/.
"""

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from evals.replay import Page, ReplaySearch

CASES = Path(__file__).parent / "cases"


class Case(BaseModel):
    name: str
    company: str  # as the report named it
    website: str | None
    sector: str
    pages: list[dict[str, str]]  # title, url, text
    min_rivals: int = 2
    report_id: int | None = None  # the archived report it was exported from (app/archive.py)
    # The structured lookups' answers, by lookup (evals/lookups.py): saved with --record-lookups
    lookups: dict[str, dict[str, Any]] = {}

    def replay_pages(self) -> list[Page]:
        return [Page(p["title"], p["url"], p["text"]) for p in self.pages]

    def replay_search(self) -> "ReplaySearch":
        home = None
        if self.website:
            text = f"{self.company}. {self.sector}. This is the official website of {self.company}."
            home = Page(f"{self.company} (home page, replayed)", f"https://{self.website}/", text)
        return ReplaySearch(self.replay_pages(), home=home)


def save(case: Case, directory: Path = CASES) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / f"{case.name}.json"
    out.write_text(case.model_dump_json(indent=2) + "\n")
    return out


def load(directory: Path = CASES) -> list[Case]:
    return [Case.model_validate_json(f.read_text()) for f in sorted(directory.glob("*.json"))]


def export(archive: Path, report_id: int, directory: Path = CASES) -> Path:
    db = sqlite3.connect(f"file:{archive}?mode=ro", uri=True)
    try:
        row = db.execute("SELECT report_json FROM reports WHERE id = ?", (report_id,)).fetchone()
        passages = db.execute(
            "SELECT source_id, text FROM passages WHERE report_id = ? ORDER BY position", (report_id,)
        ).fetchall()
    finally:
        db.close()
    if not row:
        raise SystemExit(f"No report {report_id} in {archive}")
    if not passages:
        raise SystemExit(f"Report {report_id} was archived before passages were kept: pick a newer one")
    report = json.loads(row[0])
    by_id = {s["id"]: s for s in report["sources"]}
    texts: dict[int, list[str]] = {}
    for source_id, text in passages:
        texts.setdefault(int(source_id), []).append(text)
    case = Case(
        name=report["slug"],
        company=report["company"],
        website=report.get("website"),
        sector=report["sector"],
        report_id=report_id,
        pages=[
            {"title": by_id[s]["title"], "url": by_id[s]["url"], "text": "\n\n".join(t)}
            for s, t in sorted(texts.items())
            if s in by_id
        ],
    )
    return save(case, directory)


if __name__ == "__main__":
    if len(sys.argv) < 4 or sys.argv[1] != "export":
        raise SystemExit(__doc__)
    for rid in sys.argv[3:]:
        print(export(Path(sys.argv[2]), int(rid)))
