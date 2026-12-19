"""A trained claim verifier (docs/DATASET.md, docs/VERIFIER.md): a small cross-encoder that reads
a claim and the passages it cites and says how likely the claim is unsupported.

The light parts (windows, metrics, the cross-validation loop, the report) need only numpy and run
in CI; the model itself (ml/crossencoder.py) needs the `ml` dependency group (`uv sync --group
ml`) and is imported only when training or scoring with real weights.
"""
