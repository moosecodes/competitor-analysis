import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../api/client";
import type { AccessCode, AccessEvent } from "../api/types";
import { Check, Copy, Link as LinkIcon, Lock, Refresh, SignOut, Trash } from "../components/icons";
import { useAccess } from "../hooks/useAccess";
import { codeLink, describeAgent, EVENT_LABEL, formatDateTime } from "../lib/activity";
import { formatAge } from "../lib/format";

const WEEK_MS = 7 * 86_400_000;

export function AdminPage() {
  const { role, required, logout } = useAccess();
  useEffect(() => {
    document.title = "Admin · Compete";
  }, []);
  return role === "admin" ? <AdminPanel /> : <AdminOnly required={required} logout={logout} />;
}

function AdminOnly({ required, logout }: { required: boolean; logout: () => Promise<void> }) {
  return (
    <div className="mx-auto max-w-xl px-4 py-24 text-center sm:px-6">
      <span className="mx-auto grid size-12 place-items-center rounded-2xl border border-line bg-surface text-ink-2">
        <Lock width={20} height={20} />
      </span>
      <h1 className="mt-5 font-serif text-3xl font-semibold text-ink">Admin only</h1>
      <p className="mt-2 text-ink-2 text-pretty">
        {required
          ? "This page needs the admin code. Sign out, then sign in with it."
          : "The admin panel isn't set up: set ADMIN_CODE on the server."}
      </p>
      {required && (
        <button
          type="button"
          onClick={() => void logout()}
          className="mt-8 inline-flex items-center gap-2 rounded-xl bg-ink px-4 py-2.5 text-sm font-medium text-plane transition hover:opacity-90"
        >
          <SignOut /> Sign out
        </button>
      )}
    </div>
  );
}

// `now` is captured when the data loads, so relative times render purely.
type Data = { codes: AccessCode[]; log: AccessEvent[]; now: Date };

function AdminPanel() {
  const [data, setData] = useState<Data | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [created, setCreated] = useState<AccessCode | null>(null);
  const [filter, setFilter] = useState("all");

  const load = useCallback(
    () =>
      Promise.all([api.listCodes(), api.getLog()]).then(
        ([codes, log]) => {
          setData({ codes, log, now: new Date() });
          setLoadError(null);
        },
        (err: unknown) => setLoadError(err instanceof Error ? err.message : "Couldn't load the admin data."),
      ),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);

  async function remove(code: AccessCode) {
    if (!window.confirm(`Delete the code for “${code.comment}”? Anyone using it is signed out.`)) return;
    try {
      await api.deleteCode(code.id);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Couldn't delete the code.");
    }
    if (created?.id === code.id) setCreated(null);
    await load();
  }

  function showActivity(who: string) {
    setFilter(who);
    document.getElementById("activity")?.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  return (
    <div className="mx-auto max-w-6xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="eyebrow">Admin</p>
          <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">Access codes</h1>
          <p className="mt-2 max-w-2xl text-ink-2 text-pretty">
            Give each recruiter or hiring manager their own code or sign-in link, then see when they visit and what
            they read.
          </p>
        </div>
        <button
          type="button"
          onClick={() => void load()}
          className="inline-flex items-center gap-1.5 rounded-full border border-line px-3 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink"
        >
          <Refresh /> Refresh
        </button>
      </div>

      {loadError && (
        <p role="alert" className="mt-6 text-sm text-critical-ink">
          {loadError}
        </p>
      )}

      {data && <Stats data={data} />}

      <NewCodeForm
        created={created}
        onCreated={(code) => {
          setCreated(code);
          void load();
        }}
      />

      {data && (
        <>
          <CodesTable data={data} onDelete={remove} onActivity={showActivity} />
          <ActivityLog data={data} filter={filter} setFilter={setFilter} />
        </>
      )}
      {!data && !loadError && <p className="mt-10 text-sm text-ink-2">Loading…</p>}
    </div>
  );
}

// ---------------------------------------------------------------- stats
function Stats({ data }: { data: Data }) {
  const recent = data.log.filter((e) => data.now.getTime() - new Date(e.at).getTime() < WEEK_MS);
  const people = new Set(recent.filter((e) => e.event === "login" && e.who && !e.who.startsWith("admin:")).map((e) => e.who));
  const tiles = [
    { label: "Codes", value: data.codes.length },
    { label: "People signed in · 7 days", value: people.size },
    { label: "Report views · 7 days", value: recent.filter((e) => e.event === "view_report").length },
  ];
  return (
    <dl className="mt-8 grid grid-cols-1 gap-px overflow-hidden rounded-2xl border border-line bg-line sm:grid-cols-3">
      {tiles.map((t) => (
        <div key={t.label} className="bg-surface px-5 py-4">
          <dt className="text-sm text-ink-2">{t.label}</dt>
          <dd className="tabular mt-1 text-3xl font-semibold tracking-tight text-ink">{t.value}</dd>
        </div>
      ))}
    </dl>
  );
}

// ---------------------------------------------------------------- new code
const inputClass =
  "w-full rounded-xl border border-line-strong/70 bg-plane px-3 py-2.5 text-ink outline-none transition placeholder:text-ink-3 focus:border-accent focus:ring-4 focus:ring-accent/15";

function NewCodeForm({ created, onCreated }: { created: AccessCode | null; onCreated: (code: AccessCode) => void }) {
  const [comment, setComment] = useState("");
  const [code, setCode] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!comment.trim() || submitting) return;
    setSubmitting(true);
    setError(null);
    try {
      onCreated(await api.createCode(comment.trim(), code.trim()));
      setComment("");
      setCode("");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't create the code.");
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section aria-labelledby="new-code-title" className="mt-10 rounded-2xl border border-line bg-surface p-5 sm:p-6">
      <h2 id="new-code-title" className="font-semibold text-ink">
        New code
      </h2>
      <form onSubmit={submit} className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-[1fr_15rem_auto] sm:items-end">
        <label className="block">
          <span className="text-sm font-medium text-ink">Who is it for?</span>
          <input
            value={comment}
            onChange={(e) => setComment(e.target.value)}
            placeholder="Jane Doe, recruiter at Acme"
            maxLength={200}
            className={`${inputClass} mt-1.5`}
          />
        </label>
        <label className="block">
          <span className="text-sm font-medium text-ink">
            Code <span className="font-normal text-ink-3">(optional)</span>
          </span>
          <input
            value={code}
            onChange={(e) => setCode(e.target.value)}
            placeholder="Generated if empty"
            maxLength={64}
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            className={`${inputClass} mt-1.5 font-mono`}
          />
        </label>
        <button
          type="submit"
          disabled={!comment.trim() || submitting}
          className="inline-flex items-center justify-center rounded-xl bg-ink px-4 py-2.5 font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {submitting ? "Creating…" : "Create code"}
        </button>
      </form>
      <p role="alert" className="mt-2 min-h-5 text-sm text-critical-ink">
        {error}
      </p>

      {created && (
        <div className="mt-2 rounded-xl border border-accent/30 bg-accent-soft p-4">
          <p className="text-sm text-ink-2">
            Code for <span className="font-medium text-ink">{created.comment}</span>
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-2">
            <code className="font-mono text-xl font-semibold tracking-wide text-ink">{created.code}</code>
            <div className="flex flex-wrap gap-2">
              <CopyButton text={created.code} label="Copy code" />
              <CopyButton text={codeLink(created.code)} label="Copy sign-in link" icon="link" />
            </div>
          </div>
          <p className="mt-2 text-xs text-ink-2">The sign-in link unlocks the site in one click.</p>
        </div>
      )}
    </section>
  );
}

