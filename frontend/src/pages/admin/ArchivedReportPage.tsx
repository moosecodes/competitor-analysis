import { useEffect, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router";
import { api, ApiError } from "../../api/client";
import type { ArchiveHistory, Report } from "../../api/types";
import { ArrowLeft, ArrowRight } from "../../components/icons";
import { useAccess } from "../../hooks/useAccess";
import { formatDate } from "../../lib/format";
import { ReportView } from "../ReportPage";
import { ADMIN_HISTORY, MY_HISTORY, type HistorySource } from "../../lib/history";
import { usePageMeta } from "../../hooks/usePageMeta";
import { AddToEvals } from "./AddToEvals";
import { VersionAdminBar } from "./VersionAdmin";

/** One archived version of a report, in full: the admin's (any version) at /account/admin/archive/:id,
 * or your own at /history/:id. Older and Newer step through the company's other versions
 * without going back to the history. */
export function ArchivedReportPage({ mine = false }: { mine?: boolean }) {
  const { role } = useAccess();
  if (mine) return <ArchivedReport source={MY_HISTORY} />;
  return role === "admin" ? <ArchivedReport source={ADMIN_HISTORY} /> : <Navigate to="/" replace />;
}

function ArchivedReport({ source }: { source: HistorySource }) {
  const id = Number(useParams().reportId);
  const company = useSearchParams()[0].get("company") ?? "";
  const [loaded, setLoaded] = useState<{ id: number; report: Report; history: ArchiveHistory | null } | null>(null);
  const [error, setError] = useState<string | null>(null);
  // The live report for this company, if the site still serves one (it expires, or the account
  // may no longer see it): the snapshot links to it, since that's where its actions are.
  const [live, setLive] = useState<{ slug: string; generatedAt: string } | null>(null);
  const liveSlug = company || loaded?.report.slug || "";
  useEffect(() => {
    if (!liveSlug) return;
    let current = true;
    api.getReport(liveSlug).then(
      (r) => current && setLive(r?.slug && r.generated_at ? { slug: r.slug, generatedAt: r.generated_at } : null),
      () => current && setLive(null),
    );
    return () => {
      current = false;
    };
  }, [liveSlug]);

  useEffect(() => {
    let live = true;
    Promise.all([source.getReport(id), company ? source.getHistory(company).catch(() => null) : null]).then(
      ([report, history]) => live && setLoaded({ id, report, history }),
      (err: unknown) => live && setError(err instanceof ApiError ? err.message : "Couldn't load this version."),
    );
    return () => {
      live = false;
    };
  }, [id, company, source]);

  usePageMeta({
    title: loaded
      ? `${loaded.report.company}, ${formatDate(loaded.report.generated_at)} · Report history · Compete`
      : "Report history",
    noindex: true,
  });

  if (error) {
    return (
      <div className="mx-auto max-w-xl px-4 py-20 text-center">
        <p role="alert" className="text-critical-ink">{error}</p>
        <Link to={source.historyPath()} className="mt-4 inline-block text-sm text-accent-ink hover:underline">
          Back to the report history
        </Link>
      </div>
    );
  }
  if (!loaded || loaded.id !== id) return <div aria-busy className="mx-auto mt-12 h-96 max-w-6xl animate-pulse rounded-2xl bg-surface-2" />;

  const versions = loaded.history?.versions ?? [];
  const index = versions.findIndex((v) => v.id === id);
  const older = index > 0 ? versions[index - 1] : undefined;
  const newer = index >= 0 && index < versions.length - 1 ? versions[index + 1] : undefined;
  const step =
    "inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1.5 text-sm font-medium text-ink-2 transition hover:border-line-strong hover:text-ink";
  return (
    <>
      {versions.length > 1 && (
        <nav aria-label="Other versions" data-print-hide className="mx-auto flex max-w-6xl justify-end gap-2 px-4 pt-6 sm:px-6">
          {older && (
            <Link to={source.versionPath(company, older.id)} className={step}>
              <ArrowLeft /> Older · {formatDate(older.generated_at)}
            </Link>
          )}
          {newer && (
            <Link to={source.versionPath(company, newer.id)} className={step}>
              Newer · {formatDate(newer.generated_at)} <ArrowRight />
            </Link>
          )}
        </nav>
      )}
      {source === ADMIN_HISTORY && <VersionAdminBar key={`admin-${id}`} reportId={id} />}
      {source === ADMIN_HISTORY && <AddToEvals key={`evals-${id}`} reportId={id} report={loaded.report} />}
      <ReportView
        key={id}
        report={loaded.report}
        archived={{
          id,
          position: index >= 0 ? `Version ${index + 1} of ${versions.length}` : "Archived",
          backTo: company ? source.historyPath(company, id) : source.historyPath(),
          getPdf: () => source.getPdf(id),
          live: live && {
            slug: live.slug,
            same: new Date(live.generatedAt).getTime() === new Date(loaded.report.generated_at).getTime(),
          },
        }}
      />
    </>
  );
}
