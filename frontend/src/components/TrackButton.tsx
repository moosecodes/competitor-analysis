import { Link } from "react-router";
import { Check, Pulse } from "./icons";

const BASE =
  "inline-flex shrink-0 items-center gap-1.5 rounded-full border px-3.5 py-1.5 text-sm font-semibold transition disabled:opacity-50";
/** Not tracked: grey, like any other button that's off. */
const OFF = "border-line bg-surface text-ink-2 hover:border-line-strong hover:text-ink";
/** Tracked: blue, and only then, so on and off differ at a glance (aria-pressed and the label say it too). */
const ON = "border-accent bg-accent-soft text-accent-ink hover:border-accent-ink";

/**
 * Track a company for signals (backend/app/signals/): on each company's card on a report, and
 * for the report's subject in its header (`header`: "Daily alerts"). `on`: null while the list
 * loads. Without the plan, a link to it.
 */
export function TrackButton({
  name,
  on,
  allowed,
  onToggle,
  header = false,
}: {
  name: string;
  on: boolean | null;
  allowed: boolean;
  onToggle: () => void;
  header?: boolean;
}) {
  // in a report's header, what it is: an alert each day something changes (the cards: "Track")
  const label = header ? "Daily alerts" : "Track";
  if (!allowed) {
    return (
      <Link
        to="/pricing?plan=pro"
        aria-label={`Track ${name} for signals: a Pro feature. Get Pro`}
        title="Checked every day; what changes shows on Signals"
        className={`${BASE} group border-line bg-surface text-ink-2 hover:border-line-strong hover:text-ink`}
      >
        <Pulse /> {label}
        <span className="rounded-full bg-accent-soft px-1.5 py-px text-[11px] font-semibold text-accent-ink transition group-hover:bg-accent group-hover:text-on-fill">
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
      title={
        on
          ? `${name} is checked every day; what changes shows on Signals. Click to stop.`
          : `Check ${name} every day, and see what changes on Signals`
      }
      disabled={on === null}
      onClick={onToggle}
      className={`${BASE} ${on ? ON : OFF}`}
    >
      {on ? <Check /> : <Pulse />}
      {on ? (header ? "Getting daily alerts" : "Tracking") : label}
    </button>
  );
}
