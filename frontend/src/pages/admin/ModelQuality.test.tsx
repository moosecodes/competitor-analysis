import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import type { EvalCase, EvalHistory, ServerTask, TaskRun } from "../../api/types";
import { measureText } from "../../lib/evalMetrics";
import { ModelQuality } from "./ModelQuality";
import { ServerTasks } from "./ServerTasks";

afterEach(() => {
  vi.restoreAllMocks();
  localStorage.clear();
});

const spread = (mean: number | null) => ({ mean, min: mean, max: mean });

const history: EvalHistory = {
  target: { metric: "precision", value: 0.9, set: "2026-12-12", why: "Without saying less." },
  runs: [
    {
      at: "2026-12-05T20:00:00+00:00",
      release: "v0.1.93",
      note: "baseline",
      models: { judge: "gpt-6-luna" },
      cases: 12,
      failed: 0,
      backed_as_written: 0.848,
      precision: 0.828,
      claims: 560,
      comparable: true,
    },
    {
      at: "2026-12-12T20:00:00+00:00",
      release: "v0.1.133",
      note: null,
      models: { judge: "gpt-6.3-astra" },
      cases: 20,
      failed: 0,
      backed_as_written: 0.886,
      precision: 0.806,
      claims: 870,
      comparable: true,
    },
    {
      at: "2026-12-13T09:00:00+00:00",
      release: "v0.1.136",
      note: "try a stricter checker prompt",
      models: { judge: "gpt-6.3-astra" },
      cases: 5,
      subset: true,
      set_size: 17,
      failed: 0,
      backed_as_written: 0.9,
      precision: 0.84,
      claims: 200,
      server: true,
      comparable: false,
    },
  ],
  releases: [
    {
      release: "v0.1.93",
      judge: "gpt-6-luna",
      cases: 12,
      runs: 3,
      date: "2026-12-05",
      notes: [],
      precision: { mean: 0.828, min: 0.783, max: 0.85 },
      backed_as_written: spread(0.848),
      recall: spread(null),
      f1: spread(null),
      claims: 568,
    },
    {
      release: "v0.1.133",
      judge: "gpt-6.3-astra",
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
      id: 4,
      date: "2026-12-05",
      release: "v0.1.95",
      kind: "pipeline",
      title: "The fact-checker's blind spot",
      observed: "It saw only 2,000 characters.",
      change: "It reads 6,000.",
      measures: [
        { metric: "Backed as written", before: 0.848, after: 0.932, unit: "pct", p: 0.0005 },
        { metric: "Precision", before: 0.828, after: 0.824, unit: "pct", p: 0.9 },
      ],
      decision: "kept",
      lesson: "Measure correctly first.",
    },
    {
      id: 6,
      date: "2026-12-05",
      release: "v0.1.96",
      kind: "prompt",
      title: "The writer's most common mistake",
      observed: "62% partly backed.",
      change: "A writer prompt rule.",
      measures: [{ metric: "Tokens a case", before: 1, after: 0.89, unit: "ratio", p: 0.02 }],
      decision: "kept",
    },
  ],
};

