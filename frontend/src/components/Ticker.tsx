import { useState } from "react";
import { Link } from "react-router";
import type { TickerItem } from "../api/types";

/** Seconds a ticker item takes to cross, roughly: the strip's speed, whatever its length. */
const SECONDS_PER_ITEM = 6;

/** "+15.1%" -> "▲15.1%", "-2" -> "▼2" (the colour says it too, and the arrow without colour). */
function Change({ change, up }: { change: string; up: boolean | null }) {
  const rising = up ?? !change.startsWith("-");
  return (
    <span className={`tabular font-semibold ${rising ? "text-[#5fd38d]" : "text-[#ff8a8a]"}`}>
      <span aria-hidden>{rising ? "▲" : "▼"}</span>
      <span className="sr-only">{rising ? "up " : "down "}</span>
      {change.replace(/^[+-]/, "")}
    </span>
  );
}

function Item({ item, hidden }: { item: TickerItem; hidden?: boolean }) {
  // a headline opens its article in a new tab; a figure its report; a signal the Signals page
  const article = item.kind === "news" && item.url ? item.url : null;
  const to = item.kind === "signal" ? "/signals" : item.slug ? `/r/${item.slug}` : null;
  const body = (
    <>
      {item.kind !== "figure" && (
        <span
          className={`rounded border px-1 text-[10px] font-bold uppercase tracking-wider ${
            item.kind === "signal" ? "border-[#6b4422] text-[#ffc98f]" : "border-[#2b4c74] text-[#9ec9fb]"
          }`}
        >
          {item.kind === "signal" ? "Signal" : "News"}
        </span>
      )}
      {/* the spaces keep the parts apart for screen readers (the flex gap does it on screen) */}{" "}
      <span className="font-semibold text-white">{item.company}</span> <span>{item.text}</span>
      {item.value && (
        <>
          {" "}
          <span className="tabular font-semibold text-white">{item.value}</span>
        </>
      )}
      {item.change && (
        <>
          {" "}
          <Change change={item.change} up={item.up} />
        </>
      )}
    </>
  );
  const className = "inline-flex items-center gap-1.5 whitespace-nowrap";
  return (
    <li className="shrink-0">
      {article ? (
        <a
          href={article}
          target="_blank"
          rel="noopener noreferrer"
          tabIndex={hidden ? -1 : undefined}
          className={`${className} rounded hover:underline focus-visible:outline-white`}
        >
          {body}
          <span className="sr-only"> (opens the article in a new tab)</span>
        </a>
      ) : to ? (
        <Link to={to} tabIndex={hidden ? -1 : undefined} className={`${className} rounded hover:underline focus-visible:outline-white`}>
          {body}
        </Link>
      ) : (
        <span className={className}>{body}</span>
      )}
    </li>
  );
}

/**
 * The rolling strip under the header on signed-in pages: figures from the reports, shortened
 * headlines and (on a paid plan) your latest signals, each opening its report or Signals
 * (backend/app/briefing.py). It pauses on hover and keyboard focus, has a pause button (touch
 * screens can't hover), and stands still with reduced motion, scrolling by hand instead.
 * Screen readers read the list once: the copy that makes the loop seamless is hidden from them.
 */
export function Ticker({ items }: { items: TickerItem[] }) {
  const [paused, setPaused] = useState(false);
  if (items.length === 0) return null;
  const seconds = Math.max(30, items.length * SECONDS_PER_ITEM);
  return (
    <section aria-label="Briefing ticker" data-print-hide className="ticker border-b border-black bg-[#121212] text-[13px] text-[#e9e9e6]">
      <div className="mx-auto flex h-[34px] max-w-6xl items-center gap-3 pl-4 sm:pl-6">
        <button
          type="button"
          onClick={() => setPaused((p) => !p)}
          aria-pressed={paused}
          aria-label={paused ? "Play the ticker" : "Pause the ticker"}
          className="flex shrink-0 items-center gap-1.5 rounded text-[11px] font-bold uppercase tracking-wider text-white focus-visible:outline-white"
        >
          <span aria-hidden className={`size-[7px] rounded-full ${paused ? "bg-[#8d8d8d]" : "bg-[#dc3c3d]"}`} />
          <span className="hidden sm:inline">Briefing</span>
          <span aria-hidden className="text-[#8d8d8d]">
            {paused ? "▶" : "❚❚"}
          </span>
        </button>
        {/* relative: its screen-reader-only labels are absolutely positioned, and without the
            animation's transform they'd otherwise escape the clipping and widen the page */}
        <div className="ticker-viewport relative min-w-0 flex-1 overflow-hidden">
          <div
            className={`ticker-track flex w-max gap-7 ${paused ? "ticker-paused" : ""}`}
            style={{ animationDuration: `${seconds}s` }}
          >
            <ul className="flex gap-7 pr-7">
              {items.map((item, i) => (
                <Item key={i} item={item} />
              ))}
            </ul>
            <ul aria-hidden className="ticker-copy flex gap-7 pr-7">
              {items.map((item, i) => (
                <Item key={i} item={item} hidden />
              ))}
            </ul>
          </div>
        </div>
      </div>
    </section>
  );
}
