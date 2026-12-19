/**
 * Admin → Evals, Explained: the report evals told for someone seeing them for the first time (a
 * hiring manager, a reviewer): what an eval run does, what each number means, where quality
 * stands against the target, what moved it and what didn't, and what's next. Every figure comes
 * from the eval history (GET /api/admin/evals/history), the same record the README, RESULTS.md
 * and Model Quality show; nothing here is typed in.
 */
import { useEffect, useState } from "react";
import { api } from "../../api/client";
import type { EvalHistory, Experiment, ExperimentMeasure } from "../../api/types";
import { measureText, TARGET } from "../../lib/evalMetrics";
import { MetricDefinitions } from "./EvalQuality";
import { BenchmarkChart } from "./ModelQuality";

const pct = (v: number | null | undefined, places = 1) =>
  v == null ? "–" : `${(v * 100).toFixed(places)}%`;

/** A ring showing a share against a target: the filled arc is the value, the tick the target. */
export function TargetRing({ value, target, label }: { value: number | null; target: number; label: string }) {
  const r = 52;
  const c = 2 * Math.PI * r;
  const filled = value == null ? 0 : Math.max(0, Math.min(1, value)) * c;
  const tick = target * 2 * Math.PI - Math.PI / 2;
  return (
    <figure className="flex flex-col items-center">
      <svg viewBox="0 0 140 140" className="size-40" role="img" aria-label={`${label}: ${pct(value)} against a ${pct(target, 0)} target`}>
        <circle cx="70" cy="70" r={r} fill="none" className="stroke-surface-2" strokeWidth="12" />
        <circle
          cx="70"
          cy="70"
          r={r}
          fill="none"
          className="stroke-accent"
          strokeWidth="12"
          strokeLinecap="round"
          strokeDasharray={`${filled} ${c}`}
          transform="rotate(-90 70 70)"
        />
        <line
          x1={70 + (r - 10) * Math.cos(tick)}
          y1={70 + (r - 10) * Math.sin(tick)}
          x2={70 + (r + 10) * Math.cos(tick)}
          y2={70 + (r + 10) * Math.sin(tick)}
          className="stroke-ink"
          strokeWidth="2.5"
        />
        <text x="70" y="70" textAnchor="middle" className="fill-ink text-[22px] font-semibold">
          {pct(value)}
        </text>
        <text x="70" y="90" textAnchor="middle" className="fill-ink-2 text-[10px]">
          target {pct(target, 0)}
        </text>
      </svg>
      <figcaption className="mt-1 text-center text-sm font-medium text-ink">{label}</figcaption>
    </figure>
  );
}

const STEPS: { title: string; body: (h: Facts) => string }[] = [
  {
    title: "Saved evidence",
    body: (f) =>
      `${f.cases ?? "Every"} real reports' research (every web page found, every data lookup) is saved, so each run sees exactly the same evidence.`,
  },
  {
    title: "The real pipeline",
    body: () =>
      "The production agents run on it with the production models: planner, researchers, scorers and writer, on a replayed web.",
  },
  {
    title: "Cited claims",
    body: () => "The writer makes a few dozen claims a report, each citing the passages it relies on.",
  },
  {
    title: "Two-model fact-check",
    body: () =>
      "Every claim is checked against its passages, then again by a stronger model; what isn't backed is corrected once or removed.",
  },
  {
    title: "An independent judge",
    body: (f) =>
      `A model no checker uses${f.judge ? ` (${f.judge})` : ""} rules on every final claim, and counts how many key facts the report states.`,
  },
  {
    title: "Noise, then effects",
    body: () =>
      "Three runs a change, compared with the release before by a significance test; a change of judge or cases starts a new series.",
  },
];

type Facts = { cases: number | null; judge: string | null };

function RunFlow({ facts }: { facts: Facts }) {
  return (
    <ol className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
      {STEPS.map((s, i) => (
        <li key={s.title} className="relative rounded-2xl border border-line bg-surface p-4">
          <span className="tabular inline-flex size-7 items-center justify-center rounded-full bg-accent/15 text-sm font-semibold text-accent-ink">
            {i + 1}
          </span>
          <h4 className="mt-2 font-medium text-ink">{s.title}</h4>
          <p className="mt-1 text-sm text-ink-2 text-pretty">{s.body(facts)}</p>
        </li>
      ))}
    </ol>
  );
}

