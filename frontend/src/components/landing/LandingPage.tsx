import { useEffect, useState, type ReactNode, type Ref } from "react";
import { Link } from "react-router";
import { api } from "../../api/client";
import type { ReportSummary } from "../../api/types";
import { SignalCard, type SignalView } from "../SignalCard";
import { ArrowRight, Check } from "../icons";
import { Logo } from "../Layout";
import { getStarted } from "../PublicShell";
import { CitedRing, CountUp, HeatTable, PositionStrip, RadarChart } from "./charts";
import { useInView, useReducedMotion } from "../../hooks/motion";
import { Pipeline } from "./pipeline";
import { AfterTheReport } from "./watch";
import { AVERAGES, RUN, SAMPLE } from "./sample";
import { CompanyIcon } from "../CompanyIcon";
import { SiteFooter } from "../SiteFooter";
import { GitHubLink } from "../GitHubLink";
import { ThemeToggle } from "../ThemeToggle";

/**
 * The page a visitor who isn't signed in sees: what the app does, shown with animated charts
 * from a real report, and the way in (Get Started, to /signup, or Sign In).
 */
export function LandingPage({
  samples = [],
  signIn,
}: {
  /** Featured reports, which open without an account. */
  samples?: ReportSummary[];
  /** A sign-in form for the hero (src/components/AccessGate.tsx), when sign-in is set up. */
  signIn?: ReactNode;
}) {
  return (
    <div className="relative flex min-h-dvh flex-col overflow-x-clip">
      <Backdrop />
      <header className="relative z-10 mx-auto flex h-16 w-full max-w-6xl items-center justify-between px-4 sm:px-6">
        <div className="flex shrink-0 items-center gap-1 sm:gap-3">
          {/* on a phone, the mark only, so Sign In and the theme toggle fit beside the links */}
          <Logo compact />
          <nav aria-label="Main" className="flex items-center gap-1">
            <Link
              to="/pricing"
              className="rounded-full px-2 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:px-3"
            >
              Pricing
            </Link>
            {/* Docs on every screen; on a phone, the footer's "API docs" instead of API, so the header fits; the
                docs site (frontend/docs-site) isn't part of the app, so the browser loads it */}
            <a
              href="/docs/"
              className="rounded-full px-2 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:px-3"
            >
              Docs
            </a>
            <Link
              to="/docs/api"
              className="hidden rounded-full px-2 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink sm:inline sm:px-3"
            >
              API
            </Link>
          </nav>
        </div>
        <div className="flex items-center gap-1">
          <Link
            to="/login"
            className="whitespace-nowrap rounded-full px-3 py-1.5 text-sm text-ink-2 transition hover:bg-surface-2 hover:text-ink"
          >
            Sign In
          </Link>
          <Link to="/signup" className={`${getStarted} hidden sm:inline-flex`}>
            Get Started
          </Link>
          <ThemeToggle />
          <span className="hidden sm:contents">
            <GitHubLink />
          </span>
        </div>
      </header>

      <main id="main" className="relative z-1 flex-1">
        <Hero samples={samples} signIn={signIn} />
        <Stats />
        <Section
          id="how"
          eyebrow="How it works"
          title="Multi-Agent AI. Ninety Seconds. A Report You Can Check."
          lede="A planner, one researcher agent per company working in parallel, a writer and a fact-checker, in a LangGraph pipeline that streams its progress to your screen as it goes."
        >
          <Pipeline />
        </Section>
        <Section
          id="what"
          eyebrow="What you get"
          title="Every Rival, Scored on the Same Six Dimensions."
          lede={`From the real ${SAMPLE.company} report: positioning, a score matrix, a SWOT and sourced findings.`}
        >
          <Bento />
        </Section>
        <AfterTheReport />
        <SignalsDemo />
        <FinalCta sample={samples[0]} />
      </main>

      <SiteFooter />
    </div>
  );
}

/** A dot grid that fades out from the top, and two slow, blurred colour fields. */
function Backdrop() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-x-0 top-0 h-[60rem] overflow-hidden">
      <div className="landing-grid absolute inset-0" />
      <div className="landing-orb landing-orb-a absolute -top-40 left-[8%] size-[34rem] rounded-full bg-accent/25 blur-[110px]" />
      <div className="landing-orb landing-orb-b absolute top-24 right-[-6rem] size-[26rem] rounded-full bg-rival/15 blur-[110px]" />
    </div>
  );
}

