# Must-have facts

One file a case, `<case>.json`: the 5 to 25 facts an analyst would expect in any good report on
that company, each tied to the saved page it comes from. An eval run judges every report against
its case's list and records the share of facts stated, and how many it contradicts
([`evals/must_have.py`](../must_have.py), [RESULTS.md §1](../../../docs/RESULTS.md#1-whats-measured-and-why-these-metrics)).

```bash
cd backend
uv run python -m evals.must_have status                          # which cases have a list
uv run python -m evals.must_have pages nvidia-corporation --find revenue   # the pages to cite
uv run python -m evals.must_have add nvidia-corporation          # write the list, a fact at a time
uv run python -m evals.must_have check                           # every list against its case
```

A good fact is one point, not several (one figure, name, date or event: a fact that bundles
several is marked missing when any part is left out, experiment 16), matters for a competitor analysis
(market position, products, pricing, technology, customers, strategy, risks, the rivals), and
is stated on the page it cites, so the replayed research could have found it. A list with fewer
than 5 facts is a draft and isn't measured. Each fact can carry a `why`: the reason a good
report must state it, for whoever reads or revises the list. The judge never sees it. Changing
a list changes what's measured: note it in the run, and compare only runs on the same lists.
