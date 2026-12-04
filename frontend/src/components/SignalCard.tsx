import { useState } from "react";
import { api } from "../api/client";
import type { Signal } from "../api/types";
import { CompanyIcon } from "./CompanyIcon";
import { External } from "./icons";
import { formatDate } from "../lib/format";
import { SOURCE_LABEL, significance } from "../lib/signals";

/** What a card shows of a signal (the public demo feed's are a subset). */
export type SignalView = Pick<Signal, "company" | "source" | "title" | "score" | "occurred_at" | "detected_at" | "evidence_url"> &
  Partial<Pick<Signal, "detail" | "why" | "also" | "rule_score" | "id" | "feedback">>;

/** One signal: the company, when, where it came from, its significance in words, what
 * changed, why it matters, and its evidence (the Signals page, reports, the landing page). */
export function SignalCard({
  signal: s,
  website,
  rateable = false,
}: {
  signal: SignalView;
  website?: string | null;
  /** 👍/👎 buttons (for a tracker; they label the signals evals). */
  rateable?: boolean;
}) {
  const level = significance(s.score);
  return (
    <li className="card flex gap-4 p-4 sm:p-5">
      <CompanyIcon name={s.company} website={website} className="size-9 shrink-0 rounded-lg bg-surface-2 text-xs font-semibold text-ink-2" />
      <div className="min-w-0 flex-1">
        <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-ink-2">
          <span className="font-semibold text-ink">{s.company}</span>
          <span aria-hidden>·</span>
          <time dateTime={s.occurred_at ?? s.detected_at}>{formatDate(s.occurred_at ?? s.detected_at)}</time>
          <span aria-hidden>·</span>
          <span>{SOURCE_LABEL[s.source] ?? s.source}</span>
          <span
            className={`rounded-full px-2 py-px text-[11px] font-semibold ${level.className}`}
            title={s.rule_score ? `Refined from ${significance(s.rule_score).label} with the company's context` : undefined}
          >
            {level.label}
          </span>
        </p>
        <p className="mt-1 font-medium text-ink text-pretty">{s.title}</p>
        {s.why && (
          <p className="mt-1.5 text-sm text-ink text-pretty">
            <span className="font-semibold">Why it matters: </span>
            {s.why}
          </p>
        )}
        {s.detail && <p className="mt-1 line-clamp-3 text-sm text-ink-2 text-pretty">{s.detail}</p>}
        {(s.also?.length ?? 0) > 0 && (
          <p className="mt-1 text-xs text-ink-2">
            Also in {s.also!.length} more {s.also!.length === 1 ? "outlet" : "outlets"}:{" "}
            {s.also!.slice(0, 3).map((a) => a.outlet).join(", ")}
          </p>
        )}
        {s.evidence_url && (
          <a
            href={s.evidence_url}
            target="_blank"
            rel="noopener noreferrer"
            className="mt-2 inline-flex items-center gap-1 text-sm font-medium text-accent-ink hover:underline"
          >
            Evidence <External width={12} height={12} />
          </a>
        )}
        {rateable && s.id !== undefined && <Rate id={s.id} initial={s.feedback ?? null} />}
      </div>
    </li>
  );
}

/** Was it useful? Grey until chosen; choosing again takes it back. */
function Rate({ id, initial }: { id: number; initial: boolean | null }) {
  const [value, setValue] = useState<boolean | null>(initial);
  const [error, setError] = useState(false);
  async function choose(useful: boolean) {
    const next = value === useful ? null : useful;
    setError(false);
    try {
      await api.setSignalFeedback(id, next);
      setValue(next);
    } catch {
      setError(true);
    }
  }
  const button = (on: boolean) =>
    `inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-medium transition ${
      on ? "border-accent bg-accent-soft text-accent-ink" : "border-line text-ink-2 hover:border-line-strong hover:text-ink"
    }`;
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2 text-xs text-ink-3">
      <span>Useful?</span>
      <button type="button" aria-pressed={value === true} onClick={() => void choose(true)} className={button(value === true)}>
        <span aria-hidden>👍</span> Yes
      </button>
      <button type="button" aria-pressed={value === false} onClick={() => void choose(false)} className={button(value === false)}>
        <span aria-hidden>👎</span> No
      </button>
      {error && (
        <span role="alert" className="text-critical-ink">
          Couldn't save that.
        </span>
      )}
    </div>
  );
}
