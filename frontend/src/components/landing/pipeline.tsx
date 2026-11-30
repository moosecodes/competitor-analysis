import type { CSSProperties, ReactNode } from "react";
import { DIMENSIONS } from "../../api/types";
import { STEPS } from "../../lib/progress";
import { Check, Close } from "../icons";
import { CountUp } from "./charts";
import { useInView } from "../../hooks/motion";
import { SAMPLE, SHORT_LABEL } from "./sample";

const EASE = "cubic-bezier(0.2, 0.7, 0.2, 1)";

/** Fades and lifts an element in once `on`, after `delay` ms. */
const appear = (on: boolean, delay: number): CSSProperties => ({
  opacity: on ? 1 : 0,
  transform: on ? "none" : "translateY(6px) scale(0.96)",
  transition: `opacity 450ms ease ${delay}ms, transform 600ms ${EASE} ${delay}ms`,
});

/** The pipeline's steps, each with a small animation of what it does, joined by a
 * track that a pulse runs along. */
export function Pipeline() {
  const [ref, inView] = useInView<HTMLOListElement>(0.2);
  const visuals: Record<string, ReactNode> = {
    plan: <PlanVisual on={inView} />,
    research: <ResearchVisual on={inView} />,
    review: <ReviewVisual on={inView} />,
    draft: <DraftVisual on={inView} />,
    verify: <VerifyVisual on={inView} />,
  };

  return (
    <div className="relative">
      {/* the track, desktop only: a line through the step numbers with a travelling pulse */}
      <div aria-hidden className="absolute inset-x-[10%] top-5.5 hidden h-px bg-line-strong/60 lg:block">
        <span className="landing-pulse absolute -top-0.75 left-0 h-1.75 w-24 rounded-full bg-linear-to-r from-transparent via-accent to-transparent" />
      </div>
      <ol ref={ref} className="relative grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
        {STEPS.map((step, i) => (
          <li key={step.id} className="flex flex-col sm:last:col-span-2 lg:last:col-span-1">
            <span
              className="tabular relative z-1 mx-auto mb-4 hidden size-11 place-items-center rounded-full border border-line-strong/70 bg-plane text-sm font-semibold text-ink lg:grid"
              style={appear(inView, i * 350)}
            >
              0{i + 1}
            </span>
            <div className="card flex flex-1 flex-col p-5" style={appear(inView, i * 350 + 100)}>
              <div className="flex items-baseline gap-2">
                <span className="tabular text-xs font-semibold text-ink-3 lg:hidden">0{i + 1}</span>
                <h3 className="font-semibold text-ink">{step.label}</h3>
              </div>
              <p className="mt-1 text-sm leading-relaxed text-ink-2">{step.description}</p>
              <div className="mt-5 flex flex-1 flex-col justify-end">{visuals[step.id]}</div>
            </div>
          </li>
        ))}
      </ol>
    </div>
  );
}

const chip = "inline-flex items-center rounded-full border px-2.5 py-1 text-xs font-medium";

function PlanVisual({ on }: { on: boolean }) {
  return (
    <div className="space-y-2.5">
      <span className={`${chip} border-accent/40 bg-accent-soft text-ink`} style={appear(on, 400)}>
        <span aria-hidden className="mr-1.5 size-2 rounded-full bg-accent" />
        {SAMPLE.company}
      </span>
      <div className="text-xs text-ink-2" style={appear(on, 650)}>
        {SAMPLE.sector}
      </div>
      <div className="flex flex-wrap gap-1.5">
        {SAMPLE.rivals.map((r, i) => (
          <span key={r.name} className={`${chip} border-line text-ink-2`} style={appear(on, 900 + i * 150)}>
            <span aria-hidden className={`mr-1.5 size-1.5 rounded-full ${i === 0 ? "bg-rival" : "bg-other"}`} />
            {r.name}
          </span>
        ))}
      </div>
    </div>
  );
}

// How far each search's bar fills, and how long it takes: fixed so it looks the same every time.
const SEARCHES = [0.9, 0.62, 1, 0.75, 0.84, 0.55, 0.95, 0.7, 0.88, 0.6, 1, 0.78, 0.66, 0.92, 0.58, 0.81, 0.73];

