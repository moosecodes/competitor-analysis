/**
 * Build-time pre-rendering (scripts/prerender.mjs): renders one public page of the real app,
 * in a simulated browser, and hands back its HTML once it has settled. Not part of the app
 * bundle: Vite builds it separately with `--ssr`.
 */
import { createRoot } from "react-dom/client";
import { createMemoryRouter, RouterProvider } from "react-router";
import { routes } from "./routes";

async function settled(container: HTMLElement): Promise<void> {
  let last = "";
  let still = 0;
  for (let i = 0; i < 100 && still < 4; i++) {
    await new Promise((resolve) => setTimeout(resolve, 25));
    const now = container.innerHTML;
    still = now && now === last ? still + 1 : 0;
    last = now;
  }
}

export async function render(path: string, container: HTMLElement): Promise<string> {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  const root = createRoot(container);
  root.render(<RouterProvider router={router} />);
  await settled(container);
  const html = container.innerHTML;
  root.unmount();
  return html;
}
