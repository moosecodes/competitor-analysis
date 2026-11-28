import { useMemo, useState } from "react";
import { DIMENSIONS, type Dimension } from "../../api/types";
import { ROLE_ORDER, stackOffsets, type Dot } from "../../lib/scores";
import { useTween } from "./motion";
import { SHORT_LABEL, type SampleCompany } from "./sample";

/*
 * The landing page's charts. They follow the same rules as the report's charts: accent
 * (blue) is the target company, rival (orange) the one competitor it's compared with,
 * grey everyone else; the heat ramp is one hue for magnitude. Text stays in the ink
 * colours, every chart has a legend or direct labels, and each value is reachable by
 * hover, focus or a table.
 */

const EASE = "cubic-bezier(0.2, 0.7, 0.2, 1)";

/** A number that counts up once `active`. */
export function CountUp({
  to,
  active,
  decimals = 0,
  duration = 1400,
  delay = 0,
}: {
  to: number;
  active: boolean;
  decimals?: number;
  duration?: number;
  delay?: number;
}) {
  const [value] = useTween([to], active, duration, delay);
  return <>{(value ?? 0).toFixed(decimals)}</>;
}

const average = (c: SampleCompany) => DIMENSIONS.reduce((sum, d) => sum + c.scores[d], 0) / DIMENSIONS.length;

/* ------------------------------------------------------------------ radar */

const C = 170;
const R = 116;
const angle = (i: number) => ((-90 + (i * 360) / DIMENSIONS.length) * Math.PI) / 180;
const point = (i: number, score: number, radius = R) => {
  const a = angle(i);
  return [C + Math.cos(a) * radius * (score / 10), C + Math.sin(a) * radius * (score / 10)] as const;
};
const polygon = (values: number[]) => values.map((v, i) => point(i, v).join(",")).join(" ");

/** Target against one rival on all six dimensions. Grows from the centre, then morphs
 * when the rival changes. Hover or focus a spoke to read both scores. */
