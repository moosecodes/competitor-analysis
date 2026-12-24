// Lint rules for the frontend (npm run lint; CI runs it too): ESLint's and typescript-eslint's
// recommended rules, React's hook rules, and a check that keeps hot reload working.
import js from "@eslint/js";
import reactHooks from "eslint-plugin-react-hooks";
import reactRefresh from "eslint-plugin-react-refresh";
import globals from "globals";
import tseslint from "typescript-eslint";

export default tseslint.config(
  // The production build isn't linted
  { ignores: ["dist", "build-ssr", "docs-site/content", "docs-site/.vitepress/cache"] },
  {
    extends: [js.configs.recommended, ...tseslint.configs.recommended],
    files: ["**/*.{ts,tsx}"],
    // Browser globals for the app, Node's for the config, mock API and scripts
    languageOptions: { ecmaVersion: 2023, globals: { ...globals.browser, ...globals.node } },
    plugins: { "react-hooks": reactHooks, "react-refresh": reactRefresh },
    rules: {
      // Hooks called unconditionally, with complete dependency lists
      ...reactHooks.configs.recommended.rules,
      // A file that exports components should export only components (and constants), so
      // Vite can hot-reload it without losing state
      "react-refresh/only-export-components": ["warn", { allowConstantExport: true }],
    },
  },
  {
    // The Node build scripts (prerendering, the docs site's preparation and link check):
    // ESLint's recommended rules, with Node's globals.
    extends: [js.configs.recommended],
    files: ["**/*.{js,mjs}"],
    languageOptions: { ecmaVersion: 2023, sourceType: "module", globals: globals.node },
  },
  {
    // Browser code: the theme script the page loads before React, and the pre-render, which
    // renders the pages in jsdom (its window's globals).
    files: ["public/**/*.js", "scripts/prerender.mjs"],
    languageOptions: { globals: { ...globals.browser, ...globals.node } },
  },
  {
    files: ["public/**/*.js"],
    languageOptions: { sourceType: "script" },
  },
);
