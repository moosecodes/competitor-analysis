import { useMemo, useState } from "react";
import { DIMENSIONS, type CompanyProfile, type Dimension } from "../../api/types";
import { useInView, useReducedMotion } from "../../hooks/motion";
import { averageScore, DIMENSION_MEANING, ROLE_ORDER, SCORE_SCALE, stackOffsets, strongestRival, toSeries, type Dot } from "../../lib/scores";
import { RadarChart } from "../charts/RadarChart";

/**
 * Emphasis dot strip: one row per dimension on a shared 1-10 scale. The target is the
 * accent hue, one chosen rival is the second categorical hue, everyone else is a
 * recessive grey. Two hues only, validated for CVD in light and dark; identity is
 * also carried by the legend, direct score labels and tooltips, and every value is in
 * the score matrix (the table view), so nothing depends on colour alone.
 */

const position = (score: number) => `${((Math.min(10, Math.max(1, score)) - 1) / 9) * 100}%`;

/** The rival to compare with: one button per rival (pressed again, none). The overview and the
 * dimension rows share the choice, so both sets of buttons stay in step. */
function CompareButtons({
  rivals,
  rival,
  onChange,
  label,
}: {
  rivals: CompanyProfile[];
  rival: string | null;
  onChange: (rival: string | null) => void;
  label: string;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label={label}>
      <span className="mr-1 text-sm font-semibold text-ink">Compare with</span>
      {rivals.map((c) => (
        <button
          key={c.name}
          type="button"
          aria-pressed={c.name === rival}
          onClick={() => onChange(c.name === rival ? null : c.name)}
          className="group inline-flex items-center gap-2 rounded-full border border-line-strong bg-surface px-3.5 py-1.5 text-sm font-medium text-ink shadow-sm transition hover:border-rival/70 hover:bg-surface-2 aria-pressed:border-rival aria-pressed:bg-rival/15 aria-pressed:ring-1 aria-pressed:ring-rival"
        >
          <span aria-hidden className="size-2.5 rounded-full bg-other transition group-hover:bg-rival/70 group-aria-pressed:bg-rival" />
          {c.name}
        </button>
      ))}
    </div>
  );
}

export function PositioningChart({ companies }: { companies: CompanyProfile[] }) {
  const target = companies.find((c) => c.is_target);
  const rivals = companies.filter((c) => !c.is_target);
  const [rival, setRival] = useState<string | null>(() => strongestRival(companies));

  const rows = useMemo(
    () =>
      DIMENSIONS.map((dimension) => {
        const dots: Dot[] = companies.flatMap((c) => {
          const s = c.scores.find((x) => x.dimension === dimension);
          if (!s) return [];
          const role: Dot["role"] = c.is_target ? "target" : c.name === rival ? "rival" : "other";
          return [{ company: c.name, score: s.score, rationale: s.rationale, role, thin: s.thin }];
        });
        return { dimension, dots, offsets: stackOffsets(dots) };
      }),
    [companies, rival],
  );

  if (!target) return null;

  return (
    <div>
      {/* the legend, then the rival to compare with on its own line, so neither is squeezed */}
      <div className="flex flex-col gap-3">
        <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-2" aria-label="Legend">
          <li className="inline-flex items-center gap-1.5">
            <span className="size-3 rounded-full bg-accent" aria-hidden /> <span className="font-medium text-ink">{target.name}</span>
          </li>
          {rival && (
            <li className="inline-flex items-center gap-1.5">
              <span className="size-2.5 rounded-full bg-rival" aria-hidden /> <span className="font-medium text-ink">{rival}</span>
            </li>
          )}
          <li className="inline-flex items-center gap-1.5">
            <span className="size-2 rounded-full bg-other" aria-hidden /> Other competitors
          </li>
        </ul>
        {rivals.length > 1 && (
          <CompareButtons rivals={rivals} rival={rival} onChange={setRival} label="Compare against" />
        )}
      </div>

      <Overview companies={companies} rival={rival} />

      <div className="mt-10 flex flex-col gap-3 border-t border-line pt-6">
        <div>
          <h3 className="text-sm font-semibold text-ink">Dimension by Dimension</h3>
          <p className="mt-1 text-xs leading-relaxed text-ink-2">
            Each company is scored 1 to 10 against its whole market, not just these rivals:{" "}
            {SCORE_SCALE.map((s, i) => (
              <span key={s.range} className="whitespace-nowrap">
                <span className="tabular font-medium text-ink">{s.range}</span> {s.meaning}
                {i < SCORE_SCALE.length - 1 ? ", " : "."}
              </span>
            ))}{" "}
            A hollow dot means the evidence said little, so the score is a cautious middle one.
          </p>
        </div>
        {rivals.length > 1 && (
          <CompareButtons rivals={rivals} rival={rival} onChange={setRival} label="Compare against, dimension by dimension" />
        )}
      </div>
      <div className="mt-2" role="list" aria-label="Scores by dimension, 1 to 10">
        {rows.map(({ dimension, dots, offsets }) => (
          <Row key={dimension} dimension={dimension} dots={dots} offsets={offsets} />
        ))}
        {/* x axis */}
        <div className="grid grid-cols-1 sm:grid-cols-[16rem_1fr] sm:gap-6" aria-hidden>
          <div />
          <div className="relative mx-3 h-6 text-xs text-ink-2">
            {[1, 5, 10].map((tick) => (
              <span key={tick} className="tabular absolute top-1 -translate-x-1/2" style={{ left: position(tick) }}>
                {tick}
              </span>
            ))}
          </div>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-[16rem_1fr] sm:gap-6" aria-hidden>
          <div />
          <div className="mx-3 flex justify-between text-[0.7rem] uppercase tracking-wider text-ink-3">
            <span>Weaker</span>
            <span>Stronger</span>
          </div>
        </div>
      </div>
    </div>
  );
}

