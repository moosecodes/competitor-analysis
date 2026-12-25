import { track } from "../lib/analytics";
import type {
  VisitorList,
  RivalReports,
  Briefing,
  CompetitorChoices,
  AccessEvent,
  AdminReportPage,
  AdminReportRow,
  CompanyCandidate,
  CompanyFacts,
  AccountInfo,
  AskAnswer,
  Battlecard,
  Watch,
  ArchiveCompany,
  ArchiveHistory,
  Account,
  AllStories,
  BriefState,
  ForYou,
  MyCompany,
  FrontPage,
  ArticleState,
  UserRow,
  AccessState,
  ApiKey,
  CreateReportResponse,
  Meta,
  NewApiKey,
  NewPlanRequest,
  EvalCase,
  EvalCaseDetail,
  EvalCaseEdit,
  EvalHistory,
  AlertSettings,
  ChangesSince,
  Signal,
  SignalFeed,
  SignalsMetrics,
  TrackedCompany,
  Metrics,
  PlanRequest,
  ServerTask,
  TaskRun,
  Quality,
  Report,
  ReportList,
  TeamState,
  TeamUsage,
  Terms,
} from "./types";
import type { SignalView } from "../components/SignalCard";

/** A JSON request body. */
function json(method: string, body: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
}

/** A confirmation or reset code was emailed. */
export interface CodeSent {
  expires_in_seconds: number;
  resend_after_seconds: number;
}

