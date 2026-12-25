// Mirrors backend/app/schemas.py. Keep the two in step (SCHEMA_VERSION there).

export const DIMENSIONS = [
  "Market position",
  "Product portfolio",
  "Technology & innovation",
  "Pricing power",
  "Operations & supply chain",
  "Brand & customer sentiment",
] as const;
export type Dimension = (typeof DIMENSIONS)[number];

/** Set on a source that is structured data (SEC filings, a job board, the App Store…), not a page. */
export interface SourceData {
  provider: string;
  company: string;
  rows: { label: string; value: string }[];
}

export interface Source {
  id: number;
  title: string;
  url: string;
  domain: string;
  data?: SourceData | null;
  /** The compared company whose own website this page is on (it describing itself); else none. */
  owner?: string | null;
}

export interface CitedPoint {
  text: string;
  source_ids: number[];
}

export interface DimensionScore {
  dimension: Dimension;
  score: number;
  rationale: string;
  /** The evidence said little about this dimension: a cautious middle score, not a finding. */
  thin?: boolean;
}

export interface CompanyProfile {
  name: string;
  is_target: boolean;
  tagline: string;
  description: string;
  strengths: CitedPoint[];
  weaknesses: CitedPoint[];
  scores: DimensionScore[];
  /** Its official website, when known (for its icon); absent on older reports. */
  website?: string | null;
}

export type Level = "high" | "medium" | "low";
export type Horizon = "0-6 months" | "6-18 months" | "18+ months";

export interface Risk {
  title: string;
  description: string;
  severity: Level;
  source_ids: number[];
}

export interface Recommendation {
  title: string;
  rationale: string;
  priority: Level;
  horizon: Horizon;
  source_ids: number[];
}

/** What the fact-checker found: every cited claim judged against the passages it cites. */
export interface Verification {
  checked: number;
  supported: number; // backed by their sources as first written
  corrected: number; // rewritten after the check, then backed
  removed: number; // not backed, and taken out
  unchecked: number; // couldn't be checked (a failed call), kept unverified
  double_checked?: number; // passed, then checked again by a second, stronger model
  prose_checked?: number; // uncited parts (headline, summary, ...) checked against the claims
  prose_rewritten?: number;
  prose_unchecked?: number;
}

export interface RunStats {
  model: string;
  research_rounds: number;
  queries: string[];
  duration_seconds: number;
  input_tokens: number;
  output_tokens: number;
  verification?: Verification | null; // absent on older reports, and when the fact-check is off
  pipeline?: "v1" | "v2" | null; // which pipeline wrote it; absent: v1 (older reports)
  cut_short?: string[] | null; // companies whose researcher ran out of time and was stopped
}

/** A product or product line, with its sales as the sources state them (backend/app/schemas.py). */
export interface ProductLine {
  name: string;
  description: string;
  sales: string;
  source_ids: number[];
}

export interface Report {
  schema_version: number;
  slug: string;
  company: string;
  /** The official website it was asked for by ("nvidia.com"); absent on older reports. */
  website?: string | null;
  sector: string;
  generated_at: string;
  headline: string;
  executive_summary: string;
  sector_overview: string;
  key_findings: CitedPoint[];
  companies: CompanyProfile[];
  /** The company's products and product lines, biggest first, with their sales; absent on older reports. */
  products?: ProductLine[];
  swot: { strengths: CitedPoint[]; weaknesses: CitedPoint[]; opportunities: CitedPoint[]; threats: CitedPoint[] };
  risks: Risk[];
  recommendations: Recommendation[];
  conclusion: string;
  sources: Source[];
  stats: RunStats;
  /** Set when parts are left out for a free account; absent or null for the whole report. */
  locked?: Locked | null;
  /** The competitors the person who asked chose; absent or null when the AI chose them. */
  chosen_competitors?: string[] | null;
}

/** What a free (Starter) account doesn't see of a report: shown as "Upgrade to Pro" placeholders. */
export interface Locked {
  plan: "pro";
  rivals: number; // competitors profiled in the full report, not shown
  risks: number;
  recommendations: number;
  /** Points in the full report's SWOT. */
  swot?: number;
  /** Sources the parts shown cite: the free copy lists none, and cites none. */
  sources?: number;
}