/** Before and after as two bars on one scale, for a share (a "pct" measure). */
function BeforeAfter({ m }: { m: ExperimentMeasure }) {
  if (m.unit !== "pct" || m.before == null) return null;
  const bar = (v: number, cls: string, label: string) => (
    <div className="flex items-center gap-2">
      <span className="w-12 shrink-0 text-xs text-ink-2">{label}</span>
      <span className="h-2.5 flex-1 rounded-full bg-surface-2">
        <span className={`block h-full rounded-full ${cls}`} style={{ width: `${Math.max(0, Math.min(1, v)) * 100}%` }} />
      </span>
      <span className="tabular w-14 shrink-0 text-right text-xs text-ink">{pct(v)}</span>
    </div>
  );
  return (
    <div className="mt-2 space-y-1" aria-hidden>
      {bar(m.before, "bg-ink-2/50", "before")}
      {bar(m.after, "bg-accent", "after")}
    </div>
  );
}

function Effect({ m }: { m: ExperimentMeasure }) {
  const t = measureText(m);
  return (
    <li className="rounded-xl border border-line p-3">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <span className="text-sm font-medium text-ink">{m.metric}</span>
        <span className="tabular text-sm text-ink">
          {t.value}
          {t.p && <span className="ml-1 text-ink-2">({t.p})</span>}
        </span>
      </div>
      <BeforeAfter m={m} />
      {t.p && (
        <span
          className={`mt-2 inline-block rounded-full px-2 py-0.5 text-xs font-medium ${
            t.significant ? "bg-accent/15 text-accent-ink" : "bg-surface-2 text-ink-2"
          }`}
        >
          {t.significant ? "A real effect: beyond run-to-run noise" : "Within noise: can't be told from chance"}
        </span>
      )}
    </li>
  );
}

function ExperimentStory({ e }: { e: Experiment }) {
  return (
    <article className="rounded-2xl border border-line bg-surface p-5">
      <p className="text-xs font-medium uppercase tracking-wide text-ink-2">
        Experiment {e.id}
        {e.release ? ` · ${e.release}` : ""} · {e.decision}
      </p>
      <h4 className="mt-1 font-semibold text-ink">{e.title}</h4>
      <dl className="mt-3 grid gap-3 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs font-medium text-ink-2">What I saw</dt>
          <dd className="mt-0.5 text-ink text-pretty">{e.observed}</dd>
        </div>
        <div>
          <dt className="text-xs font-medium text-ink-2">What I changed</dt>
          <dd className="mt-0.5 text-ink text-pretty">{e.change}</dd>
        </div>
      </dl>
      {e.measures.length > 0 && (
        <ul className="mt-4 grid gap-2 sm:grid-cols-2">
          {e.measures.map((m) => (
            <Effect key={m.metric} m={m} />
          ))}
        </ul>
      )}
      {e.lesson && <p className="mt-3 text-sm text-ink-2 text-pretty">Lesson: {e.lesson}</p>}
    </article>
  );
}

const NEXT = [
  {
    title: "A human check on the judge",
    body: "200 claims labelled by a person who can't see any model's verdict; the judge and the checkers are scored against them with Cohen's kappa and a bootstrap interval.",
    status: "Built · agreement not yet measured",
  },
  {
    title: "A trained claim verifier",
    body: "A DeBERTa-v3 cross-encoder fine-tuned on the judge's rulings, split by company, against a zero-shot NLI model and the LLM checker; a flag can put it in the pipeline.",
    status: "Built · results not yet measured",
  },
  {
    title: "Precision's biggest losses",
    body: "Every claim is now recorded with the judge's reason and its section, so the next changes aim at where the points are lost.",
    status: "Waiting on the next eval runs",
  },
];

