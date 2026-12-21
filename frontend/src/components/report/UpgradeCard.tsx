import { Link } from "react-router";
import { ArrowRight, Lock } from "../icons";

/** Where a free account's report leaves something out: what Pro shows instead, and the way there. */
export function UpgradeCard({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div
      role="note"
      className="flex flex-col gap-4 rounded-2xl border border-dashed border-line-strong bg-surface-2/50 p-5 sm:flex-row sm:items-center sm:p-7"
    >
      <Lock className="shrink-0 text-ink-2" />
      <div className="min-w-0 flex-1">
        <p className="font-semibold text-ink">{title}</p>
        <p className="mt-1 text-sm leading-relaxed text-ink-2 text-pretty">
          {children}
        </p>
      </div>
      <Link
        to="/pricing?plan=pro"
        className="inline-flex shrink-0 items-center gap-1.5 self-start rounded-full bg-linear-to-br from-cta to-cta-deep glow px-4 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition hover:brightness-110 sm:self-center"
      >
        Upgrade to Pro <ArrowRight />
      </Link>
    </div>
  );
}
