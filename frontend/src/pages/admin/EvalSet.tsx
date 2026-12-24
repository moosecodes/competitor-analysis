import { useCallback, useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../../api/client";
import type { AdminReportRow, EvalCase, EvalCaseDetail } from "../../api/types";
import { Modal } from "../../components/Modal";
import { formatDate } from "../../lib/format";
import { TARGET } from "../../lib/evalMetrics";
import { useTaskRun } from "../../hooks/useTaskRun";
import { Progress } from "./ServerTasks";

const pct = (v: number | null | undefined) => (v == null ? "–" : `${Math.round(v * 100)}%`);

const message = (err: unknown, fallback: string) =>
  err instanceof ApiError || err instanceof Error ? err.message : fallback;

const field =
  "mt-1 block w-full rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent";
const secondary =
  "rounded-full border border-line px-3 py-1 text-xs font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-40";
const primary =
  "rounded-full bg-ink px-4 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-40";
const danger =
  "rounded-full bg-critical px-4 py-1.5 text-sm font-semibold text-white transition hover:opacity-90 disabled:opacity-40";

/** Where a case comes from: decides what can be undone (a repo case is in the image). */
type Origin = "repo" | "edited" | "added";
const originOf = (c: EvalCase): Origin =>
  c.where === "repo" ? "repo" : c.in_repo ? "edited" : "added";
const ORIGIN: Record<Origin, { label: string; hint: string }> = {
  repo: { label: "Repo", hint: "Saved in the repo (backend/evals/cases/). It can be excluded from runs, not deleted here." },
  edited: { label: "Edited here", hint: "The repo's case, edited on the server. It can be reverted to the repo's version." },
  added: { label: "Added here", hint: "Added on the server from a report. It can be deleted for good." },
};

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="rounded-2xl border border-line bg-surface p-4">
      <dt className="text-xs font-medium text-ink-2">{label}</dt>
      <dd className="tabular mt-1 text-2xl font-semibold text-ink">{value}</dd>
      {note && <dd className="mt-0.5 text-xs text-ink-2">{note}</dd>}
    </div>
  );
}

