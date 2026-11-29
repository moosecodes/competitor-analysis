/**
 * The plans on the pricing page: edit prices and features here. Plan ids must match the
 * API's (`PlanId` in backend/app/plans.py).
 *
 * Sizing: a report costs about $0.30 to make (mostly web search), so Pro's 30 reports are
 * ~$9 of cost against $29, and Team's 150 are ~$45 against $99.
 */

export type PlanId = "starter" | "pro" | "team" | "enterprise";
export type Billing = "monthly" | "annual";

export interface Plan {
  id: PlanId;
  name: string;
  blurb: string;
  /** Per month, in dollars; null for "Custom". */
  monthly: number | null;
  /** Per month when billed yearly. */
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
    cta: "Request an invite",
    features: ["3 reports a month", "3–5 rivals scored per report", "Every claim cited", "PDF export", "Reports kept 7 days"],
  },
  {
    id: "pro",
    name: "Pro",
    blurb: "For founders and product managers who track their market.",
    monthly: 29,
    annual: 24,
    cta: "Choose Pro",
    popular: true,
    features: [
      "30 reports a month",
      "Regenerate any report, any time",
      "Private to your account",
      "API access",
      "Reports kept 90 days",
      "Email support",
    ],
  },
  {
    id: "team",
    name: "Team",
    blurb: "For product, sales and strategy teams.",
    monthly: 99,
    annual: 79,
    cta: "Choose Team",
    features: ["150 reports a month, shared", "Up to 5 seats", "Shared team library", "Priority queue", "Reports kept a year"],
  },
  {
    id: "enterprise",
    name: "Enterprise",
    blurb: "Research at scale, with your own data sources.",
    monthly: null,
    annual: null,
    cta: "Talk to us",
    features: ["Unlimited reports", "SSO and audit log", "Custom data sources", "Dedicated support and SLA", "Invoice billing"],
  },
];

/** A cell in the comparison table: included, not included, or a value. */
export type Cell = boolean | string;

export const COMPARISON: { group: string; rows: { label: string; values: [Cell, Cell, Cell, Cell] }[] }[] = [
  {
    group: "Research",
    rows: [
      { label: "Reports per month", values: ["3", "30", "150, shared", "Unlimited"] },
      { label: "Rivals scored per report", values: ["3–5", "3–5", "3–5", "3–5"] },
      { label: "Live web research with self-review", values: [true, true, true, true] },
      { label: "A source cited for every claim", values: [true, true, true, true] },
      { label: "Regenerate with fresh data", values: ["After 24 hours", "Any time", "Any time", "Any time"] },
      { label: "Custom data sources", values: [false, false, false, true] },
    ],
  },
  {
    group: "Reports",
    rows: [
      { label: "Radar, rankings and score matrix", values: [true, true, true, true] },
      { label: "PDF export", values: [true, true, true, true] },
      { label: "API access (read and start reports)", values: [false, true, true, true] },
      { label: "Private to your account", values: [true, true, true, true] },
      { label: "Report history", values: ["7 days", "90 days", "1 year", "Custom"] },
    ],
  },
  {
    group: "Team and support",
    rows: [
      { label: "Seats", values: ["1", "1", "Up to 5", "Unlimited"] },
      { label: "Shared team library", values: [false, false, true, true] },
      { label: "Priority queue", values: [false, false, true, true] },
      { label: "SSO and audit log", values: [false, false, false, true] },
      { label: "Support", values: ["Community", "Email", "Priority email", "Dedicated, with SLA"] },
    ],
  },
];

export const findPlan = (id: string | null): Plan | undefined => PLANS.find((p) => p.id === id);

export function priceOf(plan: Plan, billing: Billing): number | null {
  return billing === "annual" ? plan.annual : plan.monthly;
}

/** "$288 billed yearly", or null for free and custom plans. */
export function yearlyNote(plan: Plan): string | null {
  return plan.annual ? `$${(plan.annual * 12).toLocaleString("en-US")} billed yearly` : null;
}

/** How much the annual price saves at most, in percent (for the toggle's label). */
export const ANNUAL_SAVING = Math.max(
  ...PLANS.filter((p) => p.monthly && p.annual).map((p) => Math.round((1 - p.annual! / p.monthly!) * 100)),
);
