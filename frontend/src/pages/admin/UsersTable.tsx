import { Fragment, useEffect, useMemo, useState, type ReactNode } from "react";
import { api } from "../../api/client";
import type { PlanName, UserRow } from "../../api/types";
import { GoogleG, Mail, Search } from "../../components/icons";
import { describeAgent } from "../../lib/activity";
import { formatAge, formatDateTime } from "../../lib/format";

type SortKey = "last_seen" | "name" | "plan" | "sign_ins" | "visits" | "reports" | "ips";

const PLAN_ORDER: Record<PlanName, number> = { starter: 0, pro: 1, executive: 2, team: 3, enterprise: 4 };
const PLAN_LABEL: Record<PlanName, string> = { starter: "Starter", pro: "Pro", executive: "Executive", team: "Team", enterprise: "Enterprise" };

const time = (iso: string | null) => (iso ? Date.parse(iso) : 0);

function sortValue(u: UserRow, key: SortKey): number | string {
  switch (key) {
    case "name":
      return (u.name || u.email).toLowerCase();
    case "plan":
      return PLAN_ORDER[u.plan];
    case "last_seen":
      return time(u.last_seen);
    case "ips":
      return u.ips.length;
    default:
      return u[key];
  }
}

/** Credits spent against the allowance (backend/app/billing.py). */
function usage(u: UserRow): string {
  const n = (v: number) => v.toLocaleString("en-US");
  if (u.limit === null) return `${n(u.used)} credits (no limit)`;
  return `${n(u.used)} of ${n(u.limit)} credits ${u.period === "total" ? "free, ever" : "this month"}`;
}

/** A CSV of the rows shown, one IP column holding every address. */
function toCsv(rows: UserRow[]): string {
  const cell = (v: string | number | boolean | null) => {
    const text = v === null ? "" : String(v);
    // quoted, doubled quotes; a leading =, +, - or @ can't become a spreadsheet formula
    return `"${(/^[=+\-@]/.test(text) ? `'${text}` : text).replace(/"/g, '""')}"`;
  };
  const head = ["Name", "Email", "Sign-in", "Admin", "Plan", "Plan set by", "Team", "Sign-ins", "Visits", "Report views",
    "Reports generated", "Credits used", "Credit limit", "Watches", "Tracked", "API keys", "Last IP", "IPs", "Browser",
    "Last seen", "Joined"];
  const lines = rows.map((u) =>
    [u.name, u.email, u.kind, u.admin, u.plan, u.plan_source, u.team, u.sign_ins, u.visits, u.views, u.reports, u.used,
      u.limit, u.watches, u.tracked, u.api_keys, u.ips[0]?.ip ?? null, u.ips.map((s) => s.ip).join(" "),
      describeAgent(u.user_agent), u.last_seen, u.first_seen].map(cell).join(","),
  );
  return [head.map(cell).join(","), ...lines].join("\r\n");
}

function download(rows: UserRow[]) {
  const url = URL.createObjectURL(new Blob([toCsv(rows)], { type: "text/csv;charset=utf-8" }));
  const a = document.createElement("a");
  a.href = url;
  a.download = `compete-users-${new Date().toISOString().slice(0, 10)}.csv`;
  a.click();
  URL.revokeObjectURL(url);
}

/**
 * Admin → Users (backend/app/admin_users.py): every account with who it is, its plan and usage,
 * what it has done and set up, and the IP addresses and browser it used. Searchable by name,
 * email or IP, filterable by plan, sortable by any figure; a row opens to every IP seen.
 */
const PAGE = 50;

