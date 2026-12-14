import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../../api/client";
import type { EvalCase, EvalCaseDetail } from "../../api/types";
import { formatDate } from "../../lib/format";
import { TARGET } from "../../lib/evalMetrics";
import { useTaskRun } from "../../hooks/useTaskRun";
import { Progress } from "./ServerTasks";

const pct = (v: number | null | undefined) =>
  v == null ? "–" : `${Math.round(v * 100)}%`;

const message = (err: unknown, fallback: string) =>
  err instanceof ApiError || err instanceof Error ? err.message : fallback;

const field =
  "mt-1 block w-full rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent";
const quiet =
  "rounded-full border border-line px-3 py-1 text-xs font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-40";

/** Where a case lives, in words: what Remove will do follows from it. */
function origin(c: EvalCase): { label: string; remove: string; hint: string } {
  if (c.excluded)
    return {
      label: "Excluded",
      remove: "",
      hint: "In the repo, left out of runs until restored.",
    };
  if (c.where === "server" && c.in_repo)
    return {
      label: "Edited here",
      remove: "Revert to the repo's",
      hint: "The repo's case, edited on the server: Revert goes back to the repo's version.",
    };
  if (c.where === "server")
    return {
      label: "Added here",
      remove: "Delete",
      hint: "Added on the server from a report: Delete removes it for good.",
    };
  return {
    label: "Repo",
    remove: "Exclude",
    hint: "In backend/evals/cases/ (the image): Exclude leaves it out of runs, Restore brings it back.",
  };
}

