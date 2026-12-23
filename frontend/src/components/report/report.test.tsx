import { act, fireEvent, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { sampleReport } from "../../test/fixture";
import { Cite, SourcesProvider } from "../Citations";
import { PositioningChart } from "./PositioningChart";
import { ScoreSpotlight } from "./ScoreSpotlight";
import { ScoreMatrix, ScoreReasons } from "./ScoreMatrix";
import { ByTheNumbers, InTheNews, RiskList, SourceList } from "./Sections";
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

  it("lets you switch from the Dimension by Dimension rows too, in step with the overview", async () => {
    render(<PositioningChart companies={sampleReport.companies} />);
    const rows = screen.getByRole("group", { name: "Compare against, dimension by dimension" });
    await userEvent.click(within(rows).getByRole("button", { name: "Tailspin Dynamics" }));
    expect(within(rows).getByRole("button", { name: "Tailspin Dynamics" })).toHaveAttribute("aria-pressed", "true");
    const overview = screen.getByRole("group", { name: "Compare against" });
    expect(within(overview).getByRole("button", { name: "Tailspin Dynamics" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("list", { name: "Legend" })).toHaveTextContent("Tailspin Dynamics");
  });

  it("says what each dimension measures, and what the scale means", () => {
    render(<PositioningChart companies={sampleReport.companies} />);
    const rows = screen.getByRole("list", { name: "Scores by dimension, 1 to 10" });
    expect(within(rows).getByText(/Whether it can charge more, or raise prices, without losing customers/)).toBeInTheDocument();
    expect(within(rows).getAllByText(/./, { selector: "p" })).toHaveLength(6); // one meaning per dimension
    expect(screen.getByText(/scored 1 to 10 against its whole market/)).toHaveTextContent("9–10 clear leader");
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

describe("Scores from thin evidence", () => {
  const thinReport = {
    ...sampleReport,
    companies: sampleReport.companies.map((c, i) =>
      i === 0 ? { ...c, scores: c.scores.map((s) => (s.dimension === "Pricing power" ? { ...s, thin: true } : s)) } : c,
    ),
  };

  it("draws them hollow, and says so to screen readers and in the matrix", () => {
    render(<PositioningChart companies={thinReport.companies} />);
    const target = thinReport.companies[0]!;
    expect(
      screen.getByRole("button", { name: new RegExp(`^${target.name}, Pricing power: .*Thin evidence: a cautious middle score`) }),
    ).toBeInTheDocument();
    expect(screen.getByText(/A hollow dot means the evidence said little/)).toBeInTheDocument();
  });

  it("marks them in the score matrix, with a footnote", () => {
    render(<ScoreMatrix companies={thinReport.companies} />);
    expect(screen.getAllByText("(thin evidence)").length).toBeGreaterThan(0);
    expect(screen.getByText(/\* Thin evidence: the sources said little/)).toBeInTheDocument();
  });
});

describe("Sources on a company's own website", () => {
  it("are labelled as the company describing itself", () => {
    const [first, ...rest] = sampleReport.sources;
    render(<SourceList sources={[{ ...first!, owner: "Northwind Robotics" }, ...rest]} />);
    expect(screen.getByText("Northwind Robotics's own site")).toHaveAttribute(
      "title",
      expect.stringContaining("not an independent source"),
    );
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
      {
        id: n + 4,
        title: "Northwind opens a plant",
        url: "https://wire.example/b",
        domain: "wire.example",
        data: { provider: "News", company: "Northwind Robotics", rows: [{ label: "2026-11-20", value: "wire.example" }] },
      },
      {
        id: n + 5,
        title: "Northwind wins a contract",
        url: "https://news.example/c",
        domain: "news.example",
        data: { provider: "News", company: "Northwind Robotics", rows: [{ label: "2026-11-28", value: "news.example" }] },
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

  it("gives text too long for one line (archived price mentions) a wrapping row of its own", () => {
    const long = "Galaxy S26 Ultra New Connectivity Storage 256GB $1,299.99 512GB $1,499.99 1TB $1,719.99";
    const archive = {
      id: 99, title: "Pricing", url: "https://web.archive.org/x", domain: "web.archive.org",
      data: { provider: "Internet Archive", company: "Northwind Robotics", rows: [{ label: "Pricing page, 2026-02-25", value: `${long} | Trade in for $200 off` }] },
    };
    render(
      <SourcesProvider sources={[archive]}>
        <ByTheNumbers groups={[{ company: "Northwind Robotics", website: null, sources: [archive] }]} />
      </SourcesProvider>,
    );
    const part = screen.getByText(long);
    expect(part).not.toHaveClass("whitespace-nowrap");
    expect(part.closest("td")).toHaveAttribute("colspan", "2"); // the label is above it, not beside
    expect(part.closest("td")).toHaveTextContent("Pricing page, 2026-02-25");
    expect(screen.getByText("Trade in for $200 off")).toBeInTheDocument(); // each mention on its own line
  });

  it("marks structured sources as primary data in the source list, and news as news", () => {
    render(<SourceList sources={report.sources} />);
    expect(screen.getByText("Primary Data · SEC EDGAR")).toBeInTheDocument();
    expect(screen.getAllByText(/Primary Data/)).toHaveLength(3);
    expect(screen.getByText("News · 2026-11-28")).toBeInTheDocument();
  });

  it("lists news apart from the figures, newest first, linked and cited", () => {
    expect(numbersByCompany(report).flatMap((g) => g.sources.map((s) => s.id))).not.toContain(n + 4);
    const news = numbersByCompany(report, true);
    expect(news.map((g) => g.company)).toEqual(["Northwind Robotics"]);
    expect(news[0]?.sources.map((s) => s.id)).toEqual([n + 5, n + 4]);
    render(
      <SourcesProvider sources={report.sources}>
        <InTheNews groups={news} />
      </SourcesProvider>,
    );
    expect(screen.getByRole("link", { name: "Northwind wins a contract" })).toHaveAttribute("href", "https://news.example/c");
    expect(screen.getByText("2026-11-28")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Source \d+: Northwind opens a plant/ })).toHaveAttribute("href", `#source-${n + 4}`);
  });

  it("shows each article's thumbnail from this site, or the outlet's icon when it has none", () => {
    const { container } = render(
      <SourcesProvider sources={report.sources}>
        <InTheNews groups={numbersByCompany(report, true)} />
      </SourcesProvider>,
    );
    const thumbs = container.querySelectorAll<HTMLImageElement>('img[src^="/api/news-image"]');
    expect(thumbs).toHaveLength(2);
    expect(thumbs[0]).toHaveAttribute("src", `/api/news-image?url=${encodeURIComponent("https://news.example/c")}`);
    fireEvent.error(thumbs[0]!);
    expect(container.querySelectorAll('img[src^="/api/news-image"]')).toHaveLength(1);
    expect(container.querySelector('img[src="/api/favicon/news.example"]')).toBeInTheDocument(); // the outlet's icon
  });
});

describe("ScoreSpotlight", () => {
  it("says why the company's score is what it is, not a 10", () => {
    const companies = sampleReport.companies;
    const target = companies.find((c) => c.is_target)!;
    const overall = (target.scores.reduce((sum, s) => sum + s.score, 0) / target.scores.length).toFixed(1);
    render(<ScoreSpotlight companies={companies} />);
    const card = screen.getByRole("complementary", { name: /^Scorecard/ });
    expect(within(card).getByText(`Why ${overall}, not 10?`)).toBeInTheDocument();
    expect(within(card).getByText(/^A 10 means the clear leader in its market on all 6 dimensions/)).toBeInTheDocument();
  });
});
