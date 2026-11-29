/** Addresses in the admin panel's report history (src/pages/admin). */

export function archivedReportPath(company: string, id: number): string {
  return `/admin/archive/${id}?company=${encodeURIComponent(company)}`;
}

export function historyPath(company: string, id?: number): string {
  return `/admin/history?company=${encodeURIComponent(company)}${id !== undefined ? `&v=${id}` : ""}`;
}
