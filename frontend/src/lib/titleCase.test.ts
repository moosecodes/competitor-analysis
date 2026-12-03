import { describe, expect, it } from "vitest";
import { titleCase } from "./titleCase";

describe("titleCase", () => {
  it.each([
    ["Key findings", "Key Findings"],
    ["Reports are AI-generated", "Reports Are AI-Generated"],
    ["Objections, and How to Answer Them", "Objections, and How to Answer Them"],
    ["NVIDIA vs AMD", "NVIDIA vs AMD"],
    ["Already have an account? sign in", "Already Have an Account? Sign In"],
    ["Ask About nvidia.com", "Ask About nvidia.com"],
    ["What It Can't do", "What It Can't Do"],
    ["the market", "The Market"],
    ["Make cross-platform discovery simpler", "Make Cross-Platform Discovery Simpler"],
    ["iPhone sales in 2026", "iPhone Sales in 2026"],
  ])("%s → %s", (text, expected) => {
    expect(titleCase(text)).toBe(expected);
  });
});
