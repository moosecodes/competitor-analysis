import { useCallback, useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import { trackedCompany } from "../lib/signals";
import type { Report, TrackedCompany } from "../api/types";

/** Which companies the account tracks for signals (backend/app/signals/api.py), and toggling
 * one of a report's companies. `enabled`: only for a signed-in account whose plan tracks. */
export function useTracking(report: Report, enabled: boolean) {
  const [companies, setCompanies] = useState<TrackedCompany[] | null>(null);
  const find = useCallback((name: string) => {
    const profile = report.companies.find((c) => c.name === name);
    const website = profile?.is_target ? report.website : profile?.website;
    return trackedCompany(companies ?? [], name, website);
  }, [companies, report]);
  const [error, setError] = useState<string | null>(null);

  // Unknown (null) until the list loads: the Track buttons stay disabled rather than showing
  // "not tracked" for companies that are. A failed load is tried twice more, then explained.
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const attempt = (n: number) => {
      api.listTracked().then(
        (list) => {
          if (!live) return;
          setCompanies(list);
          setError(null);
        },
        () => {
          if (!live) return;
          if (n < 3) timer = setTimeout(() => attempt(n + 1), 1500 * n);
          else setError("Couldn't load which companies you track. Reload the page to try again.");
        },
      );
    };
    attempt(1);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [enabled]);

  const toggle = useCallback(
    async (name: string) => {
      setError(null);
      const key = find(name)?.key;
      try {
        if (key) {
          await api.untrack(key);
          setCompanies((now) => (now ?? []).filter((t) => t.key !== key));
        } else {
          const added = await api.track(report.slug, name);
          setCompanies((now) => [...(now ?? []), added]);
        }
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Couldn't change what's tracked.");
      }
    },
    [find, report.slug],
  );

  return {
    tracked: (name: string) => (companies ? Boolean(find(name)) : null),
    website: (key: string) => companies?.find((t) => t.key === key)?.website,
    toggle,
    error,
  };
}
