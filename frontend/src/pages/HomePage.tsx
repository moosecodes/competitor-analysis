import { useEffect, useState } from "react";
import { Link } from "react-router";
import { api } from "../api/client";
import type { ReportList, ReportSummary, Watch } from "../api/types";
import { ArrowRight } from "../components/icons";
import { SearchForm } from "../components/SearchForm";
import { useAccess } from "../hooks/useAccess";
import { CompanyIcon } from "../components/CompanyIcon";
import { formatAge, formatDate } from "../lib/format";
import { STEPS } from "../lib/progress";
import { usePageMeta } from "../hooks/usePageMeta";

export function HomePage() {
  const [reports, setReports] = useState<ReportList | null>(null);
  // With accounts set up, everyone (the admin too) sees their own reports, plus the featured ones.
  const { required } = useAccess();
  const recentTitle = required ? "Your Reports" : "Recently Generated";

  usePageMeta({ title: "Compete · AI Competitor Analysis", path: "/", noindex: true }); // signed in: your reports
  const [watches, setWatches] = useState<Watch[]>([]);
  useEffect(() => {
    api.listReports().then(setReports, () => setReports({ featured: [], recent: [] }));
  }, []);
  useEffect(() => {
    // Watches are an account's (Pro and up); none, or no accounts at all, shows no section.
    if (required) api.listWatches().then(setWatches, () => setWatches([]));
  }, [required]);

  const hasReports = reports && (reports.featured.length > 0 || reports.recent.length > 0);

  return (
    <div className="mx-auto max-w-6xl px-4 sm:px-6">
      <section className="mx-auto max-w-3xl pb-14 pt-16 text-center sm:pt-24">
        <p className="eyebrow">Multi-agent research · cited sources</p>
        <h1 className="mt-4 font-serif text-4xl font-semibold leading-[1.08] tracking-tight text-ink text-balance sm:text-6xl">
          Know Where a Company Stands Against Its Rivals.
        </h1>
        <p className="mx-auto mt-5 max-w-xl text-lg text-ink-2 text-pretty">
          Enter a company's website. AI agents plan the research, search the web, check their own gaps, write a cited
          competitor analysis and fact-check it against the sources.
        </p>
        <div className="mx-auto mt-9 max-w-xl text-left">
          <SearchForm autoFocus />
        </div>
      </section>

      <section aria-labelledby="how-title" className="pb-16">
        <h2 id="how-title" className="sr-only">
          How It Works
        </h2>
        <ol className="grid grid-cols-1 gap-px overflow-hidden rounded-2xl border border-line bg-line sm:grid-cols-4">
          {STEPS.map((step, i) => (
            <li key={step.id} className="bg-surface p-5">
              <span className="tabular text-xs font-semibold text-ink-3">0{i + 1}</span>
              <h3 className="mt-2 font-semibold text-ink">{step.label}</h3>
              <p className="mt-1 text-sm leading-relaxed text-ink-2">{step.description}</p>
            </li>
          ))}
        </ol>
      </section>

      {(hasReports || watches.length > 0) && (
        <div className="space-y-14 pb-20">
          {watches.length > 0 && <WatchedGrid watches={watches} />}
          {reports && reports.recent.length > 0 && <ReportGrid title={recentTitle} reports={reports.recent} compact />}
          {reports && reports.featured.length > 0 && <ReportGrid title="Featured Reports" reports={reports.featured} />}
        </div>
      )}
    </div>
  );
}

/** The reports this account watches (backend/app/watches.py): re-researched on a schedule,
 * with when the next run is. */
function WatchedGrid({ watches }: { watches: Watch[] }) {
  const sorted = [...watches].sort((a, b) => a.next_at.localeCompare(b.next_at));
  return (
    <section aria-label="Your Watched Reports">
      <h2 className="mb-5 font-serif text-2xl font-semibold tracking-tight text-ink">Your Watched Reports</h2>
      <ul className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {sorted.map((w) => (
          <li key={w.slug}>
            <Link
              to={`/r/${w.slug}`}
              className="card group flex h-full flex-col p-5 transition hover:border-line-strong hover:shadow-[0_8px_30px_-12px_rgba(0,0,0,0.18)]"
            >
              <div className="flex items-center gap-3">
                <CompanyIcon
                  name={w.company}
                  website={w.website}
                  className="size-9 rounded-lg bg-surface-2 text-xs font-semibold text-ink-2"
                />
                <div className="min-w-0">
                  <p className="truncate font-semibold text-ink">{w.company}</p>
                  <p className="text-xs text-ink-2">Watched {w.frequency === "weekly" ? "weekly" : "monthly"}</p>
                </div>
              </div>
              <div className="mt-auto flex items-center justify-between gap-3 pt-4 text-xs text-ink-2">
                <span className="truncate">Next run {formatDate(w.next_at)}</span>
                <span className="inline-flex shrink-0 items-center gap-1 text-ink-3 transition group-hover:text-ink">
                  {w.last_run_at ? `Last ${formatAge(w.last_run_at)}` : "Not run yet"}{" "}
                  <ArrowRight width={12} height={12} />
                </span>
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}

function ReportGrid({ title, reports, compact = false }: { title: string; reports: ReportSummary[]; compact?: boolean }) {
  return (
    <section aria-label={title}>
      <h2 className="mb-5 font-serif text-2xl font-semibold tracking-tight text-ink">{title}</h2>
      <ul className={`grid grid-cols-1 gap-4 ${compact ? "sm:grid-cols-2 lg:grid-cols-4" : "sm:grid-cols-2 lg:grid-cols-3"}`}>
        {reports.map((r) => (
          <li key={r.slug}>
            <Link
              to={`/r/${r.slug}`}
              className="card group flex h-full flex-col p-5 transition hover:border-line-strong hover:shadow-[0_8px_30px_-12px_rgba(0,0,0,0.18)]"
            >
              <div className="flex items-center gap-3">
                <CompanyIcon
                  name={r.company}
                  website={r.website}
                  className="size-9 rounded-lg bg-surface-2 text-xs font-semibold text-ink-2"
                />
                <div className="min-w-0">
                  <p className="truncate font-semibold text-ink">{r.company}</p>
                  <p className="truncate text-xs text-ink-2">{r.sector}</p>
                </div>
              </div>
              {!compact && <p className="mt-4 line-clamp-3 text-sm leading-relaxed text-ink">{r.headline}</p>}
              <div className="mt-auto flex items-center justify-between gap-3 pt-4 text-xs text-ink-2">
                <span className="truncate">
                  vs {r.competitors.slice(0, 3).join(", ")}
                  {r.competitors.length > 3 ? "…" : ""}
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 text-ink-3 transition group-hover:text-ink">
                  {formatAge(r.generated_at)} <ArrowRight width={12} height={12} />
                </span>
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
