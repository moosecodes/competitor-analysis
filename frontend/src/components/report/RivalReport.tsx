import { useState } from "react";
import { Link, useNavigate } from "react-router";
import { api, ApiError } from "../../api/client";
import type { RivalReports } from "../../api/types";
import { ArrowRight } from "../icons";

const BUTTON =
  "group inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition disabled:opacity-60";

/**
 * A rival's full report, on its card: a link when it's yours already; free to get for whoever
 * created this report on a paid plan (opens at once if it exists, else starts it, or joins the
 * run making it ahead: "Preparing"); for a free account that created it, a way to Pro. Nothing
 * otherwise: anyone can still search for it.
 */
export function RivalReportButton({ name, rivals, reportSlug }: { name: string; rivals: RivalReports | null; reportSlug: string }) {
  const navigate = useNavigate();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const rival = rivals?.rivals?.find((r) => r.name === name);
  if (!rivals || !rival) return null;

  if (rival.slug)
    return (
      <Link to={`/r/${rival.slug}`} className={`${BUTTON} border-accent/50 bg-accent-soft text-accent-ink hover:border-accent`}>
        Full report <ArrowRight width={13} height={13} className="transition-transform group-hover:translate-x-0.5" />
      </Link>
    );
  if (!rival.website) return null;
  if (rivals.upgrade)
    return (
      <Link
        to="/pricing?plan=pro"
        aria-label={`${name}'s full report: free with Pro for reports you create. Get Pro`}
        className={`${BUTTON} border-line bg-surface text-ink-2 hover:border-line-strong hover:text-ink`}
      >
        Full report
        <span className="rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent-ink transition group-hover:bg-accent group-hover:text-on-fill">
          Get Pro
        </span>
      </Link>
    );
  if (!rivals.free) return null;

  async function open() {
    if (busy || !rival?.website) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.createReport({ website: rival.website, rival_of: reportSlug });
      if (result.status === "ready") navigate(`/r/${result.slug}`);
      else navigate(`/jobs/${result.job_id}`, { state: { company: name } });
    } catch (err) {
      const wait = err instanceof ApiError && err.status === 429 && err.retryAfterSeconds;
      setError(err instanceof Error ? err.message + (wait ? " Try again in a few minutes." : "") : "Something went wrong.");
      setBusy(false);
    }
  }

  return (
    <span className="inline-flex flex-col items-end">
      <button
        type="button"
        onClick={() => void open()}
        disabled={busy}
        title={
          rival.preparing
            ? `${name}'s full report is being made now: follow it, free, since you created this report`
            : `Research ${name} in full: free, since you created this report`
        }
        className={`${BUTTON} border-line bg-surface text-ink-2 hover:border-accent/60 hover:text-ink`}
      >
        {busy ? "Opening…" : "Full report"}
        {rival.preparing ? (
          <span className="inline-flex items-center gap-1 rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent-ink">
            <span aria-hidden className="size-1.5 animate-pulse rounded-full bg-accent motion-reduce:animate-none" />
            Preparing
          </span>
        ) : (
          <span className="rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent-ink">Free</span>
        )}
      </button>
      {error && (
        <span role="alert" className="mt-1 max-w-56 text-right text-xs text-critical-ink">
          {error}
        </span>
      )}
    </span>
  );
}
