// The docs site at /docs (VitePress): the repo's README and docs/*.md, copied into content/
// by prepare.mjs, built into dist/docs/ by `npm run build` (before the app is pre-rendered).
//
// The site's Content-Security-Policy allows no inline scripts (deploy/Caddyfile), so the page
// data goes in a chunk of its own (metaChunk) and there's no light/dark toggle (its script is
// inline): the docs wear the Sunset theme (theme/style.css).
import { defineConfig } from "vitepress";

const repo = (process.env.VITE_REPO_URL || "https://github.com/moosecodes/competitor-analysis").replace(/\/$/, "");

/** GitHub's heading anchors, so the docs' links (written for GitHub) land on the same headings. */
export function slugify(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/<[^>]*>/g, "")
    .replace(/[^\p{L}\p{N}\s_-]/gu, "")
    .replace(/\s/g, "-");
}

export default defineConfig({
  title: "Compete docs",
  description: "How Compete works, how its output is measured, and how to run it.",
  base: "/docs/",
  srcDir: "content",
  outDir: "../dist/docs",
  cacheDir: ".vitepress/cache",
  cleanUrls: true,
  metaChunk: true,
  appearance: false,
  lastUpdated: false,
  // Links to code go to GitHub (prepare.mjs); any other link VitePress can't resolve fails the build.
  ignoreDeadLinks: "localhostLinks", // the development guide points at local servers
  markdown: {
    anchor: { slugify },
    // ```mermaid blocks stay as their source, marked for the theme to draw (theme/mermaid.ts) in
    // the browser; v-pre, as the source isn't a Vue template.
    config(md) {
      const fence = md.renderer.rules.fence!;
      md.renderer.rules.fence = (tokens, idx, options, env, self) => {
        const token = tokens[idx];
        if (token.info.trim() !== "mermaid") return fence(tokens, idx, options, env, self);
        return `<pre class="mermaid-source" v-pre>${md.utils.escapeHtml(token.content)}</pre>\n`;
      };
    },
  },
  // VitePress's one inline script picks the search key hint (Ctrl or the Mac key); the CSP would
  // block it, so it's left out, and the hint says Ctrl.
  transformHtml: (html) => html.replace(/<script id="check-mac-os">[\s\S]*?<\/script>/, ""),
  head: [["link", { rel: "icon", href: "/favicon.svg" }]],
  themeConfig: {
    siteTitle: "Compete docs",
    nav: [
      { text: "API reference", link: "/api", target: "_self" },
      { text: "Back to Compete", link: "../", target: "_self" },
    ],
    sidebar: [
      { text: "Overview", link: "/" },
      {
        text: "The product",
        items: [
          { text: "Compete as a product", link: "/product" },
          { text: "Architecture", link: "/architecture" },
          { text: "Design notes", link: "/design" },
          { text: "API reference", link: "/api", target: "_self" },
        ],
      },
      {
        text: "Measurement",
        items: [
          { text: "Results", link: "/results" },
          { text: "Case study", link: "/case-study" },
          { text: "Trained verifier", link: "/verifier" },
          { text: "Dataset card", link: "/dataset" },
        ],
      },
      {
        text: "Running it",
        items: [
          { text: "Development", link: "/development" },
          { text: "Deployment", link: "/deployment" },
          { text: "Incidents", link: "/incidents" },
        ],
      },
    ],
    outline: { level: [2, 3] },
    search: { provider: "local" },
    socialLinks: [{ icon: "github", link: repo }],
    footer: { message: "Written alongside the code; every figure comes from a recorded run." },
  },
});
