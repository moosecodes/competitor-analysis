import { api } from "../api/client";
import type { ArchiveCompany, ArchiveHistory, Report } from "../api/types";

/**
 * Where a report history comes from: the admin's (every version of every report) or a
 * user's own (the versions their account had). The same views show either
 * (src/pages/admin/ReportHistory.tsx, ArchivedReportPage.tsx).
 */
export interface HistorySource {
  listCompanies: () => Promise<ArchiveCompany[]>;
  getHistory: (company: string) => Promise<ArchiveHistory>;
  getReport: (id: number) => Promise<Report>;
  getPdf: (id: number) => Promise<Blob>;
  /** The history, at a company (and version). */
  historyPath: (company?: string, id?: number) => string;
  /** One version in full. */
  versionPath: (company: string, id: number) => string;
  intro: string;
  empty: string;
}

const query = (company?: string, id?: number) =>
  company ? `?company=${encodeURIComponent(company)}${id !== undefined ? `&v=${id}` : ""}` : "";

export const ADMIN_HISTORY: HistorySource = {
  listCompanies: api.listArchiveCompanies,
  getHistory: api.getArchiveHistory,
  getReport: api.getArchivedReport,
  getPdf: api.getArchivedReportPdf,
  historyPath: (company, id) => `/account/admin/reports/by-company${query(company, id)}`,
  versionPath: (company, id) => `/account/admin/archive/${id}${query(company)}`,
  intro:
    "Every version of every report, kept permanently, even after it expires from the site or is regenerated. Pick a company to step through its versions in order.",
  empty: "No reports archived yet. Every report generated from now on is kept here, each regeneration as a new version.",
};

export const MY_HISTORY: HistorySource = {
  listCompanies: api.listMyHistory,
  getHistory: api.getMyHistory,
  getReport: api.getMyVersion,
  getPdf: api.getMyVersionPdf,
  historyPath: (company, id) => `/history${query(company, id)}`,
  versionPath: (company, id) => `/history/${id}${query(company)}`,
  intro:
    "Every version of the reports you've run or opened, kept even after they expire or are regenerated. Pick a company to see how its report changed over time.",
  empty:
    "Nothing here yet. Each report you run or open is kept here, and when it's regenerated, the new version joins it, so you can see how it changed.",
};

/** The admin's version page, for links from the admin panel. */
export function archivedReportPath(company: string, id: number): string {
  return ADMIN_HISTORY.versionPath(company, id);
}

export function historyPath(company: string, id?: number): string {
  return ADMIN_HISTORY.historyPath(company, id);
}