/** The shape of the comparison at a glance: a radar of the target against the chosen rival
 * (everyone else as faint outlines), and everyone ranked by their average score. */
function Overview({ companies, rival }: { companies: CompanyProfile[]; rival: string | null }) {
  const [ref, inView] = useInView<HTMLDivElement>(0.25);
  const target = companies.find((c) => c.is_target);
  if (!target) return null;
  const chosen = companies.find((c) => c.name === rival) ?? null;
  const others = companies.filter((c) => !c.is_target && c.name !== rival);
  const reason = (dimension: Dimension) => target.scores.find((s) => s.dimension === dimension)?.rationale;

  return (
    <div ref={ref} className="mt-6 grid grid-cols-1 items-center gap-8 lg:grid-cols-[1.15fr_1fr] lg:gap-10">
      <figure>
        <RadarChart
          target={toSeries(target)}
          rival={chosen ? toSeries(chosen) : null}
          others={others.map(toSeries)}
          active={inView}
          detail={reason}
        />
        <figcaption className="sr-only">
          Radar chart of the six scores. Hover or focus a dimension for {target.name}'s reasoning.
        </figcaption>
      </figure>
      <Standings companies={companies} rival={rival} active={inView} />
    </div>
  );
}

/** Everyone ranked by their average across the six dimensions. */
function Standings({ companies, rival, active }: { companies: CompanyProfile[]; rival: string | null; active: boolean }) {
  const reduced = useReducedMotion();
  const ranked = [...companies].sort((a, b) => averageScore(b) - averageScore(a));
  return (
    <div>
      <h3 className="text-sm font-semibold text-ink">Overall Standing</h3>
      <p className="mt-0.5 text-sm text-ink-2">Average of the six scores, out of 10.</p>
      <ol className="mt-5 space-y-4">
        {ranked.map((c, i) => {
          const avg = averageScore(c);
          const color = c.is_target ? "bg-accent" : c.name === rival ? "bg-rival" : "bg-other";
          return (
            <li key={c.name}>
              <div className="flex items-baseline justify-between gap-3 text-sm">
                <span className="flex min-w-0 items-baseline gap-2">
                  <span className="tabular w-4 shrink-0 text-xs text-ink-3">{i + 1}</span>
                  <span className={`truncate ${c.is_target ? "font-semibold text-ink" : "font-medium text-ink"}`}>{c.name}</span>
                </span>
                <span className="tabular shrink-0 font-semibold text-ink">{avg.toFixed(1)}</span>
              </div>
              <div className="ml-6 mt-1.5 h-2 overflow-hidden rounded-full bg-surface-2" aria-hidden>
                <div
                  className={`h-full rounded-full ${color}`}
                  style={{
                    width: active || reduced ? `${avg * 10}%` : "0%",
                    transition: reduced ? undefined : `width 1100ms cubic-bezier(0.2, 0.7, 0.2, 1) ${300 + i * 120}ms`,
                  }}
                />
              </div>
            </li>
          );
        })}
      </ol>
    </div>
  );
}

