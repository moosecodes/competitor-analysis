"""The signals' SQLite file (settings.signals_db): written by the signals worker and the
tracking API, read by the feed.

  companies      one row per tracked company, shared by every account that tracks it (so ten
                 accounts tracking Tesla cost one check): its probes, and when they were found
  subscriptions  who tracks what
  checks         the schedule: per company and source, when it's next due and its last error
  snapshots      each probe's data, stored only when it changed (the last one is the baseline)
  signals        what changed, once each (fingerprint), with its significance from the rules

Calls run in a thread (sqlite3 blocks), each on its own connection, in WAL mode so the API
reads while the worker writes.
"""

import asyncio
import hashlib
import json
import sqlite3
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel

T = TypeVar("T")

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    key TEXT PRIMARY KEY, name TEXT NOT NULL, website TEXT, probes TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL, discovered_at TEXT
);
CREATE TABLE IF NOT EXISTS subscriptions (
    account TEXT NOT NULL, company_key TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (account, company_key)
);
CREATE INDEX IF NOT EXISTS subscriptions_company ON subscriptions (company_key);
CREATE TABLE IF NOT EXISTS checks (
    company_key TEXT NOT NULL, source TEXT NOT NULL, next_at TEXT NOT NULL, last_at TEXT, last_error TEXT,
    PRIMARY KEY (company_key, source)
);
CREATE TABLE IF NOT EXISTS snapshots (
    id INTEGER PRIMARY KEY, company_key TEXT NOT NULL, probe TEXT NOT NULL, taken_at TEXT NOT NULL,
    data TEXT NOT NULL, hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS snapshots_probe ON snapshots (company_key, probe, id);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY, company_key TEXT NOT NULL, source TEXT NOT NULL, kind TEXT NOT NULL,
    fingerprint TEXT NOT NULL UNIQUE, title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
    evidence_url TEXT, score INTEGER NOT NULL, category TEXT NOT NULL,
    occurred_at TEXT, detected_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS signals_company ON signals (company_key, id);
CREATE TABLE IF NOT EXISTS signal_vectors (signal_id INTEGER PRIMARY KEY, vector TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alert_prefs (
    account TEXT PRIMARY KEY, digest TEXT NOT NULL DEFAULT 'weekly', slack_min_score INTEGER NOT NULL DEFAULT 4,
    last_digest_at TEXT
);
CREATE TABLE IF NOT EXISTS deliveries (
    account TEXT NOT NULL, signal_id INTEGER NOT NULL, channel TEXT NOT NULL, sent_at TEXT NOT NULL,
    PRIMARY KEY (account, signal_id, channel)
);
"""

# Columns added after stage 1 (docs/PLAN-signals-stage2.md): added to an existing file when missing.
COLUMNS = {
    "companies": {"report_slug": "TEXT"},
    "signals": {"rule_score": "INTEGER", "why": "TEXT", "triaged_at": "TEXT", "model": "TEXT", "also": "TEXT"},
}
SYSTEM = "system:"  # accounts that aren't people (the demo feed's): never alerted

SNAPSHOT_DAYS = 180  # older snapshots are pruned (each probe keeps its last one)
ORPHAN_DAYS = 90  # a company no one tracks any more is dropped after this long


class Probe(BaseModel):
    """One lookup with fixed arguments: filings of CIK 1318605, the Greenhouse board "tesla"…"""

    source: str  # filings | jobs | apps | github | news | pricing | research
    arg: str
    label: str  # what the user sees: "SEC: TESLA, INC. (CIK 1318605)"

    @property
    def key(self) -> str:
        return f"{self.source}:{self.arg}"


class Company(BaseModel):
    key: str
    name: str
    website: str | None
    probes: list[Probe]
    created_at: datetime
    discovered_at: datetime | None = None
    report_slug: str | None = None  # the report it was tracked from (triage reads it for context)


class Check(BaseModel):
    source: str
    next_at: datetime
    last_at: datetime | None
    last_error: str | None


class Event(BaseModel):
    """A change a rule found (app/signals/rules.py), before it's stored as a signal."""

    source: str
    kind: str  # e.g. "8-K", "jobs.total", "app.version"
    subject: str  # what makes it this event and no other: an accession number, an app version…
    title: str
    detail: str = ""
    evidence_url: str | None = None
    score: int  # 1 (trivia) to 5 (act on it)
    category: str  # pricing | product | hiring | leadership | financial | legal | partnership | news | other
    occurred_at: str | None = None  # the day it happened, when the source says (2026-12-02)


class Signal(Event):
    id: int
    company_key: str
    company: str
    detected_at: datetime
    rule_score: int | None = None  # the rules' score, when triage refined it
    why: str | None = None  # why it matters, from triage (app/signals/triage.py)
    also: list[dict[str, str]] = []  # the same story from other outlets: {url, outlet}


class AlertPrefs(BaseModel):
    digest: Literal["weekly", "daily", "off"] = "weekly"
    slack_min_score: Literal[0, 3, 4, 5] = 4  # 0: no Slack alerts


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def _dt(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


class SignalStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._ready = False

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        if not self._ready:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
            for table, columns in COLUMNS.items():
                have = {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}
                for column, kind in columns.items():
                    if column not in have:
                        db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            db.commit()
            self._ready = True
        return db

    async def _run(self, work: Callable[[sqlite3.Connection], T]) -> T:
        def go() -> T:
            db = self._connect()
            try:
                with db:
                    return work(db)
            finally:
                db.close()

        return await asyncio.to_thread(go)

    # ------------------------------------------------------------------ companies
    async def company(self, key: str) -> Company | None:
        def work(db: sqlite3.Connection) -> Company | None:
            row = db.execute("SELECT * FROM companies WHERE key = ?", (key,)).fetchone()
            return _company(row) if row else None

        return await self._run(work)

    async def companies(self, keys: Iterable[str]) -> list[Company]:
        wanted = list(dict.fromkeys(keys))

        def work(db: sqlite3.Connection) -> list[Company]:
            if not wanted:
                return []
            marks = ",".join("?" * len(wanted))
            rows = db.execute(f"SELECT * FROM companies WHERE key IN ({marks})", wanted).fetchall()
            found = {r["key"]: _company(r) for r in rows}
            return [found[k] for k in wanted if k in found]

        return await self._run(work)

    async def add_company(
        self, key: str, name: str, website: str | None, probes: list[Probe], report_slug: str | None = None
    ) -> Company:
        """Adds the company, or adds probes it didn't have; every probe's source is due now."""

        def work(db: sqlite3.Connection) -> Company:
            row = db.execute("SELECT * FROM companies WHERE key = ?", (key,)).fetchone()
            kept = _company(row).probes if row else []
            merged = _merge(kept, probes)
            stamp = now_iso()
            if row:
                db.execute(
                    "UPDATE companies SET probes = ?, website = COALESCE(website, ?), "
                    "report_slug = COALESCE(?, report_slug) WHERE key = ?",
                    (_probes_json(merged), website, report_slug, key),
                )
            else:
                db.execute(
                    "INSERT INTO companies (key, name, website, probes, created_at, report_slug) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (key, name, website, _probes_json(merged), stamp, report_slug),
                )
            _schedule(db, key, merged, stamp)
            return _company(db.execute("SELECT * FROM companies WHERE key = ?", (key,)).fetchone())

        return await self._run(work)

    async def set_discovered(self, key: str, probes: list[Probe]) -> Company | None:
        """The probes after discovery (app/signals/probes.py), and that it ran."""

        def work(db: sqlite3.Connection) -> Company | None:
            stamp = now_iso()
            db.execute(
                "UPDATE companies SET probes = ?, discovered_at = ? WHERE key = ?", (_probes_json(probes), stamp, key)
            )
            _schedule(db, key, probes, stamp)
            row = db.execute("SELECT * FROM companies WHERE key = ?", (key,)).fetchone()
            return _company(row) if row else None

        return await self._run(work)

    # ------------------------------------------------------------------ subscriptions
    async def subscribe(self, account: str, key: str) -> None:
        await self._run(
            lambda db: db.execute(
                "INSERT OR IGNORE INTO subscriptions (account, company_key, created_at) VALUES (?, ?, ?)",
                (account, key, now_iso()),
            )
        )

    async def unsubscribe(self, account: str, key: str) -> bool:
        def work(db: sqlite3.Connection) -> bool:
            gone = db.execute("DELETE FROM subscriptions WHERE account = ? AND company_key = ?", (account, key))
            return gone.rowcount > 0

        return await self._run(work)

    async def tracked_by(self, accounts: Iterable[str]) -> dict[str, datetime]:
        """The companies these accounts track (a team's together), with when each was first tracked."""
        who = list(dict.fromkeys(accounts))

        def work(db: sqlite3.Connection) -> dict[str, datetime]:
            if not who:
                return {}
            marks = ",".join("?" * len(who))
            rows = db.execute(
                f"SELECT company_key, MIN(created_at) AS since FROM subscriptions WHERE account IN ({marks}) "
                "GROUP BY company_key ORDER BY since",
                who,
            ).fetchall()
            return {r["company_key"]: datetime.fromisoformat(r["since"]) for r in rows}

        return await self._run(work)

    async def is_tracked(self, key: str) -> bool:
        return await self._run(
            lambda db: (
                db.execute("SELECT 1 FROM subscriptions WHERE company_key = ? LIMIT 1", (key,)).fetchone() is not None
            )
        )

    # ------------------------------------------------------------------ the schedule
    async def due_companies(self, now: datetime, limit: int) -> list[str]:
        """Tracked companies with a source due, longest overdue first."""
        return await self._run(
            lambda db: [
                r["company_key"]
                for r in db.execute(
                    "SELECT c.company_key, MIN(c.next_at) AS due FROM checks c "
                    "WHERE c.next_at <= ? AND EXISTS "
                    "(SELECT 1 FROM subscriptions s WHERE s.company_key = c.company_key) "
                    "GROUP BY c.company_key ORDER BY due LIMIT ?",
                    (now.isoformat(), limit),
                ).fetchall()
            ]
        )

    async def due_sources(self, key: str, now: datetime) -> list[str]:
        return await self._run(
            lambda db: [
                r["source"]
                for r in db.execute(
                    "SELECT source FROM checks WHERE company_key = ? AND next_at <= ? ORDER BY source",
                    (key, now.isoformat()),
                ).fetchall()
            ]
        )

    async def checks(self, key: str) -> list[Check]:
        return await self._run(
            lambda db: [
                Check(
                    source=r["source"],
                    next_at=datetime.fromisoformat(r["next_at"]),
                    last_at=_dt(r["last_at"]),
                    last_error=r["last_error"],
                )
                for r in db.execute("SELECT * FROM checks WHERE company_key = ? ORDER BY source", (key,)).fetchall()
            ]
        )

    async def mark_checked(self, key: str, source: str, next_at: datetime, error: str | None = None) -> None:
        await self._run(
            lambda db: db.execute(
                "UPDATE checks SET next_at = ?, last_at = ?, last_error = ? WHERE company_key = ? AND source = ?",
                (next_at.isoformat(), now_iso(), error, key, source),
            )
        )

    # ------------------------------------------------------------------ snapshots
    async def last_snapshot(self, key: str, probe: str) -> dict[str, Any] | None:
        def work(db: sqlite3.Connection) -> dict[str, Any] | None:
            row = db.execute(
                "SELECT data FROM snapshots WHERE company_key = ? AND probe = ? ORDER BY id DESC LIMIT 1", (key, probe)
            ).fetchone()
            return json.loads(row["data"]) if row else None

        return await self._run(work)

    async def save_snapshot(self, key: str, probe: str, data: dict[str, Any]) -> bool:
        """Stores it if it differs from the last one; returns whether it did."""
        text = json.dumps(data, sort_keys=True)
        digest = hashlib.sha256(text.encode()).hexdigest()

        def work(db: sqlite3.Connection) -> bool:
            row = db.execute(
                "SELECT hash FROM snapshots WHERE company_key = ? AND probe = ? ORDER BY id DESC LIMIT 1", (key, probe)
            ).fetchone()
            if row and row["hash"] == digest:
                return False
            db.execute(
                "INSERT INTO snapshots (company_key, probe, taken_at, data, hash) VALUES (?, ?, ?, ?, ?)",
                (key, probe, now_iso(), text, digest),
            )
            return True

        return await self._run(work)

    # ------------------------------------------------------------------ signals
    async def add_signals(self, key: str, events: list[Event]) -> list[int]:
        """Stores the events not seen before (by fingerprint); returns the new signals' ids."""

        def work(db: sqlite3.Connection) -> list[int]:
            added: list[int] = []
            for e in events:
                cursor = db.execute(
                    "INSERT OR IGNORE INTO signals (company_key, source, kind, fingerprint, title, detail, "
                    "evidence_url, score, category, occurred_at, detected_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        e.source,
                        e.kind,
                        f"{key}|{e.source}|{e.kind}|{e.subject}",
                        e.title,
                        e.detail,
                        e.evidence_url,
                        max(1, min(5, e.score)),
                        e.category,
                        e.occurred_at,
                        now_iso(),
                    ),
                )
                if cursor.rowcount and cursor.lastrowid:
                    added.append(cursor.lastrowid)
            return added

        return await self._run(work)

    async def feed(
        self,
        keys: Iterable[str],
        *,
        min_score: int = 1,
        before: int | None = None,
        limit: int = 50,
    ) -> list[Signal]:
        """Signals of these companies, newest first; `before`: older than that signal id."""
        wanted = list(dict.fromkeys(keys))

        def work(db: sqlite3.Connection) -> list[Signal]:
            if not wanted:
                return []
            marks = ",".join("?" * len(wanted))
            rows = db.execute(
                f"{_SELECT} WHERE s.company_key IN ({marks}) AND s.score >= ? AND s.id < ? "
                "ORDER BY COALESCE(s.occurred_at, substr(s.detected_at, 1, 10)) DESC, s.id DESC LIMIT ?",
                [*wanted, min_score, before or 2**62, limit],
            ).fetchall()
            return [_signal(r) for r in rows]

        return await self._run(work)

    async def signals(self, ids: Iterable[int]) -> list[Signal]:
        wanted = list(dict.fromkeys(ids))

        def work(db: sqlite3.Connection) -> list[Signal]:
            if not wanted:
                return []
            marks = ",".join("?" * len(wanted))
            rows = db.execute(f"{_SELECT} WHERE s.id IN ({marks}) ORDER BY s.id", wanted).fetchall()
            return [_signal(r) for r in rows]

        return await self._run(work)

    async def untriaged(self, key: str, since: datetime, limit: int = 20) -> list[Signal]:
        """Signals worth triage (scored 2 and up) that haven't had it, newest first."""
        return await self._run(
            lambda db: [
                _signal(r)
                for r in db.execute(
                    f"{_SELECT} WHERE s.company_key = ? AND s.triaged_at IS NULL AND s.score >= 2 "
                    "AND s.detected_at >= ? ORDER BY s.id DESC LIMIT ?",
                    (key, since.isoformat(), limit),
                ).fetchall()
            ]
        )

    async def set_triage(
        self, signal_id: int, score: int | None, category: str | None, why: str | None, model: str
    ) -> None:
        """Triage's verdict (None: it gave none, the rules' score stands); the rules' score is kept."""

        def work(db: sqlite3.Connection) -> None:
            db.execute(
                "UPDATE signals SET rule_score = COALESCE(rule_score, score), score = COALESCE(?, score), "
                "category = COALESCE(?, category), why = ?, model = ?, triaged_at = ? WHERE id = ?",
                (score, category, why, model, now_iso(), signal_id),
            )

        await self._run(work)

    async def subscribers(self, key: str) -> list[str]:
        """The people tracking a company (not system accounts)."""
        return await self._run(
            lambda db: [
                r["account"]
                for r in db.execute(
                    "SELECT account FROM subscriptions WHERE company_key = ? AND account NOT LIKE ? ORDER BY account",
                    (key, f"{SYSTEM}%"),
                ).fetchall()
            ]
        )

    async def people(self) -> list[str]:
        """Everyone tracking something (not system accounts): the digest's candidates."""
        return await self._run(
            lambda db: [
                r["account"]
                for r in db.execute(
                    "SELECT DISTINCT account FROM subscriptions WHERE account NOT LIKE ? ORDER BY account",
                    (f"{SYSTEM}%",),
                ).fetchall()
            ]
        )

    # ------------------------------------------------------------------ news stories
    async def recent_news(self, key: str, since: datetime) -> list[tuple[int, list[float]]]:
        """The company's news signals since `since` with their title vectors (app/signals/stories.py)."""
        return await self._run(
            lambda db: [
                (r["id"], json.loads(r["vector"]))
                for r in db.execute(
                    "SELECT s.id, v.vector FROM signals s JOIN signal_vectors v ON v.signal_id = s.id "
                    "WHERE s.company_key = ? AND s.source = 'news' AND s.detected_at >= ? ORDER BY s.id",
                    (key, since.isoformat()),
                ).fetchall()
            ]
        )

    async def save_vector(self, signal_id: int, vector: list[float]) -> None:
        await self._run(
            lambda db: db.execute(
                "INSERT OR REPLACE INTO signal_vectors (signal_id, vector) VALUES (?, ?)",
                (signal_id, json.dumps([round(x, 5) for x in vector])),
            )
        )

    async def add_outlet(self, signal_id: int, url: str, outlet: str, bump_at: int) -> None:
        """The same story from another outlet: added to the signal's `also`, and when it reaches
        `bump_at` outlets in all, one step more significant (once)."""

        def work(db: sqlite3.Connection) -> None:
            row = db.execute("SELECT also, evidence_url, score FROM signals WHERE id = ?", (signal_id,)).fetchone()
            if row is None:
                return
            also = json.loads(row["also"]) if row["also"] else []
            if url == row["evidence_url"] or any(a["url"] == url for a in also):
                return
            also.append({"url": url, "outlet": outlet})
            score = row["score"] + 1 if len(also) + 1 == bump_at else row["score"]
            db.execute(
                "UPDATE signals SET also = ?, score = MIN(5, ?) WHERE id = ?", (json.dumps(also), score, signal_id)
            )

        await self._run(work)

    async def recent_signals(self, keys: Iterable[str], since: datetime, min_score: int, limit: int) -> list[Signal]:
        """These companies' signals detected since `since`, newest first (a report's Recent Signals)."""
        wanted = list(dict.fromkeys(keys))

        def work(db: sqlite3.Connection) -> list[Signal]:
            if not wanted:
                return []
            marks = ",".join("?" * len(wanted))
            rows = db.execute(
                f"{_SELECT} WHERE s.company_key IN ({marks}) AND s.score >= ? AND s.detected_at >= ? "
                "ORDER BY COALESCE(s.occurred_at, substr(s.detected_at, 1, 10)) DESC, s.id DESC LIMIT ?",
                [*wanted, min_score, since.isoformat(), limit],
            ).fetchall()
            return [_signal(r) for r in rows]

        return await self._run(work)

    # ------------------------------------------------------------------ alerts
    async def prefs(self, account: str) -> tuple[AlertPrefs, datetime | None]:
        """The account's alert settings (the defaults if it never chose), and when its last digest went."""

        def work(db: sqlite3.Connection) -> tuple[AlertPrefs, datetime | None]:
            row = db.execute("SELECT * FROM alert_prefs WHERE account = ?", (account,)).fetchone()
            if row is None:
                return AlertPrefs(), None
            return AlertPrefs(digest=row["digest"], slack_min_score=row["slack_min_score"]), _dt(row["last_digest_at"])

        return await self._run(work)

    async def set_prefs(self, account: str, prefs: AlertPrefs) -> None:
        await self._run(
            lambda db: db.execute(
                "INSERT INTO alert_prefs (account, digest, slack_min_score) VALUES (?, ?, ?) "
                "ON CONFLICT(account) DO UPDATE SET digest = excluded.digest, "
                "slack_min_score = excluded.slack_min_score",
                (account, prefs.digest, prefs.slack_min_score),
            )
        )

    async def digest_sent(self, account: str, at: datetime) -> None:
        await self._run(
            lambda db: db.execute(
                "INSERT INTO alert_prefs (account, last_digest_at) VALUES (?, ?) "
                "ON CONFLICT(account) DO UPDATE SET last_digest_at = excluded.last_digest_at",
                (account, at.isoformat()),
            )
        )

    async def claim(self, account: str, ids: Iterable[int], channel: str) -> list[int]:
        """Marks these signals as sent to the account on a channel; returns the ones not sent
        before (so a retried job, or a digest after a Slack alert, never sends one twice)."""
        wanted = list(dict.fromkeys(ids))

        def work(db: sqlite3.Connection) -> list[int]:
            stamp = now_iso()
            fresh = []
            for signal_id in wanted:
                cursor = db.execute(
                    "INSERT OR IGNORE INTO deliveries (account, signal_id, channel, sent_at) VALUES (?, ?, ?, ?)",
                    (account, signal_id, channel, stamp),
                )
                if cursor.rowcount:
                    fresh.append(signal_id)
            return fresh

        return await self._run(work)

    async def release(self, account: str, ids: list[int], channel: str) -> None:
        """Un-claims signals whose sending failed, so they go next time."""

        def work(db: sqlite3.Connection) -> None:
            for signal_id in ids:
                db.execute(
                    "DELETE FROM deliveries WHERE account = ? AND signal_id = ? AND channel = ?",
                    (account, signal_id, channel),
                )

        await self._run(work)

    async def undelivered(
        self, account: str, keys: Iterable[str], channel: str, min_score: int, since: datetime
    ) -> list[Signal]:
        """These companies' signals since `since`, scored `min_score` and up, not yet sent on `channel`."""
        wanted = list(dict.fromkeys(keys))

        def work(db: sqlite3.Connection) -> list[Signal]:
            if not wanted:
                return []
            marks = ",".join("?" * len(wanted))
            rows = db.execute(
                f"{_SELECT} WHERE s.company_key IN ({marks}) AND s.score >= ? AND s.detected_at >= ? "
                "AND NOT EXISTS (SELECT 1 FROM deliveries d "
                "WHERE d.account = ? AND d.signal_id = s.id AND d.channel = ?) "
                "ORDER BY s.score DESC, s.id DESC",
                [*wanted, min_score, since.isoformat(), account, channel],
            ).fetchall()
            return [_signal(r) for r in rows]

        return await self._run(work)

    # ------------------------------------------------------------------ housekeeping
    async def prune(self, now: datetime | None = None) -> dict[str, int]:
        """Old snapshots (each probe keeps its last), and companies no one has tracked for a while."""
        now = now or datetime.now(UTC)
        snapshot_cutoff = (now - timedelta(days=SNAPSHOT_DAYS)).isoformat()
        orphan_cutoff = (now - timedelta(days=ORPHAN_DAYS)).isoformat()

        def work(db: sqlite3.Connection) -> dict[str, int]:
            snapshots = db.execute(
                "DELETE FROM snapshots WHERE taken_at < ? AND id NOT IN "
                "(SELECT MAX(id) FROM snapshots GROUP BY company_key, probe)",
                (snapshot_cutoff,),
            ).rowcount
            orphans = [
                r["key"]
                for r in db.execute(
                    "SELECT key FROM companies c WHERE created_at < ? AND NOT EXISTS "
                    "(SELECT 1 FROM subscriptions s WHERE s.company_key = c.key) "
                    "AND NOT EXISTS (SELECT 1 FROM checks k WHERE k.company_key = c.key AND k.last_at >= ?)",
                    (orphan_cutoff, orphan_cutoff),
                ).fetchall()
            ]
            for key in orphans:
                ids = "SELECT id FROM signals WHERE company_key = ?"
                db.execute(f"DELETE FROM signal_vectors WHERE signal_id IN ({ids})", (key,))
                db.execute(f"DELETE FROM deliveries WHERE signal_id IN ({ids})", (key,))
                for table in ("signals", "snapshots", "checks"):
                    db.execute(f"DELETE FROM {table} WHERE company_key = ?", (key,))
                db.execute("DELETE FROM companies WHERE key = ?", (key,))
            return {"snapshots": snapshots, "companies": len(orphans)}

        return await self._run(work)


def _company(row: sqlite3.Row) -> Company:
    return Company(
        key=row["key"],
        name=row["name"],
        website=row["website"],
        probes=[Probe.model_validate(p) for p in json.loads(row["probes"])],
        created_at=datetime.fromisoformat(row["created_at"]),
        discovered_at=_dt(row["discovered_at"]),
        report_slug=row["report_slug"],
    )


_SELECT = "SELECT s.*, c.name AS company FROM signals s JOIN companies c ON c.key = s.company_key"


def _signal(r: sqlite3.Row) -> Signal:
    return Signal(
        id=r["id"],
        company_key=r["company_key"],
        company=r["company"],
        source=r["source"],
        kind=r["kind"],
        subject=r["fingerprint"].rsplit("|", 1)[-1],
        title=r["title"],
        detail=r["detail"],
        evidence_url=r["evidence_url"],
        score=r["score"],
        category=r["category"],
        occurred_at=r["occurred_at"],
        detected_at=datetime.fromisoformat(r["detected_at"]),
        rule_score=r["rule_score"] if r["rule_score"] is not None and r["rule_score"] != r["score"] else None,
        why=r["why"],
        also=json.loads(r["also"]) if r["also"] else [],
    )


def _probes_json(probes: list[Probe]) -> str:
    return json.dumps([p.model_dump() for p in probes])


def _merge(kept: list[Probe], new: list[Probe]) -> list[Probe]:
    """The probes kept, plus new ones; one per source and argument."""
    out = {p.key: p for p in kept}
    for p in new:
        out.setdefault(p.key, p)
    return list(out.values())


def _schedule(db: sqlite3.Connection, key: str, probes: list[Probe], stamp: str) -> None:
    """Each probe's source gets a check row (due now when new); sources with no probe left go."""
    sources = sorted({p.source for p in probes})
    for source in sources:
        db.execute("INSERT OR IGNORE INTO checks (company_key, source, next_at) VALUES (?, ?, ?)", (key, source, stamp))
    marks = ",".join("?" * len(sources)) or "''"
    db.execute(f"DELETE FROM checks WHERE company_key = ? AND source NOT IN ({marks})", (key, *sources))
