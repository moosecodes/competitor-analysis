import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { sampleReport } from "../../test/fixture";
import { Cite, SourcesProvider } from "../Citations";
import { PositioningChart } from "./PositioningChart";
import { ScoreMatrix, ScoreReasons } from "./ScoreMatrix";
import { ByTheNumbers, RiskList, SourceList } from "./Sections";
import { numbersByCompany } from "../../lib/numbers";
import type { Report } from "../../api/types";

describe("PositioningChart", () => {
  it("highlights the strongest rival by default and lets you switch", async () => {
    render(<PositioningChart companies={sampleReport.companies} />);
    const group = screen.getByRole("group", { name: "Compare against" });
    expect(within(group).getByRole("button", { name: "Contoso Automation" })).toHaveAttribute("aria-pressed", "true");

    await userEvent.click(within(group).getByRole("button", { name: "Fabrikam Systems" }));
    expect(within(group).getByRole("button", { name: "Fabrikam Systems" })).toHaveAttribute("aria-pressed", "true");
    expect(within(group).getByRole("button", { name: "Contoso Automation" })).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("list", { name: "Legend" })).toHaveTextContent("Fabrikam Systems");
  });

  it("exposes every score to assistive tech, with its rationale", () => {
    render(<PositioningChart companies={sampleReport.companies} />);
    // the dot strip: 4 companies x 6 dimensions, each with its rationale
    expect(screen.getAllByRole("button", { name: /: \d+ out of 10\. / })).toHaveLength(24);
    expect(
      screen.getByRole("button", { name: /Northwind Robotics, Technology & innovation: 9 out of 10\. Orchestration/ }),
    ).toBeInTheDocument();
  });
});

describe("Positioning overview", () => {
  it("draws a radar against the strongest rival and ranks everyone by average", async () => {
    render(<PositioningChart companies={sampleReport.companies} />);
    const target = sampleReport.companies.find((c) => c.is_target)!;
    // one focusable spoke per dimension, naming the target and the chosen rival
    const spokes = screen.getAllByRole("button", { name: new RegExp(`^[^,]+: ${target.name} \\d+, .+ out of 10$`) });
    expect(spokes).toHaveLength(6);

    // focusing a spoke shows the target's reasoning for that dimension
    const tech = target.scores.find((s) => s.dimension === "Technology & innovation")!;
    act(() => screen.getByRole("button", { name: /^Technology & innovation: / }).focus());
    expect(await screen.findByText(tech.rationale, { selector: "p" })).toBeInTheDocument();

    const standing = within(screen.getByRole("heading", { name: "Overall Standing" }).parentElement!).getAllByRole("listitem");
    expect(standing).toHaveLength(sampleReport.companies.length);
  });
});

describe("ScoreMatrix", () => {
  it("shows every score as a number and an average per company", () => {
    render(<ScoreMatrix companies={sampleReport.companies} />);
    const table = screen.getByRole("table");
    const rows = within(table).getAllByRole("row");
    expect(rows).toHaveLength(1 + 6 + 1); // header, dimensions, average
    const tech = within(table).getByRole("row", { name: /Technology & innovation/ });
    expect(within(tech).getAllByRole("cell").map((c) => c.textContent)).toEqual(["9", "6", "5", "6"]);
    const average = within(table).getByRole("row", { name: /Average/ });
    expect(within(average).getAllByRole("cell")[0]).toHaveTextContent("7.0");
  });
});

describe("ScoreReasons", () => {
  it("shows the reasoning behind every score as text, without hovering", () => {
    render(<ScoreReasons companies={sampleReport.companies} />);
    const tech = screen.getByRole("region", { name: "Technology & innovation" });
    const items = within(tech).getAllByRole("listitem");
    expect(items).toHaveLength(sampleReport.companies.length);
    const first = sampleReport.companies[0]!;
    const score = first.scores.find((s) => s.dimension === "Technology & innovation")!;
    expect(items[0]).toHaveTextContent(`${score.score}${first.name} ${score.rationale}`);
    expect(screen.getAllByRole("region")).toHaveLength(6);
  });
});

describe("Cite", () => {
  it("links known sources and drops unknown ids", () => {
    render(
      <SourcesProvider sources={sampleReport.sources}>
        <p>
          Claim <Cite ids={[2, 999]} />
        </p>
      </SourcesProvider>,
    );
    const link = screen.getByRole("link", { name: /Source 2: Northwind wins share/ });
    expect(link).toHaveAttribute("href", "#source-2");
    expect(screen.queryByText("999")).not.toBeInTheDocument();
  });
});

describe("RiskList", () => {
  it("labels severity in text, not colour alone", () => {
    render(
      <SourcesProvider sources={sampleReport.sources}>
        <RiskList risks={sampleReport.risks} />
      </SourcesProvider>,
    );
    expect(screen.getByText("High risk")).toBeInTheDocument();
    expect(screen.getByText("Medium risk")).toBeInTheDocument();
    expect(screen.getByText("Low risk")).toBeInTheDocument();
  });
});

describe("By the Numbers", () => {
  const n = sampleReport.sources.length;
  const report: Report = {
    ...sampleReport,
    sources: [
      ...sampleReport.sources,
      {
        id: n + 1,
        title: "Contoso Automation: open roles (Greenhouse)",
        url: "https://boards.greenhouse.io/contoso",
        domain: "boards.greenhouse.io",
        data: { provider: "Job board (Greenhouse)", company: "Contoso Automation", rows: [{ label: "Open roles", value: "212" }] },
      },
      {
        id: n + 2,
        title: "Northwind Robotics: financials from SEC filings",
        url: "https://www.sec.gov/northwind",
        domain: "sec.gov",
        data: { provider: "SEC EDGAR", company: "Northwind Robotics", rows: [{ label: "Revenue", value: "FY2025 $1.20B" }] },
      },
      {
        id: n + 3,
        title: "A headline",
        url: "https://news.example/a",
        domain: "news.example",
        data: { provider: "GDELT news", company: "Northwind Robotics", rows: [] },
      },
    ],
  };

  it("groups figures by company in the report's order, leaving out sources with none", () => {
    const groups = numbersByCompany(report);
    expect(groups.map((g) => g.company)).toEqual(["Northwind Robotics", "Contoso Automation"]);
    expect(groups[0]?.sources.map((s) => s.id)).toEqual([n + 2]);
    expect(numbersByCompany(sampleReport)).toEqual([]); // no structured data: no section
  });

  it("shows each figure as its source gave it, citing the source", () => {
    render(
      <SourcesProvider sources={report.sources}>
        <ByTheNumbers groups={numbersByCompany(report)} />
      </SourcesProvider>,
    );
    const row = screen.getByRole("row", { name: /Revenue/ });
    expect(within(row).getByText("FY2025 $1.20B")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Source \d+: Northwind Robotics: financials/ })).toHaveAttribute(
      "href",
      `#source-${n + 2}`,
    );
  });

  it("marks structured sources as primary data in the source list", () => {
    render(<SourceList sources={report.sources} />);
    expect(screen.getByText("Primary Data · SEC EDGAR")).toBeInTheDocument();
    expect(screen.getAllByText(/Primary Data/)).toHaveLength(3);
  });
});
