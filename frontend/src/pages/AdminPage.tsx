import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, Navigate, NavLink, useLocation, useNavigate, useParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { AccessCode, AccessEvent, Account, ApiKey, NewApiKey, PlanRequest } from "../api/types";
import { KeyTable, NewSecret } from "../components/ApiKeys";
import { ArrowRight, Check, Clock, Code, Copy, GoogleG, Grid, Key, Mail, Pencil, Pulse, Refresh, Shield, Trash, User } from "../components/icons";
import { useAccess } from "../hooks/useAccess";
import { ReportHistory } from "./admin/ReportHistory";
import { codeLink, copyText, describeAgent, EVENT_LABEL, formatDateTime } from "../lib/activity";
import { formatAge } from "../lib/format";

const WEEK_MS = 7 * 86_400_000;

/** The admin panel. Anyone else who lands here (a visitor's sign-in link or Google sign-in
 * returning to /admin, or a guessed URL) goes to the home page instead. */
export function AdminPage() {
  const { role } = useAccess();
  return role === "admin" ? <AdminPanel /> : <Navigate to="/" replace />;
}

// `now` is captured when the data loads, so relative times render purely.
type Data = {
  codes: AccessCode[];
  log: AccessEvent[];
  accounts: Account[];
  plans: PlanRequest[];
  keys: ApiKey[];
  now: Date;
};

type SectionId = "overview" | "codes" | "accounts" | "activity" | "history" | "keys" | "plans";

interface SectionInfo {
  id: SectionId;
  label: string;
  /** Under the title on the section's page, and on its overview card. */
  blurb: string;
  icon: (p: { width?: number; height?: number }) => ReactNode;
  count?: (data: Data) => number;
  /** The section explains itself on its page, so the blurb only shows on the overview. */
  ownIntro?: boolean;
}

const SECTIONS: SectionInfo[] = [
  {
    id: "overview",
    label: "Overview",
    blurb: "Who's using the app this week, and where to look next.",
    icon: Grid,
  },
  {
    id: "codes",
    label: "Access codes",
    blurb: "Give each recruiter or hiring manager their own code or sign-in link, then see when they visit and what they read.",
    icon: Key,
    count: (d) => d.codes.length,
  },
  {
    id: "accounts",
    ownIntro: true,
    label: "Accounts",
    blurb: "Everyone who signed in, and the reports each one generated.",
    icon: User,
    count: (d) => d.accounts.length,
  },
  {
    id: "activity",
    ownIntro: true,
    label: "Activity",
    blurb: "Sign-ins, visits, report views and generations, newest first.",
    icon: Pulse,
    count: (d) => d.log.length,
  },
  {
    id: "history",
    ownIntro: true,
    label: "Report history",
    blurb: "Every version of every company's report, in order: how scores, rivals and findings changed.",
    icon: Clock,
  },
  {
    id: "keys",
    ownIntro: true,
    label: "API keys",
    blurb: "Every key for the public API, its use, and keys you issue for others.",
    icon: Code,
    count: (d) => d.keys.length,
  },
  {
    id: "plans",
    ownIntro: true,
    label: "Plan requests",
    blurb: "Plans people chose on the pricing page.",
    icon: Mail,
    count: (d) => d.plans.length,
  },
];

const sectionPath = (id: SectionId) => (id === "overview" ? "/admin" : `/admin/${id}`);

