import "@fontsource-variable/inter";
import "@fontsource-variable/source-serif-4";
import "./index.css";

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { ConsentBanner } from "./components/ConsentBanner";
import { loadMeta } from "./hooks/useMeta";
import { initAnalytics, page } from "./lib/analytics";
import { reactErrorHandlers, startErrorTracking } from "./lib/errorTracking";
import { routes } from "./routes";

const router = createBrowserRouter(routes);

createRoot(document.getElementById("root")!, reactErrorHandlers).render(
  <StrictMode>
    <RouterProvider router={router} />
    <ConsentBanner />
  </StrictMode>,
);

void loadMeta().then((meta) => {
  void startErrorTracking(meta);
  initAnalytics(meta);
});
// a page view for each move inside the app (the first one is sent when analytics starts)
router.subscribe((state) => page(state.location.pathname));
