"""How judged precision is counted, in one place: the eval harness (evals/run.py), the paired
comparison (evals/compare.py), the history (evals/history.py) and the live quality checks
(app/monitoring.py, through evals/run.py `judge`) all read it.

Recommendations are judged but not counted: they're advice for the target's leadership, which no
source states, so the judge rejects nearly all of them (4.9% supported in the v0.1.147 baseline
runs, half of every unsupported claim). They're still judged, and shown in precision by section
(experiment 17).
"""

UNSCORED_SECTIONS = frozenset({"Recommendation"})

# The precision measure a run used: 1 counted every section (runs before the field was recorded),
# 2 leaves out UNSCORED_SECTIONS. A new measure starts a new series (evals/history.py groups_of), as
# a new judge does.
MEASURE = 2
