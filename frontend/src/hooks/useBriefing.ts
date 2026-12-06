import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Briefing } from "../api/types";

/** How long a fetched briefing is reused (the server caches its shared part for 10 minutes). */
const FRESH_MS = 5 * 60 * 1000;

let cached: { at: number; who: string; promise: Promise<Briefing | null> } | null = null;

/** Forgets the briefing (on signing out, or in tests). */
export function resetBriefing(): void {
  cached = null;
}

/** Only a briefing with the parts the page reads: anything else (an older server mid-deploy,
 * an error page) counts as none, rather than breaking the header and the home page. */
function wellFormed(value: unknown): Briefing | null {
  const b = value as Partial<Briefing> | null;
  return b && Array.isArray(b.ticker) && Array.isArray(b.stories) && Array.isArray(b.highlights) ? (b as Briefing) : null;
}

function load(who: string): Promise<Briefing | null> {
  if (cached && cached.who === who && Date.now() - cached.at < FRESH_MS) return cached.promise;
  const promise = api.getBriefing().then(wellFormed, () => null);
  cached = { at: Date.now(), who, promise };
  return promise;
}

/**
 * The front page's briefing (backend/app/briefing.py), shared by the ticker under the header
 * and the home page, so the two make one request between them. `who` is the signed-in person
 * (so another account never sees a cached one); null while signed out: nothing is fetched.
 * Undefined while loading, null if it couldn't be loaded.
 */
export function useBriefing(who: string | null): Briefing | null | undefined {
  const [briefing, setBriefing] = useState<{ who: string; value: Briefing | null } | null>(null);
  useEffect(() => {
    if (!who) return;
    let live = true;
    void load(who).then((value) => live && setBriefing({ who, value }));
    return () => {
      live = false;
    };
  }, [who]);
  if (!who) return null;
  return briefing && briefing.who === who ? briefing.value : undefined;
}