/** Two rows: the pitch beside the sign-in form, then the sample report's radar beside a replay
 * of how a real report was made. Without sign-in set up, the pitch has the first row to itself. */
function Hero({ samples, signIn }: { samples: ReportSummary[]; signIn?: ReactNode }) {
  return (
    <section className="mx-auto max-w-6xl px-4 pb-20 pt-8 sm:px-6 sm:pt-14 lg:pb-28">
      <div className={`grid grid-cols-1 items-start gap-10 ${signIn ? "lg:grid-cols-[1.25fr_1fr] lg:gap-14" : ""}`}>
        <div className="landing-rise text-center lg:text-left">
        <p className="inline-flex items-center gap-2 rounded-full border border-line bg-surface/70 px-3 py-1 text-xs font-medium text-ink-2 backdrop-blur">
          <span className="relative flex size-2">
            <span className="absolute inset-0 animate-ping rounded-full bg-accent/60" />
            <span className="relative size-2 rounded-full bg-accent" />
          </span>
          Multi-agent AI research · cited sources
        </p>
        <h1 className="mt-6 font-serif text-[2.6rem] font-semibold leading-[1.04] tracking-tight text-ink text-balance sm:text-6xl lg:text-[4.1rem]">
          See Where Any Company Stands <span className="landing-gradient-text">Against Its Rivals.</span>
        </h1>
        <p className="mx-auto mt-6 max-w-xl text-lg leading-relaxed text-ink-2 text-pretty lg:mx-0">
          Enter a company's name or website. AI agents plan the research, search the web, check their own gaps, write a competitor
          analysis scored across six dimensions, and fact-check every cited claim against its source.
        </p>
        <div className="mx-auto mt-9 flex max-w-md flex-col items-center gap-3 sm:flex-row lg:mx-0">
          <Link
            to="/signup"
            className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-linear-to-br from-cta to-cta-deep glow px-6 py-3.5 font-semibold text-on-fill shadow-[0_6px_16px_-6px_var(--cta)] transition hover:brightness-110 sm:w-auto"
          >
            Get Started free <ArrowRight />
          </Link>
          {!signIn && (
            <p className="text-sm text-ink-2">
              Already have an account?{" "}
              <Link to="/login" className="font-medium text-ink underline underline-offset-2 hover:text-accent-ink">
                Sign In
              </Link>
            </p>
          )}
        </div>
        {samples.length > 0 && <SampleLinks samples={samples} />}
        </div>
        {signIn && <div className="landing-rise [animation-delay:100ms] lg:pt-14">{signIn}</div>}
      </div>
      <div className="mt-16 grid grid-cols-1 items-stretch gap-10 lg:mt-20 lg:grid-cols-2 lg:gap-12">
        <div className="landing-rise [animation-delay:150ms]">
          <HeroCard />
        </div>
        <div className="landing-rise [animation-delay:250ms]">
          <RunCard samples={samples} />
        </div>
      </div>
    </section>
  );
}

const RESEARCH_START = 3; // ticks: the planner, then the researchers, the writer and the fact-check
const RESEARCH_TICKS = 12;
const WRITER_DONE = RESEARCH_START + RESEARCH_TICKS + 3;
const CHECK_DONE = WRITER_DONE + 3;
const REPLAY_AGAIN = CHECK_DONE + 14; // a pause on the finished run, then once more
const TICK_MS = 450;

/** A replay of how a real report was made (sample.ts RUN): the planner, one researcher per
 * company searching in parallel, the writer and the fact-check, with that run's own numbers.
 * It links to that report only while it is a public sample (`samples`, the featured reports):
 * once it isn't, the link would send a signed-out reader back to this page. */
