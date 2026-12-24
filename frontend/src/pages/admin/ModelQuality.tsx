import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "../../api/client";
import type {
  EvalHistory,
  Experiment,
  HistoryRun,
  ReleaseSummary,
} from "../../api/types";
import { formatDate } from "../../lib/format";
import { measureText, TARGET } from "../../lib/evalMetrics";
import { MetricDefinitions } from "./EvalQuality";

const pct = (v: number | null | undefined, places = 1) =>
  v == null ? "–" : `${(v * 100).toFixed(places)}%`;

const day = (iso: string) =>
  new Date(`${iso.slice(0, 10)}T12:00:00Z`).toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
  });

const KIND: Record<Experiment["kind"], string> = {
  cost: "Cost",
  pipeline: "Pipeline",
  "eval-set": "Eval set",
  model: "Model",
  prompt: "Prompt",
  data: "Data",
  harness: "Harness",
  measurement: "Measurement",
};

const DECISION: Record<string, string> = {
  kept: "bg-accent/15 text-accent-ink",
  "new baseline": "bg-surface-2 text-ink",
  "in progress": "bg-warning/15 text-ink",
  "set aside": "bg-surface-2 text-ink-2",
  reverted: "bg-critical/15 text-critical-ink",
};

function Tile({
  label,
  value,
  note,
  children,
}: {
  label: string;
  value: string;
  note?: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="rounded-2xl border border-line bg-surface p-4">
      <dt className="text-xs font-medium text-ink-2">{label}</dt>
      <dd className="tabular mt-1 text-2xl font-semibold text-ink">{value}</dd>
      {children}
      {note && (
        <dd className="mt-1 text-xs text-ink-2 text-pretty">{note}</dd>
      )}
    </div>
  );
}

const SERIES = [
  {
    key: "precision",
    label: "Judged precision",
    dot: "fill-accent",
    line: "stroke-accent",
  },
  {
    key: "backed_as_written",
    label: "Backed as written",
    dot: "fill-ink-2",
    line: "stroke-ink-2",
  },
] as const;

/**
 * Every eval run, in order: judged precision and backed as written, the 90% target, and where
 * the judge changed (precision before and after a change of judge isn't comparable). Runs that
 * don't count among a release's figures (a development run, a small early set, set aside) are
 * hollow. Hover or focus a run for its details; the same numbers are a table for screen readers.
 */
