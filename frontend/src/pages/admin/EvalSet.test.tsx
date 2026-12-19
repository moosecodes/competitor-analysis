import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api } from "../../api/client";
import type { AdminReportPage, EvalCase, EvalCaseDetail, TaskRun } from "../../api/types";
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
  it("sums up the set and lists every case with its source, figures and an in-runs switch", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    renderSet();
    const stat = (label: string) => screen.getByText(label, { selector: "dt" }).parentElement!;
    await screen.findByRole("table");
    expect(within(stat("In runs")).getByText("3")).toBeInTheDocument();
    expect(within(stat("Excluded")).getByText("1")).toBeInTheDocument();
    expect(within(stat("Sectors")).getByText("1")).toBeInTheDocument();

    const row = (name: string) => screen.getByRole("rowheader", { name: new RegExp(name) }).closest("tr")!;
    expect(within(row("NVIDIA")).getByText("Repo")).toBeInTheDocument();
    expect(within(row("NVIDIA")).getByText("92%")).toBeInTheDocument();
    expect(within(row("NVIDIA")).getByText("12 lookups").parentElement).toHaveTextContent("4 pages12 lookups");
    expect(within(row("AMD")).getByText("Edited here")).toBeInTheDocument();
    expect(within(row("SpaceX")).getByText("Added here")).toBeInTheDocument();
    // one switch, meaning the same on every row
    expect(within(row("NVIDIA")).getByRole("switch", { name: "Include NVIDIA in runs" })).toBeChecked();
    expect(within(row("Sony")).getByRole("switch", { name: "Include Sony in runs" })).not.toBeChecked();
  });

  it("filters by status and by name", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    renderSet();
    await screen.findByRole("table");
    await userEvent.click(screen.getByRole("tab", { name: /Excluded/ }));
    expect(screen.getAllByRole("rowheader").map((r) => r.textContent)).toEqual(["Sonysony.com"]);
    await userEvent.click(screen.getByRole("tab", { name: /All/ }));
    await userEvent.type(screen.getByRole("searchbox", { name: "Filter cases" }), "spa");
    expect(screen.getAllByRole("rowheader").map((r) => r.textContent)).toEqual(["SpaceXspacex.com"]);
    await userEvent.type(screen.getByRole("searchbox", { name: "Filter cases" }), "zzz");
    expect(screen.getByText("No cases match.")).toBeInTheDocument();
  });

  it("switches a case out of runs and back in", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    const exclude = vi.spyOn(api, "excludeEvalCase").mockResolvedValue();
    const restore = vi.spyOn(api, "restoreEvalCase").mockResolvedValue();
    renderSet();
    await userEvent.click(await screen.findByRole("switch", { name: "Include NVIDIA in runs" }));
    expect(exclude).toHaveBeenCalledWith("nvidia");
    await userEvent.click(screen.getByRole("switch", { name: "Include Sony in runs" }));
    expect(restore).toHaveBeenCalledWith("sony");
  });

  it("edits a case in a dialog: its details and pages", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    vi.spyOn(api, "getEvalCase").mockResolvedValue(detail);
    const edit = vi.spyOn(api, "editEvalCase").mockResolvedValue({ ...detail, sector: "Chips" });
    renderSet();
    await userEvent.click(await screen.findByRole("button", { name: "Edit NVIDIA" }));
    const dialog = await screen.findByRole("dialog", { name: "NVIDIA" });
    const form = await within(dialog).findByRole("form", { name: "Edit NVIDIA" });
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
    // a repo case: nothing to delete, and it says how to leave it out
    expect(within(form).getByText(/can't be deleted here/)).toBeInTheDocument();
    expect(within(form).queryByRole("button", { name: /Delete case|Revert/ })).not.toBeInTheDocument();
  });

  it("reverts an edited case and deletes an added one, each after a confirmation", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    vi.spyOn(api, "getEvalCase").mockImplementation((name) =>
      Promise.resolve({ ...detail, ...cases.find((c) => c.name === name)! }),
    );
    const revert = vi.spyOn(api, "revertEvalCase").mockResolvedValue();
    const remove = vi.spyOn(api, "deleteEvalCase").mockResolvedValue();
    renderSet();

    await userEvent.click(await screen.findByRole("button", { name: "Edit AMD" }));
    await userEvent.click(await screen.findByRole("button", { name: "Revert to the repo's version" }));
    const ask = await screen.findByRole("dialog", { name: "Revert AMD?" });
    expect(revert).not.toHaveBeenCalled();
    await userEvent.click(within(ask).getByRole("button", { name: "Revert to the repo's version" }));
    expect(revert).toHaveBeenCalledWith("amd");

    await userEvent.click(await screen.findByRole("button", { name: "Edit SpaceX" }));
    await userEvent.click(await screen.findByRole("button", { name: "Delete case" }));
    const sure = await screen.findByRole("dialog", { name: "Delete SpaceX?" });
    await userEvent.click(within(sure).getByRole("button", { name: "Cancel" }));
    expect(remove).not.toHaveBeenCalled();
    await userEvent.click(await screen.findByRole("button", { name: "Delete case" }));
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Delete SpaceX?" })).getByRole("button", { name: "Delete case" }));
    expect(remove).toHaveBeenCalledWith("spacex");
  });

  it("adds reports found by company name, with the task's progress", async () => {
    vi.spyOn(api, "listEvalCases").mockResolvedValue(cases);
    const report = (id: number, slug: string, company: string) =>
      ({
        id,
        slug,
        company,
        sector: "Semiconductors",
        website: null,
        generated_at: "2026-12-10T10:00:00Z",
        model: "gpt-6-luna",
        rivals: [],
        sources: 30,
        seconds: 90,
        tokens: 1,
        checked: null,
        backed: null,
        precision: null,
        requested_as: null,
        created_by: null,
        created_ip: null,
        also_had: 0,
        current: true,
        featured: false,
      }) as AdminReportPage["reports"][number];
    const search = vi.spyOn(api, "listAllReports").mockImplementation(({ q }) =>
      Promise.resolve({
        total: 2,
        archived: 2,
        creators: [],
        reports: [report(112, "nvidia", "NVIDIA"), report(118, "intel", "Intel")].filter(
          (r) => !q || r.company.toLowerCase().includes(q.toLowerCase()),
        ),
      }),
    );
    const run: TaskRun = {
      id: "t1",
      task: "evals_add",
      title: "Add to evals",
      status: "running",
      progress: 40,
      message: "Report 118: recording its lookups",
      params: { report_ids: [118] },
      started_at: "2026-12-13T10:00:00Z",
      finished_at: null,
      log: [],
      result: null,
      has_download: false,
    };
    const start = vi.spyOn(api, "startTask").mockResolvedValue(run);
    vi.spyOn(api, "getTask").mockResolvedValue(run);
    renderSet();

    await userEvent.click(await screen.findByRole("button", { name: "Add reports" }));
    const dialog = await screen.findByRole("dialog", { name: "Add Reports to the Eval Set" });
    // a company already in the set is flagged: its newer report replaces the case
    const nvidia = (await within(dialog).findByRole("checkbox", { name: "Add NVIDIA, report 112" })).closest("label")!;
    expect(within(nvidia).getByText("In the set: replaces its case")).toBeInTheDocument();
    await userEvent.type(within(dialog).getByRole("searchbox", { name: "Search reports" }), "int");
    await waitFor(() => expect(search).toHaveBeenLastCalledWith({ q: "int", limit: 25 }));
    expect(within(dialog).getByRole("button", { name: "Add report" })).toBeDisabled();
    await userEvent.click(await within(dialog).findByRole("checkbox", { name: "Add Intel, report 118" }));
    await userEvent.click(within(dialog).getByRole("button", { name: "Add report" }));
    expect(start).toHaveBeenCalledWith("evals_add", [118]);
    await waitFor(() => expect(within(dialog).getByText(/recording its lookups/)).toBeInTheDocument());
  });
});
