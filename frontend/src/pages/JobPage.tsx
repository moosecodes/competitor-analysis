import { useEffect, useState } from "react";
import { track } from "../lib/analytics";
import type { FailedEvent, Step } from "../api/types";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { Alert, ArrowLeft, Check, Copy, Search } from "../components/icons";
import { SearchForm } from "../components/SearchForm";
import { useAccess } from "../hooks/useAccess";
import { useJobEvents } from "../hooks/useJobEvents";
import { REVIEW_STEP, SCORE_STEP, STEPS, type Agent, type ProgressState, type StepStatus } from "../lib/progress";
import { usePageMeta } from "../hooks/usePageMeta";

export function JobPage() {
  const { jobId = "" } = useParams();
  const navigate = useNavigate();
  const typed = (useLocation().state as { company?: string } | null)?.company;
  const { progress, connection } = useJobEvents(jobId);
  const { identity, reportEmails } = useAccess();
  // The account that asked gets the finished report as a PDF by email.
  const emailTo = reportEmails && identity ? identity.email : null;
  const company = progress.company ?? typed ?? "this company";
  // The older pipeline (PIPELINE=v1) has a separate review step; show it once it runs.
  const reviewed = progress.steps.review.status === "active" || progress.steps.review.status === "done";
  // With its own Score step, Draft is only the writing (the landing page folds scoring into Draft).
  const steps = [
    ...STEPS.slice(0, 2),
    ...(reviewed ? [REVIEW_STEP] : [SCORE_STEP]),
    ...STEPS.slice(2).map((s) =>
      s.id === "draft" && !reviewed
        ? { ...s, description: "A writer agent writes the report from the evidence and the shared scores, citing each claim" }
        : s,
    ),
  ];

  usePageMeta({ title: `Researching ${company}`, noindex: true });

  useEffect(() => {
    if (progress.outcome?.kind === "done") {
      track({ name: "report_finished" });
      navigate(`/r/${progress.outcome.slug}`, { replace: true });
    }
  }, [progress.outcome, navigate]);

  if (progress.outcome?.kind === "failed") {
    return <Failure error={progress.outcome.error} jobId={jobId} company={company} />;
  }

  const percent = overallPercent(progress, steps);
  const active = steps.find((s) => progress.steps[s.id].status === "active");

  return (
    <div className="relative">
      {/* a soft wash of the chart colours behind the header, like the landing page */}
      <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 -z-10 h-80 overflow-hidden">
        <div className="landing-grid absolute inset-0" />
        <div className="landing-orb-a absolute -left-24 -top-32 h-80 w-80 rounded-full bg-accent/15 blur-3xl" />
        <div className="landing-orb-b absolute -right-16 -top-24 h-72 w-72 rounded-full bg-rival/10 blur-3xl" />
      </div>
      <div className="mx-auto max-w-5xl px-4 py-12 sm:px-6 sm:py-16">
        <div className="flex flex-col-reverse gap-6 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <p className="eyebrow inline-flex items-center gap-2" aria-live="polite">
              <span aria-hidden className="relative flex size-2">
                <span className="absolute inline-flex size-full animate-ping rounded-full bg-accent opacity-60" />
                <span className="relative inline-flex size-2 rounded-full bg-accent" />
              </span>
              {connection === "reconnecting" ? "Reconnecting…" : active ? `Live · ${active.label}` : "Generating report"}
            </p>
            <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink text-balance sm:text-5xl">
              Researching {company}
            </h1>
            <p className="mt-2 text-ink-2">
              {progress.sector ? (
                <>
                  {progress.sector}
                  {progress.competitors.length > 0 && <> · against {progress.competitors.join(", ")}</>}
                </>
              ) : (
                "This usually takes about a minute and a half. You can leave this page open."
              )}
            </p>
          </div>
          <ProgressRing percent={percent} />
        </div>

        <StageBar steps={steps} progress={progress} />

        <div className="mt-10 grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
          <ol className="card p-5 sm:p-7" aria-label="Progress">
            {steps.map((step, i) => (
              <StepRow
                key={step.id}
                label={step.label}
                description={step.description}
                status={progress.steps[step.id].status}
                detail={progress.steps[step.id].detail}
                last={i === steps.length - 1}
              >
                {step.id === "research" && <ResearchDetail progress={progress} />}
              </StepRow>
            ))}
          </ol>
          <LivePanel progress={progress} emailTo={emailTo} />
        </div>
      </div>
    </div>
  );
}

/** How far along the run is, 0-100, from the steps' states: each step has a share of the bar
 * (research the biggest), filled as it's done; research fills by its searches. Worked out from
 * the events, so a reload (which replays them) lands on the same figure. */