function AdminPanel() {
  const { section = "overview" } = useParams();
  const navigate = useNavigate();
  const [data, setData] = useState<Data | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [created, setCreated] = useState<AccessCode | null>(null);
  const [filter, setFilter] = useState("all");
  const [refreshed, setRefreshed] = useState(0); // bumps the sections that load their own data
  const current = SECTIONS.find((s) => s.id === section);

  const load = useCallback(
    () =>
      Promise.all([api.listCodes(), api.getLog(), api.listAccounts(), api.listPlanRequests(), api.listAllKeys()]).then(
        ([codes, log, accounts, plans, keys]) => {
          setData({ codes, log, accounts, plans, keys, now: new Date() });
          // Keep the "Ready for …" box in step with edits and deletes.
          setCreated((prev) => (prev ? (codes.find((c) => c.id === prev.id) ?? null) : null));
          setLoadError(null);
        },
        (err: unknown) => setLoadError(err instanceof Error ? err.message : "Couldn't load the admin data."),
      ),
    [],
  );
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (current) document.title = `${current.label} · Admin · Compete`;
  }, [current]);

  if (!current) return <Navigate to="/admin" replace />;

  async function remove(code: AccessCode) {
    if (!window.confirm(`Delete the code for “${code.comment}”? Their link stops working and they're signed out.`)) return;
    try {
      await api.deleteCode(code.id);
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : "Couldn't delete the code.");
    }
    await load();
  }

  function showActivity(who: string) {
    setFilter(who);
    navigate("/admin/activity");
  }

  const count = data && current.count ? current.count(data) : null;
  return (
    <div className="mx-auto max-w-6xl px-4 pb-20 pt-8 sm:px-6 sm:pt-10 lg:grid lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-10">
      <AdminNav data={data} />

      <div className="min-w-0">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="eyebrow">Admin</p>
            <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
              {current.label}
              {count !== null && <span className="tabular ml-2 font-sans text-xl font-normal text-ink-2">{count}</span>}
            </h1>
            {!current.ownIntro && <p className="mt-2 max-w-2xl text-ink-2 text-pretty">{current.blurb}</p>}
          </div>
          <button
            type="button"
            onClick={() => {
              void load();
              setRefreshed((n) => n + 1);
            }}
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
        {!data && !loadError && <p className="mt-10 text-sm text-ink-2">Loading…</p>}

        <div className="mt-8">
          {section === "codes" && (
            <>
              <NewCodeForm
                created={created}
                onCreated={(code) => {
                  setCreated(code);
                  void load();
                }}
              />
              {data && <CodeList data={data} onChanged={() => void load()} onDelete={remove} onActivity={showActivity} />}
            </>
          )}
          {data && section === "overview" && <Overview data={data} />}
          {data && section === "accounts" && (
            <Accounts accounts={data.accounts} now={data.now} onChanged={() => void load()} />
          )}
          {data && section === "activity" && <ActivityLog data={data} filter={filter} setFilter={setFilter} />}
          {section === "history" && <ReportHistory refresh={refreshed} />}
          {data && section === "keys" && <ApiKeys data={data} onChanged={() => void load()} />}
          {data && section === "plans" && <PlanRequests requests={data.plans} now={data.now} />}
        </div>
      </div>
    </div>
  );
}

/** The sections: a sticky sidebar on wide screens, a scrolling row of tabs on narrow ones. */
function AdminNav({ data }: { data: Data | null }) {
  const tabs = useRef<HTMLUListElement>(null);
  const { pathname } = useLocation();
  const loaded = data !== null; // the counts widen the tabs, so measure again once they're in
  useEffect(() => {
    const active = tabs.current?.querySelector<HTMLElement>('[aria-current="page"]');
    const row = tabs.current?.parentElement;
    if (!active || !row) return;
    // Only the tab row scrolls, sideways, and only as far as needed to show the whole tab.
    const margin = 16;
    const start = active.offsetLeft - margin;
    const end = active.offsetLeft + active.offsetWidth + margin - row.clientWidth;
    const left = row.scrollLeft > start ? start : row.scrollLeft < end ? end : row.scrollLeft;
    if (left !== row.scrollLeft) row.scrollTo?.({ left: Math.max(0, left), behavior: "smooth" });
  }, [pathname, loaded]);
  const link = (wide: boolean) =>
    ({ isActive }: { isActive: boolean }) =>
      `flex items-center gap-2.5 rounded-lg text-sm transition ${
        wide ? "px-3 py-2" : "shrink-0 whitespace-nowrap px-3 py-1.5"
      } ${isActive ? "bg-surface-2 font-medium text-ink" : "text-ink-2 hover:bg-surface-2/60 hover:text-ink"}`;
  const items = (wide: boolean) =>
    SECTIONS.map((s) => {
      const Icon = s.icon;
      const n = data && s.count ? s.count(data) : null;
      return (
        <li key={s.id}>
          <NavLink to={sectionPath(s.id)} end className={link(wide)}>
            <Icon width={15} height={15} />
            <span className={wide ? "flex-1" : ""}>{s.label}</span>
            {n !== null && <span className="tabular text-xs text-ink-3">{n}</span>}
          </NavLink>
        </li>
      );
    });
  return (
    <>
      <nav aria-label="Admin sections" className="relative -mx-4 mb-6 overflow-x-auto px-4 lg:hidden">
        <ul ref={tabs} className="flex w-max min-w-full gap-1 border-b border-line pb-2">
          {items(false)}
        </ul>
      </nav>
      <nav aria-label="Admin sections" className="hidden lg:block">
        <ul className="sticky top-24 space-y-0.5">{items(true)}</ul>
      </nav>
    </>
  );
}

