import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api, ApiError } from "../api/client";
import type { Brief } from "../api/types";
import { ArrowLeft, ArrowRight } from "../components/icons";
import { usePageMeta } from "../hooks/usePageMeta";
import { formatDate } from "../lib/format";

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
            Track companies from their reports (Track signals), and{" "}
            <Link to="/account" className="font-medium text-accent-ink hover:underline">
              set your company
            </Link>{" "}
            so it speaks to you.
          </p>
          <button
            type="button"
            onClick={writeNow}
            disabled={view.writing}
            className="mt-4 rounded-full bg-ink px-4 py-2 text-sm font-semibold text-plane transition hover:opacity-90 disabled:opacity-50"
          >
            {view.writing ? "Writing…" : "Write this week's now"}
          </button>
        </div>
      )}
      {view.kind === "failed" && (
        <p role="alert" className="mt-8 text-sm text-critical-ink">
          {view.message}
        </p>
      )}
      {view.kind === "ready" && <BriefView brief={view.brief} />}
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
