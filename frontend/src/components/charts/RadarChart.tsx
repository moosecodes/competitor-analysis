import { useState, type ReactNode } from "react";
import { DIMENSIONS, type Dimension } from "../../api/types";
import { useTween } from "../../hooks/motion";
import { averageOf, SHORT_LABEL, type RadarSeries } from "../../lib/scores";

const C = 170;
const R = 116;
const angle = (i: number) => ((-90 + (i * 360) / DIMENSIONS.length) * Math.PI) / 180;
const point = (i: number, score: number, radius = R) => {
  const a = angle(i);
  return [C + Math.cos(a) * radius * (score / 10), C + Math.sin(a) * radius * (score / 10)] as const;
};
const polygon = (values: number[]) => values.map((v, i) => point(i, v).join(",")).join(" ");
const valuesOf = (s: RadarSeries) => DIMENSIONS.map((d) => s.scores[d]);

/**
 * The target (accent) against one rival (orange) on all six dimensions, with any other
 * companies as faint grey outlines for context. Grows from the centre once `active`, then
 * morphs when the rival changes. Hover or focus a spoke to read the scores; `detail` adds
 * a line about the focused dimension (the report shows the target's reasoning).
 */
export function RadarChart({
  target,
  rival,
  others = [],
  active,
  detail,
}: {
  target: RadarSeries;
  rival: RadarSeries | null;
  others?: RadarSeries[];
  active: boolean;
  detail?: (dimension: Dimension) => ReactNode;
}) {
  const t = useTween(valuesOf(target), active, 1300);
  // Hooks can't be conditional: with no rival, tween towards zero and don't draw it.
  const r = useTween(rival ? valuesOf(rival) : DIMENSIONS.map(() => 0), active, 1100, 300);
  const flat = useTween(others.flatMap(valuesOf), active, 1000, 150);
  const o = others.map((_, k) => flat.slice(k * DIMENSIONS.length, (k + 1) * DIMENSIONS.length));
  const [focus, setFocus] = useState<number | null>(null);
  const dimension = focus === null ? null : DIMENSIONS[focus];

  const summary = rival
    ? `${target.name} scores ${averageOf(target).toFixed(1)} out of 10 on average, ${rival.name} ${averageOf(rival).toFixed(1)}.`
    : `${target.name} scores ${averageOf(target).toFixed(1)} out of 10 on average.`;

  return (
    <div>
      <svg viewBox="-44 -4 428 348" className="mx-auto block w-full max-w-[26rem] overflow-visible" role="img" aria-label={summary}>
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

        {/* everyone else, then the rival, then the target on top */}
        {o.map((values, k) => (
          <polygon
            key={others[k]?.name ?? k}
            points={polygon(values)}
            className="fill-none stroke-other"
            strokeWidth={1.25}
            strokeDasharray="3 3"
            strokeLinejoin="round"
          />
        ))}
        {rival && (
          <>
            <polygon points={polygon(r)} className="fill-rival/12 stroke-rival" strokeWidth={2} strokeLinejoin="round" />
            {r.map((v, i) => {
              const [x, y] = point(i, v);
              return <circle key={`r${i}`} cx={x} cy={y} r={4} className="fill-rival stroke-surface" strokeWidth={2} />;
            })}
          </>
        )}
        <polygon points={polygon(t)} className="fill-accent/18 stroke-accent" strokeWidth={2} strokeLinejoin="round" />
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
              aria-label={`${d}: ${target.name} ${target.scores[d]}${rival ? `, ${rival.name} ${rival.scores[d]}` : ""} out of 10`}
              onPointerEnter={() => setFocus(i)}
              onPointerLeave={() => setFocus(null)}
              onFocus={() => setFocus(i)}
              onBlur={() => setFocus(null)}
            />
          );
        })}
      </svg>

      <div aria-live="polite">
        <div className="mt-1 flex min-h-11 flex-wrap items-center justify-center gap-x-4 gap-y-1 text-sm">
          <span className="text-ink-2">{dimension ?? "Average score"}</span>
          <Score color="bg-accent" name={target.name} value={dimension ? target.scores[dimension] : averageOf(target).toFixed(1)} />
          {rival && <Score color="bg-rival" name={rival.name} value={dimension ? rival.scores[dimension] : averageOf(rival).toFixed(1)} />}
        </div>
        {/* room for the reasoning is kept even when nothing is focused, so the layout doesn't jump */}
        {detail && (
          <div className="min-h-16">
            {dimension && <p className="mx-auto max-w-md text-center text-sm leading-snug text-ink-2">{detail(dimension)}</p>}
          </div>
        )}
      </div>
    </div>
  );
}

function Score({ color, name, value }: { color: string; name: string; value: ReactNode }) {
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5">
      <span aria-hidden className={`size-2.5 shrink-0 rounded-full ${color}`} />
      <span className="truncate font-medium text-ink">{name}</span>
      <span className="tabular font-semibold text-ink">{value}</span>
    </span>
  );
}
