import { useEffect, useState, type ReactNode } from "react";
import { track } from "../lib/analytics";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import { api, ApiError } from "../api/client";
import type { ChangesSince, CompanyProfile, FrontPage, Report, Signal } from "../api/types";
import { CompanyFactsCard } from "../components/CompanyFactsCard";
import { SourcesProvider } from "../components/Citations";
import { Alert, ArrowLeft, ArrowRight, Bell, Chat, Check, Clock, Globe, Link as LinkIcon, Lock, Newspaper, Pencil, Presentation, Printer, Refresh, Table } from "../components/icons";
import { PositioningChart } from "../components/report/PositioningChart";
import { ScoreMatrix, ScoreReasons } from "../components/report/ScoreMatrix";
import { BattlecardLink, ByTheNumbers, CompanyCard, InTheNews, KeyFindings, ProductTable, Recommendations, RiskList, Section, SourceList, SwotGrid } from "../components/report/Sections";
import { numbersByCompany } from "../lib/numbers";
import { ForYouSection } from "../components/report/ForYou";
import { UpgradeCard } from "../components/report/UpgradeCard";
import { ScoreSpotlight } from "../components/report/ScoreSpotlight";
import { RivalReportButton } from "../components/report/RivalReport";
import { useRivalReports } from "../hooks/useRivalReports";
import { CompetitorPicker } from "../components/CompetitorPicker";
import { AskReport } from "../components/report/AskReport";
import { ReportTimeline } from "./admin/ReportHistory";
import { AddLiveReportToEvals } from "./admin/AddToEvals";
import { ADMIN_HISTORY, MY_HISTORY } from "../lib/history";
import { SearchForm } from "../components/SearchForm";
import { useAccess } from "../hooks/useAccess";
import { useAccount, useMaxRivals } from "../hooks/useAccount";
import { useTracking } from "../hooks/useTracking";
import { OFF_HIGHLIGHT, TrackButton } from "../components/TrackButton";
import { SignalCard } from "../components/SignalCard";
import { useMeta } from "../hooks/useMeta";
import { formatDate, formatDuration, formatRetry, hoursSince, plural, slugify, verificationSentence } from "../lib/format";
import { usePageMeta } from "../hooks/usePageMeta";

const REFRESH_AFTER_HOURS = 24; // matches the API's REFRESH_AFTER_HOURS default

const NAV = [
  { id: "summary", label: "Summary" },
  { id: "findings", label: "Key Findings" },
  { id: "positioning", label: "Positioning" },
  { id: "companies", label: "Companies" },
  { id: "products", label: "Products and Sales" },
  { id: "numbers", label: "By the Numbers" },
  { id: "news", label: "In the News" },
  { id: "signals", label: "Recent Signals" },
  { id: "changes", label: "Since Last Version" },
  { id: "swot", label: "SWOT" },
  { id: "risks", label: "Risks" },
  { id: "recommendations", label: "Recommendations" },
  { id: "sources", label: "Sources" },
];

type Result = { kind: "ready"; report: Report } | { kind: "error"; status: number; message: string };

export function ReportPage() {
  const { slug = "" } = useParams();
  const { preview } = useAccess();
  // Keyed by slug, so navigating to another report shows the skeleton without a reset effect.
  const [loaded, setLoaded] = useState<{ slug: string; result: Result } | null>(null);
  const state = loaded?.slug === slug ? loaded.result : { kind: "loading" as const };

  useEffect(() => {
    let cancelled = false;
    api.getReport(slug).then(
      (report) => !cancelled && setLoaded({ slug, result: { kind: "ready", report } }),
      (err: unknown) =>
        !cancelled &&
        setLoaded({
          slug,
          result: {
            kind: "error",
            status: err instanceof ApiError ? err.status : 0,
            message: err instanceof Error ? err.message : "Something went wrong.",
          },
        }),
    );
    return () => {
      cancelled = true;
    };
  }, [slug]);

  // An old URL can resolve to a report that moved to a new slug: show its real address.
  const navigate = useNavigate();
  const movedTo = state.kind === "ready" && state.report.slug !== slug ? state.report.slug : null;
  useEffect(() => {
    if (movedTo) navigate(`/r/${movedTo}`, { replace: true });
  }, [movedTo, navigate]);

  const ready = state.kind === "ready" ? state.report : null;
  // Only the sample (featured) reports open without an account, so they're what search engines see.
  usePageMeta({
    title: ready ? `${ready.company} Competitor Analysis` : "Competitor Analysis",
    description: ready
      ? `${ready.headline} An AI competitor analysis of ${ready.company} against its rivals, with every claim cited.`
      : undefined,
    path: ready ? `/r/${ready.slug}` : undefined,
    noindex: state.kind === "error",
  });

  if (state.kind === "loading") return <ReportSkeleton />;
  // Signed out, only the samples open; for anything else, show the landing page.
  if (state.kind === "error" && preview) return <Navigate to="/" replace />;
  if (state.kind === "error") {
    return (
      <div className="mx-auto max-w-xl px-4 py-20 text-center sm:px-6">
        <h1 className="font-serif text-3xl font-semibold text-ink">
          {state.status === 404 ? "This Report Isn't Available" : "Couldn't Load This Report"}
        </h1>
        <p className="mt-3 text-ink-2 text-pretty">
          {state.status === 404
            ? "There's no report at this link that you can open. Reports are private to the account that made them, and they expire after 7 days. Search below to make your own: it takes about a minute and a half."
            : state.message}
        </p>
        <div className="mx-auto mt-8 max-w-lg text-left">
          <SearchForm size="md" autoFocus />
        </div>
      </div>
    );
  }
  return <ReportView report={state.report} />;
}

/** An old version from the report archive, shown in the admin panel's report history. */
export interface ArchivedVersion {
  id: number;
  /** "Version 2 of 5" */
  position: string;
  /** Where "Back" goes: the company's history. */
  backTo: string;
  /** This version's PDF. */
  getPdf: () => Promise<Blob>;
  /** The report the site serves for this company now, if any: where Regenerate, Watch and the
   * rest are (this page is a read-only snapshot). `same` when it's this very version. */
  live?: { slug: string; same: boolean } | null;
}

/** A report opened from a public share link: read-only, and its PDF comes from the link. */
export interface SharedView {
  getPdf: () => Promise<Blob>;
}

