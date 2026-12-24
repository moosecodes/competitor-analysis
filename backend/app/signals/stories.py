"""News stories: articles about the same event become one signal (stage 2,
docs/PLAN-signals-stage2.md, section B).

Each new news title is embedded (the embedding model retrieval uses) and compared with the
company's news signals of the last 72 hours, and with the ones just stored in this check.
Close enough (cosine ≥ STORY_SIMILARITY) and it joins that signal as another outlet ("also
in…") instead of becoming a signal of its own. A story reaching BUMP_AT outlets in all gets one
step more significant: wide coverage is itself a signal. Without embeddings (or if they
fail), each article stays its own signal, as in stage 1.
"""

import logging
import math
from datetime import UTC, datetime, timedelta
from typing import Any

from app.signals.store import Event, SignalStore

log = logging.getLogger("compete.signals")

STORY_SIMILARITY = 0.86
STORY_HOURS = 72
BUMP_AT = 3  # outlets in all


def cosine(a: list[float], b: list[float]) -> float:
    """0 for vectors of different lengths: they come from different models and don't compare."""
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


async def reembed(store: SignalStore, embeddings: Any, key: str, since: datetime, model: str) -> int:
    """The recent stories whose vectors another embedding model made, embedded again with this
    one, so a new article can still join them after the model changes. A failure leaves them
    out of matching (they're never compared across models). Returns how many it redid."""
    stale = await store.stale_vectors(key, since, model)
    if not stale:
        return 0
    try:
        vectors = await embeddings.aembed_documents([title for _, title in stale])
    except Exception:
        log.warning("Signals: re-embedding %d stories for %s failed", len(stale), key, exc_info=True)
        return 0
    for (signal_id, _), vector in zip(stale, vectors, strict=True):
        await store.save_vector(signal_id, vector, model)
    return len(stale)


async def record(store: SignalStore, embeddings: Any, key: str, events: list[Event]) -> list[int]:
    """Stores the events, news grouped into stories; returns the ids of new signals."""
    news = [e for e in events if e.source == "news"]
    added = await store.add_signals(key, [e for e in events if e.source != "news"])
    if not news:
        return added
    vectors: list[list[float]] | None = None
    if embeddings is not None:
        try:
            vectors = await embeddings.aembed_documents([e.title for e in news])
        except Exception:
            log.exception("Signals: embedding news titles for %s failed; each stays its own signal", key)
    if vectors is None:
        return added + await store.add_signals(key, news)
    model = getattr(embeddings, "model", None)
    model = str(model) if model else None
    since = datetime.now(UTC) - timedelta(hours=STORY_HOURS)
    if model:
        await reembed(store, embeddings, key, since, model)
    known = await store.recent_news(key, since, model)
    for event, vector in zip(news, vectors, strict=True):
        best = max(known, key=lambda k: cosine(k[1], vector), default=None)
        if best is not None and cosine(best[1], vector) >= STORY_SIMILARITY:
            await store.add_outlet(best[0], event.evidence_url or "", event.detail or "", BUMP_AT)
            continue
        new = await store.add_signals(key, [event])
        for signal_id in new:
            await store.save_vector(signal_id, vector, model)
            known.append((signal_id, vector))
        added += new
    return added
