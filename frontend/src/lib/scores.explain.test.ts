import { describe, expect, it } from "vitest";

import type { CompanyProfile, DimensionScore } from "../api/types";
import { explainScore, isThin } from "./scores";

function company(scores: [DimensionScore["dimension"], number, string?, boolean?][]): CompanyProfile {
  return {
    name: "Schneider Electric SE",
    is_target: true,
    tagline: "",
    description: "",
    strengths: [],
    weaknesses: [],
    scores: scores.map(([dimension, score, rationale = "Evidence.", thin]) => ({ dimension, score, rationale, thin })),
  } as unknown as CompanyProfile;
}

// Schneider Electric's scores in the live report (7 Dec 2026), which predates the thin flag
const schneider = company([
  ["Market position", 6, "Grew 14%, but no dependable market-share comparison."],
  ["Product portfolio", 8],
  ["Technology & innovation", 5, "The evidence cites EcoStruxure but is thin on technology advancement."],
  ["Pricing power", 5, "The evidence is thin on margins and the ability to sustain price increases."],
  ["Operations & supply chain", 9],
  ["Brand & customer sentiment", 5, "The evidence is thin on broad brand awareness."],
]);

describe("why a company's score is what it is", () => {
  it("explains a leader's 6.3 rather than a 10", () => {
    expect(explainScore(schneider, true)).toBe(
      "A 10 means the clear leader in its market on all 6 dimensions. " +
        "Schneider Electric SE is the clear leader on Operations (9), among the strongest on Products (8) and " +
        "middle of the pack on Market, Technology, Pricing and Brand (5–6). " +
        "3 of those are cautious 5s: the sources said little about them. " +
        "The scale is the same in every report, so leading this field makes it first, not a 10.",
    );
  });

  it("counts thin scores by the flag, or by the rationale on older reports", () => {
    expect(isThin({ dimension: "Pricing power", score: 5, rationale: "The evidence is thin on margins." })).toBe(true);
    expect(isThin({ dimension: "Pricing power", score: 5, rationale: "Margins of 18%.", thin: true })).toBe(true);
    expect(isThin({ dimension: "Pricing power", score: 5, rationale: "The evidence is thin.", thin: false })).toBe(false);
    expect(isThin({ dimension: "Pricing power", score: 5, rationale: "Margins of 18%." })).toBe(false);
    expect(isThin({ dimension: "Pricing power", score: 7, rationale: "Thin margins, but rising prices." })).toBe(false);
  });

  it("doesn't call a company that trails the field first", () => {
    const even = company([
      ["Market position", 5],
      ["Product portfolio", 5],
      ["Technology & innovation", 5],
      ["Pricing power", 5],
      ["Operations & supply chain", 5],
      ["Brand & customer sentiment", 5],
    ]);
    const text = explainScore(even, false);
    expect(text).toContain("is middle of the pack on every dimension (5).");
    expect(text).toMatch(/The scale is the same in every report\.$/);
    expect(text).not.toContain("first");
  });
});
