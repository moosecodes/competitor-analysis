import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "../../api/client";
import type { EvalCase, ServerTask, TaskRun } from "../../api/types";
import { Alert, Check } from "../../components/icons";
import { formatDate } from "../../lib/format";
import { titleCase } from "../../lib/titleCase";
import { useTaskRun } from "../../hooks/useTaskRun";

const EFFECT: Record<
  ServerTask["effect"],
  { label: string; className: string }
> = {
  "read-only": { label: "Read-only", className: "bg-surface-2 text-ink-2" },
  writes: { label: "Changes data", className: "bg-warning/15 text-ink" },
  "costs money": {
    label: "Costs money",
    className: "bg-critical/15 text-critical-ink",
  },
};

/** The task cards, grouped by what they're for; each card says whether it's read-only, changes
 * data, or costs money. */
const GROUPS: { group: ServerTask["group"]; title: string; blurb: string }[] = [
  {
    group: "evals",
    title: "Evals",
    blurb: "Measure report and signal quality on saved cases, and manage those cases. Runs that cost money ask first.",
  },
  {
    group: "data",
    title: "Data and maintenance",
    blurb: "Exports, the archive, news thumbnails and cached PDFs.",
  },
  {
    group: "backups",
    title: "Backups",
    blurb: "The DigitalOcean Spaces bucket the nightly backup writes to.",
  },
];

const STATUS: Record<TaskRun["status"], string> = {
  queued: "Waiting for the worker",
  running: "Running",
  done: "Done",
  failed: "Failed",
};

export function Progress({ run }: { run: TaskRun }) {
  const failed = run.status === "failed";
  return (
    <div>
      <div className="flex items-baseline justify-between gap-3 text-sm">
        <span
          className={
            failed ? "font-medium text-critical-ink" : "font-medium text-ink"
          }
        >
          {/* a run waiting its turn says for what ("Waiting for 1 run of “Add to evals” to finish") */}
          {run.status === "queued" && run.message ? run.message : STATUS[run.status]}
          {run.status === "running" ? `: ${run.message}` : ""}
        </span>
        <span className="tabular text-ink-2">{run.progress}%</span>
      </div>
      <div
        role="progressbar"
        aria-label={`${run.title}: progress`}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={run.progress}
        className="mt-1.5 h-2 overflow-hidden rounded-full bg-surface-2"
      >
        <div
          className={`h-full rounded-full transition-[width] duration-500 ${failed ? "bg-critical" : run.status === "done" ? "bg-accent" : "bg-cta"}`}
          style={{ width: `${Math.max(2, run.progress)}%` }}
        />
      </div>
    </div>
  );
}

export function RunLog({ run }: { run: TaskRun }) {
  const end = useRef<HTMLPreElement>(null);
  useEffect(() => {
    if (end.current) end.current.scrollTop = end.current.scrollHeight;
  }, [run.log.length]);
  return (
    <pre
      ref={end}
      aria-label={`${run.title}: log`}
      className="mt-3 max-h-64 overflow-auto rounded-lg bg-surface-2 p-3 text-xs leading-relaxed text-ink-2"
    >
      {run.log.join("\n") || "…"}
    </pre>
  );
}

async function download(run: TaskRun) {
  const blob = await api.downloadTask(run.id);
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `eval-cases-${run.id}.zip`;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}

const DEV_SET = "compete:eval-dev-set"; // the cases last chosen for a development run, in this browser
const MINUTES_A_CASE = 1.5; // the cases run one after another (backend/app/admin_tasks.py)

function savedDevSet(): string[] {
  try {
    const raw = localStorage.getItem(DEV_SET);
    const parsed: unknown = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string") : [];
  } catch {
    return [];
  }
}

/**
 * Which eval cases a run uses: all of them (to confirm a change and set the baseline), or a
 * development set of a few (to try an idea for less; compared with the baseline's figures for
 * the same cases). The development set is remembered in this browser.
 */