export function ReportView({
  report,
  archived,
  shared,
}: {
  report: Report;
  archived?: ArchivedVersion;
  shared?: SharedView;
}) {
  const { preview, role } = useAccess();
  const target = report.companies.find((c) => c.is_target);
  const rivals = report.companies.filter((c) => !c.is_target);
  const locked = report.locked; // a free account's copy (the API leaves those parts out)
  const [asking, setAsking] = useState(false); // the Ask panel: opened from the header or the sidebar
  const canAsk = !archived && !shared;
  const numbers = numbersByCompany(report);
  const news = numbersByCompany(report, true);
  // Signals: a Track button on each company's card, for a signed-in account on the live report
  const { identity } = useAccess();
  const trackable = !archived && !shared && !preview && identity !== null;
  const { account } = useAccount(trackable, identity?.email ?? null);
  const canTrack = (account?.tracked ?? 0) > 0;
  const tracking = useTracking(report, trackable && canTrack);
  // Recent signals for the report's companies you track (backend/app/signals/api.py)
  const [recent, setRecent] = useState<Signal[]>([]);
  const trackedNow = report.companies.map((c) => tracking.tracked(c.name)).join(",");
  useEffect(() => {
    if (!(trackable && canTrack)) return;
    let live = true;
    api.getReportSignals(report.slug).then(
      (list) => live && setRecent(list),
      () => live && setRecent([]),
    );
    return () => {
      live = false;
    };
  }, [trackable, canTrack, report.slug, trackedNow]);
  // What changed between this version and the one before (the signals found in between)
  const [changes, setChanges] = useState<ChangesSince | null>(null);
  useEffect(() => {
    if (!trackable) return;
    let live = true;
    api.getReportChanges(report.slug).then(
      (got) => live && setChanges(got),
      () => live && setChanges(null),
    );
    return () => {
      live = false;
    };
  }, [trackable, report.slug, report.generated_at]);
  const changed = changes?.since && changes.signals.length > 0 ? changes : null;
  const track = (c: { name: string }, header = false) =>
    trackable && account && account.kind !== "open" ? (
      <TrackButton
        name={c.name}
        on={tracking.tracked(c.name)}
        allowed={canTrack}
        onToggle={() => void tracking.toggle(c.name)}
        header={header}
      />
    ) : undefined;
  const subject = report.companies.find((c) => c.is_target) ?? { name: report.company };
  // Each rival's own report: a link, or free to get for whoever created this one (paid plans)
  const rivalReports = useRivalReports(report.slug, trackable);

  return (
    <SourcesProvider sources={report.sources}>
      <div className="mx-auto max-w-6xl px-4 pb-24 sm:px-6">
        <ReportHeader
          report={report}
          archived={archived}
          shared={shared}
          asking={asking}
          setAsking={setAsking}
          trackAction={track(subject, true)}
          trackError={tracking.error}
          rivalActions={
            rivals.length > 0 ? (
              <RivalActions
                rivals={rivals}
                track={(c) => track(c)}
                fullReport={(c) => <RivalReportButton name={c.name} rivals={rivalReports} reportSlug={report.slug} />}
                battlecard={(c) => (!archived && !shared && !preview ? `/r/${report.slug}/battlecard/${slugify(c.name)}` : undefined)}
                battlecardLocked={Boolean(locked)}
              />
            ) : undefined
          }
        />
        {role === "admin" && !archived && !shared && !preview && <AddLiveReportToEvals report={report} />}
        {!archived && !shared && !preview && <ForYouSection slug={report.slug} company={report.company} />}
        <div className="lg:grid lg:grid-cols-[12rem_1fr] lg:gap-12">
          <nav aria-label="Report sections" data-print-hide className="hidden lg:block">
            <div className="sticky top-24">
              <ul className="space-y-0.5 border-l border-line text-sm">
                {NAV.filter(
                  (item) =>
                    (item.id !== "numbers" || numbers.length > 0) &&
                    (item.id !== "products" || (report.products?.length ?? 0) > 0) &&
                    (item.id !== "news" || news.length > 0) &&
                    (item.id !== "signals" || recent.length > 0) &&
                    (item.id !== "changes" || changed !== null),
                ).map((item) =>
                  locked && PRO_SECTIONS.has(item.id) ? (
                    // a free copy: the section is an upgrade placeholder, so its entry is greyed out
                    <li key={item.id} className="-ml-px flex items-center gap-2 border-l border-transparent py-1.5 pl-4">
                      <a
                        href={`#${item.id}`}
                        className="text-ink-3 transition hover:text-ink-2"
                        title={`${item.label} is in the full report, with Pro`}
                      >
                        {item.label}
                      </a>
                      <Link
                        to="/pricing?plan=pro"
                        className="rounded-full bg-accent-soft px-1.5 py-px text-[10px] font-semibold text-accent-ink transition hover:bg-accent hover:text-on-fill"
                      >
                        Get Pro
                      </Link>
                    </li>
                  ) : (
                    <li key={item.id}>
                      <a
                        href={`#${item.id}`}
                        className="-ml-px block border-l border-transparent py-1.5 pl-4 text-ink-2 transition hover:border-ink hover:text-ink"
                      >
                        {item.label}
                      </a>
                    </li>
                  ),
                )}
              </ul>
              {canAsk && (
                <button
                  type="button"
                  onClick={() => setAsking(true)}
                  aria-expanded={asking}
                  className="mt-6 inline-flex w-full items-center justify-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink"
                >
                  <Chat /> Ask about this report
                </button>
              )}
              <SavePdfButton
                slug={report.slug}
                getArchivedPdf={archived?.getPdf ?? shared?.getPdf}
                generatedAt={archived ? report.generated_at : undefined}
                className={`${canAsk ? "mt-2" : "mt-6"} w-full justify-center`}
              />
            </div>
          </nav>

          <div className="min-w-0 space-y-16">
            <section id="summary" aria-label="Executive summary" className="scroll-mt-20">
              <CompanyFactsCard name={report.company} website={report.website ?? target?.website} />
              <div className="card p-6 sm:p-8">
                <p className="eyebrow">Executive summary</p>
                <p className="mt-3 text-lg leading-relaxed text-ink">{report.executive_summary}</p>
              </div>
              <div className="mt-6 grid gap-6 sm:grid-cols-2">
                <div>
                  <h3 className="eyebrow">The Market</h3>
                  <p className="mt-2 leading-relaxed text-ink-2">{report.sector_overview}</p>
                </div>
                <div>
                  <h3 className="eyebrow">Bottom Line</h3>
                  <p className="mt-2 leading-relaxed text-ink-2">{report.conclusion}</p>
                </div>
              </div>
            </section>

            <Section id="findings" eyebrow="What matters" title="Key Findings">
              <KeyFindings findings={report.key_findings} />
            </Section>

            <Section
              id="positioning"
              eyebrow="Head to head"
              title="Competitive Positioning"
              intro={
                rivals.length > 0
                  ? `How ${report.company} scores against ${rivals.length} ${rivals.length === 1 ? "rival" : "rivals"} on six dimensions, on a fixed scale: a company has the same scores in every report it's in. The reasoning behind every score is under the chart.`
                  : `How ${report.company} scores on six dimensions.`
              }
            >
              {rivals.length > 0 ? (
                <div className="card p-5 sm:p-7">
                  <PositioningChart companies={report.companies} />
                  <WhyTheseScores companies={report.companies} />
                </div>
              ) : (
                <div role="note" className="card flex gap-3 p-5 sm:p-7">
                  <Alert className="mt-0.5 shrink-0 text-ink-2" />
                  <div>
                    <p className="font-semibold text-ink">No competitors were profiled in this report</p>
                    <p className="mt-1 text-sm leading-relaxed text-ink-2 text-pretty">
                      The research didn't find enough about {report.company}'s rivals to score them, so there is
                      nothing to compare against and the positioning chart is left out. Regenerating the report
                      usually fixes this.
                    </p>
                  </div>
                </div>
              )}
              {rivals.length === 0 && (
                <div className="card mt-4 p-5 sm:p-7">
                  <WhyTheseScores companies={report.companies} first />
                </div>
              )}
              <details className="group mt-4" open>
                <summary className="cursor-pointer select-none text-sm font-medium text-ink-2 hover:text-ink">
                  All Scores
                </summary>
                <div className="card mt-3 p-5 sm:p-7">
                  <ScoreMatrix companies={report.companies} />
                </div>
              </details>
            </Section>

            {!archived && !shared && !preview && (
              <Section id="timeline" eyebrow="Over time" title="How It Has Changed">
                <ReportTimeline slug={report.slug} source={role === "admin" ? ADMIN_HISTORY : MY_HISTORY} />
              </Section>
            )}

            <Section id="companies" eyebrow="The field" title="Company Profiles">
              <div className="grid gap-4">
                {target && <CompanyCard company={target} website={report.website} action={track(target)} />}
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
                  {rivals.map((c) => (
                    <CompanyCard
                      key={c.name}
                      company={c}
                      website={c.website}
                      battlecard={!archived && !shared && !preview ? `/r/${report.slug}/battlecard/${slugify(c.name)}` : undefined}
                      battlecardLocked={Boolean(locked)}
                      action={
                        <>
                          {track(c)}
                          <RivalReportButton name={c.name} rivals={rivalReports} reportSlug={report.slug} />
                        </>
                      }
                    />
                  ))}
                </div>
                {locked && locked.rivals > 0 && (
                  <UpgradeCard title={`${plural(locked.rivals, "more competitor")} in the full report`}>
                    Free reports profile the two closest competitors. Pro profiles every competitor, with their
                    scores, strengths and weaknesses.
                  </UpgradeCard>
                )}
              </div>
            </Section>

            {(report.products?.length ?? 0) > 0 && (
              <Section
                id="products"
                eyebrow={report.company}
                title="Products and Sales"
                intro="Its products and product lines, biggest first, with their sales as the sources state them."
              >
                <ProductTable products={report.products ?? []} />
              </Section>
            )}

            {numbers.length > 0 && (
              <Section
                id="numbers"
                eyebrow="Primary data"
                title="By the Numbers"
                intro="Figures straight from structured sources (SEC filings, job boards, the App Store and others), shown exactly as each source gave them."
              >
                <ByTheNumbers groups={numbers} />
              </Section>
            )}

            {news.length > 0 && (
              <Section
                id="news"
                eyebrow="Last three months"
                title="In the News"
                intro="Recent articles about each company, newest first, each linked to the original."
              >
                <InTheNews groups={news} />
              </Section>
            )}

            {recent.length > 0 && (
              <Section
                id="signals"
                eyebrow="Tracked"
                title="Recent Signals"
                intro="What changed in the last month at the companies in this report that you track, newest first."
              >
                <ol className="space-y-3">
                  {recent.map((s) => (
                    <SignalCard
                      key={s.id}
                      signal={s}
                      website={tracking.website(s.company_key) ?? report.companies.find((c) => c.name === s.company)?.website}
                      rateable
                    />
                  ))}
                </ol>
                <Link to="/signals" className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-accent-ink hover:underline">
                  All signals <ArrowRight />
                </Link>
              </Section>
            )}

            {changed && (
              <Section
                id="changes"
                eyebrow={`Since ${formatDate(changed.since!)}`}
                title="What Changed Since the Last Version"
                intro="What the daily checks found at this report's companies between the previous version and this one, the gravest first."
              >
                <ol className="space-y-3">
                  {changed.signals.map((s) => (
                    <SignalCard
                      key={s.id}
                      signal={s}
                      website={tracking.website(s.company_key) ?? report.companies.find((c) => c.name === s.company)?.website}
                    />
                  ))}
                </ol>
              </Section>
            )}

            <Section id="swot" eyebrow={report.company} title="SWOT Analysis">
              {locked ? (
                <UpgradeCard title="The SWOT Analysis Is a Pro Feature">
                  The full report has a SWOT analysis of {plural(locked.swot ?? 0, "point")}: strengths, weaknesses,
                  opportunities and threats, each with its sources.
                </UpgradeCard>
              ) : (
                <SwotGrid swot={report.swot} />
              )}
            </Section>

            <Section id="risks" eyebrow="Watch list" title="Risks and Threats">
              {locked ? (
                <UpgradeCard title="Risks Are a Pro Feature">
                  The full report lists {plural(locked.risks, "risk")}, rated by severity, each with its sources.
                </UpgradeCard>
              ) : (
                <RiskList risks={report.risks} />
              )}
            </Section>

            <Section
              id="recommendations"
              eyebrow={`For ${report.company} leadership`}
              title="Recommendations"
            >
              {locked ? (
                <UpgradeCard title="Recommendations Are a Pro Feature">
                  The full report has {plural(locked.recommendations, "recommendation")}, each with a priority and a
                  timeline.
                </UpgradeCard>
              ) : (
                <Recommendations items={report.recommendations} />
              )}
            </Section>

            <Section
              id="sources"
              eyebrow="Evidence"
              title="Sources"
              intro={
                locked ? undefined : `${report.sources.length} sources cited in this report, numbered in reading order.`
              }
            >
              {locked ? (
                <UpgradeCard title="Sources Are a Pro Feature">
                  Every point in the full report links to the page it came from: {plural(locked.sources ?? 0, "source")}{" "}
                  for the parts shown here.
                </UpgradeCard>
              ) : (
                <SourceList sources={report.sources} />
              )}
              <Methodology report={report} />
            </Section>
          </div>
        </div>
      </div>
    </SourcesProvider>
  );
}

