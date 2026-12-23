// Mermaid diagrams (```mermaid blocks, marked by config.mts) drawn in the browser, in the
// Sunset colours. Mermaid is loaded only on a page that has a diagram. Each block's source is
// replaced by its SVG inside the same <pre>, so Vue, which owns the element, is undisturbed.
//
// Mermaid is Mermaid's own ready-made browser build (mermaid.min.js, copied in by prepare.mjs),
// loaded as a same-origin script (the CSP allows it), never bundled: bundling it made the docs
// build use up the server's memory during a deploy.
import type { Mermaid } from "mermaid";
import { withBase } from "vitepress";

declare global {
  interface Window {
    mermaid?: Mermaid;
  }
}

let loading: Promise<Mermaid> | null = null;

function loadMermaid(): Promise<Mermaid> {
  loading ??= new Promise<Mermaid>((resolve, reject) => {
    if (window.mermaid) return resolve(window.mermaid);
    const script = document.createElement("script");
    script.src = withBase("/mermaid.min.js");
    script.onload = () => (window.mermaid ? resolve(window.mermaid) : reject(new Error("Mermaid didn't load")));
    script.onerror = () => {
      loading = null; // try again on the next page
      reject(new Error("Couldn't load Mermaid"));
    };
    document.head.append(script);
  });
  return loading;
}

let drawn = 0;
let running: Promise<void> | null = null;

const SUNSET = {
  darkMode: true,
  background: "#120a1f",
  fontFamily: "var(--vp-font-family-base)",
  primaryColor: "#271a40",
  primaryTextColor: "#fbefff",
  primaryBorderColor: "#e8489c",
  secondaryColor: "#1c1230",
  tertiaryColor: "#1c1230",
  mainBkg: "#271a40",
  nodeBorder: "#e8489c",
  textColor: "#fbefff",
  lineColor: "#cbb8de",
  clusterBkg: "#1c1230",
  clusterBorder: "#563f7d",
  edgeLabelBackground: "#1c1230",
  titleColor: "#fbefff",
  actorBkg: "#271a40",
  actorBorder: "#e8489c",
  actorTextColor: "#fbefff",
  signalColor: "#cbb8de",
  signalTextColor: "#fbefff",
  noteBkgColor: "#3a1233",
  noteTextColor: "#fbefff",
  noteBorderColor: "#e8489c",
};

async function draw(): Promise<void> {
  const blocks = Array.from(document.querySelectorAll<HTMLElement>("pre.mermaid-source"));
  if (!blocks.length) return;
  const mermaid = await loadMermaid();
  mermaid.initialize({ startOnLoad: false, securityLevel: "strict", theme: "base", themeVariables: SUNSET });
  for (const block of blocks) {
    if (!block.isConnected || !block.classList.contains("mermaid-source")) continue;
    try {
      const { svg } = await mermaid.render(`mermaid-${++drawn}`, block.textContent ?? "");
      block.innerHTML = svg;
      block.classList.replace("mermaid-source", "mermaid-diagram");
    } catch (error) {
      block.classList.replace("mermaid-source", "mermaid-failed"); // its source stays readable
      console.warn("Couldn't draw a diagram", error);
    }
  }
}

/** Draws the page's diagrams; safe to call again (a page change, a second call while drawing). */
export function drawDiagrams(): Promise<void> {
  running = (running ?? Promise.resolve()).then(draw, draw);
  return running;
}