export interface ReportSummary {
  slug: string;
  company: string;
  website?: string | null; // its official website, for the card's icon
  sector: string;
  headline: string;
  competitors: string[];
  model: string;
  generated_at: string;
  featured: boolean;
  expires_at: string | null; // null: never expires (featured)
}

export interface ReportList {
  featured: ReportSummary[];
  recent: ReportSummary[];
}

export interface Meta {
  version: string; // release name, e.g. "v0.1.1-c88f300", or "dev"
  model: string;
  /** Error tracking for the site (src/lib/errorTracking.ts); null: off. */
  sentry?: { dsn: string; environment: string; release: string; traces_sample_rate: number } | null;
  /** Google Analytics, for visitors who accept it (src/lib/analytics.ts); null: off. */
  analytics?: { measurement_id: string } | null;
}

/** Each rival's own report, for a report's page (backend/app/rival_reports.py). */
export interface RivalReports {
  /** Getting a rival's report costs nothing here: whoever created this report, on a paid plan. */
  free: boolean;
  /** It would, with Pro: a free account that created this report. */
  upgrade: boolean;
  rivals: { name: string; website: string | null; slug: string | null }[];
}

export type CreateReportResponse = { status: "ready"; slug: string } | { status: "queued"; job_id: string };

export type Step = "plan" | "research" | "review" | "score" | "draft" | "verify";

export interface ProgressEvent {
  step: Step;
  status: "started" | "progress" | "completed";
  message: string;
  data: Record<string, unknown>;
}

export interface FailedEvent {
  /** What happened, in plain words. */
  message: string;
  kind: "invalid_company" | "pipeline" | "service" | "timeout" | "internal" | "rate_limited" | "expired";
  /** What to do about it. */
  hint?: string;
  /** The technical cause, e.g. what the search or AI provider said (secrets removed). */
  detail?: string;
  /** The pipeline step that failed. */
  step?: Step;
  /** The external service at fault ("Tavily", "OpenAI"). */
  service?: string;
}

export type Role = "visitor" | "admin";

/** The account signed in. */
export interface VisitorIdentity {
  kind: "google" | "email";
  name: string;
  email: string;
}

export interface AccessState {
  required: boolean; // accounts are set up, so the app needs one
  granted: boolean; // signed in, or nothing to sign in to
  role: Role | null;
  google?: boolean; // Google sign-in is set up
  email?: boolean; // so are email-and-password accounts
  logins?: boolean; // people may sign in and sign up (false: paused, the site is in beta)
  report_emails?: boolean; // finished reports are emailed as PDFs to the accounts that asked
  identity?: VisitorIdentity | null;
}

/** A report an account generated. `company` is null once it has expired from the cache. */
export interface OwnedReport {
  slug: string;
  generated_at: string;
  company: string | null;
}

/** A Google or email account. */
export interface Account {
  key: string;
  kind: "google" | "email";
  name: string;
  email: string;
  first_seen: string | null;
  last_seen: string | null;
  sign_ins: number;
  visits: number;
  views: number;
  reports: OwnedReport[]; // newest first
  plan?: PlanName | null;
  plan_source?: "stripe" | "admin" | "team" | null;
  plan_subscribed?: boolean; // a live Stripe subscription, even if the admin set the plan
}

/** One account in the admin's Users view (backend/app/admin_users.py). */
export interface SeenIp {
  ip: string;
  events: number; // events logged from it
  first_seen: string | null; // the earliest the activity log still has
  last_seen: string;
}

export interface UserRow {
  key: string;
  kind: "google" | "email";
  name: string;
  email: string;
  admin: boolean;
  plan: PlanName;
  plan_source: "stripe" | "admin" | "team" | null;
  subscribed: boolean;
  team: "owner" | "member" | null;
  first_seen: string | null;
  last_seen: string | null;
  sign_ins: number;
  visits: number;
  views: number;
  reports: number; // generated, ever
  used: number; // this period (Starter: ever)
  limit: number | null; // null: no limit
  period: "month" | "total";
  watches: number;
  tracked: number;
  api_keys: number;
  user_agent: string;
  ips: SeenIp[]; // most recently seen first
}

