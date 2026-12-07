import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../api/client";
import type { Brief } from "../api/types";
import { ArrowLeft, ArrowRight } from "../components/icons";
import { usePageMeta } from "../hooks/usePageMeta";
import { formatDate, slugify } from "../lib/format";

type View =
  | { kind: "loading" }
  | { kind: "locked" }
  | { kind: "none"; writing: boolean; note: string | null }
  | { kind: "ready"; brief: Brief }
  | { kind: "failed"; message: string };

/**
 * The Monday brief (backend/app/brief.py): what changed among the companies you track this week,
 * why it matters to your company, and what to do. Emailed Mondays at 07:00 UTC on the executive
 * plans; here, the latest, or this week's written now.
 */
export function BriefPage() {
  const [view, setView] = useState<View>({ kind: "loading" });
  usePageMeta({ title: "Your Monday Brief", noindex: true });

  useEffect(() => {
    let live = true;
    api.getBrief().then(
      (got) => {
        if (!live) return;
        if (got?.status === "ready" && got.brief) setView({ kind: "ready", brief: got.brief });
        else if (got?.status === "locked") setView({ kind: "locked" });
        else setView({ kind: "none", writing: false, note: null });
      },
      (err: unknown) => live && setView({ kind: "failed", message: err instanceof Error ? err.message : "Couldn't load your brief." }),
    );
    return () => {
      live = false;
    };
  }, []);

  const [note, setNote] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  /** Daily alerts on your company and the rivals its report compares: what the brief is written from. */
  async function trackMine() {
    setBusy(true);
    setNote(null);
    try {
      const me = await api.getMyCompany();
      if (!me) {
        setNote("Set your company on your account page first.");
        return;
      }
      const report = await api.getReport(slugify(me.website)).catch(() => null);
      if (!report) {
        setNote(`There's no report on ${me.name} yet: get one from the home page, then come back.`);
        return;
      }
      let added = 0;
      for (const c of report.companies) {
        try {
          await api.track(report.slug, c.name);
          added += 1;
        } catch {
          // over the plan's limit, or nothing to check for it: the rest still go
        }
      }
      setNote(
        added
          ? `Daily alerts on for ${added} ${added === 1 ? "company" : "companies"}: ${me.name} and its rivals. Monday's brief is written from them.`
          : "Couldn't turn alerts on for them: your plan's limit may be reached.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function emailNow() {
    setBusy(true);
    setNote(null);
    try {
      const got = await api.emailBrief();
      if (got.status === "ready" && got.brief) {
        setView({ kind: "ready", brief: got.brief });
        setNote("Sent: it's in your inbox, as Monday's will be.");
      } else setNote("Nothing scored 3 or more on the companies you track in the last 7 days, so there's nothing to send yet.");
    } catch (err) {
      setNote(err instanceof ApiError ? err.message : "Couldn't send it.");
    } finally {
      setBusy(false);
    }
  }

  function writeNow() {
    setView({ kind: "none", writing: true, note: null });
    api.writeBrief().then(
      (got) =>
        setView(
          got.status === "ready" && got.brief
            ? { kind: "ready", brief: got.brief }
            : { kind: "none", writing: false, note: "Nothing scored 3 or more on the companies you track in the last 7 days." },
        ),
      (err: unknown) => setView({ kind: "failed", message: err instanceof ApiError ? err.message : "Couldn't write the brief." }),
    );
  }

  return (
    <div className="mx-auto max-w-3xl px-4 pb-24 pt-8 sm:px-6 sm:pt-12">
      <Link to="/" className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink">
        <ArrowLeft /> Your Briefing
      </Link>
      <p className="eyebrow mt-6">Every Monday, 07:00 UTC</p>
      <h1 className="mt-2 font-serif text-3xl font-semibold tracking-tight text-ink sm:text-4xl">Your Monday Brief</h1>
      <p className="mt-2 text-ink-2 text-pretty">
        The three changes among the companies you track that matter most to your company, why, and what to consider. Five
        minutes, by email.
      </p>

      {view.kind === "locked" && (
        <div className="mt-8 rounded-2xl border border-line bg-surface p-6">
          <p className="font-medium text-ink">The Monday brief is part of the Executive plan.</p>
          <p className="mt-1 text-sm text-ink-2">It comes with Team and Enterprise too.</p>
          <Link to="/pricing?plan=executive" className="mt-4 inline-flex items-center gap-1.5 text-sm font-semibold text-accent-ink hover:underline">
            See the Executive plan <ArrowRight className="size-3.5" />
          </Link>
        </div>
      )}
      {view.kind === "none" && (
        <div className="mt-8 rounded-2xl border border-line bg-surface p-6">
          <p className="text-ink">{view.note ?? "No brief yet: the first arrives on Monday, from the companies you track."}</p>
          <p className="mt-1 text-sm text-ink-2">
            It's written from the daily alerts on the companies you follow. Turn them on for your company and its rivals in one
            go, or from any report (Daily alerts), and{" "}
            <Link to="/account#company" className="font-medium text-accent-ink hover:underline">
              set your company
            </Link>{" "}
            so it speaks to you.
          </p>
          <div className="mt-4 flex flex-wrap gap-2">
            <button
              type="button"
              onClick={() => void trackMine()}
              disabled={busy}
              className="rounded-full bg-ink px-4 py-2 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-50"
            >
              Alerts on my company and its rivals
            </button>
            <button
              type="button"
              onClick={writeNow}
              disabled={view.writing || busy}
              className="rounded-full border border-line px-4 py-2 text-sm font-semibold text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-50"
            >
              {view.writing ? "Writing…" : "Write this week's now"}
            </button>
          </div>
        </div>
      )}
      {view.kind === "failed" && (
        <p role="alert" className="mt-8 text-sm text-critical-ink">
          {view.message}
        </p>
      )}
      {view.kind === "ready" && (
        <>
          <BriefView brief={view.brief} />
          <button
            type="button"
            onClick={() => void emailNow()}
            disabled={busy}
            className="mt-6 rounded-full border border-line px-4 py-2 text-sm font-semibold text-ink-2 transition hover:border-line-strong hover:text-ink disabled:opacity-50"
          >
            {busy ? "Sending…" : "Email it to me now"}
          </button>
        </>
      )}
      {note && (
        <p role="status" className="mt-3 text-sm text-ink-2 text-pretty">
          {note}
        </p>
      )}
    </div>
  );
}

function BriefView({ brief }: { brief: Brief }) {
  return (
    <article aria-labelledby="brief-headline" className="mt-8">
      <h2 id="brief-headline" className="font-serif text-2xl font-semibold leading-snug text-ink text-balance">
        {brief.headline}
      </h2>
      <ol className="mt-6 space-y-6">
        {brief.items.map((item, i) => (
          <li key={`${item.company}-${i}`} className="flex gap-4">
            <span className="tabular grid size-8 shrink-0 place-items-center rounded-full bg-ink font-semibold text-plane">{i + 1}</span>
            <div className="min-w-0">
              <p className="text-xs font-semibold uppercase tracking-wide text-ink-3">{item.company}</p>
              <p className="mt-1 font-medium text-ink text-pretty">{item.what}</p>
              {item.why && <p className="mt-1 text-[15px] text-ink-2 text-pretty">{item.why}</p>}
              <p className="mt-2 text-sm text-ink">
                <span className="font-semibold text-accent-ink">Consider: </span>
                {item.action}
              </p>
            </div>
          </li>
        ))}
      </ol>
      {brief.closing && <p className="mt-6 text-ink-2 text-pretty">{brief.closing}</p>}
      <p className="mt-8 text-xs text-ink-3">
        Week {brief.week.split("-W")[1]} · written {formatDate(brief.written_at)} by AI from {brief.signals}{" "}
        {brief.signals === 1 ? "signal" : "signals"} on the companies you track
        {brief.me ? `, for ${brief.me}` : ""}. Every figure is in the signals.{" "}
        <Link to="/signals" className="font-medium text-accent-ink hover:underline">
          See them all
        </Link>
      </p>
    </article>
  );
}
