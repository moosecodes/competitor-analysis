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

/** Averages of the test reports run with the researcher agents and the fact-check, 30 Nov 2026:
 * NVIDIA 81 s, 21 searches, 28 sources; Stripe 84 s, 22, 36; Spotify 92 s, 22, 38. Every point cited. */
export const AVERAGES = { seconds: 86, sources: 34, searches: 22, pctCited: 100 } as const;

export { SHORT_LABEL } from "../../lib/scores";

/**
 * How one real report was made, replayed beside the radar on the landing page: the Anthropic
 * report of 1 Dec 2026 (gpt-6-luna, the researcher agents), from its saved stats. Its queries are
 * stored in researcher order, which gives each researcher's searches (each query here is the
 * start of the real one, cut to fit); the fact-check's figures are its own. Nothing here is invented; update it from a newer featured report when it changes.
 */
export const RUN = {
  company: "Anthropic",
  slug: "anthropic-pbc",
  date: "1 Dec 2026",
  website: "anthropic.com",
  seconds: 121,
  sources: 39,
  checked: 58,
  backed: 54,
  corrected: 4,
  removed: 0,
  researchers: [
    {
      name: "Anthropic",
      target: true,
      queries: [
        "Anthropic Claude 2026 market share enterprise generative AI revenue valuation",
        "Anthropic Claude models products pricing API plans 2026 official",
        "Anthropic 2026 compute supply chain Amazon Google Microsoft chips data centers",
        "Anthropic Claude customer sentiment reviews enterprise adoption 2026 reliability",
        "Anthropic 2026 strategy launches safety technology research interpretability",
      ],
    },
    {
      name: "OpenAI",
      target: false,
      queries: [
        "OpenAI 2026 revenue valuation ChatGPT users market share enterprise customers",
        "OpenAI products API pricing GPT-5 ChatGPT business pricing official 2026",
        "OpenAI 2026 infrastructure compute supply chain data center partnerships chips",
        "OpenAI compared Anthropic Claude enterprise adoption customer sentiment brand 2026",
      ],
    },
    {
      name: "Google DeepMind",
      target: false,
      queries: [
        "Google DeepMind Gemini latest models 2026 market share AI enterprise pricing",
        "Google Gemini market share enterprise AI adoption customer sentiment 2025 2026",
        "site:deepmind.google Gemini models products latest announcements capabilities",
        "site:abc.xyz 2025 2026 quarterly results Google Cloud AI infrastructure supply chain",
      ],
    },
    {
      name: "xAI",
      target: false,
      queries: [
        "xAI 2026 Grok market share users revenue valuation funding data center Colossus",
        "xAI Grok pricing API models features 2026 official x.ai",
        "Grok xAI vs Anthropic Claude enterprise adoption benchmark sentiment 2026",
        "site:x.ai Grok products API pricing model, business plans, company strategy",
      ],
    },
    {
      name: "Meta AI",
      target: false,
      queries: [
        "Meta Llama latest model 2026 business strategy pricing adoption downloads",
        "Meta Platforms 2025 annual report AI infrastructure capex Llama supply chain 2026",
        "Meta AI app users sentiment reviews Llama enterprise adoption 2025 2026",
        "site:ai.meta.com latest Llama models, Meta AI products, pricing, business and developer",
      ],
    },
  ],
} as const;