function ResearchVisual({ on }: { on: boolean }) {
  return (
    <div>
      <div className="flex h-16 items-end gap-0.75" aria-hidden>
        {SEARCHES.map((h, i) => (
          <span key={i} className="relative h-full flex-1 overflow-hidden rounded-[3px] bg-surface-2">
            <span
              className="absolute inset-x-0 bottom-0 rounded-[3px] bg-accent"
              style={{
                height: on ? `${h * 100}%` : "0%",
                opacity: 0.45 + h * 0.55,
                transition: `height ${700 + (i % 5) * 180}ms ${EASE} ${700 + i * 45}ms`,
              }}
            />
          </span>
        ))}
      </div>
      <p className="mt-3 flex justify-between text-xs text-ink-2">
        <span>
          <span className="tabular font-semibold text-ink">
            <CountUp to={SAMPLE.searches} active={on} delay={700} duration={1200} />
          </span>{" "}
          searches in parallel
        </span>
        <span>
          <span className="tabular font-semibold text-ink">
            <CountUp to={SAMPLE.sources} active={on} delay={900} duration={1500} />
          </span>{" "}
          sources
        </span>
      </p>
    </div>
  );
}

// Illustrative: two dimensions the first round left thin, sent back for a second search.
const GAPS = new Set([3, 4]);

function ReviewVisual({ on }: { on: boolean }) {
  return (
    <ul className="grid grid-cols-2 gap-x-3 gap-y-1.5 text-xs">
      {DIMENSIONS.map((d, i) => {
        const gap = GAPS.has(i);
        const delay = 1100 + i * 120;
        return (
          <li key={d} className="flex items-center gap-1.5 text-ink-2">
            <span className="relative grid size-4 shrink-0 place-items-center">
              <span
                aria-hidden
                className="absolute inset-0 rounded-full border border-dashed border-rival"
                style={{ opacity: on && gap ? 1 : 0, transition: `opacity 300ms ease ${delay}ms` }}
              />
              <span
                className="grid size-4 place-items-center rounded-full bg-accent text-on-fill"
                style={appear(on, gap ? delay + 1300 : delay)}
              >
                <Check width={10} height={10} strokeWidth={2.4} />
              </span>
            </span>
            {SHORT_LABEL[d]}
          </li>
        );
      })}
      <li className="col-span-2 mt-1.5 text-ink-3" style={appear(on, 2700)}>
Thin spots get a second round of searches
      </li>
    </ul>
  );
}

const LINES = [100, 92, 97, 64];

function DraftVisual({ on }: { on: boolean }) {
  return (
    <div className="space-y-2" aria-hidden>
      {LINES.map((w, i) => (
        <div key={i} className="flex items-center gap-1.5">
          <span className="h-2 overflow-hidden rounded-full bg-surface-2" style={{ width: `${w - 14}%` }}>
            <span
              className="block h-full rounded-full bg-ink/25"
              style={{ width: on ? "100%" : "0%", transition: `width 700ms ${EASE} ${1500 + i * 280}ms` }}
            />
          </span>
          <span
            className="tabular rounded bg-accent-soft px-1 text-[0.65rem] font-semibold text-accent-ink"
            style={appear(on, 1900 + i * 280)}
          >
            {i + 1}
          </span>
        </div>
      ))}
      <p className="pt-1 text-xs text-ink-2" style={appear(on, 2900)}>
        Every point scored and cited
      </p>
    </div>
  );
}

// Illustrative: one claim its source doesn't back is flagged, then corrected.
const CLAIMS = [88, 100, 74, 94];
const FLAGGED = 2;

function VerifyVisual({ on }: { on: boolean }) {
  return (
    <div className="space-y-2" aria-hidden>
      {CLAIMS.map((w, i) => {
        const delay = 2000 + i * 260;
        const flagged = i === FLAGGED;
        return (
          <div key={i} className="flex items-center gap-1.5">
            <span className="h-2 rounded-full bg-ink/20" style={{ width: `${w - 14}%`, ...appear(on, delay - 300) }} />
            <span className="relative grid size-4 shrink-0 place-items-center">
              {flagged && (
                <span
                  className="absolute inset-0 grid place-items-center rounded-full border border-critical-ink/60 text-critical-ink"
                  style={{ opacity: on ? 1 : 0, transition: `opacity 300ms ease ${delay}ms` }}
                >
                  <span
                    className="grid place-items-center"
                    style={{ opacity: on ? 0 : 1, transition: `opacity 250ms ease ${delay + 1400}ms` }}
                  >
                    <Close width={9} height={9} strokeWidth={2.4} />
                  </span>
                </span>
              )}
              <span
                className="relative grid size-4 place-items-center rounded-full bg-good-ink text-on-fill"
                style={appear(on, flagged ? delay + 1500 : delay)}
              >
                <Check width={10} height={10} strokeWidth={2.4} />
              </span>
            </span>
          </div>
        );
      })}
      <p className="pt-1 text-xs text-ink-2" style={appear(on, 3800)}>
        Claims their sources don't back are fixed or cut
      </p>
    </div>
  );
}
