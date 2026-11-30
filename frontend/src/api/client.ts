import type {
  AccessCode,
  AccessEvent,
  AccountInfo,
  Watch,
  ArchiveCompany,
  ArchiveHistory,
  Account,
  AccessState,
  ApiKey,
  CreateReportResponse,
  Meta,
  NewApiKey,
  NewPlanRequest,
  PlanRequest,
  Report,
  ReportList,
  Role,
} from "./types";

/** Fired when the API answers 401: the access cookie expired or the code changed. AccessGate re-locks. */
/** A confirmation or reset code was emailed. */
export interface CodeSent {
  expires_in_seconds: number;
  resend_after_seconds: number;
}

export const ACCESS_LOCKED_EVENT = "compete:access-locked";

export class ApiError extends Error {
  readonly status: number;
  readonly retryAfterSeconds: number | null;

  constructor(status: number, message: string, retryAfterSeconds: number | null = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.retryAfterSeconds = retryAfterSeconds;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(path, { ...init, headers: { Accept: "application/json", ...init?.headers } });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!response.ok) {
    // The lock screen and admin panel handle their own 401s.
    if (response.status === 401 && !path.startsWith("/api/access") && !path.startsWith("/api/admin")) {
      window.dispatchEvent(new Event(ACCESS_LOCKED_EVENT));
    }
    throw new ApiError(response.status, await errorMessage(response), retryAfter(response));
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

async function errorMessage(response: Response): Promise<string> {
  try {
    const body: unknown = await response.json();
    const detail = (body as { detail?: unknown }).detail;
    if (typeof detail === "string") return detail;
    // FastAPI validation errors: [{msg: "..."}]
    if (Array.isArray(detail) && typeof detail[0]?.msg === "string") {
      return String(detail[0].msg).replace(/^Value error, /, "");
    }
  } catch {
    // not JSON
  }
  if (response.status === 404) return "Not found.";
  const status = `${response.status}${response.statusText ? ` ${response.statusText}` : ""}`;
  if (response.status === 502 || response.status === 503 || response.status === 504) {
    return `The server isn't responding (HTTP ${status}). It may be restarting; try again in a minute.`;
  }
  return `Something went wrong on the server (HTTP ${status}). Please try again.`;
}

function retryAfter(response: Response): number | null {
  const value = Number(response.headers.get("Retry-After"));
  return Number.isFinite(value) && value > 0 ? value : null;
}

export const api = {
  getMeta: () => request<Meta>("/api/meta"),
  getAccess: () => request<AccessState>("/api/access"),
  unlock: (code: string) =>
    request<{ role: Role | null }>("/api/access", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }),
    }),
  logout: () => request<void>("/api/access/logout", { method: "POST" }),
  continueAsGuest: () => request<void>("/api/access/guest", { method: "POST" }),
  /** Email-and-password accounts (backend/app/accounts.py). */
  register: (name: string, email: string, password: string) =>
    request<CodeSent & { token: string }>("/api/access/account/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, email, password }),
    }),
  confirmAccount: (token: string, code: string) =>
    request<void>("/api/access/account/confirm", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token, code }),
    }),
  resendConfirmation: (token: string) =>
    request<CodeSent>("/api/access/account/confirm/resend", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    }),
  signIn: (email: string, password: string) =>
    request<void>("/api/access/account/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    }),
  startReset: (email: string) =>
    request<CodeSent>("/api/access/account/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email }),
    }),
  finishReset: (email: string, code: string, password: string) =>
    request<void>("/api/access/account/reset/finish", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, code, password }),
    }),
  listCodes: () => request<AccessCode[]>("/api/admin/codes"),
  createCode: (comment: string, code?: string) =>
    request<AccessCode>("/api/admin/codes", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ comment, code: code || null }),
    }),
  updateCode: (id: string, changes: { comment?: string; code?: string }) =>
    request<AccessCode>(`/api/admin/codes/${encodeURIComponent(id)}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(changes),
    }),
  deleteCode: (id: string) => request<void>(`/api/admin/codes/${encodeURIComponent(id)}`, { method: "DELETE" }),
  getLog: () => request<AccessEvent[]>("/api/admin/log"),
  listAccounts: () => request<Account[]>("/api/admin/accounts"),
  listPlanRequests: () => request<PlanRequest[]>("/api/admin/plan-requests"),
  listMyKeys: () => request<ApiKey[]>("/api/keys"),
  createMyKey: (name: string) =>
    request<NewApiKey>("/api/keys", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }) }),
  revokeMyKey: (id: string) => request<void>(`/api/keys/${encodeURIComponent(id)}`, { method: "DELETE" }),
  listAllKeys: () => request<ApiKey[]>("/api/admin/keys"),
  issueKey: (account: string, name: string) =>
    request<NewApiKey>("/api/admin/keys", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ account, name }),
    }),
  revokeAnyKey: (id: string) => request<void>(`/api/admin/keys/${encodeURIComponent(id)}`, { method: "DELETE" }),
  requestPlan: (body: NewPlanRequest) =>
    request<PlanRequest>("/api/plan-requests", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  /** Make a report a public sample (on the landing page, readable without a code), or stop. */
  setFeatured: (slug: string, featured: boolean) =>
    request<void>(`/api/admin/reports/${encodeURIComponent(slug)}/featured`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ featured }),
    }),
  listReports: () => request<ReportList>("/api/reports"),
  getReport: (slug: string) => request<Report>(`/api/reports/${encodeURIComponent(slug)}`),
  getAccount: () => request<AccountInfo>("/api/account"),
  startCheckout: (billing: "monthly" | "annual") =>
    request<{ url: string }>("/api/billing/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ billing }),
    }),
  openBillingPortal: () => request<{ url: string }>("/api/billing/portal", { method: "POST" }),
  deleteAccount: (confirm: string) =>
    request<void>("/api/account", {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm }),
    }),
  listWatches: () => request<Watch[]>("/api/watches"),
  watch: (slug: string, company: string, website?: string | null) =>
    request<Watch>(`/api/watches/${encodeURIComponent(slug)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(website ? { company, website } : { company }),
    }),
  unwatch: (slug: string) => request<void>(`/api/watches/${encodeURIComponent(slug)}`, { method: "DELETE" }),
  setAccountPlan: (account: string, plan: "starter" | "pro" | "team" | "enterprise") =>
    request<void>(`/api/admin/accounts/${encodeURIComponent(account)}/plan`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan }),
    }),
  /** Your own report history (backend/app/history_api.py). */
  listMyHistory: () => request<ArchiveCompany[]>("/api/history/companies"),
  getMyHistory: (key: string) => request<ArchiveHistory>(`/api/history/companies/${encodeURIComponent(key)}`),
  getMyVersion: (id: number) => request<Report>(`/api/history/reports/${id}`),
  getMyVersionPdf: (id: number) => pdf(`/api/history/reports/${id}/pdf`),
  /** Every version, for the admin (backend/app/archive_api.py). */
  listArchiveCompanies: () => request<ArchiveCompany[]>("/api/admin/archive/companies"),
  getArchiveHistory: (key: string) => request<ArchiveHistory>(`/api/admin/archive/companies/${encodeURIComponent(key)}`),
  getArchivedReport: (id: number) => request<Report>(`/api/admin/archive/reports/${id}`),
  getArchivedReportPdf: (id: number) => pdf(`/api/admin/archive/reports/${id}/pdf`),
  /** The report's PDF: the same file signed-in users get by email. */
  getReportPdf: (slug: string) => pdf(`/api/reports/${encodeURIComponent(slug)}/pdf`),
  /** A new report is asked for by the company's website; a name only regenerates an older
   * report (made before websites). */
  createReport: (target: { website: string } | { company: string }, refresh = false) =>
    request<CreateReportResponse>("/api/reports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...target, refresh }),
    }),
  getJob: (jobId: string) => request<Record<string, string>>(`/api/jobs/${encodeURIComponent(jobId)}`),
};

async function pdf(path: string): Promise<Blob> {
  let response: Response;
  try {
    response = await fetch(path, { headers: { Accept: "application/pdf" } });
  } catch {
    throw new ApiError(0, "Can't reach the server. Check your connection and try again.");
  }
  if (!response.ok) throw new ApiError(response.status, await errorMessage(response), retryAfter(response));
  return response.blob();
}

export function jobEventsUrl(jobId: string): string {
  return `/api/jobs/${encodeURIComponent(jobId)}/events`;
}
