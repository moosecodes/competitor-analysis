import type { Signal } from "../api/types";
import { CompanyIcon } from "./CompanyIcon";
import { External } from "./icons";
import { formatDate } from "../lib/format";
import { SOURCE_LABEL, significance } from "../lib/signals";

/** What a card shows of a signal (the public demo feed's are a subset). */
export type SignalView = Pick<Signal, "company" | "source" | "title" | "score" | "occurred_at" | "detected_at" | "evidence_url"> &
  Partial<Pick<Signal, "detail" | "why" | "also" | "rule_score">>;

/** One signal: the company, when, where it came from, its significance in words, what
 * changed, why it matters, and its evidence (the Signals page, reports, the landing page). */
export function SignalCard({ signal: s, website }: { signal: SignalView; website?: string | null }) {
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
      </div>
    </li>
  );
}
