// After `vitepress build`: every link from a docs page to the site's own pages must land
// somewhere, so a link VitePress rewrote by mistake (say /docs/docs/api, from its base) fails
// the build instead of shipping a 404. The app's pages count (the API reference and the home).
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { dirname, join, posix } from "node:path";
import { fileURLToPath } from "node:url";

const DIST = join(dirname(fileURLToPath(import.meta.url)), "..", "dist", "docs");
const APP = new Set(["/", "/docs/api"]); // the app's pages the docs link to

function lands(path) {
  if (APP.has(path)) return true;
  if (!path.startsWith("/docs/")) return false;
  const file = path.slice("/docs/".length).replace(/\/$/, "/index");
  return [file, `${file}.html`].some((f) => f && existsSync(join(DIST, f))) || path === "/docs/";
}

const broken = [];
for (const page of readdirSync(DIST).filter((f) => f.endsWith(".html") && f !== "404.html")) {
  const html = readFileSync(join(DIST, page), "utf8");
  const here = `/docs/${page.replace(/(index)?\.html$/, "")}`;
  for (const [, href] of html.matchAll(/<a\b[^>]*\bhref="([^"#?]*)/g)) {
    if (!href || /^[a-z]+:|^\/\//i.test(href)) continue; // in-page anchors, other sites
    const folder = here.endsWith("/") ? here : posix.dirname(here); // /docs/ for the home page
    const path = href.startsWith("/") ? href : posix.normalize(posix.join(folder, href));
    if (!lands(path)) broken.push(`${page}: ${href}`);
  }
}
if (broken.length) {
  console.error(`docs: links to pages that don't exist:\n  ${[...new Set(broken)].join("\n  ")}`);
  process.exit(1);
}
console.log("docs: every link lands");
