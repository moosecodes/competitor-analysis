// The docs site's copy step (prepare.mjs): routes, links and placeholders, as VitePress needs them.
import { describe, expect, it } from "vitest";

// @ts-expect-error: a plain Node script, without types
import { PAGES, rewrite, rewriteLinks } from "./prepare.mjs";

describe("the docs site's copy of the docs", () => {
  it("publishes the reader-facing docs, not the internal plans", () => {
    expect(PAGES["README.md"]).toBe("index");
    expect(PAGES["docs/RESULTS.md"]).toBe("results");
    expect(Object.keys(PAGES).some((p) => p.includes("PLAN"))).toBe(false);
  });

  it("turns links between docs into site links, and links to code into GitHub links", () => {
    expect(rewrite("docs/RESULTS.md#3-experiment-log", "README.md")).toBe("./results#3-experiment-log");
    expect(rewrite("RESULTS.md", "docs/DESIGN.md")).toBe("./results");
    expect(rewrite("../README.md", "docs/DESIGN.md")).toBe("./");
    expect(rewrite("images/report.png", "docs/RESULTS.md")).toBe("./images/report.png");
    expect(rewrite("docs/images/demo.gif", "README.md")).toBe("./images/demo.gif");
    expect(rewrite("../backend/app/ask.py", "docs/DESIGN.md")).toBe(
      "https://github.com/moosecodes/competitor-analysis/blob/main/backend/app/ask.py",
    );
    expect(rewrite("PLAN-signals.md", "docs/PRODUCT.md")).toBe(
      "https://github.com/moosecodes/competitor-analysis/blob/main/docs/PLAN-signals.md",
    );
    expect(rewrite("https://example.com/x", "README.md")).toBe("https://example.com/x");
    expect(rewrite("#why", "README.md")).toBe("#why");
  });

  it("escapes placeholders outside code, and leaves code and real HTML alone", () => {
    const text = [
      'Click "Regenerate with <model>" or <sub>small</sub>, p<0.001.',
      "`deploy.sh <tag>` and [results](docs/RESULTS.md)",
      "```",
      "EMAIL_FROM=Compete <sign-in@mail.example>",
      "```",
      "    uv run evals.compare --runs <at> <at>",
      "Blocks marked ```` ```mermaid ```` and ``a `b` <c>`` stay as written; <d> doesn't.",
    ].join("\n");
    expect(rewriteLinks(text, "README.md").split("\n")).toEqual([
      'Click "Regenerate with &lt;model&gt;" or <sub>small</sub>, p<0.001.',
      "`deploy.sh <tag>` and [results](./results)",
      "```",
      "EMAIL_FROM=Compete <sign-in@mail.example>",
      "```",
      "    uv run evals.compare --runs <at> <at>",
      "Blocks marked ```` ```mermaid ```` and ``a `b` <c>`` stay as written; &lt;d&gt; doesn't.",
    ]);
  });
});