export function UsersTable({
  refresh,
  manage,
  toolbar,
}: {
  refresh: number;
  /** What an open row shows to change the account (its plan, terms, reports): Admin's Users. */
  manage?: (account: string) => ReactNode;
  /** Beside Download CSV (e.g. copying every address). */
  toolbar?: ReactNode;
}) {
  // The accounts loaded so far for this search and plan (the server searches, filters and
  // pages: only a page's accounts are read in full), and how many match in all.
  const [loaded, setLoaded] = useState<{ key: string; users: UserRow[]; total: number } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState(""); // the query, once typing pauses
  const [plan, setPlan] = useState<PlanName | "all">("all");
  const [sort, setSort] = useState<{ key: SortKey; desc: boolean }>({ key: "last_seen", desc: true });
  const [open, setOpen] = useState<string | null>(null);
  const [more, setMore] = useState(false);
  const now = new Date();
  const key = `${search}\u0000${plan}\u0000${refresh}`;
  // While a new search loads, the last results stay (no flicker as you type); "Load more" waits for it.
  const users = loaded?.users ?? null;
  const total = loaded?.total ?? 0;
  const current = loaded?.key === key;

  useEffect(() => {
    const timer = setTimeout(() => setSearch(query.trim()), 300);
    return () => clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    let live = true;
    api.usersPage(search, plan === "all" ? "" : plan, 0, PAGE).then(
      (page) => {
        if (!live) return;
        setError(null);
        setLoaded({ key, users: Array.isArray(page.users) ? page.users : [], total: page.total ?? 0 });
      },
      (err: unknown) => live && setError(err instanceof Error ? err.message : "Couldn't load the users."),
    );
    return () => {
      live = false;
    };
  }, [key, search, plan]);

  async function loadMore() {
    if (!users || more || !current) return;
    setMore(true);
    try {
      const page = await api.usersPage(search, plan === "all" ? "" : plan, users.length, PAGE);
      setLoaded((now) => (now && now.key === key ? { ...now, users: [...now.users, ...page.users] } : now));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't load more users.");
    } finally {
      setMore(false);
    }
  }

  // Sorting is of the accounts loaded (the server's order is most recently seen first).
  const shown = useMemo(() => {
    if (!users) return [];
    return [...users].sort((a, b) => {
      const x = sortValue(a, sort.key);
      const y = sortValue(b, sort.key);
      const order = x < y ? -1 : x > y ? 1 : 0;
      return sort.desc ? -order : order;
    });
  }, [users, sort]);

  function header(key: SortKey, label: string, right = false) {
    const active = sort.key === key;
    return (
      <th className={`${th} ${right ? "text-right" : ""}`} aria-sort={active ? (sort.desc ? "descending" : "ascending") : "none"}>
        <button
          type="button"
          onClick={() => setSort({ key, desc: active ? !sort.desc : key !== "name" })}
          className={`inline-flex items-center gap-1 hover:text-ink ${active ? "text-ink" : ""}`}
        >
          {label}
          <span aria-hidden className={active ? "" : "invisible"}>
            {sort.desc ? "↓" : "↑"}
          </span>
        </button>
      </th>
    );
  }

  if (error) {
    return (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    );
  }
  if (!users) return <p className="text-sm text-ink-2">Loading…</p>;

  const signedIn = users.filter((u) => u.last_seen && now.getTime() - time(u.last_seen) < 7 * 86_400_000).length;
  return (
    <section aria-labelledby="users-title">
      <h2 id="users-title" className="sr-only">
        Users
      </h2>
      <p className="max-w-3xl text-sm text-ink-2 text-pretty">
        Every account, with its plan, use and the IP addresses it signed in from: {total} match, {signedIn} of those shown
        seen this week. IPs and browsers come from each account's own record (its last 50 IPs) and the activity log. Your own use as
        admin isn't tracked.
      </p>

      <div className="mt-4 flex flex-wrap items-center gap-2">
        <label className="relative w-full sm:w-auto sm:min-w-0 sm:max-w-xs sm:flex-1">
          <span className="sr-only">Search users</span>
          <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-ink-3" />
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Name, email or IP"
            className="w-full rounded-full border border-line-strong/70 bg-surface py-1.5 pl-9 pr-3 text-sm text-ink outline-none focus:border-accent"
          />
        </label>
        <label className="text-sm text-ink-2">
          <span className="sr-only">Plan</span>
          <select
            value={plan}
            onChange={(e) => setPlan(e.target.value as PlanName | "all")}
            className="rounded-full border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink"
          >
            <option value="all">All plans</option>
            {(Object.keys(PLAN_LABEL) as PlanName[]).map((p) => (
              <option key={p} value={p}>
                {PLAN_LABEL[p]}
              </option>
            ))}
          </select>
        </label>
        <span className="tabular text-sm text-ink-2" aria-live="polite">
          {shown.length === total ? `${total} users` : `${shown.length} of ${total}`}
        </span>
        <span className="ml-auto flex flex-wrap items-center gap-2">
          {toolbar}
          <button
            type="button"
            onClick={() => download(shown)}
            disabled={shown.length === 0}
            className="rounded-full border border-line px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-40"
          >
            Download CSV
          </button>
        </span>
      </div>

      {shown.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">{!search && plan === "all" ? "No one has signed up yet." : "No users match."}</p>
      ) : (
        <div className="relative mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
          <table className="w-full min-w-[52rem] text-left text-sm">
            <thead className="border-b border-line text-xs text-ink-2">
              <tr>
                <th className={th}>
                  <span className="sr-only">Details</span>
                </th>
                {header("name", "User")}
                {header("plan", "Plan")}
                {header("sign_ins", "Sign-ins", true)}
                {header("visits", "Visits", true)}
                {header("reports", "Reports", true)}
                {header("ips", "Last IP")}
                {header("last_seen", "Last seen")}
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {shown.map((u) => {
                const expanded = open === u.key;
                const detailsId = `user-${u.key.replace(/[^a-z0-9]/gi, "-")}`;
                return (
                  <Fragment key={u.key}>
                    <tr className={expanded ? "bg-surface-2/50" : undefined}>
                      <td className={`${td} w-8 pr-0`}>
                        <button
                          type="button"
                          aria-expanded={expanded}
                          aria-controls={detailsId}
                          onClick={() => setOpen(expanded ? null : u.key)}
                          className="grid size-6 place-items-center rounded-md text-ink-2 hover:bg-surface-2 hover:text-ink"
                        >
                          <span aria-hidden className={`transition ${expanded ? "rotate-90" : ""}`}>
                            ›
                          </span>
                          <span className="sr-only">{expanded ? "Hide" : "Show"} details for {u.name || u.email}</span>
                        </button>
                      </td>
                      <td className={td}>
                        <span className="flex items-center gap-2.5">
                          <span aria-hidden className="grid size-7 shrink-0 place-items-center rounded-full bg-surface-2 text-ink-2">
                            {u.kind === "google" ? <GoogleG width={14} height={14} /> : <Mail />}
                          </span>
                          <span className="min-w-0">
                            <span className="flex items-center gap-1.5 font-medium text-ink">
                              <span className="truncate">{u.name || "–"}</span>
                              {u.admin && <span className="rounded bg-accent-soft px-1.5 text-[11px] font-semibold text-accent-ink">Admin</span>}
                            </span>
                            <a href={`mailto:${u.email}`} className="block max-w-[16rem] truncate text-xs text-ink-2 underline-offset-2 hover:underline">
                              {u.email}
                            </a>
                          </span>
                        </span>
                      </td>
                      <td className={`${td} whitespace-nowrap`}>
                        <span className="text-ink">{PLAN_LABEL[u.plan]}</span>
                        {(u.subscribed || u.team) && (
                          <span className="block text-xs text-ink-3">
                            {[u.subscribed && "Stripe", u.team && `Team ${u.team}`].filter(Boolean).join(" · ")}
                          </span>
                        )}
                      </td>
                      <td className={`${td} tabular text-right text-ink`}>{u.sign_ins}</td>
                      <td className={`${td} tabular text-right text-ink`}>{u.visits}</td>
                      <td className={`${td} tabular text-right text-ink`} title={usage(u)}>
                        {u.reports}
                      </td>
                      <td className={`${td} whitespace-nowrap`}>
                        {u.ips[0] ? (
                          <>
                            <span className="tabular font-mono text-xs text-ink">{u.ips[0].ip}</span>
                            {u.ips.length > 1 && <span className="text-xs text-ink-3"> · {u.ips.length} IPs</span>}
                          </>
                        ) : (
                          <span className="text-ink-3">–</span>
                        )}
                        <span className="block text-xs text-ink-3" title={u.user_agent || undefined}>
                          {u.user_agent ? describeAgent(u.user_agent) : "Browser unknown"}
                        </span>
                      </td>
                      <td className={`${td} whitespace-nowrap text-ink-2`} title={u.last_seen ? formatDateTime(u.last_seen) : undefined}>
                        {u.last_seen ? formatAge(u.last_seen, now) : "–"}
                      </td>
                    </tr>
                    {expanded && (
                      <tr id={detailsId} className="bg-surface-2/50">
                        <td />
                        <td colSpan={7} className="px-4 pb-5 pt-1">
                          <UserDetails user={u} now={now} />
                          {manage?.(u.key)}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {users && current && users.length < total && (
        <button
          type="button"
          onClick={() => void loadMore()}
          disabled={more}
          className="mt-4 rounded-full border border-line px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-60"
        >
          {more ? "Loading…" : `Load more (${total - users.length} left)`}
        </button>
      )}
    </section>
  );
}

function UserDetails({ user: u, now }: { user: UserRow; now: Date }) {
  const facts: [string, string][] = [
    ["Account", u.key],
    ["Signs in with", u.kind === "google" ? "Google" : "Email and password"],
    ["Plan", `${PLAN_LABEL[u.plan]}${u.plan_source ? ` (set by ${u.plan_source === "stripe" ? "Stripe" : u.plan_source})` : ""}`],
    ["Team", u.team ? (u.team === "owner" ? "Owns a team" : "Member of a team") : "None"],
    ["Credits used", usage(u)],
    ["Reports generated", String(u.reports)],
    ["Report views", String(u.views)],
    ["Joined", u.first_seen ? formatDateTime(u.first_seen) : "Unknown"],
    ["Watches", String(u.watches)],
    ["Tracked companies", String(u.tracked)],
    ["API keys", String(u.api_keys)],
  ];
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,18rem)_minmax(0,1fr)]">
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 text-xs">
        {facts.map(([k, v]) => (
          <Fragment key={k}>
            <dt className="text-ink-3">{k}</dt>
            <dd className="text-ink [overflow-wrap:anywhere]">{v}</dd>
          </Fragment>
        ))}
        <dt className="text-ink-3">Browser</dt>
        <dd className="text-ink-2 [overflow-wrap:anywhere]">{u.user_agent || "Unknown"}</dd>
      </dl>
      <div className="min-w-0">
        <p className="text-xs font-medium text-ink-2">
          {u.ips.length === 0 ? "No IP addresses recorded yet." : `${u.ips.length} IP ${u.ips.length === 1 ? "address" : "addresses"}, most recent first`}
        </p>
        {u.ips.length > 0 && (
          <table className="mt-1.5 w-full text-left text-xs">
            <thead className="text-ink-3">
              <tr>
                <th className="py-1 pr-4 font-medium">IP</th>
                <th className="py-1 pr-4 text-right font-medium">Events</th>
                <th className="py-1 pr-4 font-medium">First seen</th>
                <th className="py-1 font-medium">Last seen</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {u.ips.map((s) => (
                <tr key={s.ip}>
                  <td className="py-1 pr-4 font-mono text-ink">{s.ip}</td>
                  <td className="tabular py-1 pr-4 text-right text-ink">{s.events}</td>
                  <td className="py-1 pr-4 text-ink-2">{s.first_seen ? formatDateTime(s.first_seen) : "Before the log's oldest entry"}</td>
                  <td className="py-1 text-ink-2" title={formatDateTime(s.last_seen)}>
                    {formatAge(s.last_seen, now)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

const th = "whitespace-nowrap px-4 py-2.5 font-medium";
const td = "px-4 py-3 align-middle";