export function RadarChart({ target, rival, active }: { target: SampleCompany; rival: SampleCompany; active: boolean }) {
  const t = useTween(
    DIMENSIONS.map((d) => target.scores[d]),
    active,
    1300,
  );
  const r = useTween(
    DIMENSIONS.map((d) => rival.scores[d]),
    active,
    1100,
    300,
  );
  const [focus, setFocus] = useState<number | null>(null);
  const dimension = focus === null ? null : DIMENSIONS[focus];

  return (
    <div>
      <svg
        viewBox="-44 -4 428 348"
        className="mx-auto block w-full max-w-[26rem] overflow-visible"
        role="img"
        aria-label={`${target.name} scores ${average(target).toFixed(1)} out of 10 on average, ${rival.name} ${average(rival).toFixed(1)}.`}
      >
        {/* rings and spokes */}
        {[2, 4, 6, 8, 10].map((ring) => (
          <polygon
            key={ring}
            points={polygon(DIMENSIONS.map(() => ring))}
            className={ring === 10 ? "fill-surface-2/50 stroke-line-strong/70" : "fill-none stroke-line"}
            strokeWidth={1}
          />
        ))}
        {DIMENSIONS.map((d, i) => {
          const [x, y] = point(i, 10);
          return (
            <line
              key={d}
              x1={C}
              y1={C}
              x2={x}
              y2={y}
              strokeWidth={focus === i ? 1.5 : 1}
              className={focus === i ? "stroke-ink-3" : "stroke-line"}
            />
          );
        })}

        {/* rival under target */}
        <polygon points={polygon(r)} className="fill-rival/12 stroke-rival" strokeWidth={2} strokeLinejoin="round" />
        <polygon points={polygon(t)} className="fill-accent/18 stroke-accent" strokeWidth={2} strokeLinejoin="round" />
        {r.map((v, i) => {
          const [x, y] = point(i, v);
          return <circle key={`r${i}`} cx={x} cy={y} r={4} className="fill-rival stroke-surface" strokeWidth={2} />;
        })}
        {t.map((v, i) => {
          const [x, y] = point(i, v);
          return <circle key={`t${i}`} cx={x} cy={y} r={focus === i ? 6 : 4.5} className="fill-accent stroke-surface" strokeWidth={2} />;
        })}

        {/* axis labels */}
        {DIMENSIONS.map((d, i) => {
          const [x, y] = point(i, 10, R + 26);
          const anchor = Math.abs(x - C) < 4 ? "middle" : x > C ? "start" : "end";
          return (
            <text
              key={d}
              x={x}
              y={y}
              textAnchor={anchor}
              dominantBaseline="middle"
              className={`text-[13px] ${focus === i ? "fill-ink font-semibold" : "fill-ink-2 font-medium"}`}
            >
              {SHORT_LABEL[d]}
            </text>
          );
        })}

        {/* hit targets: one wedge per spoke */}
        {DIMENSIONS.map((d, i) => {
          const [ax, ay] = point(i - 0.5, 10, R + 40);
          const [bx, by] = point(i + 0.5, 10, R + 40);
          return (
            <polygon
              key={d}
              points={`${C},${C} ${ax},${ay} ${bx},${by}`}
              className="cursor-crosshair fill-transparent outline-none"
              tabIndex={0}
              role="button"
              aria-label={`${d}: ${target.name} ${target.scores[d]}, ${rival.name} ${rival.scores[d]} out of 10`}
              onPointerEnter={() => setFocus(i)}
              onPointerLeave={() => setFocus(null)}
              onFocus={() => setFocus(i)}
              onBlur={() => setFocus(null)}
            />
          );
        })}
      </svg>

      <div className="mt-1 flex min-h-11 flex-wrap items-center justify-center gap-x-4 gap-y-1 text-sm" aria-live="polite">
        <span className="text-ink-2">{dimension ?? "Average score"}</span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="size-2.5 rounded-full bg-accent" />
          <span className="font-medium text-ink">{target.name}</span>
          <span className="tabular font-semibold text-ink">{dimension ? target.scores[dimension] : average(target).toFixed(1)}</span>
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span aria-hidden className="size-2.5 rounded-full bg-rival" />
          <span className="font-medium text-ink">{rival.name}</span>
          <span className="tabular font-semibold text-ink">{dimension ? rival.scores[dimension] : average(rival).toFixed(1)}</span>
        </span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------- dot strip */

const position = (score: number) => `${((Math.min(10, Math.max(1, score)) - 1) / 9) * 100}%`;

/** Everyone on a shared 1-10 scale, one row per dimension. Dots glide in from the left. */
export function PositionStrip({
  target,
  rivals,
  rival,
  active,
}: {
  target: SampleCompany;
  rivals: readonly SampleCompany[];
  rival: string;
  active: boolean;
}) {
  const rows = useMemo(
    () =>
      DIMENSIONS.map((dimension) => {
        const dots: Dot[] = [target, ...rivals].map((c) => ({
          company: c.name,
          score: c.scores[dimension],
          rationale: "",
          role: c === target ? "target" : c.name === rival ? "rival" : "other",
        }));
        return { dimension, dots, offsets: stackOffsets(dots) };
      }),
    [target, rivals, rival],
  );

  return (
    <div>
      <ul className="flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-ink-2" aria-label="Legend">
        <li className="inline-flex items-center gap-1.5">
          <span aria-hidden className="size-3 rounded-full bg-accent" />
          <span className="font-medium text-ink">{target.name}</span>
        </li>
        <li className="inline-flex items-center gap-1.5">
          <span aria-hidden className="size-2.5 rounded-full bg-rival" />
          <span className="font-medium text-ink">{rival}</span>
        </li>
        <li className="inline-flex items-center gap-1.5">
          <span aria-hidden className="size-2 rounded-full bg-other" /> Others
        </li>
      </ul>
      <div className="mt-4" role="list" aria-label="Scores by dimension, 1 to 10">
        {rows.map((row, i) => (
          <StripRow key={row.dimension} {...row} index={i} active={active} />
        ))}
        <div className="grid grid-cols-1 sm:grid-cols-[8.5rem_1fr] sm:gap-5" aria-hidden>
          <div />
          <div className="mx-3 flex justify-between pt-1 text-[0.7rem] uppercase tracking-wider text-ink-3">
            <span>1 · Weaker</span>
            <span>Stronger · 10</span>
          </div>
        </div>
      </div>
    </div>
  );
}

function StripRow({
  dimension,
  dots,
  offsets,
  index,
  active,
}: {
  dimension: Dimension;
  dots: Dot[];
  offsets: Map<string, number>;
  index: number;
  active: boolean;
}) {
  const target = dots.find((d) => d.role === "target");
  const rival = dots.find((d) => d.role === "rival");
  const ordered = [...dots].sort((a, b) => ROLE_ORDER[b.role] - ROLE_ORDER[a.role]);
  const base = index * 110;
  const labelStyle = (delay: number) => ({ opacity: active ? 1 : 0, transition: `opacity 500ms ease ${delay}ms` });

  return (
    <div role="listitem" className="grid grid-cols-1 items-center border-t border-line/70 first:border-t-0 sm:grid-cols-[8.5rem_1fr] sm:gap-5">
      <div className="pt-2 text-sm font-medium text-ink sm:pt-0">{dimension}</div>
      <div className="relative mx-3 h-12">
        {Array.from({ length: 10 }, (_, i) => (
          <span
            key={i}
            aria-hidden
            className={`absolute inset-y-3 w-px ${i === 0 || i === 9 ? "bg-line-strong/60" : "bg-line/80"}`}
            style={{ left: position(i + 1) }}
          />
        ))}
        {target && rival && target.score !== rival.score && (
          <span
            aria-hidden
            className="absolute top-1/2 h-0.5 -translate-y-1/2 rounded-full bg-linear-to-r from-rival/50 to-accent/60"
            style={{
              left: position(Math.min(target.score, rival.score)),
              width: active ? `${(Math.abs(target.score - rival.score) / 9) * 100}%` : "0%",
              transition: `width 700ms ${EASE} ${base + 900}ms`,
            }}
          />
        )}
        {ordered.map((dot) => {
          const size = dot.role === "target" ? "size-3.5" : dot.role === "rival" ? "size-3" : "size-2.5";
          const color = dot.role === "target" ? "bg-accent" : dot.role === "rival" ? "bg-rival" : "bg-other";
          const delay = base + ROLE_ORDER[dot.role] * -60 + 200;
          return (
            <span
              key={dot.company}
              className="group/dot absolute top-1/2 z-1 -translate-x-1/2 -translate-y-1/2 hover:z-10 focus-within:z-10"
              style={{
                left: active ? position(dot.score) : "0%",
                opacity: active ? 1 : 0,
                marginTop: offsets.get(dot.company) ?? 0,
                transition: `left 1100ms ${EASE} ${delay}ms, opacity 400ms ease ${delay}ms`,
              }}
            >
              <button
                type="button"
                className="flex size-6 items-center justify-center rounded-full"
                aria-label={`${dot.company}, ${dimension}: ${dot.score} out of 10`}
              >
                <span className={`${size} ${color} rounded-full shadow-[0_0_0_2px_var(--surface)] transition group-hover/dot:scale-125`} />
              </button>
              <span
                role="tooltip"
                className="pointer-events-none absolute bottom-full left-1/2 mb-1 hidden -translate-x-1/2 whitespace-nowrap rounded-lg border border-line bg-surface px-2.5 py-1.5 text-xs shadow-lg group-focus-within/dot:block group-hover/dot:block"
              >
                <span className="font-semibold text-ink">{dot.company}</span>{" "}
                <span className="tabular text-ink-2">{dot.score}/10</span>
              </span>
            </span>
          );
        })}
        {target && (
          <span
            className="tabular pointer-events-none absolute top-0 -translate-x-1/2 text-xs font-semibold text-ink"
            style={{ left: position(target.score), ...labelStyle(base + 1200) }}
          >
            {target.score}
          </span>
        )}
        {rival && rival.score !== target?.score && (
          <span
            className="tabular pointer-events-none absolute -bottom-0.5 -translate-x-1/2 text-xs font-medium text-ink-2"
            style={{ left: position(rival.score), ...labelStyle(base + 1300) }}
          >
            {rival.score}
          </span>
        )}
      </div>
    </div>
  );
}

/* --------------------------------------------------------------- heatmap */

/** Companies by dimensions, coloured on the one-hue heat ramp; cells fade in in a wave.
 * It's a real table, so every value is readable without colour. */
export function HeatTable({ companies, active }: { companies: readonly SampleCompany[]; active: boolean }) {
  return (
    <div className="-mx-1 overflow-x-auto px-1 pb-1">
      <table className="w-full min-w-[34rem] border-separate border-spacing-[3px] text-sm">
        <caption className="sr-only">Scores out of 10 by company and dimension</caption>
        <thead>
          <tr>
            <th scope="col" className="w-28 pb-1 text-left text-xs font-medium text-ink-3">
              <span className="sr-only">Company</span>
            </th>
            {DIMENSIONS.map((d) => (
              <th key={d} scope="col" className="pb-1 text-center text-xs font-medium text-ink-2" title={d}>
                {SHORT_LABEL[d]}
              </th>
            ))}
            <th scope="col" className="pb-1 pl-2 text-right text-xs font-medium text-ink-2">
              Avg
            </th>
          </tr>
        </thead>
        <tbody>
          {companies.map((c, row) => (
            <tr key={c.name}>
              <th scope="row" className="pr-2 text-left font-medium text-ink">
                {c.name}
              </th>
              {DIMENSIONS.map((d, col) => {
                const s = c.scores[d];
                const delay = (row + col) * 70;
                return (
                  <td
                    key={d}
                    className="tabular h-10 rounded-[4px] text-center font-semibold"
                    style={{
                      background: `var(--heat-${s})`,
                      color: `var(--heat-fg-${s})`,
                      opacity: active ? 1 : 0,
                      transform: active ? "scale(1)" : "scale(0.6)",
                      transition: `opacity 450ms ease ${delay}ms, transform 600ms ${EASE} ${delay}ms`,
                    }}
                  >
                    {s}
                  </td>
                );
              })}
              <td className="tabular pl-2 text-right font-semibold text-ink">{average(c).toFixed(1)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="mt-3 flex items-center gap-2 text-xs text-ink-2" aria-hidden>
        <span>1</span>
        <span className="flex h-2 flex-1 overflow-hidden rounded-full">
          {Array.from({ length: 10 }, (_, i) => (
            <span key={i} className="flex-1" style={{ background: `var(--heat-${i + 1})` }} />
          ))}
        </span>
        <span>10</span>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------ ring gauge */

/** Share of the report's points that cite a source. */
export function CitedRing({ cited, total, active }: { cited: number; total: number; active: boolean }) {
  const pct = (cited / total) * 100;
  return (
    <div className="flex items-center gap-4">
      <div className="relative size-24 shrink-0">
        <svg viewBox="0 0 100 100" className="size-full -rotate-90" aria-hidden>
          <circle cx="50" cy="50" r="42" className="fill-none stroke-line" strokeWidth="8" />
          <circle
            cx="50"
            cy="50"
            r="42"
            pathLength={100}
            strokeDasharray="100"
            strokeLinecap="round"
            className="fill-none stroke-accent"
            strokeWidth="8"
            style={{ strokeDashoffset: active ? 100 - pct : 100, transition: `stroke-dashoffset 1600ms ${EASE} 200ms` }}
          />
        </svg>
        <span className="tabular absolute inset-0 grid place-items-center text-xl font-semibold text-ink">
          <span>
            <CountUp to={pct} active={active} duration={1600} delay={200} />%
          </span>
        </span>
      </div>
      <p className="text-sm text-ink-2 text-pretty">
        <span className="font-semibold text-ink">
          {cited} of {total} points
        </span>{" "}
        link to the source they came from. No source, no claim.
      </p>
    </div>
  );
}
