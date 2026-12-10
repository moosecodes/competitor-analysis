import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";
import { api } from "../api/client";
import type { ReportList, ReportSummary } from "../api/types";
import { ArrowRight } from "../components/icons";
import { SearchForm } from "../components/SearchForm";
import { useAccess } from "../hooks/useAccess";
import { CompanyIcon } from "../components/CompanyIcon";
import { formatAge, initials } from "../lib/format";
import { usePageMeta } from "../hooks/usePageMeta";
import { useBriefing } from "../hooks/useBriefing";
import { Briefing } from "../components/briefing/Briefing";

/** The signed-in list's anchor, which the header's "My Reports" links to. */
const MY_REPORTS = "my-reports";

export function HomePage() {
  const [reports, setReports] = useState<ReportList | null>(null);
  // With accounts set up, everyone (the admin too) sees their own reports, plus the featured ones.
  const { required, identity, preview } = useAccess();
  // The news front page (backend/app/briefing.py), for a signed-in account
  const briefing = useBriefing(required && identity && !preview ? identity.email : null);
  const recentTitle = required ? "My Reports" : "Recently Generated";
  const { hash } = useLocation();

  usePageMeta({ title: "Compete · AI Competitor Analysis", path: "/", noindex: true }); // signed in: your reports
  useEffect(() => {
    api.listReports().then(setReports, () => setReports({ featured: [], recent: [] }));
  }, []);
  // newest first (watched reports are on the account page, and on each report's own page)
  const recent = reports ? [...reports.recent].sort((a, b) => b.generated_at.localeCompare(a.generated_at)) : [];

  const hasReports = reports && (reports.featured.length > 0 || reports.recent.length > 0);
  // The header's "My Reports" (/#my-reports): once the list has loaded, scroll to it.
  useEffect(() => {
    if (hash === `#${MY_REPORTS}` && reports) document.getElementById(MY_REPORTS)?.scrollIntoView();
  }, [hash, reports]);

  return (
    <div className="mx-auto max-w-6xl px-4 sm:px-6">
      {/* With the briefing, a compact search above the news; without it (no accounts here),
          the centred search the page always had. */}
      {briefing !== null ? (
        // the site's main action: centred and large, above the news
        <section className="mt-6 rounded-3xl border border-line bg-surface/80 px-4 pb-9 pt-9 text-center shadow-[0_1px_2px_rgba(0,0,0,0.04),0_18px_48px_-28px_rgba(0,0,0,0.25)] sm:mt-8 sm:px-10 sm:pb-12 sm:pt-12">
          <p className="eyebrow">Competitor research in about a minute</p>
          <h1 className="mx-auto mt-3 max-w-3xl font-serif text-3xl font-semibold leading-[1.08] tracking-tight text-ink text-balance sm:text-5xl">
            Know Where a Company Stands Against Its Rivals.
          </h1>
          <p className="mx-auto mt-3 max-w-2xl text-ink-2 text-pretty sm:text-lg">
            Enter a company's name or website: AI agents research it and its rivals, write a cited competitor analysis and
            fact-check it against the sources.
          </p>
          <div className="mx-auto mt-7 max-w-3xl text-left">
            <SearchForm autoFocus size="xl" />
          </div>
        </section>
      ) : (
        <section className="mx-auto max-w-3xl pb-14 pt-16 text-center sm:pt-24">
          <p className="eyebrow">Multi-agent research · cited sources</p>
          <h1 className="mt-4 font-serif text-4xl font-semibold leading-[1.08] tracking-tight text-ink text-balance sm:text-6xl">
            Know Where a Company Stands Against Its Rivals.
          </h1>
          <p className="mx-auto mt-5 max-w-xl text-lg text-ink-2 text-pretty">
            Enter a company's website. AI agents plan the research, search the web, check their own gaps, write a cited
            competitor analysis and fact-check it against the sources.
          </p>
          <div className="mx-auto mt-9 max-w-3xl text-left">
            <SearchForm autoFocus size="xl" />
          </div>
        </section>
      )}

      {briefing === undefined && <BriefingSkeleton />}
      {briefing && <div className="pt-8"><Briefing briefing={briefing} /></div>}

      {(hasReports || (required && reports)) && (
        <div className="space-y-14 pb-20">
          {recent.length > 0 && (
            <ReportGrid id={required ? MY_REPORTS : undefined} title={recentTitle} reports={recent} compact />
          )}
          {required && reports && recent.length === 0 && (
            <section id={MY_REPORTS} aria-label={recentTitle} className="scroll-mt-20">
              <h2 className="mb-3 font-serif text-2xl font-semibold tracking-tight text-ink">{recentTitle}</h2>
              <p className="text-sm text-ink-2">No reports yet. Research a company above and it will show here.</p>
            </section>
          )}
          {reports && reports.featured.length > 0 && <ReportGrid title="Featured Reports" reports={reports.featured} />}
        </div>
      )}
    </div>
  );
}

