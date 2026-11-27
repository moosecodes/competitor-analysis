import { useEffect } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { Alert, ArrowLeft, Check } from "../components/icons";
import { SearchForm } from "../components/SearchForm";
import { useJobEvents } from "../hooks/useJobEvents";
import { STEPS, type ProgressState, type StepStatus } from "../lib/progress";

export function JobPage() {
  const { jobId = "" } = useParams();
  const navigate = useNavigate();
  const typed = (useLocation().state as { company?: string } | null)?.company;
  const { progress, connection } = useJobEvents(jobId);
  const company = progress.company ?? typed ?? "this company";

  useEffect(() => {
    document.title = `Researching ${company} · Compete`;
  }, [company]);

  useEffect(() => {
    if (progress.outcome?.kind === "done") navigate(`/r/${progress.outcome.slug}`, { replace: true });
  }, [progress.outcome, navigate]);

  if (progress.outcome?.kind === "failed") {
    const { error } = progress.outcome;
    const title =
      error.kind === "invalid_company" ? "We couldn't find that company" : error.kind === "expired" ? "This job has expired" : "The report couldn't be generated";
    return (
      <div className="mx-auto max-w-xl px-4 py-20 sm:px-6">
        <div className="card p-8">
          <Alert className="text-critical" width={22} height={22} />
          <h1 className="mt-4 font-serif text-2xl font-semibold text-ink">{title}</h1>
          <p className="mt-2 text-ink-2">{error.message}</p>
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
          "This usually takes about a minute. You can leave this page open."
        )}
      </p>

      <ol className="mt-10 space-y-0" aria-label="Progress">
        {STEPS.map((step, i) => (
          <StepRow
            key={step.id}
            label={step.label}
            description={step.description}
            status={progress.steps[step.id].status}
            detail={progress.steps[step.id].detail}
            last={i === STEPS.length - 1}
          >
            {step.id === "research" && <ResearchDetail progress={progress} />}
          </StepRow>
        ))}
      </ol>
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
      {progress.activity.length > 0 && (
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
