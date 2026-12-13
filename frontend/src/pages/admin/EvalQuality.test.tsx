import { render, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import type { EvalResult, EvalRun } from "../../api/types";
import { classifier, fScore, runMetrics } from "../../lib/evalMetrics";
import { EvalQuality } from "./EvalQuality";

const result = (over: Partial<EvalResult> = {}): EvalResult => ({
  case: "acme",
  ok: true,
  rivals: 3,
  claims: 40,
  uncited: 0,
  bad_citations: 0,
  backed_as_written: 0.9,
  corrected: 2,
  removed: 1,
  precision: 0.8,
  judged: 40,
  seconds: 60,
  tokens: 100000,
  error: null,
  recall: 0.2,
  ...over,
});

describe("the eval measures", () => {
  it("works out F-scores and a classifier's scores", () => {
    expect(fScore(0.8, 0.2)).toBeCloseTo(0.32);
    expect(fScore(0.8, 0.2, 0.5)).toBeCloseTo(0.5); // F0.5 leans to precision
    expect(fScore(null, 0.2)).toBeNull();
    const c = classifier({ tp: 1, fp: 1, fn: 1, tn: 2 })!;
    expect(c.accuracy).toBeCloseTo(0.6);
    expect(c.precision).toBeCloseTo(0.5);
    expect(c.recall).toBeCloseTo(0.5);
    expect(c.f1).toBeCloseTo(0.5);
    expect(classifier({ tp: 0, fp: 0, fn: 0, tn: 0 })).toBeNull();
  });

  it("works out a run's figures from its cases when it didn't record them", () => {
    const m = runMetrics({
      at: "2026-12-12T10:00:00Z",
      passed: true,
      problems: [],
      baseline: {},
      results: [
        result({
          by_section: { SWOT: [4, 3] },
          checker: { tp: 1, fp: 0, fn: 1, tn: 8 },
          rejected: [
            { where: "SWOT", problem: "partly", note: "", claim: "c" },
          ],
        }),
        result({
          precision: 0.6,
          recall: 0.4,
          by_section: { SWOT: [6, 3] },
          checker: { tp: 2, fp: 1, fn: 0, tn: 7 },
        }),
      ],
    });
    expect(m.precision).toBeCloseTo(0.7);
    expect(m.recall).toBeCloseTo(0.3);
    expect(m.f1).toBeCloseTo(0.42);
    expect(m.by_section.SWOT).toEqual({ judged: 10, precision: 0.6 });
    expect(m.checker?.tp).toBe(3);
    expect(m.checker?.recall).toBeCloseTo(0.75);
    expect(m.judge_problems).toEqual({ partly: 1 });
  });
});

describe("EvalQuality", () => {
  const run: EvalRun = {
    at: "2026-12-13T10:00:00Z",
    passed: true,
    problems: [],
    baseline: {},
    release: "v0.1.136",
    models: { judge: "gpt-6.3-astra" },
    results: [result()],
    metrics: {
      precision: 0.85,
      backed_as_written: 0.9,
      recall: 0.2,
      f1: 0.324,
      f05: 0.52,
      checker: {
        tp: 30,
        fp: 10,
        fn: 40,
        tn: 420,
        accuracy: 0.9,
        precision: 0.75,
        recall: 0.429,
        f1: 0.545,
      },
      first_checker: null,
      by_section: {
        SWOT: { judged: 120, precision: 0.7 },
        Risk: { judged: 40, precision: 0.95 },
      },
      judge_problems: { partly: 12, not_a_fact: 4 },
    },
  };

  it("defines the measures on screen and shows the latest run against the target", () => {
    render(<EvalQuality runs={[run]} />);
    const defs = screen.getByText("What the measures mean").closest("details")!;
    for (const term of [
      "Precision",
      "Recall",
      "Accuracy",
      "F1",
      "F0.5",
      "TP, FP, FN, TN",
    ])
      expect(within(defs).getAllByText(term).length).toBeGreaterThan(0);
    expect(within(defs).getByText("2 · P · R / (P + R)")).toBeInTheDocument();
    expect(screen.getByText("5.0 pts to the 90% target")).toBeInTheDocument();
    expect(screen.getAllByText("32.4%")).toHaveLength(2); // F1: the latest run, and its row
    expect(screen.getAllByText("52.0%")).toHaveLength(2); // F0.5
  });

  it("grades the fact-checker as a classifier and shows where precision is lost", () => {
    render(<EvalQuality runs={[run]} />);
    const matrix = screen
      .getByText("The fact-check (with the second checker)")
      .closest("figure")!;
    expect(within(matrix).getByText("40")).toBeInTheDocument(); // FN: missed
    expect(within(matrix).getByText("FN · missed")).toBeInTheDocument();
    expect(within(matrix).getByText("42.9%")).toBeInTheDocument(); // its recall
    expect(screen.getByRole("rowheader", { name: "SWOT" })).toBeInTheDocument();
    expect(
      screen.getByText(
        "Advice, opinion or a forecast the passages can't confirm",
      ),
    ).toBeInTheDocument();
    const every = screen.getByRole("table", { name: /Every run/ });
    expect(within(every).getByText("v0.1.136")).toBeInTheDocument();
    expect(within(every).getByText("54.5%")).toBeInTheDocument(); // checker F1
  });
});