/** The briefing's shape while it loads, so the page doesn't jump when it arrives. */
function BriefingSkeleton() {
  return (
    <div aria-hidden className="grid grid-cols-1 gap-8 pb-14 pt-8 lg:grid-cols-[minmax(0,1.55fr)_minmax(0,1fr)]">
      <div className="space-y-3">
        <div className="aspect-video animate-pulse rounded-2xl bg-surface-2" />
        <div className="h-8 w-4/5 animate-pulse rounded bg-surface-2" />
      </div>
      <div className="space-y-4">
        {[0, 1, 2, 3].map((i) => (
          <div key={i} className="h-[76px] animate-pulse rounded-lg bg-surface-2" />
        ))}
      </div>
    </div>
  );
}

function ReportGrid({
  id,
  title,
  reports,
  compact = false,
}: {
  id?: string;
  title: string;
  reports: ReportSummary[];
  compact?: boolean;
}) {
  return (
    <section id={id} aria-label={title} className="scroll-mt-20">
      <h2 className="mb-5 font-serif text-2xl font-semibold tracking-tight text-ink">{title}</h2>
      <ul className={`grid grid-cols-1 gap-4 ${compact ? "sm:grid-cols-2 lg:grid-cols-4" : "sm:grid-cols-2 lg:grid-cols-3"}`}>
        {reports.map((r) => (
          <li key={r.slug}>
            <Link
              to={`/r/${r.slug}`}
              className="card group relative flex h-full flex-col overflow-hidden p-5 transition duration-300 hover:-translate-y-0.5 hover:border-line-strong hover:shadow-[0_18px_40px_-20px_rgba(0,0,0,0.28)]"
            >
              {/* a hairline in the chart colours (the company, its rival), lit on hover */}
              <span
                aria-hidden
                className="absolute inset-x-0 top-0 h-0.5 origin-left scale-x-0 bg-linear-to-r from-accent to-rival transition-transform duration-500 group-hover:scale-x-100"
              />
              <div className="flex items-center gap-3">
                <CompanyIcon
                  name={r.company}
                  website={r.website}
                  className="size-10 rounded-xl bg-surface-2 text-xs font-semibold text-ink-2 ring-1 ring-line"
                />
                <div className="min-w-0">
                  <p className="truncate font-semibold text-ink">{r.company}</p>
                  <p className="truncate text-xs text-ink-2">{r.sector}</p>
                </div>
              </div>
              {!compact && <p className="mt-4 line-clamp-3 font-serif text-[0.95rem] leading-relaxed text-ink">{r.headline}</p>}
              <div className="mt-auto flex items-center justify-between gap-3 pt-5 text-xs text-ink-2">
                <span className="flex min-w-0 items-center gap-2" title={`vs ${r.competitors.join(", ")}`}>
                  <span aria-hidden className="flex shrink-0 -space-x-1">
                    {r.competitors.slice(0, 3).map((name) => (
                      <span
                        key={name}
                        className="grid size-7 place-items-center rounded-full bg-surface-2 text-[0.6rem] font-semibold text-ink-2 ring-2 ring-surface"
                      >
                        {initials(name)}
                      </span>
                    ))}
                  </span>
                  <span className="truncate">
                    {compact
                      ? `vs ${r.competitors.length} ${r.competitors.length === 1 ? "rival" : "rivals"}`
                      : `vs ${r.competitors.slice(0, 2).join(", ")}${r.competitors.length > 2 ? ` +${r.competitors.length - 2}` : ""}`}
                  </span>
                </span>
                <span className="inline-flex shrink-0 items-center gap-1 text-ink-3 transition group-hover:text-ink">
                  {formatAge(r.generated_at)}{" "}
                  <ArrowRight width={12} height={12} className="transition-transform group-hover:translate-x-0.5" />
                </span>
              </div>
            </Link>
          </li>
        ))}
      </ul>
    </section>
  );
}
