import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import type { EvalCase, EvalCaseDetail, TaskRun } from "../../api/types";
import { EvalSet } from "./EvalSet";

afterEach(() => vi.restoreAllMocks());

const base = {
  sector: "Semiconductors",
  pages: 4,
  lookups: 12,
  report_id: 7,
  min_rivals: 2,
  last: null,
} as const;

const cases: EvalCase[] = [
  {
    ...base,
    name: "nvidia",
    company: "NVIDIA",
    website: "nvidia.com",
    where: "repo",
    in_repo: true,
    excluded: false,
    last: {
      at: "2026-12-13T10:00:00Z",
      ok: true,
      precision: 0.92,
      recall: 0.2,
      backed_as_written: 0.9,
      claims: 40,
    },
  },
  {
    ...base,
    name: "amd",
    company: "AMD",
    website: "amd.com",
    where: "server",
    in_repo: true,
    excluded: false,
  },
  {
    ...base,
    name: "spacex",
    company: "SpaceX",
    website: "spacex.com",
    where: "server",
    in_repo: false,
    excluded: false,
  },
  {
    ...base,
    name: "sony",
    company: "Sony",
    website: "sony.com",
    where: "repo",
    in_repo: true,
    excluded: true,
  },
];

const detail: EvalCaseDetail = {
  ...cases[0]!,
  page_list: ["a", "b", "c", "d"].map((x) => ({
    title: `Page ${x}`,
    url: `https://nvidia.com/${x}`,
    chars: 1200,
    preview: `Text of ${x}`,
  })),
  lookup_names: ["filings:NVIDIA", "news:NVIDIA"],
};

function renderSet() {
  return render(
    <MemoryRouter>
      <EvalSet />
    </MemoryRouter>,
  );
}

describe("EvalSet", () => {
  it("lists every case with its source, latest figures and the right remove control", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    renderSet();
    await screen.findByText(/3 cases in runs, 1 excluded/);
    const row = (name: string) => screen.getByRole("rowheader", { name: new RegExp(name) }).closest("tr")!;
    expect(within(row("NVIDIA")).getByText("Repo")).toBeInTheDocument();
    expect(within(row("NVIDIA")).getByText("92%")).toBeInTheDocument();
    expect(within(row("NVIDIA")).getByRole("button", { name: "Exclude NVIDIA" })).toBeInTheDocument();
    expect(within(row("AMD")).getByText("Edited here")).toBeInTheDocument();
    expect(within(row("AMD")).getByRole("button", { name: "Revert to the repo's AMD" })).toBeInTheDocument();
    expect(within(row("SpaceX")).getByRole("button", { name: "Delete SpaceX" })).toBeInTheDocument();
    expect(within(row("Sony")).getByText("Excluded")).toBeInTheDocument();
    expect(within(row("Sony")).getByRole("button", { name: "Restore Sony to the runs" })).toBeInTheDocument();
  });

  it("asks before removing, and restores", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    const remove = vi.spyOn(api, "removeEvalCase").mockResolvedValue();
    const restore = vi.spyOn(api, "restoreEvalCase").mockResolvedValue();
    renderSet();
    await userEvent.click(await screen.findByRole("button", { name: "Delete SpaceX" }));
    expect(remove).not.toHaveBeenCalled();
    await userEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    expect(remove).toHaveBeenCalledWith("spacex");
    await userEvent.click(screen.getByRole("button", { name: "Restore Sony to the runs" }));
    expect(restore).toHaveBeenCalledWith("sony");
  });

  it("views and edits a case: its details and pages", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    vi.spyOn(api, "getEvalCase").mockResolvedValue(detail);
    const edit = vi.spyOn(api, "editEvalCase").mockResolvedValue({ ...detail, sector: "Chips" });
    renderSet();
    await userEvent.click(await screen.findByRole("button", { name: "View and edit NVIDIA" }));
    const form = await screen.findByRole("form", { name: "Edit NVIDIA" });
    expect(within(form).getByText("filings:NVIDIA, news:NVIDIA")).toBeInTheDocument();
    const save = within(form).getByRole("button", { name: "Save changes" });
    expect(save).toBeDisabled(); // nothing changed yet

    const sector = within(form).getByRole("textbox", { name: "Sector" });
    await userEvent.clear(sector);
    await userEvent.type(sector, "Chips");
    await userEvent.click(within(form).getByRole("checkbox", { name: "Drop Page a" }));
    expect(within(form).getByText(/3 of 4 kept/)).toBeInTheDocument();
    await userEvent.click(within(form).getByRole("checkbox", { name: "Drop Page b" }));
    expect(save).toBeDisabled(); // at least 3 pages must stay
    await userEvent.click(within(form).getByRole("checkbox", { name: "Drop Page b" }));

    await userEvent.click(save);
    expect(edit).toHaveBeenCalledWith("nvidia", { sector: "Chips", drop_pages: ["https://nvidia.com/a"] });
    expect(await within(form).findByText("Saved.")).toBeInTheDocument();
  });

  it("adds reports to the set by id, with the task's progress", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    const run: TaskRun = {
      id: "t1",
      task: "evals_add",
      title: "Add to evals",
      status: "running",
      progress: 40,
      message: "Report 112: recording its lookups",
      params: { report_ids: [112, 118] },
      started_at: "2026-12-13T10:00:00Z",
      finished_at: null,
      log: [],
      result: null,
      has_download: false,
    };
    const start = vi.spyOn(api, "startTask").mockResolvedValue(run);
    vi.spyOn(api, "getTask").mockResolvedValue(run);
    renderSet();
    await userEvent.type(await screen.findByRole("textbox", { name: "Report ids" }), "112, 118");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(start).toHaveBeenCalledWith("evals_add", [112, 118]);
    await waitFor(() => expect(screen.getByText(/recording its lookups/)).toBeInTheDocument());
  });
});