/** On or off for "in runs": the same control, meaning the same thing, on every row. */
function RunsSwitch({ c, busy, onChange }: { c: EvalCase; busy: boolean; onChange: (on: boolean) => void }) {
  const on = !c.excluded;
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={`Include ${c.company} in runs`}
      disabled={busy}
      onClick={() => onChange(!on)}
      className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition disabled:opacity-50 ${on ? "bg-accent" : "bg-surface-2 ring-1 ring-line-strong"}`}
    >
      <span className={`inline-block size-4 rounded-full bg-white shadow transition ${on ? "translate-x-4.5" : "translate-x-0.5"}`} />
    </button>
  );
}

/** A yes-or-no before something that can't be undone from here. */
function Confirm({
  title,
  children,
  action,
  onConfirm,
  onClose,
}: {
  title: string;
  children: ReactNode;
  action: string;
  onConfirm: () => Promise<void>;
  onClose: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <Modal title={title} onClose={onClose}>
      <div className="space-y-4 text-sm text-ink-2 text-pretty">{children}</div>
      {error && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {error}
        </p>
      )}
      <div className="mt-5 flex justify-end gap-2">
        <button type="button" onClick={onClose} className={secondary}>
          Cancel
        </button>
        <button
          type="button"
          disabled={busy}
          className={danger}
          onClick={() => {
            setBusy(true);
            onConfirm().then(onClose, (err: unknown) => {
              setError(message(err, "Couldn't do it."));
              setBusy(false);
            });
          }}
        >
          {action}
        </button>
      </div>
    </Modal>
  );
}

/** Add reports: search the archive by company, tick versions, and add them in one task. */
function AddReports({ cases, onAdded, onClose }: { cases: EvalCase[]; onAdded: () => void; onClose: () => void }) {
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<AdminReportRow[] | null>(null);
  const [picked, setPicked] = useState<number[]>([]);
  const [runId, setRunId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const run = useTaskRun(runId, onAdded);
  const names = useMemo(() => new Set(cases.map((c) => c.name)), [cases]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      api.listAllReports({ q: q.trim(), limit: 25 }).then(
        (page) => setRows(page.reports),
        (err: unknown) => setError(message(err, "Couldn't search the reports.")),
      );
    }, 250);
    return () => window.clearTimeout(timer);
  }, [q]);

  async function add() {
    setError(null);
    try {
      setRunId((await api.startTask("evals_add", picked)).id);
      setPicked([]);
    } catch (err) {
      setError(message(err, "Couldn't add them."));
    }
  }

  const toggle = (id: number) => setPicked(picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id]);

  return (
    <Modal title="Add Reports to the Eval Set" onClose={onClose} wide>
      <p className="text-sm text-ink-2 text-pretty">
        Each report you add becomes a case: its saved web pages, replayed on every run. Adding one also
        runs it once through the pipeline to save its data lookups, about the cost of one case in an
        eval run. A company has one case, so a newer report of a company already in the set replaces
        its case.
      </p>
      <label className="mt-4 block text-sm font-medium text-ink">
        Search reports
        <input
          type="search"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          placeholder="Company name, e.g. NVIDIA"
          className={field}
        />
      </label>
      <ul aria-label="Reports" className="mt-3 max-h-80 divide-y divide-line overflow-y-auto rounded-xl border border-line">
        {rows === null ? (
          <li className="p-4 text-sm text-ink-2">Searching…</li>
        ) : rows.length === 0 ? (
          <li className="p-4 text-sm text-ink-2">No reports match.</li>
        ) : (
          rows.map((r) => {
            const inSet = names.has(r.slug);
            return (
              <li key={r.id}>
                <label className="flex cursor-pointer items-start gap-3 px-3 py-2.5 hover:bg-surface-2/60">
                  <input
                    type="checkbox"
                    checked={picked.includes(r.id)}
                    onChange={() => toggle(r.id)}
                    aria-label={`Add ${r.company}, report ${r.id}`}
                    className="mt-1"
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex flex-wrap items-center gap-2">
                      <span className="font-medium text-ink">{r.company}</span>
                      {inSet && (
                        <span className="rounded-full bg-warning/15 px-2 py-0.5 text-xs text-ink">
                          In the set: replaces its case
                        </span>
                      )}
                    </span>
                    <span className="block text-xs text-ink-2">
                      Report {r.id} · {formatDate(r.generated_at)} · {r.sources} sources · {r.model}
                    </span>
                    <span title={r.sector} className="block truncate text-xs text-ink-3">
                      {r.sector}
                    </span>
                  </span>
                </label>
              </li>
            );
          })
        )}
      </ul>
      {run && (
        <div className="mt-4">
          <Progress run={run} />
        </div>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {error}
        </p>
      )}
      <div className="mt-5 flex items-center justify-end gap-2">
        <button type="button" onClick={onClose} className={secondary}>
          {run ? "Close" : "Cancel"}
        </button>
        <button type="button" disabled={picked.length === 0} onClick={() => void add()} className={primary}>
          {picked.length > 1 ? `Add ${picked.length} reports` : "Add report"}
        </button>
      </div>
    </Modal>
  );
}

/** One case: its details and pages to edit, its lookups, and what can be undone. */
function CaseEditor({
  summary,
  onChanged,
  onClose,
  onRevert,
  onDelete,
}: {
  summary: EvalCase;
  onChanged: () => void;
  onClose: () => void;
  onRevert: () => void;
  onDelete: () => void;
}) {
  const [c, setC] = useState<EvalCaseDetail | null>(null);
  const [form, setForm] = useState({ company: "", website: "", sector: "", min_rivals: 2 });
  const [drop, setDrop] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const origin = originOf(summary);

  const show = useCallback((x: EvalCaseDetail) => {
    setC(x);
    setForm({ company: x.company, website: x.website ?? "", sector: x.sector, min_rivals: x.min_rivals ?? 2 });
    setDrop([]);
  }, []);
  useEffect(() => {
    api.getEvalCase(summary.name).then(show, (err: unknown) => setError(message(err, "Couldn't load the case.")));
  }, [summary.name, show]);

  const changed =
    !!c &&
    (form.company !== c.company ||
      form.website !== (c.website ?? "") ||
      form.sector !== c.sector ||
      form.min_rivals !== (c.min_rivals ?? 2) ||
      drop.length > 0);
  const left = c ? c.page_list.length - drop.length : 0;

  async function save(e: FormEvent) {
    e.preventDefault();
    if (!c) return;
    setError(null);
    setSaved(false);
    try {
      show(
        await api.editEvalCase(c.name, {
          ...(form.company !== c.company ? { company: form.company } : {}),
          ...(form.website !== (c.website ?? "") ? { website: form.website } : {}),
          ...(form.sector !== c.sector ? { sector: form.sector } : {}),
          ...(form.min_rivals !== (c.min_rivals ?? 2) ? { min_rivals: form.min_rivals } : {}),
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
    <Modal title={summary.company} onClose={onClose} wide>
      {!c ? (
        error ? (
          <p role="alert" className="text-sm text-critical-ink">
            {error}
          </p>
        ) : (
          <div aria-busy className="h-40 animate-pulse rounded-xl bg-surface-2" />
        )
      ) : (
        <form onSubmit={(e) => void save(e)} aria-label={`Edit ${c.company}`} className="space-y-5">
          <p className="text-xs text-ink-2">
            <span className="rounded-full bg-surface-2 px-2 py-0.5">{ORIGIN[origin].label}</span> · {c.name}
            {c.report_id && (
              <>
                {" "}
                · from{" "}
                <Link to={`/account/admin/archive/${c.report_id}`} className="text-accent-ink hover:underline">
                  report {c.report_id}
                </Link>
              </>
            )}
            {summary.excluded && " · excluded from runs"}
          </p>

          <div className="grid gap-3 sm:grid-cols-2">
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
                onChange={(e) => setForm({ ...form, min_rivals: Number(e.target.value) })}
                className={field}
              />
            </label>
          </div>

          <fieldset>
            <legend className="text-sm font-medium text-ink">
              Saved pages{" "}
              <span className="font-normal text-ink-2">
                ({left} of {c.page_list.length} kept; tick one to drop it, at least 3 must stay)
              </span>
            </legend>
            <ul className="mt-2 max-h-64 space-y-1 overflow-y-auto rounded-xl border border-line p-2">
              {c.page_list.map((p) => {
                const dropped = drop.includes(p.url);
                return (
                  <li key={p.url} className="rounded-lg px-2 py-1.5 hover:bg-surface-2/60">
                    <label className="flex items-start gap-2 text-sm">
                      <input
                        type="checkbox"
                        checked={dropped}
                        onChange={() => setDrop(dropped ? drop.filter((u) => u !== p.url) : [...drop, p.url])}
                        aria-label={`Drop ${p.title || p.url}`}
                        className="mt-1"
                      />
                      <span className="min-w-0">
                        <span className={`block font-medium ${dropped ? "text-ink-3 line-through" : "text-ink"}`}>
                          {p.title || p.url}
                        </span>
                        <a href={p.url} target="_blank" rel="noreferrer" className="block truncate text-xs text-accent-ink hover:underline">
                          {p.url}
                        </a>
                        <span className="mt-0.5 line-clamp-2 block text-xs text-ink-2">
                          {p.chars.toLocaleString("en-GB")} characters · {p.preview}
                        </span>
                      </span>
                    </label>
                  </li>
                );
              })}
            </ul>
          </fieldset>

          <div>
            <p className="text-sm font-medium text-ink">
              Saved lookups{" "}
              <span className="font-normal text-ink-2">
                ({c.lookup_names.length}: the data sources' answers, replayed on every run)
              </span>
            </p>
            {c.lookup_names.length > 0 ? (
              <p className="mt-1 break-words text-xs text-ink-2">{c.lookup_names.join(", ")}</p>
            ) : (
              <p className="mt-1 text-xs text-ink-3">None saved.</p>
            )}
          </div>

          <p className="rounded-xl bg-surface-2/60 p-3 text-xs text-ink-2 text-pretty">
            Saving changes what the evals measure: runs before and after an edit aren't on the same
            case, so run the evals again and set the baseline afterwards. Edits are kept on the server;
            to make one permanent, copy its file into backend/evals/cases/.
          </p>

          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" disabled={!changed || left < 3} className={primary}>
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

          <section aria-label="Undo" className={`rounded-xl border p-4 ${origin === "repo" ? "border-line" : "border-critical/30"}`}>
            <h3 className="text-sm font-semibold text-ink">
              {origin === "repo" ? "Removing It" : origin === "edited" ? "Revert the Edits" : "Delete the Case"}
            </h3>
            {origin === "repo" ? (
              <p className="mt-1 text-sm text-ink-2 text-pretty">
                This case is saved in the repo, so it can't be deleted here. To leave it out of runs, switch
                it off in the list; it stays listed, and can be switched back on.
              </p>
            ) : (
              <div className="mt-1 flex flex-wrap items-center justify-between gap-3">
                <p className="max-w-md text-sm text-ink-2 text-pretty">
                  {origin === "edited"
                    ? "Drops every edit made on the server and goes back to the repo's version of the case."
                    : "Removes this case from the server for good. Adding its report again would make a new one."}
                </p>
                <button type="button" onClick={origin === "edited" ? onRevert : onDelete} className={danger}>
                  {origin === "edited" ? "Revert to the repo's version" : "Delete case"}
                </button>
              </div>
            )}
          </section>
        </form>
      )}
    </Modal>
  );
}

type Filter = "all" | "running" | "excluded";

/**
 * Admin → Eval set: the benchmark's cases with their latest figures. A switch on every row puts a
 * case in or out of runs; Edit opens it (details, pages, and reverting or deleting it, where that's
 * possible); Add reports searches the archive (backend/app/admin_evals.py).
 */
export function EvalSet({ refresh = 0 }: { refresh?: number }) {
  const [cases, setCases] = useState<EvalCase[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [confirm, setConfirm] = useState<{ kind: "revert" | "delete"; c: EvalCase } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);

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

  async function setRuns(c: EvalCase, on: boolean) {
    setError(null);
    setBusy(c.name);
    try {
      await (on ? api.restoreEvalCase(c.name) : api.excludeEvalCase(c.name));
      load();
    } catch (err) {
      setError(message(err, "Couldn't change it."));
    } finally {
      setBusy(null);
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
  const excluded = cases.length - running.length;
  const sectors = new Set(running.map((c) => c.sector)).size;
  const lastAt = cases.map((c) => c.last?.at).filter((x): x is string => !!x).sort().at(-1);
  const needle = q.trim().toLowerCase();
  const shown = cases.filter(
    (c) =>
      (filter === "all" || (filter === "running" ? !c.excluded : c.excluded)) &&
      (!needle || `${c.company} ${c.sector} ${c.website ?? ""}`.toLowerCase().includes(needle)),
  );
  const editingCase = cases.find((c) => c.name === editing);
  const tabs: [Filter, string, number][] = [
    ["all", "All", cases.length],
    ["running", "In runs", running.length],
    ["excluded", "Excluded", excluded],
  ];

  return (
    <div className="space-y-6">
      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat label="In runs" value={String(running.length)} note={running.length === 1 ? "case" : "cases"} />
        <Stat label="Excluded" value={String(excluded)} note="kept, left out of runs" />
        <Stat label="Sectors" value={String(sectors)} note="among the cases in runs" />
        <Stat label="Last measured" value={lastAt ? formatDate(lastAt) : "never"} note="the newest run with a case" />
      </dl>

      <p className="rounded-xl border border-line bg-surface p-3 text-sm text-ink-2 text-pretty">
        <strong className="font-semibold text-ink">Changing the set changes what's measured.</strong> After
        adding, excluding or editing cases, run the evals again and set the baseline on{" "}
        <Link to="/account/admin/performance" className="text-accent-ink hover:underline">
          Performance
        </Link>
        : the history then starts a new series.
      </p>

      <div className="flex flex-wrap items-center justify-between gap-3">
        <div role="tablist" aria-label="Show" className="inline-flex rounded-full border border-line p-0.5">
          {tabs.map(([id, label, n]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={filter === id}
              onClick={() => setFilter(id)}
              className={`rounded-full px-3 py-1 text-xs font-medium transition ${filter === id ? "bg-ink text-plane" : "text-ink-2 hover:text-ink"}`}
            >
              {label} <span className="tabular opacity-70">{n}</span>
            </button>
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <input
            type="search"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            placeholder="Filter by company or sector"
            aria-label="Filter cases"
            className="w-56 rounded-full border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent"
          />
          <button type="button" onClick={() => setAdding(true)} className={primary}>
            Add reports
          </button>
        </div>
      </div>

      {error && (
        <p role="alert" className="text-sm text-critical-ink">
          {error}
        </p>
      )}

      <div className="overflow-x-auto rounded-2xl border border-line">
        <table className="w-full min-w-[52rem] text-sm">
          <caption className="sr-only">
            Cases, with the latest figures from the newest run that had each; precision in colour has reached
            the {Math.round(TARGET * 100)}% target
          </caption>
          <thead className="bg-surface">
            <tr className="text-left text-xs text-ink-2">
              {["Company", "Sector", "Evidence", "Source", "Precision", "Recall", "Last run", "In runs", ""].map(
                (h, i) => (
                  <th key={i} className="whitespace-nowrap px-3 py-2 font-medium">
                    {h}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {shown.length === 0 ? (
              <tr>
                <td colSpan={9} className="px-3 py-8 text-center text-sm text-ink-2">
                  {cases.length === 0 ? "No cases yet: add reports to start the set." : "No cases match."}
                </td>
              </tr>
            ) : (
              shown.map((c) => {
                const o = ORIGIN[originOf(c)];
                return (
                  <tr key={c.name} className={`border-t border-line align-middle ${c.excluded ? "opacity-60" : ""}`}>
                    <th scope="row" className="px-3 py-2.5 text-left font-medium">
                      <span className="text-ink">{c.company}</span>
                      <span className="block text-xs font-normal text-ink-3">{c.website ?? c.name}</span>
                    </th>
                    <td className="max-w-56 px-3 py-2.5 text-ink-2">
                      <span title={c.sector} className="line-clamp-2">
                        {c.sector}
                      </span>
                    </td>
                    <td className="tabular whitespace-nowrap px-3 py-2.5 text-xs text-ink-2">
                      {c.pages} pages
                      <span className="block">{c.lookups} lookups</span>
                    </td>
                    <td className="px-3 py-2.5">
                      <span title={o.hint} className="rounded-full bg-surface-2 px-2 py-0.5 text-xs text-ink-2">
                        {o.label}
                      </span>
                    </td>
                    <td
                      className={`tabular px-3 py-2.5 ${c.last?.precision != null && c.last.precision >= TARGET ? "font-semibold text-accent-ink" : ""}`}
                    >
                      {c.last && !c.last.ok ? <span className="text-critical-ink">failed</span> : pct(c.last?.precision)}
                    </td>
                    <td className="tabular px-3 py-2.5">{pct(c.last?.recall)}</td>
                    <td className="whitespace-nowrap px-3 py-2.5 text-xs text-ink-2">{c.last ? formatDate(c.last.at) : "never"}</td>
                    <td className="px-3 py-2.5">
                      <RunsSwitch c={c} busy={busy === c.name} onChange={(on) => void setRuns(c, on)} />
                    </td>
                    <td className="px-3 py-2.5 text-right">
                      <button
                        type="button"
                        aria-label={`Edit ${c.company}`}
                        onClick={() => setEditing(c.name)}
                        className={secondary}
                      >
                        Edit
                      </button>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      {adding && <AddReports cases={cases} onAdded={load} onClose={() => setAdding(false)} />}
      {editingCase && !confirm && (
        <CaseEditor
          key={editingCase.name}
          summary={editingCase}
          onChanged={load}
          onClose={() => setEditing(null)}
          onRevert={() => setConfirm({ kind: "revert", c: editingCase })}
          onDelete={() => setConfirm({ kind: "delete", c: editingCase })}
        />
      )}
      {confirm && (
        <Confirm
          title={confirm.kind === "revert" ? `Revert ${confirm.c.company}?` : `Delete ${confirm.c.company}?`}
          action={confirm.kind === "revert" ? "Revert to the repo's version" : "Delete case"}
          onClose={() => setConfirm(null)}
          onConfirm={async () => {
            await (confirm.kind === "revert" ? api.revertEvalCase(confirm.c.name) : api.deleteEvalCase(confirm.c.name));
            setEditing(null);
            load();
          }}
        >
          <p>
            {confirm.kind === "revert"
              ? "Every edit made to this case on the server is dropped, and the runs use the repo's version again."
              : "The case is removed from the server for good: its saved pages and lookups go with it."}
          </p>
          <p>Runs before and after this aren't on the same set: run the evals again and set the baseline afterwards.</p>
        </Confirm>
      )}
    </div>
  );
}
