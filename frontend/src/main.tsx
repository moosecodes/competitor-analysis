import "@fontsource-variable/inter";
import "@fontsource-variable/source-serif-4";
import "./index.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { loadMeta } from "./hooks/useMeta";
import { reactErrorHandlers, startErrorTracking } from "./lib/errorTracking";
import { routes } from "./routes";

const router = createBrowserRouter(routes);

createRoot(document.getElementById("root")!, reactErrorHandlers).render(
  <StrictMode>
    <RouterProvider router={router} />
  </StrictMode>,
);

void loadMeta().then(startErrorTracking);