function RunCard({ samples }: { samples: ReportSummary[] }) {
  const readable = samples.some((s) => s.slug === RUN.slug);
  const [ref, inView] = useInView<HTMLDivElement>(0.2);
  const reduced = useReducedMotion();
  const [tick, setTick] = useState(0);
  const now = reduced ? REPLAY_AGAIN : tick; // no motion: the finished run, still

  useEffect(() => {
    if (reduced || !inView) return;
    const timer = window.setInterval(() => setTick((t) => (t + 1) % (REPLAY_AGAIN + 1)), TICK_MS);
    return () => window.clearInterval(timer);
  }, [reduced, inView]);

  const researching = Math.min(Math.max(now - RESEARCH_START, 0), RESEARCH_TICKS) / RESEARCH_TICKS;
  const searchesDone = (n: number) => Math.round(n * researching);
  const total = RUN.researchers.reduce((sum, r) => sum + r.queries.length, 0);
  const done = RUN.researchers.reduce((sum, r) => sum + searchesDone(r.queries.length), 0);
  const seconds = Math.round((Math.min(now, CHECK_DONE) / CHECK_DONE) * RUN.seconds);
  const state = (finishedAt: number, startedAt: number) =>
    now >= finishedAt ? "done" : now >= startedAt ? "active" : "waiting";

  return (
    <div ref={ref} className="relative mx-auto h-full w-full max-w-lg lg:max-w-none">
      <div aria-hidden className="absolute -inset-px rounded-[1.6rem] bg-linear-to-br from-rival/40 via-line to-accent/50 opacity-70" />
      <div className="relative flex h-full flex-col rounded-[1.55rem] bg-surface/90 p-5 shadow-[0_30px_80px_-30px_rgba(0,0,0,0.35)] backdrop-blur sm:p-6">
        <div className="flex items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="font-semibold text-ink">How a report is made</p>
            <p className="truncate text-xs text-ink-2">
              The {RUN.company} report, {RUN.date}, replayed
            </p>
          </div>
          <span className="tabular shrink-0 rounded-full bg-surface-2 px-2.5 py-1 text-xs font-medium text-ink-2">
            {seconds} s
          </span>
        </div>

        <p className="sr-only">
          The {RUN.company} report took {RUN.seconds} seconds: a planner read {RUN.website} and picked{" "}
          {RUN.researchers.length - 1} rivals; {RUN.researchers.length} researcher agents ran {total} web searches in
          parallel; the writer cited {RUN.sources} sources; and the fact-check checked {RUN.checked} claims:{" "}
          {RUN.backed} backed as written, {RUN.corrected} corrected and {RUN.removed} removed.
        </p>

        <ol aria-hidden className="mt-5 flex-1 space-y-4 text-sm">
          <Step state={state(RESEARCH_START, 0)} title="Planner">
            Read {RUN.website}; picked {RUN.researchers.length - 1} rivals
          </Step>
          <Step
            state={state(RESEARCH_START + RESEARCH_TICKS, RESEARCH_START)}
            title={`${RUN.researchers.length} researchers, in parallel`}
            aside={`${done} of ${total} searches`}
          >
            <ul className="mt-2 space-y-2">
              {RUN.researchers.map((r) => {
                const n = searchesDone(r.queries.length);
                const working = n > 0 && n < r.queries.length; // searching now: its query stands out
                return (
                  <li key={r.name}>
                    <div className="flex items-center gap-2">
                      <span className={`w-28 shrink-0 truncate text-xs ${r.target ? "font-semibold text-ink" : "text-ink-2"}`}>
                        {r.name}
                      </span>
                      <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-surface-2">
                        <span
                          className={`block h-full rounded-full transition-[width] duration-500 ${r.target ? "bg-accent" : "bg-rival"}`}
                          style={{ width: `${(n / r.queries.length) * 100}%` }}
                        />
                      </span>
                      <span className="tabular w-4 text-right text-xs text-ink-3">{n}</span>
                    </div>
                    {/* its latest search; the line is always there, so the card keeps its height */}
                    <p className={`mt-0.5 h-4 truncate pl-30 text-[11px] leading-4 ${working ? "text-ink-2" : "text-ink-3"}`}>
                      {n > 0 ? `“${r.queries[n - 1]}”` : ""}
                    </p>
                  </li>
                );
              })}
            </ul>
          </Step>
          <Step state={state(WRITER_DONE, RESEARCH_START + RESEARCH_TICKS)} title="Writer">
            Scored every company on six dimensions; {RUN.sources} sources cited
          </Step>
          <Step state={state(CHECK_DONE, WRITER_DONE)} title="Fact-Checker">
            {RUN.checked} claims checked: {RUN.backed} backed as written, {RUN.corrected} corrected, {RUN.removed} removed
          </Step>
        </ol>

        {readable && (
          <Link
            to={`/r/${RUN.slug}`}
            className="mt-5 inline-flex items-center gap-1.5 self-start text-sm font-medium text-accent-ink hover:underline"
          >
            Read the {RUN.company} report <ArrowRight />
          </Link>
        )}
      </div>
    </div>
  );
}

