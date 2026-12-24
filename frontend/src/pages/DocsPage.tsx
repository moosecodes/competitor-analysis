import { useState, type ReactNode } from "react";
import { Link } from "react-router";
import { Check, Copy } from "../components/icons";
import { PublicShell } from "../components/PublicShell";
import { useVisitor } from "../hooks/useVisitor";
import { usePageMeta } from "../hooks/usePageMeta";

/*
 * Public API documentation (no code needed). Keep in step with backend/app/public_api.py
 * and apikeys.py: endpoints, limits (REQUESTS_PER_MINUTE, MAX_KEYS_PER_ACCOUNT) and the
 * defaults in config.py (REPORTS_PER_IP_PER_HOUR, TEAM_REPORTS_PER_HOUR, REPORTS_PER_DAY, REPORT_TTL_HOURS).
 */

const SECTIONS = [
  ["overview", "Overview"],
  ["authentication", "Authentication"],
  ["quickstart", "Quickstart"],
  ["list-reports", "List your reports"],
  ["get-report", "Get a report"],
  ["start-report", "Start a report"],
  ["get-job", "Check a run"],
  ["report-object", "The report object"],
  ["errors", "Errors"],
  ["limits", "Limits"],
] as const;

export function DocsPage() {
  const visitor = useVisitor();
  const base = `${typeof window === "undefined" ? "" : window.location.origin}/api/v1`;
  usePageMeta({
    title: "API Docs",
    description:
      "Compete's REST API: start AI competitor analysis reports, follow their progress and fetch the finished reports, with API keys and examples in curl, Python and JavaScript.",
    path: "/docs/api",
  });

  return (
    <PublicShell visitor={visitor} footnote="Compete API, version 1. Questions or a higher limit? Ask when you request a plan.">
      <div className="mx-auto grid max-w-6xl grid-cols-1 gap-10 px-4 pb-24 pt-8 sm:px-6 sm:pt-14 lg:grid-cols-[13rem_1fr]">
        <nav aria-label="On this page" className="hidden lg:block">
          <ul className="sticky top-8 space-y-1 border-l border-line text-sm">
            {SECTIONS.map(([id, label]) => (
              <li key={id}>
                <a href={`#${id}`} className="-ml-px block border-l border-transparent py-1 pl-4 text-ink-2 hover:border-ink-3 hover:text-ink">
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>

        <article className="min-w-0 max-w-3xl">
          <p className="eyebrow">Developers</p>
          <h1 className="mt-3 font-serif text-4xl font-semibold tracking-tight text-ink sm:text-5xl">Compete API</h1>
          <p className="mt-4 text-lg text-ink-2 text-pretty">
            Fetch competitor analyses as JSON, and start new ones, from your own code: dashboards, CRMs, slide
            generators or a weekly script.
          </p>
          <div className="mt-6 flex flex-wrap gap-3">
            <Link
              to="/keys"
              className="inline-flex items-center rounded-xl bg-linear-to-br from-cta to-cta-deep glow px-4 py-2.5 text-sm font-semibold text-on-fill hover:brightness-110"
            >
              Get an API key
            </Link>
            <a
              href="/api/v1/openapi.json"
              className="inline-flex items-center rounded-xl border border-line-strong/70 bg-surface px-4 py-2.5 text-sm font-medium text-ink hover:bg-surface-2"
            >
              OpenAPI spec (JSON)
            </a>
          </div>

          <Section id="overview" title="Overview">
            <p>
              The API is REST over HTTPS, with JSON in and out. Every endpoint lives under one base URL:
            </p>
            <Code>{base}</Code>
            <p>
              A report takes about a minute and a half to research, so starting one is asynchronous: you get a job, check it until
              it's done, then fetch the report. Reports that already exist come back straight away.
            </p>
          </Section>

          <Section id="authentication" title="Authentication">
            <p>
              Send an API key in the <code className="inline-code">Authorization</code> header of every request:
            </p>
            <Code>Authorization: Bearer cmp_live_…</Code>
            <p>
              Make keys on the{" "}
              <Link to="/keys" className="link">
                API keys page
              </Link>{" "}
              (on the Pro plan or above, signed in with Google or email; up to 5 per account), or ask the admin for
              one. A report the API starts or adds costs 100 of your plan's credits, as on the site. A key is shown once, when it's made:
              store it like a password, and revoke it from the same page if it leaks.
            </p>
            <p>
              A key sees what its account sees in the app: the reports it generated or asked for, and the public sample
              reports. Anyone else's report answers <code className="inline-code">404</code>, the same as one that
              doesn't exist.
            </p>
          </Section>

          <Section id="quickstart" title="Quickstart">
            <p>Research a company, wait for the run, then print each company's average score:</p>
            <Examples base={base} />
          </Section>

          <Endpoint
            id="list-reports"
            method="GET"
            path="/reports"
            title="List Your Reports"
            summary="The reports your account generated or asked for, newest first. Sample reports aren't listed but can be fetched by slug."
            params={[["limit", "query, integer", "1–100, default 20"]]}
            response={`{
  "reports": [
    {
      "slug": "nvidia",
      "company": "NVIDIA",
      "sector": "Semiconductors & AI computing",
      "headline": "NVIDIA leads AI computing on its CUDA platform…",
      "competitors": ["AMD", "Broadcom", "Intel"],
      "model": "gpt-6-luna",
      "generated_at": "2026-11-28T14:02:11Z",
      "featured": false,
      "expires_at": "2026-12-05T14:02:11Z"
    }
  ]
}`}
          />

          <Endpoint
            id="get-report"
            method="GET"
            path="/reports/{slug}"
            title="Get a Report"
            summary="The full report. See the report object below for every field."
            params={[["slug", "path", "From a list, a start response or a finished job"]]}
            response={`{
  "slug": "nvidia",
  "company": "NVIDIA",
  "headline": "…",
  "companies": [
    {
      "name": "NVIDIA",
      "is_target": true,
      "scores": [
        { "dimension": "Market position", "score": 10, "rationale": "…" }
      ]
    }
  ],
  "sources": [{ "id": 1, "title": "…", "url": "https://…", "domain": "…" }]
}`}
            statuses={[["200", "The report"], ["404", "No such report, or not yours"]]}
          />

          <Endpoint
            id="start-report"
            method="POST"
            path="/reports"
            title="Start a Report"
            summary="Research a company, named by its official website. If a current report exists it's returned (and added to your reports) without a new run."
            params={[
              [
                "website",
                "body, string",
                "Required. The company's official website, e.g. nvidia.com (a full address works too). It identifies the company: names are ambiguous.",
              ],
              [
                "competitors",
                "body, string[]",
                "Optional. The competitors to compare against, by name, e.g. [\"AMD\", \"Intel\"]: the report profiles exactly these. As many as your plan allows: 2 on Starter, 4 on Pro and Team, 8 on Executive and Enterprise (or your agreement's). Leave it out to let the AI choose. A report on chosen competitors has its own slug (the company's with a short code for the choice, e.g. nvidia-8c5j) and doesn't replace the company's usual report.",
              ],
              [
                "refresh",
                "body, boolean",
                "Research again even if a report exists. Allowed once it's a day old, was made by an older model, or has no competitors.",
              ],
            ]}
            response={`// 202 Accepted: a run was queued (or one already running was joined)
{ "status": "queued", "job_id": "9f2c…", "job_url": "/api/v1/jobs/9f2c…" }

// 200 OK: the report already exists
{ "status": "ready", "slug": "nvidia", "report_url": "/api/v1/reports/nvidia" }`}
            statuses={[
              ["200", "The report exists"],
              ["202", "A run was queued"],
              ["402", "Not enough credits left this month (a report is 100)"],
              ["422", "No website, or not a valid web address"],
              ["429", "Too many new reports; see Retry-After"],
            ]}
          />

          <Endpoint
            id="get-job"
            method="GET"
            path="/jobs/{job_id}"
            title="Check a Run"
            summary="Poll every 5 seconds or so until the status is done (fetch report_url) or failed (read error). Jobs are kept for an hour."
            params={[["job_id", "path", "From Start a report"]]}
            response={`{
  "id": "9f2c…",
  "status": "failed",            // queued, running, done or failed
  "company": "stripe.com",       // what was asked for, until the run names the company
  "created_at": "2026-11-29T09:12:03Z",
  "finished_at": "2026-11-29T09:12:41Z",
  "slug": null,                  // and report_url, when done
  "report_url": null,
  "error": {
    "message": "All 12 web searches failed. Tavily has run out of credits…",
    "kind": "service",
    "hint": "No new reports can run until the plan renews or is topped up.",
    "detail": "Tavily answered HTTP 432: This request exceeds your plan's set usage limit…",
    "step": "research",
    "service": "Tavily"
  }
}`}
            statuses={[["200", "The job"], ["404", "No such job (or expired), or not yours"]]}
          />

          <Section id="report-object" title="The Report Object">
            <FieldTable
              rows={[
                ["slug, company, sector", "Identity of the company the report is about"],
                ["headline, executive_summary, sector_overview, conclusion", "Prose"],
                ["key_findings[]", "{ text, source_ids[] }"],
                [
                  "companies[]",
                  "The subject first (is_target: true), then up to 4 rivals: { name, tagline, description, strengths[], weaknesses[], scores[] }",
                ],
                [
                  "companies[].scores[]",
                  "{ dimension, score 1–10, rationale } for Market position, Product portfolio, Technology & innovation, Pricing power, Operations & supply chain, Brand & customer sentiment. Scores are on a fixed scale: a company has the same scores in every report it's in.",
                ],
                ["swot", "{ strengths[], weaknesses[], opportunities[], threats[] }, each { text, source_ids[] }"],
                ["risks[]", "{ title, description, severity: high | medium | low, source_ids[] }"],
                ["recommendations[]", "{ title, rationale, priority, horizon: 0-6 months | 6-18 months | 18+ months, source_ids[] }"],
                ["sources[]", "{ id, title, url, domain }. source_ids anywhere in the report point here."],
                [
                  "generated_at, stats",
                  "When, and how: { model, research_rounds, queries[], duration_seconds, input_tokens, output_tokens, verification }. verification is what the fact-check found: { checked, supported, corrected, removed, unchecked }, counting cited claims; null on reports made before it. cut_short lists the companies whose research ran out of time and was stopped; null when every researcher finished.",
                ],
              ]}
            />
          </Section>

          <Section id="errors" title="Errors">
            <p>
              Errors are JSON with a human-readable <code className="inline-code">detail</code>:
            </p>
            <Code>{`{ "detail": "That API key isn't valid. It may have been revoked." }`}</Code>
            <FieldTable
              head={["Status", "Meaning"]}
              rows={[
                ["401", "Missing, wrong or revoked key (with a WWW-Authenticate header)"],
                ["402", "Your plan's credits for the month are used up (they reset on the 1st, UTC)"],
                ["403", "The key's account isn't on a plan with API access"],
                ["404", "No such report or job, or not your account's"],
                ["422", "A bad request body; detail lists what's wrong"],
                ["429", "A limit was reached; Retry-After says how many seconds to wait"],
                ["5xx", "A problem on our side; try again shortly"],
              ]}
            />
            <p>
              A run that fails is not an HTTP error: the job's status is <code className="inline-code">failed</code> and
              its <code className="inline-code">error</code> says what happened (<code className="inline-code">message</code>
              ), what to do (<code className="inline-code">hint</code>), the technical cause (
              <code className="inline-code">detail</code>) and the step that failed. Failed runs don't count against
              your limits.
            </p>
          </Section>

          <Section id="limits" title="Limits">
            <FieldTable
              head={["Limit", "Value"]}
              rows={[
                ["Requests", "120 a minute per key"],
                ["New reports", "By default 3 an hour per key (10 on Executive, Team and Enterprise), and 30 a day across the site"],
                ["Keys", "5 per account"],
                ["Reports are kept", "7 days (sample reports, always). A cached report is returned instead of a new run."],
                ["Jobs are kept", "1 hour"],
              ]}
            />
          </Section>
        </article>
      </div>
    </PublicShell>
  );
}

/* ------------------------------------------------------------------ pieces */

function Section({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="scroll-mt-6 border-t border-line pt-10 mt-12 first-of-type:mt-14">
      <h2 id={`${id}-title`} className="font-serif text-2xl font-semibold tracking-tight text-ink">
        {title}
      </h2>
      <div className="docs-prose mt-4 space-y-4 leading-relaxed text-ink-2">{children}</div>
    </section>
  );
}

function CopyCode({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      onClick={() =>
        void navigator.clipboard?.writeText(text).then(
          () => {
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          },
          () => undefined,
        )
      }
      className="absolute right-2 top-2 inline-flex items-center gap-1 rounded-md border border-line bg-surface px-2 py-1 text-xs text-ink-2 opacity-80 hover:opacity-100"
    >
      {copied ? <Check width={12} height={12} /> : <Copy width={12} height={12} />} {copied ? "Copied" : "Copy"}
    </button>
  );
}

function Code({ children }: { children: string }) {
  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded-xl border border-line bg-surface-2/70 p-4 pr-20 font-mono text-[0.8rem] leading-relaxed text-ink">
        <code>{children}</code>
      </pre>
      <CopyCode text={children} />
    </div>
  );
}

const METHOD_STYLE: Record<string, string> = {
  GET: "bg-accent-soft text-accent-ink",
  POST: "bg-rival/15 text-ink",
};

function Endpoint({
  id,
  method,
  path,
  title,
  summary,
  params,
  response,
  statuses,
}: {
  id: string;
  method: "GET" | "POST";
  path: string;
  title: string;
  summary: string;
  params: [string, string, string][];
  response: string;
  statuses?: [string, string][];
}) {
  return (
    <Section id={id} title={title}>
      <p className="flex flex-wrap items-center gap-2">
        <span className={`rounded-md px-2 py-0.5 font-mono text-xs font-semibold ${METHOD_STYLE[method]}`}>{method}</span>
        <code className="font-mono text-sm text-ink">/api/v1{path}</code>
      </p>
      <p>{summary}</p>
      <FieldTable head={["Parameter", "In", "Description"]} rows={params} />
      {statuses && (
        <p className="text-sm">
          {statuses.map(([code, meaning], i) => (
            <span key={code}>
              {i > 0 && " · "}
              <code className="inline-code">{code}</code> {meaning}
            </span>
          ))}
        </p>
      )}
      <p className="text-sm font-medium text-ink">Response</p>
      <Code>{response}</Code>
    </Section>
  );
}

function FieldTable({ head = ["Field", "Contents"], rows }: { head?: string[]; rows: string[][] }) {
  return (
    <div className="overflow-x-auto rounded-xl border border-line">
      <table className="w-full text-left text-sm">
        <thead className="border-b border-line bg-surface-2/60 text-xs text-ink-2">
          <tr>
            {head.map((h) => (
              <th key={h} scope="col" className="px-3 py-2 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map((row) => (
            <tr key={row[0]} className="align-top">
              {row.map((cell, i) => (
                <td key={i} className={`px-3 py-2 ${i === 0 ? "whitespace-nowrap font-mono text-xs text-ink" : "text-ink-2"}`}>
                  {cell}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Examples({ base }: { base: string }) {
  const examples: Record<string, string> = {
    curl: `export COMPETE_API_KEY=cmp_live_…

# 1. Start (or fetch) a report
curl -X POST ${base}/reports \\
  -H "Authorization: Bearer $COMPETE_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"website": "nvidia.com"}'

# 2. If it was queued, check the job until "status" is "done"
curl ${base}/jobs/JOB_ID -H "Authorization: Bearer $COMPETE_API_KEY"

# 3. Fetch the report
curl ${base}/reports/nvidia -H "Authorization: Bearer $COMPETE_API_KEY"`,
    Python: `import os, time, requests

BASE = "${base}"
headers = {"Authorization": f"Bearer {os.environ['COMPETE_API_KEY']}"}

started = requests.post(f"{BASE}/reports", json={"website": "nvidia.com"}, headers=headers).json()
slug = started.get("slug")
while slug is None:
    time.sleep(5)
    job = requests.get(f"{BASE}/jobs/{started['job_id']}", headers=headers).json()
    if job["status"] == "failed":
        raise SystemExit(f"{job['error']['message']} {job['error'].get('hint') or ''}")
    if job["status"] == "done":
        slug = job["slug"]

report = requests.get(f"{BASE}/reports/{slug}", headers=headers).json()
for company in report["companies"]:
    average = sum(s["score"] for s in company["scores"]) / len(company["scores"])
    print(f"{company['name']}: {average:.1f}")`,
    JavaScript: `// Node 18+. Call the API from your server, never from a web page: the page would expose your key.
const BASE = "${base}";
const headers = { Authorization: \`Bearer \${process.env.COMPETE_API_KEY}\`, "Content-Type": "application/json" };
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const started = await (await fetch(\`\${BASE}/reports\`, {
  method: "POST", headers, body: JSON.stringify({ website: "nvidia.com" }),
})).json();

let slug = started.slug;
while (!slug) {
  await sleep(5000);
  const job = await (await fetch(\`\${BASE}/jobs/\${started.job_id}\`, { headers })).json();
  if (job.status === "failed") throw new Error(job.error.message);
  if (job.status === "done") slug = job.slug;
}

const report = await (await fetch(\`\${BASE}/reports/\${slug}\`, { headers })).json();
for (const c of report.companies) {
  const average = c.scores.reduce((sum, s) => sum + s.score, 0) / c.scores.length;
  console.log(\`\${c.name}: \${average.toFixed(1)}\`);
}`,
  };
  const names = Object.keys(examples);
  const [tab, setTab] = useState(names[1]!);
  return (
    <div>
      <div role="tablist" aria-label="Language" className="flex gap-1 border-b border-line">
        {names.map((name) => (
          <button
            key={name}
            role="tab"
            id={`tab-${name}`}
            aria-selected={tab === name}
            aria-controls="example-panel"
            onClick={() => setTab(name)}
            className="-mb-px border-b-2 border-transparent px-3 py-2 text-sm font-medium text-ink-2 hover:text-ink aria-selected:border-accent aria-selected:text-ink"
          >
            {name}
          </button>
        ))}
      </div>
      <div id="example-panel" role="tabpanel" aria-labelledby={`tab-${tab}`} className="mt-3">
        <Code>{examples[tab]!}</Code>
      </div>
    </div>
  );
}
