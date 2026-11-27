/**
 * Dev-only fake API for `npm run dev:mock`: serves the fictional sample report and
 * simulates a job's SSE stream, so the UI can be built and screenshotted without the
 * backend. Never part of the production build.
 *
 *   POST /api/reports {company: "Northwind Robotics"}  -> ready (cached)
 *   POST /api/reports {company: "anything else"}       -> queued, then a ~12s simulated run
 *   POST /api/reports {company: "asdf"}                -> queued, then fails as not a company
 *   POST /api/access {code: "demo"}                    -> unlocks (the lock screen shows first)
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
const jobs = new Map<string, string>(); // job id -> company
let unlocked = false; // the mock's access code is "demo" (the real one lives in the server's env)

export function mockApi(): Plugin {
  return {
    name: "compete-mock-api",
    configureServer(server) {
      server.middlewares.use(async (req, res, next) => {
        const url = req.url ?? "";
        if (!url.startsWith("/api/")) return next();

        if (url === "/api/health") return json(res, 200, { status: "ok", redis: true, worker: true });
        if (url === "/api/meta") return json(res, 200, { version: "v0.1.1-c88f300", model: "gpt-6-luna" });
        if (url === "/api/access" && req.method === "GET") return json(res, 200, { required: true, granted: unlocked });
        if (url === "/api/access" && req.method === "POST") {
          const { code } = JSON.parse(await readBody(req)) as { code: string };
          if (code.trim() !== "demo") return json(res, 401, { detail: "That code isn't right." });
          unlocked = true;
          res.writeHead(204);
          return res.end();
        }
        if (!unlocked) return json(res, 401, { detail: "Enter the access code to continue." });
        if (url === "/api/reports" && req.method === "GET") return json(res, 200, sampleList);
        if (url.startsWith("/api/reports/")) {
          return url.endsWith(`/${sampleReport.slug}`)
            ? json(res, 200, sampleReport)
            : json(res, 404, { detail: "No report for this company yet." });
        }
        if (url === "/api/reports" && req.method === "POST") {
          const { company } = JSON.parse(await readBody(req)) as { company: string };
          if (company.toLowerCase().startsWith("northwind")) return json(res, 200, { status: "ready", slug: sampleReport.slug });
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

  progress("plan", "started", `Identifying ${company} and its competitors`);
  await sleep(1500);
  if (company.toLowerCase() === "asdf") {
    send("failed", { message: "'asdf' doesn't appear to be a real company.", kind: "invalid_company" });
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
