import type { RouteObject } from "react-router";
import { AccessGate } from "./components/AccessGate";
import { Layout } from "./components/Layout";
import { AccountPage } from "./pages/AccountPage";
import { AdminPage } from "./pages/AdminPage";
import { PrivacyPage, TermsPage } from "./pages/LegalPage";
import { ArchivedReportPage } from "./pages/admin/ArchivedReportPage";
import { HistoryPage } from "./pages/HistoryPage";
import { HomePage } from "./pages/HomePage";
import { JobPage } from "./pages/JobPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { DocsPage } from "./pages/DocsPage";
import { KeysPage } from "./pages/KeysPage";
import { PricingPage } from "./pages/PricingPage";
import { ReportPage } from "./pages/ReportPage";
import { SharedReportPage } from "./pages/SharedReportPage";

export const routes: RouteObject[] = [
  // Public: no account needed.
  { path: "pricing", element: <PricingPage /> },
  { path: "docs", element: <DocsPage /> },
  { path: "terms", element: <TermsPage /> },
  { path: "privacy", element: <PrivacyPage /> },
  { path: "s/:token", element: <SharedReportPage /> }, // a shared report (backend/app/shares.py)
  {
    // Nothing below renders (or calls the API) until someone signs in; signed out, the gate
    // shows the landing page, /signup and /login instead (and the sample reports).
    element: <AccessGate />,
    children: [
      {
        element: <Layout />,
        children: [
          { index: true, element: <HomePage /> },
          { path: "r/:slug", element: <ReportPage /> },
          { path: "jobs/:jobId", element: <JobPage /> },
          { path: "history", element: <HistoryPage /> },
          { path: "history/:reportId", element: <ArchivedReportPage mine /> },
          { path: "admin/archive/:reportId", element: <ArchivedReportPage /> },
          { path: "admin/:section?", element: <AdminPage /> },
          { path: "keys", element: <KeysPage /> },
          { path: "account", element: <AccountPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];
