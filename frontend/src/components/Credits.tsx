import { useEffect } from "react";
import { Link, useLocation } from "react-router";
import { useAccount } from "../hooks/useAccount";

/**
 * How many reports you can still make this period, in the header of every page you're signed in
 * on (backend/app/billing.py): a paid plan's monthly allowance, Starter's free reports for the
 * life of the account, or "Unlimited". Reloaded on each page change, so it counts down as soon
 * as a report starts. Amber when two or fewer are left (or 20% of the allowance), red at none.
 * Opening a report someone else made uses one too (it's then yours), unless it's a featured sample.
 */
export function Credits({ email }: { email: string | null }) {
  const { account, reload } = useAccount(email !== null, email);
  const { pathname } = useLocation();
  useEffect(() => {
    if (email) reload();
  }, [pathname, email, reload]);
  if (!email || !account || account.kind === "open" || !account.usage) return null;

  const { used, limit, period } = account.usage;
  const total = period === "total";
  if (limit === null) {
    return (
      <Link to="/account" title="Your plan has no report limit" className={chip("text-ink-2")}>
        <Gauge />
        <span>Unlimited</span>
        <span className="sr-only"> reports</span>
      </Link>
    );
  }
  const left = Math.max(0, limit - used);
  const low = left === 0 ? "none" : left <= Math.max(2, Math.floor(limit * 0.2)) ? "low" : "ok";
  const tone = low === "none" ? "border-critical/40 text-critical-ink" : low === "low" ? "border-warning/60 text-ink" : "text-ink-2";
  const what = total ? `free ${limit === 1 ? "report" : "reports"} left` : `${limit === 1 ? "report" : "reports"} left this month`;
  const title = `${left} of ${limit} ${what}${left === 0 ? (total ? ": upgrade for more" : ": more next month, or upgrade") : ""}`;
  return (
    <Link to={left === 0 ? "/pricing" : "/account"} title={title} aria-label={title} className={chip(tone)}>
      <Gauge />
      <span className="tabular font-semibold text-ink">{left}</span>
      <span className="hidden md:inline">
        of {limit} {total ? "free" : "left"}
      </span>
      <span className="md:hidden">left</span>
    </Link>
  );
}

const chip = (tone: string) =>
  `inline-flex shrink-0 items-center gap-1 whitespace-nowrap rounded-full border border-line px-2.5 py-1 text-xs transition hover:border-line-strong hover:bg-surface-2 ${tone}`;

/** A small gauge: reports left. */
function Gauge() {
  return (
    <svg aria-hidden viewBox="0 0 16 16" className="size-3.5 shrink-0" fill="none" stroke="currentColor" strokeWidth="1.6">
      <path d="M2.5 11a5.5 5.5 0 1 1 11 0" strokeLinecap="round" />
      <path d="M8 11l2.5-3" strokeLinecap="round" />
    </svg>
  );
}
