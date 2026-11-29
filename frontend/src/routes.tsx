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

export const routes: RouteObject[] = [
  // Public: no access code needed.
  { path: "pricing", element: <PricingPage /> },
  { path: "docs", element: <DocsPage /> },
  { path: "terms", element: <TermsPage /> },
  { path: "privacy", element: <PrivacyPage /> },
  {
    // Nothing below renders (or calls the API) until the access code is accepted.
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