function CasePicker({
  cases,
  some,
  setSome,
  picked,
  setPicked,
}: {
  cases: EvalCase[];
  some: boolean;
  setSome: (v: boolean) => void;
  picked: string[];
  setPicked: (v: string[]) => void;
}) {
  const chosen = some ? picked.filter((n) => cases.some((c) => c.name === n)) : cases.map((c) => c.name);
  const minutes = Math.round(chosen.length * MINUTES_A_CASE);
  function toggle(name: string) {
    const next = picked.includes(name) ? picked.filter((n) => n !== name) : [...picked, name];
    setPicked(next);
    try {
      localStorage.setItem(DEV_SET, JSON.stringify(next));
    } catch {
      // private window: not remembered, still used
    }
  }
  return (
    <fieldset className="mt-3 text-sm text-ink">
      <legend className="font-medium">Cases</legend>
      <label className="mt-1.5 flex items-start gap-2">
        <input type="radio" name="eval-cases" checked={!some} onChange={() => setSome(false)} className="mt-1" />
        <span>
          All {cases.length} cases
          <span className="text-ink-2">: to confirm a change and set the baseline</span>
        </span>
      </label>
      <label className="mt-1 flex items-start gap-2">
        <input type="radio" name="eval-cases" checked={some} onChange={() => setSome(true)} className="mt-1" />
        <span>
          A development set
          <span className="text-ink-2">
            : a few cases to try an idea for less, compared with the baseline's figures for the same cases
          </span>
        </span>
      </label>
      {some && (
        <ul className="mt-2 grid max-h-56 gap-1 overflow-y-auto rounded-lg border border-line p-2 sm:grid-cols-2">
          {cases.map((c) => (
            <li key={c.name}>
              <label className="flex items-center gap-2">
                <input type="checkbox" checked={picked.includes(c.name)} onChange={() => toggle(c.name)} />
                <span className="truncate" title={c.name}>
                  {c.company}
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}
      <p className="mt-1.5 text-xs text-ink-2">
        {chosen.length} {chosen.length === 1 ? "case" : "cases"}: about {minutes} minutes, one after another.
      </p>
    </fieldset>
  );
}

function TaskCard({
  task,
  onStarted,
}: {
  task: ServerTask;
  onStarted: (run: TaskRun) => void;
}) {
  const [ids, setIds] = useState("");
  const [note, setNote] = useState("");
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [cases, setCases] = useState<EvalCase[]>([]);
  const [some, setSome] = useState(false);
  const [picked, setPicked] = useState<string[]>(savedDevSet);
  useEffect(() => {
    if (task.choose_cases)
      api.listEvalCases().then(
        (all) => setCases(all.filter((c) => !c.excluded)), // excluded cases don't run
        () => setCases([]),
      );
  }, [task.choose_cases]);
  const devSet = picked.filter((n) => cases.some((c) => c.name === n));
  const effect = EFFECT[task.effect];
  const reportIds = ids
    .split(/[\s,]+/)
    .map((v) => Number(v))
    .filter((v) => Number.isInteger(v) && v > 0);

  async function start() {
    setError(null);
    if (task.effect === "costs money" && !confirming) {
      setConfirming(true);
      return;
    }
    setConfirming(false);
    try {
      onStarted(
        await api.startTask(
          task.id,
          reportIds,
          task.params === "note" ? note.trim() || undefined : undefined,
          task.choose_cases && some ? devSet : undefined,
        ),
      );
    } catch (err) {
      setError(
        err instanceof ApiError || err instanceof Error
          ? err.message
          : "Couldn't start it.",
      );
    }
  }

  return (
    <li className="flex flex-col rounded-2xl border border-line bg-surface p-5">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <h3 className="font-semibold text-ink">{titleCase(task.title)}</h3>
        <span
          className={`rounded-full px-2 py-0.5 text-[0.7rem] font-semibold ${effect.className}`}
        >
          {effect.label}
        </span>
      </div>
      <p className="mt-2 text-sm text-ink-2 text-pretty">{task.description}</p>
      {task.cost && (
        <p className="mt-1 text-sm font-medium text-critical-ink">
          {task.cost}
        </p>
      )}
      <p className="mt-3 text-xs text-ink-3">Same as running on the droplet:</p>
      <code className="mt-1 block overflow-x-auto whitespace-nowrap rounded-md bg-surface-2 px-2 py-1.5 text-xs text-ink-2">
        {task.command}
      </code>
      {task.params === "report_ids" && (
        <label className="mt-3 block text-sm text-ink">
          Report ids (from Report history, comma-separated)
          <input
            value={ids}
            onChange={(e) => setIds(e.target.value)}
            placeholder="e.g. 1, 2, 3"
            className="mt-1 block w-full rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent"
          />
        </label>
      )}
      {task.params === "note" && (
        <label className="mt-3 block text-sm text-ink">
          What changed? <span className="text-ink-3">(optional, kept with the results in docs/RESULTS.md)</span>
          <input
            value={note}
            onChange={(e) => setNote(e.target.value)}
            maxLength={200}
            placeholder="e.g. writer rule: one fact per point"
            className="mt-1 block w-full rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent"
          />
        </label>
      )}
      {task.choose_cases && cases.length > 0 && (
        <CasePicker cases={cases} some={some} setSome={setSome} picked={picked} setPicked={setPicked} />
      )}
      <div className="mt-auto flex flex-wrap items-center gap-2 pt-4">
        <button
          type="button"
          onClick={() => void start()}
          disabled={
            (task.params === "report_ids" && reportIds.length === 0) ||
            (!!task.choose_cases && some && devSet.length === 0)
          }
          className={`rounded-full px-4 py-1.5 text-sm font-semibold transition disabled:opacity-40 ${
            confirming
              ? "bg-critical text-white"
              : "bg-ink text-plane hover:opacity-90"
          }`}
        >
          {confirming ? "Yes, run it and spend the credit" : "Run"}
        </button>
        {confirming && (
          <button
            type="button"
            onClick={() => setConfirming(false)}
            className="text-sm text-ink-2 hover:text-ink"
          >
            Cancel
          </button>
        )}
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </li>
  );
}

/**
 * Server tasks: buttons for the operations in docs/DEVELOPMENT.md that would otherwise be typed
 * on the droplet. A fixed list (backend/app/admin_tasks.py), run by the worker, with progress.
 */
export function ServerTasks() {
  const [tasks, setTasks] = useState<ServerTask[] | null>(null);
  const [runs, setRuns] = useState<TaskRun[]>([]);
  const [watching, setWatching] = useState<string | null>(null);
  const [open, setOpen] = useState<TaskRun | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    api.listTasks().then(
      (t) => {
        setTasks(t.tasks);
        setRuns(t.runs);
        // A run still going (started before you came to this page, or in another tab): follow it.
        const going = t.runs.find((r) => r.status === "running" || r.status === "queued");
        if (going) setWatching((now) => now ?? going.id);
      },
      (err: unknown) =>
        setError(
          err instanceof Error ? err.message : "Couldn't load the tasks.",
        ),
    );
  }, []);
  useEffect(load, [load]);
  const active = useTaskRun(watching, load);

  if (error)
    return (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    );
  if (!tasks)
    return (
      <div aria-busy className="h-96 animate-pulse rounded-2xl bg-surface-2" />
    );

  return (
    <div className="space-y-8">
      <div
        role="note"
        className="flex gap-3 rounded-2xl border border-warning/50 bg-warning/10 p-4 text-sm text-ink"
      >
        <Alert className="mt-0.5 shrink-0 text-warning" />
        <p className="text-pretty">
          <strong>These run on the production server</strong>, inside the worker
          container, against the live data. Only admins can see or run them, one
          of each at a time, and each says what it's the same as on the droplet.
          Tasks marked <strong>Costs money</strong> spend OpenAI credit; ones
          marked <strong>Changes data</strong> write files or delete cached
          data. Nothing here can run any other command.
        </p>
      </div>

      {active && (
        <section
          aria-labelledby="task-now"
          className="rounded-2xl border border-line bg-surface p-5"
        >
          <h2 id="task-now" className="font-semibold text-ink">
            {titleCase(active.title)}
          </h2>
          <div className="mt-3">
            <Progress run={active} />
          </div>
          <RunLog run={active} />
          {active.status === "done" && active.has_download && (
            <button
              type="button"
              onClick={() => void download(active)}
              className="mt-3 text-sm font-medium text-accent-ink hover:underline"
            >
              Download the files (.zip)
            </button>
          )}
        </section>
      )}

      {GROUPS.map((group) => {
        const inGroup = tasks.filter((t) => t.group === group.group);
        if (inGroup.length === 0) return null;
        return (
          <section key={group.group} aria-labelledby={`tasks-${group.group}`}>
            <h2 id={`tasks-${group.group}`} className="flex items-center gap-2 font-semibold text-ink">
              {titleCase(group.title)}
              <span className="rounded-full bg-surface-2 px-2 py-0.5 text-[0.7rem] font-semibold text-ink-2">
                {inGroup.length}
              </span>
            </h2>
            <p className="mt-1 text-sm text-ink-2">{group.blurb}</p>
            <ul className="mt-3 grid gap-4 md:grid-cols-2">
              {inGroup.map((t) => (
                <TaskCard
                  key={t.id}
                  task={t}
                  onStarted={(run) => {
                    setWatching(run.id);
                    setRuns((all) => [run, ...all]);
                  }}
                />
              ))}
            </ul>
          </section>
        );
      })}

      <section aria-labelledby="task-history">
        <h2 id="task-history" className="font-semibold text-ink">
          Recent Runs
        </h2>
        {runs.length === 0 ? (
          <p className="mt-2 text-sm text-ink-2">
            Nothing run yet. Runs are kept for a week.
          </p>
        ) : (
          <ul className="mt-3 divide-y divide-line rounded-xl border border-line">
            {runs.map((r) => (
              <li key={r.id} className="px-4 py-3 text-sm">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-2 font-medium text-ink">
                    {r.status === "done" && <Check className="text-accent" />}
                    {r.status === "failed" && (
                      <Alert className="text-critical-ink" />
                    )}
                    {r.title}
                  </span>
                  <span className="flex items-center gap-3 text-xs text-ink-2">
                    {formatDate(r.started_at)} · {STATUS[r.status]}
                    <button
                      type="button"
                      onClick={() => void api.getTask(r.id).then(setOpen)}
                      className="font-medium text-accent-ink hover:underline"
                    >
                      Log
                    </button>
                    {r.has_download && r.status === "done" && (
                      <button
                        type="button"
                        onClick={() => void download(r)}
                        className="font-medium text-accent-ink hover:underline"
                      >
                        Download
                      </button>
                    )}
                  </span>
                </div>
                {open?.id === r.id && <RunLog run={open} />}
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}
