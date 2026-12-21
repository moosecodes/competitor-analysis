import type { ReactNode } from "react";
import { Link } from "react-router";
import { useInView } from "../../hooks/motion";
import { ArrowRight, Chat, Mail, Refresh } from "../icons";

/**
 * After the report: what Signals checks every day, how a change is scored and where it goes,
 * and the emails that bring it to you (the Monday brief, the watch's "what changed", Slack).
 * Static, so it shows whether or not the live demo feed below it has anything this week. The
 * facts are the product's own (docs/PRODUCT.md, app/signals/); the Monday brief is an example,
 * labelled as one, about the mock's fictional companies.
 */

/** The sources a tracked company is checked against, and how often (docs/PRODUCT.md). */
const SOURCES: { source: string; notices: string; every: "Daily" | "Weekly" }[] = [
  { source: "SEC filings", notices: "Deals, results, departures, restructuring", every: "Daily" },
  { source: "Job boards", notices: "Hiring rising or falling", every: "Daily" },
  { source: "App Store", notices: "Releases and ratings", every: "Daily" },
  { source: "GitHub", notices: "New repositories and activity", every: "Daily" },
  { source: "News", notices: "Stories about the company", every: "Daily" },
  { source: "Pricing page", notices: "Price changes, from the Internet Archive", every: "Weekly" },
  { source: "Research", notices: "New papers", every: "Weekly" },
];

/** The fixed score a change gets, and where a score that high goes. */
const SCALE: { score: number; label: string; goes: string }[] = [
  { score: 5, label: "Act on it", goes: "Slack now · re-runs the report" },
  { score: 4, label: "Notable", goes: "Slack now" },
  { score: 3, label: "Worth knowing", goes: "The digest email" },
  { score: 2, label: "Minor", goes: "The feed" },
  { score: 1, label: "Trivia", goes: "The feed" },
];

/** The Monday brief's shape, about the mock's fictional companies: an example, not real news. */
const BRIEF: { company: string; change: string; why: string }[] = [
  {
    company: "Contoso Automation",
    change: "Filed an 8-K: an acquisition, completed.",
    why: "It adds the picking arms you lead on. Expect a bundle priced against yours.",
  },
  {
    company: "Fabrikam Systems",
    change: "Hiring rose sharply in Europe.",
    why: "It's building a sales team in your strongest region.",
  },
  {
    company: "Tailspin Dynamics",
    change: "Cut its list prices.",
    why: "The mid-market is where your own report finds you weakest.",
  },
];