/** "login" and "guest" are only in older entries, from access codes and guests. */
export type AccessEventKind = "login" | "google" | "email" | "guest" | "visit" | "view_report" | "generate" | "logout" | "failed";

export interface AccessEvent {
  at: string;
  event: AccessEventKind;
  who: string | null; // the account ("google:<sub>", "email:<id>"); null if not signed in (older entries: a code)
  label: string; // the account's name, or "Not signed in"
  ip: string;
  user_agent: string;
  detail: string;
  person?: string; // the account's name
  email?: string;
}

export interface NewPlanRequest {
  plan: "starter" | "pro" | "executive" | "team" | "enterprise";
  billing: "monthly" | "annual";
  email: string;
  name?: string;
  company?: string;
  note?: string;
}

/** A plan chosen on the pricing page (billing isn't connected yet). */
export interface PlanRequest extends Required<Pick<NewPlanRequest, "plan" | "billing" | "email">> {
  id: string;
  name: string | null;
  company: string | null;
  note: string | null;
  created_at: string;
  account: string | null; // "google:<sub>" or "email:<id>" when signed in
  ip: string;
}

/** A key for the public API (/api/v1). The secret is only ever in a NewApiKey. */
export interface ApiKey {
  id: string;
  name: string;
  account: string; // "google:<sub>" or "email:<id>"
  created_at: string;
  created_by: "self" | "admin";
  hint: string; // "cmp_live_Ab3x…"
  last_used_at: string | null;
  last_ip: string | null;
  requests: number;
  reports_started: number;
}

export interface NewApiKey extends ApiKey {
  secret: string;
}

/** The admin panel's report history (backend/app/archive_api.py). */
export interface ArchiveCompany {
  key: string; // the slug of its newest version
  company: string;
  sector: string;
  versions: number;
  first: string;
  last: string;
  latest_id: number;
  latest_average: number | null;
}

export interface ArchiveVersion {
  id: number;
  slug: string;
  company: string;
  generated_at: string;
  model: string;
  headline: string;
  sources: number;
  research_rounds: number;
  duration_seconds: number;
  /** The company's own score on each dimension. */
  scores: Partial<Record<Dimension, number>>;
  average: number | null;
  rivals: { name: string; average: number | null }[];
}

export interface ArchiveHistory {
  key: string;
  company: string;
  sector: string;
  versions: ArchiveVersion[]; // oldest first
}

/** Your plan, this month's usage and what the plan includes (backend/app/billing.py). */
export type PlanName = "starter" | "pro" | "executive" | "team" | "enterprise";

export interface AccountInfo {
  account: string | null;
  kind: "google" | "email" | "open"; // open: no accounts set up (local development)
  plan: {
    plan: PlanName;
    status: string | null; // Stripe's subscription status
    source: "stripe" | "admin" | "team" | null; // team: the plan of the team they're a member of
    period_end: number | null; // unix seconds
    has_customer: boolean;
    subscribed?: boolean; // a live Stripe subscription, even if the plan was set by hand
  };
  /** Credits (backend/app/billing.py): spent and the allowance; period "total": Starter's, for the
   * life of the account; "month": a paid plan's. What a report and an article cost. */
  usage: {
    month: string;
    used: number;
    limit: number | null;
    period?: "month" | "total";
    report_cost?: number;
    article_cost?: number;
  };
  /** Competitors this account may choose for one report (plan and custom terms). */
  rivals?: number;
  api: boolean;
  watches: number; // how many companies the plan may watch
  /** How many companies the plan may track for signals (0: not on this plan, or signals are off). */
  tracked?: number;
  billing_enabled: boolean;
  /** Executive is paid by card (its Stripe prices exist), not by request. */
  executive_checkout?: boolean;
}

/** One lookup checked for a tracked company (backend/app/signals/store.py). */
export interface SignalProbe {
  source: string;
  arg: string;
  label: string; // "SEC: TESLA, INC. (CIK 1318605)"
}

/** A tracked company (backend/app/signals/api.py): what's checked, and when. */
export interface TrackedCompany {
  key: string;
  name: string;
  website: string | null;
  probes: SignalProbe[];
  checks: { source: string; next_at: string; last_at: string | null; last_error: string | null }[];
  since: string;
}

