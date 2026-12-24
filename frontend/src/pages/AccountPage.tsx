import { useEffect, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { AccountInfo, PlanName, Watch } from "../api/types";
import { ArrowRight, Check, Clock, Code, Trash } from "../components/icons";
import { CompanyCard } from "../components/report/ForYou";
import { TeamCard } from "../components/TeamCard";
import { useAccess } from "../hooks/useAccess";
import { useAccount } from "../hooks/useAccount";
import { formatDate } from "../lib/format";
import { upgradeTo } from "../lib/plans";
import { usePageMeta } from "../hooks/usePageMeta";
import { AccountMenu } from "./admin/AccountMenu";
import { ADMIN } from "./admin/sections";

const PLAN_LABEL: Record<PlanName, string> = {
  starter: "Starter",
  pro: "Pro",
  executive: "Executive",
  team: "Team",
  enterprise: "Enterprise",
};

const card = "rounded-2xl border border-line bg-surface p-5 sm:p-6";
const button =
  "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3.5 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-50";
const primary =
  "inline-flex items-center gap-1.5 rounded-full bg-linear-to-br from-cta to-cta-deep glow px-4 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition enabled:hover:brightness-110 disabled:opacity-60";

/** Your account: plan and this month's reports, billing, watched companies, and deleting it. */
export function AccountPage() {
  const { identity, role } = useAccess();
  const { account, reload } = useAccount();
  const [params, setParams] = useSearchParams();
  const justSubscribed = params.get("checkout") === "success";

  usePageMeta({ title: "Your Account", noindex: true });
  const requested = params.get("plan");
  const expected = requested === "team" || requested === "executive" ? requested : "pro";
  const confirmed = account?.plan.plan === expected;
  const [timedOut, setTimedOut] = useState(false);
  useEffect(() => {
    if (!justSubscribed || confirmed) return;
    let attempts = 0;
    const timer = window.setInterval(() => {
      if (++attempts > 12) {
        window.clearInterval(timer);
        setTimedOut(true);
      } else reload();
    }, 2500);
    return () => window.clearInterval(timer);
  }, [justSubscribed, confirmed, reload]);

  const page = (
    <div className={role === "admin" ? "min-w-0 max-w-3xl" : "mx-auto max-w-3xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14"}>
      <p className="eyebrow">Your account</p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">
        {identity ? identity.name : "Your Account"}
      </h1>
      {identity && (
        <p className="mt-1 text-ink-2">
          {identity.email} · signed in with {identity.kind === "google" ? "Google" : "email and password"}
        </p>
      )}

      {justSubscribed && (
        <p role="status" className="mt-6 flex items-start gap-2 rounded-xl border border-accent/50 bg-accent-soft/50 px-4 py-3 text-sm text-ink">
          <Check className="mt-0.5 shrink-0 text-accent" />
          <span>
            Thanks for subscribing. {confirmed ? PLAN_LABEL[expected] + " is on." : timedOut ? "Payment confirmation is still pending. Reload to check your plan." : PLAN_LABEL[expected] + " switches on as soon as Stripe confirms the payment."}{" "}
            <button type="button" onClick={() => setParams({})} className="underline underline-offset-2">
              Dismiss
            </button>
          </span>
        </p>
      )}

      {account === null ? (
        <div aria-busy className="mt-8 h-56 animate-pulse rounded-2xl bg-surface-2" />
      ) : (
        <div className="mt-8 space-y-6">
          <PlanCard account={account} admin={role === "admin"} />
          {(account.kind === "google" || account.kind === "email") && <CompanyCard className={card} />}
          {(account.kind === "google" || account.kind === "email") && <TeamCard onChanged={reload} />}
          <Watches account={account} />
          {(account.watches > 0 || account.plan?.plan !== "starter") && <SlackAlerts />}
          {account.api && (
            <section aria-labelledby="api-title" className={`${card} flex flex-wrap items-center justify-between gap-3`}>
              <div>
                <h2 id="api-title" className="flex items-center gap-2 font-semibold text-ink">
                  <Code /> API Access
                </h2>
                <p className="mt-1 text-sm text-ink-2">Fetch and start reports from your own code.</p>
              </div>
              <Link to="/keys" className={button}>
                Manage API keys <ArrowRight />
              </Link>
            </section>
          )}
          <section aria-labelledby="history-title" className={`${card} flex flex-wrap items-center justify-between gap-3`}>
            <div>
              <h2 id="history-title" className="flex items-center gap-2 font-semibold text-ink">
                <Clock /> Report History
              </h2>
              <p className="mt-1 text-sm text-ink-2">Every version of the reports you've run or opened.</p>
            </div>
            <Link to={role === "admin" ? `${ADMIN}/reports/by-company` : "/history"} className={button}>
              Open <ArrowRight />
            </Link>
          </section>
          {(account.kind === "google" || account.kind === "email") && <DeleteAccount account={account} />}
        </div>
      )}
    </div>
  );
  // The admin's account page has the admin panel as a submenu beside it (app's /account/admin).
  if (role !== "admin") return page;
  return (
    <div className="mx-auto max-w-6xl px-4 pb-20 pt-8 sm:px-6 sm:pt-10 lg:grid lg:grid-cols-[13rem_minmax(0,1fr)] lg:gap-10">
      <AccountMenu data={null} />
      {page}
    </div>
  );
}

function PlanCard({ account, admin }: { account: AccountInfo; admin: boolean }) {
  const { plan, usage } = account;
  // a paid plan's way up: quietly here, not in the header (Starter has Upgrade to Pro, below)
  const upgrade = plan.plan === "starter" ? null : upgradeTo(account, admin);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Reports reset on the 1st (UTC): shown as that date, not converted to local time.
  const resets = (() => {
    const [y, m] = usage.month.split("-").map(Number);
    return new Intl.DateTimeFormat(undefined, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }).format(
      new Date(Date.UTC(y!, m!, 1)),
    );
  })();
  const paidByCard = (plan.source === "stripe" || plan.subscribed === true) && plan.has_customer;

  async function manageBilling() {
    setBusy(true);
    setError(null);
    try {
      window.location.assign((await api.openBillingPortal()).url);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't open billing. Try again.");
      setBusy(false);
    }
  }

  const percent = usage.limit ? Math.min(100, Math.round((usage.used / usage.limit) * 100)) : 0;
  const lifetime = usage.period === "total"; // Starter: free credits for the life of the account, no reset
  const reportCost = usage.report_cost ?? 100;
  const articleCost = usage.article_cost ?? 10;
  const n = (v: number) => v.toLocaleString("en-US");
  const reportsLeft = (credits: number, cost: number) => {
    const count = Math.floor(Math.max(0, credits) / cost);
    return `${n(count)} ${count === 1 ? "report" : "reports"}`;
  };
  return (
    <section aria-labelledby="plan-title" className={card}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="text-sm text-ink-2">Plan</p>
          <h2 id="plan-title" className="mt-0.5 text-2xl font-semibold tracking-tight text-ink">
            {PLAN_LABEL[plan.plan]}
          </h2>
          {plan.status === "past_due" && (
            <p className="mt-1 text-sm text-critical-ink">
              The last payment didn't go through. Update your card to keep Pro.
            </p>
          )}
          {plan.period_end && plan.status !== "past_due" && plan.plan !== "starter" && (
            <p className="mt-1 text-sm text-ink-2">Renews on {formatDate(new Date(plan.period_end * 1000).toISOString())}</p>
          )}
          {plan.plan === "starter" && plan.status === "canceled" && (
            <p className="mt-1 text-sm text-ink-2">Your Pro subscription has ended.</p>
          )}
          {upgrade && (
            <Link
              to={upgrade.to}
              title={upgrade.title}
              className="mt-1 inline-flex items-center gap-1 text-sm text-ink-2 hover:text-ink hover:underline"
            >
              {upgrade.label} <ArrowRight />
            </Link>
          )}
        </div>
        <div className="flex flex-wrap gap-2">
          {paidByCard && (
            <button type="button" onClick={() => void manageBilling()} disabled={busy} className={button}>
              {busy ? "Opening…" : "Manage billing"}
            </button>
          )}
          {plan.plan === "starter" && (
            <Link to="/pricing?plan=pro" className={primary}>
              Upgrade to Pro <ArrowRight />
            </Link>
          )}
        </div>
      </div>

      <div className="mt-6">
        <div className="flex items-baseline justify-between gap-3 text-sm">
          <span className="font-medium text-ink">{lifetime ? "Free credits used" : "Credits used this month"}</span>
          <span className="tabular text-ink-2">
            {usage.limit === null
              ? `${n(usage.used)} · no limit`
              : `${n(usage.used)} of ${n(usage.limit)} · about ${reportsLeft(usage.limit - usage.used, reportCost)} left`}
          </span>
        </div>
        {usage.limit !== null && (
          <div
            role="progressbar"
            aria-label={lifetime ? "Free credits used" : "Credits used this month"}
            aria-valuemin={0}
            aria-valuemax={usage.limit}
            aria-valuenow={usage.used}
            className="mt-2 h-2 overflow-hidden rounded-full bg-surface-2"
          >
            <div className={`h-full rounded-full ${percent >= 100 ? "bg-critical" : "bg-accent"}`} style={{ width: `${percent}%` }} />
          </div>
        )}
        <p className="mt-2 text-xs text-ink-3">
          A report costs {n(reportCost)} credits (new, or one someone else made); reading an AI-written article the first time
          costs {articleCost}. {usage.limit === null ? "" : lifetime ? "Starter includes 200 in total; Pro gives 3,000 a month. " : `Resets on ${resets}. `}Your own
          and your team's reports, the samples, and a run that fails cost nothing.
        </p>
      </div>

      {plan.source === "team" && (
        <p className="mt-5 text-sm text-ink-2">Your plan comes from your team. Its credits and reports are shared by everyone on it.</p>
      )}
      {plan.source === "admin" && plan.plan !== "starter" && !plan.subscribed && (
        <p className="mt-5 text-sm text-ink-2">Your plan was set up with us directly. Email us to change it.</p>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </section>
  );
}

function Watches({ account }: { account: AccountInfo }) {
  const [watches, setWatches] = useState<Watch[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canWatch = account.watches > 0;

  useEffect(() => {
    if (!canWatch) return;
    let live = true;
    api.listWatches().then(
      (w) => live && setWatches(w),
      (err: unknown) => live && setError(err instanceof Error ? err.message : "Couldn't load your watches."),
    );
    return () => {
      live = false;
    };
  }, [canWatch]);

  async function setFrequency(w: Watch, frequency: "monthly" | "weekly") {
    try {
      const updated = await api.setWatchFrequency(w.slug, frequency);
      setWatches((list) => (list ?? []).map((x) => (x.slug === w.slug ? updated : x)));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't change how often it runs.");
    }
  }

  async function stop(w: Watch) {
    try {
      await api.unwatch(w.slug);
      setWatches((list) => (list ?? []).filter((x) => x.slug !== w.slug));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't stop watching.");
    }
  }

  return (
    <section aria-labelledby="watches-title" className={card}>
      <h2 id="watches-title" className="font-semibold text-ink">
        Watched Companies{" "}
        {canWatch && watches && (
          <span className="tabular font-normal text-ink-2">
            {watches.length} of {account.watches}
          </span>
        )}
      </h2>
      <p className="mt-1 text-sm text-ink-2 text-pretty">
        Each one is researched again every week or month (each run costs a report's 100 credits), and you hear
        what changed: by email with the new PDF, and in Slack if you connect it.
      </p>
      {!canWatch ? (
        <p className="mt-4 text-sm text-ink-2">
          Monthly watches are part of Pro.{" "}
          <Link to="/pricing?plan=pro" className="font-medium text-accent-ink hover:underline">
            See Pro
          </Link>
        </p>
      ) : watches === null ? (
        <p className="mt-4 text-sm text-ink-2">Loading…</p>
      ) : watches.length === 0 ? (
        <p className="mt-4 text-sm text-ink-2">Not re-running anything yet. Use “Re-run monthly” on any report.</p>
      ) : (
        <ul className="mt-4 divide-y divide-line rounded-xl border border-line">
          {watches.map((w) => (
            <li key={w.slug} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div className="min-w-0">
                <Link to={`/r/${w.slug}`} className="font-medium text-ink hover:underline">
                  {w.company}
                </Link>
                <p className="text-xs text-ink-3">
                  Next run {formatDate(w.next_at)}
                  {w.last_run_at ? ` · last ${formatDate(w.last_run_at)}` : ""}
                </p>
              </div>
              <span className="flex items-center gap-2">
                <label className="sr-only" htmlFor={`freq-${w.slug}`}>
                  How often to research {w.company}
                </label>
                <select
                  id={`freq-${w.slug}`}
                  value={w.frequency ?? "monthly"}
                  onChange={(e) => void setFrequency(w, e.target.value as "monthly" | "weekly")}
                  className="rounded-lg border border-line-strong/70 bg-surface px-2 py-1 text-sm text-ink outline-none focus:border-accent"
                >
                  <option value="monthly">Monthly</option>
                  <option value="weekly">Weekly</option>
                </select>
                <button type="button" onClick={() => void stop(w)} className={button} aria-label={`Stop watching ${w.company}`}>
                  Stop watching
                </button>
              </span>
            </li>
          ))}
        </ul>
      )}
      {error && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </section>
  );
}

/** A Slack channel for the account's reports (new and regenerated, saying who asked), what changed
 * in the companies it watches, and its signals: through an incoming webhook. */
function SlackAlerts() {
  const [state, setState] = useState<{ connected: boolean; hint: string | null } | null>(null);
  const [url, setUrl] = useState("");
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    api.getSlack().then(setState, () => setState(null));
  }, []);

  async function run(action: () => Promise<unknown>, done: string) {
    setNote(null);
    try {
      await action();
      setNote(done);
      setState(await api.getSlack());
      setUrl("");
    } catch (err) {
      setNote(err instanceof Error ? err.message : "That didn't work.");
    }
  }

  if (state === null || typeof state.connected !== "boolean") return null;
  return (
    <section aria-labelledby="slack-title" className={card}>
      <h2 id="slack-title" className="font-semibold text-ink">
        Slack Alerts
      </h2>
      <p className="mt-1 text-sm text-ink-2 text-pretty">
        Post your finished reports (new and regenerated, with who asked for them), what changed in the companies you
        watch, and your alerts to a Slack channel. In Slack, add an{" "}
        <a href="https://api.slack.com/messaging/webhooks" className="link" target="_blank" rel="noopener noreferrer">
          incoming webhook
        </a>{" "}
        for the channel and paste its address here.
      </p>
      {state.connected ? (
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <span className="text-sm text-ink">Connected ({state.hint})</span>
          <button type="button" className={button} onClick={() => void run(api.testSlack, "Sent a test message.")}>
            Send a test
          </button>
          <button type="button" className={button} onClick={() => void run(api.removeSlack, "Disconnected.")}>
            Disconnect
          </button>
        </div>
      ) : (
        <form
          className="mt-4 flex flex-wrap gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            void run(() => api.setSlack(url.trim()), "Connected.");
          }}
        >
          <label htmlFor="slack-url" className="sr-only">
            Slack webhook address
          </label>
          <input
            id="slack-url"
            value={url}
            onChange={(e) => setUrl(e.target.value)}
            placeholder="https://hooks.slack.com/services/…"
            className="min-w-0 flex-1 rounded-lg border border-line-strong/70 bg-surface px-3 py-1.5 text-sm text-ink outline-none focus:border-accent"
          />
          <button type="submit" className={button} disabled={!url.trim()}>
            Connect
          </button>
        </form>
      )}
      {note && (
        <p role="status" className="mt-3 text-sm text-ink-2">
          {note}
        </p>
      )}
    </section>
  );
}

const CONFIRM = "delete my account";

function DeleteAccount({ account }: { account: AccountInfo }) {
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function remove(event: FormEvent) {
    event.preventDefault();
    if (typed.trim().toLowerCase() !== CONFIRM) return;
    setBusy(true);
    setError(null);
    try {
      await api.deleteAccount(typed);
      window.location.assign("/"); // a fresh start: the account is gone
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't delete the account. Try again.");
      setBusy(false);
    }
  }

  return (
    <section aria-labelledby="delete-title" className="rounded-2xl border border-critical/40 bg-surface p-5 sm:p-6">
      <h2 id="delete-title" className="flex items-center gap-2 font-semibold text-ink">
        <Trash /> Delete Your Account
      </h2>
      <p className="mt-1 text-sm text-ink-2 text-pretty">
        This deletes your sign-in, your report list and history, your watches and API keys, and removes your name and
        email from our logs.{" "}
        {account.plan.subscribed || (account.plan.source === "stripe" && account.plan.plan !== "starter")
          ? "Your Pro subscription is cancelled straight away. "
          : ""}
        It can't be undone. Reports you made stay available to others who asked for them; they hold nothing about you.
      </p>
      <form onSubmit={remove} className="mt-4 flex flex-col gap-2 sm:flex-row">
        <label htmlFor="confirm-delete" className="sr-only">
          Type “{CONFIRM}” to confirm
        </label>
        <input
          id="confirm-delete"
          value={typed}
          onChange={(e) => setTyped(e.target.value)}
          placeholder={`Type “${CONFIRM}”`}
          autoComplete="off"
          className="min-w-0 flex-1 rounded-xl border border-line-strong/70 bg-surface px-3.5 py-2 text-sm text-ink outline-none placeholder:text-ink-3 focus:border-critical focus:ring-2 focus:ring-critical/20"
        />
        <button
          type="submit"
          disabled={busy || typed.trim().toLowerCase() !== CONFIRM}
          className="rounded-xl bg-critical px-4 py-2 text-sm font-semibold text-on-fill transition enabled:hover:brightness-110 disabled:opacity-50"
        >
          {busy ? "Deleting…" : "Delete my account"}
        </button>
      </form>
      {error && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </section>
  );
}