function Step({
  state,
  title,
  aside,
  children,
}: {
  state: "done" | "active" | "waiting";
  title: string;
  aside?: string;
  children: ReactNode;
}) {
  return (
    <li className="flex gap-3">
      <span
        className={`mt-0.5 grid size-5 shrink-0 place-items-center rounded-full border ${
          state === "done"
            ? "border-accent bg-accent text-on-fill"
            : state === "active"
              ? "border-accent text-accent"
              : "border-line-strong text-transparent"
        }`}
      >
        {state === "done" ? (
          <Check width={11} height={11} />
        ) : state === "active" ? (
          <span className="size-2 animate-pulse rounded-full bg-accent" />
        ) : null}
      </span>
      <div className={`min-w-0 flex-1 transition-opacity ${state === "waiting" ? "opacity-45" : ""}`}>
        <div className="flex items-baseline justify-between gap-2">
          <p className="font-medium text-ink">{title}</p>
          {aside && <p className="tabular shrink-0 text-xs text-ink-3">{aside}</p>}
        </div>
        <div className="text-ink-2">{children}</div>
      </div>
    </li>
  );
}

/** The sample report's radar, cycling through the rivals until someone picks one. */
function HeroCard() {
  const [ref, inView] = useInView<HTMLDivElement>(0.2);
  const reduced = useReducedMotion();
  const [index, setIndex] = useState(0);
  const [auto, setAuto] = useState(true);
  const rival = SAMPLE.rivals[index] ?? SAMPLE.rivals[0];

  useEffect(() => {
    if (!auto || reduced || !inView) return;
    const timer = window.setInterval(() => setIndex((i) => (i + 1) % SAMPLE.rivals.length), 3800);
    return () => window.clearInterval(timer);
  }, [auto, reduced, inView]);

  return (
    <div ref={ref} className="relative mx-auto h-full w-full max-w-lg lg:max-w-none">
      <div aria-hidden className="absolute -inset-px rounded-[1.6rem] bg-linear-to-br from-accent/50 via-line to-rival/40 opacity-70" />
      <div
        className="relative flex h-full flex-col justify-between rounded-[1.55rem] bg-surface/90 p-5 shadow-[0_30px_80px_-30px_rgba(0,0,0,0.35)] backdrop-blur sm:p-6"
        onPointerEnter={() => setAuto(false)}
        onFocus={() => setAuto(false)}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-3">
            <span aria-hidden className="grid size-10 shrink-0 place-items-center rounded-xl bg-ink text-xs font-bold text-plane">
              NV
            </span>
            <div className="min-w-0 text-left">
              <p className="truncate font-semibold text-ink">{SAMPLE.company}</p>
              <p className="truncate text-xs text-ink-2">{SAMPLE.sector}</p>
            </div>
          </div>
          <span className="inline-flex shrink-0 items-center gap-1 rounded-full bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent-ink">
            <Check width={12} height={12} /> Report ready
          </span>
        </div>

        <div className="mt-4">
          <RadarChart target={SAMPLE.target} rival={rival} active={inView} />
        </div>

        <div className="mt-3 flex flex-wrap items-center justify-center gap-2" role="group" aria-label="Compare with">
          <span className="mr-1 text-sm font-semibold text-ink">Compare with</span>
          {SAMPLE.rivals.map((r, i) => (
            <button
              key={r.name}
              type="button"
              aria-pressed={i === index}
              onClick={() => {
                setAuto(false);
                setIndex(i);
              }}
              className="group inline-flex items-center gap-2 rounded-full border border-line-strong bg-surface px-3.5 py-1.5 text-sm font-medium text-ink shadow-sm transition hover:border-rival/70 hover:bg-surface-2 aria-pressed:border-rival aria-pressed:bg-rival/15 aria-pressed:ring-1 aria-pressed:ring-rival"
            >
              <span aria-hidden className="size-2.5 rounded-full bg-other transition group-hover:bg-rival/70 group-aria-pressed:bg-rival" />
              {r.name}
            </button>
          ))}
        </div>
      </div>

      {/* floating facts */}
      <FloatingChip className="-left-3 top-56 sm:-left-10 lg:left-4 [animation-delay:-2s]" active={inView}>
        <span className="tabular text-base font-semibold text-ink">
          <CountUp to={SAMPLE.sources} active={inView} delay={500} />
        </span>
        <span className="text-ink-2">sources cited</span>
      </FloatingChip>
      <FloatingChip className="-right-3 bottom-24 sm:-right-8 lg:top-56 lg:right-4 lg:bottom-auto" active={inView}>
        <span className="tabular text-base font-semibold text-ink">
          <CountUp to={SAMPLE.seconds} active={inView} delay={700} /> s
        </span>
        <span className="text-ink-2">start to finish</span>
      </FloatingChip>
    </div>
  );
}

