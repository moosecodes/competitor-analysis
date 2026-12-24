import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { mockApi } from "./mock/mockApi.ts";

// `npm run dev` proxies /api to the FastAPI server on :8000.
// `npm run dev:mock` serves a fictional sample report and a simulated job instead,
// so the UI can be developed without Redis, a worker or API keys.
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), ...(mode === "mock" ? [mockApi()] : [])],
  server: {
    proxy: mode === "mock" ? undefined : { "/api": { target: "http://localhost:8000", changeOrigin: false } },
  },
  // Source maps are never served (they'd give away the whole frontend source). With
  // SENTRY_SOURCEMAPS set (frontend/Dockerfile, when there's a Sentry token) they're written
  // without the comment that points browsers at them, uploaded to Sentry, then deleted.
  build: { sourcemap: process.env.SENTRY_SOURCEMAPS ? "hidden" : false },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
}));
