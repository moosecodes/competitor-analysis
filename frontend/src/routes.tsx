import type { RouteObject } from "react-router";
import { AccessGate } from "./components/AccessGate";
import { Layout } from "./components/Layout";
import { HomePage } from "./pages/HomePage";
import { NotFoundPage } from "./pages/NotFoundPage";

// Pages load on demand, each in a file of its own: the first load is the landing page (part of
// AccessGate, with sign-up and sign-in) or your reports list, not every screen of the app.
const lazy = {
  report: () => import("./pages/ReportPage").then((m) => ({ Component: m.ReportPage })),
  job: () => import("./pages/JobPage").then((m) => ({ Component: m.JobPage })),
  battlecard: () => import("./pages/BattlecardPage").then((m) => ({ Component: m.BattlecardPage })),
  shared: () => import("./pages/SharedReportPage").then((m) => ({ Component: m.SharedReportPage })),
  pricing: () => import("./pages/PricingPage").then((m) => ({ Component: m.PricingPage })),
  quality: () => import("./pages/QualityPage").then((m) => ({ Component: m.QualityPage })),
  docs: () => import("./pages/DocsPage").then((m) => ({ Component: m.DocsPage })),
  terms: () => import("./pages/LegalPage").then((m) => ({ Component: m.TermsPage })),
  privacy: () => import("./pages/LegalPage").then((m) => ({ Component: m.PrivacyPage })),
  history: () => import("./pages/HistoryPage").then((m) => ({ Component: m.HistoryPage })),
  myVersion: () =>
    import("./pages/admin/ArchivedReportPage").then((m) => ({ Component: () => <m.ArchivedReportPage mine /> })),
  archived: () => import("./pages/admin/ArchivedReportPage").then((m) => ({ Component: m.ArchivedReportPage })),
  admin: () => import("./pages/AdminPage").then((m) => ({ Component: m.AdminPage })),
  keys: () => import("./pages/KeysPage").then((m) => ({ Component: m.KeysPage })),
  account: () => import("./pages/AccountPage").then((m) => ({ Component: m.AccountPage })),
};

export const routes: RouteObject[] = [
  // Public: no account needed.
  { path: "pricing", lazy: lazy.pricing },
  { path: "quality", lazy: lazy.quality },
  { path: "docs", lazy: lazy.docs },
  { path: "terms", lazy: lazy.terms },
  { path: "privacy", lazy: lazy.privacy },
  { path: "s/:token", lazy: lazy.shared }, // a shared report (backend/app/shares.py)
  {
    // Nothing below renders (or calls the API) until someone signs in; signed out, the gate
    // shows the landing page, /signup and /login instead (and the sample reports).
    element: <AccessGate />,
    children: [
      {
        element: <Layout />,
        children: [
          { index: true, element: <HomePage /> },
          { path: "r/:slug", lazy: lazy.report },
          { path: "r/:slug/battlecard/:rival", lazy: lazy.battlecard },
          { path: "jobs/:jobId", lazy: lazy.job },
          { path: "history", lazy: lazy.history },
          { path: "history/:reportId", lazy: lazy.myVersion },
          { path: "admin/archive/:reportId", lazy: lazy.archived },
          { path: "admin/:section?", lazy: lazy.admin },
          { path: "keys", lazy: lazy.keys },
          { path: "account", lazy: lazy.account },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];