/** Something that changed at a tracked company (backend/app/signals/rules.py). */
export interface Signal {
  id: number;
  company_key: string;
  company: string;
  source: string; // filings | jobs | apps | github | news | pricing | research
  kind: string;
  subject: string;
  title: string;
  detail: string;
  evidence_url: string | null;
  /** 1 (trivia) to 5 (act on it). */
  score: number;
  category: string;
  occurred_at: string | null; // the day it happened, when the source says
  detected_at: string;
  /** The rules' score, when triage refined it (backend/app/signals/triage.py). */
  rule_score?: number | null;
  /** Why it matters, from triage: plain text, grounded in the evidence. */
  why?: string | null;
  /** The same story in other outlets. */
  also?: { url: string; outlet: string }[];
  /** Your (team's) 👍 true / 👎 false on it; labels for the signals evals. */
  feedback?: boolean | null;
}

/** What changed between a report's previous version and this one (backend/app/signals/api.py). */
export interface ChangesSince {
  since: string | null;
  signals: Signal[];
}

/** Admin: the Signals numbers on Performance (backend/app/signals/store.py, metrics). */
export interface SignalsMetrics {
  days?: number;
  tracked?: number;
  signals?: number;
  high?: number;
  triaged?: number;
  why?: number;
  why_dropped?: number;
  refined?: number;
  /** [day, signals, scored 4 and up], oldest first. */
  per_day?: [string, number, number][];
  by_source?: { source: string; signals: number; useful: number; not_useful: number }[];
  checks?: { source: string; checks: number; failing: number }[];
  evals: {
    at: string;
    cases: number;
    precision: number | null;
    recall: number | null;
    score_agreement: number | null;
    grounding: number | null;
    whys: number;
    results: { case: string; problems: string[] }[];
  }[];
}

/** Your signals alerts (backend/app/signals/api.py): the digest and the Slack threshold. */
export interface AlertSettings {
  digest: "weekly" | "daily" | "off";
  slack_min_score: 0 | 3 | 4 | 5;
  slack_connected: boolean;
  email: boolean;
}

export interface SignalFeed {
  signals: Signal[];
  tracked: number;
}

/** A company re-researched every month (backend/app/watches.py). */
export interface Watch {
  slug: string;
  company: string;
  website?: string | null;
  added_at: string;
  next_at: string;
  last_run_at: string | null;
  frequency?: "monthly" | "weekly";
}

/** A team on the Team or Enterprise plan (backend/app/teams.py). */
export interface TeamMember {
  account: string;
  name: string;
  email: string;
  owner: boolean;
  admin?: boolean;
}

export interface TeamView {
  name: string;
  role: "owner" | "member";
  /** False while the owner's plan isn't Team or Enterprise: nothing is shared. */
  active: boolean;
  /** People the plan allows, the owner included. */
  seats: number;
  members: TeamMember[];
  /** Addresses invited, not joined yet (the owner and admins see these). */
  invites: string[];
  /** This account may invite and remove people: the owner, or an admin. */
  can_manage?: boolean;
  /** The plan lets the owner make admins (Enterprise). */
  admins_allowed?: boolean;
}

/** A team's reports this month, by person (backend/app/teams.py). */
export interface TeamUsage {
  month: string;
  used: number;
  limit: number | null;
  people: { account: string; name: string; email: string; reports: number }[];
}

/** Custom terms on top of an account's plan (backend/app/billing.py); null keeps the plan's limit. */
export interface Terms {
  credits: number | "unlimited" | null; // a month (a report is 100)
  seats: number | null;
  watches: number | null;
  rivals: number | null;
}

export interface TeamState {
  team: TeamView | null;
  /** A team waiting for this account to accept. */
  invitation: { team: string; owner_name: string } | null;
  /** On Team or Enterprise, without a team yet. */
  can_create: boolean;
}

/** An answer to a question about a report (backend/app/ask.py). */
export interface AskAnswer {
  sentences: { text: string; source_ids: number[] }[];
  /** The report's sources don't cover the question. */
  verified?: boolean;
  unanswerable: boolean;
  /** Sentences left out because the fact-check didn't find them backed. */
  removed: number;
  /** Questions left this month; null for no limit. */
  remaining: number | null;
}

