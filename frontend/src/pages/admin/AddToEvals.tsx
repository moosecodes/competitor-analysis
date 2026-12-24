import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../../api/client";
import type { ArchiveHistory, EvalCase, Report } from "../../api/types";
import { Check } from "../../components/icons";
import { useTaskRun } from "../../hooks/useTaskRun";
import { Progress } from "./ServerTasks";
import { VersionAdminBar } from "./VersionAdmin";

/**
 * On an archived version (admin): whether its company is in the eval set, and a button that
 * adds this version (Server tasks → Add to evals: saves its evidence, then runs it once to
 * record its structured lookups). A case is per company, so adding replaces an older version's.
 */
export function AddToEvals({
  reportId,
  report,
  bare = false,
}: {
  reportId: number;
  report: Report;
  /** Inside a page that already has its margins (the live report page). */
  bare?: boolean;
}) {
  const [cases, setCases] = useState<EvalCase[] | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [runId, setRunId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api.listEvalCases().then(setCases, () => setCases([]));
  }, []);
  useEffect(load, [load]);
  // Adding this version is still going (you left the page and came back): show its progress.
  useEffect(() => {
    let live = true;
    api
      .listTasks()
      .then(({ runs }) => {
        const going = runs.find(
          (r) =>
            r.task === "evals_add" &&
            (r.status === "running" || r.status === "queued") &&
            r.params.report_ids?.includes(reportId),
        );
        if (live && going) setRunId((now) => now ?? going.id);
      })
      .catch(() => {}); // without it, just no progress bar
    return () => {
      live = false;
    };
  }, [reportId]);
  const run = useTaskRun(runId, load);

  if (cases === null) return null;
  const current = cases.find((c) => c.name === report.slug);
  const isThis = current?.report_id === reportId;

  async function add() {
    setError(null);
    try {
      setRunId((await api.startTask("evals_add", [reportId])).id);
      setConfirming(false);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't start it.");
    }
  }

  const button =
    "rounded-full border border-line bg-surface px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink";
  return (
    <section
      aria-label="Eval set"
      data-print-hide
      className={bare ? "mt-4" : "mx-auto mt-4 max-w-6xl px-4 sm:px-6"}
    >
      <div className="rounded-2xl border border-line bg-surface p-4 text-sm">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <p className="text-ink-2 text-pretty">
            {isThis ? (
              <span className="inline-flex items-center gap-1.5 font-medium text-accent-ink">
                <Check /> This version is in the eval set
              </span>
            ) : current ? (
              <>
                <span className="font-medium text-ink">{report.company} is in the eval set</span> from{" "}
                {current.report_id ? `version #${current.report_id}` : "an earlier version"}.
              </>
            ) : (
              <>
                <span className="font-medium text-ink">Not in the eval set.</span> Adding it makes this
                version's evidence a fixed test the evals run on.
              </>
            )}
            {current && (
              <span className="text-ink-3">
                {" "}
                · {current.pages} pages, {current.lookups} lookups saved ·{" "}
                {current.where === "server" ? "added here" : "in the repo"}
              </span>
            )}
          </p>
          {!isThis && !run && !confirming && (
            <button type="button" className={button} onClick={() => setConfirming(true)}>
              {current ? "Replace with this version" : "Add to evals"}
            </button>
          )}
        </div>
        {confirming && (
          <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-line pt-3">
            <p className="flex-1 text-ink-2 text-pretty">
              Saves this version's sources as an eval case, then runs it once on the live model with
              the real structured sources to save their answers. About $0.35 and a minute or two.
            </p>
            <button
              type="button"
              onClick={() => void add()}
              className="rounded-full bg-ink px-3 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90"
            >
              {current ? "Yes, replace it" : "Yes, add it"}
            </button>
            <button type="button" className={button} onClick={() => setConfirming(false)}>
              Cancel
            </button>
          </div>
        )}
        {run && (
          <div className="mt-3 border-t border-line pt-3">
            <Progress run={run} />
            {run.status === "done" && (
              <p className="mt-2 text-ink-2">
                Added. The next eval run includes it:{" "}
                <Link to="/account/admin/tasks" className="font-medium text-accent-ink hover:underline">
                  Server tasks
                </Link>
                .
              </p>
            )}
            {run.status === "failed" && <p className="mt-2 text-critical-ink">{run.message}</p>}
          </div>
        )}
        {error && (
          <p role="alert" className="mt-2 text-critical-ink">
            {error}
          </p>
        )}
      </div>
    </section>
  );
}

/** On the live report page (admin): the bar for the archived version this report is, found in
 * the company's history by when it was generated (the newest version if none matches). */
export function AddLiveReportToEvals({ report }: { report: Report }) {
  const [history, setHistory] = useState<ArchiveHistory | null>(null);
  useEffect(() => {
    let live = true;
    api.getArchiveHistory(report.slug).then(
      (h) => live && setHistory(h),
      () => live && setHistory(null),
    );
    return () => {
      live = false;
    };
  }, [report.slug]);
  const versions = history?.versions ?? [];
  if (versions.length === 0) return null; // not archived (or no archive here): nothing to add
  const made = new Date(report.generated_at).getTime();
  const version = versions.find((v) => new Date(v.generated_at).getTime() === made) ?? versions[versions.length - 1]!;
  return (
    <>
      <VersionAdminBar key={`admin-${version.id}`} reportId={version.id} bare />
      <AddToEvals key={version.id} reportId={version.id} report={report} bare />
    </>
  );
}
