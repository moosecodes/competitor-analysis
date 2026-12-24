import type { ReactNode } from "react";
import type { AccessEvent, Account, ApiKey, PlanRequest } from "../../api/types";
import { Clock, Code, Globe, Grid, Key, Mail, Presentation, Pulse, Stack, Table, User } from "../../components/icons";

/** Where the admin panel lives: a submenu of the admin's own account page. */
export const ADMIN = "/account/admin";

// `now` is captured when the data loads, so relative times render purely.
export type Data = {
  log: AccessEvent[];
  accounts: Account[];
  plans: PlanRequest[];
  keys: ApiKey[];
  now: Date;
};

export type SectionId =
  | "overview"
  | "users"
  | "visitors"
  | "activity"
  | "plans"
  | "reports"
  | "performance"
  | "quality"
  | "evals"
  | "keys"
  | "tasks";

/** The menu's groups, in order (the overview stands above them). */
export const GROUPS = ["People", "Reports", "Quality", "Operations"] as const;
export type Group = (typeof GROUPS)[number];

/** A section with more than one view: each at its own address under the section's
 * (/account/admin/reports/by-company), the first at the section's own. */
export interface View {
  id: string;
  label: string;
}

interface SectionInfo {
  id: SectionId;
  label: string;
  group?: Group;
  /** Under the title on the section's page, and on its overview card. */
  blurb: string;
  icon: (p: { width?: number; height?: number }) => ReactNode;
  count?: (data: Data) => number;
  /** The section explains itself on its page, so the blurb only shows on the overview. */
  ownIntro?: boolean;
  views?: View[];
}

export const SECTIONS: SectionInfo[] = [
  {
    id: "overview",
    label: "Overview",
    blurb: "Who's using the app this week, and where to look next.",
    icon: Grid,
  },
  {
    id: "users",
    group: "People",
    ownIntro: true,
    label: "Users",
    blurb:
      "Every account: who, plan and usage, activity, the reports it generated, and the IP addresses and browsers it used. Open a row to change its plan or terms.",
    icon: User,
    count: (d) => d.accounts.length,
  },
  {
    id: "visitors",
    group: "People",
    ownIntro: true,
    label: "Visitors",
    blurb: "Everyone who visits, signed in or not, by IP: visits, the latest one, the last page and browser.",
    icon: Globe,
  },
  {
    id: "activity",
    group: "People",
    label: "Activity",
    blurb: "Sign-ins, visits, report views and generations, newest first.",
    icon: Clock,
    count: (d) => d.log.length,
  },
  {
    id: "plans",
    group: "People",
    ownIntro: true,
    label: "Plan Requests",
    blurb: "Plans people chose on the pricing page.",
    icon: Mail,
    count: (d) => d.plans.length,
  },
  {
    id: "reports",
    group: "Reports",
    label: "Reports",
    blurb:
      "Every report ever generated: each version with the account that created it and how it did, or by company, every version in order and how its scores, rivals and findings changed.",
    icon: Stack,
    views: [
      { id: "", label: "All versions" },
      { id: "by-company", label: "By company" },
    ],
  },
  {
    id: "performance",
    group: "Quality",
    label: "Performance",
    blurb: "How reports are doing: time, cost, sources, the fact-check, failures, and the quality evals.",
    icon: Pulse,
  },
  {
    id: "quality",
    group: "Quality",
    label: "Model Quality",
    blurb:
      "How report quality is measured and how it moved: the evals explained for a first-time reader, then the benchmark over time, every experiment (kept or not) and the road to 90% judged precision.",
    icon: Presentation,
    views: [
      { id: "", label: "Explained" },
      { id: "results", label: "Results" },
    ],
  },
  {
    id: "evals",
    group: "Quality",
    label: "Eval Set",
    blurb:
      "The benchmark the evals run on: each case is a real report's evidence, replayed through the live pipeline, so runs differ by the change, never the web. Keep one case a company, and a spread of sectors.",
    icon: Table,
  },
  {
    id: "keys",
    group: "Operations",
    ownIntro: true,
    label: "API Keys",
    blurb: "Every key for the public API, its use, and keys you issue for others.",
    icon: Code,
    count: (d) => d.keys.length,
  },
  {
    id: "tasks",
    group: "Operations",
    label: "Server Tasks",
    blurb: "Run the server's maintenance commands from here: evals, exports, backups. Admins only, with progress.",
    icon: Key,
  },
];

export const sectionPath = (id: SectionId, view = "") =>
  id === "overview" ? ADMIN : `${ADMIN}/${id}${view ? `/${view}` : ""}`;

/** Sections merged into others: their old addresses lead to the same content in its new place. */
export const MOVED: Record<string, string> = {
  accounts: sectionPath("users"),
  history: sectionPath("reports", "by-company"),
  explained: sectionPath("quality"),
};
