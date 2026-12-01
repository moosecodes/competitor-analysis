import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vitest/config";
import { mockApi } from "./mock/mockApi";

// `npm run dev` proxies /api to the FastAPI server on :8000.
// `npm run dev:mock` serves a fictional sample report and a simulated job instead,
// so the UI can be developed without Redis, a worker or API keys.
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), ...(mode === "mock" ? [mockApi()] : [])],
  server: {
    proxy: mode === "mock" ? undefined : { "/api": { target: "http://localhost:8000", changeOrigin: false } },
  },
  // No source maps: production would serve them, and with them the whole frontend source.
  build: { sourcemap: false },
  test: {
    environment: "jsdom",
    setupFiles: ["./src/test/setup.ts"],
    css: false,
  },
}));