// ---------------------------------------------------------------- overview
/** The headline numbers, then a card for each section. */
function Overview({ data }: { data: Data }) {
  const week = (at: string) => data.now.getTime() - new Date(at).getTime() < WEEK_MS;
  const notes: Partial<Record<SectionId, string>> = {
    codes: `${data.codes.filter((c) => c.last_used_at && week(c.last_used_at)).length} used this week`,
    accounts: `${data.accounts.filter((a) => a.last_seen && week(a.last_seen)).length} seen this week`,
    activity: `${data.log.filter((e) => week(e.at)).length} events this week`,
    keys: `${data.keys.filter((k) => k.last_used_at && week(k.last_used_at)).length} used this week`,
    plans: `${data.plans.filter((p) => week(p.created_at)).length} new this week`,
  };
  return (
    <>
      <Stats data={data} />
      <ul className="mt-8 grid gap-4 sm:grid-cols-2">
        {SECTIONS.filter((s) => s.id !== "overview").map((s) => {
          const Icon = s.icon;
          return (
            <li key={s.id}>
              <Link
                to={sectionPath(s.id)}
                className="group flex h-full flex-col rounded-2xl border border-line bg-surface p-5 transition hover:border-line-strong"
              >
                <span className="flex items-center justify-between gap-3">
                  <span className="flex items-center gap-2 font-semibold text-ink">
                    <Icon width={16} height={16} /> {s.label}
                  </span>
                  <span className="tabular text-2xl font-semibold tracking-tight text-ink">{s.count?.(data)}</span>
                </span>
                <span className="mt-2 text-sm text-ink-2 text-pretty">{s.blurb}</span>
                <span className="mt-auto flex items-center justify-between pt-4 text-sm">
                  <span className="text-ink-3">{notes[s.id]}</span>
                  <span className="inline-flex items-center gap-1 text-accent-ink group-hover:underline">
                    Open <ArrowRight width={14} height={14} />
                  </span>
                </span>
              </Link>
            </li>
          );
        })}
      </ul>
    </>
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
    <dl className="grid grid-cols-1 gap-px overflow-hidden rounded-2xl border border-line bg-line sm:grid-cols-3">
      {tiles.map((t) => (
        <div key={t.label} className="bg-surface px-5 py-4">
          <dt className="text-sm text-ink-2">{t.label}</dt>
          <dd className="tabular mt-1 text-3xl font-semibold tracking-tight text-ink">{t.value}</dd>
        </div>
      ))}
    </dl>
  );
}

