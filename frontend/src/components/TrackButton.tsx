import { Link } from "react-router";
import { Check, Pulse } from "./icons";

const BASE =
  "inline-flex shrink-0 items-center gap-1 rounded-full border px-3 py-1 text-xs font-medium transition disabled:opacity-50";

/** Track a company for signals (backend/app/signals/), from its card on a report. `on`: null
 * while the list loads. Without the plan, a link to it. */
export function TrackButton({
  name,
  on,
  allowed,
  onToggle,
}: {
  name: string;
  on: boolean | null;
  allowed: boolean;
  onToggle: () => void;
}) {
  if (!allowed) {
    return (
      <Link
        to="/pricing?plan=pro"
        aria-label={`Track ${name} for signals: a Pro feature. Get Pro`}
        title="Checked every day; what changes shows on Signals"
        className={`${BASE} group border-line text-ink-3 hover:border-line-strong`}
      >
        Track
        <span className="rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent-ink transition group-hover:bg-accent group-hover:text-on-fill">
          Pro
        </span>
      </Link>
    );
  }
  return (
    <button
      type="button"
      aria-pressed={on ?? false}
      aria-label={on ? `Tracking ${name}: stop` : `Track ${name}`}
      title={on ? "Checked every day; what changes shows on Signals" : "Check it every day, and see what changes on Signals"}
      disabled={on === null}
      onClick={onToggle}
      className={`${BASE} ${on ? "border-accent bg-accent-soft text-accent-ink" : "border-line text-ink-2 hover:border-line-strong hover:text-ink"}`}
    >
      {on ? <Check width={12} height={12} /> : <Pulse width={12} height={12} />}
      {on ? "Tracking" : "Track"}
    </button>
  );
}