export function AfterTheReport() {
  const [sourcesRef, sourcesIn] = useInView<HTMLDivElement>(0.2);
  const [briefRef, briefIn] = useInView<HTMLDivElement>(0.25);
  const rise = (on: boolean, i: number, base = 0) => ({
    opacity: on ? 1 : 0,
    transform: on ? "none" : "translateY(8px)",
    transition: `opacity 450ms ease ${base + i * 90}ms, transform 600ms cubic-bezier(0.2,0.7,0.2,1) ${base + i * 90}ms`,
  });

  return (
    <section aria-labelledby="after-title" className="mx-auto max-w-6xl px-4 pt-24 sm:px-6 sm:pt-32">
      <div className="mx-auto mb-10 max-w-2xl text-center">
        <p className="eyebrow">After the report</p>
        <h2
          id="after-title"
          className="mt-3 font-serif text-3xl font-semibold tracking-tight text-ink text-balance sm:text-[2.6rem] sm:leading-[1.1]"
        >
          It Keeps Watching, So You Don't Have To.
        </h2>
        <p className="mt-4 text-ink-2 text-pretty">
          Track a company and its public sources are checked every day. When something changes, it's scored, explained
          from the evidence and sent where you'll see it: Slack, a digest, or a two-minute brief every Monday.
        </p>
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-5">
        <div ref={sourcesRef} className="card p-5 sm:p-6 lg:col-span-3">
          <div className="flex items-baseline justify-between gap-3">
            <h3 className="font-semibold text-ink">Signals, Checked Every Day</h3>
            <span className="shrink-0 text-xs text-ink-3">Pro and up</span>
          </div>
          <p className="mt-0.5 text-sm text-ink-2">What to check comes from the company's own report: no guessing.</p>
          <ul className="mt-5 divide-y divide-line">
            {SOURCES.map((s, i) => (
              <li key={s.source} className="flex items-center gap-3 py-2.5" style={rise(sourcesIn, i)}>
                <span aria-hidden className="size-1.5 shrink-0 rounded-full bg-accent" />
                <span className="min-w-0 flex-1 sm:flex sm:items-baseline sm:gap-3">
                  <span className="block text-sm font-medium text-ink sm:w-28 sm:shrink-0">{s.source}</span>
                  <span className="block text-xs text-ink-2 sm:min-w-0 sm:flex-1 sm:truncate sm:text-sm">{s.notices}</span>
                </span>
                <span
                  className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                    s.every === "Daily" ? "bg-accent-soft text-accent-ink" : "bg-surface-2 text-ink-2"
                  }`}
                >
                  {s.every}
                </span>
              </li>
            ))}
          </ul>

          <h4 className="mt-6 text-sm font-semibold text-ink">Every Change Scored 1 to 5, by Fixed Rules</h4>
          <p className="mt-0.5 text-xs text-ink-2">
            A model explains why it matters, may move the score one step at most, and drops any figure the evidence
            doesn't contain.
          </p>
          <ol className="mt-3 grid grid-cols-1 gap-1.5 sm:grid-cols-5">
            {SCALE.map((s, i) => (
              <li
                key={s.score}
                className="flex items-baseline gap-2 rounded-xl border border-line bg-surface-2/60 px-2.5 py-1.5 sm:block sm:p-2.5"
                style={rise(sourcesIn, i, 500)}
              >
                <span className="flex items-baseline gap-1.5">
                  <span className="tabular font-serif text-xl font-semibold text-ink">{s.score}</span>
                  <span className="text-xs font-semibold text-ink">{s.label}</span>
                </span>
                <span aria-hidden className="mt-1.5 hidden h-1 rounded-full bg-line sm:block">
                  <span
                    className="block h-1 rounded-full bg-accent"
                    style={{ width: sourcesIn ? `${s.score * 20}%` : "0%", transition: `width 700ms ease ${700 + i * 90}ms` }}
                  />
                </span>
                <span className="ml-auto text-right text-[11px] leading-snug text-ink-3 sm:mt-1.5 sm:ml-0 sm:block sm:text-left">
                  {s.goes}
                </span>
              </li>
            ))}
          </ol>
        </div>

        <div ref={briefRef} className="card flex flex-col overflow-hidden lg:col-span-2">
          <div className="border-b border-line bg-surface-2/60 px-5 py-3 sm:px-6">
            <div className="flex items-center justify-between gap-3">
              <span className="flex items-center gap-2 text-sm font-semibold text-ink">
                <Mail className="text-accent-ink" /> The Monday Brief
              </span>
              <span className="rounded-full bg-surface px-2 py-0.5 text-[11px] font-semibold text-ink-3">Example</span>
            </div>
            <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-xs">
              <dt className="text-ink-3">From</dt>
              <dd className="text-ink-2">Compete</dd>
              <dt className="text-ink-3">When</dt>
              <dd className="text-ink-2">Mondays, 07:00 UTC</dd>
              <dt className="text-ink-3">Subject</dt>
              <dd className="font-medium text-ink">Three changes that matter to Northwind this week</dd>
            </dl>
          </div>
          <ol className="flex-1 space-y-3 px-5 py-4 sm:px-6">
            {BRIEF.map((b, i) => (
              <li key={b.company} className="flex gap-3" style={rise(briefIn, i, 150)}>
                <span className="tabular font-serif text-lg font-semibold leading-tight text-accent-ink">{i + 1}</span>
                <span className="min-w-0">
                  <span className="block text-sm font-semibold text-ink">{b.company}</span>
                  <span className="block text-sm text-ink">{b.change}</span>
                  <span className="mt-0.5 block text-xs leading-snug text-ink-2">
                    <span className="font-semibold text-ink-2">Why it matters: </span>
                    {b.why}
                  </span>
                </span>
              </li>
            ))}
          </ol>
          <p className="border-t border-line px-5 py-3 text-xs text-ink-3 sm:px-6">
            The week's signals, ranked against your own company. Executive, Team and Enterprise.
          </p>
        </div>
      </div>

      <ul className="mt-4 grid grid-cols-1 gap-4 md:grid-cols-3">
        <Feature icon={<Mail />} title="What Changed, After Every Watch">
          A watched report re-runs monthly or weekly. You get the new overall score, each dimension that moved, rivals
          added or dropped, and the new PDF.
        </Feature>
        <Feature icon={<Chat />} title="Slack, Straight Away">
          Signals scoring 4 or 5 post to your channel as they're found, and so does every finished report.
        </Feature>
        <Feature icon={<Refresh />} title="The Alarm Sets Off the Re-run">
          A score-5 signal on a company you watch re-researches its report within the hour, not at the end of the
          month.
        </Feature>
      </ul>

      <p className="mt-6 text-center text-sm">
        <Link to="/pricing" className="inline-flex items-center gap-1 font-medium text-accent-ink hover:underline">
          See what each plan tracks <ArrowRight />
        </Link>
      </p>
    </section>
  );
}

function Feature({ icon, title, children }: { icon: ReactNode; title: string; children: ReactNode }) {
  return (
    <li className="card p-5 transition hover:border-line-strong">
      <span className="grid size-9 place-items-center rounded-xl bg-accent-soft text-accent-ink">{icon}</span>
      <h3 className="mt-3 font-semibold text-ink">{title}</h3>
      <p className="mt-1 text-sm leading-relaxed text-ink-2">{children}</p>
    </li>
  );
}