function Row({ dimension, dots, offsets }: { dimension: Dimension; dots: Dot[]; offsets: Map<string, number> }) {
  const target = dots.find((d) => d.role === "target");
  const rival = dots.find((d) => d.role === "rival");
  const sameScore = target && rival && target.score === rival.score;
  // Draw others first so highlighted dots sit on top.
  const ordered = [...dots].sort((a, b) => ROLE_ORDER[b.role] - ROLE_ORDER[a.role]);

  return (
    <div role="listitem" className="grid grid-cols-1 items-center border-t border-line py-2 first:border-t-0 sm:grid-cols-[16rem_1fr] sm:gap-6">
      <div className="pt-2 sm:pt-0">
        <div className="text-sm font-medium text-ink">{dimension}</div>
        <p className="mt-1 text-xs leading-relaxed text-ink-2 text-pretty">{DIMENSION_MEANING[dimension]}</p>
      </div>
      <div className="relative mx-3 h-14">
        {/* recessive grid: hairlines at each score */}
        {Array.from({ length: 10 }, (_, i) => (
          <span
            key={i}
            aria-hidden
            className={`absolute inset-y-3 w-px ${i === 0 || i === 9 ? "bg-line-strong/60" : "bg-line/80"}`}
            style={{ left: position(i + 1) }}
          />
        ))}
        {target && rival && !sameScore && (
          <span
            aria-hidden
            className="absolute top-1/2 h-0.5 -translate-y-1/2 rounded-full bg-line-strong/70"
            style={{
              left: position(Math.min(target.score, rival.score)),
              width: `${(Math.abs(target.score - rival.score) / 9) * 100}%`,
            }}
          />
        )}
        {ordered.map((dot) => (
          <DotMark key={dot.company} dot={dot} offset={offsets.get(dot.company) ?? 0} dimension={dimension} />
        ))}
        {target && (
          <span
            className="tabular pointer-events-none absolute top-0 -translate-x-1/2 text-xs font-semibold text-ink"
            style={{ left: position(target.score) }}
          >
            {target.score}
          </span>
        )}
        {rival && !sameScore && (
          <span
            className="tabular pointer-events-none absolute bottom-0 -translate-x-1/2 text-xs font-medium text-ink-2"
            style={{ left: position(rival.score) }}
          >
            {rival.score}
          </span>
        )}
      </div>
    </div>
  );
}

function DotMark({ dot, offset, dimension }: { dot: Dot; offset: number; dimension: Dimension }) {
  const size = dot.role === "target" ? "size-3.5" : dot.role === "rival" ? "size-3" : "size-2.5";
  const filled = dot.role === "target" ? "bg-accent" : dot.role === "rival" ? "bg-rival" : "bg-other";
  const ring = dot.role === "target" ? "border-accent" : dot.role === "rival" ? "border-rival" : "border-other";
  // thin evidence: hollow, so a cautious middle score doesn't read as a finding
  const color = dot.thin ? `border-2 ${ring} bg-surface` : filled;
  const thin = dot.thin ? " Thin evidence: a cautious middle score, not a finding." : "";
  return (
    <span
      className="group/dot absolute top-1/2 z-1 -translate-x-1/2 -translate-y-1/2 hover:z-10 focus-within:z-10"
      style={{ left: position(dot.score), marginTop: offset }}
    >
      {/* 24px hit target around a small mark */}
      <button
        type="button"
        className="flex size-6 items-center justify-center rounded-full"
        aria-label={`${dot.company}, ${dimension}: ${dot.score} out of 10. ${dot.rationale}${thin}`}
      >
        <span className={`${size} ${color} rounded-full shadow-[0_0_0_2px_var(--surface)] transition group-hover/dot:scale-125`} />
      </button>
      <span
        role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 mb-1 hidden w-60 -translate-x-1/2 rounded-lg border border-line bg-surface p-2.5 text-left text-xs leading-snug shadow-lg group-focus-within/dot:block group-hover/dot:block"
      >
        <span className="flex items-baseline justify-between gap-2">
          <span className="font-semibold text-ink">{dot.company}</span>
          <span className="tabular font-semibold text-ink">{dot.score}/10</span>
        </span>
        <span className="mt-1 block text-ink-2">{dot.rationale}</span>
        {dot.thin && (
          <span className="mt-1 block font-medium text-ink">Thin evidence: a cautious middle score, not a finding.</span>
        )}
      </span>
    </span>
  );
}
