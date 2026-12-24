"""The permanent record of every report: an append-only SQLite database on disk.

Redis is a cache: reports expire after a week, and regenerating one replaces it. The
archive keeps every version ever finished, never changed or deleted, so they can be read
back in order later: how a company's scores, rivals or sources moved over time, which
models wrote what, and so on.

One row per finished run in `reports`, with the full report JSON (the source of truth for
any later analysis) and the fields most queries need. One row per company and dimension in
`scores`, for trends. `replaces_slug` links a run to the slug it replaced when a
regeneration came back under a new name, so a company's history can be followed across
renames. Nothing about who asked for a report is stored.

The worker writes it (app/worker.py) after saving each report to the cache, and on start
copies in whatever the cache holds that isn't archived yet. Writing never blocks or
fails a report: errors are logged. Set ARCHIVE_PATH to enable it (production:
/data/archive/reports.sqlite3, from /opt/compete/shared/data/archive on the droplet).

    python -m app.archive summary  [path]          # reports per company, oldest and newest
    python -m app.archive backup   <copy> [path]   # a consistent copy, safe while it's in use
"""

import asyncio
import json
import logging
import sqlite3
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from app.schemas import Report

log = logging.getLogger("compete.archive")

ARCHIVE_SCHEMA = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS reports (
    id               INTEGER PRIMARY KEY,
    slug             TEXT NOT NULL,     -- the report's address (/r/<slug>) when it was made
    company          TEXT NOT NULL,     -- the canonical name the model gave the company
    sector           TEXT NOT NULL,
    generated_at     TEXT NOT NULL,     -- ISO 8601, UTC
    model            TEXT NOT NULL,
    report_schema    INTEGER NOT NULL,  -- app.schemas.SCHEMA_VERSION of report_json
    rivals           INTEGER NOT NULL,
    sources          INTEGER NOT NULL,
    research_rounds  INTEGER NOT NULL,
    duration_seconds REAL NOT NULL,
    input_tokens     INTEGER NOT NULL,
    output_tokens    INTEGER NOT NULL,
    requested_as     TEXT,              -- the slug of what was typed, when known
    replaces_slug    TEXT,              -- the slug this run replaced under a new name, if any
    archived_at      TEXT NOT NULL,
    report_json      TEXT NOT NULL,     -- the full report, exactly as served
    UNIQUE (slug, generated_at)
);
CREATE INDEX IF NOT EXISTS reports_by_time ON reports (generated_at);
CREATE INDEX IF NOT EXISTS reports_by_company ON reports (company, generated_at);

CREATE TABLE IF NOT EXISTS scores (
    report_id  INTEGER NOT NULL REFERENCES reports (id),
    company    TEXT NOT NULL,
    is_target  INTEGER NOT NULL,        -- 1 for the company the report is about
    dimension  TEXT NOT NULL,
    score      INTEGER NOT NULL,        -- 1-10, relative to the companies in that report
    rationale  TEXT NOT NULL,
    PRIMARY KEY (report_id, company, dimension)
);
CREATE INDEX IF NOT EXISTS scores_by_company ON scores (company, dimension);

-- The passages a report was written from (from the sources it cites, numbered as it numbers
-- them): what questions about it are answered from (app/ask.py), and eval cases (evals/).
-- Reports archived before this table existed have none.
CREATE TABLE IF NOT EXISTS passages (
    report_id  INTEGER NOT NULL REFERENCES reports (id),
    position   INTEGER NOT NULL,
    source_id  INTEGER NOT NULL,
    text       TEXT NOT NULL,
    PRIMARY KEY (report_id, position)
);

