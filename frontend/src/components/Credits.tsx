import { useEffect } from "react";
import { Link, useLocation } from "react-router";
import { useAccount } from "../hooks/useAccount";

/**
 * The credits you have left this period, in the header of every page you're signed in on
 * (backend/app/billing.py): a paid plan's monthly allowance, Starter's free credits for the life
 * of the account, or "Unlimited". Reloaded on each page change, so it counts down as soon as
 * something is paid for: a report (100), an AI-written article's first read (10). Amber when
 * two reports' worth or less is left (or 20% of the allowance), red when not even an article's is.
 */
export function Credits({ email }: { email: string | null }) {
  const { account, reload } = useAccount(email !== null, email);
  const { pathname } = useLocation();
  useEffect(() => {
    if (email) reload();
  }, [pathname, email, reload]);
  if (!email || !account || account.kind === "open" || !account.usage) return null;

  const { used, limit, period } = account.usage;
  const report = account.usage.report_cost ?? 100;
  const article = account.usage.article_cost ?? 10;
  const n = (v: number) => v.toLocaleString("en-US");
  const total = period === "total";
  if (limit === null) {
    return (
      <Link to="/account" title="Your plan has no credit limit" className={chip("text-ink-2")}>
        <Gauge />
        <span>Unlimited</span>
        <span className="sr-only"> credits</span>
      </Link>
    );
  }
  const left = Math.max(0, limit - used);
  const low = left < article ? "none" : left <= Math.max(2 * report, Math.floor(limit * 0.2)) ? "low" : "ok";
  const tone = low === "none" ? "border-critical/40 text-critical-ink" : low === "low" ? "border-warning/60 text-ink" : "text-ink-2";
  const what = total ? "free credits left" : "credits left this month";
  const reportsLeft = Math.floor(left / report);
  const title = `${n(left)} of ${n(limit)} ${what}: about ${n(reportsLeft)} ${reportsLeft === 1 ? "report" : "reports"} (a report is ${report}, an article ${article})${
    low === "none" ? (total ? ": upgrade for more" : ": more next month, or upgrade") : ""
  }`;
  return (
    <Link to={low === "none" ? "/pricing" : "/account"} title={title} aria-label={title} className={chip(tone)}>
      <Gauge />
      <span className="tabular font-semibold text-ink">{n(left)}</span>
      <span className="hidden md:inline">
        of {n(limit)} {total ? "free credits" : "credits"}
      </span>
      <span className="md:hidden">credits</span>
    </Link>
  );
}

const chip = (tone: string) =>
  `inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-line px-2.5 py-1 text-xs transition hover:border-line-strong hover:bg-surface-2 ${tone}`;

/** A small gauge: credits left. */
function Gauge() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" className="size-3.5 shrink-0" fill="none" stroke="currentColor" strokeWidth="1.6">
      <path d="M2.5 11a5.5 5.5 0 1 1 11 0" strokeLinecap="round" />
      <path d="M8 11l2.5-3" strokeLinecap="round" />
    </svg>
  );
}