// ---------------------------------------------------------------- API keys
/** Every API key, whoever made it, and a form to issue one for any account. */
function ApiKeys({ data, onChanged }: { data: Data; onChanged: () => void }) {
  const choices: [string, string][] = [
    ...data.accounts
      .filter((a) => a.kind === "google" || a.kind === "email")
      .map((a): [string, string] => [a.key, `${a.email} (${a.kind === "google" ? "Google" : "email"})`]),
    ["guest", "Guest (shared by every guest)"],
    ["admin", "Admin (you: sees every report)"],
  ];
  const label = (account: string) => choices.find(([key]) => key === account)?.[1].replace(/ \(.*\)$/, "") ?? account;
  const [account, setAccount] = useState(choices[0]![0]);
  const [name, setName] = useState("");
  const [created, setCreated] = useState<NewApiKey | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function issue(event: FormEvent) {
    event.preventDefault();
    setError(null);
    try {
      setCreated(await api.issueKey(account, name.trim()));
      setName("");
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't issue the key.");
    }
  }

  async function revoke(key: ApiKey) {
    if (!window.confirm(`Revoke “${key.name}” (${label(key.account)})? Anything using it stops working.`)) return;
    try {
      await api.revokeAnyKey(key.id);
      if (created?.id === key.id) setCreated(null);
      onChanged();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't revoke the key.");
    }
  }

  const field = "rounded-xl border border-line-strong/70 bg-surface px-3 py-2 text-sm text-ink outline-none focus:border-accent";
  return (
    <section aria-labelledby="keys-title">
      <h2 id="keys-title" className="sr-only">
        API keys
      </h2>
      <p className="text-sm text-ink-2">
        Keys for the{" "}
        <Link to="/docs" className="underline underline-offset-2 hover:text-ink">
          public API
        </Link>
        . People signed in with Google or email make their own on the{" "}
        <Link to="/keys" className="underline underline-offset-2 hover:text-ink">
          API keys page
        </Link>
        ; issue one here for anyone else.
      </p>
      <form onSubmit={issue} className="mt-4 flex flex-col gap-2 sm:flex-row">
        <label className="sr-only" htmlFor="key-account">
          Account
        </label>
        <select id="key-account" value={account} onChange={(e) => setAccount(e.target.value)} className={field}>
          {choices.map(([key, text]) => (
            <option key={key} value={key}>
              {text}
            </option>
          ))}
        </select>
        <label className="sr-only" htmlFor="admin-key-name">
          Key name
        </label>
        <input
          id="admin-key-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={60}
          placeholder="What it's for"
          className={`${field} min-w-0 flex-1`}
        />
        <button
          type="submit"
          disabled={!name.trim()}
          className="rounded-xl bg-ink px-4 py-2 text-sm font-medium text-plane hover:opacity-90 disabled:opacity-50"
        >
          Issue key
        </button>
      </form>
      {error && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {error}
        </p>
      )}
      {created && <NewSecret apiKey={created} onDone={() => setCreated(null)} />}
      {data.keys.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">No API keys yet.</p>
      ) : (
        <KeyTable keys={data.keys} now={data.now} onRevoke={(k) => void revoke(k)} owner={(k) => label(k.account)} />
      )}
    </section>
  );
}

// ---------------------------------------------------------------- plan requests
const PLAN_NAME: Record<PlanRequest["plan"], string> = { starter: "Starter", pro: "Pro", team: "Team", enterprise: "Enterprise" };