/** Add reports to the set by id: Server tasks → Add to evals, with its progress here. */
function AddCases({ onAdded }: { onAdded: () => void }) {
  const [ids, setIds] = useState("");
  const [runId, setRunId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useTaskRun(runId, onAdded);
  const reportIds = ids
    .split(/[\s,]+/)
    .map(Number)
    .filter((v) => Number.isInteger(v) && v > 0);

  async function add(e: FormEvent) {
    e.preventDefault();
    setError(null);
    try {
      setRunId((await api.startTask("evals_add", reportIds)).id);
      setIds("");
    } catch (err) {
      setError(message(err, "Couldn't add them."));
    }
  }

  return (
    <form
      onSubmit={(e) => void add(e)}
      className="rounded-2xl border border-line bg-surface p-4"
    >
      <h3 className="text-sm font-semibold text-ink">Add Reports to the Set</h3>
      <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
        A case is a real report's evidence, saved so the pipeline can be
        replayed on it. Give report ids from{" "}
        <Link to="/admin/history" className="text-accent-ink hover:underline">
          Report history
        </Link>{" "}
        (each version's page has an Add to evals button too). Adding saves its
        pages, then runs it once to record its structured lookups, which costs
        about one case's run. A company has one case: adding a newer report of
        it replaces the older.
      </p>
      <div className="mt-3 flex flex-wrap items-end gap-2">
        <label className="min-w-48 flex-1 text-sm text-ink">
          Report ids
          <input
            value={ids}
            onChange={(e) => setIds(e.target.value)}
            placeholder="e.g. 112, 118"
            className={field}
          />
        </label>
        <button
          type="submit"
          disabled={reportIds.length === 0}
          className="rounded-full bg-ink px-4 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-40"
        >
          Add
        </button>
      </div>
      {run && (
        <div className="mt-3">
          <Progress run={run} />
        </div>
      )}
      {error && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </form>
  );
}

/** One case in full: edit its details, drop pages, read its lookups. */
function CaseEditor({
  name,
  onChanged,
  onClose,
}: {
  name: string;
  onChanged: () => void;
  onClose: () => void;
}) {
  const [c, setC] = useState<EvalCaseDetail | null>(null);
  const [form, setForm] = useState({
    company: "",
    website: "",
    sector: "",
    min_rivals: 2,
  });
  const [drop, setDrop] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const show = useCallback((x: EvalCaseDetail) => {
    setC(x);
    setForm({
      company: x.company,
      website: x.website ?? "",
      sector: x.sector,
      min_rivals: x.min_rivals ?? 2,
    });
    setDrop([]);
  }, []);
  useEffect(() => {
    api.getEvalCase(name).then(show, (err: unknown) =>
      setError(message(err, "Couldn't load the case.")),
    );
  }, [name, show]);

  if (!c)
    return error ? (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    ) : (
      <div aria-busy className="h-40 animate-pulse rounded-xl bg-surface-2" />
    );

  const changed =
    form.company !== c.company ||
    form.website !== (c.website ?? "") ||
    form.sector !== c.sector ||
    form.min_rivals !== (c.min_rivals ?? 2) ||
    drop.length > 0;
  const left = c.page_list.length - drop.length;

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!c) return;
    setError(null);
    setSaved(false);
    try {
      show(
        await api.editEvalCase(c.name, {
          ...(form.company !== c.company ? { company: form.company } : {}),
          ...(form.website !== (c.website ?? "")
            ? { website: form.website }
            : {}),
          ...(form.sector !== c.sector ? { sector: form.sector } : {}),
          ...(form.min_rivals !== (c.min_rivals ?? 2)
            ? { min_rivals: form.min_rivals }
            : {}),
          ...(drop.length ? { drop_pages: drop } : {}),
        }),
      );
      setSaved(true);
      onChanged();
    } catch (err) {
      setError(message(err, "Couldn't save it."));
    }
  }

  return (
    <form
      onSubmit={(e) => void save(e)}
      aria-label={`Edit ${c.company}`}
      className="space-y-4"
    >
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="font-semibold text-ink">{c.company}</h3>
          <p className="text-xs text-ink-2">
            {c.name}
            {c.report_id && (
              <>
                {" "}
                · from{" "}
                <Link
                  to={`/admin/archive/${c.report_id}`}
                  className="text-accent-ink hover:underline"
                >
                  report {c.report_id}
                </Link>
              </>
            )}
          </p>
        </div>
        <button type="button" onClick={onClose} className={quiet}>
          Close
        </button>
      </div>
      <p className="max-w-3xl text-sm text-ink-2 text-pretty">
        An edit is saved on the server and changes what the runs measure: runs
        before and after it aren't on the same case, so set the baseline again
        after editing. Edits are kept on the server (eval-cases/, next to the
        archive); to make one permanent, copy its file into
        backend/evals/cases/ in the repo.
      </p>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <label className="text-sm text-ink">
          Company
          <input
            required
            value={form.company}
            onChange={(e) => setForm({ ...form, company: e.target.value })}
            className={field}
          />
        </label>
        <label className="text-sm text-ink">
          Website
          <input
            value={form.website}
            onChange={(e) => setForm({ ...form, website: e.target.value })}
            placeholder="none"
            className={field}
          />
        </label>
        <label className="text-sm text-ink">
          Sector
          <input
            required
            value={form.sector}
            onChange={(e) => setForm({ ...form, sector: e.target.value })}
            className={field}
          />
        </label>
        <label className="text-sm text-ink">
          Fewest rivals
          <input
            type="number"
            min={1}
            max={10}
            value={form.min_rivals}
            onChange={(e) =>
              setForm({ ...form, min_rivals: Number(e.target.value) })
            }
            className={field}
          />
        </label>
      </div>

      <fieldset>
        <legend className="text-sm font-medium text-ink">
          Saved pages{" "}
          <span className="font-normal text-ink-2">
            ({left} of {c.page_list.length} kept; tick one to drop it, at least
            3 must stay)
          </span>
        </legend>
        <ul className="mt-2 max-h-80 space-y-1.5 overflow-y-auto rounded-xl border border-line p-2">
          {c.page_list.map((p) => (
            <li key={p.url} className="rounded-lg px-2 py-1.5 hover:bg-surface-2/60">
              <label className="flex items-start gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={drop.includes(p.url)}
                  onChange={() =>
                    setDrop(
                      drop.includes(p.url)
                        ? drop.filter((u) => u !== p.url)
                        : [...drop, p.url],
                    )
                  }
                  aria-label={`Drop ${p.title || p.url}`}
                  className="mt-1"
                />
                <span className="min-w-0">
                  <span
                    className={`block font-medium ${drop.includes(p.url) ? "text-ink-3 line-through" : "text-ink"}`}
                  >
                    {p.title || p.url}
                  </span>
                  <a
                    href={p.url}
                    target="_blank"
                    rel="noreferrer"
                    className="block truncate text-xs text-accent-ink hover:underline"
                  >
                    {p.url}
                  </a>
                  <span className="mt-0.5 line-clamp-2 block text-xs text-ink-2">
                    {p.chars.toLocaleString("en-GB")} characters · {p.preview}
                  </span>
                </span>
              </label>
            </li>
          ))}
        </ul>
      </fieldset>

      <div>
        <p className="text-sm font-medium text-ink">
          Saved lookups{" "}
          <span className="font-normal text-ink-2">
            ({c.lookup_names.length}: the structured sources' answers, replayed
            on every run)
          </span>
        </p>
        {c.lookup_names.length > 0 ? (
          <p className="mt-1 break-words text-xs text-ink-2">
            {c.lookup_names.join(", ")}
          </p>
        ) : (
          <p className="mt-1 text-xs text-ink-3">None saved.</p>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-3">
        <button
          type="submit"
          disabled={!changed || left < 3}
          className="rounded-full bg-ink px-4 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-40"
        >
          Save changes
        </button>
        {saved && !changed && (
          <span role="status" className="text-sm text-accent-ink">
            Saved.
          </span>
        )}
        {error && (
          <span role="alert" className="text-sm text-critical-ink">
            {error}
          </span>
        )}
      </div>
    </form>
  );
}

/**
 * Admin → Eval set: the benchmark's cases, with their latest figures, and controls for each:
 * view and edit it (details, pages), remove it (delete, revert an edit, or exclude a repo case)
 * or restore it, and add reports to the set (backend/app/admin_evals.py).
 */
export function EvalSet({ refresh = 0 }: { refresh?: number }) {
  const [cases, setCases] = useState<EvalCase[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [confirming, setConfirming] = useState<string | null>(null);

  const load = useCallback(() => {
    api.listEvalCases().then(
      (x) => {
        setCases(x);
        setError(null);
      },
      (err: unknown) => setError(message(err, "Couldn't load the eval set.")),
    );
  }, []);
  useEffect(load, [load, refresh]);

  async function act(call: () => Promise<unknown>) {
    setError(null);
    setConfirming(null);
    try {
      await call();
      load();
    } catch (err) {
      setError(message(err, "Couldn't change it."));
    }
  }

  if (!cases)
    return error ? (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    ) : (
      <div aria-busy className="h-96 animate-pulse rounded-2xl bg-surface-2" />
    );

  const running = cases.filter((c) => !c.excluded);
  return (
    <div className="space-y-8">
      <p className="max-w-3xl text-sm text-ink-2 text-pretty">
        The benchmark the report evals run on: {running.length}{" "}
        {running.length === 1 ? "case" : "cases"} in runs
        {cases.length > running.length
          ? `, ${cases.length - running.length} excluded`
          : ""}
        . Each is a real report's evidence, replayed through the live pipeline,
        so a change between runs comes from the code or the models, never from
        the web. Keep one case a company, and a spread of sectors. Changing the
        set changes what's measured: set the baseline again after (Performance),
        and the history starts a new series.
      </p>

      <AddCases onAdded={load} />

      <div className="overflow-x-auto">
        <table className="w-full min-w-[48rem] text-sm">
          <caption className="text-left text-sm font-semibold text-ink">
            Cases{" "}
            <span className="font-normal text-ink-2">
              (latest figures from the newest run that had each; precision in
              bold has reached the {Math.round(TARGET * 100)}% target)
            </span>
          </caption>
          <thead>
            <tr className="text-left text-xs text-ink-2">
              {[
                "Company",
                "Sector",
                "Pages",
                "Lookups",
                "Source",
                "Precision",
                "Recall",
                "Last run",
                "",
              ].map((h, i) => (
                <th key={i} className="py-1.5 pr-3 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => {
              const o = origin(c);
              const isOpen = open === c.name;
              return (
                <tr
                  key={c.name}
                  className={`border-t border-line align-top ${c.excluded ? "text-ink-3" : ""}`}
                >
                  <th scope="row" className="py-2 pr-3 text-left font-medium">
                    <span className={c.excluded ? "text-ink-3" : "text-ink"}>
                      {c.company}
                    </span>
                    <span className="block text-xs font-normal text-ink-3">
                      {c.website ?? c.name}
                    </span>
                  </th>
                  <td className="py-2 pr-3 text-ink-2">{c.sector}</td>
                  <td className="tabular py-2 pr-3">{c.pages}</td>
                  <td className="tabular py-2 pr-3">{c.lookups}</td>
                  <td className="py-2 pr-3">
                    <span
                      title={o.hint}
                      className={`rounded-full px-2 py-0.5 text-xs ${c.excluded ? "bg-warning/15 text-ink" : "bg-surface-2 text-ink-2"}`}
                    >
                      {o.label}
                    </span>
                  </td>
                  <td
                    className={`tabular py-2 pr-3 ${c.last?.precision != null && c.last.precision >= TARGET ? "font-semibold text-accent-ink" : ""}`}
                  >
                    {c.last && !c.last.ok ? (
                      <span className="text-critical-ink">failed</span>
                    ) : (
                      pct(c.last?.precision)
                    )}
                  </td>
                  <td className="tabular py-2 pr-3">{pct(c.last?.recall)}</td>
                  <td className="py-2 pr-3 text-xs text-ink-2">
                    {c.last ? formatDate(c.last.at) : "never"}
                  </td>
                  <td className="py-2 text-right">
                    <div className="flex justify-end gap-1.5">
                      <button
                        type="button"
                        aria-expanded={isOpen}
                        aria-label={`${isOpen ? "Close" : "View and edit"} ${c.company}`}
                        onClick={() => setOpen(isOpen ? null : c.name)}
                        className={quiet}
                      >
                        {isOpen ? "Close" : "Edit"}
                      </button>
                      {c.excluded ? (
                        <button
                          type="button"
                          aria-label={`Restore ${c.company} to the runs`}
                          onClick={() =>
                            void act(() => api.restoreEvalCase(c.name))
                          }
                          className={quiet}
                        >
                          Restore
                        </button>
                      ) : confirming === c.name ? (
                        <>
                          <button
                            type="button"
                            onClick={() =>
                              void act(() => api.removeEvalCase(c.name))
                            }
                            className="rounded-full bg-critical px-3 py-1 text-xs font-semibold text-white"
                          >
                            Yes, {o.remove.toLowerCase()}
                          </button>
                          <button
                            type="button"
                            onClick={() => setConfirming(null)}
                            className="text-xs text-ink-2 hover:text-ink"
                          >
                            Cancel
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          aria-label={`${o.remove} ${c.company}`}
                          title={o.hint}
                          onClick={() => setConfirming(c.name)}
                          className={`${quiet} hover:text-critical-ink`}
                        >
                          {o.remove}
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {error && (
        <p role="alert" className="text-sm text-critical-ink">
          {error}
        </p>
      )}

      {open && (
        <section
          aria-label="The case"
          className="rounded-2xl border border-line bg-surface p-4 sm:p-5"
        >
          <CaseEditor
            key={open}
            name={open}
            onChanged={load}
            onClose={() => setOpen(null)}
          />
        </section>
      )}
    </div>
  );
}
