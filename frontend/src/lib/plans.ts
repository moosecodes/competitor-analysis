/**
 * The plans on the pricing page: edit prices and features here. Plan ids must match the
 * API's (`PlanId` in backend/app/plans.py).
 *
 * Sizing: a report costs about $0.43 to make (mostly web search), so Pro's 30 reports are
 * at most ~$13 of cost against $39, and Team's 150 ~$65 against $149. Pro and Team are paid by
 * card through Stripe; Enterprise is sold by hand (the admin sets the plan and its terms).
 * The limits must match backend/app/billing.py and the backend's settings.
 */

export type PlanId = "starter" | "pro" | "team" | "enterprise";
export type Billing = "monthly" | "annual";

export interface Plan {
  id: PlanId;
  name: string;
  blurb: string;
  /** Per month, in dollars; null for "Custom". */
  monthly: number | null;
  /** Per month when billed annually. */
  annual: number | null;
  cta: string;
  popular?: boolean;
  features: string[];
}

export const PLANS: Plan[] = [
  {
    id: "starter",
    name: "Starter",
    blurb: "Try it on the companies you care about.",
    monthly: 0,
    annual: 0,
    cta: "Get Started",
    features: [
      "200 free credits: 2 reports, no card needed",
      "2 rivals profiled per report",
      "Every claim fact-checked",
      "10 questions a month about your reports",
      "PDF of every report, and emailed to you",
      "Your report history, kept",
    ],
  },
  {
    id: "pro",
    name: "Pro",
    blurb: "For founders and product managers who track their market.",
    monthly: 39,
    annual: 32,
    cta: "Choose Pro",
    popular: true,
    features: [
      "3,000 credits a month: 30 reports",
      "Up to 4 rivals, plus SWOT, risks and recommendations",
      "Every source, linked from every claim",
      "A battlecard for every rival",
      "Ask your reports anything: 300 questions a month",
      "Watch 5 companies, weekly or monthly",
      "Track 10 companies: daily signals of what changed",
      "“What changed” by email and Slack",
      "Public API with your own keys",
      "Everything in Starter",
    ],
  },
  {
    id: "team",
    name: "Team",
    blurb: "For teams that research their market every week.",
    monthly: 149,
    annual: 124,
    cta: "Choose Team",
    features: [
      "Up to 10 people, one shared plan",
      "15,000 credits a month for the team: 150 reports",
      "Everyone opens everyone's reports and battlecards",
      "3,000 questions a month, shared",
      "Watch 25 companies, weekly or monthly",
      "Track 50 companies: daily signals of what changed",
      "Usage by person, with a CSV export",
      "Everything in Pro",
    ],
  },
  {
    id: "enterprise",
    name: "Enterprise",
    blurb: "Research at scale, on your terms.",
    monthly: null,
    annual: null,
    cta: "Talk to us",
    features: [
      "Up to 100 people, with team admins",
      "No monthly credit limit",
      "Compare up to 8 chosen competitors",
      "Watch up to 100 companies",
      "Track up to 200 companies for signals",
      "Limits set to your agreement",
      "Everything in Team",
    ],
  },
];

/** A cell in the comparison table: included, not included, or a value. */
export type Cell = boolean | string;

export const COMPARISON: { group: string; rows: { label: string; values: [Cell, Cell, Cell, Cell] }[] }[] = [
  {
    group: "Research",
    rows: [
      { label: "Credits", values: ["200 in total", "3,000 a month", "15,000 a month", "No limit"] },
      { label: "A report (new, or one someone already made)", values: ["100 credits", "100 credits", "100 credits", "Included"] },
      { label: "Reading an AI-written article, the first time", values: ["10 credits", "10 credits", "10 credits", "Included"] },
      { label: "Rivals profiled per report", values: ["2", "Up to 4", "Up to 4", "Up to 8, chosen"] },
      { label: "Live web research by a team of AI agents", values: [true, true, true, true] },
      { label: "Every cited claim fact-checked", values: [true, true, true, true] },
      { label: "Every claim's sources, linked", values: [false, true, true, true] },
      { label: "Opening your own and your team's reports, and the samples", values: ["Free", "Free", "Free", "Free"] },
      { label: "Questions about a report, answered from its sources", values: ["10 a month", "300 a month", "3,000 a month", "No limit"] },
    ],
  },
  {
    group: "Reports",
    rows: [
      { label: "Radar, rankings and score matrix", values: [true, true, true, true] },
      { label: "SWOT, risks and recommendations", values: [false, true, true, true] },
      { label: "A battlecard for every rival (and as a PDF)", values: [false, true, true, true] },
      { label: "Score trends and what changed between versions", values: [true, true, true, true] },
      { label: "PDF of every report", values: [true, true, true, true] },
      { label: "Report history, every version kept", values: [true, true, true, true] },
      { label: "Private to your account (or your team)", values: [true, true, true, true] },
      { label: "Public share links (no account needed to read)", values: [true, true, true, true] },
      { label: "Each new report emailed as a PDF", values: [true, true, true, true] },
    ],
  },
  {
    group: "Teams",
    rows: [
      { label: "People on the plan", values: ["1", "1", "Up to 10", "Up to 100"] },
      { label: "Shared reports and history", values: [false, false, true, true] },
      { label: "One allowance for the whole team", values: [false, false, true, true] },
      { label: "Invite and remove people", values: [false, false, true, true] },
      { label: "Team admins who manage people", values: [false, false, false, true] },
      { label: "Usage by person, with CSV export", values: [false, false, true, true] },
      { label: "Limits set to your agreement", values: [false, false, false, true] },
    ],
  },
  {
    group: "Monitoring and API",
    rows: [
      { label: "Companies watched (re-researched weekly or monthly)", values: [false, "5", "25", "100"] },
      { label: "Companies tracked (signals, checked daily)", values: [false, "10", "50", "200"] },
      { label: "“What changed” by email and Slack", values: [false, true, true, true] },
      { label: "Public API (read and start reports)", values: [false, true, true, true] },
      { label: "Billing", values: ["Free", "Card, monthly or yearly", "Card, monthly or yearly", "Custom, by invoice"] },
    ],
  },
];

export const findPlan = (id: string | null): Plan | undefined => PLANS.find((p) => p.id === id);

export function priceOf(plan: Plan, billing: Billing): number | null {
  return billing === "annual" ? plan.annual : plan.monthly;
}

/** "$384 billed annually", or null for free and custom plans. */
export function yearlyNote(plan: Plan): string | null {
  return plan.annual ? `$${(plan.annual * 12).toLocaleString("en-US")} billed annually` : null;
}

/** How much the annual price saves at most, in percent (for the toggle's label). */
export const ANNUAL_SAVING = Math.max(
  ...PLANS.filter((p) => p.monthly && p.annual).map((p) => Math.round((1 - p.annual! / p.monthly!) * 100)),
);
