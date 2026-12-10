import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { RivalReports } from "../api/types";

/** How often the page looks again while a rival's report is being made ahead. */
const PREPARING_POLL_MS = 15_000;

/** Each rival's own report, for a report's page (backend/app/rival_reports.py); null until
 * loaded, or when it can't be (signed out, an archived version, a shared link). While one is
 * being made ahead (backend/app/rival_prefetch.py) it looks again now and then, so its button
 * becomes a link once it's done. */
export function useRivalReports(slug: string, enabled: boolean): RivalReports | null {
  const [rivals, setRivals] = useState<RivalReports | null>(null);
  const preparing = Boolean(rivals?.rivals?.some((r) => r.preparing && !r.slug));
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    const load = () =>
      api.getRivalReports(slug).then(
        (got) => live && setRivals(got),
        () => live && setRivals(null),
      );
    void load();
    const timer = preparing ? window.setInterval(() => void load(), PREPARING_POLL_MS) : undefined;
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [slug, enabled, preparing]);
  return enabled ? rivals : null;
}