/** The public quality page's figures (backend/app/quality.py). */
export interface Quality {
  reports: number; // read: the latest 5,000 at most
  archived_reports?: number; // in the archive in all
  fact_checked_reports: number;
  claims_checked: number; // cited claims that got a verdict
  claims_unchecked?: number; // cited claims the checker couldn't judge
  backed_as_written: number;
  corrected: number;
  removed: number;
  avg_sources: number;
  avg_searches: number;
  avg_seconds: number;
  avg_rivals: number;
  source_domains: number;
  first_report: string | null;
  last_report: string | null;
  months: { month: string; reports: number; checked: number; backed_as_written: number | null }[];
  updated_at: string;
}

/** A one-page sales battlecard against one rival (backend/app/battlecards.py). */
export interface Battlecard {
  report_slug: string;
  company: string;
  rival: string;
  rival_website: string | null;
  generated_at: string;
  summary: string;
  why_we_win: CitedPoint[];
  why_they_win: CitedPoint[];
  pricing: CitedPoint[];
  objections: { objection: string; response: string; source_ids: number[] }[];
  landmines: CitedPoint[];
  recent_moves: CitedPoint[];
  checked: number;
  removed: number;
  sources: Source[];
}

/** Admin: the server tasks (backend/app/admin_tasks.py). */
export interface ServerTask {
  id: string;
  title: string;
  description: string;
  /** What it's the same as, run on the droplet. */
  command: string;
  effect: "read-only" | "writes" | "costs money";
  /** The heading it's under on the page (backend/app/admin_tasks.py). */
  group: "evals" | "data" | "backups";
  cost: string | null;
  params: "report_ids" | "note" | null;
  /** The panel offers a choice of eval cases (a development set). */
  choose_cases?: boolean;
}

export interface TaskRun {
  id: string;
  task: string;
  title: string;
  status: "queued" | "running" | "done" | "failed";
  progress: number; // 0-100
  message: string;
  params: { report_ids?: number[] };
  started_at: string;
  finished_at: string | null;
  log: string[];
  result: unknown;
  has_download: boolean;
}

/** One eval case's measurements (backend/evals/run.py). */
export interface EvalResult {
  case: string;
  ok: boolean;
  rivals: number;
  claims: number;
  uncited: number;
  bad_citations: number;
  backed_as_written: number | null;
  corrected: number;
  removed: number;
  precision: number | null;
  judged: number;
  seconds: number;
  tokens: number;
  error: string | null;
  /** Structured lookups the researchers made, and of them the ones the case had no saved answer for (newer runs). */
  lookups?: number;
  missed?: number;
  /** Of the important facts the judge picked from a sample of the case's pages, the share the report states (v0.1.133+). */
  recall?: number | null;
  recall_facts?: number;
  /** The final claims the judge rejected, and why (v0.1.136+). */
  rejected?: { where: string; problem: string; note: string; claim: string }[];
  /** By report section: [claims judged, claims supported] (v0.1.136+). */
  by_section?: Record<string, [number, number]>;
  /** The fact-checker graded against the judge, positive = "not supported" (v0.1.136+). */
  checker?: Confusion | Record<string, never>;
  first_checker?: Confusion | Record<string, never>;
}

/** A confusion matrix whose positive class is "not supported" (backend/evals/run.py). */
export interface Confusion {
  tp: number;
  fp: number;
  fn: number;
  tn: number;
}

/** A classifier's scores from its confusion matrix. */
export interface ClassifierScores extends Confusion {
  accuracy: number;
  precision: number | null;
  recall: number | null;
  f1: number | null;
}

/** A run's figures over its cases (backend/evals/run.py metrics; v0.1.136+). */
export interface EvalMetrics {
  precision: number | null;
  backed_as_written: number | null;
  recall: number | null;
  f1: number | null;
  f05: number | null;
  checker: ClassifierScores | null;
  first_checker: ClassifierScores | null;
  by_section: Record<string, { judged: number; precision: number }>;
  judge_problems: Record<string, number>;
}

