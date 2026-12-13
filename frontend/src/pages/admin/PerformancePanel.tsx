import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "../../api/client";
import { ApiError } from "../../api/client";
import type {
  Distribution,
  EvalCase,
  EvalRun,
  Metrics,
  SignalsMetrics,
} from "../../api/types";
import { Refresh } from "../../components/icons";
import { formatDate } from "../../lib/format";
import { EvalQuality } from "./EvalQuality";

const pct = (part: number, whole: number) =>
  whole ? `${Math.round((part / whole) * 100)}%` : "n/a";
const share = (v: number | null | undefined) =>
  v === null || v === undefined ? "n/a" : `${Math.round(v * 100)}%`;
const num = (v: number | null | undefined, digits = 0) =>
  v === null || v === undefined
    ? "n/a"
    : v.toLocaleString("en-US", { maximumFractionDigits: digits });

function Stat({
  label,
  value,
  note,
}: {
  label: string;
  value: string;
  note?: string;
}) {
  return (
    <div className="rounded-2xl border border-line bg-surface p-4">
      <dt className="text-xs text-ink-2">{label}</dt>
      <dd className="mt-1 text-2xl font-semibold tracking-tight text-ink tabular">
        {value}
      </dd>
      {note && <dd className="mt-0.5 text-xs text-ink-3">{note}</dd>}
    </div>
  );
}

const spread = (d: Distribution, unit = "") =>
  `median ${num(d.median, 1)}${unit} · slowest 5% ${num(d.p95, 1)}${unit}`;

