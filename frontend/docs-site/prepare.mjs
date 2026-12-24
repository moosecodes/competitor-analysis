// Before `vitepress build`: copies the repo's docs (README.md and docs/*.md) into
// docs-site/content/, which VitePress builds into dist/docs/ (served at /docs).
//
// The markdown files stay where they are, the source of truth (`make results` writes their
// figures). Here each one gets a route (docs/RESULTS.md -> /docs/results), links between them
// become site links, links to code become GitHub links, and their images are copied across.
// Unlisted docs (the internal plans) aren't published; a link to one goes to GitHub.
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join, normalize, posix } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
// The repo root: in the web image the docs are copied to DOCS_ROOT (frontend/Dockerfile).
const ROOT = process.env.DOCS_ROOT || join(HERE, "..", "..");
const OUT = join(HERE, "content");
const REPO = (process.env.VITE_REPO_URL || "https://github.com/moosecodes/competitor-analysis").replace(/\/$/, "");

/** Repo path -> the page it becomes (its route under /docs, without the extension). */
export const PAGES = {
  "README.md": "index",
  "docs/PRODUCT.md": "product",
  "docs/ARCHITECTURE.md": "architecture",
  "docs/DESIGN.md": "design",
  "docs/RESULTS.md": "results",
  "docs/CASE_STUDY.md": "case-study",
  "docs/VERIFIER.md": "verifier",
  "docs/DATASET.md": "dataset",
  "docs/DEVELOPMENT.md": "development",
  "docs/DEPLOYMENT.md": "deployment",
  "docs/INCIDENTS.md": "incidents",
};

/** A link in the file at `from` (a repo path) as the docs site should have it. */
export function rewrite(target, from) {
  if (/^([a-z]+:|#|\/\/)/i.test(target)) return target; // absolute URLs, mailto:, in-page anchors
  const [path, hash = ""] = target.split(/#(.*)/s, 2);
  const anchor = hash ? `#${hash}` : "";
  const resolved = posix.normalize(posix.join(posix.dirname(from), path)).replace(/\/$/, "");
  if (resolved in PAGES) {
    const page = PAGES[resolved];
    return (page === "index" ? "./" : `./${page}`) + anchor;
  }
  if (resolved.startsWith("docs/images/")) return `./images/${resolved.slice("docs/images/".length)}`;
  if (resolved.startsWith("..")) return target; // outside the repo: leave it alone
  const kind = existsSync(join(ROOT, resolved)) && !/\.[a-z0-9]+$/i.test(resolved) ? "tree" : "blob";
  return `${REPO}/${kind}/main/${resolved}${anchor}`;
}

// HTML the docs use on purpose. Anything else in angle brackets outside code, like "<model>" or
// "<sign-in@...>", is a placeholder: GitHub hides it, and VitePress (which reads each page as a Vue
// template) fails on it, so it's escaped and shows as written.
const HTML = new Set(["a", "b", "br", "code", "details", "div", "em", "i", "img", "kbd", "p", "picture", "pre",
  "source", "span", "strong", "sub", "summary", "sup", "table", "tbody", "td", "th", "thead", "tr"]);

function escapePlaceholders(prose) {
  return prose
    .replace(/<(\/?)([a-z][^<>\n]*)>/gi, (whole, slash, inner) => {
      const tag = inner.match(/^[a-z][a-z0-9]*/i)?.[0].toLowerCase();
      return tag && HTML.has(tag) && (inner.length === tag.length || /^\s|\/$/.test(inner.slice(tag.length)))
        ? whole
        : `&lt;${slash}${inner}&gt;`;
    })
    .replace(/\{\{/g, "&#123;&#123;");
}

// Code, which is left as written: fenced blocks (their fences at the start of a line), indented
// lines, and inline code (any number of backticks, closed by as many).
const CODE = /^ {0,3}```[^\n]*\n[\s\S]*?^ {0,3}```[^\n]*$|^(?: {4}|\t).*$|(`+)(?:[^`\n]|[^`\n][\s\S]*?[^`\n])\1(?!`)/gm;

function prose(part, from) {
  return escapePlaceholders(part)
    .replace(/(\]\()([^)\s]+)((?:\s+"[^"]*")?\))/g, (_, open, url, close) => open + rewrite(url, from) + close)
    .replace(/(<img\s[^>]*src=")([^"]+)(")/g, (_, open, url, close) => open + rewrite(url, from) + close);
}

/** Every markdown link and image in `text`, rewritten, and placeholders escaped; code is left alone. */
export function rewriteLinks(text, from) {
  let out = "";
  let at = 0;
  for (const match of text.matchAll(CODE)) {
    out += prose(text.slice(at, match.index), from) + match[0];
    at = match.index + match[0].length;
  }
  return out + prose(text.slice(at), from);
}

export function prepare() {
  rmSync(OUT, { recursive: true, force: true });
  mkdirSync(OUT, { recursive: true });
  for (const [source, page] of Object.entries(PAGES)) {
    const text = readFileSync(join(ROOT, normalize(source)), "utf8");
    writeFileSync(join(OUT, `${page}.md`), rewriteLinks(text, source));
  }
  cpSync(join(ROOT, "docs", "images"), join(OUT, "images"), { recursive: true });
  // Mermaid's own browser build, served as it is (theme/mermaid.ts loads it), never bundled.
  mkdirSync(join(OUT, "public"), { recursive: true });
  cpSync(join(HERE, "..", "node_modules", "mermaid", "dist", "mermaid.min.js"), join(OUT, "public", "mermaid.min.js"));
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  prepare();
  console.log(`docs: ${Object.keys(PAGES).length} pages from ${ROOT} into ${OUT}`);
}
