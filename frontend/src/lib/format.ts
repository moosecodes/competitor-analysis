const dateFormat = new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric" });

export function formatDate(iso: string): string {
  return dateFormat.format(new Date(iso));
}

const dateTimeFormat = new Intl.DateTimeFormat(undefined, {
  day: "numeric",
  month: "short",
  year: "numeric",
  hour: "numeric",
  minute: "2-digit",
});

/** "5 Dec 2026, 21:26" (in the reader's own time and style). */
export function formatDateTime(iso: string): string {
  return dateTimeFormat.format(new Date(iso));
}

export function formatAge(iso: string, now: Date = new Date()): string {
  const hours = (now.getTime() - new Date(iso).getTime()) / 3_600_000;
  if (hours < 1) return "just now";
  if (hours < 24) return `${Math.floor(hours)}h ago`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "yesterday" : `${days} days ago`;
}

/** "in 6 days", "in 5h", "in 20 min", or "expired". */
export function formatUntil(iso: string, now: Date = new Date()): string {
  const minutes = (new Date(iso).getTime() - now.getTime()) / 60_000;
  if (minutes <= 0) return "expired";
  if (minutes < 60) return `in ${Math.max(1, Math.round(minutes))} min`;
  const hours = minutes / 60;
  if (hours < 24) return `in ${Math.round(hours)}h`;
  const days = Math.round(hours / 24);
  return `in ${days} day${days === 1 ? "" : "s"}`;
}

export function hoursSince(iso: string, now: Date = new Date()): number {
  return (now.getTime() - new Date(iso).getTime()) / 3_600_000;
}

export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return s ? `${m}m ${s}s` : `${m}m`;
}

export function formatRetry(seconds: number): string {
  const minutes = Math.ceil(seconds / 60);
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? "" : "s"}`;
  const hours = Math.ceil(minutes / 60);
  return `${hours} hour${hours === 1 ? "" : "s"}`;
}

export function initials(name: string): string {
  const words = name.replace(/[^\p{L}\p{N} ]/gu, " ").split(/\s+/).filter(Boolean);
  return ((words[0]?.[0] ?? "") + (words[1]?.[0] ?? "")).toUpperCase() || "?";
}

/** "v0.1.1-c88f300" -> { short: "v0.1.1", commit: "c88f300" }; anything else is shown as is. */
export function parseVersion(version: string): { short: string; commit: string | null } {
  const match = /^(.+)-([0-9a-f]{7,40})$/.exec(version);
  return match ? { short: match[1]!, commit: match[2]! } : { short: version, commit: null };
}

/** What the fact-check found, for a reader (the same sentence as the PDF's, Verification.sentence
 * in backend/app/schemas.py); null when nothing was checked. */
export function verificationSentence(v: {
  checked: number;
  supported: number;
  corrected: number;
  removed: number;
  unchecked?: number;
  double_checked?: number;
  prose_checked?: number;
  prose_rewritten?: number;
  prose_unchecked?: number;
}): string | null {
  if (!v.checked) return null;
  const were = (n: number) => (n === 1 ? "was" : "were");
  const count = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
  let text = `Fact-checked: ${v.supported} of ${v.checked} cited claims were backed by their sources as written`;
  if (v.corrected && v.removed) text += `; ${v.corrected} ${were(v.corrected)} corrected and ${v.removed} removed`;
  else if (v.corrected) text += `; ${v.corrected} ${were(v.corrected)} corrected`;
  else if (v.removed) text += `; ${v.removed} ${were(v.removed)} removed`;
  text += ".";
  // As backend/app/schemas.py Verification.sentence() says it: keep the two in step.
  if (v.double_checked) text += " Those it passed were checked again by a second, stronger model.";
  if (v.unchecked) text += ` ${count(v.unchecked, "claim")} couldn't be checked and ${were(v.unchecked)} kept unverified.`;
  if (v.prose_checked) {
    text += " The headline, summary and other uncited text were checked against the claims";
    text += v.prose_rewritten ? `; ${count(v.prose_rewritten, "part")} rewritten.` : ".";
  }
  if (v.prose_unchecked) text += ` ${count(v.prose_unchecked, "uncited part")} couldn't be checked.`;
  return text;
}

/** "1 risk", "4 risks". */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** As the API makes slugs (backend/app/schemas.py): "Advanced Micro Devices, Inc." -> "advanced-micro-devices-inc". */
export function slugify(name: string): string {
  return name
    .normalize("NFKD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "");
}
