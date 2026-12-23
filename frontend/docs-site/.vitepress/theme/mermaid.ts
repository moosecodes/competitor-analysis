// Mermaid diagrams (```mermaid blocks, marked by config.mts) drawn in the browser, in the
// Sunset colours. Mermaid is loaded only on a page that has a diagram. Each block's source is
// replaced by its SVG inside the same <pre>, so Vue, which owns the element, is undisturbed.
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
  const { default: mermaid } = await import("mermaid");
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