const SHARE: Record<string, number> = { plan: 10, research: 45, review: 5, score: 10, draft: 22, verify: 13 };
function stepFraction(progress: ProgressState, id: Step): number {
  const { status } = progress.steps[id];
  if (status === "done" || status === "skipped") return 1;
  if (status !== "active") return 0;
  if (id === "research") {
    const { completed, total } = progress.research;
    return total ? Math.min(0.95, 0.05 + (completed / total) * 0.9) : 0.05;
  }
  return 0.45;
}
function overallPercent(progress: ProgressState, steps: { id: Step }[]): number {
  const total = steps.reduce((n, s) => n + (SHARE[s.id] ?? 0), 0);
  const done = steps.reduce((n, s) => n + (SHARE[s.id] ?? 0) * stepFraction(progress, s.id), 0);
  return Math.min(99, Math.round((done / total) * 100)); // 100 is the report itself
}

function ProgressRing({ percent }: { percent: number }) {
  const radius = 42;
  const circumference = 2 * Math.PI * radius;
  return (
    <div
      className="relative size-24 shrink-0 sm:size-28"
      role="progressbar"
      aria-label="Overall progress"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={percent}
    >
      <div aria-hidden className="absolute inset-1 rounded-full bg-accent/10 blur-xl" />
      <svg viewBox="0 0 100 100" className="relative h-full w-full -rotate-90" aria-hidden>
        <circle cx="50" cy="50" r={radius} fill="none" stroke="var(--line)" strokeWidth="7" />
        <circle
          cx="50"
          cy="50"
          r={radius}
          fill="none"
          stroke="url(#job-ring)"
          strokeWidth="7"
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - percent / 100)}
          className="transition-[stroke-dashoffset] duration-700 ease-out"
        />
        <defs>
          <linearGradient id="job-ring" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor="var(--accent)" />
            <stop offset="100%" stopColor="var(--accent-ink)" />
          </linearGradient>
        </defs>
      </svg>
      <span className="absolute inset-0 grid place-items-center">
        <span className="tabular text-2xl font-semibold text-ink sm:text-3xl">
          {percent}
          <span className="text-base text-ink-2">%</span>
        </span>
      </span>
    </div>
  );
}

/** The steps as one segmented bar under the header: done segments full, the active one filling. */
function StageBar({ steps, progress }: { steps: { id: Step; label: string }[]; progress: ProgressState }) {
  return (
    <div aria-hidden className="mt-8 grid gap-2" style={{ gridTemplateColumns: `repeat(${steps.length}, minmax(0, 1fr))` }}>
      {steps.map((step) => {
        const { status } = progress.steps[step.id];
        const fraction = stepFraction(progress, step.id);
        return (
          <div key={step.id}>
            <div className="relative h-1.5 overflow-hidden rounded-full bg-line">
              <div
                className={`h-full rounded-full transition-[width] duration-700 ease-out ${status === "skipped" ? "bg-other" : "bg-accent"}`}
                style={{ width: `${fraction * 100}%` }}
              />
              {status === "active" && <div className="job-shimmer absolute inset-0" />}
            </div>
            <p className={`mt-2 truncate text-xs font-medium ${status === "pending" ? "text-ink-3" : "text-ink"}`}>{step.label}</p>
          </div>
        );
      })}
    </div>
  );
}

/** Running totals and the latest searches as they land. */
function LivePanel({ progress, emailTo }: { progress: ProgressState; emailTo: string | null }) {
  const { completed, sources } = progress.research;
  const pages = Math.max(sources, progress.agents.reduce((n, a) => n + a.sources, 0));
  const finished = progress.agents.filter((a) => a.status !== "working").length;
  const tiles: [string, string][] = [
    ["Web searches", String(completed)],
    ["Pages read", pages ? String(pages) : "–"],
    ["Rivals", progress.competitors.length ? String(progress.competitors.length) : "–"],
    ["Researchers done", progress.agents.length ? `${finished}/${progress.agents.length}` : "–"],
  ];
  const feed = [...progress.activity].reverse();
  return (
    <aside className="space-y-4" aria-label="Live activity">
      <dl className="grid grid-cols-2 gap-px overflow-hidden rounded-2xl border border-line bg-line">
        {tiles.map(([label, value]) => (
          <div key={label} className="bg-surface px-4 py-3">
            <dt className="text-xs text-ink-2">{label}</dt>
            <dd className="tabular mt-0.5 text-2xl font-semibold tracking-tight text-ink">{value}</dd>
          </div>
        ))}
      </dl>
      <div className="card overflow-hidden">
        <p className="flex items-center justify-between border-b border-line px-4 py-3 text-xs font-semibold uppercase tracking-wider text-ink-2">
          Latest searches
          <Search width={13} height={13} aria-hidden />
        </p>
        {feed.length > 0 ? (
          <ul className="divide-y divide-line">
            {feed.map((q, i) => (
              <li
                key={q}
                className={`job-feed-item truncate px-4 py-2.5 text-sm ${i === 0 ? "text-ink" : "text-ink-2"}`}
                style={{ opacity: Math.max(0.35, 1 - i * 0.13) }}
              >
                {q}
              </li>
            ))}
          </ul>
        ) : (
          <p className="px-4 py-6 text-sm text-ink-3">The researchers' searches will show here as they run.</p>
        )}
      </div>
      {emailTo && (
        <p className="rounded-2xl border border-line bg-surface px-4 py-3 text-sm text-ink-2 text-pretty">
          When it's ready, we'll also email the PDF to <span className="font-medium break-all text-ink">{emailTo}</span>.
        </p>
      )}
    </aside>
  );
}