describe("ModelQuality", () => {
  it("formats an experiment's measured effects as the README does", () => {
    expect(measureText({ metric: "B", before: 0.848, after: 0.932, unit: "pct", p: 0.0005 })).toEqual({
      value: "84.8% → 93.2%",
      p: "p<0.001",
      significant: true,
    });
    expect(measureText({ metric: "T", before: 1, after: 0.89, unit: "ratio", p: 0.02 }).value).toBe("-11%");
    expect(measureText({ metric: "C", after: 0.43, unit: "usd" })).toEqual({
      value: "$0.43",
      p: null,
      significant: false,
    });
    expect(measureText({ metric: "R", before: 33, after: 5.7, unit: "count", p: 0.004 }).p).toBe("p=0.004");
  });

  it("shows the goal, the benchmark over time, each release and every experiment", async () => {
    vi.spyOn(api, "getEvalHistory").mockResolvedValue(history);
    render(
      <MemoryRouter>
        <ModelQuality />
      </MemoryRouter>,
    );
    await screen.findByText("The Goal and Where It Stands");
    expect(screen.getAllByText("9.4 pts")).toHaveLength(2); // the latest release's gap to 90%: tile and table
    expect(screen.getByText("Experiments recorded").nextSibling).toHaveTextContent("2");
    // the chart: one point per run, the judge change marked, the dev run described
    const chart = screen.getByRole("group", { name: /Every eval run/ });
    expect(within(chart).getByText("judge: gpt-6.3-astra")).toBeInTheDocument();
    expect(within(chart).getByRole("button", { name: /v0.1.136.*not a release's figures/ })).toBeInTheDocument();
    // releases: a new judge and case set starts a new series
    expect(screen.getByRole("rowheader", { name: /v0.1.133.*new series/ })).toBeInTheDocument();
    // experiments, newest first, with significance spelled out
    const cards = screen.getAllByRole("listitem").filter((li) => li.textContent?.includes("#"));
    expect(cards[0]).toHaveTextContent("#6");
    expect(screen.getByText(/p<0.001/)).toHaveTextContent("beyond noise");
    expect(screen.getByText(/p=0.90/)).toHaveTextContent("within noise");
    // filter by kind
    await userEvent.click(screen.getByRole("button", { name: "Prompt" }));
    expect(screen.queryByText("The fact-checker's blind spot")).not.toBeInTheDocument();
    expect(screen.getByText("The writer's most common mistake")).toBeInTheDocument();
    // the measures are defined on the page
    expect(screen.getByText("What the measures mean")).toBeInTheDocument();
  });
});

describe("Run the report evals on a development set", () => {
  const task: ServerTask = {
    id: "evals_run",
    title: "Run the report evals",
    description: "Runs the pipeline on the eval cases.",
    command: "docker exec compete-worker-1 python -m evals.run --live",
    effect: "costs money",
    group: "evals",
    cost: "About $0.05-0.10 a case.",
    params: "note",
    choose_cases: true,
  };
  const cases: EvalCase[] = ["amd", "nvidia", "sony"].map((name) => ({
    name,
    company: name.toUpperCase(),
    sector: "Tech",
    pages: 8,
    lookups: 4,
    report_id: null,
    where: "repo",
  }));

  it("runs every case by default, or the cases chosen, and remembers them", async () => {
    vi.spyOn(api, "listTasks").mockResolvedValue({ tasks: [task], runs: [] });
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    const started: TaskRun = {
      id: "r1",
      task: "evals_run",
      title: "Run the report evals",
      status: "queued",
      progress: 0,
      message: "",
      params: {},
      started_at: "2026-12-13T10:00:00Z",
      finished_at: null,
      log: [],
      result: null,
      has_download: false,
    };
    const start = vi.spyOn(api, "startTask").mockResolvedValue(started);
    vi.spyOn(api, "getTask").mockResolvedValue({ ...started, status: "done" });
    render(
      <MemoryRouter>
        <ServerTasks />
      </MemoryRouter>,
    );
    await screen.findByText("All 3 cases");
    expect(screen.getByText(/3 cases: about 5 minutes/)).toBeInTheDocument();

    await userEvent.click(screen.getByRole("radio", { name: /A development set/ }));
    const run = screen.getByRole("button", { name: "Run" });
    expect(run).toBeDisabled(); // none chosen yet
    await userEvent.click(screen.getByRole("checkbox", { name: "NVIDIA" }));
    await userEvent.click(screen.getByRole("checkbox", { name: "SONY" }));
    expect(screen.getByText(/2 cases: about 3 minutes/)).toBeInTheDocument();
    expect(JSON.parse(localStorage.getItem("compete:eval-dev-set")!)).toEqual(["nvidia", "sony"]);

    await userEvent.click(run);
    await userEvent.click(screen.getByRole("button", { name: /Yes, run it/ }));
    await waitFor(() => expect(start).toHaveBeenCalledWith("evals_run", [], undefined, ["nvidia", "sony"]));
  });
});
