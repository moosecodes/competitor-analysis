"""The admin Performance screen's report figures (app/admin_metrics.py)."""

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

from app.admin_metrics import DAYS, _dist, report_metrics, window


def archive(path: Path, rows: list[tuple[str, dict]]) -> Path:
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE reports (generated_at TEXT NOT NULL, report_json TEXT NOT NULL)")
    db.executemany("INSERT INTO reports VALUES (?, ?)", [(at, json.dumps(r)) for at, r in rows])
    db.commit()
    db.close()
    return path


def test_an_even_count_has_the_mean_of_its_middle_pair_as_median() -> None:
    assert _dist([10, 90]).median == 50
    assert _dist([float(i) for i in range(1, 21)]).median == 10.5
    assert _dist([float(i) for i in range(1, 21)]).p95 == 19  # nearest rank: the 19th of 20
    assert _dist([]).median is None


def test_the_30_day_total_counts_exactly_the_days_the_chart_shows(tmp_path: Path) -> None:
    now = datetime(2026, 6, 30, 12, tzinfo=UTC)
    first, before = now - timedelta(days=DAYS - 1), now - timedelta(days=DAYS)
    path = archive(tmp_path / "a.db", [(first.isoformat(), {}), (before.isoformat(), {})])
    m = report_metrics(path, now)
    assert window(now)[0] == first.date().isoformat() and len(window(now)) == DAYS
    assert m.total == 2
    assert m.last_30_days == 1 == sum(n for _, n in m.per_day)
    assert m.per_day[0] == (first.date().isoformat(), 1)


def test_figures_are_read_from_each_report_without_loading_it(tmp_path: Path) -> None:
    report = {
        "stats": {
            "duration_seconds": 12.5,
            "input_tokens": 100,
            "output_tokens": 50,
            "queries": ["a", "b"],
            "model": "m1",
            "verification": {"checked": 10, "supported": 8, "corrected": 1, "removed": 1},
        },
        "sources": [{}, {}, {}],
        "companies": [{"is_target": True}, {"is_target": False}, {}],
    }
    now = datetime(2026, 6, 30, tzinfo=UTC)
    m = report_metrics(archive(tmp_path / "a.db", [(now.isoformat(), report), (now.isoformat(), {})]), now)
    assert m.seconds.median == round(6.25, 1)  # (12.5 + 0) / 2
    assert m.tokens.mean == 75 and m.searches.mean == 1 and m.sources.mean == 1.5 and m.rivals.mean == 1
    assert m.models == {"m1": 1, "unknown": 1}
    assert (m.fact_checked, m.claims_checked, m.backed_as_written, m.corrected, m.removed) == (1, 10, 8, 1, 1)
