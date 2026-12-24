import type { ReactNode } from "react";
import type { AccessEvent, Account, ApiKey, PlanRequest } from "../../api/types";
import { Check, Clock, Code, Globe, Grid, Key, Mail, Presentation, Pulse, Stack, Table, User } from "../../components/icons";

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
  | "accounts"
  | "activity"
  | "reports"
  | "performance"
  | "quality"
  | "explained"
  | "evals"
  | "history"
  | "keys"
  | "plans"
  | "tasks";

interface SectionInfo {
  id: SectionId;
  label: string;
  /** Under the title on the section's page, and on its overview card. */
  blurb: string;
  icon: (p: { width?: number; height?: number }) => ReactNode;
  count?: (data: Data) => number;
  /** The section explains itself on its page, so the blurb only shows on the overview. */
  ownIntro?: boolean;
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
    ownIntro: true,
    label: "Users",
    blurb: "Every account: who, plan and usage, activity, and the IP addresses and browsers used.",
    icon: User,
    count: (d) => d.accounts.length,
  },
  {
    id: "visitors",
    ownIntro: true,
    label: "Visitors",
    blurb: "Everyone who visits, signed in or not, by IP: visits, the latest one, the last page and browser.",
    icon: Globe,
  },
  {
    id: "accounts",
    ownIntro: true,
    label: "Accounts",
    blurb: "Everyone who signed in, and the reports each one generated.",
    icon: User,
    count: (d) => d.accounts.length,
  },
  {
    id: "activity",
    ownIntro: true,
    label: "Activity",
    blurb: "Sign-ins, visits, report views and generations, newest first.",
    icon: Pulse,
    count: (d) => d.log.length,
  },
  {
    id: "reports",
    ownIntro: true,
    label: "All Reports",
    blurb: "Every report ever generated, with the account that created it, its rivals and how it did.",
    icon: Stack,
  },
  {
    id: "performance",
    label: "Performance",
    blurb: "How reports are doing: time, cost, sources, the fact-check, failures, and the quality evals.",
    icon: Pulse,
  },
  {
    id: "quality",
    label: "Model Quality",
    blurb:
      "How report quality is measured and how it moved: the benchmark over time, every experiment (kept or not) with its numbers, and the road to 90% judged precision.",
    icon: Presentation,
  },
  {
    id: "explained",
    label: "Evals, Explained",
    blurb:
      "The evals for a first-time reader: what one run does, what each number means, where quality stands against the target, and which changes made a real difference.",
    icon: Check,
  },
  {
    id: "evals",
    label: "Eval Set",
    blurb:
      "The benchmark the evals run on: each case is a real report's evidence, replayed through the live pipeline, so runs differ by the change, never the web. Keep one case a company, and a spread of sectors.",
    icon: Table,
  },
  {
    id: "history",
    ownIntro: true,
    label: "Report History",
    blurb: "Every version of every company's report, in order: how scores, rivals and findings changed.",
    icon: Clock,
  },
  {
    id: "keys",
    ownIntro: true,
    label: "API Keys",
    blurb: "Every key for the public API, its use, and keys you issue for others.",
    icon: Code,
    count: (d) => d.keys.length,
  },
  {
    id: "plans",
    ownIntro: true,
    label: "Plan Requests",
    blurb: "Plans people chose on the pricing page.",
    icon: Mail,
    count: (d) => d.plans.length,
  },
  {
    id: "tasks",
    label: "Server Tasks",
    blurb: "Run the server's maintenance commands from here: evals, exports, backups. Admins only, with progress.",
    icon: Key,
  },
];

export const sectionPath = (id: SectionId) => (id === "overview" ? ADMIN : `${ADMIN}/${id}`);
