/** Signals helpers (backend/app/signals/). */

/** The server assigns company keys. A known website takes precedence over a name. */
export function trackedCompany<T extends { name: string; website?: string | null }>(
  companies: readonly T[],
  name: string,
  website?: string | null,
): T | undefined {
  return companies.find((item) => website
    ? item.website?.toLowerCase() === website.toLowerCase()
    : !item.website && item.name.toLowerCase() === name.toLowerCase());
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
