// After `vite build`: pre-renders the public pages into the built site, for search engines
// and link previews that don't run JavaScript.
//
// Each page is rendered by the real app (build-ssr/prerender.js, from src/prerender.tsx) in a
// simulated browser (jsdom), signed out, with no data from the API. Its <title>, description,
// canonical URL and preview tags (which the page sets itself, with usePageMeta) replace the
// "seo:page" region of dist/index.html, and its HTML goes in the "seo:content" <noscript>:
// browsers running JavaScript ignore it, so visitors see exactly the app as before. The
// result is dist/index.html (home) and dist/<page>/index.html, which Caddy serves first.
import { mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { JSDOM } from "jsdom";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const DIST = join(ROOT, "dist");
const SITE = process.env.PUBLIC_SITE_URL || "https://compete.moosecodes.net";
export const PAGES = ["/", "/pricing", "/quality", "/docs/api", "/terms", "/privacy", "/signup"];

const template = readFileSync(join(DIST, "index.html"), "utf8");
const dom = new JSDOM("<!doctype html><html><head></head><body></body></html>", {
  url: `${SITE}/`,
  pretendToBeVisual: true,
});
const { window } = dom;

// The browser the app expects, as far as rendering a page needs.
for (const key of Object.getOwnPropertyNames(window)) {
  if (!(key in globalThis)) {
    try {
      globalThis[key] = window[key];
    } catch {
      // a few window properties can't be copied; nothing the app uses
    }
  }
}
for (const key of ["window", "document", "navigator", "location", "history", "localStorage", "sessionStorage"]) {
  Object.defineProperty(globalThis, key, { value: key === "window" ? window : window[key], configurable: true });
}
window.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
window.scrollTo = () => {};
// Signed out, and no data: the page as a first-time visitor sees it before anything loads.
const json = (status, body) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } }));
globalThis.fetch = window.fetch = (url) => {
  const path = String(url);
  if (path === "/api/access") return json(200, { required: true, granted: false, role: null, google: true, email: true });
  if (path === "/api/reports") return json(200, { featured: [], recent: [] });
  return json(404, { detail: "Not found." });
};

const { render } = await import(join(ROOT, "build-ssr", "prerender.js"));

/** Replaces what's between <!-- name --> and <!-- /name --> in `html`. */
function region(html, name, content) {
  const start = html.indexOf(`<!-- ${name} -->`);
  const end = html.indexOf(`<!-- /${name} -->`);
  if (start < 0 || end < 0) throw new Error(`index.html has no ${name} region`);
  return html.slice(0, start + `<!-- ${name} -->`.length) + "\n" + content + "\n    " + html.slice(end);
}

const escape = (text) => text.replaceAll("&", "&amp;").replaceAll('"', "&quot;").replaceAll("<", "&lt;");

for (const page of PAGES) {
  dom.reconfigure({ url: `${SITE}${page}` });
  document.head.innerHTML = "";
  document.body.innerHTML = '<div id="root"></div>';
  const html = await render(page, document.getElementById("root"));
  if (!html.includes("<h1")) throw new Error(`${page} rendered without a heading: check the pre-render`);

  const meta = (selector) => document.head.querySelector(selector)?.getAttribute("content") ?? "";
  const tags = [
    `<title>${escape(document.title)}</title>`,
    `<meta name="description" content="${escape(meta('meta[name="description"]'))}" />`,
    `<link rel="canonical" href="${escape(document.head.querySelector('link[rel="canonical"]')?.href ?? `${SITE}${page}`)}" />`,
    `<meta property="og:title" content="${escape(meta('meta[property="og:title"]'))}" />`,
    `<meta property="og:description" content="${escape(meta('meta[property="og:description"]'))}" />`,
    `<meta property="og:url" content="${escape(meta('meta[property="og:url"]'))}" />`,
    `<meta name="twitter:title" content="${escape(meta('meta[name="twitter:title"]'))}" />`,
    `<meta name="twitter:description" content="${escape(meta('meta[name="twitter:description"]'))}" />`,
  ];
  if (meta('meta[name="robots"]')) tags.push(`<meta name="robots" content="${escape(meta('meta[name="robots"]'))}" />`);

  let out = region(template, "seo:page", tags.map((t) => `    ${t}`).join("\n"));
  out = region(out, "seo:content", `    <noscript>${html}</noscript>`);
  const file = page === "/" ? join(DIST, "index.html") : join(DIST, page.slice(1), "index.html");
  mkdirSync(dirname(file), { recursive: true });
  writeFileSync(file, out);
  console.log(`pre-rendered ${page} (${Math.round(html.length / 1024)} KB): ${document.title}`);
}

rmSync(join(ROOT, "build-ssr"), { recursive: true, force: true });
process.exit(0); // timers left by the app (none needed now) shouldn't keep the build waiting