/** Under the report's header: each competitor with what you can do about it (follow it on Signals,
 * open its own report, open its battlecard), the same buttons as on its card below. One grid for
 * every row, so the buttons line up in columns; on a phone, each row wraps. */
function RivalActions({
  rivals,
  track,
  fullReport,
  battlecard,
  battlecardLocked,
}: {
  rivals: CompanyProfile[];
  track: (c: CompanyProfile) => ReactNode;
  fullReport: (c: CompanyProfile) => ReactNode;
  battlecard: (c: CompanyProfile) => string | undefined;
  battlecardLocked: boolean;
}) {
  return (
    <section aria-labelledby="rival-actions-title" data-print-hide className="mt-8 rounded-2xl border border-line bg-surface/70 p-4">
      <h2 id="rival-actions-title" className="text-xs font-semibold uppercase tracking-wide text-ink-2">
        Your Competitors
      </h2>
      <ul className="mt-2 sm:grid sm:grid-cols-[minmax(0,1fr)_auto_auto_auto] sm:gap-x-2">
        {rivals.map((c) => {
          const to = battlecard(c);
          return (
            <li
              key={c.name}
              className="flex flex-wrap items-center gap-2 border-t border-line py-2.5 first:border-t-0 sm:col-span-4 sm:grid sm:grid-cols-subgrid sm:items-center"
            >
              <span className="min-w-0 basis-full truncate text-sm font-semibold text-ink sm:basis-auto">{c.name}</span>
              <span className="flex sm:grid sm:[&>*]:justify-center sm:[&>*]:text-center">{track(c)}</span>
              <span className="flex sm:grid sm:[&>*]:justify-center sm:[&>*]:text-center">{fullReport(c)}</span>
              <span className="flex sm:grid sm:[&>*]:justify-center sm:[&>*]:text-center">{to && <BattlecardLink to={to} locked={battlecardLocked} name={c.name} />}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function ReportHeader({
  report,
  archived,
  shared,
  asking,
  setAsking,
  trackAction,
  trackError,
  rivalActions,
}: {
  report: Report;
  archived?: ArchivedVersion;
  shared?: SharedView;
  asking: boolean;
  setAsking: (open: boolean) => void;
  /** Track the subject for signals (the same state as the Track buttons on the company cards). */
  trackAction?: ReactNode;
  trackError?: string | null;
  /** Under the header: each competitor's Track, Full report and Battlecard (RivalActions). */
  rivalActions?: ReactNode;
}) {
  const navigate = useNavigate();
  const { preview, role } = useAccess();
  const [copied, setCopied] = useState(false);
  const [refreshError, setRefreshError] = useState<string | null>(null);
  const currentModel = useMeta()?.model;
  // Matches the API: a report can be regenerated once it is old, when another model wrote it,
  // or when it profiled no competitors; the admin may any time.
  const outdatedModel = currentModel !== undefined && report.stats.model !== currentModel;
  const noRivals = !report.companies.some((c) => !c.is_target);
  const canRefresh = role === "admin" || outdatedModel || noRivals || hoursSince(report.generated_at) >= REFRESH_AFTER_HOURS;

  async function regenerate() {
    setRefreshError(null);
    try {
      const target = report.website ? { website: report.website } : { company: report.company };
      const chosen = report.chosen_competitors ?? [];
      // a comparison names the report it replaces: its first request may have named the rivals differently
      const result = await api.createReport({ ...target, ...(chosen.length ? { competitors: chosen, replaces: report.slug } : {}) }, true);
      if (result.status === "queued") navigate(`/jobs/${result.job_id}`, { state: { company: report.company } });
      else navigate(`/r/${result.slug}`, { replace: true }); // the server judged it current
    } catch (err) {
      setRefreshError(
        err instanceof ApiError && err.retryAfterSeconds
          ? `${err.message} Try again in about ${formatRetry(err.retryAfterSeconds)}.`
          : err instanceof Error
            ? err.message
            : "Couldn't start a new report.",
      );
    }
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(window.location.href);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      // clipboard blocked; nothing useful to do
    }
  }

  const button =
    "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink";
  // Updates and Visibility: each button highlighted while it's off, as an invitation (on: blue, ON)
  const highlight = `inline-flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-sm font-medium transition ${OFF_HIGHLIGHT}`;

  return (
    <header className="pb-12 pt-8 sm:pt-12">
      {shared ? (
        <p role="note" className="rounded-xl border border-line bg-surface-2/60 px-4 py-2.5 text-sm text-ink-2 text-pretty">
          <span className="font-semibold text-ink">Shared with you</span> · A competitor analysis made with Compete.{" "}
          <Link to="/signup" className="font-medium text-accent-ink underline-offset-2 hover:underline">
            Make your own, free
          </Link>
        </p>
      ) : (
        <Link
          to={archived ? archived.backTo : "/"}
          data-print-hide
          className="inline-flex items-center gap-1.5 text-sm text-ink-2 hover:text-ink"
        >
          <ArrowLeft /> {archived ? "Report history" : preview ? "About Compete" : "All reports"}
        </Link>
      )}
      {archived && (
        <p role="note" className="mt-6 rounded-xl border border-line bg-surface-2/60 px-4 py-2.5 text-sm text-ink-2 text-pretty">
          <span className="font-semibold text-ink">Archived version</span> · {archived.position} · As it was generated on{" "}
          {formatDate(report.generated_at)}, by {report.stats.model}
          {archived.live && (
            <>
              {" · "}
              <Link to={`/r/${archived.live.slug}`} className="font-medium text-accent-ink hover:underline">
                {archived.live.same
                  ? "This is the version the site serves: open it to regenerate, watch or share →"
                  : "Open the current report →"}
              </Link>
            </>
          )}
        </p>
      )}
      {/* top-aligned: the scorecard is often taller than the title block, and bottom-aligning them
          left a gap above the company's name */}
      <div className="lg:grid lg:grid-cols-[minmax(0,1fr)_20rem] lg:items-start lg:gap-10">
      <div className="min-w-0">
      <div className="mt-8 flex flex-wrap items-center gap-2 text-sm text-ink-2">
        <span className="rounded-full bg-surface-2 px-2.5 py-0.5 font-medium text-ink">{report.sector}</span>
        <span>Competitor analysis</span>
        {report.chosen_competitors?.length ? (
          <>
            <span aria-hidden>·</span>
            <span>Competitors chosen by hand</span>
          </>
        ) : null}
        <span aria-hidden>·</span>
        <time dateTime={report.generated_at}>{formatDate(report.generated_at)}</time>
      </div>
      <h1 className="mt-4 font-serif text-4xl font-semibold tracking-tight text-ink sm:text-6xl">{report.company}</h1>
      {report.website && (
        <a
          href={`https://${report.website}`}
          target="_blank"
          rel="noopener noreferrer"
          className="mt-2 inline-block text-sm text-ink-2 underline-offset-2 hover:text-ink hover:underline"
        >
          {report.website}
          <span className="sr-only"> (official website, opens in a new tab)</span>
        </a>
      )}
      <p className="mt-5 max-w-3xl font-serif text-xl leading-snug text-ink-2 text-pretty sm:text-2xl">{report.headline}</p>

      <dl className="mt-8 grid max-w-3xl grid-cols-2 gap-px overflow-hidden rounded-2xl border border-line bg-line text-sm sm:grid-cols-4">
        {[
          ["Rivals analyzed", String(report.companies.length - 1)],
          ["Sources cited", String(report.sources.length + (report.locked?.sources ?? 0))],
          ["Web searches", String(report.stats.queries.length)],
          ["Generated in", formatDuration(report.stats.duration_seconds)],
        ].map(([label, value]) => (
          <div key={label} className="bg-surface/80 px-4 py-3">
            <dt className="text-xs text-ink-2">{label}</dt>
            <dd className="tabular mt-0.5 text-2xl font-semibold tracking-tight text-ink">{value}</dd>
          </div>
        ))}
      </dl>
      <FactCheckNote report={report} />
      </div>
      <div className="mt-8">
        <ScoreSpotlight companies={report.companies} />
      </div>
      </div>
      {rivalActions}

      <div data-print-hide className="mt-8 flex flex-wrap gap-2">
        {!archived && !shared && <AskReport report={report} className={button} open={asking} setOpen={setAsking} />}
        {!archived && !shared && (
          // a one-page news story written from this report (backend/app/articles.py)
          <Link to={`/r/${report.slug}/article`} className={button}>
            <Newspaper /> Read article
          </Link>
        )}
        {!archived && !shared && (
          <>
        {preview ? (
          <button type="button" className={button} onClick={copyLink}>
            <LinkIcon /> {copied ? "Copied" : "Copy link"}
          </button>
        ) : (
          <ShareButton slug={report.slug} className={button} />
        )}
        {!preview && report.website && <ChangeCompetitors report={report} className={button} />}
        {!preview && (
          <Link
            to={`${role === "admin" ? "/account/admin/reports/by-company" : "/history"}?company=${encodeURIComponent(report.slug)}`}
            className={button}
          >
            <Clock /> Version history
          </Link>
        )}
          </>
        )}
      </div>
      {/* Downloads and Updates side by side on a wide screen, as wide together as the panels above */}
      <div data-print-hide className="mt-4 grid gap-4 lg:grid-cols-[auto_minmax(0,1fr)]">
      {/* the report to take away: the PDF, a spreadsheet, a deck */}
      <section aria-labelledby="downloads-title" className="rounded-2xl border border-line bg-surface/70 p-4">
        <h2 id="downloads-title" className="text-xs font-semibold uppercase tracking-wide text-ink-2">
          Downloads
        </h2>
        <div className="mt-3 flex flex-wrap gap-2">
          <SavePdfButton
            slug={report.slug}
            getArchivedPdf={archived?.getPdf ?? shared?.getPdf}
            generatedAt={archived ? report.generated_at : undefined}
          />
          {!archived && !shared && (
            // the report as a spreadsheet (backend/app/report_excel.py), for whoever may open it: green, as a spreadsheet is
            <a
              href={`/api/reports/${encodeURIComponent(report.slug)}/report.xlsx`}
              download
              onClick={() => track({ name: "file_download", file: "excel" })}
              className="inline-flex items-center gap-1.5 rounded-full border border-good-ink bg-good-ink px-3 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90"
              title="Every part of the report as sheets: scores, findings, SWOT, risks, figures and sources"
            >
              <Table /> Excel
            </a>
          )}
          {!archived && !shared && !preview && <DeckButton slug={report.slug} />}
        </div>
        <p className="mt-3 max-w-xs text-xs text-ink-3 text-pretty">
          {archived || shared
            ? "The report as a PDF, as it was written."
            : "The whole report as a PDF, every section as Excel sheets, or editable PowerPoint slides for a board."}
        </p>
      </section>
      {!archived && !shared && !preview && (
        // what keeps the company in view (signals daily, the report re-run monthly, a fresh run now)
        // and, for the admin, who can see the report: apart from the actions on the report itself
        <section aria-labelledby="updates-title" className="rounded-2xl border border-line bg-surface/70 p-4">
          <h2 id="updates-title" className="text-xs font-semibold uppercase tracking-wide text-ink-2">
            Updates and Visibility
          </h2>
          <div className="mt-3 flex flex-wrap gap-2">
            {canRefresh && (
              <button type="button" className={highlight} onClick={regenerate}>
                <Refresh /> {outdatedModel ? `Regenerate with ${currentModel}` : "Regenerate with fresh data"}
              </button>
            )}
            {trackAction}
            <WatchButton report={report} className={highlight} />
            {role === "admin" && <FeatureToggle slug={report.slug} className={highlight} />}
            <FrontPageToggle slug={report.slug} className={highlight} />
          </div>
          <p className="mt-3 text-xs text-ink-3 text-pretty">
            {canRefresh && "Regenerate researches it again now (100 credits). "}Daily alerts check {report.company}'s filings,
            hiring, apps, code and news every day and tell you what changed. Re-run monthly researches the whole report again
            each month (100 credits a run) and emails what changed.
            {role === "admin" && " A public sample can be opened by anyone, from the landing page."}
          </p>
          <PrivacyNote slug={report.slug} />
        </section>
      )}
      </div>
      {trackError && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {trackError}
        </p>
      )}
      {refreshError && (
        <p role="alert" className="mt-3 text-sm text-critical-ink">
          {refreshError}
        </p>
      )}
    </header>
  );
}

/** The report's main action: downloads its PDF, rendered on the server. It's the same
 * file signed-in users get by email (backend/app/report_files.py). */
function SavePdfButton({
  slug,
  className = "",
  getArchivedPdf,
  generatedAt,
}: {
  slug: string;
  className?: string;
  /** An archived version's PDF: download that instead of the current report's. */
  getArchivedPdf?: () => Promise<Blob>;
  generatedAt?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setError(null);
    try {
      const pdf = getArchivedPdf ? await getArchivedPdf() : await api.getReportPdf(slug);
      const url = URL.createObjectURL(pdf);
      const link = document.createElement("a");
      link.href = url;
      link.download =
        getArchivedPdf && generatedAt
          ? `${slug}-competitor-analysis-${generatedAt.slice(0, 10)}.pdf`
          : `${slug}-competitor-analysis.pdf`;
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60_000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't make the PDF. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className={`inline-flex flex-col ${className.includes("w-full") ? "w-full" : ""}`}>
      <button
        type="button"
        onClick={() => void save()}
        disabled={busy}
        aria-busy={busy || undefined}
        className={`inline-flex items-center gap-2 rounded-full bg-linear-to-br from-cta to-cta-deep glow px-4 py-1.5 text-sm font-semibold text-on-fill shadow-sm transition enabled:hover:brightness-110 disabled:cursor-wait disabled:opacity-80 ${className}`}
      >
        <Printer /> {busy ? "Preparing PDF…" : "Save as PDF"}
      </button>
      {error && (
        <span role="alert" className="mt-1 max-w-xs text-xs text-critical-ink">
          {error}
        </span>
      )}
    </span>
  );
}

/** A public link anyone can open without an account (backend/app/shares.py): made, copied,
 * and stoppable from here. */
function ShareButton({ slug, className }: { slug: string; className: string }) {
  const [link, setLink] = useState<{ token: string; url: string } | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function share() {
    setBusy(true);
    setError(null);
    try {
      const made = await api.shareReport(slug);
      const url = `${window.location.origin}${made.url}`;
      setLink({ token: made.token, url });
      try {
        await navigator.clipboard.writeText(url);
        setCopied(true);
      } catch {
        setCopied(false); // clipboard blocked: the link is shown to copy by hand
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't make a link. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function stop() {
    if (!link) return;
    setBusy(true);
    try {
      await api.stopSharing(link.token);
      setLink(null);
      setCopied(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't stop sharing. Try again.");
    } finally {
      setBusy(false);
    }
  }

  if (!link) {
    return (
      <span className="inline-flex flex-col">
        <button type="button" className={className} onClick={() => void share()} disabled={busy}>
          <LinkIcon /> {busy ? "Making a link…" : "Share link"}
        </button>
        {error && (
          <span role="alert" className="mt-1 text-xs text-critical-ink">
            {error}
          </span>
        )}
      </span>
    );
  }
  return (
    <div role="status" className="card basis-full p-4 text-sm">
      <p className="font-medium text-ink">{copied ? "Link copied." : "Your link:"} Anyone with it can read this report, without an account.</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <input
          readOnly
          value={link.url}
          aria-label="Share link"
          onFocus={(e) => e.currentTarget.select()}
          className="min-w-0 flex-1 rounded-lg border border-line-strong/70 bg-surface px-2.5 py-1.5 text-ink-2 outline-none focus:border-accent"
        />
        <button type="button" className={className} onClick={() => void stop()} disabled={busy}>
          Stop sharing
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-1 text-xs text-critical-ink">
          {error}
        </p>
      )}
    </div>
  );
}

/** Compare against different competitors: the editor starts from this report's, and running it
 * makes a report of its own (it doesn't replace this one). */
function ChangeCompetitors({ report, className }: { report: Report; className: string }) {
  const navigate = useNavigate();
  const max = useMaxRivals();
  const current = report.companies.filter((c) => !c.is_target).map((c) => c.name);
  const [open, setOpen] = useState(false);
  const [names, setNames] = useState<string[]>(current.slice(0, max));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    if (!names.length || busy) return;
    setBusy(true);
    setError(null);
    try {
      const result = await api.createReport({ website: report.website!, competitors: names });
      if (result.status === "queued") navigate(`/jobs/${result.job_id}`, { state: { company: report.company } });
      else navigate(`/r/${result.slug}`);
    } catch (err) {
      setError(
        err instanceof ApiError && err.retryAfterSeconds
          ? `${err.message} Try again in about ${formatRetry(err.retryAfterSeconds)}.`
          : err instanceof Error
            ? err.message
            : "Couldn't start the report.",
      );
      setBusy(false);
    }
  }

  if (!open) {
    return (
      <button type="button" className={className} onClick={() => setOpen(true)} aria-expanded={false}>
        <Pencil /> Change competitors
      </button>
    );
  }
  const same =
    names.length === current.length && names.every((n, i) => n.toLowerCase() === current[i]?.toLowerCase());
  return (
    <div className="card basis-full p-5">
      <CompetitorPicker
        value={names}
        onChange={setNames}
        max={max}
        label={`Compare ${report.company} against`}
      />
      <p className="mt-3 text-sm text-ink-2 text-pretty">
        This makes a new report (100 credits) and leaves this one as it is.
      </p>
      <div className="mt-3 flex flex-wrap gap-2">
        <button
          type="button"
          onClick={run}
          disabled={!names.length || same || busy}
          className="inline-flex items-center gap-1.5 rounded-full bg-ink px-4 py-1.5 text-sm font-medium text-plane transition hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        >
          {busy ? "Starting…" : "Run the report"}
        </button>
        <button type="button" className={className} onClick={() => setOpen(false)}>
          Cancel
        </button>
      </div>
      {error && (
        <p role="alert" className="mt-2 text-sm text-critical-ink">
          {error}
        </p>
      )}
    </div>
  );
}

/** Watch this company: re-researched every month, with a "what changed" email (Pro and up).
 * Free accounts see where to get it. */
/** The report as a board deck (backend/app/board_deck.py): a download on Pro and up (and for the
 * admin), else Pro, with its chip. */
function DeckButton({ slug }: { slug: string }) {
  const { identity, role } = useAccess();
  // orange, as PowerPoint is (beside Excel's green); the ink shade, for contrast in both themes
  const className =
    "inline-flex items-center gap-1.5 rounded-full border border-rival-ink bg-rival-ink px-3 py-1.5 text-sm font-semibold text-plane transition hover:opacity-90";
  const { account } = useAccount(identity !== null);
  if (!identity || !account?.plan?.plan || account.kind === "open") return null;
  const allowed = role === "admin" || ["pro", "executive", "team", "enterprise"].includes(account.plan.plan);
  if (!allowed) {
    return (
      <Link to="/pricing?plan=pro" className={className} title="A board-ready PowerPoint of this report">
        <Presentation /> Board deck <span className="rounded bg-plane/25 px-1.5 text-[11px] font-semibold text-plane">Pro</span>
      </Link>
    );
  }
  return (
    <a
      href={`/api/reports/${encodeURIComponent(slug)}/deck.pptx`}
      download
      onClick={() => track({ name: "file_download", file: "slides" })}
      className={className}
      title="This report as PowerPoint slides, to edit"
    >
      <Presentation /> Board deck
    </a>
  );
}

function WatchButton({ report, className }: { report: Report; className: string }) {
  const { identity } = useAccess();
  const ownAccount = identity !== null;
  const { account } = useAccount(ownAccount);
  // how often this report's company is watched (null: not watched), once the list has loaded
  const [watching, setWatching] = useState<{ slug: string; frequency: "monthly" | "weekly" | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canWatch = (account?.watches ?? 0) > 0;
  const frequency = watching?.slug === report.slug ? watching.frequency : undefined;
  const on = frequency === undefined ? null : frequency !== null;

  useEffect(() => {
    if (!canWatch) return;
    let live = true;
    api.listWatches().then(
      (list) => {
        const found = Array.isArray(list) ? list.find((w) => w.slug === report.slug) : undefined;
        if (live) setWatching({ slug: report.slug, frequency: found ? (found.frequency ?? "monthly") : null });
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [canWatch, report.slug]);

  if (!ownAccount || !account || account.kind === "open") return null;
  if (!canWatch) {
    return (
      <Link to="/pricing?plan=pro" className={className} title="Re-researched every month, with a “what changed” email">
        <Bell /> Re-run monthly <span className="rounded bg-accent-soft px-1.5 text-[11px] font-semibold text-accent-ink">Pro</span>
      </Link>
    );
  }

  async function toggle() {
    setError(null);
    try {
      if (on) {
        await api.unwatch(report.slug);
        setWatching({ slug: report.slug, frequency: null });
      } else {
        const added = await api.watch(report.slug, report.company, report.website);
        setWatching({ slug: report.slug, frequency: added.frequency ?? "monthly" });
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't change the watch.");
    }
  }

  return (
    <>
      <button
        type="button"
        aria-pressed={on ?? false}
        disabled={on === null}
        onClick={() => void toggle()}
        className={on ? ON : className}
        title={
          frequency === "weekly"
            ? "Re-researched every week, with an email of what changed (change it on your Account page)"
            : "Re-researched every month, with an email of what changed (weekly is on your Account page)"
        }
      >
        {on ? <Check /> : <Bell />} {on ? `Re-running ${frequency}` : "Re-run monthly"}
      </button>
      {error && (
        <span role="alert" className="basis-full text-sm text-critical-ink">
          {error}
        </span>
      )}
    </>
  );
}

/** The sections a free (Starter) copy leaves out (backend/app/free_tier.py): an upgrade
 * placeholder on the page, and greyed out with "Get Pro" in the sidebar. */
const PRO_SECTIONS = new Set(["swot", "risks", "recommendations", "sources"]);

/** How a toggle on the report (watching, a public sample) looks while it's on: filled with the
 * accent, so on and off differ by more than a word. The label and aria-pressed say it too. */
const ON =
  "inline-flex items-center gap-1.5 rounded-full border border-accent bg-accent-soft px-3 py-1.5 text-sm font-medium text-accent-ink transition hover:border-accent-ink";

/** Admin only: make this report a public sample (linked from the landing page, readable
 * without an account, never expires), or stop. */
/** Whether a report is on others' front pages (backend/app/briefing.py), for its owner. */
function useFrontPage(slug: string) {
  const [state, setState] = useState<{ slug: string; value: FrontPage } | null>(null);
  useEffect(() => {
    let live = true;
    api.getFrontPage(slug).then(
      (value) => live && value && typeof value.private === "boolean" && setState({ slug, value }),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [slug]);
  return [state?.slug === slug ? state.value : null, (value: FrontPage) => setState({ slug, value })] as const;
}

/** A paid account's research is private by default; the account that made it may show it on the
 * front page (and All Stories), or keep it off again. */
function FrontPageToggle({ slug, className }: { slug: string; className: string }) {
  const [state, set] = useFrontPage(slug);
  const [error, setError] = useState<string | null>(null);
  if (!state || !state.private || !state.can_change) return null;
  async function toggle(shown: boolean) {
    setError(null);
    try {
      set(await api.setFrontPage(slug, shown));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't change it.");
    }
  }
  return (
    <>
      <button
        type="button"
        className={state.shown ? ON : className}
        onClick={() => void toggle(!state.shown)}
        aria-pressed={state.shown}
        title={state.shown ? "Its news is on everyone's front page. Click to keep it private." : "Only you and your team see it."}
      >
        {state.shown ? <Check /> : <Lock />} {state.shown ? "On the front page" : "Private"}
      </button>
      {error && (
        <p role="alert" className="w-full text-sm text-critical-ink">
          {error}
        </p>
      )}
    </>
  );
}

function PrivacyNote({ slug }: { slug: string }) {
  const [state] = useFrontPage(slug);
  if (!state || !state.private || !state.can_change) return null;
  return (
    <p className="mt-1 text-xs text-ink-3 text-pretty">
      {state.shown
        ? "You've shown this report's news on everyone's front page."
        : "Your research is private: it isn't on anyone else's front page or stories, and it's never used to train models."}
    </p>
  );
}

function FeatureToggle({ slug, className }: { slug: string; className: string }) {
  const [featured, setFeatured] = useState<{ slug: string; on: boolean } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const on = featured?.slug === slug ? featured.on : null;

  useEffect(() => {
    let live = true;
    api.listReports().then(
      (list) => live && setFeatured({ slug, on: list.featured.some((r) => r.slug === slug) }),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [slug]);

  if (on === null) return null;
  async function toggle() {
    setError(null);
    try {
      await api.setFeatured(slug, !on);
      setFeatured({ slug, on: !on });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't change it.");
    }
  }
  return (
    <>
      <button
        type="button"
        className={on ? ON : className}
        onClick={() => void toggle()}
        aria-pressed={on}
        title={on ? "Public: on the landing page, readable without an account. Click to stop." : undefined}
      >
        {on ? <Check /> : <Globe />} {on ? "Public sample" : "Make it a public sample"}
      </button>
      {error && (
        <p role="alert" className="w-full text-sm text-critical-ink">
          {error}
        </p>
      )}
    </>
  );
}

/** The reasoning behind every score, by dimension: what the dot chart's tooltips say, on the page
 * under the chart so it reads (and prints) without hovering. `first` when nothing is above it. */
function WhyTheseScores({ companies, first = false }: { companies: Report["companies"]; first?: boolean }) {
  return (
    <section aria-labelledby="why-these-scores">
      <h3
        id="why-these-scores"
        className={`text-sm font-semibold text-ink ${first ? "" : "mt-10 border-t border-line pt-6"}`}
      >
        Why These Scores
      </h3>
      <p className="mt-0.5 text-sm text-ink-2">Each company's score on each dimension, and the reason for it.</p>
      <div className="mt-5">
        <ScoreReasons companies={companies} />
      </div>
    </section>
  );
}

function Methodology({ report }: { report: Report }) {
  const s = report.stats;
  return (
    <details className="mt-10 rounded-2xl border border-line bg-surface p-5 text-sm">
      <summary className="cursor-pointer select-none font-medium text-ink">How this report was made</summary>
      <div className="mt-4 space-y-3 leading-relaxed text-ink-2">
        {s.pipeline === "v2" ? (
          <p>
            A planning agent identified {report.company}, its sector and rivals. Then one researcher agent per company
            searched the web in parallel, each choosing its own searches, reading the results and searching again for
            what was still missing. The most relevant passages, starting with the ones each researcher relied on most,
            were retrieved from a vector store built for this report alone, and the drafting model wrote the report from
            those passages only, citing them.{s.verification?.checked ? " A fact-checking agent then checked every cited claim against its sources." : ""}{" "}
            Each company was scored on its own evidence on a fixed 1-10 scale, then compared with the others side by side; a company has the same scores in every report it's in.
          </p>
        ) : (
          <p>
            A planning agent identified {report.company}, its sector and rivals, and wrote search queries. A research
            step ran them against the web; a review agent checked the evidence for gaps and ordered follow-up searches
            ({s.research_rounds} round{s.research_rounds === 1 ? "" : "s"} in total). The most relevant passages for each
            section were then retrieved from a vector store built for this report alone, and the drafting model wrote the
            report from those passages only, citing them.{s.verification?.checked ? " A fact-checking agent then checked every cited claim against its sources." : ""}{" "}
            Each company was scored on its own evidence on a fixed 1-10 scale, then compared with the others side by side; a company has the same scores in every report it's in.
          </p>
        )}
        {s.cut_short?.length ? (
          <p>
            The research on {new Intl.ListFormat("en", { type: "conjunction" }).format(s.cut_short)} ran out of time and was stopped, so the evidence on{" "}
            {s.cut_short.length === 1 ? "it" : "them"} is thinner than on the rest.
          </p>
        ) : null}
        <p className="tabular">
          Model {s.model} · {s.input_tokens.toLocaleString()} input / {s.output_tokens.toLocaleString()} output tokens ·{" "}
          {formatDuration(s.duration_seconds)}
        </p>
        <div>
          <p className="font-medium text-ink">Searches run ({s.queries.length})</p>
          <ul className="mt-1 list-inside list-disc">
            {s.queries.map((q) => (
              <li key={q}>{q}</li>
            ))}
          </ul>
        </div>
      </div>
    </details>
  );
}

function ReportSkeleton() {
  return (
    <div className="mx-auto max-w-6xl animate-pulse px-4 pt-20 sm:px-6" aria-busy="true" aria-label="Loading report">
      <div className="h-4 w-40 rounded bg-surface-2" />
      <div className="mt-6 h-14 w-2/3 rounded-lg bg-surface-2" />
      <div className="mt-6 h-6 w-1/2 rounded bg-surface-2" />
      <div className="mt-12 h-48 rounded-2xl bg-surface-2" />
    </div>
  );
}

/** What the fact-check found, under the report's numbers; nothing for reports made before it. */
function FactCheckNote({ report }: { report: Report }) {
  const verification = report.stats.verification;
  const sentence = verification ? verificationSentence(verification) : null;
  if (!sentence) return null;
  return (
    <p className="mt-4 flex max-w-3xl items-start gap-2 text-sm text-ink-2 text-pretty">
      <Check width={16} height={16} className="mt-0.5 shrink-0 text-good-ink" />
      <span>{sentence}</span>
    </p>
  );
}