export function BenchmarkChart({ runs }: { runs: HistoryRun[] }) {
  const plotted = runs.filter(
    (r) => r.precision != null || r.backed_as_written != null,
  );
  const [active, setActive] = useState<number | null>(null);
  if (plotted.length === 0)
    return <p className="py-8 text-center text-sm text-ink-2">No runs yet.</p>;
  const width = 640;
  const height = 200;
  const top = 10;
  const floor = 0.7;
  const y = (v: number) =>
    top + (1 - (Math.max(v, floor) - floor) / (1 - floor)) * (height - top);
  const step = width / plotted.length;
  const x = (i: number) => i * step + step / 2;
  const judge = (r: HistoryRun) =>
    r.models?.judge ?? r.models?.default ?? "gpt-6-luna";
  const changes = plotted.flatMap((r, i) =>
    i > 0 && judge(r) !== judge(plotted[i - 1]!) ? [{ i, judge: judge(r) }] : [],
  );
  const shown = active === null ? null : plotted[active];
  return (
    <figure className="relative" onMouseLeave={() => setActive(null)}>
      <ul className="mb-2 flex flex-wrap gap-4 text-xs text-ink-2">
        {SERIES.map((s) => (
          <li key={s.key} className="flex items-center gap-1.5">
            <svg width="10" height="10" aria-hidden>
              <circle cx="5" cy="5" r="4" className={s.dot} />
            </svg>
            {s.label}
          </li>
        ))}
        <li className="flex items-center gap-1.5">
          <svg width="18" height="10" aria-hidden>
            <line
              x1="0"
              x2="18"
              y1="5"
              y2="5"
              className="stroke-critical"
              strokeWidth="1.5"
              strokeDasharray="4 3"
            />
          </svg>
          90% target
        </li>
        <li className="flex items-center gap-1.5">
          <svg width="10" height="10" aria-hidden>
            <circle
              cx="5"
              cy="5"
              r="3.5"
              className="fill-surface stroke-ink-2"
              strokeWidth="1.5"
            />
          </svg>
          Not a release's figures (few cases, development, set aside)
        </li>
      </ul>
      <svg
        viewBox={`-34 0 ${width + 34} ${height + 34}`}
        className="w-full"
        role="group"
        aria-label="Every eval run: judged precision and backed as written, with the 90% target"
      >
        {[0.7, 0.8, 0.9, 1].map((g) => (
          <g key={g}>
            <line
              x1={0}
              x2={width}
              y1={y(g)}
              y2={y(g)}
              className={g === TARGET ? "stroke-critical" : "stroke-line"}
              strokeWidth={g === TARGET ? 1.5 : 1}
              strokeDasharray={g === TARGET ? "5 4" : undefined}
            />
            <text
              x={-6}
              y={y(g) + 3}
              textAnchor="end"
              className="fill-ink-3 text-[10px]"
            >
              {Math.round(g * 100)}%
            </text>
          </g>
        ))}
        {changes.map((c) => (
          <g key={c.i}>
            <line
              x1={c.i * step}
              x2={c.i * step}
              y1={top}
              y2={height}
              className="stroke-line-strong"
              strokeWidth={1}
            />
            <text
              x={c.i * step + 4}
              y={height + 14}
              className="fill-ink-2 text-[10px]"
            >
              judge: {c.judge}
            </text>
          </g>
        ))}
        {plotted.map((r, i) => (
          <g
            key={r.at}
            tabIndex={0}
            role="button"
            aria-label={`${formatDate(r.at)}, ${r.release ?? "no release"}, ${r.cases} cases, judge ${judge(r)}: judged precision ${pct(r.precision)}, backed as written ${pct(r.backed_as_written)}${r.comparable ? "" : " (not a release's figures)"}.`}
            onMouseEnter={() => setActive(i)}
            onFocus={() => setActive(i)}
            onBlur={() => setActive(null)}
            className="outline-none"
          >
            <rect
              x={i * step}
              y={0}
              width={step}
              height={height}
              fill="transparent"
            />
            {active === i && (
              <line
                x1={x(i)}
                x2={x(i)}
                y1={top}
                y2={height}
                className="stroke-line-strong"
              />
            )}
            {SERIES.map((s) => {
              const v = r[s.key];
              if (v == null) return null;
              return r.comparable ? (
                <circle
                  key={s.key}
                  cx={x(i)}
                  cy={y(v)}
                  r={active === i ? 6 : 4.5}
                  className={`${s.dot} stroke-surface`}
                  strokeWidth={2}
                />
              ) : (
                <circle
                  key={s.key}
                  cx={x(i)}
                  cy={y(v)}
                  r={active === i ? 5.5 : 4}
                  className={`fill-surface ${s.line}`}
                  strokeWidth={1.5}
                />
              );
            })}
          </g>
        ))}
        <text x={0} y={height + 28} className="fill-ink-3 text-[10px]">
          {day(plotted[0]!.at)}
        </text>
        <text
          x={width}
          y={height + 28}
          textAnchor="end"
          className="fill-ink-3 text-[10px]"
        >
          {day(plotted[plotted.length - 1]!.at)}
        </text>
      </svg>
      {shown && active !== null && (
        <div
          role="status"
          className="pointer-events-none absolute top-8 z-10 w-64 -translate-x-1/2 rounded-xl border border-line bg-surface p-3 text-xs shadow-lg"
          style={{
            left: `${Math.min(80, Math.max(20, ((active + 0.5) / plotted.length) * 100))}%`,
          }}
        >
          <p className="font-medium text-ink">
            {formatDate(shown.at)} · {shown.release ?? "no release"}
          </p>
          <p className="mt-0.5 text-ink-2">
            {shown.subset
              ? `${shown.cases} of ${shown.set_size ?? "?"} cases (development)`
              : `${shown.cases} cases`}{" "}
            · judge {judge(shown)}
          </p>
          <dl className="mt-2 space-y-0.5">
            {SERIES.map((s) => (
              <div key={s.key} className="flex justify-between gap-2">
                <dt className="text-ink-2">{s.label}</dt>
                <dd className="tabular font-medium text-ink">
                  {pct(shown[s.key])}
                </dd>
              </div>
            ))}
          </dl>
          {shown.note && (
            <p className="mt-2 text-ink-2 text-pretty">{shown.note}</p>
          )}
        </div>
      )}
      <table className="sr-only">
        <caption>Every eval run</caption>
        <thead>
          <tr>
            <th>Run</th>
            <th>Release</th>
            <th>Judged precision</th>
            <th>Backed as written</th>
          </tr>
        </thead>
        <tbody>
          {plotted.map((r) => (
            <tr key={r.at}>
              <th scope="row">{formatDate(r.at)}</th>
              <td>{r.release ?? "–"}</td>
              <td>{pct(r.precision)}</td>
              <td>{pct(r.backed_as_written)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

function spread(s: ReleaseSummary["precision"]) {
  if (s.mean == null) return "–";
  return s.min != null && s.max != null && s.min !== s.max
    ? `${pct(s.mean)} (${pct(s.min)} to ${pct(s.max)})`
    : pct(s.mean);
}

function ReleaseTable({ releases }: { releases: ReleaseSummary[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[44rem] text-sm">
        <thead>
          <tr className="text-left text-xs text-ink-2">
            {[
              "Release",
              "Date",
              "Cases",
              "Judge",
              "Runs",
              "Backed as written",
              "Judged precision",
              "To 90%",
              "Recall",
            ].map((h) => (
              <th key={h} className="py-1.5 pr-3 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {releases.map((g, i) => {
            const before = releases[i - 1];
            const newSeries =
              before && (before.judge !== g.judge || before.cases !== g.cases);
            const gap = g.precision.mean == null ? null : TARGET - g.precision.mean;
            return (
              <tr
                key={`${g.release}${g.judge}${g.cases}`}
                className={`border-t ${newSeries ? "border-line-strong" : "border-line"}`}
              >
                <th scope="row" className="py-1.5 pr-3 text-left font-medium text-ink">
                  {g.release}
                  {newSeries && (
                    <span className="ml-1.5 rounded-full bg-surface-2 px-1.5 py-0.5 text-[0.65rem] font-normal text-ink-2">
                      new series
                    </span>
                  )}
                </th>
                <td className="py-1.5 pr-3 text-ink-2">{day(g.date)}</td>
                <td className="tabular py-1.5 pr-3">{g.cases}</td>
                <td className="py-1.5 pr-3 text-ink-2">{g.judge}</td>
                <td className="tabular py-1.5 pr-3">{g.runs}</td>
                <td className="tabular py-1.5 pr-3">{spread(g.backed_as_written)}</td>
                <td className="tabular py-1.5 pr-3 font-medium">{spread(g.precision)}</td>
                <td className="tabular py-1.5 pr-3">
                  {gap == null ? "–" : gap <= 0 ? "reached" : `${(gap * 100).toFixed(1)} pts`}
                </td>
                <td className="tabular py-1.5 pr-3">{pct(g.recall.mean)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function ExperimentCard({ e }: { e: Experiment }) {
  return (
    <li className="relative rounded-2xl border border-line bg-surface p-4 sm:p-5">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="tabular font-semibold text-ink-2">#{e.id}</span>
        <span className="text-ink-2">
          {day(e.date)}
          {e.release ? ` · ${e.release}` : ""}
        </span>
        <span className="rounded-full border border-line px-2 py-0.5 text-ink-2">
          {KIND[e.kind] ?? e.kind}
        </span>
        <span
          className={`rounded-full px-2 py-0.5 font-medium ${DECISION[e.decision] ?? "bg-surface-2 text-ink"}`}
        >
          {e.decision}
        </span>
      </div>
      <h3 className="mt-2 font-semibold text-ink">{e.title}</h3>
      <dl className="mt-2 grid gap-2 text-sm sm:grid-cols-2">
        <div>
          <dt className="text-xs font-medium text-ink-3">What I saw</dt>
          <dd className="text-ink-2 text-pretty">{e.observed}</dd>
        </div>
        <div>
          <dt className="text-xs font-medium text-ink-3">What I changed</dt>
          <dd className="text-ink-2 text-pretty">{e.change}</dd>
        </div>
      </dl>
      {e.measures.length > 0 && (
        <ul className="mt-3 space-y-1 border-t border-line pt-3 text-sm">
          {e.measures.map((m) => {
            const t = measureText(m);
            return (
              <li
                key={m.metric}
                className="flex flex-wrap items-baseline justify-between gap-x-3"
              >
                <span className="text-ink-2">{m.metric}</span>
                <span className="tabular text-ink">
                  <span className={t.significant ? "font-semibold" : ""}>
                    {t.value}
                  </span>
                  {t.p && (
                    <span
                      className={`ml-2 text-xs ${t.significant ? "text-accent-ink" : "text-ink-3"}`}
                    >
                      {t.p}
                      {t.significant ? " · beyond noise" : " · within noise"}
                    </span>
                  )}
                </span>
              </li>
            );
          })}
        </ul>
      )}
      {e.lesson && (
        <p className="mt-3 text-sm text-ink text-pretty">
          <span className="font-medium">Lesson: </span>
          {e.lesson}
        </p>
      )}
    </li>
  );
}

const KINDS: ("all" | Experiment["kind"])[] = [
  "all",
  "pipeline",
  "prompt",
  "model",
  "eval-set",
  "measurement",
  "cost",
  "data",
  "harness",
];

/**
 * Admin → Model quality: how report quality is measured and how it moved. The benchmark over
 * time (every eval run, the repo's history and the server's newer runs), each release's figures
 * against the 90% target, and every experiment, kept or not, with what it measured
 * (backend/evals/history/experiments.json, the same record the README and docs/RESULTS.md show).
 */
export function ModelQuality({ refresh = 0 }: { refresh?: number }) {
  const [h, setH] = useState<EvalHistory | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [kind, setKind] = useState<(typeof KINDS)[number]>("all");
  useEffect(() => {
    api.getEvalHistory().then(
      (x) => {
        setH(x);
        setError(null);
      },
      (err: unknown) =>
        setError(err instanceof Error ? err.message : "Couldn't load the history."),
    );
  }, [refresh]);

  if (error)
    return (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    );
  if (!h)
    return <div aria-busy className="h-96 animate-pulse rounded-2xl bg-surface-2" />;

  const latest = h.releases.at(-1);
  const precision = latest?.precision.mean ?? null;
  const gap = precision == null ? null : TARGET - precision;
  const kept = h.experiments.filter((e) => e.decision === "kept").length;
  const significant = h.experiments.flatMap((e) =>
    e.measures.filter((m) => m.p != null && m.p < 0.05),
  ).length;
  const shown = [...h.experiments]
    .reverse()
    .filter((e) => kind === "all" || e.kind === kind);
  const present = new Set(h.experiments.map((e) => e.kind));

  return (
    <div className="space-y-12">
      <section aria-labelledby="mq-goal">
        <h2 id="mq-goal" className="font-semibold text-ink">
          The Goal and Where It Stands
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          Report quality is treated as an ML problem: a fixed benchmark of real
          reports' evidence, an independent model as the grader, error analysis
          before each change, three runs and a significance test after it, and
          every run and experiment kept, including the ones that didn't help.{" "}
          {h.target?.why}
        </p>
        <dl className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Tile
            label="Judged precision, latest release"
            value={pct(precision)}
            note={
              latest
                ? `${latest.release}, ${latest.runs} runs on ${latest.cases} cases, judged by ${latest.judge}`
                : undefined
            }
          >
            {precision != null && (
              <dd className="mt-2" aria-hidden>
                <div className="relative h-1.5 rounded-full bg-line">
                  <div
                    className="h-full rounded-full bg-accent"
                    style={{ width: `${Math.min(1, precision) * 100}%` }}
                  />
                  <div
                    className="absolute -top-1 h-3.5 w-0.5 bg-critical"
                    style={{ left: `${TARGET * 100}%` }}
                  />
                </div>
              </dd>
            )}
          </Tile>
          <Tile
            label="To the 90% target"
            value={gap == null ? "–" : gap <= 0 ? "Reached" : `${(gap * 100).toFixed(1)} pts`}
            note="Without saying less: recall and claims a run mustn't fall beyond noise."
          />
          <Tile
            label="Experiments recorded"
            value={String(h.experiments.length)}
            note={`${kept} kept; ${significant} effects beyond run-to-run noise (p < 0.05)`}
          />
          <Tile
            label="Eval runs recorded"
            value={String(h.runs.length)}
            note={`${h.releases.length} releases benchmarked; every run kept, failed ones too`}
          />
        </dl>
      </section>

      <section aria-labelledby="mq-chart">
        <h2 id="mq-chart" className="font-semibold text-ink">
          The Benchmark Over Time
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          Every eval run, oldest first. Judged precision is the share of a
          report's final claims an independent model finds supported by the
          passages they cite; backed as written is the share the pipeline's
          own fact-checker accepts unchanged. A vertical line marks a new judge:
          precision either side of it was measured by different models, so a
          step there is the ruler changing, not the reports. Hover or focus a
          run for its details.
        </p>
        <div className="mt-4 rounded-2xl border border-line bg-surface p-4">
          <BenchmarkChart runs={h.runs} />
        </div>
      </section>

      <section aria-labelledby="mq-releases">
        <h2 id="mq-releases" className="font-semibold text-ink">
          Each Release on the Benchmark
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          Each release's runs on one judge and one case set: the mean, and the
          range across runs (what a change has to beat to be more than noise).
          A new judge or case set starts a new series, which is compared only
          with itself.
        </p>
        <div className="mt-4">
          <ReleaseTable releases={h.releases} />
        </div>
      </section>

      <section aria-labelledby="mq-experiments">
        <h2 id="mq-experiments" className="font-semibold text-ink">
          Every Experiment, Kept or Not
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          Newest first: what I saw, what I changed, what the evals measured and
          what I decided. A p-value is Welch's t-test on 3 runs against the
          release before; "beyond noise" means p &lt; 0.05. Changes to the
          pipeline, the prompts, the models, the eval set and the measurements
          themselves are all here, so a gain can be traced to its cause.
        </p>
        <div
          role="group"
          aria-label="Show experiments of a kind"
          className="mt-4 flex flex-wrap gap-1.5"
        >
          {KINDS.filter((k) => k === "all" || present.has(k)).map((k) => (
            <button
              key={k}
              type="button"
              aria-pressed={kind === k}
              onClick={() => setKind(k)}
              className={`rounded-full border px-3 py-1 text-xs transition ${
                kind === k
                  ? "border-ink bg-ink text-plane"
                  : "border-line text-ink-2 hover:border-line-strong hover:text-ink"
              }`}
            >
              {k === "all" ? "All" : KIND[k]}
            </button>
          ))}
        </div>
        <ol className="mt-4 space-y-3">
          {shown.map((e) => (
            <ExperimentCard key={e.id} e={e} />
          ))}
        </ol>
      </section>

      <section aria-labelledby="mq-method">
        <h2 id="mq-method" className="font-semibold text-ink">
          How It's Measured
        </h2>
        <ul className="mt-2 max-w-3xl list-disc space-y-1.5 pl-5 text-sm text-ink-2 text-pretty">
          <li>
            <span className="font-medium text-ink">A replayable benchmark.</span>{" "}
            Real reports' evidence (the pages found, the structured lookups),
            saved and replayed through the live pipeline, so runs differ only
            by the change and the model's sampling.
          </li>
          <li>
            <span className="font-medium text-ink">An independent judge.</span>{" "}
            A model no fact-checker uses reads every final claim against its
            passages, and picks the facts that matter from each case's pages to
            measure recall.
          </li>
          <li>
            <span className="font-medium text-ink">The checker as a classifier.</span>{" "}
            The fact-checker's verdicts are graded against the judge's: a
            confusion matrix, accuracy, precision, recall and F1. Its recall is
            the lever on report precision.
          </li>
          <li>
            <span className="font-medium text-ink">Noise first, then effects.</span>{" "}
            3 runs a change, Welch's t-test against the release before; a run
            fails if a figure falls 10 points below the baseline.
          </li>
          <li>
            <span className="font-medium text-ink">Develop, then confirm.</span>{" "}
            Ideas are tried on a development set of a few cases (compared with
            the baseline's figures for the same cases) and count only once
            confirmed on every case.
          </li>
          <li>
            <span className="font-medium text-ink">Production follows.</span>{" "}
            Every live report is re-judged afterwards; it's charted on{" "}
            <Link to="/account/admin/performance" className="text-accent-ink hover:underline">
              Performance
            </Link>{" "}
            against the eval baseline.
          </li>
        </ul>
        <div className="mt-4">
          <MetricDefinitions />
        </div>
      </section>
    </div>
  );
}
