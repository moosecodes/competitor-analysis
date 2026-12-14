"""Every claim of an eval run, with its lineage and verdicts (evals/run.py claim_records), one
gzipped JSON Lines file per run. What the paired comparison (evals/compare.py), re-judging
(evals/rejudge.py), the hand-labelling export (evals/labels.py) and the error analysis read.

  evals/history/claims/<run>.jsonl.gz   in the repo: every run's claims, kept with the history
  <archive folder>/eval-runs/           on the server: written by each eval run, exported with
                                        Server tasks → Export results history, and merged into
                                        the repo by `make results`

A run is named by its time (`at`), as in runs.jsonl.
"""

import gzip
import json
from pathlib import Path
from typing import Any

CLAIMS = Path(__file__).parent / "history" / "claims"
SERVER_DIR = "eval-runs"  # next to the archive, like eval-cases/


def stem(at: str) -> str:
    """A run's time as a file name: 2026-12-13T10:00:00.123+00:00 -> 2026-12-13T10-00-00Z."""
    return at[:19].replace(":", "-") + "Z"


def save(at: str, records: list[dict[str, Any]], directory: Path = CLAIMS) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    out = directory / f"{stem(at)}.jsonl.gz"
    body = "".join(json.dumps({"run": at, **r}, ensure_ascii=False) + "\n" for r in records)
    out.write_bytes(gzip.compress(body.encode(), mtime=0))  # mtime 0: the same claims, the same bytes
    return out


def load(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in gzip.decompress(path.read_bytes()).decode().splitlines() if line.strip()]


def find(at: str, directory: Path = CLAIMS) -> Path | None:
    path = directory / f"{stem(at)}.jsonl.gz"
    return path if path.exists() else None


def for_runs(ats: list[str], directory: Path = CLAIMS) -> list[dict[str, Any]]:
    """The claims of several runs together; a run without a claims file is an error, not a gap."""
    out: list[dict[str, Any]] = []
    for at in ats:
        path = find(at, directory)
        if path is None:
            raise FileNotFoundError(f"No claims recorded for the run of {at} (in {directory}).")
        out += load(path)
    return out
