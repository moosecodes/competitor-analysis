import { useEffect, useState } from "react";
import type { FailedEvent } from "../api/types";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { Alert, ArrowLeft, Check, Copy } from "../components/icons";
import { SearchForm } from "../components/SearchForm";
import { useAccess } from "../hooks/useAccess";
import { useJobEvents } from "../hooks/useJobEvents";
import { REVIEW_STEP, STEPS, type Agent, type ProgressState, type StepStatus } from "../lib/progress";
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
  const steps = reviewed ? [...STEPS.slice(0, 2), REVIEW_STEP, ...STEPS.slice(2)] : STEPS;

  usePageMeta({ title: `Researching ${company}`, noindex: true });

  useEffect(() => {
    if (progress.outcome?.kind === "done") navigate(`/r/${progress.outcome.slug}`, { replace: true });
  }, [progress.outcome, navigate]);

  if (progress.outcome?.kind === "failed") {
    return <Failure error={progress.outcome.error} jobId={jobId} company={company} />;
  }

  return (
    <div className="mx-auto max-w-2xl px-4 py-16 sm:px-6 sm:py-20">
      <p className="eyebrow" aria-live="polite">
        {connection === "reconnecting" ? "Reconnecting…" : "Generating report"}
      </p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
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

      <ol className="mt-10 space-y-0" aria-label="Progress">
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
      {emailTo && (
        <p className="mt-8 rounded-xl border border-line bg-surface px-4 py-3 text-sm text-ink-2 text-pretty">
          When it's ready, we'll also email the PDF to <span className="font-medium break-all text-ink">{emailTo}</span>.
        </p>
      )}
    </div>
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
      {!last && <span aria-hidden className={`absolute left-[0.9rem] top-8 h-[calc(100%-2rem)] w-px ${status === "done" ? "bg-ink/30" : "bg-line"}`} />}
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
      <span className="relative z-10 flex size-7 shrink-0 items-center justify-center rounded-full bg-ink text-plane">
        <Check width={14} height={14} />
      </span>
    );
  if (status === "active")
    return (
      <span className="relative z-10 flex size-7 shrink-0 items-center justify-center rounded-full border-2 border-accent bg-surface">
        <span className="animate-pulse-dot size-2.5 rounded-full bg-accent" />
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
    <div className="mt-3 rounded-xl border border-line bg-surface p-4">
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
      {progress.agents.length > 0 ? (
        <ul className="mt-3 divide-y divide-line text-sm" aria-label="Researchers">
          {progress.agents.map((agent) => (
            <AgentRow key={agent.name} agent={agent} />
          ))}
        </ul>
      ) : progress.activity.length > 0 && (
        <ul className="mt-3 space-y-1 text-sm" aria-label="Recent searches">
          {progress.activity.map((q, i) => (
            <li key={`${i}-${q}`} className="flex items-center gap-2 truncate text-ink-2">
              <Check className="shrink-0 text-ink-3" width={12} height={12} />
              <span className="truncate">{q}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** One researcher agent: its company, what it's doing, and how much it has found. */
function AgentRow({ agent }: { agent: Agent }) {
  const counts = `${agent.searches} ${agent.searches === 1 ? "search" : "searches"}${
    agent.status === "working" ? "" : ` · ${agent.sources} ${agent.sources === 1 ? "page" : "pages"}`
  }`;
  return (
    <li className="flex items-start gap-2.5 py-2 first:pt-0 last:pb-0">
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
          <span className="truncate font-medium text-ink">{agent.name}</span>
          <span className="tabular shrink-0 text-xs text-ink-2">{counts}</span>
        </div>
        <p className="truncate text-xs text-ink-2">
          {agent.status === "done"
            ? "Finished"
            : agent.status === "stopped"
              ? "Stopped early; the others carried on"
              : agent.last || "Planning its searches…"}
        </p>
      </div>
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
  const step = [...STEPS, REVIEW_STEP].find((s) => s.id === error.step)?.label;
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
