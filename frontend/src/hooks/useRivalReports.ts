import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { RivalReports } from "../api/types";

/** Each rival's own report, for a report's page (backend/app/rival_reports.py); null until
 * loaded, or when it can't be (signed out, an archived version, a shared link). */
export function useRivalReports(slug: string, enabled: boolean): RivalReports | null {
  const [rivals, setRivals] = useState<RivalReports | null>(null);
  useEffect(() => {
    if (!enabled) return;
    let live = true;
    api.getRivalReports(slug).then(
      (got) => live && setRivals(got),
      () => live && setRivals(null),
    );
    return () => {
      live = false;
    };
  }, [slug, enabled]);
  return enabled ? rivals : null;
}