function CopyButton({ text, label, icon = "copy", compact = false }: { text: string; label: string; icon?: "copy" | "link"; compact?: boolean }) {
  const [copied, setCopied] = useState(false);
  function copy() {
    navigator.clipboard.writeText(text).then(
      () => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1500);
      },
      () => undefined,
    );
  }
  const Icon = copied ? Check : icon === "link" ? LinkIcon : Copy;
  return (
    <button
      type="button"
      onClick={copy}
      title={compact ? label : undefined}
      aria-label={compact ? label : undefined}
      className={`inline-flex items-center gap-1.5 rounded-lg border border-line bg-surface text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink ${compact ? "size-8 justify-center" : "px-2.5 py-1.5"}`}
    >
      <Icon width={14} height={14} />
      {!compact && (copied ? "Copied" : label)}
      {compact && <span className="sr-only" aria-live="polite">{copied ? "Copied" : ""}</span>}
    </button>
  );
}

// ---------------------------------------------------------------- codes
const th = "px-4 py-2.5 font-medium";
const td = "px-4 py-3 align-middle";

function CodesTable({
  data,
  onDelete,
  onActivity,
}: {
  data: Data;
  onDelete: (code: AccessCode) => void;
  onActivity: (who: string) => void;
}) {
  return (
    <section aria-labelledby="codes-title" className="mt-12">
      <h2 id="codes-title" className="text-lg font-semibold text-ink">
        Codes <span className="tabular ml-1 font-normal text-ink-2">{data.codes.length}</span>
      </h2>
      {data.codes.length === 0 ? (
        <p className="mt-3 text-sm text-ink-2">No codes yet. Create one above for each person you send the site to.</p>
      ) : (
        <div className="relative mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
          <table className="w-full min-w-[46rem] text-left text-sm">
            <thead className="border-b border-line text-xs text-ink-2">
              <tr>
                <th className={th}>Who</th>
                <th className={th}>Code</th>
                <th className={th}>Created</th>
                <th className={th}>Last used</th>
                <th className={`${th} text-right`}>Sign-ins</th>
                <th className={th}>
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {data.codes.map((c) => (
                <tr key={c.id}>
                  <td className={`${td} font-medium text-ink`}>{c.comment}</td>
                  <td className={td}>
                    <div className="flex items-center gap-2">
                      <code className="font-mono text-ink">{c.code}</code>
                      <CopyButton text={c.code} label={`Copy code for ${c.comment}`} compact />
                      <CopyButton text={codeLink(c.code)} label={`Copy sign-in link for ${c.comment}`} icon="link" compact />
                    </div>
                  </td>
                  <td className={`${td} text-ink-2`} title={formatDateTime(c.created_at)}>
                    {formatAge(c.created_at, data.now)}
                  </td>
                  <td className={`${td} ${c.last_used_at ? "text-ink-2" : "text-ink-3"}`} title={c.last_used_at ? formatDateTime(c.last_used_at) : undefined}>
                    {c.last_used_at ? formatAge(c.last_used_at, data.now) : "Never"}
                  </td>
                  <td className={`${td} tabular text-right text-ink`}>{c.logins}</td>
                  <td className={`${td} text-right`}>
                    <div className="flex justify-end gap-1">
                      <button
                        type="button"
                        onClick={() => onActivity(`code:${c.id}`)}
                        className="rounded-lg px-2.5 py-1.5 text-ink-2 transition hover:bg-surface-2 hover:text-ink"
                      >
                        Activity
                      </button>
                      <button
                        type="button"
                        onClick={() => onDelete(c)}
                        aria-label={`Delete code for ${c.comment}`}
                        title="Delete"
                        className="inline-flex size-8 items-center justify-center rounded-lg text-ink-2 transition hover:bg-surface-2 hover:text-critical-ink"
                      >
                        <Trash width={14} height={14} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- activity
function ActivityLog({ data, filter, setFilter }: { data: Data; filter: string; setFilter: (v: string) => void }) {
  // Everyone in the log or with a code; wrong codes have no `who`.
  const options = useMemo(() => {
    const seen = new Map<string, string>();
    for (const c of data.codes) seen.set(`code:${c.id}`, c.comment);
    for (const e of data.log) if (!seen.has(e.who ?? "none")) seen.set(e.who ?? "none", e.label);
    return [...seen].sort((a, b) => a[1].localeCompare(b[1]));
  }, [data]);
  const rows = filter === "all" ? data.log : data.log.filter((e) => (e.who ?? "none") === filter);

  return (
    <section id="activity" aria-labelledby="activity-title" className="mt-12 scroll-mt-20">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="activity-title" className="text-lg font-semibold text-ink">
            Activity <span className="tabular ml-1 font-normal text-ink-2">{rows.length}</span>
          </h2>
          <p className="mt-1 text-sm text-ink-2">
            Sign-ins, visits (at most one per half hour), report views and generations. Your own use as admin isn't
            logged.
          </p>
        </div>
        <label className="flex items-center gap-2 text-sm text-ink-2">
          Show
          <select
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            className="max-w-[16rem] rounded-lg border border-line-strong/70 bg-surface px-2.5 py-1.5 text-ink outline-none focus:border-accent focus:ring-4 focus:ring-accent/15"
          >
            <option value="all">Everyone</option>
            {options.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {rows.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">Nothing yet.</p>
      ) : (
        <div className="relative mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
          <table className="w-full min-w-[50rem] text-left text-sm">
            <thead className="border-b border-line text-xs text-ink-2">
              <tr>
                <th className={th}>When</th>
                <th className={th}>Who</th>
                <th className={th}>What</th>
                <th className={th}>IP address</th>
                <th className={th}>Browser</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {rows.map((e, i) => (
                <tr key={`${e.at}-${i}`}>
                  <td className={`${td} whitespace-nowrap text-ink-2`} title={e.at}>
                    {formatDateTime(e.at)}
                  </td>
                  <td className={`${td} ${e.who ? "font-medium text-ink" : "text-ink-3"}`}>{e.label}</td>
                  <td className={td}>
                    <span className={e.event === "failed" ? "text-critical-ink" : "text-ink"}>{EVENT_LABEL[e.event]}</span>
                    {e.event === "view_report" && e.detail && (
                      <>
                        {" "}
                        <Link to={`/r/${e.detail}`} className="text-accent-ink underline-offset-2 hover:underline">
                          {e.detail}
                        </Link>
                      </>
                    )}
                    {e.event === "generate" && e.detail && <span className="text-ink-2"> “{e.detail}”</span>}
                  </td>
                  <td className={`${td} font-mono text-ink-2`}>{e.ip}</td>
                  <td className={`${td} text-ink-2`} title={e.user_agent}>
                    {describeAgent(e.user_agent)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
