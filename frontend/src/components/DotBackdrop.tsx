/** The dotted grid and soft accent glow behind the top of a page: the public pages (Pricing,
 * API docs ...), the home page and report pages. Absolutely positioned, so its parent must be
 * `relative`, with the page's content after it in a `relative` wrapper so it paints on top. */
export function DotBackdrop() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[40rem] overflow-hidden">
      <div className="landing-grid absolute inset-0" />
      <div className="absolute -top-48 left-1/2 size-[40rem] -translate-x-1/2 rounded-full bg-accent/15 blur-[120px]" />
    </div>
  );
}
