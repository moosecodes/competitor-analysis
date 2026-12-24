import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { Briefing } from "../api/types";

/** How long a fetched briefing is reused (the server caches its shared part for 10 minutes). */
const FRESH_MS = 5 * 60 * 1000;

let cached: { at: number; who: string; promise: Promise<Briefing | null> } | null = null;

/** Forgets the briefing (on signing out: AccessGate calls it; and in tests). */
export function resetBriefing(): void {
  cached = null;
}

/** Only a briefing with the parts the page reads: anything else (an older server mid-deploy,
 * an error page) counts as none, rather than breaking the header and the home page. */
function wellFormed(value: unknown): Briefing | null {
  const b = value as Partial<Briefing> | null;
  return b && Array.isArray(b.ticker) && Array.isArray(b.stories) && Array.isArray(b.highlights) ? (b as Briefing) : null;
}

function fresh(who: string): boolean {
  return Boolean(cached && cached.who === who && Date.now() - cached.at < FRESH_MS);
}

function load(who: string): Promise<Briefing | null> {
  if (cached && fresh(who)) return cached.promise;
  const entry: NonNullable<typeof cached> = { at: Date.now(), who, promise: Promise.resolve(null) };
  // A failure isn't kept: the next page that asks tries again, instead of none for 5 minutes.
  entry.promise = api.getBriefing().then(wellFormed, () => {
    if (cached === entry) cached = null;
    return null;
  });
  cached = entry;
  return entry.promise;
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
    const get = () => void load(who).then((value) => live && setBriefing({ who, value }));
    get();
    // Back to a tab left open: a briefing older than FRESH_MS is fetched again.
    const visible = () => {
      if (document.visibilityState === "visible" && !fresh(who)) get();
    };
    document.addEventListener("visibilitychange", visible);
    return () => {
      live = false;
      document.removeEventListener("visibilitychange", visible);
    };
  }, [who]);
  if (!who) return null;
  return briefing && briefing.who === who ? briefing.value : undefined;
}
