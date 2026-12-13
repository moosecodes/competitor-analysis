/**
 * The report evals' figures, as the Performance page shows them (backend/evals/run.py metrics).
 * Newer runs carry them; for older ones what can be is worked out from the per-case results.
 */
import type {
  ClassifierScores,
  Confusion,
  EvalMetrics,
  EvalRun,
  ExperimentMeasure,
} from "../api/types";

/** The judged precision the pipeline is working towards (docs/RESULTS.md, "Toward 90%"). */
export const TARGET = 0.9;

const mean = (values: (number | null | undefined)[]): number | null => {
  const real = values.filter((v): v is number => typeof v === "number");
  return real.length ? real.reduce((a, b) => a + b, 0) / real.length : null;
};

/** F-beta: precision and recall in one number; beta < 1 weighs precision more (F0.5). */
export function fScore(
  precision: number | null,
  recall: number | null,
  beta = 1,
): number | null {
  if (precision === null || recall === null || precision + recall === 0)
    return null;
  const b2 = beta * beta;
  return ((1 + b2) * precision * recall) / (b2 * precision + recall);
}

/** A confusion matrix (positive = "not supported") as accuracy, precision, recall and F1. */
export function classifier(c: Confusion): ClassifierScores | null {
  const n = c.tp + c.fp + c.fn + c.tn;
  if (!n) return null;
  const precision = c.tp + c.fp ? c.tp / (c.tp + c.fp) : null;
  const recall = c.tp + c.fn ? c.tp / (c.tp + c.fn) : null;
  return {
    ...c,
    accuracy: (c.tp + c.tn) / n,
    precision,
    recall,
    f1: fScore(precision, recall),
  };
}

function summed(
  run: EvalRun,
  key: "checker" | "first_checker",
): ClassifierScores | null {
  const total: Confusion = { tp: 0, fp: 0, fn: 0, tn: 0 };
  for (const r of run.results) {
    const c = r[key];
    if (!c || !("tp" in c)) continue;
    total.tp += c.tp;
    total.fp += c.fp;
    total.fn += c.fn;
    total.tn += c.tn;
  }
  return classifier(total);
}

/** A run's figures: the ones it recorded, else worked out from its cases. */
export function runMetrics(run: EvalRun): EvalMetrics {
  if (run.metrics) return run.metrics;
  const precision = mean(run.results.map((r) => r.precision));
  const recall = mean(run.results.map((r) => r.recall));
  const sections: Record<string, [number, number]> = {};
  const problems: Record<string, number> = {};
  for (const r of run.results) {
    for (const [where, [n, k]] of Object.entries(r.by_section ?? {})) {
      const t = (sections[where] ??= [0, 0]);
      t[0] += n;
      t[1] += k;
    }
    for (const x of r.rejected ?? [])
      problems[x.problem || "unknown"] =
        (problems[x.problem || "unknown"] ?? 0) + 1;
  }
  return {
    precision,
    backed_as_written: mean(run.results.map((r) => r.backed_as_written)),
    recall,
    f1: fScore(precision, recall),
    f05: fScore(precision, recall, 0.5),
    checker: summed(run, "checker"),
    first_checker: summed(run, "first_checker"),
    by_section: Object.fromEntries(
      Object.entries(sections)
        .filter(([, [n]]) => n > 0)
        .sort((a, b) => b[1][0] - a[1][0])
        .map(([where, [n, k]]) => [where, { judged: n, precision: k / n }]),
    ),
    judge_problems: Object.fromEntries(
      Object.entries(problems).sort((a, b) => b[1] - a[1]),
    ),
  };
}

/** What each kind of judge rejection means, in a few words. */
export const JUDGE_PROBLEM: Record<string, string> = {
  partly: "Partly backed: some of it is in the passages, not all",
  not_in_passages: "Not in the passages it cites",
  different_figure: "A number, date or name differs",
  overstated: "Says more than the passages: stronger, broader or more certain",
  not_a_fact: "Advice, opinion or a forecast the passages can't confirm",
  unknown: "No reason given",
};

/** One measured effect, as the README shows it (evals/history.py _measure). */
export function measureText(m: ExperimentMeasure): {
  value: string;
  p: string | null;
  significant: boolean;
} {
  const fmt = (v: number) =>
    m.unit === "pct"
      ? `${(v * 100).toFixed(1)}%`
      : m.unit === "usd"
        ? `$${v.toFixed(2)}`
        : Number.isInteger(v)
          ? v.toLocaleString("en-GB")
          : v.toFixed(1);
  const value =
    m.unit === "ratio" && m.before
      ? `${m.after / m.before - 1 >= 0 ? "+" : ""}${Math.round((m.after / m.before - 1) * 100)}%`
      : m.before != null
        ? `${fmt(m.before)} → ${fmt(m.after)}`
        : fmt(m.after);
  const p =
    m.p == null
      ? null
      : m.p < 0.001
        ? "p<0.001"
        : `p=${m.p < 0.01 ? m.p.toFixed(3) : m.p.toFixed(2)}`;
  return { value, p, significant: m.p != null && m.p < 0.05 };
}
