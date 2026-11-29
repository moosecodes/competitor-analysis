import type { RouteObject } from "react-router";
import { AccessGate } from "./components/AccessGate";
import { Layout } from "./components/Layout";
import { AdminPage } from "./pages/AdminPage";
import { HomePage } from "./pages/HomePage";
import { JobPage } from "./pages/JobPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PricingPage } from "./pages/PricingPage";
import { ReportPage } from "./pages/ReportPage";

export const routes: RouteObject[] = [
  // Public: no access code needed.
  { path: "pricing", element: <PricingPage /> },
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
          { path: "admin", element: <AdminPage /> },
          { path: "*", element: <NotFoundPage /> },
        ],
      },
    ],
  },
];