function FloatingChip({ className, active, children }: { className: string; active: boolean; children: ReactNode }) {
  return (
    <div
      className={`landing-float absolute hidden items-baseline gap-1.5 rounded-xl border border-line bg-surface/90 px-3 py-2 text-xs shadow-[0_12px_30px_-12px_rgba(0,0,0,0.3)] backdrop-blur sm:flex ${className}`}
      style={{ opacity: active ? 1 : 0, transition: "opacity 600ms ease 400ms" }}
    >
      {children}
    </div>
  );
}

function Stats() {
  const [ref, inView] = useInView<HTMLDListElement>(0.4);
  const stats = [
    { value: AVERAGES.seconds, prefix: "~", suffix: " s", label: "from company website to finished report" },
    { value: AVERAGES.sources, prefix: "", suffix: "", label: "sources cited per report, on average" },
    { value: AVERAGES.searches, prefix: "", suffix: "", label: "web searches, run in parallel" },
    { value: AVERAGES.pctCited, prefix: "", suffix: "%", label: "of points backed by a cited source" },
  ];
  return (
    <section aria-label="In numbers" className="mx-auto max-w-6xl px-4 sm:px-6">
      <dl ref={ref} className="grid grid-cols-2 gap-px overflow-hidden rounded-2xl border border-line bg-line lg:grid-cols-4">
        {stats.map((s, i) => (
          <div key={s.label} className="flex flex-col bg-surface p-5 sm:p-6">
            <dt className="mt-1 text-sm text-ink-2 text-pretty">{s.label}</dt>
            <dd className="tabular order-first font-serif text-4xl font-semibold tracking-tight text-ink sm:text-5xl">
              {s.prefix}
              <CountUp to={s.value} active={inView} delay={i * 120} />
              {s.suffix}
            </dd>
          </div>
        ))}
      </dl>
      <p className="mt-3 text-center text-xs text-ink-3">Averages across 3 test reports (NVIDIA, Stripe, Spotify), 30 November 2026.</p>
    </section>
  );
}

function Section({
  id,
  eyebrow,
  title,
  lede,
  children,
}: {
  id: string;
  eyebrow: string;
  title: string;
  lede: string;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={`${id}-title`} className="mx-auto max-w-6xl px-4 pt-24 sm:px-6 sm:pt-32">
      <div className="mx-auto mb-10 max-w-2xl text-center">
        <p className="eyebrow">{eyebrow}</p>
        <h2 id={`${id}-title`} className="mt-3 font-serif text-3xl font-semibold tracking-tight text-ink text-balance sm:text-[2.6rem] sm:leading-[1.1]">
          {title}
        </h2>
        <p className="mt-4 text-ink-2 text-pretty">{lede}</p>
      </div>
      {children}
    </section>
  );
}

