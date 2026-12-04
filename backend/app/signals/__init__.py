"""Signals: tracked companies, checked every day, and what changed (docs/PLAN-signals.md).

store.py    the SQLite file: companies, subscriptions, the check schedule, snapshots, signals
probes.py   what to check for a company (discovery) and each source's snapshot
rules.py    what changed between two snapshots: events, with a significance from 1 to 5
jobs.py     the signals worker's jobs: schedule_checks (hourly), check_company, prune_signals
worker.py   the signals worker: its own arq queue and container, so checks never hold up reports
api.py      /api/tracked and /api/signals
"""

SIGNALS_QUEUE = "compete:signals"  # the signals worker's arq queue