export interface EvalRun {
  at: string;
  passed: boolean;
  problems: string[];
  results: EvalResult[];
  baseline: {
    precision?: number | null;
    backed_as_written?: number | null;
    recall?: number | null;
    source?: "repo" | "server";
    /** A development run's baseline: the baseline's figures over its `cases` of `of`. */
    cases?: number;
    of?: number;
  };
  /** A development run on some of the cases: not a baseline, nor a release's figures. */
  subset?: boolean;
  /** How many cases the whole set had, for a development run. */
  set_size?: number;
  metrics?: EvalMetrics;
  models?: Record<string, string>;
  release?: string | null;
  note?: string | null;
}

/** Admin: a case in the eval set (backend/app/admin_evals.py). */
export interface EvalCase {
  name: string;
  company: string;
  sector: string;
  pages: number;
  /** Structured lookups saved with the case, replayed on every run. */
  lookups: number;
  /** The archived report it came from (null for older cases). */
  report_id: number | null;
  /** "repo": backend/evals/cases/; "server": added or edited from the admin panel. */
  where: "repo" | "server";
  website?: string | null;
  /** The fewest rivals a report on it must profile. */
  min_rivals?: number;
  /** The repo has a case of this name: a server one is an edit that replaces it. */
  in_repo?: boolean;
  /** Left out of runs until restored (a repo case can't be deleted on the server). */
  excluded?: boolean;
  /** Its figures in the latest eval run that had it. */
  last?: {
    at: string;
    ok: boolean;
    precision: number | null;
    recall: number | null;
    backed_as_written: number | null;
    claims: number | null;
  } | null;
}

/** One eval case in full (GET /api/admin/evals/cases/{name}). */
export interface EvalCaseDetail extends EvalCase {
  page_list: { title: string; url: string; chars: number; preview: string }[];
  lookup_names: string[];
}

export interface EvalCaseEdit {
  company?: string;
  website?: string;
  sector?: string;
  min_rivals?: number;
  /** Pages to drop, by url. */
  drop_pages?: string[];
}

export interface Distribution {
  median: number | null;
  p95: number | null;
  mean: number | null;
}

/** Admin: the Performance screen (backend/app/admin_metrics.py). */
/** A company found by name, to choose which one a report is about (backend/app/company_facts.py). */
export interface CompanyCandidate {
  name: string;
  description: string | null;
  /** Its official website's host: what the report is made from. */
  website: string;
}

/** Facts about a report's company, from Wikidata and Wikipedia (backend/app/company_facts.py). */
export interface Money {
  amount: number;
  /** An ISO code ("USD"), or the currency's name. */
  currency: string;
  /** "2026-11-29", "2025-01" or "2025". */
  as_of: string | null;
}

export interface CompanyFacts {
  name: string;
  description: string | null;
  ceo: string[];
  founded: string | null;
  founders: string[];
  headquarters: string | null;
  employees: number | null;
  employees_as_of: string | null;
  industry: string[];
  listings: { exchange: string; ticker: string }[];
  market_cap: Money | null;
  revenue: Money | null;
  parent: string | null;
  wikidata_url: string;
  wikipedia_url: string | null;
  extract: string | null;
  fetched_at: string;
}

/** Who created a report version (backend/app/admin_reports.py). */
export interface ReportCreator {
  key: string;
  kind: "google" | "email" | "legacy";
  name: string;
  email: string;
}

/** One archived version, on Admin → All reports. */
export interface AdminReportRow {
  id: number;
  slug: string;
  company: string;
  sector: string;
  website: string | null;
  generated_at: string;
  model: string;
  rivals: string[];
  sources: number;
  seconds: number;
  tokens: number;
  checked: number | null;
  backed: number | null;
  precision: number | null;
  requested_as: string | null;
  created_by: ReportCreator | null;
  /** The IP address the run was asked for from; null for versions from before 5 Dec 2026. */
  created_ip: string | null;
  also_had: number;
  current: boolean;
  featured: boolean;
}

export interface AdminReportPage {
  total: number;
  archived: number;
  reports: AdminReportRow[];
  creators: [ReportCreator, number][];
}

export interface JudgedReport {
  version: number;
  slug: string;
  company: string;
  at: string;
  judged: number;
  supported: number;
  precision: number | null;
}