function Bento() {
  const [stripRef, stripIn] = useInView<HTMLDivElement>(0.25);
  const [heatRef, heatIn] = useInView<HTMLDivElement>(0.25);
  const [citeRef, citeIn] = useInView<HTMLDivElement>(0.3);
  const [swotRef, swotIn] = useInView<HTMLDivElement>(0.3);
  const rival = SAMPLE.rivals[1]?.name ?? "";

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
      <Tile ref={stripRef} className="lg:col-span-2" title="Competitive Positioning" note="Every company on one 1-10 scale. Hover a dot.">
        <PositionStrip target={SAMPLE.target} rivals={SAMPLE.rivals} rival={rival} active={stripIn} />
      </Tile>

      <Tile ref={citeRef} title="Sourced, Not Invented" note="Each finding links to where it came from.">
        <CitedRing cited={SAMPLE.points} total={SAMPLE.points} active={citeIn} />
        <figure className="mt-5 rounded-xl border border-line bg-surface-2/60 p-4">
          <blockquote className="text-sm leading-relaxed text-ink">
            {SAMPLE.finding.text}{" "}
            {SAMPLE.finding.sources.map((s, i) => (
              <sup
                key={s.id}
                className="tabular ml-0.5 inline-block rounded bg-accent-soft px-1 text-[0.65rem] font-semibold text-accent-ink"
                style={{ opacity: citeIn ? 1 : 0, transition: `opacity 400ms ease ${900 + i * 200}ms` }}
              >
                {s.id}
              </sup>
            ))}
          </blockquote>
          <ol className="mt-3 space-y-1.5 border-t border-line pt-3">
            {SAMPLE.finding.sources.map((s, i) => (
              <li
                key={s.id}
                className="flex items-baseline gap-2 text-xs"
                style={{
                  opacity: citeIn ? 1 : 0,
                  transform: citeIn ? "none" : "translateX(-8px)",
                  transition: `opacity 400ms ease ${1300 + i * 200}ms, transform 500ms ease ${1300 + i * 200}ms`,
                }}
              >
                <span className="tabular font-semibold text-accent-ink">{s.id}</span>
                <span className="min-w-0">
                  <span className="block truncate text-ink">{s.title}</span>
                  <span className="text-ink-3">{s.domain}</span>
                </span>
              </li>
            ))}
          </ol>
        </figure>
      </Tile>

      <Tile ref={heatRef} className="lg:col-span-2" title="Score Matrix" note="Darker is stronger. The same scores, as a table.">
        <HeatTable companies={[SAMPLE.target, ...SAMPLE.rivals]} active={heatIn} />
      </Tile>

      <Tile ref={swotRef} title="SWOT, Risks and Next Moves" note="Written from the evidence, with sources.">
        <ul className="grid grid-cols-2 gap-2">
          {SAMPLE.swot.map((q, i) => (
            <li
              key={q.label}
              className="rounded-xl border border-line bg-surface-2/60 p-3"
              style={{
                opacity: swotIn ? 1 : 0,
                transform: swotIn ? "none" : "scale(0.94)",
                transition: `opacity 450ms ease ${i * 140}ms, transform 600ms cubic-bezier(0.2,0.7,0.2,1) ${i * 140}ms`,
              }}
            >
              <p className="text-xs font-semibold text-ink">{q.label}</p>
              <p className="mt-1 line-clamp-4 text-xs leading-snug text-ink-2">{q.text}</p>
            </li>
          ))}
        </ul>
      </Tile>
    </div>
  );
}

function Tile({
  ref,
  title,
  note,
  className = "",
  children,
}: {
  ref: Ref<HTMLDivElement>;
  title: string;
  note: string;
  className?: string;
  children: ReactNode;
}) {
  return (
    <div ref={ref} className={`card p-5 transition hover:border-line-strong sm:p-6 ${className}`}>
      <h3 className="font-semibold text-ink">{title}</h3>
      <p className="mt-0.5 text-sm text-ink-2">{note}</p>
      <div className="mt-5">{children}</div>
    </div>
  );
}

/** Read a finished report first: the featured ones are public. Cards, not chips, so they're
 * hard to miss: each with the company's icon, its sector and the rivals it's compared with. */
