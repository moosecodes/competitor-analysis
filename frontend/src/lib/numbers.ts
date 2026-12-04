import type { Report, Source } from "../api/types";

/** data.provider of a news article (backend/app/pipeline/datasources.py, NEWS_PROVIDER). */
export const NEWS_PROVIDER = "News";

export interface NumbersGroup {
  company: string;
  website?: string | null;
  sources: Source[];
}

/** The sources with figures (SEC filings, job boards, the App Store…), by company in the
 * report's order; with `news`, the news articles instead (newest first). Empty for older
 * reports and for a free copy (it has no sources). */
export function numbersByCompany(report: Report, news = false): NumbersGroup[] {
  const withRows = report.sources.filter(
    (s) => s.data && s.data.rows.length > 0 && (s.data.provider === NEWS_PROVIDER) === news,
  );
  if (news) withRows.sort((a, b) => b.data!.rows[0]!.label.localeCompare(a.data!.rows[0]!.label));
  const norm = (name: string) =>
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, " ")
      .trim();
  const groups = new Map<string, Source[]>();
  for (const s of withRows) {
    const key = s.data!.company;
    groups.set(key, [...(groups.get(key) ?? []), s]);
  }
  const profile = (name: string) =>
    report.companies.find((c) => norm(c.name) === norm(name));
  const order = (name: string) => {
    const i = report.companies.findIndex((c) => norm(c.name) === norm(name));
    return i < 0 ? report.companies.length : i;
  };
  return [...groups.entries()]
    .sort(([a], [b]) => order(a) - order(b))
    .map(([company, sources]) => ({
      company,
      website: profile(company)?.is_target
        ? (report.website ?? profile(company)?.website)
        : profile(company)?.website,
      sources,
    }));
}
