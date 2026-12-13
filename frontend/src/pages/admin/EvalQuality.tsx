import type { ClassifierScores, EvalRun } from "../../api/types";
import { formatDate } from "../../lib/format";
import {
  JUDGE_PROBLEM,
  TARGET,
  fScore,
  runMetrics,
} from "../../lib/evalMetrics";

/**
 * Performance → Report Quality Evals, the measures in detail: what accuracy, precision, recall
 * and the F-scores mean here; the latest run's report scores against the 90% target; the
 * fact-checker graded as a classifier against the judge; where precision is lost (by section and
 * by the judge's reasons); and how the scores moved run to run.
 */

const pct = (v: number | null | undefined, digits = 1) =>
  v === null || v === undefined ? "n/a" : `${(v * 100).toFixed(digits)}%`;

function Score({
  label,
  value,
  note,
  target,
}: {
  label: string;
  value: number | null | undefined;
  note: string;
  target?: number;
}) {
  const reached = target !== undefined && value != null && value >= target;
  return (
    <div className="rounded-2xl border border-line bg-surface p-4">
      <dt className="text-xs font-medium text-ink-2">{label}</dt>
      <dd className="mt-1 text-2xl font-semibold tracking-tight text-ink tabular">
        {pct(value)}
      </dd>
      {target !== undefined && value != null && (
        <dd className="mt-2">
          <div
            className="relative h-1.5 rounded-full bg-line"
            role="img"
            aria-label={`${pct(value)} of a ${pct(target, 0)} target`}
          >
            <div
              className={`h-full rounded-full ${reached ? "bg-accent" : "bg-ink-2"}`}
              style={{ width: `${Math.min(100, value * 100)}%` }}
            />
            <div
              className="absolute -top-1 h-3.5 w-0.5 bg-critical"
              style={{ left: `${target * 100}%` }}
              aria-hidden
            />
          </div>
          <p className="mt-1 text-xs text-ink-2 tabular">
            {reached
              ? `Target ${pct(target, 0)} reached`
              : `${((target - value) * 100).toFixed(1)} pts to the ${pct(target, 0)} target`}
          </p>
        </dd>
      )}
      <dd className="mt-1 text-xs text-ink-3 text-pretty">{note}</dd>
    </div>
  );
}

