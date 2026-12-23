import type { CSSProperties } from "react";
import type { CompanyProfile } from "../../api/types";
import { averageScore, explainScore, SHORT_LABEL } from "../../lib/scores";

/**
 * The report header's scorecard: the company's overall score (its average across the six
 * dimensions) as a ring, where it ranks among the companies compared, each company's average
 * as a bar, its strongest and weakest dimension, and why its score is what it is (a leader can
 * still be a 6: the scale is the market's, the same in every report). Colours follow the charts: the company is
 * accent, its strongest rival rival-orange, the rest recessive grey; every value is also text.
 * The ring and bars draw in once (CSS, so reduced motion shows them finished).
 */
export function ScoreSpotlight({ companies }: { companies: CompanyProfile[] }) {
  const target = companies.find((c) => c.is_target);
  if (!target || target.scores.length === 0) return null;
  const ranked = companies
    .filter((c) => c.scores.length > 0)
    .map((c) => ({ company: c, average: averageScore(c) }))
    .sort((a, b) => b.average - a.average);
  const overall = averageScore(target);
  const rank = ranked.findIndex((r) => r.company === target) + 1;
  const topRival = ranked.find((r) => !r.company.is_target)?.company.name ?? null;
  const sorted = [...target.scores].sort((a, b) => b.score - a.score);
  const best = sorted[0];
  const worst = sorted[sorted.length - 1];

  const radius = 42;
  const circumference = 2 * Math.PI * radius;
  const ring = { "--ring-length": circumference, "--ring-gap": circumference * (1 - overall / 10) } as CSSProperties;

  return (
    <aside
      aria-label={`Scorecard: ${target.name} averages ${overall.toFixed(1)} out of 10`}
      className="spotlight relative overflow-hidden rounded-3xl border border-line bg-surface/85 p-5 shadow-[0_1px_2px_rgba(0,0,0,0.04),0_24px_60px_-32px_rgba(0,0,0,0.35)] backdrop-blur"
    >
      <div aria-hidden className="pointer-events-none absolute -right-16 -top-20 h-48 w-48 rounded-full bg-accent/15 blur-3xl" />
      <p className="eyebrow">Scorecard</p>
      <div className="mt-3 flex items-center gap-4">
        <div className="relative h-24 w-24 shrink-0">
          <svg viewBox="0 0 100 100" className="h-full w-full -rotate-90" aria-hidden>
            <circle cx="50" cy="50" r={radius} fill="none" stroke="var(--surface-2)" strokeWidth="9" />
            <circle
              cx="50"
              cy="50"
              r={radius}
              fill="none"
              stroke="var(--accent)"
              strokeWidth="9"
              strokeLinecap="round"
              strokeDasharray={circumference}
              className="spotlight-ring"
              style={ring}
            />
          </svg>
          <div className="absolute inset-0 flex flex-col items-center justify-center">
            <span className="tabular text-2xl font-semibold leading-none text-ink">{overall.toFixed(1)}</span>
            <span className="mt-0.5 text-[0.7rem] text-ink-2">of 10</span>
          </div>
        </div>
        <div className="min-w-0">
          {ranked.length > 1 ? (
            <p className="text-lg font-semibold leading-tight text-ink">
              {rank === 1 ? "Leads the field" : `Ranks ${ordinal(rank)} of ${ranked.length}`}
            </p>
          ) : (
            <p className="text-lg font-semibold leading-tight text-ink">Overall score</p>
          )}
          <p className="mt-1 text-sm text-ink-2 text-pretty">Average across six dimensions, on a scale shared by every report.</p>
        </div>
      </div>

      {ranked.length > 1 && (
        <ol className="mt-5 space-y-3">
          {ranked.map(({ company, average }, i) => {
            const role = company.is_target ? "target" : company.name === topRival ? "rival" : "other";
            return (
              <li key={company.name} className="text-sm">
                <div className="flex items-baseline justify-between gap-3">
                  <span className={`truncate ${company.is_target ? "font-semibold text-ink" : "text-ink-2"}`}>{company.name}</span>
                  <span className={`tabular shrink-0 ${company.is_target ? "font-semibold text-ink" : "text-ink-2"}`}>
                    {average.toFixed(1)}
                  </span>
                </div>
                <span className="mt-1 block h-1.5 overflow-hidden rounded-full bg-surface-2" aria-hidden>
                  <span
                    className={`spotlight-bar block h-full rounded-full ${role === "target" ? "bg-accent" : role === "rival" ? "bg-rival" : "bg-other"}`}
                    style={{ width: `${(average / 10) * 100}%`, animationDelay: `${150 + i * 90}ms` }}
                  />
                </span>
              </li>
            );
          })}
        </ol>
      )}

      {best && worst && best !== worst && (
        <dl className="mt-5 grid grid-cols-2 gap-2 border-t border-line pt-4 text-sm">
          <div className="rounded-xl bg-surface-2/70 px-3 py-2">
            <dt className="text-xs text-ink-2">Strongest</dt>
            <dd className="mt-0.5 flex items-baseline justify-between gap-2 font-medium text-ink">
              <span className="truncate">{SHORT_LABEL[best.dimension]}</span>
              <span className="tabular">{best.score}</span>
            </dd>
          </div>
          <div className="rounded-xl bg-surface-2/70 px-3 py-2">
            <dt className="text-xs text-ink-2">Weakest</dt>
            <dd className="mt-0.5 flex items-baseline justify-between gap-2 font-medium text-ink">
              <span className="truncate">{SHORT_LABEL[worst.dimension]}</span>
              <span className="tabular">{worst.score}</span>
            </dd>
          </div>
        </dl>
      )}

      {overall < 10 && (
        <div className="mt-4 border-t border-line pt-3 text-xs">
          <p className="font-medium text-ink">Why {overall.toFixed(1)}, not 10?</p>
          <p className="mt-1 leading-relaxed text-ink-2 text-pretty">{explainScore(target, rank === 1 && ranked.length > 1)}</p>
        </div>
      )}
    </aside>
  );
}

function ordinal(n: number): string {
  const suffix = n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" } as Record<number, string>)[n % 10] ?? "th";
  return `${n}${suffix}`;
}