function SampleLinks({ samples }: { samples: ReportSummary[] }) {
  return (
    <section aria-labelledby="samples-title" className="mx-auto mt-10 max-w-xl text-left lg:mx-0">
      <h2 id="samples-title" className="flex items-center justify-center gap-2 text-sm font-semibold text-ink lg:justify-start">
        <span aria-hidden className="h-px w-6 bg-accent" />
        Read a Sample Report
        <span className="font-normal text-ink-2">· free, no account needed</span>
      </h2>
      <ul className="mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
        {samples.slice(0, 8).map((r) => (
          <li key={r.slug}>
            <Link
              to={`/r/${r.slug}`}
              className="group flex h-full items-center gap-3 rounded-xl border border-line bg-surface/90 p-3 shadow-[0_1px_2px_rgba(0,0,0,0.04),0_6px_18px_-10px_rgba(0,0,0,0.18)] backdrop-blur transition hover:-translate-y-0.5 hover:border-accent/70 hover:shadow-[0_10px_28px_-12px_var(--accent)] motion-reduce:hover:translate-y-0"
            >
              <CompanyIcon
                name={r.company}
                website={r.website}
                className="size-9 shrink-0 rounded-lg bg-surface-2 text-xs font-semibold text-ink-2"
                imageClassName="size-5"
              />
              <span className="min-w-0 flex-1">
                <span className="block truncate font-semibold text-ink group-hover:text-accent-ink">{r.company}</span>
                <span className="block truncate text-xs text-ink-2">
                  {r.competitors.length ? `vs ${r.competitors.slice(0, 3).join(", ")}` : r.sector}
                </span>
              </span>
              <ArrowRight
                width={16}
                height={16}
                className="shrink-0 text-ink-3 transition group-hover:translate-x-0.5 group-hover:text-accent-ink"
              />
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Signals, live: the featured companies' latest signals (backend/app/signals/api.py, the
 * public demo feed), so a visitor sees the feature without an account. Hidden while empty. */
function SignalsDemo() {
  const [signals, setSignals] = useState<SignalView[]>([]);
  useEffect(() => {
    api.getDemoSignals().then(
      (list) => setSignals(Array.isArray(list) ? list.slice(0, 4) : []),
      () => setSignals([]),
    );
  }, []);
  if (signals.length === 0) return null;
  return (
    <Section
      id="signals"
      eyebrow="Signals, live"
      title="What Changed at the Sample Companies This Week."
      lede="Track any company and its SEC filings, job board, app, GitHub and news are checked every day. Each change comes with its evidence and why it matters."
    >
      <ol className="mx-auto grid max-w-4xl gap-3">
        {signals.map((s, i) => (
          <SignalCard key={`${s.company}-${i}`} signal={s} />
        ))}
      </ol>
      <p className="mt-6 text-center text-sm">
        <Link to="/pricing?plan=pro" className="font-medium text-accent-ink hover:underline">
          Track your own companies with Pro
        </Link>
      </p>
    </Section>
  );
}

function FinalCta({ sample }: { sample?: ReportSummary }) {
  return (
    <section className="mx-auto max-w-6xl px-4 py-24 sm:px-6 sm:py-32">
      <div className="relative overflow-hidden rounded-[2rem] border border-line bg-surface px-6 py-14 text-center sm:px-12 sm:py-20">
        <div aria-hidden className="landing-grid absolute inset-0 opacity-60" />
        <div aria-hidden className="absolute -bottom-40 left-1/2 size-[30rem] -translate-x-1/2 rounded-full bg-accent/20 blur-[100px]" />
        <div className="relative">
          <h2 className="font-serif text-3xl font-semibold tracking-tight text-ink text-balance sm:text-5xl">
            Pick a Company. Watch the Agents Work.
          </h2>
          <p className="mx-auto mt-4 max-w-lg text-ink-2 text-pretty">
            Make a free account with Google or your email address, and research your first company in about ninety seconds.
          </p>
          <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
            <Link
              to="/signup"
              className="inline-flex items-center gap-2 rounded-xl bg-ink px-5 py-3 font-medium text-plane transition hover:opacity-90"
            >
              Get Started <ArrowRight />
            </Link>
            {sample && (
              <Link
                to={`/r/${sample.slug}`}
                className="inline-flex items-center gap-2 rounded-xl border border-line-strong/70 bg-surface px-5 py-3 font-medium text-ink transition hover:bg-surface-2"
              >
                Read the {sample.company} report
              </Link>
            )}
          </div>
          <p className="mt-4 text-xs text-ink-3">
            Already have an account?{" "}
            <Link to="/login" className="font-medium text-ink-2 underline underline-offset-2 hover:text-ink">
              Sign In
            </Link>
            . Or{" "}
            <Link to="/pricing" className="font-medium text-ink-2 underline underline-offset-2 hover:text-ink">
              see plans and pricing
            </Link>
            .
          </p>
        </div>
      </div>
    </section>
  );
}