function StepRow({
  label,
  description,
  status,
  detail,
  last,
  children,
}: {
  label: string;
  description: string;
  status: StepStatus;
  detail: string;
  last: boolean;
  children?: React.ReactNode;
}) {
  return (
    <li className="relative flex gap-4 pb-8 last:pb-0" aria-current={status === "active" ? "step" : undefined}>
      {!last && <span aria-hidden className={`absolute left-[0.9rem] top-8 h-[calc(100%-2rem)] w-px ${status === "done" ? "bg-accent/50" : "bg-line"}`} />}
      <StepIcon status={status} />
      <div className="min-w-0 flex-1 pt-1">
        <div className="flex items-baseline justify-between gap-3">
          <h2 className={`font-semibold ${status === "pending" ? "text-ink-3" : "text-ink"}`}>{label}</h2>
          <span className="text-xs text-ink-2">
            {status === "done" ? "Done" : status === "skipped" ? "Skipped" : status === "active" ? "In progress" : ""}
          </span>
        </div>
        <p className={`mt-0.5 text-sm ${status === "pending" ? "text-ink-3" : "text-ink-2"}`}>
          {status === "pending" ? description : detail || description}
        </p>
        {status !== "pending" && children}
      </div>
    </li>
  );
}

function StepIcon({ status }: { status: StepStatus }) {
  if (status === "done")
    return (
      <span className="relative z-10 flex size-7 shrink-0 items-center justify-center rounded-full bg-accent text-on-fill">
        <Check width={14} height={14} />
      </span>
    );
  if (status === "active")
    return (
      <span className="landing-ring relative z-10 flex size-7 shrink-0 items-center justify-center rounded-full p-0.5 shadow-[0_0_0_4px_var(--accent-soft)]">
        <span className="flex size-full items-center justify-center rounded-full bg-surface">
          <span className="animate-pulse-dot size-2.5 rounded-full bg-accent" />
        </span>
      </span>
    );
  return (
    <span
      className={`relative z-10 flex size-7 shrink-0 items-center justify-center rounded-full border border-line-strong bg-surface ${status === "skipped" ? "opacity-50" : ""}`}
    >
      <span className="size-1.5 rounded-full bg-line-strong" />
    </span>
  );
}

function ResearchDetail({ progress }: { progress: ProgressState }) {
  const { completed, total, sources, round } = progress.research;
  const pct = total ? Math.round((completed / total) * 100) : 0;
  return (
    <div className="mt-3 rounded-xl border border-line bg-surface-2/40 p-4">
      <div className="flex items-center justify-between text-xs text-ink-2">
        <span className="tabular">
          {round > 1 ? `Round ${round} · ` : ""}
          {completed} of {total} searches
        </span>
        {sources > 0 && <span className="tabular">{sources} sources</span>}
      </div>
      <div
        className="mt-2 h-1.5 overflow-hidden rounded-full bg-surface-2"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={completed}
        aria-label="Searches completed"
      >
        <div className="h-full rounded-full bg-accent transition-[width] duration-500" style={{ width: `${pct}%` }} />
      </div>
      {progress.agents.length > 0 && (
        <ul className="mt-4 grid grid-cols-1 gap-2 text-sm" aria-label="Researchers">
          {progress.agents.map((agent, i) => (
            <AgentRow key={agent.name} agent={agent} target={i === 0} most={Math.max(...progress.agents.map((a) => a.searches), 1)} />
          ))}
        </ul>
      )}
    </div>
  );
}

/** One researcher agent: its company, what it's doing, and how much it has found. The bar is
 * its searches against the busiest agent's; the company itself is accent, its rivals grey. */
