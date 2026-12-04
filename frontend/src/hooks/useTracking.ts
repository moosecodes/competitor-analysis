import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import { companyKey } from "../lib/signals";

/** Which companies the account tracks for signals (backend/app/signals/api.py), and toggling
 * one of a report's companies. `enabled`: only for a signed-in account whose plan tracks. */
export function useTracking(slug: string, enabled: boolean) {
  const [keys, setKeys] = useState<Set<string> | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!enabled) return;
    let live = true;
    api.listTracked().then(
      (list) => live && setKeys(new Set(list.map((t) => t.key))),
      () => live && setKeys(new Set()),
    );
    return () => {
      live = false;
    };
  }, [enabled]);

  const toggle = useCallback(
    async (name: string) => {
      setError(null);
      const key = companyKey(name);
      try {
        if (keys?.has(key)) {
          await api.untrack(key);
          setKeys((now) => new Set([...(now ?? [])].filter((k) => k !== key)));
        } else {
          const added = await api.track(slug, name);
          setKeys((now) => new Set([...(now ?? []), added.key]));
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Couldn't change what's tracked.");
      }
    },
    [keys, slug],
  );

  return { tracked: (name: string) => (keys ? keys.has(companyKey(name)) : null), toggle, error };
}