-- Each passage's embedding, worked out the first time someone asks about the report.
CREATE TABLE IF NOT EXISTS passage_vectors (
    report_id  INTEGER NOT NULL REFERENCES reports (id),
    position   INTEGER NOT NULL,
    model      TEXT NOT NULL,
    vector     BLOB NOT NULL,             -- float32, little-endian
    PRIMARY KEY (report_id, position, model)
);
"""


@contextmanager
def _connect(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    try:
        db.execute("PRAGMA journal_mode=WAL")  # readers don't block the writer
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(SCHEMA)
        db.execute("INSERT OR IGNORE INTO meta VALUES ('schema', ?)", (str(ARCHIVE_SCHEMA),))
        db.commit()  # don't leave that insert's implicit transaction open (it would block a backup)
        yield db
    finally:
        db.close()


def _insert(db: sqlite3.Connection, report: Report, requested_as: str | None, replaces_slug: str | None) -> bool:
    """Adds one report version; False if it's already there (the same slug and time)."""
    generated = report.generated_at.astimezone(UTC).isoformat()
    with db:  # one transaction: the report and its scores, or neither
        cursor = db.execute(
            """INSERT OR IGNORE INTO reports (id, slug, company, sector, generated_at, model, report_schema, rivals,
                   sources, research_rounds, duration_seconds, input_tokens, output_tokens, requested_as,
                   replaces_slug, archived_at, report_json)
               VALUES (1 + MAX(COALESCE((SELECT MAX(id) FROM reports),0),
                    COALESCE((SELECT CAST(value AS INTEGER) FROM meta WHERE key='last_deleted_id'),0)),
                       ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                report.slug,
                report.company,
                report.sector,
                generated,
                report.stats.model,
                report.schema_version,
                sum(1 for c in report.companies if not c.is_target),
                len(report.sources),
                report.stats.research_rounds,
                report.stats.duration_seconds,
                report.stats.input_tokens,
                report.stats.output_tokens,
                requested_as,
                replaces_slug,
                datetime.now(UTC).isoformat(),
                report.model_dump_json(),
            ),
        )
        if cursor.rowcount == 0:
            return False
        report_id = cursor.lastrowid
        db.executemany(
            "INSERT OR IGNORE INTO passages VALUES (?, ?, ?, ?)",
            [(report_id, i, source, text) for i, (source, text) in enumerate(report._passages)],
        )
        db.executemany(
            "INSERT OR IGNORE INTO scores VALUES (?, ?, ?, ?, ?, ?)",
            [
                (report_id, c.name, int(c.is_target), s.dimension, s.score, s.rationale)
                for c in report.companies
                for s in c.scores
            ],
        )
    return True


class ReportArchive:
    """Writes are serialized within the process and run in a thread (sqlite3 blocks)."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._lock = asyncio.Lock()

    async def add(self, report: Report, requested_as: str | None = None, replaces_slug: str | None = None) -> bool:
        async with self._lock:
            return await asyncio.to_thread(self._add, report, requested_as, replaces_slug)

    def _add(self, report: Report, requested_as: str | None, replaces_slug: str | None) -> bool:
        with _connect(self.path) as db:
            return _insert(db, report, requested_as, replaces_slug)

    async def add_all(self, reports: list[Report]) -> int:
        """Archives the reports that aren't yet; returns how many were new."""
        async with self._lock:
            return await asyncio.to_thread(self._add_all, reports)

    def _add_all(self, reports: list[Report]) -> int:
        with _connect(self.path) as db:
            return sum(_insert(db, r, None, None) for r in reports)

    async def passages(self, report_id: int) -> list[tuple[int, str]]:
        """(source id, text) for each passage a version was written from; empty for older ones."""
        return await asyncio.to_thread(self._passages, report_id)

    def _passages(self, report_id: int) -> list[tuple[int, str]]:
        with _connect(self.path) as db:
            rows = db.execute(
                "SELECT source_id, text FROM passages WHERE report_id = ? ORDER BY position", (report_id,)
            ).fetchall()
        return [(int(s), str(t)) for s, t in rows]

    async def vectors(self, report_id: int, model: str) -> dict[int, bytes]:
        """Cached passage embeddings, by position."""
        return await asyncio.to_thread(self._vectors, report_id, model)

    def _vectors(self, report_id: int, model: str) -> dict[int, bytes]:
        with _connect(self.path) as db:
            rows = db.execute(
                "SELECT position, vector FROM passage_vectors WHERE report_id = ? AND model = ?", (report_id, model)
            ).fetchall()
        return {int(p): bytes(v) for p, v in rows}

    async def save_vectors(self, report_id: int, model: str, vectors: dict[int, bytes]) -> None:
        async with self._lock:
            await asyncio.to_thread(self._save_vectors, report_id, model, vectors)

    def _save_vectors(self, report_id: int, model: str, vectors: dict[int, bytes]) -> None:
        with _connect(self.path) as db, db:
            db.executemany(
                "INSERT OR IGNORE INTO passage_vectors VALUES (?, ?, ?, ?)",
                [(report_id, p, model, v) for p, v in vectors.items()],
            )

    async def delete(self, report_id: int) -> tuple[str, str] | None:
        """Deletes one version and everything kept with it (scores, passages, their embeddings),
        in one transaction. Returns its (slug, generated_at), or None if there's no such version.
        Copies in backups stay until those expire."""
        async with self._lock:
            return await asyncio.to_thread(self._delete, report_id)

    def _delete(self, report_id: int) -> tuple[str, str] | None:
        with _connect(self.path) as db, db:
            row = db.execute("SELECT slug, generated_at FROM reports WHERE id = ?", (report_id,)).fetchone()
            if row is None:
                return None
            for table in ("passage_vectors", "passages", "scores"):
                db.execute(f"DELETE FROM {table} WHERE report_id = ?", (report_id,))  # the three table names are fixed
            # Legacy tables have no AUTOINCREMENT. Keep the high-water mark across deletions.
            db.execute(
                """INSERT INTO meta(key,value) VALUES ('last_deleted_id', ?)
                ON CONFLICT(key) DO UPDATE SET value=MAX(CAST(value AS INTEGER), ?)""",
                (report_id, report_id),
            )
            db.execute("DELETE FROM reports WHERE id = ?", (report_id,))
            return str(row[0]), str(row[1])

    async def version_id(self, report: Report) -> int | None:
        """The archive's id for this version of a report (its slug and generation time)."""
        return await asyncio.to_thread(self._version_ids, [report])

    async def version_ids(self, reports: list[Report]) -> dict[tuple[str, str], int]:
        """Ids for several versions at once, keyed by (slug, ISO generation time)."""
        return await asyncio.to_thread(self._version_id_map, reports)

    def _version_ids(self, reports: list[Report]) -> int | None:
        found = self._version_id_map(reports)
        return next(iter(found.values()), None)

    def _version_id_map(self, reports: list[Report]) -> dict[tuple[str, str], int]:
        out: dict[tuple[str, str], int] = {}
        with _connect(self.path) as db:
            for r in reports:
                key = (r.slug, r.generated_at.astimezone(UTC).isoformat())
                row = db.execute("SELECT id FROM reports WHERE slug = ? AND generated_at = ?", key).fetchone()
                if row:
                    out[key] = int(row[0])
        return out

    def count(self) -> int:
        with _connect(self.path) as db:
            return int(db.execute("SELECT count(*) FROM reports").fetchone()[0])

    def history(self, company: str) -> list[Report]:
        """Every archived version of a company's report, oldest first."""
        with _connect(self.path) as db:
            rows = db.execute(
                "SELECT report_json FROM reports WHERE company = ? ORDER BY generated_at", (company,)
            ).fetchall()
        return [Report.model_validate_json(row[0]) for row in rows]


# ------------------------------------------------------------------ reading it back
# For the report history: the admin's (every version, app/archive_api.py) and each user's
# (only the versions their account had, app/history_api.py: `allowed`). The archive is small
# (one row per report version), so grouping happens in Python.


def _target_scores(report: Report) -> dict[str, int]:
    target = next((c for c in report.companies if c.is_target), None)
    return {s.dimension: s.score for s in target.scores} if target else {}


def _average(scores: dict[str, int]) -> float | None:
    return round(sum(scores.values()) / len(scores), 2) if scores else None


def _lineages(rows: list[tuple[int, str, str, str | None]]) -> dict[int, str]:
    """Groups report versions into companies: versions at the same slug, versions linked by a
    rename (replaces_slug), and versions with the same company name are one company. Returns
    each version's group key: the slug of the group's newest version (its current address)."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        parent[find(a)] = find(b)

    for _id, slug, company, replaces in rows:
        union(f"slug:{slug}", f"name:{company}")
        if replaces:
            union(f"slug:{replaces}", f"slug:{slug}")
    newest: dict[str, str] = {}
    for _id, slug, _company, _replaces in rows:  # rows come oldest first
        newest[find(f"slug:{slug}")] = slug
    return {row[0]: newest[find(f"slug:{row[1]}")] for row in rows}


class ArchiveReader:
    """Read-only questions about the archive, run in a thread."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def _rows(self, db: sqlite3.Connection) -> list[tuple[int, str, str, str | None]]:
        return db.execute("SELECT id, slug, company, replaces_slug FROM reports ORDER BY generated_at, id").fetchall()

    def companies(self, allowed: set[int] | None = None) -> list[dict[str, object]]:
        """Every company with archived reports, most recently updated first. With `allowed`, only
        those versions count, and each company is keyed by the slug of its newest allowed one."""
        with _connect(self.path) as db:
            groups = _lineages(self._rows(db))
            rows = db.execute(
                "SELECT id, company, sector, generated_at, report_json FROM reports ORDER BY generated_at, id"
            ).fetchall()
        by_key: dict[str, dict[str, object]] = {}
        for report_id, company, sector, generated_at, raw in rows:
            if allowed is not None and report_id not in allowed:
                continue
            entry = by_key.setdefault(
                groups[report_id], {"key": groups[report_id], "versions": 0, "first": generated_at}
            )
            if allowed is not None:  # don't name versions this account never had
                entry["key"] = _slug_of(raw)
            scores = _target_scores(Report.model_validate_json(raw))
            entry.update(
                company=company, sector=sector, last=generated_at, latest_id=report_id, latest_average=_average(scores)
            )
            entry["versions"] = int(str(entry["versions"])) + 1
        return sorted(by_key.values(), key=lambda e: str(e["last"]), reverse=True)

    def history(self, key: str, allowed: set[int] | None = None) -> dict[str, object] | None:
        """One company's versions, oldest first, with what changed between them; None if unknown
        (or, with `allowed`, if none of its versions are). `key` may be any slug it has had."""
        with _connect(self.path) as db:
            groups = _lineages(self._rows(db))
            wanted = groups_for(groups, key, db)
            if allowed is not None:
                wanted = [i for i in wanted if i in allowed]
            if not wanted:
                return None
            marks = ",".join("?" * len(wanted))
            rows = db.execute(
                f"SELECT id, report_json FROM reports WHERE id IN ({marks}) ORDER BY generated_at, id", wanted
            ).fetchall()
        versions = []
        for report_id, raw in rows:
            report = Report.model_validate_json(raw)
            scores = _target_scores(report)
            versions.append(
                {
                    "id": report_id,
                    "slug": report.slug,
                    "company": report.company,
                    "generated_at": report.generated_at.isoformat(),
                    "model": report.stats.model,
                    "headline": report.headline,
                    "sources": len(report.sources),
                    "research_rounds": report.stats.research_rounds,
                    "duration_seconds": report.stats.duration_seconds,
                    "scores": scores,
                    "average": _average(scores),
                    "rivals": [
                        {"name": c.name, "average": _average({s.dimension: s.score for s in c.scores})}
                        for c in report.companies
                        if not c.is_target
                    ],
                }
            )
        latest = versions[-1]
        return {
            "key": groups[int(str(latest["id"]))] if allowed is None else latest["slug"],
            "company": latest["company"],
            "sector": Report.model_validate_json(rows[-1][1]).sector,
            "versions": versions,
        }

    def version_id(self, report: Report) -> int | None:
        """The archive's id for this version of a report, if it's archived."""
        with _connect(self.path) as db:
            row = db.execute(
                "SELECT id FROM reports WHERE slug = ? AND generated_at = ?",
                (report.slug, report.generated_at.astimezone(UTC).isoformat()),
            ).fetchone()
        return int(row[0]) if row else None

    def report(self, report_id: int) -> Report | None:
        with _connect(self.path) as db:
            row = db.execute("SELECT report_json FROM reports WHERE id = ?", (report_id,)).fetchone()
        return Report.model_validate_json(row[0]) if row else None


def _slug_of(raw: str) -> str:
    return str(json.loads(raw)["slug"])


def groups_for(groups: dict[int, str], key: str, db: sqlite3.Connection) -> list[int]:
    """The version ids of the company `key` names: its group key, or any slug it has had."""
    group = key if key in groups.values() else None
    if group is None:
        row = db.execute("SELECT id FROM reports WHERE slug = ? OR replaces_slug = ? LIMIT 1", (key, key)).fetchone()
        group = groups.get(row[0]) if row else None
    return [report_id for report_id, g in groups.items() if g == group] if group else []


async def archive_safely(archive: ReportArchive | None, report: Report, **links: str | None) -> int | None:
    """For the worker: archive, but never let a failure touch the report. Returns the
    version's archive id (None when there's no archive or it failed)."""
    if archive is None:
        return None
    try:
        await archive.add(report, links.get("requested_as"), links.get("replaces_slug"))
        return await archive.version_id(report)
    except Exception:
        log.exception("Couldn't archive report %s (%s)", report.slug, report.generated_at.isoformat())
        return None


def summary(path: Path) -> str:
    with _connect(path) as db:
        rows = db.execute(
            """SELECT company, count(*), min(generated_at), max(generated_at) FROM reports
               GROUP BY company ORDER BY count(*) DESC, company"""
        ).fetchall()
        total = db.execute("SELECT count(*) FROM reports").fetchone()[0]
    lines = [f"{total} archived reports, {len(rows)} companies"]
    lines += [f"  {n:>3}  {company}  ({first[:10]} to {last[:10]})" for company, n, first, last in rows]
    return "\n".join(lines)


def backup(path: Path, copy: Path) -> None:
    """A consistent copy of the archive, even while the worker is writing to it."""
    from contextlib import closing

    with _connect(path) as db, closing(sqlite3.connect(copy)) as target:
        db.backup(target)


if __name__ == "__main__":  # pragma: no cover - operator commands
    import os

    command, args = (sys.argv[1] if len(sys.argv) > 1 else ""), sys.argv[2:]
    default = os.environ.get("ARCHIVE_PATH", "reports-archive.sqlite3")
    if command == "summary":
        print(summary(Path(args[0] if args else default)))
    elif command == "backup" and args:
        backup(Path(args[1] if len(args) > 1 else default), Path(args[0]))
        print(f"Wrote {args[0]}")
    else:
        print(__doc__.split("\n\n")[-1] if __doc__ else "")
        sys.exit(2)
