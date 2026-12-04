import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../api/client";
import type { AlertSettings, Signal, TrackedCompany } from "../api/types";
import { CompanyIcon } from "../components/CompanyIcon";
import { Close } from "../components/icons";
import { SignalCard } from "../components/SignalCard";
import { useAccess } from "../hooks/useAccess";
import { useAccount } from "../hooks/useAccount";
import { usePageMeta } from "../hooks/usePageMeta";
import { formatDate } from "../lib/format";

/**
 * Signals: what changed at the companies you track (backend/app/signals/). Each tracked
 * company's public sources are checked every day; a change becomes a signal with its evidence.
 */
export function SignalsPage() {
  usePageMeta({ title: "Signals", noindex: true });
  const { identity } = useAccess();
  const { account } = useAccount(identity !== null, identity?.email ?? null);
  const [tracked, setTracked] = useState<TrackedCompany[] | null>(null);
  const [signals, setSignals] = useState<Signal[] | null>(null);
  const [more, setMore] = useState(false);
  const [company, setCompany] = useState("");
  const [minor, setMinor] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const allowed = account?.tracked ?? 0;

  const load = useCallback(() => {
    if (!allowed) return;
    api.listTracked().then(setTracked, (err: unknown) => setError(message(err)));
    api.getSignals({ company: company || undefined, min_score: minor ? 1 : 2 }).then(
      (feed) => {
        setSignals(feed.signals);
        setMore(feed.signals.length >= 50);
      },
      (err: unknown) => setError(message(err)),
    );
  }, [allowed, company, minor]);
  useEffect(load, [load]);

  async function older() {
    const last = signals?.at(-1);
    if (!last) return;
    const feed = await api.getSignals({ company: company || undefined, min_score: minor ? 1 : 2, before: last.id });
    setSignals([...(signals ?? []), ...feed.signals]);
    setMore(feed.signals.length >= 50);
  }

  async function untrack(t: TrackedCompany) {
    try {
      await api.untrack(t.key);
      if (company === t.key) setCompany("");
      load();
    } catch (err) {
      setError(message(err));
    }
  }

  return (
    <div className="mx-auto max-w-6xl px-4 pb-20 pt-10 sm:px-6 sm:pt-14">
      <p className="eyebrow">Tracked companies</p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">Signals</h1>
      <p className="mt-3 max-w-2xl text-ink-2 text-pretty">
        Every company you track is checked every day: its SEC filings, job board, App Store app, GitHub, news, and
        weekly its pricing page and research. When something changes, it shows here with the evidence.
      </p>

      {error && (
        <p role="alert" className="mt-6 text-sm text-critical-ink">
          {error}
        </p>
      )}

      {account && !allowed ? (
        <div className="card mt-8 max-w-2xl p-6">
          <h2 className="font-semibold text-ink">Tracking Companies Is a Pro Feature</h2>
          <p className="mt-2 text-sm text-ink-2 text-pretty">
            Pro tracks 10 companies and Team 50, each checked every day. Track a company from any report's company
            profiles.
          </p>
          <Link to="/pricing?plan=pro" className="mt-4 inline-block text-sm font-medium text-accent-ink hover:underline">
            See the plans
          </Link>
        </div>
      ) : (
        <>
          <section aria-labelledby="tracked-title" className="mt-8">
            <h2 id="tracked-title" className="text-sm font-semibold text-ink">
              Tracking {tracked?.length ?? "…"} of {allowed || "…"}
            </h2>
            {tracked && tracked.length === 0 ? (
              <p className="mt-2 text-sm text-ink-2 text-pretty">
                Nothing tracked yet. Open a report and press <strong>Track</strong> on any company in its profiles.
              </p>
            ) : (
              <ul className="mt-3 flex flex-wrap gap-2">
                {(tracked ?? []).map((t) => (
                  <li key={t.key}>
                    <span className="inline-flex items-center gap-2 rounded-full border border-line bg-surface py-1 pl-1.5 pr-1 text-sm">
                      <CompanyIcon name={t.name} website={t.website} className="size-6 rounded-full bg-surface-2 text-[10px] font-semibold text-ink-2" />
                      <span className="text-ink" title={t.probes.map((p) => p.label).join("\n")}>
                        {t.name}
                      </span>
                      <button
                        type="button"
                        onClick={() => void untrack(t)}
                        aria-label={`Stop tracking ${t.name}`}
                        className="rounded-full p-1 text-ink-3 transition hover:bg-surface-2 hover:text-ink"
                      >
                        <Close width={12} height={12} />
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {tracked && tracked.length > 0 && <SourcesChecked tracked={tracked} />}
          </section>

          <AlertSettingsPanel />

          <section aria-labelledby="feed-title" className="mt-10">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <h2 id="feed-title" className="font-serif text-2xl font-semibold tracking-tight text-ink">
                What Changed
              </h2>
              <div className="flex flex-wrap items-center gap-4 text-sm">
                <label className="flex items-center gap-2 text-ink-2">
                  Company
                  <select
                    value={company}
                    onChange={(e) => setCompany(e.target.value)}
                    className="rounded-lg border border-line-strong/70 bg-surface px-2 py-1 text-ink"
                  >
                    <option value="">All</option>
                    {(tracked ?? []).map((t) => (
                      <option key={t.key} value={t.key}>
                        {t.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="flex items-center gap-2 text-ink-2">
                  <input type="checkbox" checked={minor} onChange={(e) => setMinor(e.target.checked)} />
                  Show minor changes
                </label>
              </div>
            </div>
            {signals === null ? (
              <div aria-busy className="mt-4 h-40 animate-pulse rounded-2xl bg-surface-2" />
            ) : signals.length === 0 ? (
              <p className="mt-4 text-sm text-ink-2 text-pretty">
                {tracked?.length
                  ? "Nothing has changed yet. The first check of a company takes a baseline; signals start with the next change."
                  : "Track a company and what changes at it will show here."}
              </p>
            ) : (
              <ol className="mt-4 space-y-3">
                {signals.map((s) => (
                  <SignalCard
                    key={s.id}
                    signal={s}
                    website={tracked?.find((t) => t.key === s.company_key)?.website}
                    rateable
                  />
                ))}
              </ol>
            )}
            {more && (
              <button type="button" onClick={() => void older()} className="mt-4 text-sm font-medium text-accent-ink hover:underline">
                Older signals
              </button>
            )}
          </section>
        </>
      )}
    </div>
  );
}

/** What's checked for each tracked company, and when it last was (or why it couldn't be). */
function SourcesChecked({ tracked }: { tracked: TrackedCompany[] }) {
  return (
    <details className="mt-4 text-sm">
      <summary className="cursor-pointer text-ink-2 hover:text-ink">What's checked</summary>
      <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
        {tracked.map((t) => (
          <div key={t.key} className="rounded-xl border border-line bg-surface p-4">
            <p className="font-medium text-ink">{t.name}</p>
            <ul className="mt-2 space-y-1">
              {t.probes.map((p) => {
                const check = t.checks.find((c) => c.source === p.source);
                return (
                  <li key={`${p.source}:${p.arg}`} className="flex flex-wrap justify-between gap-x-3 text-ink-2">
                    <span>{p.label}</span>
                    <span className={check?.last_error ? "text-critical-ink" : "text-ink-3"}>
                      {!check?.last_at
                        ? "first check soon"
                        : check.last_error
                          ? `couldn't check: ${check.last_error}`
                          : `checked ${formatDate(check.last_at)}`}
                    </span>
                  </li>
                );
              })}
            </ul>
          </div>
        ))}
      </div>
    </details>
  );
}

/** The digest and Slack alerts for your tracked companies. */
function AlertSettingsPanel() {
  const [settings, setSettings] = useState<AlertSettings | null>(null);
  const [saved, setSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.getAlertSettings().then(setSettings, () => setSettings(null));
  }, []);
  if (!settings) return null;

  async function change(next: Pick<AlertSettings, "digest" | "slack_min_score">) {
    setError(null);
    setSaved(false);
    try {
      setSettings(await api.setAlertSettings(next));
      setSaved(true);
    } catch (err) {
      setError(message(err));
    }
  }
  const field = "rounded-lg border border-line-strong/70 bg-surface px-2 py-1 text-ink";
  return (
    <section aria-labelledby="alerts-title" className="mt-8 rounded-2xl border border-line bg-surface p-5">
      <h2 id="alerts-title" className="text-sm font-semibold text-ink">
        Alerts
      </h2>
      <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-3 text-sm">
        <label className="flex items-center gap-2 text-ink-2">
          Email digest
          <select
            className={field}
            value={settings.digest}
            disabled={!settings.email}
            onChange={(e) => void change({ digest: e.target.value as AlertSettings["digest"], slack_min_score: settings.slack_min_score })}
          >
            <option value="weekly">Weekly, on Mondays</option>
            <option value="daily">Daily</option>
            <option value="off">Off</option>
          </select>
        </label>
        <label className="flex items-center gap-2 text-ink-2">
          Slack
          <select
            className={field}
            value={settings.slack_min_score}
            onChange={(e) =>
              void change({ digest: settings.digest, slack_min_score: Number(e.target.value) as AlertSettings["slack_min_score"] })
            }
          >
            <option value={4}>High and Critical</option>
            <option value={5}>Critical only</option>
            <option value={3}>Medium and up</option>
            <option value={0}>Off</option>
          </select>
        </label>
        {saved && (
          <span role="status" className="text-ink-3">
            Saved
          </span>
        )}
      </div>
      <p className="mt-3 text-xs text-ink-2 text-pretty">
        The digest lists what changed scored Medium and up.{" "}
        {settings.slack_connected ? (
          "Slack messages go to the webhook on your account page."
        ) : (
          <>
            Slack needs a webhook: <Link to="/account" className="text-accent-ink hover:underline">add one on your account page</Link>.
          </>
        )}
        {!settings.email && " Email isn't set up on this server, so there's no digest."}
      </p>
      {error && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </section>
  );
}

function message(err: unknown): string {
  return err instanceof ApiError ? err.message : "Couldn't load the signals.";
}