/** The definitions, on screen: what each number measures and how it's worked out. */
export function MetricDefinitions() {
  const terms: [string, string, string][] = [
    [
      "Precision",
      "TP / (TP + FP)",
      "Of the things said to be positive, the share that really are. For a report: of its final claims, the share the independent judge finds supported by the passages they cite. For the fact-checker: of the claims it rejected, the share the judge also rejects (low precision = false alarms, good claims lost).",
    ],
    [
      "Recall",
      "TP / (TP + FN)",
      "Of the things that really are positive, the share found. For a report: of the most important facts the judge picks from a sample of the case's pages, the share the report states. For the fact-checker: of the claims the judge rejects, the share it caught (low recall = errors reaching the reader).",
    ],
    [
      "Accuracy",
      "(TP + TN) / all",
      "The share of verdicts that are right. Only for the fact-checker, whose verdicts can be right or wrong both ways. It can look high while missing most errors when errors are rare, so read it with recall.",
    ],
    [
      "F1",
      "2 · P · R / (P + R)",
      "Precision and recall in one number, weighed equally (their harmonic mean): high only when both are. Saying less raises precision but lowers recall, so F1 can't be gamed that way.",
    ],
    [
      "F0.5",
      "1.25 · P · R / (0.25 · P + R)",
      "Like F1, but precision counts four times as much as recall: a report sold on being fact-checked should rather leave a fact out than state one wrongly.",
    ],
    [
      "TP, FP, FN, TN",
      "the confusion matrix",
      'For the fact-checker, with "not supported" as the positive class: TP it rejected a claim the judge rejects (caught); FP it rejected one the judge supports (false alarm); FN it passed one the judge rejects (missed); TN it passed one the judge supports.',
    ],
  ];
  return (
    <details
      className="group rounded-2xl border border-line bg-surface p-4 text-sm"
      open
    >
      <summary className="cursor-pointer font-medium text-ink marker:text-ink-3">
        What the measures mean
      </summary>
      <dl className="mt-3 grid gap-x-6 gap-y-3 md:grid-cols-2">
        {terms.map(([term, formula, meaning]) => (
          <div key={term}>
            <dt className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-semibold text-ink">{term}</span>
              <code className="text-xs text-ink-2">{formula}</code>
            </dt>
            <dd className="mt-0.5 text-ink-2 text-pretty">{meaning}</dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-xs text-ink-3 text-pretty">
        The judge (JUDGE_MODEL) is the reference, not the truth: it runs on a
        model no fact-checker uses, so it isn't grading its own work, but where
        it and the checker disagree either could be wrong.
      </p>
    </details>
  );
}

/** A classifier's confusion matrix and scores. */
function ConfusionMatrix({
  title,
  scores,
}: {
  title: string;
  scores: ClassifierScores;
}) {
  const n = scores.tp + scores.fp + scores.fn + scores.tn;
  const cell = "border border-line px-3 py-2 tabular";
  return (
    <figure className="min-w-0">
      <figcaption className="text-sm font-medium text-ink">
        {title}{" "}
        <span className="font-normal text-ink-2">
          · {n} claims as first written
        </span>
      </figcaption>
      <div className="mt-2 overflow-x-auto">
        <table className="text-sm">
          <thead>
            <tr className="text-xs text-ink-2">
              <td />
              <th scope="col" className="px-3 py-1 text-left font-medium">
                Judge: not supported
              </th>
              <th scope="col" className="px-3 py-1 text-left font-medium">
                Judge: supported
              </th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <th
                scope="row"
                className="pr-3 text-left text-xs font-medium text-ink-2"
              >
                Checker: rejected
              </th>
              <td className={`${cell} bg-accent-soft/60`}>
                <span className="font-semibold text-ink">{scores.tp}</span>{" "}
                <span className="text-xs text-ink-2">TP · caught</span>
              </td>
              <td className={cell}>
                <span className="font-semibold text-ink">{scores.fp}</span>{" "}
                <span className="text-xs text-ink-2">FP · false alarm</span>
              </td>
            </tr>
            <tr>
              <th
                scope="row"
                className="pr-3 text-left text-xs font-medium text-ink-2"
              >
                Checker: passed
              </th>
              <td className={`${cell} bg-critical/10`}>
                <span className="font-semibold text-ink">{scores.fn}</span>{" "}
                <span className="text-xs text-ink-2">FN · missed</span>
              </td>
              <td className={cell}>
                <span className="font-semibold text-ink">{scores.tn}</span>{" "}
                <span className="text-xs text-ink-2">TN · right to pass</span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <dl className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-sm tabular">
        {(
          [
            ["Accuracy", scores.accuracy],
            ["Precision", scores.precision],
            ["Recall", scores.recall],
            ["F1", scores.f1],
          ] as const
        ).map(([label, v]) => (
          <div key={label} className="flex gap-1.5">
            <dt className="text-ink-2">{label}</dt>
            <dd className="font-semibold text-ink">{pct(v)}</dd>
          </div>
        ))}
      </dl>
    </figure>
  );
}

/** The latest run in detail, and every run's scores. */
export function EvalQuality({ runs }: { runs: EvalRun[] }) {
  const latest = runs[0];
  if (!latest) return null;
  const m = runMetrics(latest);
  const sections = Object.entries(m.by_section);
  const problems = Object.entries(m.judge_problems);
  const rejected = problems.reduce((n, [, k]) => n + k, 0);
  return (
    <div className="space-y-5">
      <MetricDefinitions />

      <div>
        <h3 className="text-sm font-semibold text-ink">
          The latest run's reports
        </h3>
        <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
          {latest.subset
            ? `A development run on ${latest.results.length} of ${latest.set_size ?? "?"} cases: compare it with the baseline over the same cases (precision ${pct(latest.baseline.precision)}), not with the whole set's. A change counts once confirmed on every case.`
            : "Means over the run's cases. Precision is the number to raise; recall and F1 guard against raising it by saying less."}
        </p>
        <dl className="mt-2 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Score
            label="Precision (judged)"
            value={m.precision}
            target={TARGET}
            note="Final claims the judge finds supported by their passages."
          />
          <Score
            label="Recall"
            value={m.recall}
            note="Important facts from the evidence that the report states. Low by design: a report can't state every fact on 8 pages."
          />
          <Score
            label="F1"
            value={m.f1}
            note="Precision and recall weighed equally."
          />
          <Score
            label="F0.5"
            value={m.f05}
            note="Precision weighed four times as much as recall."
          />
        </dl>
      </div>

      {(m.checker || m.first_checker) && (
        <div>
          <h3 className="text-sm font-semibold text-ink">
            The fact-checker, graded against the judge
          </h3>
          <p className="mt-1 max-w-3xl text-sm text-ink-2 text-pretty">
            Every claim as the writer first wrote it, the checker's verdict
            against the judge's. Report precision can only rise if the checker
            catches more of what the judge rejects: its recall (the FN cell) is
            the lever.
          </p>
          <div className="mt-3 grid gap-6 lg:grid-cols-2">
            {m.checker && (
              <ConfusionMatrix
                title="The fact-check (with the second checker)"
                scores={m.checker}
              />
            )}
            {m.first_checker && (
              <ConfusionMatrix
                title="The first checker alone"
                scores={m.first_checker}
              />
            )}
          </div>
        </div>
      )}

      {(sections.length > 0 || problems.length > 0) && (
        <div className="grid gap-6 lg:grid-cols-2">
          {sections.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold text-ink">
                Precision by section
              </h3>
              <p className="mt-1 text-sm text-ink-2 text-pretty">
                Where the lost points are: a large section with low precision
                is the first target.
              </p>
              <table className="mt-2 w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-ink-2">
                    <th className="py-1 pr-3 font-medium">Section</th>
                    <th className="py-1 pr-3 font-medium">Claims</th>
                    <th className="py-1 font-medium">Precision</th>
                  </tr>
                </thead>
                <tbody>
                  {sections.map(([where, x]) => (
                    <tr key={where} className="border-t border-line">
                      <th
                        scope="row"
                        className="py-1.5 pr-3 text-left font-medium text-ink"
                      >
                        {where}
                      </th>
                      <td className="tabular py-1.5 pr-3 text-ink-2">
                        {x.judged}
                      </td>
                      <td className="py-1.5">
                        <div className="flex items-center gap-2">
                          <div
                            className="h-1.5 w-24 rounded-full bg-line"
                            aria-hidden
                          >
                            <div
                              className={`h-full rounded-full ${x.precision >= TARGET ? "bg-accent" : "bg-ink-2"}`}
                              style={{ width: `${x.precision * 100}%` }}
                            />
                          </div>
                          <span className="tabular text-ink">
                            {pct(x.precision)}
                          </span>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {problems.length > 0 && (
            <div>
              <h3 className="text-sm font-semibold text-ink">
                Why the judge rejected claims
              </h3>
              <p className="mt-1 text-sm text-ink-2 text-pretty">
                The commonest reason says what to fix: the writer's prompt, the
                checker's, or what a section is asked to say.
              </p>
              <ul className="mt-2 space-y-1.5 text-sm">
                {problems.map(([kind, n]) => (
                  <li
                    key={kind}
                    className="flex items-baseline justify-between gap-3 border-t border-line pt-1.5"
                  >
                    <span className="text-ink-2 text-pretty">
                      {JUDGE_PROBLEM[kind] ?? kind}
                    </span>
                    <span className="tabular shrink-0 text-ink">
                      {n}{" "}
                      <span className="text-ink-3">
                        ({Math.round((n / rejected) * 100)}%)
                      </span>
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {!m.checker && sections.length === 0 && (
        <p className="text-sm text-ink-3">
          The fact-checker's confusion matrix, precision by section and the
          judge's reasons appear from the next run (v0.1.136).
        </p>
      )}

      <div className="overflow-x-auto">
        <table className="w-full min-w-[40rem] text-sm">
          <caption className="text-left text-sm font-semibold text-ink">
            Every run{" "}
            <span className="font-normal text-ink-2">
              (target: {pct(TARGET, 0)} judged precision)
            </span>
            <span className="mt-1 block max-w-3xl text-sm font-normal text-ink-2 text-pretty">
              The server's last 50 runs, newest first. Compare runs on the same
              judge and cases; "dev" marks a development run on a few cases.
              Checker F1 is the fact-checker graded against the judge.
            </span>
          </caption>
          <thead>
            <tr className="text-left text-xs text-ink-2">
              {[
                "Run",
                "Release",
                "Judge",
                "Cases",
                "Backed as written",
                "Precision",
                "Recall",
                "F1",
                "F0.5",
                "Checker F1",
              ].map((h) => (
                <th key={h} className="py-1.5 pr-3 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {runs.map((run) => {
              const x = runMetrics(run);
              return (
                <tr key={run.at} className="border-t border-line">
                  <td className="py-1.5 pr-3 text-ink-2">
                    {formatDate(run.at)}
                    {!run.passed && (
                      <span className="ml-1 text-xs text-critical-ink">
                        failed
                      </span>
                    )}
                  </td>
                  <td className="py-1.5 pr-3 text-ink-2">
                    {run.release ?? "n/a"}
                  </td>
                  <td className="py-1.5 pr-3 text-ink-2">
                    {run.models?.judge ?? "n/a"}
                  </td>
                  <td className="tabular py-1.5 pr-3">
                    {run.subset
                      ? `${run.results.length} of ${run.set_size ?? "?"} (dev)`
                      : run.results.length}
                  </td>
                  <td className="tabular py-1.5 pr-3">
                    {pct(x.backed_as_written)}
                  </td>
                  <td
                    className={`tabular py-1.5 pr-3 font-medium ${x.precision != null && x.precision >= TARGET ? "text-accent-ink" : "text-ink"}`}
                  >
                    {pct(x.precision)}
                  </td>
                  <td className="tabular py-1.5 pr-3">{pct(x.recall)}</td>
                  <td className="tabular py-1.5 pr-3">
                    {pct(x.f1 ?? fScore(x.precision, x.recall))}
                  </td>
                  <td className="tabular py-1.5 pr-3">{pct(x.f05)}</td>
                  <td className="tabular py-1.5 pr-3">{pct(x.checker?.f1)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
