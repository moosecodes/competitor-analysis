/**
 * Dev-only fake API for `npm run dev:mock`: serves the fictional sample report and
 * simulates a job's SSE stream, so the UI can be built and screenshotted without the
 * backend. Never part of the production build.
 *
 *   POST /api/reports {website: "northwind.example"}  -> ready (cached)
 *   POST /api/reports {website: "anything-else.com"}  -> queued, then a ~12s simulated run
 *   POST /api/reports {website: "asdf.com"}           -> queued, then fails as not a company
 *   GET  /api/reports/northwind-robotics/pdf            -> a one-page stand-in PDF
 *   POST /api/access {code: "demo"}                    -> unlocks as a visitor (the lock screen shows first)
 *   POST /api/access {code: "demo-admin"}              -> unlocks as admin, with a sample admin panel
 *   GET  /api/access/google                            -> "signs in" as a sample Google account (no Google involved)
 *   POST /api/access/account/*                         -> email accounts: jane@acme.example / "correct horse battery"
 *                                                         exists; every emailed code is 123456 (nothing is sent)
 */
import type { IncomingMessage, ServerResponse } from "node:http";
import type { Plugin } from "vite";
import { sampleList, sampleReport } from "../src/test/fixture";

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
// The mock's codes are "demo" and "demo-admin" (the real ones live in the server's env).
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
let role: "visitor" | "admin" | null = null;
let identity: { kind: "google" | "email" | "guest"; name: string; email: string } | null = null;
// Email-and-password accounts: every emailed code is 123456 (nothing is sent).
const emailAccounts = new Map([["jane@acme.example", { name: "Jane Doe", email: "jane@acme.example", password: "correct horse battery" }]]);
const pendingSignUps = new Map<string, { name: string; email: string; password: string }>();
const codes: Record<string, unknown>[] = [
  { id: "a1", code: "k7mq-x3vp-9tnd", comment: "Jane Doe, recruiter at Contoso", created_at: ago(50), last_used_at: ago(3), logins: 2, visits: 3,
    ips: [{ ip: "192.0.2.50", count: 4, last_seen: ago(3) }, { ip: "203.0.113.9", count: 1, last_seen: ago(48) }],
    people: [{ name: "Jane Doe", email: "jane@contoso.example", last_seen: ago(3) }], guests: 1 },
  { id: "b2", code: "fabrikam-2026", comment: "Sam Lee, hiring manager at Fabrikam", created_at: ago(26), last_used_at: null, logins: 0, visits: 0, ips: [], people: [], guests: 0 },
];
const accounts = [
  { key: "google:1001", kind: "google", name: "Jane Doe", email: "jane@contoso.example", first_seen: ago(50), last_seen: ago(2.9), sign_ins: 2, visits: 3, views: 4,
    reports: [{ slug: "northwind-robotics", generated_at: ago(3), company: "Northwind Robotics" }, { slug: "tailspin-toys", generated_at: ago(40), company: null }] },
  { key: "guest", kind: "guest", name: "Guest", email: "", first_seen: ago(70), last_seen: ago(20), sign_ins: 5, visits: 9, views: 6,
    reports: [{ slug: "acme", generated_at: ago(21), company: null }] },
];
const agent = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/140.0 Safari/537.36";
const log = [
  { at: ago(2.9), event: "view_report", who: "code:a1", label: "Jane Doe, recruiter at Contoso", ip: "192.0.2.50", user_agent: agent, detail: "northwind-robotics", person: "Jane Doe", email: "jane@contoso.example" },
  { at: ago(2.95), event: "google", who: "code:a1", label: "Jane Doe, recruiter at Contoso", ip: "192.0.2.50", user_agent: agent, detail: "", person: "Jane Doe", email: "jane@contoso.example" },
  { at: ago(3), event: "login", who: "code:a1", label: "Jane Doe, recruiter at Contoso", ip: "192.0.2.50", user_agent: agent, detail: "" },
  { at: ago(20), event: "failed", who: null, label: "Wrong code", ip: "198.51.100.23", user_agent: "curl/8.7", detail: "" },
  { at: ago(48), event: "generate", who: "code:a1", label: "Jane Doe, recruiter at Contoso", ip: "192.0.2.50", user_agent: agent, detail: "Contoso" },
  { at: ago(48.1), event: "login", who: "code:a1", label: "Jane Doe, recruiter at Contoso", ip: "192.0.2.50", user_agent: agent, detail: "" },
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
          return json(res, 200, { required: true, granted: role !== null, role, google: true, email: true, identity: role === "visitor" ? identity : null });
        if (url.startsWith("/api/access/account/") && req.method === "POST") {
          if (!role) return json(res, 401, { detail: "Enter the access code to continue." });
          const body = JSON.parse(await readBody(req)) as Record<string, string>;
          const email = (body.email ?? "").trim().toLowerCase();
          const sent = { expires_in_seconds: 900, resend_after_seconds: 60 };
          const wrongCode = () => json(res, 400, { detail: "That code isn't right, or it has expired. Check the latest email, or ask for a new code." });
          const signIn = (account: { name: string; email: string }) => {
            identity = { kind: "email", name: account.name, email: account.email };
            res.writeHead(204);
            return res.end();
          };
          await sleep(400);
          const path = url.slice("/api/access/account/".length);
          if (path === "register") {
            if ((body.password ?? "").length < 10) return json(res, 422, { detail: "Use at least 10 characters." });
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
        if (url === "/api/access/guest") {
          identity = { kind: "guest", name: "Guest", email: "" };
          res.writeHead(204);
          return res.end();
        }
        if (url.startsWith("/api/access/google")) {
          const next = new URL(url, "http://mock").searchParams.get("next") ?? "/";
          identity = { kind: "google", name: "Jane Doe", email: "jane@contoso.example" };
          res.writeHead(302, { Location: next.startsWith("/") && !next.startsWith("//") ? next : "/" });
          return res.end();
        }
        if (url === "/api/access" && req.method === "POST") {
          const { code } = JSON.parse(await readBody(req)) as { code: string };
          const entered = code.trim().toLowerCase();
          if (entered === "demo-admin") role = "admin";
          else if (entered === "demo" || codes.some((c) => c.code === entered)) role = "visitor";
          else return json(res, 401, { detail: "That code isn't right." });
          return json(res, 200, { role });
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
            account: role ? "guest" : null,
            ip: "127.0.0.1",
          };
          planRequests.unshift(saved);
          return json(res, 201, saved);
        }
        if (url.startsWith("/api/admin/")) {
          if (role !== "admin") return json(res, role ? 403 : 401, { detail: "This needs the admin code." });
          if (url === "/api/admin/codes" && req.method === "GET") return json(res, 200, codes);
          if (url === "/api/admin/log") return json(res, 200, log);
          if (url === "/api/admin/accounts") return json(res, 200, accounts);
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
          if (url === "/api/admin/codes" && req.method === "POST") {
            const body = JSON.parse(await readBody(req)) as { comment: string; code: string | null };
            const created = {
              id: Math.random().toString(16).slice(2, 14),
              code: body.code?.toLowerCase() ?? "q4zr-h8wn-2xcf",
              comment: body.comment,
              created_at: new Date().toISOString(),
              last_used_at: null,
              logins: 0,
              visits: 0,
              ips: [],
              people: [],
              guests: 0,
            };
            codes.unshift(created);
            return json(res, 201, created);
          }
          const patch = url.match(/^\/api\/admin\/codes\/([^/]+)$/);
          if (patch && req.method === "PATCH") {
            const changes = JSON.parse(await readBody(req)) as { comment?: string; code?: string };
            const found = codes.find((c) => c.id === patch[1]);
            if (!found) return json(res, 404, { detail: "No such code." });
            if (changes.comment) found.comment = changes.comment;
            if (changes.code) found.code = changes.code.toLowerCase();
            return json(res, 200, found);
          }
          if (/^\/api\/admin\/reports\/[^/]+\/featured$/.test(url) && req.method === "PUT") {
            res.writeHead(204);
            return res.end();
          }
          const del = url.match(/^\/api\/admin\/codes\/([^/]+)$/);
          if (del && req.method === "DELETE") {
            const i = codes.findIndex((c) => c.id === del[1]);
            if (i >= 0) codes.splice(i, 1);
            res.writeHead(i >= 0 ? 204 : 404);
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
        // Without a code, like the real API: the featured (sample) reports only.
        if (!role && req.method === "GET" && url === "/api/reports") {
          return json(res, 200, { featured: sampleList.featured, recent: [] });
        }
        if (!role && req.method === "GET" && /^\/api\/reports\/[^/]+$/.test(url)) {
          return url.endsWith(`/${sampleReport.slug}`)
            ? json(res, 200, sampleReport)
            : json(res, 404, { detail: "No report for this company yet." });
        }
        if (!role) return json(res, 401, { detail: "Enter the access code to continue." });
        // Your plan: the sample Google and email accounts are on Pro, guests share an allowance.
        if (url === "/api/account" && req.method === "GET") {
          const own = identity && identity.kind !== "guest";
          const kind = role === "admin" ? "admin" : own ? identity!.kind : "guest";
          const plan = kind === "admin" ? "admin" : own ? "pro" : "guest";
          return json(res, 200, {
            account: kind === "admin" ? "admin" : own ? `${identity!.kind}:mock` : "guest",
            kind,
            plan: { plan, status: own ? "active" : null, source: own ? "stripe" : null, period_end: own ? Math.floor(Date.now() / 1000) + 20 * 86400 : null, has_customer: own },
            usage: { month: new Date().toISOString().slice(0, 7), used: own ? 7 : 4, limit: plan === "admin" ? null : own ? 30 : 10 },
            api: own || kind === "admin",
            watches: own || kind === "admin" ? 5 : 0,
            billing_enabled: false,
          });
        }
        if (url === "/api/watches" && req.method === "GET") return json(res, 200, mockWatches);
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
          const account =
            role === "admin" ? "admin" : identity?.kind === "google" ? "google:1001" : identity?.kind === "email" ? "email:2001" : null;
          if (!account) return json(res, 403, { detail: "Sign in with Google or email to create API keys: guests share one account." });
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
  const queries = [
    `${company} market share 2026`,
    `${company} pricing vs competitors`,
    `${company} technology roadmap`,
    `${company} supply chain risks`,
    `${company} customer reviews`,
    `${company} vs Contoso Automation`,
  ];
  progress("research", "started", `Searching the web (${queries.length} queries)`, { round: 1, total: queries.length });
  for (const [i, q] of queries.entries()) {
    await sleep(700);
    progress("research", "progress", q, { completed: i + 1, total: queries.length, results: 5 });
  }
  progress("research", "completed", "27 sources collected", { sources: 27, round: 1 });
  progress("review", "started", "Checking the evidence for gaps");
  await sleep(1500);
  progress("review", "completed", "Filling 2 gaps", { queries: ["a", "b"] });
  progress("research", "started", "Searching the web (2 queries)", { round: 2, total: 2 });
  for (const [i, q] of [`${company} Europe expansion`, `${company} actuator supplier`].entries()) {
    await sleep(700);
    progress("research", "progress", q, { completed: i + 1, total: 2, results: 5 });
  }
  progress("research", "completed", "34 sources collected", { sources: 34, round: 2 });
  progress("draft", "started", "Selecting the most relevant evidence");
  await sleep(800);
  progress("draft", "progress", "Writing the report from 40 passages", { passages: 40 });
  await sleep(2500);
  progress("draft", "completed", "Report drafted");
  send("done", { slug: sampleReport.slug });
  res.end();
}
