import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Meta } from "../api/types";

// One request per page load, shared by the header chip and the report page.
let cached: Promise<Meta | null> | null = null;

export function loadMeta(): Promise<Meta | null> {
  cached ??= api.getMeta().catch(() => {
    cached = null; // retry on the next mount rather than caching a failure
    return null;
  });
  return cached;
}

/** For tests: forget the cached response. */
export function resetMetaCache(): void {
  cached = null;
}

/** Release and model from /api/meta; null until it answers (or if it can't). */
export function useMeta(): Meta | null {
  const [meta, setMeta] = useState<Meta | null>(null);
  useEffect(() => {
    let cancelled = false;
    loadMeta().then((m) => !cancelled && setMeta(m));
    return () => {
      cancelled = true;
    };
  }, []);
  return meta;
}