export interface Metrics {
  reports: {
    total: number;
    last_30_days: number;
    seconds: Distribution;
    tokens: Distribution;
    searches: Distribution;
    sources: Distribution;
    rivals: Distribution;
    fact_checked: number;
    claims_checked: number;
    backed_as_written: number;
    corrected: number;
    removed: number;
    per_day: [string, number][];
    models: Record<string, number>;
  };
  failures: { step: string; kind: string; service: string; count: number }[];
  failures_per_day: [string, number][];
  evals: EvalRun[];
  eval_baseline: {
    precision: number | null;
    backed_as_written: number | null;
    note?: string | null;
    /** "server": accepted in the admin panel; "repo": backend/evals/baseline.json. */
    source?: "repo" | "server";
    /** The newest eval run it was accepted from (server baselines). */
    run_at?: string | null;
    /** How many runs it's the mean of (server baselines). */
    runs?: number | null;
  } | null;
  /** The independent judge's checks of each new report (backend/app/monitoring.py). */
  monitoring: {
    reports: number;
    claims: number;
    precision: number | null;
    /** [day, precision that day (null: none judged), reports judged], oldest first. */
    per_day: [string, number | null, number][];
    recent: JudgedReport[];
  };
  running: number;
  waiting: number;
  updated_at: string;
}

/** The front page's briefing and the ticker under the header (backend/app/briefing.py). */
export interface BriefingStory {
  /** The report it's in. */
  slug: string;
  /** That report's company. */
  report: string;
  /** Whose news it is: the report's company or one of its rivals. */
  company: string;
  title: string;
  /** The headline shortened, for the ticker. */
  short: string;
  summary: string | null;
  outlet: string;
  /** YYYY-MM-DD */
  day: string;
  /** The article itself. */
  url: string;
  /** A thumbnail is stored (GET /api/news-image?url=). */
  image: boolean;
  /** A large copy too (&size=large). */
  large: boolean;
  /** "article": written from a report (backend/app/articles.py); `url` is its page on the site,
   * `day` when it was written. Only on All Stories. */
  kind?: "news" | "article";
}

export interface TickerItem {
  kind: "figure" | "news" | "signal";
  company: string;
  text: string;
  value: string | null;
  /** "+15.1%", "+2" */
  change: string | null;
  up: boolean | null;
  /** The report a figure opens (signals open the Signals page). */
  slug: string | null;
  /** The article a headline opens, in a new tab. */
  url?: string | null;
}

export interface BriefingHighlight {
  kind: "headline" | "growth" | "score" | "risk";
  slug: string;
  company: string;
  title: string;
  detail: string | null;
  value: string | null;
  change: string | null;
  up: boolean | null;
}

export interface BriefingSignal {
  company: string;
  title: string;
  score: number;
  source: string;
  day: string | null;
  url: string | null;
}

/** Every story the front page draws on (backend/app/briefing.py: GET /api/briefing/stories). */
export interface AllStories {
  stories: BriefingStory[];
  story_count: number;
  companies: number;
}

/** The front page's lead: the newest article written from a report (backend/app/articles.py). */
export interface BriefingArticle {
  slug: string;
  company: string;
  sector: string;
  headline: string;
  dek: string;
  image: boolean;
  image_alt: string;
  written_at: string;
}

/** The Monday brief (backend/app/brief.py). */
export interface BriefItem {
  company: string;
  what: string;
  why: string;
  action: string;
}

export interface Brief {
  headline: string;
  items: BriefItem[];
  closing: string;
  week: string;
  written_at: string;
  me: string | null;
  signals: number;
  model: string;
}

export interface BriefState {
  status: "ready" | "none" | "locked";
  brief: Brief | null;
}

/** Your company (backend/app/your_company.py): every report framed against it. */
export interface MyCompany {
  website: string;
  name: string;
  /** Its board decks' brand colour ("#1e5ed8"), if chosen. */
  color?: string | null;
}

export interface TakeMove {
  title: string;
  why: string;
}

/** What a report means for your company. */
export interface Take {
  headline: string;
  standing: string;
  threats: string[];
  opportunities: string[];
  moves: TakeMove[];
  slug: string;
  company: string;
  me: string;
  website: string;
  covered: boolean;
  model: string;
}

export interface ForYou {
  status: "ready" | "none" | "no_company";
  take: Take | null;
  company: MyCompany | null;
}