/** Fired when the API answers 401: signed out (the account was deleted, or its password reset
 * elsewhere). AccessGate shows the signed-out site again. */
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
    // The sign-in screens and admin panel handle their own 401s.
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
  logout: () => request<void>("/api/access/logout", { method: "POST" }),
  /** Email-and-password accounts (backend/app/accounts.py). */
  register: (name: string, email: string, password: string) =>
    request<CodeSent & { token: string }>("/api/access/account/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, email, password }),
    }).then((sent) => (track({ name: "sign_up", method: "email" }), sent)),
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
  getLog: () => request<AccessEvent[]>("/api/admin/log"),
  listAccounts: () => request<Account[]>("/api/admin/accounts"),
  listUsers: () => request<UserRow[]>("/api/admin/users"),
  /** Whether people may sign in and sign up (off: the landing page says the site is in beta). */
  getLogins: () => request<{ open: boolean }>("/api/admin/logins"),
  setLogins: (open: boolean) =>
    request<{ open: boolean }>("/api/admin/logins", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ open }),
    }),
  /** A page of accounts, searched (name, email or IP) and filtered on the server, newest seen first. */
  usersPage: (q: string, plan: string, offset: number, limit = 50) =>
    request<{ total: number; users: UserRow[] }>(
      `/api/admin/users/page?${new URLSearchParams({ q, plan, offset: String(offset), limit: String(limit) })}`,
    ),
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
  /** Make a report a public sample (on the landing page, readable without signing in), or stop. */
  setFeatured: (slug: string, featured: boolean) =>
    request<void>(`/api/admin/reports/${encodeURIComponent(slug)}/featured`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ featured }),
    }),
  listReports: () => request<ReportList>("/api/reports"),
  /** Visitors by IP (backend/app/visitors.py), for the admin. */
  listVisitors: () => request<VisitorList>("/api/admin/visitors"),
  getReport: (slug: string) => request<Report>(`/api/reports/${encodeURIComponent(slug)}`),
  getAccount: () => request<AccountInfo>("/api/account"),
  startCheckout: (billing: "monthly" | "annual", plan: "pro" | "executive" | "team" = "pro") =>
    request<{ url: string }>("/api/billing/checkout", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ plan, billing }),
    }).then((to) => (track({ name: "begin_checkout", plan, billing }), to)),
  openBillingPortal: () => request<{ url: string }>("/api/billing/portal", { method: "POST" }),
  deleteAccount: (confirm: string) =>
    request<void>("/api/account", {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm }),
    }),
  listWatches: () => request<Watch[]>("/api/watches"),
  /** Signals (backend/app/signals/api.py): tracked companies and what changed at them. */
  listTracked: () => request<TrackedCompany[]>("/api/tracked"),
  track: (report: string, company: string) =>
    request<TrackedCompany>("/api/tracked", json("PUT", { report, company })),
  untrack: (key: string) => request<void>(`/api/tracked/${encodeURIComponent(key)}`, { method: "DELETE" }),
  getAlertSettings: () => request<AlertSettings>("/api/signals/settings"),
  setSignalFeedback: (id: number, useful: boolean | null) =>
    request<void>(`/api/signals/${id}/feedback`, json("PUT", { useful })),
  getReportChanges: (slug: string) => request<ChangesSince>(`/api/reports/${encodeURIComponent(slug)}/changes`),
  getSignalsMetrics: () => request<SignalsMetrics>("/api/admin/signals/metrics"),
  /** Recent signals for a report's companies that you track. */
  getReportSignals: (slug: string) => request<Signal[]>(`/api/reports/${encodeURIComponent(slug)}/signals`),
  /** Public: the featured companies' latest signals (the landing page's demo). */
  getDemoSignals: () => request<SignalView[]>("/api/signals/demo"),
  /** The company's competitors to choose from before a report (backend/app/competitors.py). */
  discoverCompetitors: (website: string) =>
    request<CompetitorChoices>("/api/competitors/discover", json("POST", { website })),
  /** The front page's briefing and the ticker (backend/app/briefing.py). */
  getBriefing: () => request<Briefing>("/api/briefing"),
  /** Adds a story's report to your reports (one report from the allowance unless it's already yours), to open it. */
  openStory: (slug: string) =>
    request<{ slug: string }>(`/api/briefing/open/${encodeURIComponent(slug)}`, { method: "POST" }),
  setAlertSettings: (s: Pick<AlertSettings, "digest" | "slack_min_score">) =>
    request<AlertSettings>("/api/signals/settings", json("PUT", s)),
  getSignals: (params: { company?: string; min_score?: number; before?: number } = {}) => {
    const query = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") query.set(k, String(v));
    return request<SignalFeed>(`/api/signals${query.size ? `?${query}` : ""}`);
  },
  /** Teams (backend/app/teams.py). */
  getTeam: () => request<TeamState>("/api/team"),
  createTeam: (name: string) => request<TeamState>("/api/team", json("POST", { name })),
  deleteTeam: () => request<void>("/api/team", { method: "DELETE" }),
  inviteToTeam: (email: string) => request<TeamState>("/api/team/invites", json("POST", { email })),
  cancelInvite: (email: string) =>
    request<void>(`/api/team/invites/${encodeURIComponent(email)}`, { method: "DELETE" }),
  acceptInvite: () => request<TeamState>("/api/team/accept", { method: "POST" }),
  declineInvite: () => request<void>("/api/team/decline", { method: "POST" }),
  removeMember: (account: string) =>
    request<void>(`/api/team/members/${encodeURIComponent(account)}`, { method: "DELETE" }),
  leaveTeam: () => request<void>("/api/team/leave", { method: "POST" }),
  setTeamRole: (account: string, role: "admin" | "member") =>
    request<TeamState>(`/api/team/members/${encodeURIComponent(account)}/role`, json("PUT", { role })),
  getTeamUsage: () => request<TeamUsage>("/api/team/usage"),
  /** Custom terms (admin only). */
  getTerms: (account: string) => request<Terms>(`/api/admin/accounts/${encodeURIComponent(account)}/terms`),
  setTerms: (account: string, terms: Terms) =>
    request<Terms>(`/api/admin/accounts/${encodeURIComponent(account)}/terms`, json("PUT", terms)),
  watch: (slug: string, company: string, website?: string | null) =>
    request<Watch>(`/api/watches/${encodeURIComponent(slug)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(website ? { company, website } : { company }),
    }),
  setWatchFrequency: (slug: string, frequency: "monthly" | "weekly") =>
    request<Watch>(`/api/watches/${encodeURIComponent(slug)}`, json("PUT", { frequency })),
  /** Slack alerts for watched companies (backend/app/watches.py). */
  getSlack: () => request<{ connected: boolean; hint: string | null }>("/api/alerts/slack"),
  setSlack: (url: string) => request<{ connected: boolean; hint: string | null }>("/api/alerts/slack", json("PUT", { url })),
  removeSlack: () => request<void>("/api/alerts/slack", { method: "DELETE" }),
  testSlack: () => request<{ sent: boolean }>("/api/alerts/slack/test", { method: "POST" }),
  unwatch: (slug: string) => request<void>(`/api/watches/${encodeURIComponent(slug)}`, { method: "DELETE" }),
  setAccountPlan: (account: string, plan: "starter" | "pro" | "executive" | "team" | "enterprise") =>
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
  getQuality: () => request<Quality>("/api/quality"),
  /** Companies matching a name, each with its official website (backend/app/company_facts.py). */
  searchCompanies: (q: string) => request<CompanyCandidate[]>(`/api/company-search?q=${encodeURIComponent(q)}`),
  /** Facts about a company, by its website (backend/app/company_facts.py); 404 when none are known. */
  getCompanyFacts: (website: string, name: string) =>
    request<CompanyFacts>(`/api/company-facts/${encodeURIComponent(website)}?name=${encodeURIComponent(name)}`),
  /** Admin: performance and server tasks (backend/app/admin_metrics.py, admin_tasks.py). */
  getMetrics: () => request<Metrics>("/api/admin/metrics"),
  /** Admin: every archived version, with who created it (backend/app/admin_reports.py). */
  listAllReports: (params: { q?: string; account?: string; limit?: number; offset?: number }) => {
    const query = new URLSearchParams();
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== "") query.set(k, String(v));
    return request<AdminReportPage>(`/api/admin/reports${query.size ? `?${query}` : ""}`);
  },
  /** Admin: one version's row, for its report page's admin bar. */
  getAdminReport: (id: number) => request<AdminReportRow>(`/api/admin/reports/${id}`),
  /** Admin: deletes a version for good (and from the site, if it's the version it serves). */
  deleteReport: (id: number) =>
    request<{ id: number; slug: string; was_live: boolean }>(`/api/admin/reports/${id}`, { method: "DELETE" }),
  listTasks: () => request<{ tasks: ServerTask[]; runs: TaskRun[] }>("/api/admin/tasks"),
  startTask: (task: string, reportIds: number[] = [], note?: string, cases?: string[]) =>
    request<TaskRun>(
      "/api/admin/tasks",
      json("POST", { task, report_ids: reportIds, ...(note ? { note } : {}), ...(cases?.length ? { cases } : {}) }),
    ),
  /** Admin → Model quality: the benchmark over time and every experiment. */
  getEvalHistory: () => request<EvalHistory>("/api/admin/evals/history"),
  getTask: (id: string) => request<TaskRun>(`/api/admin/tasks/${encodeURIComponent(id)}`),
  downloadTask: (id: string) => pdf(`/api/admin/tasks/${encodeURIComponent(id)}/download`),
  /** Admin: the eval set and its baseline (backend/app/admin_evals.py). */
  listEvalCases: () => request<EvalCase[]>("/api/admin/evals/cases"),
  getEvalCase: (name: string) =>
    request<EvalCaseDetail>(`/api/admin/evals/cases/${encodeURIComponent(name)}`),
  editEvalCase: (name: string, edit: EvalCaseEdit) =>
    request<EvalCaseDetail>(`/api/admin/evals/cases/${encodeURIComponent(name)}`, json("PATCH", edit)),
  /** Leaves a case out of runs, or brings it back; any case. */
  excludeEvalCase: (name: string) =>
    request<void>(`/api/admin/evals/cases/${encodeURIComponent(name)}/exclude`, { method: "POST" }),
  restoreEvalCase: (name: string) =>
    request<void>(`/api/admin/evals/cases/${encodeURIComponent(name)}/restore`, { method: "POST" }),
  /** A repo case edited on the server, back to the repo's version. */
  revertEvalCase: (name: string) =>
    request<void>(`/api/admin/evals/cases/${encodeURIComponent(name)}/revert`, { method: "POST" }),
  /** A case added on the server, deleted for good (a repo case can't be). */
  deleteEvalCase: (name: string) =>
    request<void>(`/api/admin/evals/cases/${encodeURIComponent(name)}`, { method: "DELETE" }),
  /** One run (`at`), or the mean of the latest runs (`last`). */
  acceptEvalBaseline: (which: { at: string } | { last: number }) =>
    request<unknown>("/api/admin/evals/baseline", json("POST", which)),
  resetEvalBaseline: () => request<void>("/api/admin/evals/baseline", { method: "DELETE" }),
  getAllStories: () => request<AllStories>("/api/briefing/stories"),
  getBrief: () => request<BriefState>("/api/brief"),
  writeBrief: () => request<BriefState>("/api/brief", { method: "POST" }),
  emailBrief: () => request<BriefState>("/api/brief/email", { method: "POST" }),
  getMyCompany: () => request<MyCompany | null>("/api/account/company"),
  setMyCompany: (website: string, name?: string, color?: string | null) =>
    request<MyCompany>("/api/account/company", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ website, ...(name ? { name } : {}), ...(color ? { color } : {}) }),
    }),
  clearMyCompany: () => request<void>("/api/account/company", { method: "DELETE" }),
  getForYou: (slug: string) => request<ForYou>(`/api/reports/${encodeURIComponent(slug)}/for-you`),
  makeForYou: (slug: string) => request<ForYou>(`/api/reports/${encodeURIComponent(slug)}/for-you`, { method: "POST" }),
  getFrontPage: (slug: string) => request<FrontPage>(`/api/reports/${encodeURIComponent(slug)}/front-page`),
  setFrontPage: (slug: string, shown: boolean) =>
    request<FrontPage>(`/api/reports/${encodeURIComponent(slug)}/front-page`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ shown }),
    }),
  /** A report's article (backend/app/articles.py): its state, and starting it. */
  getArticle: (slug: string) => request<ArticleState>(`/api/reports/${encodeURIComponent(slug)}/article`),
  startArticle: (slug: string) =>
    request<ArticleState>(`/api/reports/${encodeURIComponent(slug)}/article`, { method: "POST" }),
  getBattlecard: (slug: string, rival: string) =>
    request<Battlecard>(`/api/reports/${encodeURIComponent(slug)}/battlecards/${encodeURIComponent(rival)}`).then(
      (card) => (track({ name: "battlecard_opened" }), card),
    ),
  getBattlecardPdf: (slug: string, rival: string) =>
    pdf(`/api/reports/${encodeURIComponent(slug)}/battlecards/${encodeURIComponent(rival)}/pdf`).then(
      (file) => (track({ name: "file_download", file: "battlecard_pdf" }), file),
    ),
  /** Ask a question about a report: answered from its sources (backend/app/ask.py). */
  askReport: (slug: string, question: string, history: { question: string; answer: string }[] = []) =>
    request<AskAnswer>(`/api/reports/${encodeURIComponent(slug)}/ask`, json("POST", { question, history })),
  /** A public link to this version of a report (backend/app/shares.py); the same one each time. */
  shareReport: (slug: string) =>
    request<{ token: string; url: string }>(`/api/reports/${encodeURIComponent(slug)}/share`, { method: "POST" }),
  stopSharing: (token: string) => request<void>(`/api/shares/${encodeURIComponent(token)}`, { method: "DELETE" }),
  /** A shared report, for anyone with the link. */
  getShared: (token: string) => request<Report>(`/api/shared/${encodeURIComponent(token)}`),
  getSharedPdf: (token: string) =>
    pdf(`/api/shared/${encodeURIComponent(token)}/pdf`).then((file) => (track({ name: "file_download", file: "pdf" }), file)),
  /** The report's PDF: the same file signed-in users get by email. */
  getReportPdf: (slug: string) =>
    pdf(`/api/reports/${encodeURIComponent(slug)}/pdf`).then((file) => (track({ name: "file_download", file: "pdf" }), file)),
  /** A new report is asked for by the company's website; a name only regenerates an older
   * report (made before websites). */
  /** `competitors`: compare against exactly these (by name); leave out to let the AI choose. */
  createReport: (
    target: ({ website: string } | { company: string }) & { competitors?: string[]; replaces?: string; rival_of?: string },
    refresh = false,
  ) =>
    request<CreateReportResponse>("/api/reports", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...target, refresh }),
    }).then((created) => (track({ name: "report_started" }), created)),
  /** Each rival's own report: open it, or get it free when you created this report (paid plans). */
  getRivalReports: (slug: string) => request<RivalReports>(`/api/reports/${encodeURIComponent(slug)}/rivals`),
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