function AgentRow({ agent, target, most }: { agent: Agent; target: boolean; most: number }) {
  const counts = `${agent.searches} ${agent.searches === 1 ? "search" : "searches"}${
    agent.status === "working" ? "" : ` · ${agent.sources} ${agent.sources === 1 ? "page" : "pages"}`
  }`;
  const working = agent.status === "working";
  return (
    <li
      className={`relative overflow-hidden rounded-lg border bg-surface px-3 py-2.5 transition-colors ${
        working ? "border-accent/40" : "border-line"
      }`}
    >
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 grid size-4 shrink-0 place-items-center">
          {agent.status === "done" ? (
            <Check className="text-good-ink" width={14} height={14} />
          ) : agent.status === "stopped" ? (
            <Alert className="text-critical-ink" width={14} height={14} />
          ) : (
            <span className="size-2 animate-pulse rounded-full bg-accent" />
          )}
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline justify-between gap-3">
            <span className="min-w-0 break-words font-medium text-ink">{agent.name}</span>
            <span className="tabular shrink-0 text-xs text-ink-2">{counts}</span>
          </div>
          <p className="truncate text-xs text-ink-2">
            {agent.status === "done"
              ? agent.reused && agent.searches <= agent.reused
                ? "Reused earlier research"
                : agent.reused
                  ? "Finished, on top of earlier research"
                  : "Finished"
              : agent.status === "stopped"
                ? "Stopped early; the others carried on"
                : agent.last || "Planning its searches…"}
          </p>
        </div>
      </div>
      <span aria-hidden className="mt-2 block h-1 overflow-hidden rounded-full bg-surface-2">
        <span
          className={`block h-full rounded-full transition-[width] duration-500 ${target ? "bg-accent" : "bg-other"}`}
          style={{ width: `${(agent.searches / most) * 100}%` }}
        />
      </span>
    </li>
  );
}

const FAILURE_TITLE: Partial<Record<FailedEvent["kind"], string>> = {
  invalid_company: "We Couldn't Find That Company",
  expired: "This Job Has Expired",
  timeout: "The Report Took Too Long",
  service: "A Service the Report Depends on Failed",
};

/** Why a report couldn't be made: what happened, what to do, and the technical details. */
function Failure({ error, jobId, company }: { error: FailedEvent; jobId: string; company: string }) {
  const [copied, setCopied] = useState(false);
  const title = FAILURE_TITLE[error.kind] ?? "The Report Couldn't Be Generated";
  const step = [...STEPS, REVIEW_STEP, SCORE_STEP].find((s) => s.id === error.step)?.label;
  const facts: [string, string][] = [
    ...(step ? ([["Failed at", `${step} step`]] as [string, string][]) : []),
    ...(error.service ? ([["Service", error.service]] as [string, string][]) : []),
    ["Company", company],
    ["Job", jobId],
  ];
  const report = [
    title,
    error.message,
    ...facts.map(([k, v]) => `${k}: ${v}`),
    ...(error.detail ? [`Details: ${error.detail}`] : []),
    `Time: ${new Date().toISOString()}`,
  ].join("\n");

  async function copy() {
    try {
      await navigator.clipboard.writeText(report);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard blocked; the details are on screen anyway
    }
  }

  return (
    <div className="mx-auto max-w-xl px-4 py-20 sm:px-6">
      <div className="card p-8">
        <Alert className="text-critical" width={22} height={22} />
        <h1 className="mt-4 font-serif text-2xl font-semibold text-ink">{title}</h1>
        <p className="mt-2 text-ink">{error.message}</p>
        {error.hint && (
          <p className="mt-3 text-ink-2">
            <span className="font-medium text-ink">What to do: </span>
            {error.hint}
          </p>
        )}

        {error.kind !== "invalid_company" && (
          <div className="mt-6 rounded-xl border border-line bg-surface-2/50 p-4 text-sm">
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1">
              {facts.map(([label, value]) => (
                <div key={label} className="contents">
                  <dt className="text-ink-2">{label}</dt>
                  <dd className="min-w-0 break-words text-ink">{value}</dd>
                </div>
              ))}
            </dl>
            {error.detail && (
              <>
                <p className="mt-3 text-ink-2">Technical details</p>
                <pre className="mt-1 whitespace-pre-wrap break-words font-mono text-xs leading-relaxed text-ink">{error.detail}</pre>
              </>
            )}
            <button
              type="button"
              onClick={() => void copy()}
              className="mt-3 inline-flex items-center gap-1.5 text-xs font-medium text-ink-2 hover:text-ink"
            >
              <Copy width={13} height={13} /> {copied ? "Copied" : "Copy error details"}
            </button>
          </div>
        )}

        <div className="mt-8">
          <SearchForm size="md" autoFocus />
        </div>
      </div>
      <Link to="/" className="mt-6 inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> Back to home
      </Link>
    </div>
  );
}