/** Whether a report is kept off the front page (backend/app/briefing.py: a paid account's is,
 * by default) and whether this viewer may show it there. */
export interface FrontPage {
  private: boolean;
  shown: boolean;
  can_change: boolean;
}

/** A one-page news article written from a report (backend/app/articles.py). */
export interface Article {
  slug: string;
  company: string;
  sector: string;
  version: number;
  report_date: string;
  written_at: string;
  headline: string;
  dek: string;
  paragraphs: string[];
  image: boolean;
  image_alt: string;
  model: string;
  dropped: number;
}

export interface ArticleState {
  status: "ready" | "writing" | "failed" | "none" | "locked";
  article: Article | null;
  message: string | null;
  /** Credits this read cost: an account's first read of the article. */
  charged?: number;
}

export interface Briefing {
  generated_at: string;
  /** The top stories lead with the viewer's market (their reports, their company). */
  personal?: boolean;
  /** When there is one, it leads instead of `lead`. */
  article?: BriefingArticle | null;
  lead: BriefingStory | null;
  stories: BriefingStory[];
  highlights: BriefingHighlight[];
  ticker: TickerItem[];
  story_count: number;
  companies: number;
  /** null: not on the viewer's plan (Starter). */
  signals: BriefingSignal[] | null;
  /** On Starter: how many signals the featured companies had this week. */
  signals_teaser: number | null;
}

/** Choosing the competitors before a report (backend/app/competitors.py). */
export interface CompetitorCandidate {
  name: string;
  website: string | null;
  /** Why it competes, in a sentence. */
  why: string;
}

export interface CompetitorChoices {
  website: string;
  company: string;
  sector: string;
  candidates: CompetitorCandidate[];
  /** Names ticked in advance: what the company's usual report compares. */
  suggested: string[];
  /** How many may be chosen on this plan. */
  max: number;
  /** The report the site already serves for the company, if any. */
  existing: string | null;
  /** This account (or its team) can open `existing` already, so opening it uses no report. */
  owned?: boolean;
}

/** One measured effect of an experiment (backend/evals/history/experiments.json). */
export interface ExperimentMeasure {
  metric: string;
  before?: number | null;
  after: number;
  unit: "pct" | "count" | "usd" | "ratio";
  /** Welch's t-test on the run means, against the release before. */
  p?: number | null;
  note?: string;
}

export interface Experiment {
  id: number;
  date: string;
  release?: string;
  kind: "cost" | "pipeline" | "eval-set" | "model" | "prompt" | "data" | "harness" | "measurement";
  title: string;
  observed: string;
  change: string;
  measures: ExperimentMeasure[];
  decision: string;
  lesson?: string;
}

type Spread = { mean: number | null; min: number | null; max: number | null };

/** One release's runs on one judge and case set (evals/history.py release_summaries). */
export interface ReleaseSummary {
  release: string;
  judge: string;
  cases: number;
  runs: number;
  date: string;
  notes: string[];
  precision: Spread;
  backed_as_written: Spread;
  recall: Spread;
  f1: Spread;
  claims: number;
}

/** One eval run as the results history keeps it (evals/history.py summarize_run). */
export interface HistoryRun {
  at: string;
  release: string | null;
  note: string | null;
  models: Record<string, string> | null;
  cases: number;
  subset?: boolean;
  set_size?: number | null;
  failed: number;
  backed_as_written: number | null;
  precision: number | null;
  recall?: number | null;
  f1?: number | null;
  claims: number;
  exclude?: boolean;
  /** Run on the server, not yet merged into the repo's history. */
  server?: boolean;
  /** Counts among a release's figures (a full run, not set aside). */
  comparable: boolean;
}

/** Admin → Model quality (GET /api/admin/evals/history). */
export interface EvalHistory {
  runs: HistoryRun[];
  releases: ReleaseSummary[];
  experiments: Experiment[];
  target: { metric: string; value: number; set: string; why: string } | null;
}

/** One visitor by IP (backend/app/visitors.py). */
export interface Visitor {
  ip: string;
  visits: number;
  first_seen: string;
  last_seen: string;
  last_visit_at: string;
  last_path: string;
  user_agent: string;
  account: string;
}

export interface VisitorList {
  visitors: Visitor[];
  total: number;
  visits: number;
}
