import { DIMENSIONS, type Dimension } from "../../api/types";

/**
 * What the landing page shows: one real report this app generated (NVIDIA, 27 Nov 2026,
 * gpt-6-luna) and the averages of the 12 test reports run that day. Nothing here is
 * invented; update it from a newer report when the pipeline changes.
 */

export interface SampleCompany {
  name: string;
  scores: Record<Dimension, number>;
}

const scored = (name: string, values: number[]): SampleCompany => ({
  name,
  scores: Object.fromEntries(DIMENSIONS.map((d, i) => [d, values[i] ?? 5])) as Record<Dimension, number>,
});

export const SAMPLE = {
  company: "NVIDIA",
  sector: "Semiconductors & AI computing",
  seconds: 56,
  searches: 17,
  rounds: 2,
  sources: 23,
  points: 46,
  target: scored("NVIDIA", [10, 10, 10, 10, 7, 9]),
  rivals: [scored("AMD", [5, 7, 7, 5, 6, 6]), scored("Broadcom", [6, 7, 7, 7, 6, 6]), scored("Google", [5, 6, 7, 6, 6, 6])],
  finding: {
    text: "NVIDIA reported $215.9 billion in fiscal 2026 revenue; in Q2 FY2027, revenue was $96.2 billion and Data Center made up 93%.",
    sources: [
      { id: 1, domain: "midgardfinance.com", title: "NVIDIA Revenue by Segment, Data Center Growth and Gross Margin" },
      { id: 2, domain: "nvidianews.nvidia.com", title: "NVIDIA Announces Financial Results for Fiscal 2026" },
    ],
  },
  swot: [
    { label: "Strengths", text: "Leading accelerator scale with CUDA and a full-stack AI infrastructure platform." },
    { label: "Weaknesses", text: "Highly exposed to Data Center demand: 93% of Q2 FY2027 revenue." },
    { label: "Opportunities", text: "Expand multi-source packaging, substrate and testing capacity." },
    { label: "Threats", text: "Export restrictions can limit sales and push customers to design around U.S. chips." },
  ],
} as const;

/** Averages across the 12 test reports (NVIDIA, Stripe and Spotify, four runs each). */
export const AVERAGES = { seconds: 60, sources: 26, searches: 18, pctCited: 100 } as const;

export const SHORT_LABEL: Record<Dimension, string> = {
  "Market position": "Market",
  "Product portfolio": "Products",
  "Technology & innovation": "Technology",
  "Pricing power": "Pricing",
  "Operations & supply chain": "Operations",
  "Brand & customer sentiment": "Brand",
};
