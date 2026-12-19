import { render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import type { EvalHistory } from "../../api/types";
import { EvalsExplained } from "./EvalsExplained";

afterEach(() => vi.restoreAllMocks());

const spread = (mean: number | null) => ({ mean, min: mean, max: mean });

const history: EvalHistory = {
  target: { metric: "precision", value: 0.9, set: "2026-12-12", why: "Without saying less." },
  runs: [
    {
      at: "2026-12-05T20:00:00+00:00",
      release: "v0.1.93",
      note: null,
      models: { judge: "judge-a" },
      cases: 12,
      failed: 0,
      backed_as_written: 0.848,
      precision: 0.828,
      claims: 560,
      comparable: true,
    },
  ],
  releases: [
    {
      release: "v0.1.93",
      judge: "judge-a",
      cases: 12,
      runs: 3,
      date: "2026-12-05",
      notes: [],
      precision: spread(0.828),
      backed_as_written: spread(0.848),
      recall: spread(null),
      f1: spread(null),
      claims: 568,
    },
    {
      release: "v0.1.133",
      judge: "judge-b",
      cases: 20,
      runs: 3,
      date: "2026-12-12",
      notes: [],
      precision: spread(0.806),
      backed_as_written: spread(0.886),
      recall: spread(0.163),
      f1: spread(0.272),
      claims: 872,
    },
  ],
  experiments: [
    {
      id: 1,
      date: "2026-11-30",
      kind: "cost",
      title: "Budget searches",
      observed: "Search cost the most.",
      change: "A search budget.",
      measures: [{ metric: "Cost a report", after: 0.43, unit: "usd" }],
      decision: "kept",
    },
    {
      id: 4,
      date: "2026-12-05",
      release: "v0.1.95",
      kind: "pipeline",
      title: "The fact-checker's blind spot",
      observed: "The checker saw 2,000 characters.",
      change: "It reads 6,000.",
      measures: [
        { metric: "Backed as written", before: 0.848, after: 0.932, unit: "pct", p: 0.0005 },
        { metric: "Precision", before: 0.828, after: 0.824, unit: "pct", p: 0.9 },
      ],
      decision: "kept",
      lesson: "Measure correctly first.",
    },
  ],
};

describe("Evals, Explained", () => {
  it("tells the evals from the history: where it stands, the run, what moved, what's next", async () => {
    vi.spyOn(api, "getEvalHistory").mockResolvedValue(history);
    render(<EvalsExplained />);

    expect(await screen.findByText("How Compete Knows Its Reports Are True")).toBeInTheDocument();
    // where it stands: the latest release, against the target
    expect(screen.getByText(/v0\.1\.133: the mean of 3 runs on 20 cases, judged by judge-b/)).toBeInTheDocument();
    expect(screen.getByRole("img", { name: "Judged precision: 80.6% against a 90% target" })).toBeInTheDocument();
    expect(screen.getByText("88.6%")).toBeInTheDocument(); // backed as written
    expect(screen.getByText("16.3%")).toBeInTheDocument(); // recall
    // one eval run, in six steps, with the case count and judge from the history
    expect(screen.getByText(/^20 real reports' research/)).toBeInTheDocument();
    expect(screen.getByText(/A model no checker uses \(judge-b\)/)).toBeInTheDocument();
    // a judge change is named, not compared across
    expect(screen.getByText(/Its judge changed 1 time \(\s*judge-a, then judge-b\)/)).toBeInTheDocument();
  });

  it("separates real effects from noise, and leaves out experiments without a test", async () => {
    vi.spyOn(api, "getEvalHistory").mockResolvedValue(history);
    render(<EvalsExplained />);

    const moved = (await screen.findByRole("heading", { name: "What Moved the Numbers, and What Didn't" })).closest(
      "section",
    )!;
    expect(within(moved).getByText(/2 experiments are recorded/)).toBeInTheDocument();
    expect(within(moved).getByText(/1 was beyond run-to-run noise \(p < 0\.05\) and 1 wasn't/)).toBeInTheDocument();
    expect(within(moved).getByText("The fact-checker's blind spot")).toBeInTheDocument();
    expect(within(moved).queryByText("Budget searches")).not.toBeInTheDocument(); // no p-value: not a test
    expect(within(moved).getByText("A real effect: beyond run-to-run noise")).toBeInTheDocument();
    expect(within(moved).getByText("Within noise: can't be told from chance")).toBeInTheDocument();
    expect(within(moved).getByText("Lesson: Measure correctly first.")).toBeInTheDocument();
  });

  it("says so when the history can't be loaded", async () => {
    vi.spyOn(api, "getEvalHistory").mockRejectedValue(new Error("Not found."));
    render(<EvalsExplained />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Not found.");
  });
});