/** Reports a day: one bar each, with the numbers as a table for screen readers. */
function PerDay({ days }: { days: [string, number][] }) {
  const most = Math.max(1, ...days.map(([, n]) => n));
  const width = 600;
  const height = 120;
  const bar = width / days.length;
  return (
    <figure>
      <svg
        viewBox={`0 0 ${width} ${height + 18}`}
        className="w-full"
        role="img"
        aria-label="Reports a day, last 30 days"
      >
        {days.map(([day, n], i) => {
          const h = (n / most) * height;
          return (
            <g key={day}>
              <title>{`${day}: ${n} report${n === 1 ? "" : "s"}`}</title>
              <rect
                x={i * bar + 1}
                y={0}
                width={bar - 2}
                height={height}
                fill="transparent"
              />
              {n > 0 && (
                <rect
                  x={i * bar + 1}
                  y={height - h}
                  width={bar - 2}
                  height={h}
                  rx={2}
                  className="fill-accent"
                />
              )}
            </g>
          );
        })}
        <line
          x1={0}
          x2={width}
          y1={height}
          y2={height}
          className="stroke-line"
        />
        <text x={0} y={height + 14} className="fill-ink-3 text-[10px]">
          {days[0]?.[0]}
        </text>
        <text
          x={width}
          y={height + 14}
          textAnchor="end"
          className="fill-ink-3 text-[10px]"
        >
          {days.at(-1)?.[0]}
        </text>
      </svg>
      <table className="sr-only">
        <caption>Reports a day</caption>
        <tbody>
          {days.map(([d, n]) => (
            <tr key={d}>
              <th scope="row">{d}</th>
              <td>{n}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

/**
 * Judged precision a day: a line (broken on days nothing was judged), a dot a day, and the
 * eval baseline as a dashed line. The numbers are also a table for screen readers.
 */
function PrecisionLine({
  days,
  baseline,
}: {
  days: [string, number | null, number][];
  baseline: number | null;
}) {
  const width = 600;
  const height = 140;
  const top = 8;
  const values = days.flatMap(([, p]) => (p === null ? [] : [p]));
  const floor = Math.min(0.5, ...values, baseline ?? 1);
  const y = (v: number) =>
    top + (1 - (v - floor) / (1 - floor)) * (height - top);
  const step = width / days.length;
  const x = (i: number) => i * step + step / 2;
  const runs: string[] = [];
  let run = "";
  days.forEach(([, p], i) => {
    if (p === null) {
      if (run) runs.push(run);
      run = "";
    } else run += `${run ? "L" : "M"}${x(i)},${y(p)}`;
  });
  if (run) runs.push(run);
  const grid = [floor, (floor + 1) / 2, 1];
  const [active, setActive] = useState<number | null>(null);
  const shown = active === null ? null : days[active];
  return (
    <figure className="relative" onMouseLeave={() => setActive(null)}>
      <svg
        viewBox={`-34 0 ${width + 34} ${height + 18}`}
        className="w-full"
        role="group"
        aria-label="Judged precision a day, last 30 days"
      >
        {grid.map((g) => (
          <g key={g}>
            <line
              x1={0}
              x2={width}
              y1={y(g)}
              y2={y(g)}
              className="stroke-line"
              strokeWidth={1}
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
        {baseline !== null && (
          <g>
            <line
              x1={0}
              x2={width}
              y1={y(baseline)}
              y2={y(baseline)}
              className="stroke-ink-3"
              strokeWidth={1.5}
              strokeDasharray="5 4"
            />
            <text
              x={width - 4}
              y={y(baseline) - 5}
              textAnchor="end"
              className="fill-ink-2 text-[10px]"
            >
              eval baseline {Math.round(baseline * 100)}%
            </text>
          </g>
        )}
        {runs.map((d) => (
          <path
            key={d}
            d={d}
            fill="none"
            className="stroke-accent"
            strokeWidth={2}
            strokeLinejoin="round"
          />
        ))}
        {days.map(([day, p, n], i) => (
          // the whole day's column is the hover target, bigger than the dot; focusable by keyboard
          <g
            key={day}
            tabIndex={p === null ? -1 : 0}
            role={p === null ? undefined : "button"}
            aria-label={p === null ? undefined : dotLabel(day, p, n, baseline)}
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
                strokeWidth={1}
              />
            )}
            {p !== null && (
              <circle
                cx={x(i)}
                cy={y(p)}
                r={active === i ? 6 : 4}
                className="fill-accent stroke-surface"
                strokeWidth={2}
              />
            )}
          </g>
        ))}
        <text x={0} y={height + 14} className="fill-ink-3 text-[10px]">
          {days[0]?.[0]}
        </text>
        <text
          x={width}
          y={height + 14}
          textAnchor="end"
          className="fill-ink-3 text-[10px]"
        >
          {days.at(-1)?.[0]}
        </text>
      </svg>
      {shown && active !== null && (
        <PrecisionTip
          day={shown[0]}
          precision={shown[1]}
          reports={shown[2]}
          baseline={baseline}
          left={((active + 0.5) / days.length) * 100}
        />
      )}
      <table className="sr-only">
        <caption>Judged precision a day</caption>
        <tbody>
          {days.map(([d, p, n]) => (
            <tr key={d}>
              <th scope="row">{d}</th>
              <td>{share(p)}</td>
              <td>{n} reports</td>
            </tr>
          ))}
        </tbody>
      </table>
    </figure>
  );
}

/** What a dot on the judged-precision chart is, for screen readers. */
function dotLabel(
  day: string,
  p: number,
  reports: number,
  baseline: number | null,
): string {
  const vs =
    baseline === null ? "" : `, ${versus(p, baseline)} the eval baseline`;
  return `${formatDate(day)}: an independent judge found ${share(p)} of the claims it checked backed by their sources, across ${reports} report${reports === 1 ? "" : "s"}${vs}.`;
}

function versus(p: number, baseline: number): string {
  const points = Math.round((p - baseline) * 100);
  return points === 0
    ? "level with"
    : `${Math.abs(points)} points ${points > 0 ? "above" : "below"}`;
}

/** The tooltip over a day on the judged-precision chart: that day's figures, and what a dot means. */
function PrecisionTip({
  day,
  precision,
  reports,
  baseline,
  left,
}: {
  day: string;
  precision: number | null;
  reports: number;
  baseline: number | null;
  left: number;
}) {
  // kept inside the chart: anchored left near the start, right near the end, centred between
  const anchor =
    left < 20
      ? "translate-x-0"
      : left > 80
        ? "-translate-x-full"
        : "-translate-x-1/2";
  return (
    <div
      role="tooltip"
      className={`pointer-events-none absolute top-0 z-10 w-64 rounded-lg border border-line bg-surface p-3 text-xs leading-snug shadow-lg ${anchor}`}
      style={{ left: `${left}%` }}
    >
      <p className="font-semibold text-ink">{formatDate(day)}</p>
      {precision === null ? (
        <p className="mt-1 text-ink-2">
          Nothing was judged this day: no new reports were made.
        </p>
      ) : (
        <>
          <p className="mt-1 text-ink">
            <span className="tabular text-base font-semibold">
              {share(precision)}
            </span>{" "}
            of judged claims backed by their sources
          </p>
          <p className="mt-0.5 text-ink-2">
            {reports} report{reports === 1 ? "" : "s"} judged
            {baseline !== null && (
              <>
                {" "}
                · {versus(precision, baseline)} the eval baseline (
                {share(baseline)})
              </>
            )}
          </p>
        </>
      )}
      <p className="mt-2 border-t border-line pt-2 text-ink-2">
        Each dot is one day. After every new report, an independent judge model
        re-reads up to 15 of its cited claims against the passages they cite;
        the dot is the share it found backed. The dashed line is the eval
        baseline: well below it means that day's reports may be getting worse.
      </p>
    </div>
  );
}

/**
 * Under the judged-precision chart: what the dots and the dashed baseline are, how each is
 * measured, and how to read one against the other.
 */
function BaselineExplainer({ metrics }: { metrics: Metrics }) {
  const b = metrics.eval_baseline;
  const cases = metrics.evals[0]?.results.length;
  const source =
    b?.source === "server"
      ? (b.runs ?? 1) > 1
        ? `the mean of ${b.runs} eval runs accepted here`
        : "one eval run accepted here"
      : "the baseline committed with the code (backend/evals/baseline.json)";
  return (
    <details className="mt-4 border-t border-line pt-3 text-sm text-ink-2">
      <summary className="cursor-pointer font-medium text-ink">
        How to read this chart
      </summary>
      <dl className="mt-3 grid gap-4 sm:grid-cols-2">
        <div>
          <dt className="font-medium text-ink">The dots: live reports</dt>
          <dd className="mt-1 text-pretty">
            One dot a day. After every new report, an independent judge (a
            different model from the ones that write and fact-check reports)
            re-reads up to 15 of its cited claims against the source passages
            they cite, and rules each backed or not. A day&apos;s dot is the
            share of all the claims judged that day that were backed. Days with
            no new reports have no dot.
          </dd>
        </div>
        <div>
          <dt className="font-medium text-ink">
            The dashed line: the eval baseline
          </dt>
          <dd className="mt-1 text-pretty">
            The quality the report pipeline is expected to reach, measured under
            controlled conditions. The report evals run the real pipeline on
            {cases ? ` ${cases}` : ""} saved cases: real reports&apos; evidence,
            replayed, so every run sees exactly the same pages. The same judge
            then reads every claim against its sources. The baseline is {source}
            {b?.precision != null
              ? `: ${share(b.precision)} of claims backed`
              : ""}
            . It only changes when you accept new runs, under Report Quality
            Evals below.
          </dd>
        </div>
        <div>
          <dt className="font-medium text-ink">
            Reading one against the other
          </dt>
          <dd className="mt-1 text-pretty">
            The baseline answers &ldquo;how good should reports be?&rdquo;; the
            dots answer &ldquo;how good were today&apos;s?&rdquo;. A day more
            than 10 points under the baseline is flagged, the same margin that
            fails an eval run. A day near or above it is normal.
          </dd>
        </div>
        <div>
          <dt className="font-medium text-ink">Why the two can differ</dt>
          <dd className="mt-1 text-pretty">
            Live reports research new companies on today&apos;s web, while the
            evals replay fixed evidence. With only a few reports a day, one
            report can move a dot by several points, so read the trend, not a
            single day. And a change of judge model changes the numbers without
            any change in quality, so accept a new baseline after changing it.
          </dd>
        </div>
      </dl>
    </details>
  );
}

function EvalTable({ run }: { run: EvalRun }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[40rem] text-sm">
        <thead>
          <tr className="text-left text-xs text-ink-2">
            {[
              "Case",
              "Rivals",
              "Claims",
              "Uncited",
              "Backed as written",
              "Corrected",
              "Removed",
              "Precision (judged)",
              "Recall (facts)",
              "Lookups (not saved)",
              "Seconds",
            ].map((h) => (
              <th key={h} className="py-1.5 pr-3 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {run.results.map((r) => (
            <tr key={r.case} className="border-t border-line">
              <th
                scope="row"
                className="py-1.5 pr-3 text-left font-medium text-ink"
              >
                {r.case}
                {!r.ok && (
                  <span className="ml-2 text-xs font-normal text-critical-ink">
                    failed{r.error ? `: ${r.error}` : ""}
                  </span>
                )}
              </th>
              <td className="tabular py-1.5 pr-3">{r.rivals}</td>
              <td className="tabular py-1.5 pr-3">{r.claims}</td>
              <td className="tabular py-1.5 pr-3">{r.uncited}</td>
              <td className="tabular py-1.5 pr-3">
                {share(r.backed_as_written)}
              </td>
              <td className="tabular py-1.5 pr-3">{r.corrected}</td>
              <td className="tabular py-1.5 pr-3">{r.removed}</td>
              <td className="tabular py-1.5 pr-3">
                {share(r.precision)}{" "}
                <span className="text-ink-3">({r.judged})</span>
              </td>
              <td className="tabular py-1.5 pr-3">
                {share(r.recall)}{" "}
                {r.recall_facts ? (
                  <span className="text-ink-3">({r.recall_facts})</span>
                ) : null}
              </td>
              <td className="tabular py-1.5 pr-3">
                {r.lookups === undefined ? (
                  "n/a"
                ) : (
                  <>
                    {r.lookups}{" "}
                    <span
                      className={
                        r.missed ? "font-medium text-ink" : "text-ink-3"
                      }
                    >
                      ({r.missed ?? 0})
                    </span>
                  </>
                )}
              </td>
              <td className="tabular py-1.5 pr-3">{num(r.seconds)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** The eval set: the repo's cases and the ones added here (backend/app/admin_evals.py). */
function EvalCases() {
  const [cases, setCases] = useState<EvalCase[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api
      .listEvalCases()
      .then(setCases, (err: unknown) =>
        setError(
          err instanceof Error ? err.message : "Couldn't load the eval cases.",
        ),
      );
  }, []);
  useEffect(load, [load]);

  async function remove(name: string) {
    setError(null);
    try {
      await api.removeEvalCase(name);
      load();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Couldn't remove it.");
    }
  }

  if (!cases)
    return error ? (
      <p role="alert" className="mt-3 text-sm text-critical-ink">
        {error}
      </p>
    ) : null;
  return (
    <div className="mt-4">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[36rem] text-sm">
          <caption className="text-left text-xs font-medium text-ink-2">
            Eval set: {cases.length} {cases.length === 1 ? "case" : "cases"}.
            Add one from a version's page in{" "}
            <Link
              to="/admin/history"
              className="text-accent-ink hover:underline"
            >
              Report history
            </Link>
            .
          </caption>
          <thead>
            <tr className="text-left text-xs text-ink-2">
              {["Case", "Sector", "Pages", "Lookups saved", "Where", ""].map(
                (h, i) => (
                  <th key={i} className="py-1.5 pr-3 font-medium">
                    {h}
                  </th>
                ),
              )}
            </tr>
          </thead>
          <tbody>
            {cases.map((c) => (
              <tr key={c.name} className="border-t border-line">
                <th
                  scope="row"
                  className="py-1.5 pr-3 text-left font-medium text-ink"
                >
                  {c.report_id ? (
                    <Link
                      to={`/admin/archive/${c.report_id}`}
                      className="hover:underline"
                    >
                      {c.company}
                    </Link>
                  ) : (
                    c.company
                  )}
                </th>
                <td className="py-1.5 pr-3 text-ink-2">{c.sector}</td>
                <td className="tabular py-1.5 pr-3">{c.pages}</td>
                <td className="tabular py-1.5 pr-3">{c.lookups}</td>
                <td className="py-1.5 pr-3 text-ink-2">
                  {c.where === "server" ? "Added here" : "Repo"}
                </td>
                <td className="py-1.5 text-right">
                  {c.where === "server" && (
                    <button
                      type="button"
                      onClick={() => void remove(c.name)}
                      aria-label={`Remove ${c.company} from the eval set`}
                      className="text-xs font-medium text-ink-2 hover:text-critical-ink"
                    >
                      Remove
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </div>
  );
}

const AVERAGED = 3; // runs vary by up to 10 points on a few cases: the baseline is the mean of the latest 3

const caseSet = (run: EvalRun) =>
  run.results
    .map((r) => r.case)
    .sort()
    .join("|");

/** Set the baseline from the mean of the latest runs (or one run), or go back to the repo's. */
function BaselineControls({
  metrics,
  onChanged,
}: {
  metrics: Metrics;
  onChanged: () => void;
}) {
  const [error, setError] = useState<string | null>(null);
  // only runs on every case make a baseline: a development run on a few is left out
  const full = metrics.evals.filter((run) => !run.subset);
  const latest = full[0];
  const recent = full.slice(0, AVERAGED);
  const fromServer = metrics.eval_baseline?.source === "server";
  const current =
    fromServer && latest && metrics.eval_baseline?.run_at === latest.at;
  const allOk = (runs: EvalRun[]) =>
    runs.every((run) => run.results.every((r) => r.ok));
  const canAverage =
    recent.length === AVERAGED &&
    allOk(recent) &&
    new Set(recent.map(caseSet)).size === 1;
  const usable = latest && allOk([latest]);
  // how many more runs on the latest set of cases before there are 3 to average
  const sameSet = latest
    ? full.findIndex((run) => caseSet(run) !== caseSet(latest))
    : 0;
  const onSet = sameSet === -1 ? full.length : sameSet;

  async function act(call: () => Promise<unknown>) {
    setError(null);
    try {
      await call();
      onChanged();
    } catch (err) {
      setError(
        err instanceof ApiError ? err.message : "Couldn't change the baseline.",
      );
    }
  }
  const button =
    "rounded-full border border-line bg-surface px-3 py-1 text-xs font-medium text-ink-2 transition hover:border-line-strong hover:text-ink";
  return (
    <div className="flex flex-wrap items-center gap-2">
      {current ? (
        <span className="text-xs text-ink-2">
          The baseline is{" "}
          {(metrics.eval_baseline?.runs ?? 1) > 1
            ? `the mean of the ${metrics.eval_baseline?.runs} latest runs`
            : "this run"}
          .
        </span>
      ) : (
        <>
          {canAverage && (
            <button
              type="button"
              className={button}
              onClick={() =>
                void act(() => api.acceptEvalBaseline({ last: AVERAGED }))
              }
            >
              Set the baseline from the last {AVERAGED} runs
            </button>
          )}
          {!canAverage && latest && onSet < AVERAGED && (
            <span className="text-xs text-ink-2">
              Run the evals {AVERAGED - onSet} more{" "}
              {AVERAGED - onSet === 1 ? "time" : "times"} on these cases to set
              a baseline from the mean of {AVERAGED} runs.
            </span>
          )}
          {latest && usable && (
            <button
              type="button"
              className="text-xs text-ink-2 underline-offset-2 hover:text-ink hover:underline"
              onClick={() =>
                void act(() => api.acceptEvalBaseline({ at: latest.at }))
              }
            >
              Use this run alone
            </button>
          )}
        </>
      )}
      {fromServer && (
        <button
          type="button"
          className={button}
          onClick={() => void act(api.resetEvalBaseline)}
        >
          Use the repo's baseline
        </button>
      )}
      {error && (
        <span role="alert" className="text-xs text-critical-ink">
          {error}
        </span>
      )}
    </div>
  );
}

/**
 * Performance: how the app is doing, from the archive, the worker's failure counts and the eval
 * runs started from Server tasks (backend/app/admin_metrics.py).
 */
export function PerformancePanel() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    api.getMetrics().then(
      (m) => {
        setMetrics(m);
        setError(null);
      },
      (err: unknown) =>
        setError(
          err instanceof Error ? err.message : "Couldn't load the metrics.",
        ),
    );
  }, []);
  useEffect(load, [load]);

  if (error)
    return (
      <p role="alert" className="text-sm text-critical-ink">
        {error}
      </p>
    );
  if (!metrics || !metrics.reports)
    return (
      <div aria-busy className="h-96 animate-pulse rounded-2xl bg-surface-2" />
    );
  const r = metrics.reports;
  const latest = metrics.evals[0];
  const failed = metrics.failures.reduce((sum, f) => sum + f.count, 0);
  const watch = metrics.monitoring;
  const baseline = metrics.eval_baseline?.precision ?? null;
  // the evals' own tolerance (backend/evals/run.py): more than 10 points under the baseline
  const low = (p: number | null) =>
    p !== null && baseline !== null && p < baseline - 0.1;

  return (
    <div className="space-y-10">
      <PageGuide />
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm text-ink-2">
        <p>
          {metrics.running} report{metrics.running === 1 ? "" : "s"} running
          now, {metrics.waiting} waiting · updated{" "}
          {formatDate(metrics.updated_at)}
        </p>
        <button
          type="button"
          onClick={load}
          className="inline-flex items-center gap-1.5 rounded-full border border-line px-3 py-1 text-sm hover:border-line-strong hover:text-ink"
        >
          <Refresh /> Refresh
        </button>
      </div>

      <section aria-labelledby="perf-monitoring">
        <h2 id="perf-monitoring" className="font-semibold text-ink">
          Live Quality Monitoring
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          Does the quality the evals measure hold on real reports? After each
          new report, an independent judge (a model no fact-checker uses) reads
          its claims against the passages they cite and says whether each is
          backed. This is the share it found backed, by day, next to the eval
          baseline. A day well below the baseline is worth opening; a single
          report varies a lot. Turn it off with MONITOR_QUALITY=false.
        </p>
        <dl className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-3">
          <Stat
            label="Precision, last 30 days"
            value={share(watch.precision)}
            note={
              baseline !== null ? `eval baseline ${share(baseline)}` : undefined
            }
          />
          <Stat label="Reports judged" value={num(watch.reports)} />
          <Stat label="Claims judged" value={num(watch.claims)} />
        </dl>
        <div className="mt-6 rounded-2xl border border-line bg-surface p-4">
          <p className="text-xs font-medium text-ink-2">
            Judged precision a day, last 30 days
          </p>
          {watch.reports === 0 ? (
            <p className="py-8 text-center text-sm text-ink-2">
              Nothing judged yet: the next report will be.
            </p>
          ) : (
            <PrecisionLine days={watch.per_day} baseline={baseline} />
          )}
          <BaselineExplainer metrics={metrics} />
        </div>
        {watch.recent.length > 0 && (
          <table className="mt-4 w-full max-w-2xl text-sm">
            <caption className="text-left text-xs font-medium text-ink-2">
              Latest reports judged
            </caption>
            <thead>
              <tr className="text-left text-xs text-ink-2">
                <th className="py-1.5 font-medium">Report</th>
                <th className="py-1.5 font-medium">Judged</th>
                <th className="py-1.5 text-right font-medium">Backed</th>
                <th className="py-1.5 text-right font-medium">Precision</th>
              </tr>
            </thead>
            <tbody>
              {watch.recent.map((j) => (
                <tr key={j.version} className="border-t border-line">
                  <td className="py-1.5">
                    <Link
                      to={`/r/${j.slug}`}
                      className="font-medium text-accent-ink hover:underline"
                    >
                      {j.company}
                    </Link>
                  </td>
                  <td className="py-1.5 text-ink-2">{formatDate(j.at)}</td>
                  <td className="tabular py-1.5 text-right text-ink-2">
                    {j.supported} of {j.judged}
                  </td>
                  <td
                    className={`tabular py-1.5 text-right ${low(j.precision) ? "font-semibold text-critical-ink" : "text-ink"}`}
                  >
                    {share(j.precision)}
                    {low(j.precision) && " · below baseline"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-labelledby="perf-reports">
        <h2 id="perf-reports" className="font-semibold text-ink">
          Reports
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          How much each report takes to make: time, tokens, web searches (the
          biggest cost) and how much evidence it cites. Medians, with the
          spread, over every report in the archive, so the figures survive the
          cache. A rise in searches or tokens is a rise in cost.
        </p>
        <dl className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-3">
          <Stat
            label="Reports"
            value={num(r.total)}
            note={`${r.last_30_days} in the last 30 days`}
          />
          <Stat
            label="Seconds per report"
            value={num(r.seconds.median)}
            note={spread(r.seconds, " s")}
          />
          <Stat
            label="Tokens per report"
            value={num(r.tokens.median)}
            note={`median · largest 5%: ${num(r.tokens.p95)}`}
          />
          <Stat
            label="Web searches per report"
            value={num(r.searches.median)}
            note={spread(r.searches)}
          />
          <Stat
            label="Sources cited per report"
            value={num(r.sources.median)}
            note={spread(r.sources)}
          />
          <Stat
            label="Rivals per report"
            value={num(r.rivals.mean, 1)}
            note="on average"
          />
        </dl>
        <div className="mt-6 rounded-2xl border border-line bg-surface p-4">
          <p className="text-xs font-medium text-ink-2">
            Reports a day, last 30 days
          </p>
          <PerDay days={r.per_day} />
        </div>
        {Object.keys(r.models).length > 0 && (
          <p className="mt-3 text-xs text-ink-3">
            Models:{" "}
            {Object.entries(r.models)
              .map(([m, n]) => `${m} (${n})`)
              .join(", ")}
          </p>
        )}
      </section>

      <section aria-labelledby="perf-check">
        <h2 id="perf-check" className="font-semibold text-ink">
          Fact-Check
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          The pipeline's own check of every cited claim in live reports, before
          the reader sees it. Backed as written: the writer got it right first
          time. Corrected: rewritten once to say only what the source says.
          Removed: still not backed, so deleted. Fewer corrections and removals
          mean a better writer; a removal is content lost.
        </p>
        <dl className="mt-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Stat
            label="Claims checked"
            value={num(r.claims_checked)}
            note={`in ${r.fact_checked} reports`}
          />
          <Stat
            label="Backed as written"
            value={pct(r.backed_as_written, r.claims_checked)}
          />
          <Stat label="Corrected, then backed" value={num(r.corrected)} />
          <Stat label="Removed: not backed" value={num(r.removed)} />
        </dl>
      </section>

      <section aria-labelledby="perf-failures">
        <h2 id="perf-failures" className="font-semibold text-ink">
          Failed Runs, Last 30 Days{" "}
          <span className="tabular font-normal text-ink-2">{failed}</span>
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          Reports that didn't finish, by the step that failed, the kind of
          error and the outside service involved. A service repeating here
          (search, the model, a data source) is the one to look at first.
        </p>
        {metrics.failures.length === 0 ? (
          <p className="mt-2 text-sm text-ink-2">
            No report has failed in the last 30 days.
          </p>
        ) : (
          <table className="mt-3 w-full max-w-xl text-sm">
            <thead>
              <tr className="text-left text-xs text-ink-2">
                <th className="py-1.5 font-medium">Step</th>
                <th className="py-1.5 font-medium">Kind</th>
                <th className="py-1.5 font-medium">Service</th>
                <th className="py-1.5 text-right font-medium">Runs</th>
              </tr>
            </thead>
            <tbody>
              {metrics.failures.map((f) => (
                <tr
                  key={`${f.step}${f.kind}${f.service}`}
                  className="border-t border-line"
                >
                  <td className="py-1.5 text-ink">{f.step}</td>
                  <td className="py-1.5 text-ink-2">{f.kind}</td>
                  <td className="py-1.5 text-ink-2">{f.service || "–"}</td>
                  <td className="tabular py-1.5 text-right text-ink">
                    {f.count}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>

      <section aria-labelledby="perf-evals">
        <h2 id="perf-evals" className="font-semibold text-ink">
          Report Quality Evals
        </h2>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          The benchmark: the real pipeline, with the live models, replayed on
          saved evidence from real reports, so a change between runs comes from
          the code or the model's sampling, never from the web. Each report is
          measured by an independent judge (precision, recall), the
          fact-checker is graded against that judge, and the run is compared
          with the baseline; a run fails if a figure falls more than 10 points
          below it. Run them from Server tasks: all cases to confirm a change,
          a development set to try one. The history of every run and experiment
          is on Model quality.
          {metrics.eval_baseline && (
            <>
              {" "}
              Baseline
              {metrics.eval_baseline.source === "server"
                ? " (set here)"
                : " (the repo's)"}
              : precision {share(metrics.eval_baseline.precision)}, backed as
              written {share(metrics.eval_baseline.backed_as_written)}.
            </>
          )}
        </p>
        <EvalCases />
        {!latest ? (
          <p className="mt-3 text-sm text-ink-2">No eval runs yet.</p>
        ) : (
          <div className="mt-4 space-y-4">
            <p className="text-sm">
              <span
                className={`font-semibold ${latest.passed ? "text-accent-ink" : "text-critical-ink"}`}
              >
                {latest.passed ? "Passed" : "Failed"}
              </span>{" "}
              <span className="text-ink-2">· {formatDate(latest.at)}</span>
            </p>
            <BaselineControls metrics={metrics} onChanged={load} />
            {latest.problems.length > 0 && (
              <ul className="list-disc pl-5 text-sm text-critical-ink">
                {latest.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
            <EvalQuality runs={metrics.evals} />
            <EvalTable run={latest} />
          </div>
        )}
      </section>

      <SignalsPerformance />
    </div>
  );
}

/** What's on the page, in order, each a link to its section. */
function PageGuide() {
  const items: [string, string, string][] = [
    ["perf-monitoring", "Live quality monitoring", "an independent judge's check of every new report"],
    ["perf-reports", "Reports", "time, tokens, searches and sources a report"],
    ["perf-check", "Fact-check", "what the pipeline's own checker backed, corrected or removed"],
    ["perf-failures", "Failed runs", "reports that didn't finish, and why"],
    ["perf-evals", "Report quality evals", "the benchmark: precision, recall, F-scores and the checker as a classifier"],
    ["perf-signals", "Signals", "the daily checks of tracked companies"],
  ];
  return (
    <nav aria-label="On this page" className="rounded-2xl border border-line bg-surface-2/50 p-4 text-sm">
      <p className="text-ink-2 text-pretty">
        How the app is doing, in production and on the benchmark. For how the
        benchmark moved over time and every experiment behind it, see{" "}
        <Link to="/admin/quality" className="font-medium text-accent-ink hover:underline">
          Model quality
        </Link>
        .
      </p>
      <ul className="mt-2 grid gap-x-6 gap-y-1 sm:grid-cols-2">
        {items.map(([id, label, what]) => (
          <li key={id}>
            <a href={`#${id}`} className="font-medium text-ink hover:underline">
              {label}
            </a>
            <span className="text-ink-2">: {what}</span>
          </li>
        ))}
      </ul>
    </nav>
  );
}

const SOURCE_NAMES: Record<string, string> = {
  filings: "SEC filings",
  jobs: "Job boards",
  apps: "App Store",
  github: "GitHub",
  news: "News",
  pricing: "Pricing pages",
  research: "Research",
};

/**
 * Signals (backend/app/signals/): how many changes the daily checks find and how they score,
 * triage and its grounding check, 👍/👎 by source, failing checks, and the signals evals.
 */
function SignalsPerformance() {
  const [m, setM] = useState<SignalsMetrics | null>(null);
  useEffect(() => {
    api.getSignalsMetrics().then(setM, () => setM(null));
  }, []);
  if (!m || m.signals === undefined) return null;
  const latest = m.evals[0];
  const rated = (m.by_source ?? []).reduce(
    (n, x) => n + x.useful + x.not_useful,
    0,
  );
  const useful = (m.by_source ?? []).reduce((n, x) => n + x.useful, 0);
  return (
    <section aria-labelledby="perf-signals">
      <h2 id="perf-signals" className="font-semibold text-ink">
        Signals
      </h2>
      <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
        What the daily checks of tracked companies found in the last {m.days}{" "}
        days. Too large a share scored High means noise; a "why" dropped by the
        grounding check means the model wrote something its evidence didn't say.
      </p>
      <dl className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-6">
        <Stat label="Companies tracked" value={num(m.tracked)} />
        <Stat label="Signals" value={num(m.signals)} />
        <Stat
          label="High or Critical"
          value={pct(m.high ?? 0, m.signals ?? 0)}
        />
        <Stat
          label="Why written"
          value={pct(m.why ?? 0, m.triaged ?? 0)}
          note={`of ${num(m.triaged)} triaged`}
        />
        <Stat
          label="Why dropped"
          value={num(m.why_dropped)}
          note="by the grounding check"
        />
        <Stat
          label="Rated useful"
          value={pct(useful, rated)}
          note={`${num(rated)} rated`}
        />
      </dl>
      <div className="mt-4 grid gap-6 lg:grid-cols-2">
        <table className="w-full text-sm">
          <caption className="text-left text-xs font-medium text-ink-2">
            By source
          </caption>
          <thead>
            <tr className="text-left text-xs text-ink-2">
              {["Source", "Signals", "👍", "👎", "Checks failing"].map((h) => (
                <th key={h} className="py-1.5 pr-3 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.keys(SOURCE_NAMES).map((source) => {
              const row = m.by_source?.find((x) => x.source === source);
              const check = m.checks?.find((x) => x.source === source);
              if (!row && !check) return null;
              return (
                <tr key={source} className="border-t border-line">
                  <th
                    scope="row"
                    className="py-1.5 pr-3 text-left font-medium text-ink"
                  >
                    {SOURCE_NAMES[source]}
                  </th>
                  <td className="tabular py-1.5 pr-3">{row?.signals ?? 0}</td>
                  <td className="tabular py-1.5 pr-3">{row?.useful ?? 0}</td>
                  <td className="tabular py-1.5 pr-3">
                    {row?.not_useful ?? 0}
                  </td>
                  <td
                    className={`tabular py-1.5 pr-3 ${check?.failing ? "text-critical-ink" : ""}`}
                  >
                    {check ? `${check.failing} of ${check.checks}` : "n/a"}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div>
          <p className="text-xs font-medium text-ink-2">Signals evals</p>
          {!latest ? (
            <p className="mt-2 text-sm text-ink-2">
              No runs yet. Run them from Server tasks.
            </p>
          ) : (
            <>
              <dl className="mt-2 grid grid-cols-2 gap-3 sm:grid-cols-4">
                <Stat label="Precision" value={share(latest.precision)} />
                <Stat label="Recall" value={share(latest.recall)} />
                <Stat
                  label="Scored right"
                  value={share(latest.score_agreement)}
                />
                <Stat
                  label="Grounded"
                  value={share(latest.grounding)}
                  note={`${latest.whys} judged`}
                />
              </dl>
              <p className="mt-2 text-xs text-ink-2">
                {latest.cases} cases · {formatDate(latest.at)}
              </p>
              {latest.results.some((r) => r.problems.length > 0) && (
                <ul className="mt-2 list-disc pl-5 text-sm text-critical-ink">
                  {latest.results
                    .filter((r) => r.problems.length > 0)
                    .map((r) => (
                      <li key={r.case}>
                        {r.case}: {r.problems.join("; ")}
                      </li>
                    ))}
                </ul>
              )}
            </>
          )}
        </div>
      </div>
    </section>
  );
}