export function EvalsExplained({ refresh = 0 }: { refresh?: number }) {
  const [h, setH] = useState<EvalHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api.getEvalHistory().then(
      (x) => {
        setH(x);
        setError(null);
      },
      (err: unknown) => setError(err instanceof Error ? err.message : "Couldn't load the eval history."),
    );
  }, [refresh]);

  if (error)
    return (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    );
  if (!h) return <div aria-busy className="h-96 animate-pulse rounded-2xl bg-surface-2" />;

  const latest = h.releases.at(-1);
  const target = h.target?.value ?? TARGET;
  const facts: Facts = { cases: latest?.cases ?? null, judge: latest?.judge ?? null };
  const measured = h.experiments.filter((e) => e.measures.some((m) => m.p != null));
  const real = h.experiments.flatMap((e) => e.measures.filter((m) => m.p != null && m.p < 0.05)).length;
  const noise = h.experiments.flatMap((e) => e.measures.filter((m) => m.p != null && m.p >= 0.05)).length;
  const judges = [...new Set(h.releases.map((r) => r.judge))];

  return (
    <div className="space-y-12">
      <section aria-labelledby="ex-intro">
        <h2 id="ex-intro" className="font-semibold text-ink">
          How Compete Knows Its Reports Are True
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          A report is only as good as its claims. Every change to the agents is tested the way a
          model is: on a fixed benchmark, graded by an independent model, run three times because
          LLM output varies, and kept only if the difference is bigger than that variation. This
          page walks through it, using the project's real results.
        </p>
      </section>

      <section aria-labelledby="ex-stands">
        <h3 id="ex-stands" className="font-semibold text-ink">
          Where It Stands
        </h3>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          {latest
            ? `The latest release measured, ${latest.release}: the mean of ${latest.runs} runs on ${latest.cases} cases, judged by ${latest.judge}.`
            : "No release has been measured yet."}
        </p>
        <div className="mt-4 grid items-center gap-6 rounded-2xl border border-line bg-surface p-6 md:grid-cols-[auto_1fr]">
          <TargetRing value={latest?.precision.mean ?? null} target={target} label="Judged precision" />
          <dl className="grid gap-4 sm:grid-cols-3">
            <div>
              <dt className="text-xs font-medium text-ink-2">Judged precision</dt>
              <dd className="tabular text-2xl font-semibold text-ink">{pct(latest?.precision.mean)}</dd>
              <dd className="mt-1 text-xs text-ink-2 text-pretty">
                Of the claims a reader sees, the share the independent judge finds backed by the
                sources they cite. The number the project is working to raise.
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-ink-2">Backed as written</dt>
              <dd className="tabular text-2xl font-semibold text-ink">{pct(latest?.backed_as_written.mean)}</dd>
              <dd className="mt-1 text-xs text-ink-2 text-pretty">
                The writer's claims the pipeline's own fact-check accepts unchanged, before any
                repair: how good the first draft is.
              </dd>
            </div>
            <div>
              <dt className="text-xs font-medium text-ink-2">Recall</dt>
              <dd className="tabular text-2xl font-semibold text-ink">{pct(latest?.recall.mean)}</dd>
              <dd className="mt-1 text-xs text-ink-2 text-pretty">
                Of the key facts the judge picks from a case's pages, the share the report states.
                Low by design (a report summarises), it's a guard: precision can't be bought by
                saying less.
              </dd>
            </div>
          </dl>
        </div>
      </section>

      <section aria-labelledby="ex-run">
        <h3 id="ex-run" className="font-semibold text-ink">
          What Happens in One Eval Run
        </h3>
        <p className="mt-1 mb-4 max-w-3xl text-sm text-ink-2 text-pretty">
          The benchmark replays real research through the real pipeline, so the only thing that
          differs between two runs is the change being tested, or chance.
        </p>
        <RunFlow facts={facts} />
      </section>

      <section aria-labelledby="ex-over-time">
        <h3 id="ex-over-time" className="font-semibold text-ink">
          Precision Over Time
        </h3>
        <p className="mt-1 mb-4 max-w-3xl text-sm text-ink-2 text-pretty">
          Every run, release by release, against the {pct(target, 0)} target. Its judge changed{" "}
          {judges.length > 1 ? `${judges.length - 1} time${judges.length > 2 ? "s" : ""}` : "never"} (
          {judges.join(", then ")}): a stricter judge lowers the number without the reports
          changing, so each judge's runs are their own series and never compared across.
        </p>
        <div className="rounded-2xl border border-line bg-surface p-4">
          <BenchmarkChart runs={h.runs} />
        </div>
      </section>

      <section aria-labelledby="ex-moved">
        <h3 id="ex-moved" className="font-semibold text-ink">
          What Moved the Numbers, and What Didn't
        </h3>
        <p className="mt-1 mb-4 max-w-3xl text-sm text-ink-2 text-pretty">
          {h.experiments.length} experiments are recorded, whether they helped or not. Of the
          effects measured with a significance test, {real} {real === 1 ? "was" : "were"} beyond
          run-to-run noise (p &lt; 0.05) and {noise} {noise === 1 ? "wasn't" : "weren't"}. The ones
          with a test are below, newest first.
        </p>
        <div className="space-y-4">
          {[...measured].reverse().map((e) => (
            <ExperimentStory key={e.id} e={e} />
          ))}
        </div>
      </section>

      <section aria-labelledby="ex-read">
        <h3 id="ex-read" className="font-semibold text-ink">
          Every Number, Defined
        </h3>
        <div className="mt-4">
          <MetricDefinitions />
        </div>
      </section>

      <section aria-labelledby="ex-next">
        <h3 id="ex-next" className="font-semibold text-ink">
          What's Next
        </h3>
        <ul className="mt-4 grid gap-3 md:grid-cols-3">
          {NEXT.map((n) => (
            <li key={n.title} className="rounded-2xl border border-line bg-surface p-4">
              <h4 className="font-medium text-ink">{n.title}</h4>
              <p className="mt-1 text-sm text-ink-2 text-pretty">{n.body}</p>
              <p className="mt-3 text-xs font-medium text-ink-2">{n.status}</p>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
