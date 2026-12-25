/**
 * Dev-only fake API for `npm run dev:mock`: serves the fictional sample report and
 * simulates a job's SSE stream, so the UI can be built and screenshotted without the
 * backend. Never part of the production build.
 *
 *   POST /api/reports {website: "northwind.example"}  -> ready (cached)
 *   POST /api/reports {website: "anything-else.com"}  -> queued, then a ~12s simulated run
 *   POST /api/reports {website: "asdf.com"}           -> queued, then fails as not a company
 *   GET  /api/company-search?q=northwind               -> three invented matches to pick from ("asdf": none)
 *   GET  /api/reports/northwind-robotics/pdf            -> a one-page stand-in PDF
 *   GET  /api/access/google                            -> "signs in" as a sample Google account (no Google involved)
 *   POST /api/access/account/*                         -> email accounts: jane@acme.example and, the admin (with a
 *                                                         sample admin panel), admin@compete.example, both with
 *                                                         "correct horse battery"; anyone can sign up, and every
 *                                                         emailed code is 123456 (nothing is sent)
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";
import { sampleList, sampleReport as fixtureReport } from "../src/test/fixture.ts";
import type { Report } from "../src/api/types.ts";

// The sample with structured data and news beside its pages, so "By the Numbers", "In the News"
// and the primary-data badges show (the tests use the plain fixture).
const n = fixtureReport.sources.length;
const sampleReport: Report = {
  ...fixtureReport,
  sources: [
    ...fixtureReport.sources,
    {
      id: n + 1,
      title: "Northwind Robotics: financials from SEC filings",
      url: "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&company=northwind",
      domain: "sec.gov",
      data: {
        provider: "SEC EDGAR",
        company: "Northwind Robotics",
        rows: [
          { label: "Revenue", value: "FY2024 $1.12B · FY2025 $1.31B · FY2026 $1.58B" },
          { label: "Operating income", value: "FY2024 $96.40M · FY2025 $121.70M · FY2026 $164.20M" },
          { label: "R&D", value: "FY2024 $180.30M · FY2025 $214.90M · FY2026 $251.00M" },
        ],
      },
    },
    {
      id: n + 2,
      title: "Northwind Robotics: open roles (Greenhouse)",
      url: "https://boards.greenhouse.io/northwind",
      domain: "boards.greenhouse.io",
      data: {
        provider: "Job board (Greenhouse)",
        company: "Northwind Robotics",
        rows: [
          { label: "Open roles (2026-12-03)", value: "184" },
          { label: "Roles in Engineering", value: "71" },
          { label: "Roles in Field Operations", value: "38" },
        ],
      },
    },
    {
      id: n + 3,
      title: "Contoso Fleet: App Store ratings and reviews",
      url: "https://apps.apple.com/us/app/id000000",
      domain: "apps.apple.com",
      data: {
        provider: "App Store",
        company: "Contoso Automation",
        rows: [
          { label: "App Store rating", value: "4.6 of 5 (3,210 ratings)" },
          { label: "Recent reviews", value: "3.1 of 5 (latest 50)" },
          { label: "Price", value: "Free" },
        ],
      },
    },
    ...[
      ["2026-11-28", "therobotreport.example", "Northwind Robotics opens a second plant in Ohio"],
      ["2026-11-14", "supplychaindive.example", "Northwind wins a five-year warehouse automation contract"],
      ["2026-10-30", "techwire.example", "Contoso Automation cuts prices on its fleet software"],
    ].map(([day, outlet, title], i) => ({
      id: n + 4 + i,
      title: title!,
      url: `https://${outlet}/news/${i}`,
      domain: outlet!,
      data: {
        provider: "News",
        company: i < 2 ? "Northwind Robotics" : "Contoso Automation",
        rows: [{ label: day!, value: outlet! }],
      },
    })),
  ],
};

// The front page's briefing and the ticker (backend/app/briefing.py), about the invented companies.
const story = (
  company: string, outlet: string, dayAgo: number, title: string, short: string, summary: string, i: number, large = false,
) => ({
  slug: "northwind-robotics", report: "Northwind Robotics", company, title, short, summary, outlet,
  day: new Date(Date.now() - dayAgo * 86_400_000).toISOString().slice(0, 10),
  url: `https://${outlet}/news/story-${i}`, image: true, large,
});
const briefingStories = [
  story("Northwind Robotics", "therobotreport.example", 1, "Northwind Robotics opens a second plant in Ohio, doubling its output",
    "Northwind opens Ohio plant, doubling output",
    "The new site near Columbus will build its autonomous forklifts from March, as orders from large warehouses outpace its first factory.", 0, true),
  story("Contoso Automation", "techwire.example", 1, "Contoso Automation cuts prices on its fleet software by a fifth",
    "Contoso cuts fleet software prices 20%",
    "The price cut targets mid-sized warehouses, where Contoso says it has lost deals to cheaper rivals this year.", 1),
  story("Northwind Robotics", "supplychaindive.example", 2, "Northwind wins a five-year warehouse automation contract",
    "Northwind wins five-year automation deal",
    "The contract covers 14 distribution centres and is Northwind's largest to date.", 2),
  story("Fabrikam Systems", "industryweek.example", 3, "Fabrikam Systems names a new chief executive after a slow year",
    "Fabrikam names new CEO",
    "The board said the new chief will focus on software, after two quarters of falling hardware sales.", 3),
  story("Tailspin Dynamics", "roboticsbiz.example", 4, "Tailspin Dynamics raises $40M to build cheap picking robots",
    "Tailspin raises $40M for picking robots",
    "The start-up plans to sell its arms for a third of the usual price, starting with grocery warehouses.", 4),
];
let myCompany: { website: string; name: string } | null = null; // backend/app/your_company.py

// A report's article (backend/app/articles.py): written ~6 s after it's first asked for, then kept.
const articleStarted = new Map<string, number>();
const ARTICLE_SECONDS = 6;
const mockArticle = (slug: string) => ({
  slug,
  company: fixtureReport.company,
  sector: fixtureReport.sector,
  version: 1,
  report_date: fixtureReport.generated_at,
  written_at: new Date((articleStarted.get(slug) ?? Date.now()) + ARTICLE_SECONDS * 1000).toISOString(),
  headline: "Northwind holds its software lead as Contoso's robots-as-a-service model squeezes prices",
  dek: "The warehouse-automation leader scores best on technology, but the analysis finds its mid-market pricing under pressure.",
  paragraphs: [
    "Northwind Robotics still has the strongest fleet-orchestration software among warehouse-automation vendors, according to a new competitor analysis, but its grip on mid-sized warehouses is loosening as Contoso Automation rents out robots by the month.",
    "The analysis scores Northwind ahead of every rival on technology, crediting software that coordinates mixed fleets of robots from several makers. Large operators have stayed loyal, and Northwind's installed base remains the biggest in the comparison.",
    "The pressure comes from below. Contoso's hardware-as-a-service offer lets smaller warehouses start without a capital budget, and the analysis finds it winning deals Northwind would once have taken by default.",
    "Fabrikam Systems, the incumbent in integrated warehouse systems, competes for the largest sites, while Tailspin Dynamics is selling low-cost picking arms at a fraction of the usual price.",
    "For Northwind, the analysis concludes, the question is whether software alone can justify its premium as rivals compete on how buyers pay rather than on what the robots can do.",
  ],
  image: true,
  image_alt: "Autonomous robots moving between tall shelves in a dim warehouse aisle",
  model: "mock",
  dropped: 0,
});
const articleState = (slug: string) => {
  const at = articleStarted.get(slug);
  if (at === undefined) return { status: "none", article: null, message: null };
  if (Date.now() - at < ARTICLE_SECONDS * 1000) return { status: "writing", article: null, message: null };
  return { status: "ready", article: mockArticle(slug), message: null };
};
const leadArticle = () => {
  const state = articleState("northwind-robotics");
  if (state.status !== "ready" || !state.article) return null;
  const a = state.article;
  return { slug: a.slug, company: a.company, sector: a.sector, headline: a.headline, dek: a.dek, image: a.image, image_alt: a.image_alt, written_at: a.written_at };
};

const mockBriefing = (paid: boolean) => ({
  generated_at: new Date().toISOString(),
  article: leadArticle(),
  lead: leadArticle() ? null : briefingStories[0],
  stories: leadArticle() ? briefingStories.slice(0, 4) : briefingStories.slice(1),
  highlights: [
    { kind: "headline", slug: "northwind-robotics", company: "Northwind Robotics", title: fixtureReport.headline, detail: null, value: null, change: null, up: null },
    { kind: "growth", slug: "northwind-robotics", company: "Northwind Robotics", title: "Revenue FY2025", detail: "From the company's SEC filings, year on year.", value: "$1.31B", change: "+17.0%", up: true },
    { kind: "score", slug: "northwind-robotics", company: "Northwind Robotics", title: "Pricing power", detail: "Out of 10, since its previous report.", value: "4 → 5", change: "+1", up: true },
    ...(paid ? [{ kind: "risk", slug: "northwind-robotics", company: "Northwind Robotics", title: fixtureReport.risks[0]?.title ?? "Price war", detail: fixtureReport.risks[0]?.description ?? null, value: null, change: null, up: null }] : []),
  ],
  ticker: [
    { kind: "figure", company: "Northwind Robotics", text: "Revenue FY2025", value: "$1.31B", change: "+17.0%", up: true, slug: "northwind-robotics" },
    { kind: "news", company: "Northwind Robotics", text: "Northwind opens Ohio plant, doubling output", value: null, change: null, up: null, slug: "northwind-robotics", url: "https://news.example/story-1" },
    ...(paid ? [{ kind: "signal", company: "Northwind Robotics", text: "Open roles up 38%: 184 → 254", value: null, change: null, up: null, slug: null }] : []),
    { kind: "figure", company: "Northwind Robotics", text: "Open roles", value: "184", change: null, up: null, slug: "northwind-robotics" },
    { kind: "news", company: "Contoso Automation", text: "Contoso cuts fleet software prices 20%", value: null, change: null, up: null, slug: "northwind-robotics", url: "https://news.example/story-2" },
    { kind: "figure", company: "Contoso Automation", text: "App Store", value: "4.6★ (12,408)", change: null, up: null, slug: "northwind-robotics" },
    { kind: "news", company: "Fabrikam Systems", text: "Fabrikam names new CEO", value: null, change: null, up: null, slug: "northwind-robotics", url: "https://news.example/story-3" },
    { kind: "figure", company: "Northwind Robotics", text: "Pricing power score", value: "5/10", change: "+1", up: true, slug: "northwind-robotics" },
    { kind: "figure", company: "Fabrikam Systems", text: "Operating income FY2025", value: "$212.4M", change: "-8.3%", up: false, slug: "northwind-robotics" },
    { kind: "news", company: "Tailspin Dynamics", text: "Tailspin raises $40M for picking robots", value: null, change: null, up: null, slug: "northwind-robotics", url: "https://news.example/story-4" },
  ],
  story_count: briefingStories.length,
  companies: 4,
  signals: paid ? mockSignals.slice(0, 4).map((x) => ({ company: x.company, title: x.title, score: x.score, source: x.source, day: x.occurred_at, url: x.evidence_url })) : null,
  signals_teaser: paid ? null : 3,
});
// A stand-in news picture (SVG), so the briefing's thumbnails show without fetching anything.
const newsPicture = (url: string, large: boolean) => {
  const n = [...url].reduce((a, c) => a + c.charCodeAt(0), 0);
  const hue = (n * 47) % 360;
  const [w, h] = large ? [960, 540] : [192, 128];
  return `<svg xmlns="http://www.w3.org/2000/svg" width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="hsl(${hue} 55% 42%)"/><stop offset="1" stop-color="hsl(${(hue + 50) % 360} 60% 22%)"/></linearGradient></defs><rect width="100%" height="100%" fill="url(#g)"/><circle cx="${w * 0.72}" cy="${h * 0.38}" r="${h * 0.32}" fill="hsl(${hue} 80% 70% / .25)"/><rect x="${w * 0.08}" y="${h * 0.62}" width="${w * 0.5}" height="${h * 0.08}" rx="${h * 0.04}" fill="hsl(0 0% 100% / .35)"/></svg>`;
};

// Signals (the Signals page and the Track buttons): two tracked companies, and what changed.
const day = (n: number) => new Date(Date.now() - n * 86_400_000).toISOString();
let mockTracked = [
  {
    key: "northwind-robotics", name: "Northwind Robotics", website: null as string | null,
    probes: [
      { source: "filings", arg: "1000001", label: "SEC: NORTHWIND ROBOTICS INC (CIK 1000001)" },
      { source: "jobs", arg: "greenhouse:northwind", label: "Greenhouse job board: northwind" },
      { source: "news", arg: "Northwind Robotics", label: "News: Northwind Robotics" },
    ],
    checks: [
      { source: "filings", next_at: day(-1), last_at: day(0), last_error: null as string | null },
      { source: "jobs", next_at: day(-1), last_at: day(0), last_error: null as string | null },
      { source: "news", next_at: day(-1), last_at: day(0), last_error: null as string | null },
    ],
    since: day(20),
  },
  {
    key: "contoso-automation", name: "Contoso Automation", website: null as string | null,
    probes: [{ source: "apps", arg: "1", label: "App Store: Contoso Fleet" }],
    checks: [{ source: "apps", next_at: day(-1), last_at: day(0), last_error: null as string | null }],
    since: day(12),
  },
];
const mockSignal = (id: number, key: string, company: string, source: string, title: string, score: number, ago: number, detail = "", url = "https://example.com") => ({
  id, company_key: key, company, source, kind: source, subject: String(id), title, detail, evidence_url: url, score,
  category: "other", occurred_at: day(ago).slice(0, 10), detected_at: day(ago),
});
let mockAlerts = { digest: "weekly", slack_min_score: 4, slack_connected: false, email: true };
const mockSignals = [
  {
    ...mockSignal(6, "northwind-robotics", "Northwind Robotics", "filings", "Filed an 8-K: directors or officers changed", 4, 1, "Items 5.02.", "https://www.sec.gov/"),
    rule_score: null as number | null,
    why: "A leadership change while Northwind leans on one actuator supplier puts its upfront-pricing model under more scrutiny.",
  },
  mockSignal(5, "contoso-automation", "Contoso Automation", "apps", "Contoso Fleet released version 6.2", 2, 2, "Route planning for mixed fleets, and faster sync."),
  {
    ...mockSignal(4, "northwind-robotics", "Northwind Robotics", "jobs", "Open roles up 38%: 184 → 254", 4, 4),
    rule_score: 3 as number | null,
    why: "Hiring this fast suggests Northwind is preparing to serve more sites, where Contoso's subscription pricing competes.",
  },
  mockSignal(3, "northwind-robotics", "Northwind Robotics", "jobs", "Hiring in a new team: Field Robotics (9 roles)", 2, 4),
  {
    ...mockSignal(2, "northwind-robotics", "Northwind Robotics", "news", "Northwind Robotics opens a second plant in Ohio", 2, 6, "therobotreport.example"),
    also: [{ url: "https://supplychaindive.example/n", outlet: "supplychaindive.example" }],
  },
  mockSignal(1, "northwind-robotics", "Northwind Robotics", "research", "Published a paper: Grasping in clutter", 1, 9),
];

const json = (res: ServerResponse, status: number, body: unknown) => {
  res.writeHead(status, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
};

const readBody = (req: IncomingMessage) =>
  new Promise<string>((resolve) => {
    let data = "";
    req.on("data", (c) => (data += c));
    req.on("end", () => resolve(data));
  });

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
const MOCK_PDF = [
  "%PDF-1.4",
  "1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj",
  "2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj",
  "3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>endobj",
  "4 0 obj<</Length 66>>stream",
  "BT /F1 18 Tf 72 760 Td (Mock report PDF: the real one comes from the API) Tj ET",
  "endstream endobj",
  "5 0 obj<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>endobj",
  "trailer<</Root 1 0 R>>",
  "%%EOF",
].join("\n");
const jobs = new Map<string, string>(); // job id -> company
const planRequests: Record<string, unknown>[] = [];
const apiKeys: Record<string, unknown>[] = [];
const newKey = (name: string, account: string, createdBy: "self" | "admin") => {
  const secret = `cmp_live_${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`;
  const key = {
    id: Math.random().toString(16).slice(2, 14),
    name,
    account,
    created_at: new Date().toISOString(),
    created_by: createdBy,
    hint: `${secret.slice(0, 13)}…`,
    last_used_at: null,
    last_ip: null,
    requests: 0,
    reports_started: 0,
  };
  apiKeys.unshift(key);
  return { ...key, secret };
};
// The report history (admin): five versions of the sample report, scores drifting over time.
const archiveDims = (scores: number[]) =>
  Object.fromEntries(
    ["Market position", "Product portfolio", "Technology & innovation", "Pricing power", "Operations & supply chain", "Brand & customer sentiment"].map(
      (d, i) => [d, scores[i]],
    ),
  );
const archiveVersion = (id: number, daysAgo: number, scores: number[], rivals: [string, number][], model = "gpt-6-luna") => ({
  id,
  slug: sampleReport.slug,
  company: sampleReport.company,
  generated_at: new Date(Date.now() - daysAgo * 86_400_000).toISOString(),
  model,
  headline: [
    "Northwind leads on autonomy software but trails Contoso on price.",
    "Northwind's lead in fleet software widens as it signs two large retailers.",
    "Contoso's hardware-as-a-service model starts to pull mid-market sites away from Northwind.",
    "Northwind answers Contoso with subscription pricing; the gap on price narrows.",
    sampleReport.headline,
  ][id - 1]!,
  sources: [7, 9, 8, 11, 9][id - 1]!,
  research_rounds: 2,
  duration_seconds: [71, 64, 58, 62, 58][id - 1]!,
  scores: archiveDims(scores),
  average: scores.reduce((a, b) => a + b, 0) / scores.length,
  rivals: rivals.map(([name, average]) => ({ name, average })),
});
const archiveHistory = {
  key: sampleReport.slug,
  company: sampleReport.company,
  sector: sampleReport.sector,
  versions: [
    archiveVersion(1, 120, [7, 7, 8, 5, 6, 6], [["Contoso Automation", 6.5], ["Fabrikam Systems", 6.2]], "gpt-4o-mini"),
    archiveVersion(2, 90, [8, 7, 9, 5, 6, 7], [["Contoso Automation", 6.6], ["Fabrikam Systems", 6.4]], "gpt-4o-mini"),
    archiveVersion(3, 60, [8, 7, 9, 4, 6, 7], [["Contoso Automation", 7.1], ["Fabrikam Systems", 6.4], ["Tailspin Dynamics", 5.1]]),
    archiveVersion(4, 30, [8, 8, 9, 6, 6, 7], [["Contoso Automation", 7.0], ["Fabrikam Systems", 6.6], ["Tailspin Dynamics", 5.3]]),
    archiveVersion(5, 2, [8, 7, 9, 5, 7, 6], [["Contoso Automation", 6.8], ["Fabrikam Systems", 6.7], ["Tailspin Dynamics", 5.3]]),
  ],
};
const archiveCompanies = [
  {
    key: sampleReport.slug, company: sampleReport.company, sector: sampleReport.sector, versions: 5,
    first: archiveHistory.versions[0]!.generated_at, last: archiveHistory.versions[4]!.generated_at, latest_id: 5,
    latest_average: archiveHistory.versions[4]!.average,
  },
  {
    key: "contoso-automation", company: "Contoso Automation", sector: "Warehouse automation", versions: 2,
    first: new Date(Date.now() - 40 * 86_400_000).toISOString(), last: new Date(Date.now() - 9 * 86_400_000).toISOString(),
    latest_id: 12, latest_average: 6.9,
  },
];
let mockWatches: { slug: string; company: string; added_at: string; next_at: string; last_run_at: string | null }[] = [];
// Who is signed in; the admin is whoever signs in as ADMIN_EMAIL (ADMIN_EMAILS on the server).
const ADMIN_EMAIL = "admin@compete.example";
const STARTER_EMAIL = "starter@acme.example";
let role: "visitor" | "admin" | null = null;
let loginsOpen = true; // Admin → Overview → Sign-ins (backend: /api/admin/logins)
let identity: { kind: "google" | "email"; name: string; email: string } | null = null;
const signInAs = (who: NonNullable<typeof identity>) => {
  identity = who;
  role = who.email === ADMIN_EMAIL ? "admin" : "visitor";
};
// Email-and-password accounts: every emailed code is 123456 (nothing is sent).
const emailAccounts = new Map([
  ["jane@acme.example", { name: "Jane Doe", email: "jane@acme.example", password: "correct horse battery" }],
  [ADMIN_EMAIL, { name: "The Admin", email: ADMIN_EMAIL, password: "correct horse battery" }],
  // On Starter (free): no Signals, and the front page's signals are a locked teaser
  [STARTER_EMAIL, { name: "Sam Starter", email: STARTER_EMAIL, password: "correct horse battery" }],
]);
const pendingSignUps = new Map<string, { name: string; email: string; password: string }>();
const accounts = [
  { key: "google:1001", kind: "google", name: "Jane Doe", email: "jane@contoso.example", first_seen: ago(50), last_seen: ago(2.9), sign_ins: 2, visits: 3, views: 4,
    reports: [{ slug: "northwind-robotics", generated_at: ago(3), company: "Northwind Robotics" }, { slug: "tailspin-toys", generated_at: ago(40), company: null }] },
  { key: "email:e1", kind: "email", name: "Sam Lee", email: "sam@fabrikam.example", first_seen: ago(70), last_seen: ago(20), sign_ins: 5, visits: 9, views: 6,
    reports: [{ slug: "acme", generated_at: ago(21), company: null }] },
];
const agent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0 Safari/537.36";
// Admin → Users (backend/app/admin_users.py)
const users = [
  { key: "google:1001", kind: "google", name: "Jane Doe", email: "jane@contoso.example", admin: false, plan: "pro",
    plan_source: "stripe", subscribed: true, team: null, first_seen: ago(50), last_seen: ago(2.9), sign_ins: 2, visits: 3,
    views: 4, reports: 2, used: 200, limit: 3000, period: "month", watches: 1, tracked: 3, api_keys: 1, user_agent: agent,
    ips: [
      { ip: "192.0.2.50", events: 7, first_seen: ago(50), last_seen: ago(2.9) },
      { ip: "198.51.100.23", events: 2, first_seen: ago(30), last_seen: ago(12) },
    ] },
  { key: "email:e1", kind: "email", name: "Sam Lee", email: "sam@fabrikam.example", admin: false, plan: "starter",
    plan_source: null, subscribed: false, team: null, first_seen: ago(70), last_seen: ago(20), sign_ins: 5, visits: 9,
    views: 6, reports: 1, used: 100, limit: 200, period: "total", watches: 0, tracked: 0, api_keys: 0,
    user_agent: "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1",
    ips: [{ ip: "203.0.113.77", events: 20, first_seen: null, last_seen: ago(20) }] },
];
const jane = { who: "google:1001", label: "Jane Doe", ip: "192.0.2.50", user_agent: agent, person: "Jane Doe", email: "jane@contoso.example" };
const log = [
  { at: ago(2.9), event: "view_report", ...jane, detail: "northwind-robotics" },
  { at: ago(2.95), event: "google", ...jane, detail: "" },
  { at: ago(20), event: "failed", who: null, label: "Not signed in", ip: "198.51.100.23", user_agent: "curl/8.7", detail: "Wrong email or password" },
  { at: ago(48), event: "generate", ...jane, detail: "contoso.example" },
  { at: ago(48.1), event: "visit", ...jane, detail: "" },
];
function ago(hours: number): string {
  return new Date(Date.now() - hours * 3_600_000).toISOString();
}

export function mockApi(): Plugin {
  return {
    name: "compete-mock-api",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        const url = req.url ?? "";
        if (!url.startsWith("/api/")) return next();

        if (url === "/api/health") return json(res, 200, { status: "ok", redis: true, worker: true });
        if (url === "/api/meta") return json(res, 200, { version: "v0.1.1-c88f300", model: "gpt-6-luna" });
        if (url === "/api/access" && req.method === "GET")
          return json(res, 200, { required: true, granted: role !== null, role, google: true, email: true, logins: loginsOpen, identity });
        if (url === "/api/admin/logins") {
          if (req.method === "PUT") loginsOpen = (JSON.parse(await readBody(req)) as { open: boolean }).open;
          return json(res, 200, { open: loginsOpen });
        }
        if (url.startsWith("/api/access/account/") && req.method === "POST") {
          const body = JSON.parse(await readBody(req)) as Record<string, string>;
          const email = (body.email ?? "").trim().toLowerCase();
          const sent = { expires_in_seconds: 900, resend_after_seconds: 60 };
          const wrongCode = () => json(res, 400, { detail: "That code isn't right, or it has expired. Check the latest email, or ask for a new code." });
          const signIn = (account: { name: string; email: string }) => {
            signInAs({ kind: "email", name: account.name, email: account.email });
            res.writeHead(204);
            return res.end();
          };
          await sleep(400);
          const path = url.slice("/api/access/account/".length);
          if (path === "register") {
            if ((body.password ?? "").length < 8) return json(res, 422, { detail: "Use at least 8 characters." });
            if (!/[^\p{L}\p{N}\s]/u.test(body.password ?? "")) return json(res, 422, { detail: "Include at least 1 special character, like ! # or ?." });
            const token = `mock-${Math.random().toString(36).slice(2)}-${Date.now()}`;
            pendingSignUps.set(token, { name: body.name.trim(), email, password: body.password });
            return json(res, 202, { ...sent, token });
          }
          if (path === "confirm/resend") return json(res, 202, sent);
          if (path === "confirm") {
            const pending = pendingSignUps.get(body.token);
            if (!pending || body.code.replace(/\D/g, "") !== "123456") return wrongCode();
            emailAccounts.set(pending.email, pending);
            return signIn(pending);
          }
          if (path === "login") {
            const account = emailAccounts.get(email);
            if (!account || account.password !== body.password)
              return json(res, 400, { detail: "That email and password don't match. Check them, or reset your password." });
            return signIn(account);
          }
          if (path === "reset") return json(res, 202, sent);
          if (path === "reset/finish") {
            const account = emailAccounts.get(email);
            if (!account || body.code.replace(/\D/g, "") !== "123456") return wrongCode();
            account.password = body.password;
            return signIn(account);
          }
        }
        if (url.startsWith("/api/access/google")) {
          const next = new URL(url, "http://mock").searchParams.get("next") ?? "/";
          signInAs({ kind: "google", name: "Jane Doe", email: "jane@contoso.example" });
          res.writeHead(302, { Location: next.startsWith("/") && !next.startsWith("//") ? next : "/" });
          return res.end();
        }
        if (url === "/api/access/logout") {
          role = null;
          identity = null;
          res.writeHead(204);
          return res.end();
        }
        if (url === "/api/plan-requests" && req.method === "POST") {
          const body = JSON.parse(await readBody(req)) as Record<string, string>;
          if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test((body.email ?? "").trim())) {
            return json(res, 422, { detail: [{ msg: "Value error, Enter a valid email address." }] });
          }
          const saved = {
            id: `p${planRequests.length + 1}`,
            plan: body.plan,
            billing: body.billing ?? "monthly",
            email: body.email!.trim().toLowerCase(),
            name: body.name || null,
            company: body.company || null,
            note: body.note || null,
            created_at: new Date().toISOString(),
            account: identity ? (identity.kind === "google" ? "google:1001" : "email:e1") : null,
            ip: "127.0.0.1",
          };
          planRequests.unshift(saved);
          return json(res, 201, saved);
        }
        if (url.startsWith("/api/admin/")) {
          if (role !== "admin") return json(res, role ? 403 : 401, { detail: role ? "This needs an admin account." : "Sign in to continue." });
          if (url === "/api/admin/log") return json(res, 200, log);
          if (url === "/api/admin/accounts") return json(res, 200, accounts);
          if (url === "/api/admin/users") return json(res, 200, users);
          if (url.startsWith("/api/admin/users/page")) return json(res, 200, { total: users.length, users });
          if (url === "/api/admin/archive/companies") return json(res, 200, archiveCompanies);
          if (url.startsWith("/api/admin/archive/companies/")) {
            return url.endsWith("/northwind-robotics") ? json(res, 200, archiveHistory) : json(res, 404, { detail: "No archived reports for that company." });
          }
          const archived = /^\/api\/admin\/archive\/reports\/(\d+)$/.exec(url);
          if (archived) {
            const v = archiveHistory.versions.find((x) => x.id === Number(archived[1]));
            if (!v) return json(res, 404, { detail: "No such archived report." });
            return json(res, 200, { ...sampleReport, generated_at: v.generated_at, headline: v.headline, stats: { ...sampleReport.stats, model: v.model } });
          }
          if (/^\/api\/admin\/archive\/reports\/\d+\/pdf$/.test(url)) {
            res.writeHead(200, { "Content-Type": "application/pdf" });
            return res.end(MOCK_PDF);
          }
          if (url === "/api/admin/plan-requests") return json(res, 200, planRequests);
          if (url === "/api/admin/keys" && req.method === "GET") return json(res, 200, apiKeys);
          if (url === "/api/admin/keys" && req.method === "POST") {
            const { name, account } = JSON.parse(await readBody(req)) as { name: string; account: string };
            return json(res, 201, newKey(name, account, "admin"));
          }
          const adminKey = url.match(/^\/api\/admin\/keys\/([^/]+)$/);
          if (adminKey && req.method === "DELETE") {
            apiKeys.splice(apiKeys.findIndex((k) => k.id === adminKey[1]), 1);
            res.writeHead(204);
            return res.end();
          }
          if (/^\/api\/admin\/reports\/[^/]+\/featured$/.test(url) && req.method === "PUT") {
            res.writeHead(204);
            return res.end();
          }
        }
        // The report's PDF (the real one is rendered by the API): a one-page stand-in.
        if (req.method === "GET" && /^\/api\/reports\/[^/]+\/pdf$/.test(url)) {
          if (!url.startsWith(`/api/reports/${sampleReport.slug}/`)) return json(res, 404, { detail: "Not found." });
          await sleep(600);
          res.writeHead(200, {
            "Content-Type": "application/pdf",
            "Content-Disposition": `attachment; filename="${sampleReport.slug}-competitor-analysis.pdf"`,
          });
          return res.end(MOCK_PDF);
        }
        // Each rival's own report (backend/app/rival_reports.py): Contoso's is yours already; the
        // rest are free to get, as for whoever created this report on a paid plan.
        const rivalsOf = url.match(/^\/api\/reports\/([^/]+)\/rivals$/);
        if (role && req.method === "GET" && rivalsOf) {
          const report = rivalsOf[1] === sampleReport.slug ? sampleReport : null;
          if (!report) return json(res, 404, { detail: "Not found." });
          const rivals = report.companies
            .filter((c) => !c.is_target)
            .map((c) => ({
              name: c.name,
              website: `${c.name.toLowerCase().replace(/[^a-z0-9]+/g, "")}.example`,
              slug: c.name === "Contoso Automation" ? "contoso-automation" : null,
            }));
          return json(res, 200, { free: true, upgrade: false, rivals });
        }
        // Signed out, like the real API: the featured (sample) reports only.
        if (!role && req.method === "GET" && url === "/api/reports") {
          return json(res, 200, { featured: sampleList.featured, recent: [] });
        }
        if (!role && req.method === "GET" && /^\/api\/reports\/[^/]+$/.test(url)) {
          return url.endsWith(`/${sampleReport.slug}`)
            ? json(res, 200, sampleReport)
            : json(res, 404, { detail: "No report for this company yet." });
        }
        // Public: the featured companies' latest signals (the landing page's demo)
        if (url === "/api/signals/demo") return json(res, 200, mockSignals.filter((x) => x.score >= 3).slice(0, 4));
        if (url === "/api/briefing/stories") {
          if (!role) return json(res, 401, { detail: "Sign in to continue." });
          const written = leadArticle();
          const all = [
            ...(written
              ? [{ slug: written.slug, report: written.company, company: written.company, title: written.headline, short: written.headline,
                  summary: written.dek, outlet: "Compete", day: written.written_at.slice(0, 10), url: `/r/${written.slug}/article`,
                  image: true, large: true, kind: "article" }]
              : []),
            ...briefingStories,
          ];
          return json(res, 200, { stories: all, story_count: all.length, companies: new Set(all.map((x) => x.company)).size });
        }
        if (url === "/api/briefing") {
          if (!role) return json(res, 401, { detail: "Sign in to continue." });
          return json(res, 200, mockBriefing(identity?.email !== STARTER_EMAIL));
        }
        if (url === "/api/competitors/discover" && req.method === "POST") {
          if (!role || !identity) return json(res, 401, { detail: "Sign in to continue." });
          const body = JSON.parse((await readBody(req)) || "{}") as { website?: string };
          const website = (body.website ?? "").trim().toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0] ?? "";
          if (website === "asdf.com") return json(res, 422, { detail: "asdf.com doesn't look like a company's own website." });
          await sleep(900);
          const northwind = website === "northwind.example";
          const max = role === "admin" ? 8 : identity.email === STARTER_EMAIL ? 2 : 4;
          const candidates = [
            { name: "Contoso Automation", website: "contoso.example", why: "Sells warehouse robots and fleet software to the same large operators." },
            { name: "Fabrikam Systems", website: "fabrikam.example", why: "The incumbent in integrated warehouse systems, competing for big sites." },
            { name: "Tailspin Dynamics", website: "tailspin.example", why: "A low-cost challenger in picking robots, winning mid-sized warehouses." },
            { name: "Litware Robotics", website: "litware.example", why: "Autonomous forklifts for distribution centres in Europe." },
            { name: "Adatum Logistics Tech", website: "adatum.example", why: "Warehouse management software moving into automation." },
            { name: "Proseware Machines", website: "proseware.example", why: "Industrial arms adapted for e-commerce fulfilment." },
            { name: "Woodgrove Automation", website: "woodgrove.example", why: "Conveyor and sortation systems for parcel hubs." },
          ];
          return json(res, 200, {
            website,
            company: northwind ? "Northwind Robotics" : website.split(".")[0]!.replace(/^./, (c) => c.toUpperCase()),
            sector: "Warehouse automation",
            candidates,
            suggested: candidates.slice(0, Math.min(max, northwind ? 3 : 4)).map((c) => c.name),
            max,
            existing: northwind ? "northwind-robotics" : null,
          });
        }
        if (url.startsWith("/api/briefing/open/") && req.method === "POST")
          return json(res, 200, { slug: decodeURIComponent(url.slice("/api/briefing/open/".length)) });
        // The Monday brief (backend/app/brief.py): the admin sees a sample; the sample accounts are on Pro
        if (url === "/api/brief") {
          if (role !== "admin") return json(res, 200, { status: "locked", brief: null });
          return json(res, 200, {
            status: "ready",
            brief: {
              headline: "Contoso's price cut puts your mid-market deals at risk this quarter",
              items: [
                { company: "Contoso Automation", what: "Contoso cut its fleet software price by a fifth.", why: "Mid-sized warehouses are where you win, and price is how they choose.", action: "Review your mid-market pricing before renewals." },
                { company: "Northwind Robotics", what: "Northwind opened a second plant in Ohio, doubling output.", why: "Shorter lead times remove an argument you've used against it.", action: "Lead with service and software in open deals." },
                { company: "Fabrikam Systems", what: "Fabrikam named a new chief executive after a slow year.", why: "A new CEO often resets strategy and pricing within two quarters.", action: "Watch its next earnings call for changes." },
              ],
              closing: "Otherwise a quiet week: no filings or hiring swings worth your time.",
              week: "2026-W50", written_at: new Date().toISOString(), me: myCompany?.name ?? null, signals: 7, model: "mock",
            },
          });
        }
        // Your company and what a report means for it (backend/app/your_company.py)
        if (url === "/api/account/company") {
          if (req.method === "PUT") {
            const body = JSON.parse((await readBody(req)) || "{}") as { website?: string; name?: string };
            const website = (body.website ?? "").trim().toLowerCase().replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0] ?? "";
            myCompany = { website, name: body.name?.trim() || website.split(".")[0]!.replace(/^./, (c) => c.toUpperCase()) };
            return json(res, 200, myCompany);
          }
          if (req.method === "DELETE") {
            myCompany = null;
            res.writeHead(204);
            return res.end();
          }
          return json(res, 200, myCompany);
        }
        const forYou = url.match(/^\/api\/reports\/([^/]+)\/for-you$/);
        if (forYou) {
          if (!myCompany) return json(res, 200, { status: "no_company", take: null, company: null });
          if (req.method !== "POST") return json(res, 200, { status: "none", take: null, company: myCompany });
          await sleep(2500);
          return json(res, 200, {
            status: "ready",
            company: myCompany,
            take: {
              headline: `Northwind's lead in software is ${myCompany.name}'s opening in the mid-market`,
              standing: `The analysis doesn't profile ${myCompany.name}, but it finds mid-sized warehouses under-served by the leaders, who compete on software and scale.`,
              threats: ["Contoso's robots-as-a-service model lowers the cost of switching away from you.", "Northwind's fleet software sets the bar buyers will compare you with."],
              opportunities: ["Mid-sized warehouses that can't justify Northwind's premium.", "Buyers who want hardware without a capital budget."],
              moves: [
                { title: "Price for the mid-market", why: "The analysis finds Northwind's pricing under pressure there." },
                { title: "Offer a monthly plan", why: "Contoso is winning deals by changing how buyers pay." },
                { title: "Partner for fleet software", why: "Software is where the leader's advantage lies." },
              ],
              slug: decodeURIComponent(forYou[1]!), company: fixtureReport.company, me: myCompany.name, website: myCompany.website, covered: false, model: "mock",
            },
          });
        }
        const articleUrl = url.match(/^\/api\/reports\/([^/]+)\/article(\/image)?$/);
        if (articleUrl) {
          const slug = decodeURIComponent(articleUrl[1]!);
          if (slug !== "northwind-robotics") return json(res, 404, { detail: "There's no report at this link that you can open." });
          if (articleUrl[2]) {
            res.writeHead(200, { "Content-Type": "image/svg+xml" });
            return res.end(newsPicture(`article:${slug}`, true));
          }
          if (req.method === "POST" && !articleStarted.has(slug)) articleStarted.set(slug, Date.now());
          const state = articleState(slug);
          return json(res, state.status === "ready" || state.status === "none" ? 200 : 202, state);
        }
        if (url.startsWith("/api/news-image?")) {
          const q = new URL(url, "http://mock").searchParams;
          res.writeHead(200, { "Content-Type": "image/svg+xml" });
          return res.end(newsPicture(q.get("url") ?? "", q.get("size") === "large"));
        }
        if (!role || !identity) return json(res, 401, { detail: "Sign in to continue." });
        // Your plan: every sample account is on Pro, but starter@acme.example.
        if (url === "/api/account" && req.method === "GET") {
          const starter = identity.email === STARTER_EMAIL;
          return json(res, 200, {
            account: `${identity.kind}:mock`,
            kind: identity.kind,
            plan: starter
              ? { plan: "starter", status: null, source: null, period_end: null, has_customer: false }
              : { plan: "pro", status: "active", source: "stripe", period_end: Math.floor(Date.now() / 1000) + 20 * 86400, has_customer: true },
            usage: { month: new Date().toISOString().slice(0, 7), used: starter ? 100 : 710, limit: starter ? 200 : 3000, period: starter ? "total" : "month", report_cost: 100, article_cost: 10 },
            api: !starter,
            watches: starter ? 0 : 5,
            tracked: starter ? 0 : 10,
            billing_enabled: false,
          });
        }
        if (url === "/api/watches" && req.method === "GET") return json(res, 200, mockWatches);
        // Signals: two tracked companies and what changed at them (backend/app/signals/)
        if (url === "/api/tracked" && req.method === "GET") return json(res, 200, mockTracked);
        if (url === "/api/tracked" && req.method === "PUT") {
          const body = JSON.parse((await readBody(req)) || "{}") as { company?: string };
          const name = body.company ?? "Company";
          const key = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
          const added = { ...mockTracked[0]!, key, name, website: null, since: new Date().toISOString() };
          mockTracked = [...mockTracked.filter((t) => t.key !== key), added];
          return json(res, 200, added);
        }
        const trackedPath = /^\/api\/tracked\/([^/]+)$/.exec(url);
        if (trackedPath && req.method === "DELETE") {
          mockTracked = mockTracked.filter((t) => t.key !== decodeURIComponent(trackedPath[1]!));
          res.writeHead(204);
          return res.end();
        }
        if (/^\/api\/signals\/\d+\/feedback$/.test(url) && req.method === "PUT") {
          await readBody(req);
          res.writeHead(204);
          return res.end();
        }
        if (/^\/api\/reports\/[^/]+\/changes$/.test(url))
          return json(res, 200, { since: day(30), signals: mockSignals.filter((x) => x.score >= 3).slice(0, 3) });
        const reportSignals = /^\/api\/reports\/([^/]+)\/signals$/.exec(url);
        if (reportSignals) {
          const keys = new Set(mockTracked.map((t) => t.key));
          return json(res, 200, mockSignals.filter((x) => keys.has(x.company_key) && x.score >= 3).slice(0, 8));
        }
        if (url === "/api/signals/settings") {
          if (req.method === "PUT") mockAlerts = { ...mockAlerts, ...(JSON.parse((await readBody(req)) || "{}") as object) };
          return json(res, 200, mockAlerts);
        }
        if (url.startsWith("/api/signals")) {
          const params = new URL(url, "http://mock").searchParams;
          const min = Number(params.get("min_score") ?? 2);
          const company = params.get("company");
          const keys = new Set(mockTracked.map((t) => t.key));
          const shown = mockSignals.filter((x) => keys.has(x.company_key) && x.score >= min && (!company || x.company_key === company));
          return json(res, 200, { signals: shown, tracked: mockTracked.length });
        }
        const watchPath = /^\/api\/watches\/([^/]+)$/.exec(url);
        if (watchPath) {
          const slug = decodeURIComponent(watchPath[1]!);
          if (req.method === "DELETE") {
            mockWatches = mockWatches.filter((w) => w.slug !== slug);
            res.writeHead(204);
            return res.end();
          }
          const { company } = JSON.parse(await readBody(req)) as { company: string };
          const now = new Date();
          const watch = { slug, company, added_at: now.toISOString(), next_at: new Date(now.getTime() + 30 * 86_400_000).toISOString(), last_run_at: null };
          mockWatches = [...mockWatches.filter((w) => w.slug !== slug), watch];
          return json(res, 200, watch);
        }
        if (url === "/api/account" && req.method === "DELETE") {
          identity = null;
          role = null;
          res.writeHead(204);
          return res.end();
        }
        // Your report history: the same sample versions as the admin's (it's all "yours" here).
        if (url === "/api/history/companies") return json(res, 200, archiveCompanies.slice(0, 1));
        if (url.startsWith("/api/history/companies/")) {
          return url.endsWith("/northwind-robotics")
            ? json(res, 200, archiveHistory)
            : json(res, 404, { detail: "There's no report version here that you can open." });
        }
        const mineVersion = /^\/api\/history\/reports\/(\d+)(\/pdf)?$/.exec(url);
        if (mineVersion) {
          const v = archiveHistory.versions.find((x) => x.id === Number(mineVersion[1]));
          if (!v) return json(res, 404, { detail: "There's no report version here that you can open." });
          if (mineVersion[2]) {
            res.writeHead(200, { "Content-Type": "application/pdf" });
            return res.end(MOCK_PDF);
          }
          return json(res, 200, { ...sampleReport, generated_at: v.generated_at, headline: v.headline, stats: { ...sampleReport.stats, model: v.model } });
        }
        if (url.startsWith("/api/keys")) {
          const account = identity.kind === "google" ? "google:1001" : "email:2001";
          if (req.method === "GET") return json(res, 200, apiKeys.filter((k) => k.account === account));
          if (req.method === "POST") {
            const { name } = JSON.parse(await readBody(req)) as { name: string };
            return json(res, 201, newKey(name, account, "self"));
          }
          const id = url.split("/").pop();
          apiKeys.splice(apiKeys.findIndex((k) => k.id === id), 1);
          res.writeHead(204);
          return res.end();
        }
        if (url.startsWith("/api/company-search")) {
          const q = (new URL(url, "http://mock").searchParams.get("q") ?? "").toLowerCase();
          if (q.includes("asdf")) return json(res, 200, []);
          return json(res, 200, [
            { name: "Northwind Robotics", description: "warehouse robotics company (fictional)", website: "northwindrobotics.example" },
            { name: "Northwind Traders", description: "food wholesaler (fictional)", website: "northwindtraders.example" },
            { name: `${q.replace(/\b\w/g, (c) => c.toUpperCase())} Inc.`, description: "a made-up match", website: `${q.replace(/\W+/g, "") || "acme"}.example` },
          ]);
        }
        if (url === "/api/reports" && req.method === "GET") return json(res, 200, sampleList);
        if (url.startsWith("/api/reports/")) {
          return url.endsWith(`/${sampleReport.slug}`)
            ? json(res, 200, sampleReport)
            : json(res, 404, { detail: "No report for this company yet." });
        }
        if (url === "/api/reports" && req.method === "POST") {
          const body = JSON.parse(await readBody(req)) as { website?: string; company?: string; refresh?: boolean };
          const refresh = body.refresh;
          const company = (body.website ?? body.company ?? "").replace(/^https?:\/\//, "").replace(/^www\./, "").split("/")[0] ?? "";
          if (!body.website && !refresh) return json(res, 422, { detail: "Enter the company's website, like nvidia.com." });
          // Cached, like the real API: Northwind opens straight away (unless it's a regenerate).
          if (company.toLowerCase().startsWith("northwind") && !refresh) {
            return json(res, 200, { status: "ready", slug: sampleReport.slug });
          }
          const id = `mock-${Date.now()}`;
          jobs.set(id, company);
          return json(res, 202, { status: "queued", job_id: id });
        }
        const events = url.match(/^\/api\/jobs\/([^/]+)\/events/);
        if (events?.[1]) return simulate(res, jobs.get(events[1]) ?? "Example Co");
        const job = url.match(/^\/api\/jobs\/([^/]+)$/);
        if (job?.[1] && jobs.has(job[1])) return json(res, 200, { status: "running", company: jobs.get(job[1]) });
        return json(res, 404, { detail: "Not found." });
      });
    },
  };
}

async function simulate(res: ServerResponse, company: string) {
  res.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-cache", Connection: "keep-alive" });
  let id = 0;
  const send = (event: string, data: unknown) => res.write(`id: ${++id}\nevent: ${event}\ndata: ${JSON.stringify(data)}\n\n`);
  const progress = (step: string, status: string, message: string, data: Record<string, unknown> = {}) =>
    send("progress", { step, status, message, data });

  progress("plan", "started", `Reading ${company} to identify the company`);
  await sleep(1500);
  if (company.toLowerCase().startsWith("asdf")) {
    send("failed", { message: `${company} isn't a company's own website.`, kind: "invalid_company" });
    return res.end();
  }
  if (company.toLowerCase().startsWith("quota")) {
    progress("research", "started", "Searching the web (12 queries)", { round: 1, total: 12 });
    await sleep(1200);
    send("failed", {
      kind: "service",
      message: "All 12 web searches failed. The web search service (Tavily) has run out of credits for this billing period.",
      hint: "No new reports can run until the plan renews or is topped up. Cached reports still open.",
      detail:
        "Tavily answered HTTP 432: This request exceeds your plan's set usage limit. Please upgrade your plan or contact support@tavily.com",
      step: "research",
      service: "Tavily",
    });
    return res.end();
  }
  const competitors = ["Contoso Automation", "Fabrikam Systems", "Tailspin Dynamics"];
  progress("plan", "completed", `${company} · Warehouse automation`, { company, sector: "Warehouse automation", competitors });
  // One researcher agent per company, in parallel (pipeline v2): their searches interleave.
  const agents = [company, ...competitors];
  const plans: Record<string, string[]> = {
    [company]: [`${company} market share 2026`, `${company} pricing`, `${company} technology roadmap`, `site:${company} annual report`, `${company} customer reviews`, `${company} supply chain risks`],
    "Contoso Automation": ["Contoso Automation hardware-as-a-service pricing", "Contoso Automation mid-market growth", "Contoso Automation reliability", "Contoso Automation funding 2026"],
    "Fabrikam Systems": ["Fabrikam Systems Europe acquisitions", "Fabrikam Systems revenue 2026", "Fabrikam Systems product line", "Fabrikam Systems customers"],
    "Tailspin Dynamics": ["Tailspin Dynamics picking robots price", "Tailspin Dynamics funding", "Tailspin Dynamics reviews", "Tailspin Dynamics partners"],
  };
  const total = Object.values(plans).reduce((n, q) => n + q.length, 0);
  progress("research", "started", `${agents.length} researchers working in parallel`, { agents, total, round: 1 });
  let completed = 0;
  for (let i = 0; i < 6; i++) {
    for (const agent of agents) {
      const query = plans[agent]?.[i];
      if (!query) continue;
      await sleep(260);
      completed += 1;
      progress("research", "progress", query, { agent, completed, total, results: 5 });
    }
    for (const agent of agents) {
      if (plans[agent]?.length === i + 1) {
        const searches = i + 1;
        progress("research", "progress", `${agent}: done · ${searches} searches, ${searches * 5} pages`, { agent, finished: true, searches, sources: searches * 5, failed: false });
      }
    }
  }
  progress("research", "completed", `${total * 5 - 12} sources collected`, { sources: total * 5 - 12, round: 1, searches: total });
  // Shared scores (backend/app/pipeline/scoring.py): each company on its own, then side by side.
  progress("score", "started", `Scoring ${agents.length} companies on a shared scale`);
  await sleep(500);
  progress("score", "progress", `Scoring ${agents.length - 1} companies on their own evidence; 1 already scored by other reports`);
  await sleep(1200);
  progress("score", "progress", `Comparing all ${agents.length} companies side by side`);
  await sleep(800);
  progress("score", "completed", `${agents.length} companies scored`, { companies: agents.length });
  progress("draft", "started", "Selecting the most relevant evidence");
  await sleep(800);
  progress("draft", "progress", "Writing the report from 40 passages", { passages: 40 });
  await sleep(2500);
  progress("draft", "completed", "Report drafted");
  progress("verify", "started", "Fact-checking 41 claims against their sources", { total: 41 });
  for (const done of [12, 24, 36, 41]) {
    await sleep(500);
    progress("verify", "progress", `Checked ${done} of 41 claims`, { checked: done, total: 41 });
  }
  progress("verify", "progress", "3 not backed by their sources; asking the writer to fix them", { flagged: 3 });
  await sleep(900);
  progress("verify", "progress", "Re-checking 2 corrected claims");
  await sleep(600);
  progress("verify", "completed", "38 of 41 claims backed as written, 2 corrected, 1 removed", {
    checked: 41,
    supported: 38,
    corrected: 2,
    removed: 1,
    unchecked: 0,
  });
  send("done", { slug: sampleReport.slug });
  res.end();
}