/** Plans chosen on the pricing page (billing isn't connected, so each is a lead to follow up). */
function PlanRequests({ requests, now }: { requests: PlanRequest[]; now: Date }) {
  const emails = [...new Set(requests.map((r) => r.email))];
  return (
    <section aria-labelledby="plans-title">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="plans-title" className="sr-only">
            Plan requests
          </h2>
          <p className="text-sm text-ink-2">
            Plans chosen on the{" "}
            <Link to="/pricing" className="underline underline-offset-2 hover:text-ink">
              pricing page
            </Link>
            . Nothing is charged: each one is someone to email.
          </p>
        </div>
        {emails.length > 0 && (
          <CopyButton text={emails.join(", ")} label={`Copy ${emails.length} email${emails.length === 1 ? "" : "s"}`} />
        )}
      </div>
      {requests.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">No plan requests yet.</p>
      ) : (
        <div className="mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
          <table className="w-full min-w-[48rem] text-left text-sm">
            <thead className="border-b border-line text-xs text-ink-2">
              <tr>
                <th className={th}>When</th>
                <th className={th}>Plan</th>
                <th className={th}>Who</th>
                <th className={th}>Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {requests.map((r) => (
                <tr key={r.id}>
                  <td className={`${td} whitespace-nowrap text-ink-2`} title={formatDateTime(r.created_at)}>
                    {formatAge(r.created_at, now)}
                  </td>
                  <td className={`${td} whitespace-nowrap`}>
                    <span className="font-medium text-ink">{PLAN_NAME[r.plan]}</span>
                    {(r.plan === "pro" || r.plan === "team") && <span className="text-ink-2"> · {r.billing}</span>}
                  </td>
                  <td className={td}>
                    <a href={`mailto:${r.email}`} className="font-medium text-ink hover:underline">
                      {r.email}
                    </a>
                    {(r.name || r.company) && <div className="text-ink-2">{[r.name, r.company].filter(Boolean).join(" · ")}</div>}
                    <div className="text-xs text-ink-3">
                      {r.account ? `Signed in (${r.account === "guest" ? "guest" : r.account.startsWith("email:") ? "email" : "Google"})` : "Not signed in"} · {r.ip}
                    </div>
                  </td>
                  <td className={`${td} max-w-sm text-ink-2`}>{r.note ?? <span className="text-ink-3">–</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

// ---------------------------------------------------------------- accounts
const PLAN_NAMES: Record<string, string> = {
  starter: "Starter",
  pro: "Pro",
  team: "Team",
  enterprise: "Enterprise",
  guest: "Guest (shared)",
  admin: "Admin",
};

/** An account's plan. Google and email accounts can be given one by hand (a Team deal, say);
 * a plan paid by card is Stripe's to change. */
function PlanPicker({ account, onChanged }: { account: Account; onChanged: () => void }) {
  const [error, setError] = useState<string | null>(null);
  const plan = account.plan ?? "starter";
  if (account.kind !== "google" && account.kind !== "email") {
    return <span className="text-ink-2">{PLAN_NAMES[plan] ?? plan}</span>;
  }
  if (account.plan_source === "stripe" && plan !== "starter") {
    return (
      <span className="text-ink" title="Paid by card: change it in Stripe">
        {PLAN_NAMES[plan]} <span className="text-xs text-ink-3">· Stripe</span>
      </span>
    );
  }
  return (
    <>
      <label className="sr-only" htmlFor={`plan-${account.key}`}>
        Plan for {account.email}
      </label>
      <select
        id={`plan-${account.key}`}
        value={plan}
        onChange={async (e) => {
          setError(null);
          try {
            await api.setAccountPlan(account.key, e.target.value as "starter" | "pro" | "team" | "enterprise");
            onChanged();
          } catch (err) {
            setError(err instanceof Error ? err.message : "Couldn't change the plan.");
          }
        }}
        className="rounded-lg border border-line-strong/70 bg-surface px-2 py-1 text-sm text-ink outline-none focus:border-accent"
      >
        {["starter", "pro", "team", "enterprise"].map((p) => (
          <option key={p} value={p}>
            {PLAN_NAMES[p]}
          </option>
        ))}
      </select>
      {error && (
        <span role="alert" className="block text-xs text-critical-ink">
          {error}
        </span>
      )}
    </>
  );
}
/** Everyone who said who they are: each Google or email account, Guest (everyone who chose it, as one
 * account) and you, with what they did and the reports they generated. */
function Accounts({ accounts, now, onChanged }: { accounts: Account[]; now: Date; onChanged: () => void }) {
  const emails = [...new Set(accounts.filter((a) => a.kind === "google" || a.kind === "email").map((a) => a.email))];
  return (
    <section aria-labelledby="accounts-title">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="accounts-title" className="sr-only">
            Accounts
          </h2>
          <p className="text-sm text-ink-2">
            Who signed in with Google or email, and everyone who continued as a guest (counted as one account), with the
            reports each one generated.
          </p>
        </div>
        {emails.length > 0 && <CopyButton text={emails.join(", ")} label={`Copy ${emails.length} email${emails.length === 1 ? "" : "s"}`} />}
      </div>

      {accounts.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">No one has signed in yet.</p>
      ) : (
        <div className="relative mt-4 overflow-x-auto rounded-2xl border border-line bg-surface">
          <table className="w-full min-w-[54rem] text-left text-sm">
            <thead className="border-b border-line text-xs text-ink-2">
              <tr>
                <th className={th}>Account</th>
                <th className={th}>Plan</th>
                <th className={`${th} text-right`}>Sign-ins</th>
                <th className={`${th} text-right`}>Visits</th>
                <th className={`${th} text-right`}>Report views</th>
                <th className={th}>Reports generated</th>
                <th className={th}>Last seen</th>
                <th className={th}>First seen</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {accounts.map((a) => (
                <tr key={a.key}>
                  <td className={td}>
                    <span className="flex items-center gap-2.5">
                      <span aria-hidden className="grid size-7 shrink-0 place-items-center rounded-full bg-surface-2 text-ink-2">
                        {a.kind === "google" ? (
                          <GoogleG width={14} height={14} />
                        ) : a.kind === "email" ? (
                          <Mail />
                        ) : a.kind === "admin" ? (
                          <Shield />
                        ) : (
                          <User />
                        )}
                      </span>
                      <span className="min-w-0">
                        <span className="block font-medium text-ink">{a.name}</span>
                        {a.email ? (
                          <a href={`mailto:${a.email}`} className="block truncate text-xs text-ink-2 underline-offset-2 hover:underline">
                            {a.email}
                          </a>
                        ) : (
                          <span className="block text-xs text-ink-3">{a.kind === "guest" ? "No email: didn't sign in" : "You"}</span>
                        )}
                      </span>
                    </span>
                  </td>
                  <td className={td}>
                    <PlanPicker account={a} onChanged={onChanged} />
                  </td>
                  <td className={`${td} tabular text-right text-ink`}>{a.kind === "admin" ? "–" : a.sign_ins}</td>
                  <td className={`${td} tabular text-right text-ink`}>{a.kind === "admin" ? "–" : a.visits}</td>
                  <td className={`${td} tabular text-right text-ink`}>{a.kind === "admin" ? "–" : a.views}</td>
                  <td className={td}>
                    {a.reports.length === 0 ? (
                      <span className="text-ink-3">None</span>
                    ) : (
                      <ul className="flex max-w-[22rem] flex-wrap gap-1.5" aria-label={`Reports generated by ${a.name}`}>
                        {a.reports.map((r) => (
                          <li key={r.slug} title={`Generated ${formatDateTime(r.generated_at)}`}>
                            {r.company ? (
                              <Link
                                to={`/r/${r.slug}`}
                                className="inline-flex rounded-md border border-line bg-plane px-2 py-0.5 text-xs font-medium text-accent-ink transition hover:border-line-strong"
                              >
                                {r.company}
                              </Link>
                            ) : (
                              <span className="inline-flex rounded-md border border-dashed border-line px-2 py-0.5 text-xs text-ink-3">
                                {r.slug} <span className="sr-only">(expired)</span>
                              </span>
                            )}
                          </li>
                        ))}
                      </ul>
                    )}
                  </td>
                  <td className={`${td} whitespace-nowrap text-ink-2`} title={a.last_seen ? formatDateTime(a.last_seen) : undefined}>
                    {a.last_seen ? formatAge(a.last_seen, now) : "–"}
                  </td>
                  <td className={`${td} whitespace-nowrap text-ink-2`}>{a.first_seen ? formatDateTime(a.first_seen) : "–"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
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
    <section aria-labelledby="new-code-title" className="rounded-2xl border border-line bg-surface p-5 sm:p-6">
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
            Ready for <span className="font-medium text-ink">{created.comment}</span>. Paste this link into your message;
            it signs them in with one click.
          </p>
          <LinkBox code={created} className="mt-3" />
        </div>
      )}
    </section>
  );
}

function CopyButton({ text, label, primary = false }: { text: string; label: string; primary?: boolean }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  async function copy() {
    setState((await copyText(text)) ? "copied" : "failed");
    setTimeout(() => setState("idle"), 2000);
  }
  return (
    <button
      type="button"
      onClick={() => void copy()}
      className={`inline-flex shrink-0 items-center justify-center gap-1.5 rounded-lg px-3 py-2 text-sm font-medium transition ${
        primary ? "bg-ink text-plane hover:opacity-90" : "border border-line bg-surface text-ink-2 hover:bg-surface-2 hover:text-ink"
      }`}
    >
      {state === "copied" ? <Check width={14} height={14} /> : <Copy width={14} height={14} />}
      <span aria-live="polite">{state === "copied" ? "Copied" : state === "failed" ? "Select and copy" : label}</span>
    </button>
  );
}

/** The sign-in link, selectable by hand too, with copy buttons. */
function LinkBox({ code, className = "" }: { code: AccessCode; className?: string }) {
  const link = codeLink(code.code);
  return (
    <div className={`flex flex-col gap-2 rounded-xl border border-line bg-plane p-2 sm:flex-row sm:items-center ${className}`}>
      <input
        readOnly
        value={link}
        onFocus={(e) => e.currentTarget.select()}
        aria-label={`Sign-in link for ${code.comment}`}
        className="min-w-0 flex-1 bg-transparent px-2 py-1.5 font-mono text-sm text-ink outline-none"
      />
      <div className="flex gap-2">
        <CopyButton text={link} label="Copy link" primary />
        <CopyButton text={code.code} label="Copy code" />
      </div>
    </div>
  );
}

// ---------------------------------------------------------------- codes
const th = "px-4 py-2.5 font-medium";
const td = "px-4 py-3 align-middle";

function CodeList({
  data,
  onChanged,
  onDelete,
  onActivity,
}: {
  data: Data;
  onChanged: () => void;
  onDelete: (code: AccessCode) => void;
  onActivity: (who: string) => void;
}) {
  return (
    <section aria-labelledby="codes-title" className="mt-10">
      <h2 id="codes-title" className="text-lg font-semibold text-ink">
        Codes <span className="tabular ml-1 font-normal text-ink-2">{data.codes.length}</span>
      </h2>
      {data.codes.length === 0 ? (
        <p className="mt-3 text-sm text-ink-2">No codes yet. Create one above for each person you send the site to.</p>
      ) : (
        <ul className="mt-4 space-y-4">
          {data.codes.map((c) => (
            <CodeCard key={c.id} code={c} now={data.now} onChanged={onChanged} onDelete={onDelete} onActivity={onActivity} />
          ))}
        </ul>
      )}
    </section>
  );
}

function CodeCard({
  code,
  now,
  onChanged,
  onDelete,
  onActivity,
}: {
  code: AccessCode;
  now: Date;
  onChanged: () => void;
  onDelete: (code: AccessCode) => void;
  onActivity: (who: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <li aria-label={code.comment} className="rounded-2xl border border-line bg-surface p-4 sm:p-5">
      {editing ? (
        <EditCode
          code={code}
          onDone={(changed) => {
            setEditing(false);
            if (changed) onChanged();
          }}
        />
      ) : (
        <>
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <h3 className="font-semibold text-ink break-words">{code.comment}</h3>
              <p className="mt-0.5 text-sm text-ink-2">
                <span title={formatDateTime(code.created_at)}>Created {formatAge(code.created_at, now)}</span>
                {" · "}
                {code.last_used_at ? (
                  <span title={formatDateTime(code.last_used_at)}>last used {formatAge(code.last_used_at, now)}</span>
                ) : (
                  <span className="text-ink-3">not used yet</span>
                )}
              </p>
            </div>
            <div className="flex shrink-0 gap-1">
              <button
                type="button"
                onClick={() => setEditing(true)}
                aria-label={`Edit code for ${code.comment}`}
                className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink"
              >
                <Pencil width={14} height={14} />
                <span className="sr-only sm:not-sr-only">Edit</span>
              </button>
              <button
                type="button"
                onClick={() => onDelete(code)}
                aria-label={`Delete code for ${code.comment}`}
                className="inline-flex items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-critical-ink"
              >
                <Trash width={14} height={14} />
                <span className="sr-only sm:not-sr-only">Delete</span>
              </button>
            </div>
          </div>

          <LinkBox code={code} className="mt-4" />

          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-[auto_1fr] sm:gap-8">
            <dl className="flex gap-6">
              <Count label="Sign-ins" value={code.logins} />
              <Count label="Visits" value={code.visits} />
              <Count label="IP addresses" value={code.ips.length} />
            </dl>
            <IpList ips={code.ips} now={now} />
          </div>

          <People code={code} now={now} />

          <button
            type="button"
            onClick={() => onActivity(`code:${code.id}`)}
            className="mt-4 text-sm font-medium text-accent-ink underline-offset-2 hover:underline"
          >
            See their activity
          </button>
        </>
      )}
    </li>
  );
}

function Count({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <dt className="text-xs text-ink-2">{label}</dt>
      <dd className="tabular text-xl font-semibold text-ink">{value}</dd>
    </div>
  );
}

function IpList({ ips, now }: { ips: AccessCode["ips"]; now: Date }) {
  const [all, setAll] = useState(false);
  if (ips.length === 0) return <p className="self-center text-sm text-ink-3">No sign-ins yet, so no IP addresses.</p>;
  const shown = all ? ips : ips.slice(0, 4);
  return (
    <div className="min-w-0">
      <p className="text-xs text-ink-2">Used from</p>
      <ul className="mt-1 flex flex-wrap gap-2">
        {shown.map((u) => (
          <li
            key={u.ip}
            title={`Last used ${formatDateTime(u.last_seen)}`}
            className="inline-flex items-baseline gap-1.5 rounded-lg border border-line bg-plane px-2 py-1 text-sm"
          >
            <span className="font-mono text-ink">{u.ip}</span>
            <span className="tabular text-xs text-ink-2">
              {u.count}× · {formatAge(u.last_seen, now)}
            </span>
          </li>
        ))}
        {ips.length > shown.length && (
          <li>
            <button type="button" onClick={() => setAll(true)} className="px-1 py-1 text-sm text-ink-2 hover:text-ink">
              +{ips.length - shown.length} more
            </button>
          </li>
        )}
      </ul>
    </div>
  );
}

/** The Google and email accounts that signed in with this code, and how often someone stayed a guest. */
function People({ code, now }: { code: AccessCode; now: Date }) {
  const people = code.people ?? [];
  const guests = code.guests ?? 0;
  if (people.length === 0 && guests === 0) return null;
  return (
    <div className="mt-4">
      <p className="text-xs text-ink-2">Who signed in</p>
      <ul className="mt-1 flex flex-wrap gap-2">
        {people.map((p) => (
          <li
            key={p.email}
            title={`Last seen ${formatDateTime(p.last_seen)}`}
            className="inline-flex min-w-0 max-w-full items-center gap-2 rounded-lg border border-line bg-plane px-2 py-1 text-sm"
          >
            {p.via === "email" ? <Mail width={13} height={13} /> : <GoogleG width={13} height={13} />}
            <span className="truncate">
              {p.via !== "email" && <span className="font-medium text-ink">{p.name}</span>}{" "}
              <a href={`mailto:${p.email}`} className="text-ink-2 underline-offset-2 hover:underline">
                {p.email}
              </a>
            </span>
            <span className="shrink-0 text-xs text-ink-2">{formatAge(p.last_seen, now)}</span>
          </li>
        ))}
        {guests > 0 && (
          <li className="inline-flex items-center rounded-lg border border-line bg-plane px-2 py-1 text-sm text-ink-2">
            Guest <span className="tabular ml-1.5 text-xs">{guests}×</span>
          </li>
        )}
      </ul>
    </div>
  );
}

function EditCode({ code, onDone }: { code: AccessCode; onDone: (changed: boolean) => void }) {
  const [comment, setComment] = useState(code.comment);
  const [value, setValue] = useState(code.code);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const codeChanged = value.trim().toLowerCase() !== code.code;

  async function save(event: FormEvent) {
    event.preventDefault();
    if (!comment.trim() || !value.trim() || saving) return;
    setSaving(true);
    setError(null);
    try {
      await api.updateCode(code.id, { comment: comment.trim(), ...(codeChanged ? { code: value.trim() } : {}) });
      onDone(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't save.");
      setSaving(false);
    }
  }

  return (
    <form onSubmit={save} aria-label={`Edit code for ${code.comment}`}>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_15rem]">
        <label className="block">
          <span className="text-sm font-medium text-ink">Who is it for?</span>
          <input value={comment} onChange={(e) => setComment(e.target.value)} maxLength={200} autoFocus className={`${inputClass} mt-1.5`} />
        </label>
        <label className="block">
          <span className="text-sm font-medium text-ink">Code</span>
          <input
            value={value}
            onChange={(e) => setValue(e.target.value)}
            maxLength={64}
            autoCapitalize="none"
            autoCorrect="off"
            spellCheck={false}
            className={`${inputClass} mt-1.5 font-mono`}
          />
        </label>
      </div>
      {codeChanged && (
        <p className="mt-2 text-sm text-ink-2">
          The old code and link stop working; send them the new link. If they're already signed in, they stay signed in.
        </p>
      )}
      <p role="alert" className="mt-2 min-h-5 text-sm text-critical-ink">
        {error}
      </p>
      <div className="flex gap-2">
        <button
          type="submit"
          disabled={!comment.trim() || !value.trim() || saving}
          className="rounded-xl bg-ink px-4 py-2 text-sm font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {saving ? "Saving…" : "Save"}
        </button>
        <button
          type="button"
          onClick={() => onDone(false)}
          className="rounded-xl border border-line px-4 py-2 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink"
        >
          Cancel
        </button>
      </div>
    </form>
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
    <section aria-labelledby="activity-title">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="activity-title" className="sr-only">
            Activity
          </h2>
          <p className="text-sm text-ink-2">
            Sign-ins (with the Google or email account, or "Guest", under the code once they chose), visits (at most one per
            half hour), report views and generations. Your own use as admin isn't logged.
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
          <span className="tabular whitespace-nowrap text-ink-3" aria-live="polite">
            {rows.length} {rows.length === 1 ? "entry" : "entries"}
          </span>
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
                  <td className={td}>
                    <span className={e.who ? "font-medium text-ink" : "text-ink-3"}>{e.label}</span>
                    {e.person && (
                      <span className="block text-xs text-ink-2" title={e.email || undefined}>
                        {e.email ? `${e.person} · ${e.email}` : e.person}
                      </span>
                    )}
                  </td>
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
