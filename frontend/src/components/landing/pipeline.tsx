import type { CSSProperties, ReactNode } from "react";
import { STEPS } from "../../lib/progress";
import { Check, Close } from "../icons";
import { useInView } from "../../hooks/motion";
import { SAMPLE } from "./sample";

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
    draft: <DraftVisual on={inView} />,
    verify: <VerifyVisual on={inView} />,
  };

  return (
    <div className="relative">
      {/* the track, desktop only: a line through the step numbers with a travelling pulse */}
      <div aria-hidden className="absolute inset-x-[12.5%] top-5.5 hidden h-px bg-line-strong/60 lg:block">
        <span className="landing-pulse absolute -top-0.75 left-0 h-1.75 w-24 rounded-full bg-linear-to-r from-transparent via-accent to-transparent" />
      </div>
      <ol ref={ref} className="relative grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map((step, i) => (
          <li key={step.id} className="flex flex-col">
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

// Each company's researcher and its search budget (TARGET_SEARCHES, RIVAL_SEARCHES): they all
// run at once, so the lanes fill side by side.
const LANES = [
  { name: SAMPLE.company, searches: 6 },
  ...SAMPLE.rivals.map((r) => ({ name: r.name, searches: 4 })),
];

function ResearchVisual({ on }: { on: boolean }) {
  return (
    <div>
      <ul className="space-y-1.5 text-xs" aria-hidden>
        {LANES.map((lane, row) => (
          <li key={lane.name} className="flex items-center gap-2">
            <span className={`w-16 shrink-0 truncate ${row === 0 ? "font-medium text-ink" : "text-ink-2"}`}>{lane.name}</span>
            <span className="flex flex-1 gap-0.75">
              {Array.from({ length: 6 }, (_, i) => (
                <span key={i} className="h-3 flex-1 overflow-hidden rounded-[3px] bg-surface-2">
                  {i < lane.searches && (
                    <span
                      className="block h-full rounded-[3px] bg-accent"
                      style={{
                        opacity: on ? 0.55 + (i % 3) * 0.2 : 0,
                        transition: `opacity 350ms ease ${700 + i * 260 + row * 70}ms`,
                      }}
                    />
                  )}
                </span>
              ))}
            </span>
          </li>
        ))}
      </ul>
      <p className="mt-3 text-xs text-ink-2" style={appear(on, 2400)}>
        One researcher per company, side by side, each checking its own gaps
      </p>
    </div>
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
