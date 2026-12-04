/** Signals helpers (backend/app/signals/). */

// Words that don't tell companies apart (backend/app/pipeline/datasources.py, _SUFFIXES).
const SUFFIXES = new Set([
  "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp",
  "holdings", "holding", "group", "the", "sa", "ag", "nv", "se", "spa", "ab", "asa", "oyj", "kk", "pbc",
]);

/** A tracked company's key, as the backend makes it (app/signals/probes.py, company_key):
 * "Tesla, Inc." and "TESLA INC" are both "tesla". */
export function companyKey(name: string): string {
  const words = name.toLowerCase().replace(/&/g, " and ").replace(/[^a-z0-9 ]/g, " ").split(/\s+/).filter(Boolean);
  const kept = words.filter((w) => !SUFFIXES.has(w));
  return (kept.length ? kept : words).join("-").slice(0, 80) || "company";
}

export const SOURCE_LABEL: Record<string, string> = {
  filings: "SEC filing",
  jobs: "Job board",
  apps: "App Store",
  github: "GitHub",
  news: "News",
  pricing: "Pricing page",
  research: "Research",
};

/** How a significance from 1 to 5 reads, and its badge (a word as well as a colour). */
export function significance(score: number): { label: string; className: string } {
  if (score >= 5) return { label: "Critical", className: "bg-critical/10 text-critical-ink" };
  if (score === 4) return { label: "High", className: "bg-warning/15 text-ink" };
  if (score === 3) return { label: "Medium", className: "bg-accent-soft text-accent-ink" };
  if (score === 2) return { label: "Low", className: "bg-surface-2 text-ink-2" };
  return { label: "Minor", className: "bg-surface-2 text-ink-3" };
}
